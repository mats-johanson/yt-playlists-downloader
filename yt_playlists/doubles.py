"""Song files a library folder holds twice, and moving the extra ones out.

Older versions of the downloader left two kinds of doubles behind:

- the same YouTube video saved twice, under its YouTube title and under the
  Spotify name, because the Spotify rewrite started new download archives;
- a YouTube-playlist upload of a song the Spotify playlist already has,
  downloaded before the planner learned to skip such copies.

Both are told from this run's plan, never from file names: a song's files are
the files of its Spotify pick, plus those of the planner's skipped copies of it
that are as long as the pick's file (`config.DOUBLES_MAX_LENGTH_GAP_S`). A
YouTube-only song has no plan entry to say which file is current, so it is left
alone. Of a song's files, one stays: one in a Traktor playlist if there is
one, else the Spotify pick's file with the name a download gets today. Files
in a Traktor playlist never move. The rest go to a holding folder, never deleted.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from . import config
from .archive import forget
from .file_names import next_available_name
from .local_files import LocalFile
from .tracks import PlannedFolder
from .traktor_playlists import path_key


class Why(Enum):
    """Why a file is a double of the one kept; the run log's `why=` value."""

    DOWNLOADED_TWICE = "downloaded-twice"   # the very same video, saved twice
    TWO_UPLOADS = "two-uploads"             # the Spotify song's video and another upload of it


@dataclass(frozen=True)
class Double:
    file: LocalFile          # moved out
    kept: LocalFile          # the song's file that stays
    why: Why
    spotify_id: str
    song_video: str          # the video the Spotify song downloads from


def find_doubles(
    folder: PlannedFolder,
    files: list[LocalFile],
    *,
    file_names: dict[str, str],
    in_traktor_playlist: Callable[[LocalFile], bool],
) -> list[Double]:
    """Files to move out of `folder`. `file_names`: `{video id: name a download gets today}`."""
    by_video: dict[str, list[LocalFile]] = {}
    for f in files:
        if f.video_id:
            by_video.setdefault(f.video_id, []).append(f)
    copy_videos = _copy_videos_by_song_video(folder)

    doubles: list[Double] = []
    for song_video, spotify_id in folder.spotify_id_by_video().items():
        own = by_video.get(song_video, [])
        copies = [
            f
            for video in copy_videos.get(song_video, [])
            for f in by_video.get(video, [])
            if _as_long_as_one_of(f, own)
        ]
        song_files = own + copies
        if len(song_files) > 1:
            keep = _file_to_keep(song_files, song_video, file_names.get(song_video), in_traktor_playlist)
            doubles += [
                Double(f, keep, _why(f, keep), spotify_id, song_video)
                for f in song_files
                if f is not keep and not in_traktor_playlist(f)
            ]
    return doubles


def move_out(double: Double, *, holding_dir: Path, archive: Path) -> Path:
    """Move the file into `holding_dir/<its folder>/`; return where it went.

    A moved-out YouTube-playlist copy is also dropped from the folder's
    download archive: if its Spotify song ever leaves the playlist, the
    planner stops skipping it and it downloads again. The Spotify song's own
    video stays archived, or the next run would download it again.
    """
    source = double.file.path
    dest = next_available_name(holding_dir / source.parent.name / source.name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), str(dest))
    if double.file.video_id != double.song_video:
        forget(archive, [double.file.video_id])
    return dest


def _copy_videos_by_song_video(folder: PlannedFolder) -> dict[str, list[str]]:
    video_by_spotify_id = folder.video_by_spotify_id()
    out: dict[str, list[str]] = {}
    for copy in folder.skipped_copies:
        song_video = video_by_spotify_id.get(copy.spotify.spotify_id)
        if song_video:
            out.setdefault(song_video, []).append(copy.video.video_id)
    return out


def _as_long_as_one_of(f: LocalFile, others: list[LocalFile]) -> bool:
    return f.duration_s is not None and any(
        o.duration_s is not None and abs(f.duration_s - o.duration_s) <= config.DOUBLES_MAX_LENGTH_GAP_S
        for o in others
    )


def _file_to_keep(
    song_files: list[LocalFile],
    song_video: str,
    today_name: str | None,
    in_traktor_playlist: Callable[[LocalFile], bool],
) -> LocalFile:
    # `max` keeps the first of equals; files arrive in name order, so the choice is stable.
    return max(song_files, key=lambda f: (
        in_traktor_playlist(f),
        f.video_id == song_video,
        today_name is not None and path_key(f.path.name) == path_key(today_name),
    ))


def _why(moved: LocalFile, kept: LocalFile) -> Why:
    return Why.DOWNLOADED_TWICE if moved.video_id == kept.video_id else Why.TWO_UPLOADS
