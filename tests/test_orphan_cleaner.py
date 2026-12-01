"""--clean-orphans: which download histories it resets, and the record it leaves."""

import io

import pytest
from rich.console import Console

from yt_playlists import run_log
from yt_playlists.orphan_cleaner import clean_orphans


@pytest.fixture
def log_lines(tmp_path):
    path = tmp_path / "run.log"
    run_log.configure(path, run_id="r1", verbose=False)
    yield lambda: [line.split(" ", 3)[3] for line in path.read_text(encoding="utf-8").splitlines()]
    run_log.shutdown()


def _setup(tmp_path):
    archives, output = tmp_path / "archives", tmp_path / "Synced Music"
    archives.mkdir()
    # Real archive names: "<folder>__<sanitized playlist id>.txt".
    (archives / "Deep__spotify_3AtFQB72Bz0C4cc4uU7BHh.txt").write_text("youtube a\nyoutube b\n", encoding="utf-8")
    (archives / "Gone__youtube_PLxyz.txt").write_text("youtube c\n", encoding="utf-8")
    (output / "Deep").mkdir(parents=True)
    (output / "Deep" / "A - T.mp3").touch()
    return archives, output


def test_keeps_history_of_folders_that_still_have_songs(tmp_path, log_lines):
    archives, output = _setup(tmp_path)
    assert clean_orphans(Console(file=io.StringIO()), archives, output) == 1
    assert (archives / "Deep__spotify_3AtFQB72Bz0C4cc4uU7BHh.txt").read_text(encoding="utf-8") != ""
    assert (archives / "Gone__youtube_PLxyz.txt").read_text(encoding="utf-8") == ""


def test_each_reset_history_is_logged(tmp_path, log_lines):
    archives, output = _setup(tmp_path)
    clean_orphans(Console(file=io.StringIO()), archives, output)
    assert log_lines() == ["INFO archive-emptied folder=Gone archive=Gone__youtube_PLxyz.txt entries=1"]
