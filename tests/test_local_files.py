"""Reading what the downloader wrote into each MP3."""

import subprocess

import pytest

from yt_playlists.local_files import scan_folder, video_id_from_purl


@pytest.mark.parametrize(("url", "video_id"), [
    ("https://www.youtube.com/watch?v=BBv1t8MYFyM", "BBv1t8MYFyM"),
    ("https://www.youtube.com/watch?v=BBv1t8MYFyM&list=PL1", "BBv1t8MYFyM"),
    ("https://example.com/song", None),
    ("", None),
])
def test_video_id_from_purl(url, video_id):
    assert video_id_from_purl(url) == video_id


def _mp3(path, **tags):
    metadata = [arg for key, value in tags.items() for arg in ("-metadata", f"{key}={value}")]
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1",
         "-c:a", "libmp3lame", "-id3v2_version", "3", *metadata, str(path)],
        check=True,
    )


def test_scan_reads_link_tags_and_length_of_mp3s_in_the_folder_only(tmp_path):
    _mp3(tmp_path / "A - T.mp3", artist="A", title="T", purl="https://www.youtube.com/watch?v=abc")
    _mp3(tmp_path / "Hand added.mp3")
    (tmp_path / "sub").mkdir()
    _mp3(tmp_path / "sub" / "Nested.mp3")
    (tmp_path / ".A - T.mp3.artist-fix.tmp").write_bytes(b"left by an interrupted fix")

    files = {f.path.name: f for f in scan_folder(tmp_path)}

    assert set(files) == {"A - T.mp3", "Hand added.mp3"}
    song = files["A - T.mp3"]
    assert (song.video_id, song.artist, song.title) == ("abc", "A", "T")
    assert song.duration_s == pytest.approx(1.0, abs=0.1)
    assert files["Hand added.mp3"].video_id is None


def test_scan_of_a_missing_folder_is_empty(tmp_path):
    assert scan_folder(tmp_path / "gone") == []
