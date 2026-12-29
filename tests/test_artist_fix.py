"""Putting back the artist an old downloader version replaced with the title's first part."""

import json
import subprocess
from pathlib import Path

from yt_playlists.artist_fix import ArtistFix, find_artist_fixes, fix_artist
from yt_playlists.local_files import LocalFile, scan_folder
from yt_playlists.tracks import PlannedFolder, ResolvedTrack, SpotifyTrackMeta

LIB = Path("/lib/DnB")


def _folder(**artist_by_video):
    return PlannedFolder(
        folder_name="DnB", archive_id="spotify:x",
        resolved=[
            ResolvedTrack(video, spotify=SpotifyTrackMeta(
                spotify_id=f"s-{video}", title="Submarine - Original Mix", artist=artist,
                album="", duration_ms=1, explicit=False,
            ))
            for video, artist in artist_by_video.items()
        ],
    )


def _file(video, artist, title="Submarine - Original Mix"):
    return LocalFile(path=LIB / f"{video}.mp3", video_id=video, artist=artist, title=title,
                     duration_s=300.0)


def test_artist_that_is_the_titles_first_part_gets_the_spotify_artist():
    broken = _file("v1", artist="Submarine")
    assert find_artist_fixes(_folder(v1="Philth"), [broken]) == [
        ArtistFix(file=broken, artist="Philth", spotify_id="s-v1"),
    ]


def test_other_artist_differences_are_left_alone():
    files = [
        _file("v1", artist="Philth"),                       # already right
        _file("v2", artist="Djrum", title="Space Race"),    # spelled differently, maybe on purpose
        _file("v3", artist="Submarine"),                    # a YouTube-only song: no Spotify artist
        _file(None, artist="Submarine"),                    # a file the downloader didn't make
    ]
    assert find_artist_fixes(_folder(v1="Philth", v2="DjRUM"), files) == []


def _probe(path):
    out = subprocess.run(
        ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams",
         str(path)],
        capture_output=True, text=True, check=True,
    ).stdout
    return json.loads(out)


def _sound(path):
    return subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-map", "0:a", "-c", "copy",
         "-f", "md5", "-"],
        capture_output=True, text=True, check=True,
    ).stdout


def test_fix_rewrites_only_the_artist_in_place(tmp_path):
    song = tmp_path / "Philth - Submarine - Original Mix.mp3"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1",
         "-c:a", "libmp3lame", "-id3v2_version", "3",
         "-metadata", "artist=Submarine", "-metadata", "title=Submarine - Original Mix",
         "-metadata", "album=Sessions", "-metadata", "purl=https://www.youtube.com/watch?v=v1",
         str(song)],
        check=True,
    )
    sound_before = _sound(song)
    [scanned] = scan_folder(tmp_path)

    fix_artist(ArtistFix(file=scanned, artist="Philth", spotify_id="s1"))

    tags = _probe(song)["format"]["tags"]
    assert tags["artist"] == "Philth"
    assert (tags["title"], tags["album"]) == ("Submarine - Original Mix", "Sessions")
    assert tags["purl"] == "https://www.youtube.com/watch?v=v1"
    assert song.read_bytes()[:4] == b"ID3\x03"          # still ID3v2.3, as the downloader writes
    assert _sound(song) == sound_before
    assert [p.name for p in tmp_path.iterdir()] == [song.name]   # no temp file left behind
