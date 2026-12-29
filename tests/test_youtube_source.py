"""Reading the YouTube playlists when YouTube refuses."""

import pytest

from yt_playlists.backoff import Backoff
from yt_playlists.sources import youtube
from yt_playlists.sources.youtube import YouTubeSource

_LIST = {"id": "PL1", "title": "Deep", "entries": [{"id": "v1", "title": "Bicep - Glue", "duration": 270}]}


@pytest.fixture
def answers(monkeypatch):
    script = []

    class FakeYoutubeDL:
        def __init__(self, opts):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def extract_info(self, url, download):
            answer = script.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

    monkeypatch.setattr(youtube, "YoutubeDL", FakeYoutubeDL)
    return script


def _source(waits, *urls):
    now = [0.0]

    def wait(seconds):
        waits.append(seconds)
        now[0] += seconds

    return YouTubeSource(list(urls), backoff=Backoff(
        "search", pauses_s=(60,), max_wait_s=600, clock=lambda: now[0], wait=wait))


def test_refused_playlist_is_read_after_a_pause(answers):
    waits = []
    answers.extend([Exception("HTTP Error 429: Too Many Requests"), _LIST])
    source = _source(waits, "url1")
    assert [p.folder_name for p in source.discover()] == ["Deep"]
    assert waits == [60] and source.unread == []


def test_half_read_playlist_is_an_error_not_a_short_playlist():
    assert youtube._SCAN_OPTS["extractor_args"]["youtube"]["raise_incomplete_data"] == ["1"]


def test_playlist_that_cannot_be_read_is_reported(answers):
    answers.extend([Exception("The playlist does not exist")] * 2 + [_LIST])
    source = _source([], "gone", "url2")
    assert [p.folder_name for p in source.discover()] == ["Deep"]
    assert source.unread == ["gone"]
