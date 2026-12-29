"""Provider-agnostic downloader.

Eats `PlannedFolder` instances: a list of `ResolvedTrack`s that already point
at concrete YouTube video IDs, plus a pre-built per-video info_dict override
map (`folder.info_overrides()`). The downloader doesn't know what source the
overrides came from — Spotify, MusicBrainz, hand-written, whatever.

This module decides which songs are new and runs the folders side by side;
`folder_download.py` works through the songs of one folder.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import config
from .archive import archive_path, filter_new, read_archive
from .backoff import Backoff
from .dashboard import Dashboard
from .failures import Failure
from .folder_download import FolderDownload
from .match_cache import MatchCache
from .outcomes import OutcomeReason, PlaylistOutcome
from .run_log import event
from .tracks import PlannedFolder
from .unavailable import UnavailableTracker

_log = logging.getLogger(__name__)


def download_backoff(*, on_pause: Callable[[float, Failure], None]) -> Backoff:
    return Backoff(
        "download",
        pauses_s=config.DOWNLOAD_PAUSES_S,
        max_wait_s=config.DOWNLOAD_MAX_WAIT_S,
        pace_after_refusal_s=config.DOWNLOAD_PACE_AFTER_REFUSAL_S,
        on_pause=on_pause,
    )


class Downloader:
    def __init__(
        self,
        *,
        archives_dir: Path,
        output_root: Path,
        dashboard: Dashboard,
        unavailable: UnavailableTracker,
        cache: MatchCache,
        backoff: Backoff,
        debug: bool = False,
    ):
        self._archives_dir = archives_dir
        self._output_root = output_root
        self._dashboard = dashboard
        self._unavailable = unavailable
        self._cache = cache
        self._backoff = backoff     # shared by all folders' threads
        self._debug = debug

    def _archive_for(self, folder: PlannedFolder) -> Path:
        return archive_path(self._archives_dir, folder.folder_name, folder.archive_id)

    def _download_one(self, folder: PlannedFolder) -> PlaylistOutcome:
        outcome = self._download_folder(folder)
        event(
            _log, "playlist-finished", folder=folder.folder_name,
            outcome=outcome.reason.value, songs=outcome.songs_done,
            failed=outcome.songs_failed, left=outcome.songs_left,
        )
        return outcome

    def _download_folder(self, folder: PlannedFolder) -> PlaylistOutcome:
        new_video_ids = self._queue(folder)
        handle = self._dashboard.add_playlist(folder.folder_name, len(new_video_ids))

        if not new_video_ids:
            handle.playlist_completed(songs_done=0, reason=OutcomeReason.DONE)
            return PlaylistOutcome(name=folder.folder_name, songs_done=0, reason=OutcomeReason.DONE)

        outcome = FolderDownload(
            folder,
            video_ids=new_video_ids,
            archive_file=self._archive_for(folder),
            library_folder=self._output_root / folder.folder_name,
            handle=handle,
            backoff=self._backoff,
            unavailable=self._unavailable,
            debug=self._debug,
        ).run()
        self._evict_dead_from_cache(folder)
        handle.playlist_completed(songs_done=outcome.songs_done, reason=outcome.reason)
        return outcome

    def _queue(self, folder: PlannedFolder) -> list[str]:
        """Video ids to download: not in the folder's archive, not known dead.

        Pre-filtering via the archive (yt-dlp also checks it) lets us skip the
        whole yt-dlp run when nothing is new.
        """
        archived = read_archive(self._archive_for(folder))
        all_video_ids = [r.youtube_video_id for r in folder.resolved if r.youtube_video_id]
        not_yet_downloaded = filter_new(all_video_ids, archived)
        known_dead = {v for v in not_yet_downloaded if self._unavailable.is_known_dead(v)}
        spotify_by_video = folder.spotify_id_by_video()
        for video in sorted(known_dead):
            event(
                _log, "download-skipped", folder=folder.folder_name,
                video=video, spotify=spotify_by_video.get(video), reason="known-dead",
            )
        queue = [v for v in not_yet_downloaded if v not in known_dead]
        event(
            _log, "download-queued", folder=folder.folder_name, new=len(queue),
            already_downloaded=len(all_video_ids) - len(not_yet_downloaded),
            known_dead=len(known_dead),
        )
        return queue

    def _evict_dead_from_cache(self, folder: PlannedFolder) -> None:
        """Drop any cache entry whose video died at download time.

        Without this, a next run would cache-hit the dead `video_id`, fail
        again, and never re-resolve to a working candidate. Eviction lets the
        next run go back through the matcher for a fresh winner.
        """
        attempted = {r.youtube_video_id for r in folder.resolved if r.youtube_video_id}
        if not attempted:
            return
        dead_urls = {
            e.url.rsplit("v=", 1)[-1]
            for e in self._unavailable.entries()
            if e.playlist == folder.folder_name
        }
        for video_id in attempted & dead_urls:
            self._cache.evict_by_video_id(video_id)

    def download_all(self, folders: list[PlannedFolder]) -> list[PlaylistOutcome]:
        ex = ThreadPoolExecutor(max_workers=config.PARALLEL_JOBS)
        futures: list = []
        outcomes: list[PlaylistOutcome] = []
        try:
            for i, f in enumerate(folders):
                if i > 0:
                    time.sleep(config.DOWNLOAD_STAGGER_SECONDS)
                futures.append(ex.submit(self._download_one, f))
            for fut in futures:
                outcomes.append(fut.result())
        except KeyboardInterrupt:
            # Don't let ThreadPoolExecutor.__exit__ block on shutdown(wait=True).
            # cancel_futures drops anything that hasn't started; stop() ends the
            # pauses and the songs being downloaded. Finished songs are in the
            # library already, so re-running picks up exactly where we left off.
            self._backoff.stop()
            ex.shutdown(wait=False, cancel_futures=True)
            raise
        ex.shutdown(wait=True)
        return outcomes
