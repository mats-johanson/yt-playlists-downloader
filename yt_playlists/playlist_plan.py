"""Group discovered playlists into `PlannedFolder`s.

Merges multiple discovered playlists with the same sanitized folder name.
When that happens, the merge is explicit — a `merge_note` is set so the
dashboard / summary can show what got combined.

When a YouTube playlist lands in a folder that already holds Spotify songs,
each of its videos that `matcher.is_same_recording` says is one of those songs
is left out and recorded in `skipped_copies`: the Spotify song's own video is
downloaded instead. A Spotify song whose video is known dead doesn't count, so
its YouTube copy still downloads. A video that IS a Spotify song's own pick is
not a copy; it merges into that song below. The clean-up after downloading
moves skipped copies that older versions downloaded out of the folder, so
`skipped_copies` decides what leaves the library too.

A Spotify song that got a longer version is such a copy as well, when the
playlist has the full song too: it would come twice.

Dedup video IDs across merged playlists. When the same video appears in
both a Spotify (resolved) and a YouTube source path, Spotify metadata wins
(per the user's design call #4).
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from dataclasses import replace

from .matcher import is_same_recording
from .sources import DiscoveredPlaylist
from .tracks import (
    Candidate,
    PlannedFolder,
    ResolvedTrack,
    SkippedCopy,
    Unmatched,
)


def plan(
    spotify_resolved: list[tuple[DiscoveredPlaylist, list[ResolvedTrack], list[Unmatched]]],
    youtube_discovered: list[DiscoveredPlaylist],
    *,
    is_known_dead: Callable[[str], bool],
) -> list[PlannedFolder]:
    """Build per-folder plans.

    spotify_resolved: each Spotify DiscoveredPlaylist with its resolved/unmatched
                      tracks already computed.
    youtube_discovered: YouTube DiscoveredPlaylists; each track is already a
                       ResolvedTrack equivalent (direct video id).
    is_known_dead: whether an upload is known to be gone.
    """
    folders: OrderedDict[str, PlannedFolder] = OrderedDict()

    for dpl, resolved, unmatched in spotify_resolved:
        _absorb(
            folders,
            folder_name=dpl.folder_name,
            archive_id=dpl.archive_id,
            source_label=dpl.source_label,
            resolved=resolved,
            unmatched=unmatched,
            skipped_copies=[],
        )

    for folder in folders.values():
        _leave_out_full_songs_it_has(folder, is_known_dead)

    # After Spotify on purpose: a YouTube playlist's videos are checked against
    # the Spotify songs already absorbed into the same folder.
    for dpl in youtube_discovered:
        folder = folders.get(dpl.folder_name)
        videos = [t.youtube for t in dpl.tracks if t.youtube]
        # A Spotify song's own video isn't a copy of it: `_dedup_merge` folds it in.
        spotify_picks = set(folder.spotify_id_by_video()) if folder else set()
        others = [v for v in videos if v.video_id not in spotify_picks]
        own = [v for v in videos if v.video_id in spotify_picks]
        kept, copies = _split_off_spotify_copies(others, _downloadable_spotify_songs(folder, is_known_dead))
        _absorb(
            folders,
            folder_name=dpl.folder_name,
            archive_id=dpl.archive_id,
            source_label=dpl.source_label,
            resolved=[_youtube_direct(v) for v in own + kept],
            unmatched=[],
            skipped_copies=copies,
        )

    return list(folders.values())


def _leave_out_full_songs_it_has(folder: PlannedFolder, is_known_dead: Callable[[str], bool]) -> None:
    """Of the songs that got a longer version, keep those whose full song isn't in `folder` already."""
    kept = [r for r in folder.resolved if not r.is_longer_version]
    for stand_in in (r for r in folder.resolved if r.is_longer_version):
        full_song = next((
            k for k in kept
            if not is_known_dead(k.video_id) and is_same_recording(stand_in.recording, k.as_upload())
        ), None)
        if full_song is None:
            kept.append(stand_in)
        elif full_song.video_id != stand_in.video_id:
            folder.skipped_copies.append(SkippedCopy(video=stand_in.as_upload(), spotify=full_song.spotify))
    folder.resolved = kept


def _downloadable_spotify_songs(
    folder: PlannedFolder | None, is_known_dead: Callable[[str], bool]
) -> list[ResolvedTrack]:
    if folder is None:
        return []
    return [
        r
        for r in folder.resolved
        if r.spotify is not None and not is_known_dead(r.video_id)
    ]


def _split_off_spotify_copies(
    videos: list[Candidate], spotify_songs: list[ResolvedTrack]
) -> tuple[list[Candidate], list[SkippedCopy]]:
    """Return (videos to download, videos that copy one of `spotify_songs`)."""
    kept: list[Candidate] = []
    copies: list[SkippedCopy] = []
    for video in videos:
        song = next((s for s in spotify_songs if is_same_recording(s.recording, video)), None)
        if song is None:
            kept.append(video)
        else:
            copies.append(SkippedCopy(video=video, spotify=song.spotify))
    return kept, copies


def _youtube_direct(video: Candidate) -> ResolvedTrack:
    return ResolvedTrack(video_id=video.video_id, spotify=None, match_reason="youtube-direct")


def _absorb(
    folders: OrderedDict[str, PlannedFolder],
    *,
    folder_name: str,
    archive_id: str,
    source_label: str,
    resolved: list[ResolvedTrack],
    unmatched: list[Unmatched],
    skipped_copies: list[SkippedCopy],
) -> None:
    existing = folders.get(folder_name)
    if existing is None:
        folders[folder_name] = PlannedFolder(
            folder_name=folder_name,
            archive_id=archive_id,
            resolved=list(resolved),
            unmatched=list(unmatched),
            merge_note=None,
            skipped_copies=list(skipped_copies),
        )
        return

    # Merge — log it.
    new_resolved = _dedup_merge(existing.resolved, resolved)
    existing.resolved = new_resolved
    existing.unmatched.extend(unmatched)
    existing.skipped_copies.extend(skipped_copies)
    existing.merge_note = (
        (existing.merge_note + " + " if existing.merge_note else "")
        + source_label
    )


def _dedup_merge(
    existing: list[ResolvedTrack], incoming: list[ResolvedTrack]
) -> list[ResolvedTrack]:
    """Dedup by video_id. Spotify-meta entries win over no-meta on conflict."""
    by_id: OrderedDict[str, ResolvedTrack] = OrderedDict(
        (r.video_id, r) for r in existing
    )
    for r in incoming:
        prev = by_id.get(r.video_id)
        if prev is None:
            by_id[r.video_id] = r
            continue
        # Conflict: Spotify wins on metadata.
        if prev.spotify is None and r.spotify is not None:
            by_id[r.video_id] = replace(prev, spotify=r.spotify)
    return list(by_id.values())
