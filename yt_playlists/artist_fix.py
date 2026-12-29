"""Put back the artist an older downloader version overwrote with part of the title.

For a while yt-dlp's MetadataFromField re-read a Spotify song's title
("Submarine - Original Mix") as "Artist - Title" and wrote its first part as
the artist (see postprocessors/spotify_metadata.py). Those files are told by
exactly that: the artist tag is the title's text before " - ". Only these get
the Spotify artist back; any other difference may be the user's own edit.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass

from .local_files import LocalFile
from .tracks import PlannedFolder


@dataclass(frozen=True)
class ArtistFix:
    file: LocalFile
    artist: str              # the Spotify artist to write
    spotify_id: str


def find_artist_fixes(folder: PlannedFolder, files: list[LocalFile]) -> list[ArtistFix]:
    artist_by_video = {video: fields["artist"] for video, fields in folder.info_overrides().items()}
    spotify_by_video = folder.spotify_id_by_video()
    return [
        ArtistFix(f, artist_by_video[f.video_id], spotify_by_video[f.video_id])
        for f in files
        if f.video_id in artist_by_video
        and _artist_is_the_titles_first_part(f)
        and f.artist != artist_by_video[f.video_id]
    ]


def fix_artist(fix: ArtistFix) -> None:
    """Rewrite the artist tag; sound, cover art and every other tag stay as they are.

    Written to a temp file beside the song, then swapped in whole, so an
    interruption leaves the song untouched. The temp name doesn't end in .mp3,
    so a leftover is never taken for a song.
    """
    song = fix.file.path
    temp = song.with_name(f".{song.name}.artist-fix.tmp")
    try:
        subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(song),
             "-map", "0", "-c", "copy", "-map_metadata", "0",
             "-id3v2_version", "3",          # what the downloader writes; ffmpeg's default is 4
             "-metadata", f"artist={fix.artist}", "-f", "mp3", str(temp)],
            capture_output=True, text=True, check=True,
        )
        os.replace(temp, song)
    finally:
        temp.unlink(missing_ok=True)


def _artist_is_the_titles_first_part(f: LocalFile) -> bool:
    return bool(f.artist) and f.title.startswith(f"{f.artist} - ")
