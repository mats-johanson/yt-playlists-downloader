"""The names downloaded songs get, shared by the downloader and the doubles cleanup."""

from pathlib import Path

from yt_playlists.file_names import FILE_NAME_TEMPLATE, file_names_for, next_available_name
from yt_playlists.folder_download import SongWatch, ydl_opts
from yt_playlists.tracks import PlannedFolder


def test_names_match_what_a_download_gets():
    names = file_names_for({
        "v1": {"artist": "High Contrast, BOP", "title": "Passion - BOP Remix"},
        "v2": {"artist": "Hu?", "title": "Kosmos"},   # yt-dlp swaps characters files can't hold
    })
    assert names == {
        "v1": "High Contrast, BOP - Passion - BOP Remix.mp3",
        "v2": "Hu？ - Kosmos.mp3",
    }


def test_downloader_saves_under_the_shared_template(tmp_path):
    folder = PlannedFolder(folder_name="Deep", archive_id="x")
    opts = ydl_opts(archive=tmp_path / "a.txt", temp_dir=tmp_path, watch=SongWatch(None, lambda: False),
                    folder=folder, debug=False)
    assert opts["outtmpl"] == str(tmp_path / FILE_NAME_TEMPLATE)


def test_asking_again_is_left_to_us(tmp_path):
    opts = ydl_opts(archive=tmp_path / "a.txt", temp_dir=tmp_path, watch=SongWatch(None, lambda: False),
                    folder=PlannedFolder(folder_name="Deep", archive_id="x"), debug=False)
    assert (opts["retries"], opts["fragment_retries"], opts["extractor_retries"]) == (0, 0, 0)


def test_next_available_name_counts_up_past_taken_names(tmp_path):
    (tmp_path / "A - T.mp3").write_bytes(b"")
    (tmp_path / "A - T (2).mp3").write_bytes(b"")
    assert next_available_name(tmp_path / "A - T.mp3") == tmp_path / "A - T (3).mp3"
    assert next_available_name(tmp_path / "B - T.mp3") == Path(tmp_path / "B - T.mp3")
