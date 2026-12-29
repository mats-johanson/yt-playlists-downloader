"""Finding a song on SoundCloud, with a scripted yt-dlp."""

import pytest
from yt_dlp.utils import DownloadError

from yt_playlists import config, soundcloud
from yt_playlists.backoff import Backoff, NoAnswer
from yt_playlists.soundcloud import SoundCloud
from yt_playlists.tracks import SpotifyTrackMeta

_PJ = SpotifyTrackMeta(
    spotify_id="sp-pj", title="Everything In Its Right Place (House) [Extended]", artist="PJ", album="",
    duration_ms=218_800, explicit=False,
)
_WANNA = SpotifyTrackMeta(
    spotify_id="sp-wanna", title="Wanna", artist="Catchment", album="", duration_ms=204_250, explicit=False,
)
_PLAYS = {"format_id": "hls_aac_160k"}
# Captured 2026-12-29 from yt-dlp, except the 403.
_DRM = DownloadError("ERROR: [soundcloud] 1: This video is DRM protected")
_BLOCKED = DownloadError(
    "ERROR: [soundcloud] This video is not available from your location due to geo restriction"
)
_ONLY_A_PREVIEW = DownloadError("ERROR: [soundcloud] 1: Requested format is not available. Use --list-formats for a list")
_NO_FORMATS = DownloadError("ERROR: [soundcloud] 1: No video formats found!; please report this issue")
_FORBIDDEN = DownloadError("ERROR: [soundcloud] 1: Unable to download JSON metadata: HTTP Error 403: Forbidden")
_LIMIT = DownloadError("ERROR: [soundcloud] 1: Unable to download JSON metadata: HTTP Error 429: Too Many Requests")


def _track(number, title, uploader, seconds):
    return {"id": str(number), "ie_key": "Soundcloud", "title": title, "uploader": uploader, "duration": seconds}


_PJ_UPLOAD = _track(7, "Everything In Its Right Place (House) [Extended]", "shokravee", 218.795)


@pytest.fixture
def site(monkeypatch):
    """`site.found`: every search's results; `site.pages[number]`: what opening a track gives, once or again and again."""

    class Site:
        found: list[dict] = []
        pages: dict[str, object] = {}
        asked: list[str] = []

    class FakeYoutubeDL:
        def __init__(self, opts):
            assert opts["format"] == config.AUDIO_FORMAT    # or what plays here may not download

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def extract_info(self, url, download):
            assert not download
            Site.asked.append(url)
            answer = {"entries": Site.found} if url.startswith("scsearch") else Site.pages.get(url.rsplit("/", 1)[1], _PLAYS)
            if isinstance(answer, list):
                answer = answer.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

    Site.found, Site.pages, Site.asked = [], {}, []
    monkeypatch.setattr(soundcloud, "YoutubeDL", FakeYoutubeDL)
    return Site


def _find(track):
    return SoundCloud(Backoff("soundcloud", pauses_s=(0,), max_wait_s=1)).find(track)


def test_upload_with_the_songs_exact_title_and_length_is_found(site):
    # Real case: the uploader isn't the artist, and nothing says so.
    site.found = [_PJ_UPLOAD]
    assert _find(_PJ).video_id == "soundcloud:7"


def test_upload_naming_the_artist_may_say_more(site):
    song = SpotifyTrackMeta("sp-l", "Passengers", "Lakür", "", 489_000, False)
    site.found = [_track(8, "B2. Lakur - Passengers [JOULE010]", "SAN-ÂRTE", 489.541)]
    assert _find(song).video_id == "soundcloud:8"


@pytest.mark.parametrize("upload", [
    _track(1, "I Just Wanna Dance", "Somebody", 204.3),             # another song: nobody named, more words
    _track(1, "Wanna", "Somebody", 209),                            # nobody named, not quite as long
    _track(1, "Catchment - Wanna", "SubSoul", 342),                 # the longer version
    _track(1, "Catchment - Wanna (Kink Remix)", "SubSoul", 204),
    _track(1, "Catchment - Wanna", "SubSoul", 30),                  # what SoundCloud lists for paid tracks
])
def test_anything_but_the_exact_recording_is_left(site, upload):
    site.found = [upload]
    assert _find(_WANNA) is None


@pytest.mark.parametrize("page", [_DRM, _BLOCKED, _ONLY_A_PREVIEW, _NO_FORMATS, _FORBIDDEN])
def test_track_that_does_not_play_is_passed_over(site, page):
    site.found = [_track(1, "Catchment - Wanna", "SubSoul", 204), _track(2, "Catchment - Wanna", "Other", 205)]
    site.pages["1"] = page
    assert _find(_WANNA).video_id == "soundcloud:2"


def test_track_that_does_not_play_is_opened_once(site):
    site.found, site.pages["7"] = [_PJ_UPLOAD], _DRM
    assert _find(_PJ) is None
    assert [url for url in site.asked if url.endswith("/7")] == ["https://api.soundcloud.com/tracks/7"]


def test_track_that_opens_with_an_empty_reply_is_not_picked(site):
    site.found, site.pages["7"] = [_PJ_UPLOAD], None
    with pytest.raises(NoAnswer, match="empty reply"):
        _find(_PJ)


def test_refusal_is_waited_out(site):
    site.found = [_PJ_UPLOAD]
    site.pages["7"] = [_LIMIT, _PLAYS]
    assert _find(_PJ).video_id == "soundcloud:7"


def test_no_answer_is_not_the_same_as_not_found(site):
    site.found = [_PJ_UPLOAD]
    site.pages["7"] = _LIMIT
    with pytest.raises(NoAnswer):
        _find(_PJ)


def test_searches_are_not_worded_for_youtubes_automatic_channels(site):
    _find(_PJ)
    assert site.asked == [
        "scsearch10:PJ Everything In Its Right Place (House) [Extended]",
        "scsearch10:PJ Everything In Its Right Place",
    ]
