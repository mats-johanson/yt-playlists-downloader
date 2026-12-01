"""The run log: line shape, rotation at startup, and what reaches the terminal."""

import logging
import re

import pytest

from yt_playlists import run_log

_LINE = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d run=(?P<run>\S+) (?P<level>[A-Z]+) (?P<body>.*)$")
_LOG = logging.getLogger("yt_playlists.test")


@pytest.fixture(autouse=True)
def _detach_run_log():
    yield
    run_log.shutdown()


def _lines(path):
    return path.read_text(encoding="utf-8").splitlines()


# --- field formatting --------------------------------------------------------


def test_plain_tokens_stay_bare_and_numbers_are_short():
    assert run_log.format_fields(status="cache-hit", video="H_ZqNo3ak-c", songs=27, score=85.926) == (
        "status=cache-hit video=H_ZqNo3ak-c songs=27 score=85.9"
    )


def test_text_with_spaces_or_quotes_is_quoted_and_keeps_accents():
    assert run_log.format_fields(playlist="Krissu 2023", title='Say "Hi"', folder="Lõpulood") == (
        'playlist="Krissu 2023" title="Say \\"Hi\\"" folder=Lõpulood'
    )


def test_control_characters_are_escaped():
    assert run_log.format_fields(msg="\x1b[0;31mERROR:\x1b[0m bad\r\nnext") == (
        'msg="\\u001b[0;31mERROR:\\u001b[0m bad\\r\\nnext"'
    )


def test_missing_value_is_a_dash():
    assert run_log.format_fields(video=None) == "video=-"


# --- the file ----------------------------------------------------------------


def test_event_line_carries_time_run_level_and_fields(tmp_path):
    log = tmp_path / "logs" / "run.log"
    run_log.configure(log, run_id="20261201-220305", verbose=False)
    run_log.event(_LOG, "scanned", source="spotify", playlist="Krissu 2023", songs=12)
    [line] = _lines(log)
    m = _LINE.match(line)
    assert m and m["run"] == "20261201-220305" and m["level"] == "INFO"
    assert m["body"] == 'scanned source=spotify playlist="Krissu 2023" songs=12'


def test_debug_events_only_when_verbose(tmp_path):
    log = tmp_path / "run.log"
    run_log.configure(log, run_id="r1", verbose=False)
    run_log.event(_LOG, "ytdlp", level=logging.DEBUG, msg="noise")
    run_log.configure(log, run_id="r2", verbose=True)
    run_log.event(_LOG, "ytdlp", level=logging.DEBUG, msg="detail")
    assert [_LINE.match(line)["run"] for line in _lines(log)] == ["r2"]


def test_configuring_twice_does_not_duplicate_lines(tmp_path):
    log = tmp_path / "run.log"
    run_log.configure(log, run_id="r1", verbose=False)
    run_log.configure(log, run_id="r1", verbose=False)
    run_log.event(_LOG, "scanned")
    assert len(_lines(log)) == 1


def test_rotates_only_when_a_run_starts(tmp_path):
    log = tmp_path / "run.log"
    log.write_text("x" * 200 + "\n", encoding="utf-8")
    run_log.configure(log, run_id="r1", verbose=False, max_bytes=100, backups=2)
    for _ in range(50):  # far past max_bytes within this run
        run_log.event(_LOG, "resolved", status="cache-hit")
    assert (tmp_path / "run.log.1").read_text(encoding="utf-8") == "x" * 200 + "\n"
    assert not (tmp_path / "run.log.2").exists()
    assert len(_lines(log)) == 50


def test_other_libraries_are_labelled(tmp_path):
    log = tmp_path / "run.log"
    run_log.configure(log, run_id="r1", verbose=False)
    logging.getLogger("spotipy.client").warning("Retrying in %s s", 3)
    [line] = _lines(log)
    assert _LINE.match(line)["body"] == 'lib=spotipy.client msg="Retrying in 3 s"'


def test_crash_traceback_stays_on_one_line(tmp_path):
    log = tmp_path / "run.log"
    run_log.configure(log, run_id="r1", verbose=False)
    try:
        raise ValueError("boom")
    except ValueError:
        run_log.event(_LOG, "crashed", level=logging.ERROR, exc_info=True)
    [line] = _lines(log)  # traceback newlines escaped, not written
    body = _LINE.match(line)["body"]
    assert body.startswith('crashed exc="Traceback') and "ValueError: boom" in body


# --- the terminal ------------------------------------------------------------


def test_other_libraries_warnings_still_reach_the_terminal(tmp_path, capsys):
    # spotipy prints the Spotify sign-in link this way when no browser opens.
    run_log.configure(tmp_path / "run.log", run_id="r1", verbose=False)
    logging.getLogger("spotipy.oauth2").error("Please navigate here: https://accounts.example/x")
    assert "Please navigate here: https://accounts.example/x" in capsys.readouterr().err


def test_own_events_stay_off_the_terminal(tmp_path, capsys):
    run_log.configure(tmp_path / "run.log", run_id="r1", verbose=False)
    run_log.event(_LOG, "ytdlp", level=logging.ERROR, msg="video failed")
    assert capsys.readouterr().err == ""
