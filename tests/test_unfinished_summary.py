"""What the user is told about songs the next run has to pick up."""

import io
from pathlib import Path

import pytest
from rich.console import Console

from yt_playlists.dashboard import pause_announcer
from yt_playlists.failures import Failure
from yt_playlists.outcomes import OutcomeReason, PlaylistOutcome
from yt_playlists.summary import render_longer_versions, render_unfinished
from yt_playlists.tracks import PlannedFolder, ResolvedTrack, SpotifyTrackMeta


def _shown(render):
    out = io.StringIO()
    render(Console(file=out, width=400))
    return out.getvalue()


def _summary(*outcomes, unread=()):
    return _shown(lambda c: render_unfinished(c, list(outcomes), list(unread), Path("run.log"), "r1"))


def _gave_up(failure):
    return PlaylistOutcome("Deep", 3, OutcomeReason.GAVE_UP, songs_left=7, gave_up=failure)


def test_nothing_to_say_when_all_went_well():
    assert _summary(PlaylistOutcome("Deep", 3, OutcomeReason.DONE)) == ""


@pytest.mark.parametrize(("failure", "says", "does_not_say"), [
    (Failure.REFUSED, "limit", "deno"),
    (Failure.NO_CONNECTION, "internet", "deno"),
    (Failure.UNCLEAR, "deno", "limit"),
])
def test_songs_left_come_with_the_right_reason(failure, says, does_not_say):
    text = _summary(_gave_up(failure), _gave_up(failure))
    assert "14 song(s)" in text
    assert says in text and does_not_say not in text


def test_folder_that_could_not_be_saved_is_named():
    text = _summary(PlaylistOutcome("Cool", 1, OutcomeReason.ERROR, songs_left=2))
    assert "Cool" in text and "2 song(s)" in text


def test_failed_songs_and_unread_playlists_are_listed():
    text = _summary(PlaylistOutcome("Deep", 3, OutcomeReason.DONE, songs_failed=2), unread=["https://y/list=PL1"])
    assert "2 song(s)" in text and "https://y/list=PL1" in text


@pytest.mark.parametrize(("seconds", "failure", "says"), [
    (300, Failure.REFUSED, ("YouTube asked us to slow down", "5 min")),
    (10, Failure.NO_CONNECTION, ("internet", "10 s")),
    (300, Failure.UNCLEAR, ("in a row", "5 min")),
])
def test_a_wait_says_why_and_how_long(seconds, failure, says):
    text = _shown(lambda c: pause_announcer(c, "YouTube")(seconds, failure))
    assert all(part in text for part in says)


def test_a_wait_for_soundcloud_does_not_blame_youtube():
    text = _shown(lambda c: pause_announcer(c, "SoundCloud")(60, Failure.REFUSED))
    assert "SoundCloud asked us to slow down" in text and "YouTube" not in text


def test_songs_that_came_longer_are_named_once_with_both_lengths():
    def song(title, length_s):
        spotify = SpotifyTrackMeta(title, title, "Jeigo", "", 232_258, False)
        return ResolvedTrack("v", spotify=spotify, length_s=length_s)

    folders = [PlannedFolder(name, "x", resolved=[song("FS Melody", 435), song("Other", 233)]) for name in ("Deep", "Cool")]
    text = _shown(lambda c: render_longer_versions(c, folders))
    assert text.count("Jeigo — FS Melody (7:15 instead of 3:52)") == 1
    assert "Other" not in text
    assert _shown(lambda c: render_longer_versions(c, [])) == ""
