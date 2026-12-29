"""Waiting when YouTube doesn't answer: when, how long, who tests, and when it ends."""

import threading
import time

import pytest

from yt_playlists.backoff import Backoff, GaveUp, NoAnswer, Stopped, ask
from yt_playlists.failures import Failure

REFUSED, OFFLINE, UNCLEAR = Failure.REFUSED, Failure.NO_CONNECTION, Failure.UNCLEAR


class Clock:
    """Time that only moves when somebody waits."""

    def __init__(self):
        self.now, self.waits = 0.0, []

    def wait(self, seconds):
        assert len(self.waits) < 100, "waiting forever"
        self.waits.append(seconds)
        self.now += seconds


def _backoff(clock, *, pauses_s=(60, 120), reconnect_pauses_s=(1, 2, 3), max_wait_s=10_000, **kw):
    return Backoff("search", pauses_s=pauses_s, reconnect_pauses_s=reconnect_pauses_s, max_wait_s=max_wait_s,
                   unclear_in_a_row=3, clock=lambda: clock.now, wait=clock.wait, **kw)


def _ask_for(backoff, *results):
    """One turn per result: "ok", a Failure, or the name of a song that fails for an unclear reason."""
    for result in results:
        with backoff.turn() as turn:
            if result == "ok":
                turn.answered()
            elif isinstance(result, Failure):
                turn.failed(result, "song")
            else:
                turn.failed(UNCLEAR, result)


def test_no_waiting_while_youtube_answers():
    clock = Clock()
    _ask_for(_backoff(clock, pace_after_refusal_s=10), *["ok"] * 5)
    assert clock.waits == []


def test_pauses_get_longer_while_refused_and_then_it_gives_up():
    clock, told = Clock(), []
    backoff = _backoff(clock, on_pause=lambda *news: told.append(news))
    _ask_for(backoff, *[REFUSED] * 3)
    with pytest.raises(GaveUp) as gave_up:
        _ask_for(backoff, "ok")
    assert clock.waits == [60, 120]
    assert told == [(60, REFUSED), (120, REFUSED)]
    assert gave_up.value.failure is REFUSED


def test_an_answer_starts_the_pauses_over_however_often_the_limit_returns():
    clock = Clock()
    _ask_for(_backoff(clock), *[REFUSED, "ok"] * 5)
    assert clock.waits == [60] * 5


def test_last_pause_is_cut_to_what_one_run_may_wait():
    clock = Clock()
    backoff = _backoff(clock, max_wait_s=150)
    with pytest.raises(GaveUp):
        _ask_for(backoff, *[REFUSED, "ok"] * 5)
    assert clock.waits == [60, 60, 30]


def test_songs_are_spaced_out_only_after_a_refusal():
    clock = Clock()
    backoff = _backoff(clock, pace_after_refusal_s=10)
    _ask_for(backoff, "ok", OFFLINE, "ok", "ok")
    assert clock.waits == [1]
    _ask_for(backoff, REFUSED, "ok", "ok", "ok")
    assert clock.waits == [1, 60, 10, 10]


def test_lost_connection_starts_with_short_waits():
    clock = Clock()
    backoff = _backoff(clock)
    _ask_for(backoff, OFFLINE, OFFLINE, "ok", OFFLINE, "ok")
    assert clock.waits == [1, 2, 1]


def test_lost_connection_does_not_use_up_the_waits_for_a_refusal():
    clock = Clock()
    _ask_for(_backoff(clock), OFFLINE, OFFLINE, OFFLINE, REFUSED, "ok")
    assert clock.waits == [1, 2, 3, 60]


def test_songs_with_their_own_problem_never_pause_the_others():
    clock = Clock()
    _ask_for(_backoff(clock), "a", "b", "ok", "c", "d", "ok", "e", "e", "e", "ok")
    assert clock.waits == []


def test_a_song_that_already_failed_says_nothing_new():
    clock = Clock()
    _ask_for(_backoff(clock), "a", "ok", "b", "ok", "c", "ok", *"abcabc")
    assert clock.waits == []


def test_many_songs_failing_in_a_row_pause_once_then_it_gives_up():
    clock = Clock()
    backoff = _backoff(clock)
    _ask_for(backoff, *"abcdef")
    with pytest.raises(GaveUp) as gave_up:
        _ask_for(backoff, "ok")
    assert clock.waits == [60]
    assert gave_up.value.failure is UNCLEAR


def test_failures_right_after_a_refusal_are_waited_out_like_one():
    clock = Clock()
    _ask_for(_backoff(clock), REFUSED, *"abc", "ok")
    assert clock.waits == [60, 120]


def test_a_question_asked_before_the_pause_does_not_count_after_it():
    clock = Clock()
    backoff = _backoff(clock)
    with backoff.turn() as slow:
        _ask_for(backoff, REFUSED)
        slow.failed(REFUSED, "slow")      # the same block, noticed twice
    _ask_for(backoff, REFUSED, "ok")
    assert clock.waits == [60, 120]


def test_nobody_is_told_of_a_pause_nobody_waits_for():
    told = []
    _ask_for(_backoff(Clock(), on_pause=lambda *news: told.append(news)), "ok", REFUSED)
    assert told == []


def test_a_pause_that_passed_unnoticed_is_not_announced_later():
    clock, told = Clock(), []
    backoff = _backoff(clock, pace_after_refusal_s=10, on_pause=lambda *news: told.append(news))
    _ask_for(backoff, REFUSED)
    clock.now += 60
    _ask_for(backoff, "ok", "ok")
    assert (clock.waits, told) == ([10], [])


def _threads(n, work):
    threads = [threading.Thread(target=work, daemon=True) for _ in range(n)]
    for t in threads:
        t.start()
    return threads


def test_after_a_pause_one_asks_first_and_its_answer_lets_everyone_go_on_together():
    backoff = Backoff("search", pauses_s=(0.05,), max_wait_s=10)
    _ask_for(backoff, REFUSED)
    asking, before_the_answer = [], []
    all_asking = threading.Barrier(6)

    def work():
        with backoff.turn() as turn:
            asking.append(1)
            if len(asking) == 1:
                time.sleep(0.2)
                before_the_answer.append(len(asking))
                turn.answered()         # still busy with its song: the others needn't wait for that
            all_asking.wait(timeout=5)  # only passes when all six hold a turn at once

    for t in _threads(6, work):
        t.join(timeout=6)
    assert before_the_answer == [1]
    assert len(asking) == 6 and not all_asking.broken


def test_a_crash_while_testing_lets_another_one_test():
    clock = Clock()
    backoff = _backoff(clock)
    _ask_for(backoff, REFUSED)
    with pytest.raises(ValueError), backoff.turn():
        raise ValueError
    _ask_for(backoff, "ok")


def test_stop_wakes_whoever_is_waiting():
    waiting, ended = threading.Event(), []
    backoff = Backoff("search", pauses_s=(3600,), max_wait_s=3600, on_pause=lambda *news: waiting.set())
    _ask_for(backoff, REFUSED)

    def work():
        with pytest.raises(Stopped):
            _ask_for(backoff, "ok")
        ended.append(1)

    [thread] = _threads(1, work)
    assert waiting.wait(timeout=5)
    backoff.stop()
    thread.join(timeout=5)
    assert ended == [1]


# --- ask: one question until YouTube answers it --------------------------------


def _script(*answers):
    answers = list(answers)

    def fetch():
        answer = answers.pop(0)
        if isinstance(answer, str) and answer.startswith("!"):
            raise RuntimeError(answer[1:])
        return answer

    return fetch


def test_ask_waits_out_a_refusal():
    clock = Clock()
    assert ask(_backoff(clock), "q", _script("!HTTP Error 403: Forbidden", "found")) == "found"
    assert clock.waits == [60]


def test_ask_waits_for_the_connection():
    clock = Clock()
    assert ask(_backoff(clock), "q", _script("!Read timed out.", "!Read timed out.", "found")) == "found"
    assert clock.waits == [1, 2]


def test_ask_tries_an_unclear_failure_once_more_without_waiting():
    clock = Clock()
    assert ask(_backoff(clock), "q", _script("!strange", "found")) == "found"
    with pytest.raises(NoAnswer, match="strange"):
        ask(_backoff(clock), "q", _script("!strange", "!strange"))
    assert clock.waits == []


def test_one_question_that_always_times_out_ends():
    clock = Clock()
    with pytest.raises(NoAnswer):
        ask(_backoff(clock, reconnect_pauses_s=(1,) * 50), "q", _script(*["!Read timed out."] * 50))
    assert len(clock.waits) < 10
