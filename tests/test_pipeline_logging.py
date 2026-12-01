"""What the resolve and plan phases write to the run log."""

import pytest

from yt_playlists import run_log
from yt_playlists.match_cache import MatchCache
from yt_playlists.overrides import Overrides
from yt_playlists.pipeline import _log_plan, _TrackResolver, _UnmatchedList
from yt_playlists.tracks import (
    PlannedFolder,
    ResolvedTrack,
    SkippedCopy,
    SpotifyTrackMeta,
    YtCandidate,
)
from yt_playlists.unavailable import UnavailableTracker

_GLUE = SpotifyTrackMeta(
    spotify_id="sp-glue", title="Glue", artist="Bicep", album="", duration_ms=270_000, explicit=False,
)


@pytest.fixture
def log_lines(tmp_path):
    path = tmp_path / "run.log"
    run_log.configure(path, run_id="r1", verbose=False)
    yield lambda: [line.split(" ", 3)[3] for line in path.read_text(encoding="utf-8").splitlines()]
    run_log.shutdown()


def _resolver(tmp_path, overrides_toml=""):
    (tmp_path / "overrides.toml").write_text(overrides_toml, encoding="utf-8")
    return _TrackResolver(
        cache=MatchCache(tmp_path / "cache.json"),
        overrides=Overrides(tmp_path / "overrides.toml"),
        unmatched=_UnmatchedList(tmp_path / "unmatched.txt"),
        unavailable=UnavailableTracker(),
    )


def test_override_resolution_line(tmp_path, log_lines):
    _resolver(tmp_path, '"sp-glue" = "vid-pinned"\n').resolve_one(_GLUE)
    assert log_lines() == [
        'INFO resolved status=override spotify=sp-glue video=vid-pinned score=- '
        'artist=Bicep title=Glue reason="user override"'
    ]


def test_cache_hit_resolution_line(tmp_path, log_lines):
    MatchCache(tmp_path / "cache.json").put(ResolvedTrack("vid-cached", spotify=_GLUE, match_score=91.25))
    _resolver(tmp_path).resolve_one(_GLUE)
    assert log_lines() == [
        "INFO resolved status=cache-hit spotify=sp-glue video=vid-cached score=91.2 "
        "artist=Bicep title=Glue reason=cache"
    ]


def test_plan_lines_name_folder_counts_and_each_skipped_copy(log_lines):
    folder = PlannedFolder(
        folder_name="Deep",
        archive_id="spotify:x",
        resolved=[ResolvedTrack("v1", spotify=_GLUE), ResolvedTrack("v2", spotify=None)],
        merge_note="youtube:Deep",
        skipped_copies=[SkippedCopy(
            video=YtCandidate("v3", "Bicep - Glue (Official Audio)", duration_s=271), spotify=_GLUE,
        )],
    )
    _log_plan(folder)
    assert log_lines() == [
        "INFO planned folder=Deep songs=2 from_spotify=1 from_youtube=1 unmatched=0 "
        "copies_skipped=1 merged=youtube:Deep",
        'INFO copy-skipped folder=Deep spotify=sp-glue video=v3 '
        'video_title="Bicep - Glue (Official Audio)" artist=Bicep title=Glue',
    ]
