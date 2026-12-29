"""The clean-up step a run ends with: what it changes in the library and logs."""

import subprocess
from datetime import date
from pathlib import Path

import pytest
from rich.console import Console

from yt_playlists import run_log
from yt_playlists.archive import archive_path
from yt_playlists.cleanup import CleanupReport, apply_cleanup, holding_folder, plan_cleanup
from yt_playlists.summary import _render_cleanup
from yt_playlists.tracks import (
    PlannedFolder,
    ResolvedTrack,
    SkippedCopy,
    SpotifyTrackMeta,
    YtCandidate,
)
from yt_playlists.traktor_playlists import path_key


@pytest.fixture
def log_lines(tmp_path):
    path = tmp_path / "run.log"
    run_log.configure(path, run_id="r1", verbose=False)
    yield lambda: [line.split(" ", 3)[3] for line in path.read_text(encoding="utf-8").splitlines()]
    run_log.shutdown()


def _meta(sid, artist, title):
    return SpotifyTrackMeta(spotify_id=sid, title=title, artist=artist, album="", duration_ms=1,
                            explicit=False)


def _mp3(path, video, artist, title):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1",
         "-c:a", "libmp3lame", "-id3v2_version", "3", "-metadata", f"artist={artist}",
         "-metadata", f"title={title}", "-metadata", f"purl=https://www.youtube.com/watch?v={video}",
         str(path)],
        check=True,
    )


@pytest.fixture
def library(tmp_path):
    """DnB as the old downloader versions left it: Philth twice (May name, June name with the
    broken artist), and Special Request once as the Spotify pick, once as the YouTube copy."""
    dnb = tmp_path / "Synced Music" / "DnB"
    _mp3(dnb / "Philth - Submarine (Original Mix).mp3", "v1", "Philth", "Submarine (Original Mix)")
    _mp3(dnb / "Philth - Submarine - Original Mix.mp3", "v1", "Submarine", "Submarine - Original Mix")
    _mp3(dnb / "Special Request - Bunker - Remix.mp3", "v2", "Special Request", "Bunker - Remix")
    _mp3(dnb / "Special Request - Bunker (Remix).mp3", "c2", "Special Request", "Bunker (Remix)")
    folder = PlannedFolder(
        folder_name="DnB", archive_id="spotify:dnb",
        resolved=[
            ResolvedTrack("v1", spotify=_meta("s1", "Philth", "Submarine - Original Mix")),
            ResolvedTrack("v2", spotify=_meta("s2", "Special Request", "Bunker - Remix")),
        ],
        skipped_copies=[SkippedCopy(video=YtCandidate(video_id="c2", title="Bunker (Remix)"),
                                    spotify=_meta("s2", "Special Request", "Bunker - Remix"))],
    )
    archives = tmp_path / "archives"
    archives.mkdir()
    archive_path(archives, "DnB", "spotify:dnb").write_text("youtube v1\nyoutube v2\nyoutube c2\n",
                                                            encoding="utf-8")
    return tmp_path, folder


def test_moves_doubles_out_fixes_artists_and_logs_each(library, log_lines):
    root, folder = library
    output_root, held = root / "Synced Music", root / "held"

    plans = plan_cleanup([folder], output_root=output_root, traktor_playlist_keys=set())
    report = apply_cleanup(plans, output_root=output_root, holding_dir=held,
                           archives_dir=root / "archives")

    assert sorted(p.name for p in (output_root / "DnB").iterdir()) == [
        "Philth - Submarine - Original Mix.mp3", "Special Request - Bunker - Remix.mp3",
    ]
    assert sorted(p.name for p in (held / "DnB").iterdir()) == [
        "Philth - Submarine (Original Mix).mp3", "Special Request - Bunker (Remix).mp3",
    ]
    assert (len(report.moved), len(report.fixed), report.failures) == (2, 1, 0)
    lines = log_lines()
    assert sum(line.startswith("INFO double-moved folder=DnB ") for line in lines) == 2
    assert any('why=two-uploads' in line and 'video=c2' in line for line in lines)
    assert [line for line in lines if line.startswith("INFO artist-fixed")] == [
        'INFO artist-fixed folder=DnB spotify=s1 video=v1 '
        'file="Philth - Submarine - Original Mix.mp3" was=Submarine now=Philth'
    ]
    # A second run finds nothing more to do.
    again = plan_cleanup([folder], output_root=output_root, traktor_playlist_keys=set())
    assert all(not p.doubles and not p.artist_fixes for p in again)


def test_file_in_a_traktor_playlist_stays(library):
    root, folder = library
    output_root = root / "Synced Music"
    may_file = output_root / "DnB" / "Philth - Submarine (Original Mix).mp3"

    [plan] = plan_cleanup([folder], output_root=output_root,
                          traktor_playlist_keys={path_key(may_file)})

    assert may_file not in {d.file.path for d in plan.doubles}
    assert output_root / "DnB" / "Philth - Submarine - Original Mix.mp3" in {
        d.file.path for d in plan.doubles
    }


def test_failed_moves_are_logged_and_the_rest_carry_on(library, log_lines):
    root, folder = library
    output_root, held = root / "Synced Music", root / "held"
    held.mkdir()
    (held / "DnB").write_bytes(b"")   # a file where the folder's holding folder should go

    plans = plan_cleanup([folder], output_root=output_root, traktor_playlist_keys=set())
    report = apply_cleanup(plans, output_root=output_root, holding_dir=held,
                           archives_dir=root / "archives")

    assert (len(report.moved), report.failures, len(report.fixed)) == (0, 2, 1)
    assert sum(line.startswith("WARNING double-move-failed folder=DnB ") for line in log_lines()) == 2
    assert len(list((output_root / "DnB").iterdir())) == 4   # nothing lost


def test_holding_folder_inside_the_library_is_refused(library):
    root, folder = library
    output_root = root / "Synced Music"
    plans = plan_cleanup([folder], output_root=output_root, traktor_playlist_keys=set())
    with pytest.raises(ValueError, match="inside"):
        apply_cleanup(plans, output_root=output_root, holding_dir=output_root / "_Removed",
                      archives_dir=root / "archives")


def test_holding_folder_is_dated_and_named_after_the_library():
    assert holding_folder(Path("/Users/me/Music"), Path("/x/Synced Music"), date(2026, 12, 4)) == Path(
        "/Users/me/Music/_Removed from Synced Music 2026-12-04"
    )


# --- what the end-of-run summary says ---


def _summary(report):
    console = Console(record=True, width=300)
    _render_cleanup(console, report, Path("logs/yt-playlists.log"), "r1")
    return console.export_text()


def test_summary_counts_moved_files_per_folder_and_names_the_holding_folder(library):
    root, folder = library
    output_root, held = root / "Synced Music", root / "held"
    report = apply_cleanup(
        plan_cleanup([folder], output_root=output_root, traktor_playlist_keys=set()),
        output_root=output_root, holding_dir=held, archives_dir=root / "archives",
    )
    text = _summary(report)
    assert f"2 song file(s) were in a folder twice; the extra ones were moved to {held}:" in text
    assert "DnB: 2" in text
    assert "grep 'run=r1 [A-Z]* double-moved ' logs/yt-playlists.log" in text
    assert "Fixed the artist tag of 1 song(s)" in text


def test_summary_says_nothing_changed_while_traktor_was_open():
    text = _summary(CleanupReport(Path("/held"), traktor_open=True))
    assert "Traktor is open" in text and "run again" in text
