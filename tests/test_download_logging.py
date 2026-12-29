"""What the download phase writes to the run log."""

from pathlib import Path

import pytest
from yt_dlp import YoutubeDL

from yt_playlists import run_log
from yt_playlists.downloader import Downloader, download_backoff
from yt_playlists.folder_download import SongWatch, move_to_library, ydl_opts
from yt_playlists.tracks import PlannedFolder, ResolvedTrack, SpotifyTrackMeta
from yt_playlists.unavailable import UnavailableTracker
from yt_playlists.ydl_logger import YDLLogger


@pytest.fixture
def log_lines(tmp_path):
    path = tmp_path / "run.log"
    run_log.configure(path, run_id="r1", verbose=False)
    yield lambda: [line.split(" ", 3)[3] for line in path.read_text(encoding="utf-8").splitlines()]
    run_log.shutdown()


def _meta(sid):
    return SpotifyTrackMeta(spotify_id=sid, title="T", artist="A", album="", duration_ms=1, explicit=False)


def test_ytdlp_error_names_video_and_spotify_song_and_reaches_listener(log_lines):
    errors = []
    logger = YDLLogger("Deep", on_error=errors.append,
                       spotify_by_video={"abc123XYZ": "sp1"})
    logger.error("ERROR: [youtube] abc123XYZ: Video unavailable")
    assert log_lines() == [
        'ERROR ytdlp context=Deep video=abc123XYZ spotify=sp1 msg="ERROR: [youtube] abc123XYZ: Video unavailable"'
    ]
    assert errors == ["ERROR: [youtube] abc123XYZ: Video unavailable"]


def test_ytdlp_screen_chatter_is_dropped_and_debug_needs_verbose(log_lines):
    logger = YDLLogger("Deep")
    logger.debug("[youtube] abc123XYZ: Downloading webpage")
    logger.debug("[debug] Command-line config: []")
    assert log_lines() == []


def test_only_a_file_that_went_through_every_step_counts_as_saved():
    watch = SongWatch(handle=None, is_stopped=lambda: False)
    watch.start(turn=None)
    for status, step in (("started", "MoveFiles"), ("finished", "FFmpegExtractAudio")):
        watch.on_step({"status": status, "postprocessor": step, "info_dict": {"filepath": "/t/a.mp3"}})
        assert watch.saved_file is None
    watch.on_step({"status": "finished", "postprocessor": "MoveFiles", "info_dict": {"filepath": "/t/a.mp3"}})
    assert watch.saved_file == Path("/t/a.mp3")
    watch.start(turn=None)
    assert watch.saved_file is None


def test_song_with_a_lost_piece_is_not_saved_and_a_preview_is_never_taken(tmp_path):
    # yt-dlp skips a piece it can't get unless told otherwise, and calls the song finished.
    folder = PlannedFolder(folder_name="Deep", archive_id="x", resolved=[])
    opts = ydl_opts(archive=tmp_path / "a.txt", temp_dir=tmp_path, folder=folder, debug=False,
                    watch=SongWatch(handle=None, is_stopped=lambda: False))
    assert opts["skip_unavailable_fragments"] is False
    whole, preview = {"format_id": "hls_aac_160k"}, {"format_id": "http_mp3_0_0_preview"}
    assert _chosen(opts["format"], [preview, whole]) == [whole["format_id"]]
    assert _chosen(opts["format"], [preview]) == []


def _chosen(selector, formats):
    sound = [{**f, "acodec": "mp3", "vcodec": "none", "ext": "mp3", "url": "https://x"} for f in formats]
    with YoutubeDL({"quiet": True}) as ydl:
        choose = ydl.build_format_selector(selector)
        return [f["format_id"] for f in choose({"formats": sound, "has_merged_format": False, "incomplete_formats": False})]


def test_move_reports_final_name_after_collision(tmp_path):
    temp, dest = tmp_path / "temp", tmp_path / "Deep"
    temp.mkdir()
    dest.mkdir()
    (temp / "A - T.mp3").write_bytes(b"new")
    (dest / "A - T.mp3").write_bytes(b"old")
    assert move_to_library(temp / "A - T.mp3", dest) == dest / "A - T (2).mp3"
    assert (dest / "A - T.mp3").read_bytes() == b"old"


def test_queue_logs_known_dead_skips_and_counts(tmp_path, log_lines):
    dead = tmp_path / "dead.txt"
    dead.write_text("dead1\n", encoding="utf-8")
    folder = PlannedFolder(
        folder_name="Deep",
        archive_id="spotify:x",
        resolved=[
            ResolvedTrack("old1", spotify=_meta("sp-old")),
            ResolvedTrack("dead1", spotify=_meta("sp-dead")),
            ResolvedTrack("new1", spotify=None),
        ],
    )
    downloader = Downloader(
        archives_dir=tmp_path / "archives", output_root=tmp_path / "out", dashboard=None,
        unavailable=UnavailableTracker(dead_videos_file=dead), cache=None,
        backoff=download_backoff(on_pause=lambda *_: None),
    )
    archive = downloader._archive_for(folder)
    archive.parent.mkdir(parents=True)
    archive.write_text("youtube old1\n", encoding="utf-8")

    assert downloader._queue(folder) == ["new1"]
    assert log_lines() == [
        "INFO download-skipped folder=Deep video=dead1 spotify=sp-dead reason=known-dead",
        "INFO download-queued folder=Deep new=1 already_downloaded=1 known_dead=1",
    ]


def test_debug_lines_written_when_verbose(tmp_path):
    path = tmp_path / "run.log"
    run_log.configure(path, run_id="r1", verbose=True)
    try:
        YDLLogger("Deep").debug("[debug] yt-dlp version x")
        [line] = path.read_text(encoding="utf-8").splitlines()
        assert line.split(" ", 3)[3] == 'DEBUG ytdlp context=Deep msg="[debug] yt-dlp version x"'
    finally:
        run_log.shutdown()
