"""Phase orchestration.

DISCOVER  → fan out source.discover() for each configured source
RESOLVE   → for each Spotify track: override → cache → matcher
PLAN      → group + merge into PlannedFolders
DOWNLOAD  → existing downloader pipeline
CLEAN UP  → move out files a folder holds twice, fix broken artist tags (cleanup.py)
SUMMARY   → render report

Each phase is one method on `Pipeline`. `__main__` wires them.
"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from rich.console import Console

from . import config
from .backoff import Backoff, NoAnswer
from .cleanup import CleanupReport, apply_cleanup, plan_cleanup
from .dashboard import pause_announcer
from .discovery_dates import DiscoveryDates
from .downloader import Downloader
from .match_cache import MatchCache
from .matcher import SearchFn
from .matcher import resolve as matcher_resolve
from .outcomes import PlaylistOutcome
from .overrides import Overrides
from .playlist_plan import plan as plan_folders
from .run_log import event
from .sources import DiscoveredPlaylist, Source
from .sources.spotify_discover import SpotifySource
from .sources.youtube import YouTubeSource
from .tracks import (
    PlannedFolder,
    ResolvedTrack,
    SpotifyTrackMeta,
    Unmatched,
    YtCandidate,
)
from .traktor_playlists import playlist_track_keys
from .traktor_sync import is_traktor_running
from .unavailable import UnavailableTracker
from .yt_search import YouTubeSearch

_log = logging.getLogger(__name__)


# `status=` values of `resolved` lines in the run log.
class MatchStatus:
    OVERRIDE = "override"
    CACHE_HIT = "cache-hit"
    MATCHED = "matched"
    UNMATCHED = "unmatched"
    NOT_SEARCHED = "not-searched"
    WORKER_ERROR = "worker-error"


def _log_resolution(
    meta: SpotifyTrackMeta,
    status: str,
    video_id: str | None,
    score: float | None,
    reason: str,
    *,
    level: int = logging.INFO,
    exc_info: bool = False,
) -> None:
    event(
        _log, "resolved", level=level, exc_info=exc_info,
        status=status, spotify=meta.spotify_id, video=video_id, score=score,
        artist=meta.artist, title=meta.title, reason=reason,
    )


def _log_plan(folder: PlannedFolder) -> None:
    event(
        _log, "planned",
        folder=folder.folder_name,
        songs=len(folder.resolved),
        from_spotify=sum(1 for r in folder.resolved if r.spotify is not None),
        from_youtube=sum(1 for r in folder.resolved if r.spotify is None),
        unmatched=sum(1 for u in folder.unmatched if u.searched),
        copies_skipped=len(folder.skipped_copies),
        merged=folder.merge_note,
    )
    for skipped in folder.skipped_copies:
        event(
            _log, "copy-skipped",
            folder=folder.folder_name,
            spotify=skipped.spotify.spotify_id,
            video=skipped.video.video_id,
            video_title=skipped.video.title,
            artist=skipped.spotify.artist,
            title=skipped.spotify.title,
        )


class _UnmatchedList:
    """Concurrent-safe writer for unmatched.txt: paste-ready override lines."""

    def __init__(self, path: Path):
        self._path = path
        self._lock = threading.Lock()

    def add(self, u: Unmatched) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        suggestion = u.best_candidate_video_id or "—"
        line = (
            f'"{u.spotify.spotify_id}" = "{suggestion}"  '
            f"# {u.spotify.artist} — {u.spotify.title}  ({u.reason})\n"
        )
        with self._lock, self._path.open("a", encoding="utf-8") as f:
            f.write(line)


class _TrackResolver:
    """Override → cache → matcher chain for a single Spotify track.

    Lifted out of Pipeline so the orchestrator doesn't mix flatten/dispatch/log/parse
    levels and so callers don't have to reach into Pipeline private methods.
    """

    def __init__(
        self,
        *,
        cache: MatchCache,
        overrides: Overrides,
        unmatched: _UnmatchedList,
        unavailable: UnavailableTracker,
        search: SearchFn,
    ):
        self._cache = cache
        self._overrides = overrides
        self._unmatched = unmatched
        self._unavailable = unavailable
        self._search = search

    def resolve_one(self, meta: SpotifyTrackMeta) -> ResolvedTrack | Unmatched:
        spotify_id = meta.spotify_id

        override_video = self._overrides.get(spotify_id)
        if override_video:
            rt = ResolvedTrack(
                youtube_video_id=override_video,
                spotify=meta,
                match_reason="override",
            )
            self._cache.put(rt)
            _log_resolution(meta, MatchStatus.OVERRIDE, override_video, None, "user override")
            return rt

        cached = self._cache.get(spotify_id)
        if cached is not None:
            _log_resolution(
                meta, MatchStatus.CACHE_HIT, cached.youtube_video_id, cached.match_score, "cache"
            )
            return cached

        try:
            result = matcher_resolve(meta, self._search_living)
        except NoAnswer as e:
            _log_resolution(meta, MatchStatus.NOT_SEARCHED, None, None, str(e), level=logging.WARNING)
            return Unmatched(
                spotify=meta, best_candidate_video_id=None, best_score=0.0, reason=str(e), searched=False,
            )
        if isinstance(result, ResolvedTrack):
            self._cache.put(result)
            _log_resolution(
                meta, MatchStatus.MATCHED, result.youtube_video_id,
                result.match_score, result.match_reason or "",
            )
        else:
            _log_resolution(
                meta, MatchStatus.UNMATCHED, result.best_candidate_video_id,
                result.best_score, result.reason,
            )
            self._unmatched.add(result)
        return result

    def _search_living(self, query: str, n: int) -> list[YtCandidate]:
        """Search results without videos a download already found to be gone for good."""
        return [c for c in self._search(query, n) if not self._unavailable.is_known_dead(c.video_id)]


class Pipeline:
    def __init__(
        self,
        *,
        console: Console,
        spotify_tag: str,
        youtube_urls: list[str],
        cache: MatchCache,
        overrides: Overrides,
        unavailable: UnavailableTracker,
        discovery_dates: DiscoveryDates,
        unmatched_log: Path,
    ):
        self._console = console
        self._spotify_source: Source | None = (
            SpotifySource(tag=spotify_tag) if spotify_tag else None
        )
        self._backoff = Backoff(
            "search",
            pauses_s=config.SEARCH_PAUSES_S,
            max_wait_s=config.SEARCH_MAX_WAIT_S,
            on_pause=pause_announcer(console),
        )
        self._youtube_source: YouTubeSource | None = (
            YouTubeSource(urls=youtube_urls, backoff=self._backoff) if youtube_urls else None
        )
        self._cache = cache
        self._overrides = overrides
        self._unavailable = unavailable
        self._discovery_dates = discovery_dates
        self._resolver = _TrackResolver(
            cache=cache,
            overrides=overrides,
            unmatched=_UnmatchedList(unmatched_log),
            unavailable=unavailable,
            search=YouTubeSearch(self._backoff),
        )

    @property
    def unread_playlists(self) -> list[str]:
        """Links of YouTube playlists this run couldn't read."""
        return self._youtube_source.unread if self._youtube_source else []

    # --- DISCOVER ---

    def discover(self) -> tuple[list[DiscoveredPlaylist], list[DiscoveredPlaylist]]:
        spotify_discovered: list[DiscoveredPlaylist] = []
        youtube_discovered: list[DiscoveredPlaylist] = []
        if self._spotify_source is not None:
            with self._console.status("Scanning Spotify playlists…"):
                spotify_discovered = self._spotify_source.discover()
            self._console.print(
                f"[dim]Spotify: {len(spotify_discovered)} playlist(s) matched tag[/]"
            )
        else:
            self._console.print("[dim]Spotify source disabled (no tag set)[/]")
        if self._youtube_source is not None:
            with self._console.status("Scanning YouTube playlists…"):
                youtube_discovered = self._youtube_source.discover()
            self._console.print(
                f"[dim]YouTube: {len(youtube_discovered)} playlist(s) scanned[/]"
            )
        # YT-direct tracks have video_id at discovery time; record their
        # synthesized added_at now. Spotify tracks get recorded post-resolve
        # (we don't know video_id until matcher picks one).
        self._record_youtube_dates(youtube_discovered)
        return spotify_discovered, youtube_discovered

    def _record_youtube_dates(
        self, youtube_discovered: list[DiscoveredPlaylist]
    ) -> None:
        items: list[tuple[str, str, str]] = []
        for dpl in youtube_discovered:
            for t in dpl.tracks:
                if t.youtube and t.added_at:
                    items.append((t.youtube.video_id, t.added_at, dpl.source_label))
        if items:
            self._discovery_dates.record_many(items)

    # --- RESOLVE ---

    def resolve_spotify(
        self, discovered: list[DiscoveredPlaylist]
    ) -> list[tuple[DiscoveredPlaylist, list[ResolvedTrack], list[Unmatched]]]:
        all_tracks = [t for dpl in discovered for t in dpl.tracks if t.spotify]
        if not all_tracks:
            return [(dpl, [], []) for dpl in discovered]
        songs = {t.spotify.spotify_id: t.spotify for t in all_tracks}   # one lookup for all its playlists
        self._console.print(
            f"Resolving [bold]{len(songs)}[/] Spotify track(s) → YouTube…"
        )

        resolved_by_id: dict[str, ResolvedTrack | Unmatched] = {}
        ex = ThreadPoolExecutor(max_workers=config.RESOLVE_PARALLEL)
        try:
            future_to_id = {ex.submit(self._resolve_safely, song): spotify_id for spotify_id, song in songs.items()}
            # as_completed → first-done order, not submission order; slow ytsearches
            # don't gate fast ones for the consumer.
            for fut in as_completed(future_to_id):
                spotify_id = future_to_id[fut]
                resolved_by_id[spotify_id] = fut.result()
        except KeyboardInterrupt:
            # Same pattern as Downloader.download_all — don't let __exit__
            # block on wait=True; cancel pending so Ctrl-C is responsive.
            self._backoff.stop()
            ex.shutdown(wait=False, cancel_futures=True)
            raise
        ex.shutdown(wait=True)

        out = self._rebucket(discovered, resolved_by_id)
        self._record_spotify_dates(out)
        return out

    def _record_spotify_dates(
        self,
        rebuckets: list[tuple[DiscoveredPlaylist, list[ResolvedTrack], list[Unmatched]]],
    ) -> None:
        items: list[tuple[str, str, str]] = []
        for dpl, resolved, _ in rebuckets:
            for r in resolved:
                if r.youtube_video_id and r.spotify and r.spotify.added_at:
                    items.append((r.youtube_video_id, r.spotify.added_at, dpl.source_label))
        if items:
            self._discovery_dates.record_many(items)

    def _resolve_safely(self, meta: SpotifyTrackMeta) -> ResolvedTrack | Unmatched:
        """Wraps `_TrackResolver.resolve_one` so one bad track doesn't abort the
        whole resolve phase. A bug in matcher / cache deserialization / spotipy
        crash currently re-raises, killing all 487 resolves at once.
        """
        try:
            return self._resolver.resolve_one(meta)
        except Exception as e:  # noqa: BLE001 — last-line defense for the whole phase
            _log_resolution(
                meta, MatchStatus.WORKER_ERROR, None, None, f"worker error: {e}",
                level=logging.ERROR, exc_info=True,
            )
            return Unmatched(
                spotify=meta,
                reason=f"worker error: {e}",
                best_candidate_video_id=None,
                best_score=0.0,
            )

    @staticmethod
    def _rebucket(
        discovered: list[DiscoveredPlaylist],
        resolved_by_id: dict[str, ResolvedTrack | Unmatched],
    ) -> list[tuple[DiscoveredPlaylist, list[ResolvedTrack], list[Unmatched]]]:
        out: list[tuple[DiscoveredPlaylist, list[ResolvedTrack], list[Unmatched]]] = []
        for dpl in discovered:
            resolved: list[ResolvedTrack] = []
            unmatched: list[Unmatched] = []
            for t in dpl.tracks:
                if not t.spotify:
                    continue
                r = resolved_by_id.get(t.spotify.spotify_id)
                if isinstance(r, ResolvedTrack):
                    resolved.append(r)
                elif isinstance(r, Unmatched):
                    unmatched.append(r)
            out.append((dpl, resolved, unmatched))
        return out

    # --- PLAN ---

    def plan(
        self,
        spotify_resolved: list[tuple[DiscoveredPlaylist, list[ResolvedTrack], list[Unmatched]]],
        youtube_discovered: list[DiscoveredPlaylist],
    ) -> list[PlannedFolder]:
        folders = plan_folders(
            spotify_resolved,
            youtube_discovered,
            is_known_dead=self._unavailable.is_known_dead,
        )
        for folder in folders:
            _log_plan(folder)
        return folders

    # --- DOWNLOAD ---

    @staticmethod
    def download(
        folders: list[PlannedFolder],
        *,
        downloader: Downloader,
    ) -> list[PlaylistOutcome]:
        if not folders:
            return []
        return downloader.download_all(folders)

    # --- CLEAN UP ---

    @staticmethod
    def clean_up(
        folders: list[PlannedFolder],
        *,
        output_root: Path,
        archives_dir: Path,
        holding_dir: Path,
        traktor_nml: Path,
    ) -> CleanupReport:
        """Left for the next run while Traktor is open: it holds the files and the collection."""
        if is_traktor_running():
            event(_log, "cleanup-skipped", reason="traktor-open")
            return CleanupReport(holding_dir, traktor_open=True)
        plans = plan_cleanup(
            folders, output_root=output_root,
            traktor_playlist_keys=playlist_track_keys(traktor_nml),
        )
        return apply_cleanup(
            plans, output_root=output_root, holding_dir=holding_dir, archives_dir=archives_dir,
        )
