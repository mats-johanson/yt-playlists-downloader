"""Downloads the songs of one folder, one at a time.

One at a time, because before each song `Backoff.turn()` waits while the site
doesn't answer. (A yt-dlp `match_filter` can't do that: it runs after the
requests for the video have been made.) Each finished song moves into the
library before the next is asked for: yt-dlp's archive already lists it, so a
run killed during a long pause would otherwise lose it.
"""

from __future__ import annotations

import contextlib
import logging
import shutil
import tempfile
from collections import defaultdict, deque
from collections.abc import Callable
from pathlib import Path

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadCancelled

from . import archive, config, uploads
from .backoff import Backoff, GaveUp, Stopped, Tries, Turn
from .dashboard import PlaylistTaskHandle
from .failures import Failure, failure_in
from .file_names import FILE_NAME_TEMPLATE, next_available_name
from .outcomes import OutcomeReason, PlaylistOutcome
from .postprocessors.spotify_metadata import MetadataPP
from .run_log import event
from .tracks import PlannedFolder
from .unavailable import UnavailableTracker
from .ydl_logger import YDLLogger

_log = logging.getLogger(__name__)


class SongWatch:
    """What yt-dlp reports, through its logger and hooks, about the song it is working on."""

    def __init__(self, handle: PlaylistTaskHandle | None, is_stopped: Callable[[], bool]):
        self._handle = handle
        self._is_stopped = is_stopped
        self._turn: Turn | None = None
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.title = ""
        self.saved_file: Path | None = None

    def start(self, turn: Turn | None) -> None:
        self._turn = turn
        self.errors.clear()
        self.warnings.clear()
        self.title = ""
        self.saved_file = None

    def on_progress(self, d: dict) -> None:
        if self._is_stopped():
            raise DownloadCancelled     # the one exception yt-dlp doesn't turn into an error message
        if d.get("status") != "downloading":
            return
        self._turn.answered()           # sound is coming in; the others needn't wait for the rest
        self.title = (d.get("info_dict") or {}).get("title") or self.title
        total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
        pct = (d.get("downloaded_bytes") or 0) / total * 100 if total > 0 else 0.0
        self._handle.update_song(title=self.title, pct=pct)

    def on_step(self, d: dict) -> None:
        """yt-dlp's MoveFiles step runs last, after conversion, tags and cover art.
        An MP3 that hasn't been through it may be cut short."""
        filepath = (d.get("info_dict") or {}).get("filepath")
        if filepath and d.get("status") == "finished" and d.get("postprocessor") == "MoveFiles":
            self.saved_file = Path(filepath)


def ydl_opts(*, archive: Path, temp_dir: Path, watch: SongWatch, folder: PlannedFolder, debug: bool) -> dict:
    return {
        "format": config.AUDIO_FORMAT,
        "extractor_args": {"youtube": {"player_client": ["default", "web_embedded"]}},
        # EJS = External JS challenge solver. yt-dlp's internal JS interpreter
        # can't handle YouTube's newest signature variants; without this opt,
        # those videos fail with HTTP 403 even when deno is installed.
        # `ejs:github` fetches the solver script from yt-dlp's repo and runs it
        # under our local deno; cached after first fetch.
        "remote_components": ["ejs:github"],
        "writethumbnail": True,
        # ZERO retries inside yt-dlp: its defaults (10/10/3) spin on a failing
        # video, and each try counts against YouTube's request budget. Asking
        # again is decided in one place, `FolderDownload`, which knows whether
        # nobody gets an answer or just this song.
        "retries": 0,
        "fragment_retries": 0,
        "extractor_retries": 0,
        # SoundCloud sends a song in many pieces. By default yt-dlp leaves out one it
        # can't get, and calls the song finished.
        "skip_unavailable_fragments": False,
        # Small random gaps so ten folders don't ask in lockstep. They don't
        # keep a big run under YouTube's limit; `Backoff` deals with that.
        "sleep_interval_requests": 0.2,
        "sleep_interval": 1,
        "max_sleep_interval": 3,
        # MetadataPP attached separately via add_post_processor at pre_process —
        # it handles BOTH Spotify-canonical writes and the "Artist - Title"
        # fallback regex for YouTube-only tracks. Removing the legacy
        # MetadataFromField here eliminates a post_process re-stomp that was
        # overwriting Spotify-canonical artist tags on multi-artist tracks.
        "postprocessors": [
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "0"},
            {"key": "FFmpegMetadata", "add_metadata": True, "add_chapters": False},
            {"key": "EmbedThumbnail", "already_have_thumbnail": False},
        ],
        "download_archive": str(archive),
        "concurrent_fragment_downloads": config.FRAGMENT_CONCURRENCY,
        "force_ipv4": True,
        "outtmpl": str(temp_dir / FILE_NAME_TEMPLATE),
        "ignoreerrors": "only_download",
        "quiet": True,
        "color": "never",          # messages go to the run log, not a terminal
        "noprogress": True,
        "logger": YDLLogger(
            folder.folder_name,
            on_error=watch.errors.append,
            on_warning=watch.warnings.append,
            spotify_by_video=folder.spotify_id_by_video(),
        ),
        "progress_hooks": [watch.on_progress],
        "postprocessor_hooks": [watch.on_step],
        "verbose": debug,
    }


def move_to_library(file: Path, library_folder: Path) -> Path:
    """Move a finished MP3 to a free name in `library_folder`; return where it is now."""
    library_folder.mkdir(parents=True, exist_ok=True)
    dest = next_available_name(library_folder / file.name)
    try:
        shutil.move(str(file), str(dest))
    except OSError:
        with contextlib.suppress(OSError):
            dest.unlink(missing_ok=True)    # half a copy, when the library is on another disk
        raise
    return dest


class FolderDownload:
    def __init__(
        self,
        folder: PlannedFolder,
        *,
        video_ids: list[str],
        archive_file: Path,
        library_folder: Path,
        handle: PlaylistTaskHandle,
        backoff: Backoff,
        unavailable: UnavailableTracker,
        debug: bool,
    ):
        self._folder = folder
        self._queue = deque(video_ids)
        self._archive_file = archive_file
        self._library_folder = library_folder
        self._handle = handle
        self._backoff = backoff
        self._unavailable = unavailable
        self._debug = debug
        self._watch = SongWatch(handle, lambda: backoff.is_stopped)
        self._tries: defaultdict[str, Tries] = defaultdict(Tries)
        self._spotify_by_video = folder.spotify_id_by_video()
        self._songs_done = 0
        self._songs_failed = 0

    def run(self) -> PlaylistOutcome:
        try:
            self._download_queue()
        except GaveUp as e:
            return self._ended(OutcomeReason.GAVE_UP, gave_up=e.failure)
        except (Stopped, DownloadCancelled):
            return self._ended(OutcomeReason.STOPPED)
        except Exception:  # noqa: BLE001 — one folder's trouble mustn't end the others
            event(_log, "download-crashed", level=logging.ERROR, exc_info=True, folder=self._folder.folder_name)
            return self._ended(OutcomeReason.ERROR)
        return self._ended(OutcomeReason.DONE if self._songs_done else OutcomeReason.EMPTY)

    def _download_queue(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ytdl-", ignore_cleanup_errors=True) as temp:
            temp_dir = Path(temp)
            opts = ydl_opts(archive=self._archive_file, temp_dir=temp_dir, watch=self._watch,
                            folder=self._folder, debug=self._debug)
            with YoutubeDL(opts) as ydl:
                # MetadataPP at pre_process — applies per-video info_dict
                # overrides (when present) AND falls back to "Artist - Title"
                # regex parse for videos without overrides. Attach
                # unconditionally; an empty overrides map still gets the
                # fallback parse for YT-only folders.
                ydl.add_post_processor(MetadataPP(ydl, overrides=self._folder.info_overrides()), when="pre_process")
                while self._queue:
                    with self._backoff.turn() as turn:
                        _empty(temp_dir)    # or yt-dlp continues the last try's half-loaded file
                        self._download_next(ydl, turn)

    def _download_next(self, ydl: YoutubeDL, turn: Turn) -> None:
        video = self._queue[0]      # leaves the queue only when settled, so a crash can't lose it
        self._watch.start(turn)
        ydl.download([uploads.page_url(video)])
        if self._watch.saved_file:
            turn.answered()
            self._keep(video, self._watch.saved_file)
            self._queue.popleft()
            return
        failure = failure_in(self._watch.errors, self._watch.warnings)
        turn.failed(failure, video)
        self._queue.popleft()
        if self._tries[video].again_after(failure):
            self._queue.append(video)       # after the others
        elif failure is Failure.VIDEO:
            for error in self._watch.errors:
                self._unavailable.record_error(self._folder.folder_name, video, error)
        else:
            self._songs_failed += 1

    def _keep(self, video: str, file: Path) -> None:
        try:
            dest = move_to_library(file, self._library_folder)
        except OSError:
            archive.forget(self._archive_file, [video])     # or no run would ever fetch it again
            raise
        self._songs_done += 1
        self._handle.song_completed(song_title=self._watch.title or dest.stem, songs_done=self._songs_done)
        event(
            _log, "downloaded", folder=self._folder.folder_name,
            video=video, spotify=self._spotify_by_video.get(video), file=dest.name,
        )

    def _ended(self, reason: OutcomeReason, *, gave_up: Failure | None = None) -> PlaylistOutcome:
        if reason is not OutcomeReason.STOPPED:
            for video in self._queue:
                event(
                    _log, "download-skipped", folder=self._folder.folder_name,
                    video=video, spotify=self._spotify_by_video.get(video), reason=(gave_up or reason).value,
                )
        return PlaylistOutcome(
            name=self._folder.folder_name,
            songs_done=self._songs_done,
            reason=reason,
            songs_left=len(self._queue),
            songs_failed=self._songs_failed,
            gave_up=gave_up,
        )


def _empty(directory: Path) -> None:
    for path in directory.iterdir():
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
