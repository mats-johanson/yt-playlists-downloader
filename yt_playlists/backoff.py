"""Waiting when YouTube or SoundCloud doesn't answer, shared by all threads that ask it something.

Every question to the site is one `turn()`. When the site refuses, or the
connection is gone, everyone stops asking for a while. Then one turn goes ahead
as a test while the others still wait: if it is answered, all carry on; if not,
the next pause is longer. After the last pause, or `max_wait_s` of waiting in
one run, `turn()` raises `GaveUp` and what is left waits for the next run.

A song that fails for an unclear reason pauses nobody. Only many different ones
in a row do, once: that is usually a yt-dlp problem, which no waiting cures.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from typing import TypeVar

from . import config
from .failures import Failure, failure_without_video
from .run_log import event

_log = logging.getLogger(__name__)

_TEST_POLL_S = 0.5      # how often waiting threads look whether the test is over

T = TypeVar("T")


class NoAnswer(Exception):
    """The site didn't answer, so nothing is known about what was asked."""


class GaveUp(NoAnswer):
    """Waited as long as one run may, and it didn't help."""

    def __init__(self, failure: Failure):
        super().__init__(f"gave up waiting ({failure})")
        self.failure = failure


class Stopped(NoAnswer):
    """The user stopped the run."""

    def __init__(self) -> None:
        super().__init__("the run was stopped")


class Turn:
    """Permission to ask the site once. Say how it goes as soon as that is known."""

    def __init__(self, backoff: Backoff, round_: int):
        self._backoff = backoff
        self.round = round_         # how many pauses came before it

    def answered(self) -> None:
        self._backoff._answered(self)

    def failed(self, failure: Failure, subject: str) -> None:
        """subject: the song or question, to tell many failing from one failing often."""
        if failure is Failure.VIDEO:
            self.answered()
        else:
            self._backoff._failed(self, failure, subject)


class Tries:
    """How often one song or question is asked for again."""

    _LIMIT = {
        Failure.VIDEO: 1,
        Failure.UNCLEAR: config.TRIES_WHEN_UNCLEAR,
        Failure.NO_CONNECTION: config.TRIES_WITHOUT_CONNECTION,
    }

    def __init__(self) -> None:
        self._failed: Counter[Failure] = Counter()

    def again_after(self, failure: Failure) -> bool:
        if failure is Failure.REFUSED:
            return True             # not the song's fault; the Backoff decides when it's enough
        self._failed[failure] += 1
        return self._failed[failure] < self._LIMIT[failure]


class Backoff:
    def __init__(
        self,
        what: str,
        *,
        pauses_s: Sequence[float],
        max_wait_s: float,
        reconnect_pauses_s: Sequence[float] = config.RECONNECT_PAUSES_S,
        unclear_in_a_row: int = config.UNCLEAR_FAILURES_THAT_STOP,
        pace_after_refusal_s: float = 0.0,
        on_pause: Callable[[float, Failure], None] = lambda seconds, failure: None,
        clock: Callable[[], float] = time.monotonic,
        wait: Callable[[float], object] | None = None,
    ):
        """what: names the log lines ("search" → `search-paused`).
        unclear_in_a_row: so many different songs failing, with no answer between, stop everyone.
        pace_after_refusal_s: least time between two turns once the site has refused."""
        self._what = what
        self._pauses_s = {
            Failure.REFUSED: pauses_s,
            Failure.NO_CONNECTION: reconnect_pauses_s,
            Failure.UNCLEAR: pauses_s[:1],
        }
        self._max_wait_s = max_wait_s
        self._unclear_in_a_row = unclear_in_a_row
        self._pace_s = pace_after_refusal_s
        self._on_pause = on_pause
        self._clock = clock
        self._stopped = threading.Event()
        self._wait = wait or self._stopped.wait

        self._lock = threading.Lock()
        self._round = 0
        self._next_turn_at = 0.0
        self._pause_to_announce: Failure | None = None
        self._pauses_in_a_row: Counter[Failure] = Counter()
        self._waited_s = 0.0
        self._gave_up: Failure | None = None
        self._refused_before = False
        self._unclear: set[str] = set()         # since the last answer or pause
        self._ever_unclear: set[str] = set()    # a song failing again is no new sign of trouble
        self._needs_test = False
        self._tester: Turn | None = None

    @property
    def is_stopped(self) -> bool:
        return self._stopped.is_set()

    def stop(self) -> None:
        """End any pause now and let nobody ask any more (Ctrl-C)."""
        self._stopped.set()

    @contextmanager
    def turn(self) -> Iterator[Turn]:
        """Wait until the site may be asked, then hold the turn while asking."""
        turn = self._wait_for_turn()
        try:
            yield turn
        finally:
            with self._lock:
                self._end_test(turn)

    def _wait_for_turn(self) -> Turn:
        while True:
            with self._lock:
                if self.is_stopped:
                    raise Stopped
                if self._gave_up:
                    raise GaveUp(self._gave_up)
                remaining = self._next_turn_at - self._clock()
                if remaining <= 0 and self._tester is None:
                    return self._grant_turn()
                to_announce, self._pause_to_announce = self._pause_to_announce, None
            if to_announce:     # by the first who has to wait: no use telling if nobody does
                event(_log, f"{self._what}-paused", level=logging.WARNING, seconds=round(remaining), why=to_announce)
                self._on_pause(remaining, to_announce)
            self._wait(remaining if remaining > 0 else _TEST_POLL_S)

    # The methods below are called with the lock held, except the two a Turn calls.

    def _grant_turn(self) -> Turn:
        turn = Turn(self, self._round)
        self._pause_to_announce = None
        if self._refused_before:
            self._next_turn_at = self._clock() + self._pace_s
        if self._needs_test:
            self._tester = turn
        return turn

    def _end_test(self, turn: Turn) -> None:
        if self._tester is turn:
            self._tester = None

    def _answered(self, turn: Turn) -> None:
        with self._lock:
            if turn.round != self._round:
                return      # asked before the current pause: old news
            self._end_test(turn)
            self._needs_test = False
            self._pauses_in_a_row.clear()
            self._unclear.clear()

    def _failed(self, turn: Turn, failure: Failure, subject: str) -> None:
        with self._lock:
            if turn.round != self._round:
                return
            if failure is Failure.UNCLEAR:
                if not self._too_many_unclear(subject):
                    return
                if self._pauses_in_a_row[Failure.REFUSED]:
                    failure = Failure.REFUSED       # most likely still the same refusal
            self._round += 1
            self._unclear.clear()
            self._needs_test = True
            pause = self._next_pause(failure)
            if pause is None:
                self._gave_up = failure
            else:
                self._start_pause(pause, failure)
        if pause is None:
            event(_log, f"{self._what}-given-up", level=logging.WARNING, why=failure)

    def _too_many_unclear(self, subject: str) -> bool:
        if subject not in self._ever_unclear:
            self._ever_unclear.add(subject)
            self._unclear.add(subject)
        return len(self._unclear) >= self._unclear_in_a_row

    def _next_pause(self, failure: Failure) -> float | None:
        """Seconds, or None when there is no more waiting in this run."""
        pauses_s, taken = self._pauses_s[failure], self._pauses_in_a_row[failure]
        budget_s = self._max_wait_s - self._waited_s
        if taken >= len(pauses_s) or budget_s <= 0:
            return None
        return min(pauses_s[taken], budget_s)

    def _start_pause(self, seconds: float, failure: Failure) -> None:
        self._pauses_in_a_row[failure] += 1
        self._waited_s += seconds
        self._next_turn_at = self._clock() + seconds
        self._pause_to_announce = failure
        if failure is Failure.REFUSED:
            self._refused_before = True


def ask(backoff: Backoff, question: str, fetch: Callable[[], T]) -> T:
    """What `fetch` gets from the site for a search or a playlist, asked again as
    often as `Tries` allows. Raises NoAnswer when that doesn't help."""
    tries = Tries()
    while True:
        with backoff.turn() as turn:
            try:
                result = fetch()
            except Exception as e:  # noqa: BLE001 — yt-dlp raises many types; all mean "no answer"
                error = e
            else:
                turn.answered()
                return result
            failure = failure_without_video(str(error))
            turn.failed(failure, question)
        if not tries.again_after(failure):
            raise NoAnswer(str(error)) from error
