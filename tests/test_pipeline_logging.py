"""What the resolve and plan phases write to the run log."""

import io

import pytest
from rich.console import Console

from yt_playlists import run_log
from yt_playlists.backoff import NoAnswer
from yt_playlists.discovery_dates import DiscoveryDates
from yt_playlists.match_cache import MatchCache
from yt_playlists.overrides import Overrides
from yt_playlists.pipeline import Pipeline, _log_plan, _TrackResolver, _UnmatchedList
from yt_playlists.sources import DiscoveredPlaylist
from yt_playlists.tracks import (
    Candidate,
    PlannedFolder,
    ResolvedTrack,
    SkippedCopy,
    SpotifyTrackMeta,
    UnresolvedTrack,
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


def _no_search(query, n):
    raise AssertionError(f"searched for {query}")


def _resolver(tmp_path, overrides_toml="", *, search=_no_search, find_on_soundcloud=lambda track: None, unavailable=None):
    (tmp_path / "overrides.toml").write_text(overrides_toml, encoding="utf-8")
    return _TrackResolver(
        cache=MatchCache(tmp_path / "cache.json"),
        overrides=Overrides(tmp_path / "overrides.toml"),
        unmatched=_UnmatchedList(tmp_path / "unmatched.txt"),
        unavailable=unavailable or UnavailableTracker(),
        search=search,
        find_on_soundcloud=find_on_soundcloud,
    )


def test_override_resolution_line(tmp_path, log_lines):
    _resolver(tmp_path, '"sp-glue" = "vid-pinned"\n').resolve_one(_GLUE, [])
    assert log_lines() == [
        'INFO resolved status=override spotify=sp-glue video=vid-pinned score=- '
        'artist=Bicep title=Glue reason="user override"'
    ]


def test_cache_hit_resolution_line(tmp_path, log_lines):
    MatchCache(tmp_path / "cache.json").put(ResolvedTrack("vid-cached", spotify=_GLUE, match_score=91.25))
    _resolver(tmp_path).resolve_one(_GLUE, [])
    assert log_lines() == [
        "INFO resolved status=cache-hit spotify=sp-glue video=vid-cached score=91.2 "
        "artist=Bicep title=Glue reason=cache"
    ]


def test_song_youtube_would_not_search_for_is_not_called_unmatched(tmp_path, log_lines):
    def refused(query, n):
        raise NoAnswer("YouTube keeps refusing searches")

    result = _resolver(tmp_path, search=refused).resolve_one(_GLUE, [])
    assert not result.searched
    assert log_lines() == [
        "WARNING resolved status=not-searched spotify=sp-glue video=- score=- "
        'artist=Bicep title=Glue reason="YouTube keeps refusing searches"'
    ]
    assert not (tmp_path / "unmatched.txt").exists()
    assert MatchCache(tmp_path / "cache.json").get("sp-glue") is None


def test_longer_version_is_not_taken_while_soundcloud_does_not_answer(tmp_path):
    # Taken now it would be saved, and the right one never looked for again.
    def refused(track):
        raise NoAnswer("SoundCloud keeps refusing")

    longer = Candidate("full", "Bicep - Glue", duration_s=400)
    result = _resolver(tmp_path, search=lambda q, n: [longer], find_on_soundcloud=refused).resolve_one(_GLUE, [])
    assert not result.searched
    assert MatchCache(tmp_path / "cache.json").get("sp-glue") is None


def test_saved_longer_version_gives_way_to_the_right_upload_in_the_users_own_playlist(tmp_path):
    saved = ResolvedTrack("full", spotify=_GLUE, length_s=400)
    MatchCache(tmp_path / "cache.json").put(saved)
    own = [Candidate("right", "Bicep - Glue", duration_s=270)]
    assert _resolver(tmp_path).resolve_one(_GLUE, []).video_id == "full"
    assert _resolver(tmp_path).resolve_one(_GLUE, own).video_id == "right"
    assert _resolver(tmp_path).resolve_one(_GLUE, []).video_id == "right"


def test_dead_video_in_the_users_own_playlist_is_not_picked(tmp_path):
    dead = tmp_path / "dead.txt"
    dead.write_text("gone\n")
    own = [Candidate("gone", "Bicep - Glue", duration_s=270)]
    resolver = _resolver(tmp_path, search=lambda q, n: [], unavailable=UnavailableTracker(dead_videos_file=dead))
    assert not isinstance(resolver.resolve_one(_GLUE, own), ResolvedTrack)


def test_song_in_several_playlists_is_looked_up_once(tmp_path, monkeypatch):
    pipeline = Pipeline(
        console=Console(file=io.StringIO()), spotify_tag="", youtube_urls=[],
        cache=MatchCache(tmp_path / "cache.json"), overrides=Overrides(tmp_path / "none.toml"),
        unavailable=UnavailableTracker(), discovery_dates=DiscoveryDates(tmp_path / "dates.json"),
        unmatched_log=tmp_path / "unmatched.txt",
    )
    asked = []
    monkeypatch.setattr(pipeline._resolver, "_search", lambda q, n: asked.append(q) or [])
    monkeypatch.setattr(pipeline._resolver, "_find_on_soundcloud", lambda track: None)
    playlists = [
        DiscoveredPlaylist(folder_name=n, archive_id=n, source_label=n, tracks=[UnresolvedTrack(spotify=_GLUE)])
        for n in ("Deep", "Cool")
    ]
    resolved = pipeline.resolve_spotify(playlists, [])
    assert [len(unmatched) for _, _, unmatched in resolved] == [1, 1]
    assert len(asked) == len(set(asked))
    assert len((tmp_path / "unmatched.txt").read_text().splitlines()) == 1


def test_known_dead_video_is_never_matched_again(tmp_path):
    dead = tmp_path / "dead.txt"
    dead.write_text("gone\n")
    found = [Candidate("gone", "Bicep - Glue", duration_s=270), Candidate("alive", "Bicep - Glue", duration_s=272)]
    result = _resolver(
        tmp_path, search=lambda q, n: found, unavailable=UnavailableTracker(dead_videos_file=dead),
    ).resolve_one(_GLUE, [])
    assert result.video_id == "alive"


def test_plan_lines_name_folder_counts_and_each_skipped_copy(log_lines):
    folder = PlannedFolder(
        folder_name="Deep",
        archive_id="spotify:x",
        resolved=[ResolvedTrack("v1", spotify=_GLUE), ResolvedTrack("v2", spotify=None)],
        merge_note="youtube:Deep",
        skipped_copies=[SkippedCopy(
            video=Candidate("v3", "Bicep - Glue (Official Audio)", duration_s=271), spotify=_GLUE,
        )],
    )
    _log_plan(folder)
    assert log_lines() == [
        "INFO planned folder=Deep songs=2 from_spotify=1 from_youtube=1 unmatched=0 "
        "copies_skipped=1 merged=youtube:Deep",
        'INFO copy-skipped folder=Deep spotify=sp-glue video=v3 '
        'video_title="Bicep - Glue (Official Audio)" artist=Bicep title=Glue',
    ]


def test_ctrl_c_ends_the_waiting_of_the_other_searches(tmp_path, monkeypatch):
    pipeline = Pipeline(
        console=Console(file=io.StringIO()), spotify_tag="[DJ]", youtube_urls=[],
        cache=MatchCache(tmp_path / "cache.json"), overrides=Overrides(tmp_path / "overrides.toml"),
        unavailable=UnavailableTracker(), discovery_dates=DiscoveryDates(tmp_path / "dates.json"),
        unmatched_log=tmp_path / "unmatched.txt",
    )

    def interrupted(song, own_uploads):
        raise KeyboardInterrupt

    monkeypatch.setattr(pipeline, "_resolve_safely", interrupted)
    playlist = DiscoveredPlaylist(
        folder_name="Deep", archive_id="spotify:x", source_label="spotify:Deep", tracks=[UnresolvedTrack(spotify=_GLUE)],
    )
    with pytest.raises(KeyboardInterrupt):
        pipeline.resolve_spotify([playlist], [])
    assert pipeline._backoff.is_stopped and pipeline._soundcloud_backoff.is_stopped
