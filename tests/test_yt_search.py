"""What the YouTube search does when YouTube refuses to answer."""

import pytest
from yt_dlp.utils import DownloadError

from yt_playlists import yt_search
from yt_playlists.backoff import Backoff, NoAnswer
from yt_playlists.yt_search import YouTubeSearch

_REFUSED = DownloadError("query page 1: Unable to download API page: HTTP Error 403: Forbidden")
_BROKEN = DownloadError("Unable to download API page: timed out")
_FOUND = {"entries": [{"id": "v1", "title": "Bicep - Glue", "duration": 270}]}


@pytest.fixture
def youtube(monkeypatch):
    """Script YouTube's answers; an exception in the list is raised."""
    answers, asked = [], []

    class FakeYoutubeDL:
        def __init__(self, opts):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def extract_info(self, url, download):
            asked.append(url)
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

    monkeypatch.setattr(yt_search, "YoutubeDL", FakeYoutubeDL)
    return answers, asked


def _search():
    return YouTubeSearch(Backoff("search", pauses_s=(0,), max_wait_s=1))


def test_returns_candidates(youtube):
    answers, asked = youtube
    answers.append(_FOUND)
    assert [c.video_id for c in _search()("Bicep Glue", 10)] == ["v1"]
    assert asked == ["ytsearch10:Bicep Glue"]


def test_no_results_is_an_answer_not_an_error(youtube):
    youtube[0].append({"entries": []})
    assert _search()("XX0000000000", 1) == []


def test_refused_search_is_asked_again(youtube):
    youtube[0].extend([_REFUSED, _FOUND])
    assert _search()("Bicep Glue", 10)


def test_search_youtube_never_answers_is_an_error(youtube):
    youtube[0].extend([_REFUSED, _REFUSED])
    search = _search()
    with pytest.raises(NoAnswer):
        search("Bicep Glue", 10)
    with pytest.raises(NoAnswer):
        search("Bicep Opal", 10)
    assert len(youtube[1]) == 2     # the second song didn't bother YouTube again


def test_other_failure_is_tried_once_more_then_reported(youtube):
    youtube[0].extend([_BROKEN, _FOUND, _BROKEN, _BROKEN])
    search = _search()
    assert search("a", 10)
    with pytest.raises(NoAnswer):
        search("b", 10)


def test_empty_reply_is_no_answer(youtube):
    youtube[0].extend([None, None])
    with pytest.raises(NoAnswer):
        _search()("a", 10)


def test_reply_without_its_results_is_an_error_not_nothing_found():
    assert yt_search._SEARCH_OPTS["extractor_args"]["youtube"]["raise_incomplete_data"] == ["1"]
