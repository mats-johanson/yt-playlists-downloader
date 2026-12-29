"""One id per upload, whichever site it is on."""

import pytest

from yt_playlists import uploads

_YOUTUBE = "BBv1t8MYFyM"
_SOUNDCLOUD = "soundcloud:850508830"


def test_youtube_ids_stay_as_they_were_before_there_was_another_site():
    assert uploads.video_id_of({"id": _YOUTUBE, "ie_key": "Youtube"}) == _YOUTUBE
    assert uploads.video_id_of({"id": _YOUTUBE}) == _YOUTUBE
    assert uploads.page_url(_YOUTUBE) == "https://www.youtube.com/watch?v=BBv1t8MYFyM"
    assert uploads.archive_line(_YOUTUBE) == "youtube BBv1t8MYFyM"


def test_soundcloud_ids_name_the_site():
    assert uploads.video_id_of({"id": "850508830", "ie_key": "Soundcloud"}) == _SOUNDCLOUD         # search result
    assert uploads.video_id_of({"id": "850508830", "extractor_key": "Soundcloud"}) == _SOUNDCLOUD  # download
    assert uploads.archive_line(_SOUNDCLOUD) == "soundcloud 850508830"


@pytest.mark.parametrize("video_id", [_YOUTUBE, _SOUNDCLOUD])
def test_link_leads_back_to_the_id(video_id):
    assert uploads.video_id_in_link(uploads.page_url(video_id)) == video_id


@pytest.mark.parametrize(("url", "video_id"), [
    ("https://www.youtube.com/watch?v=BBv1t8MYFyM&list=PL1", _YOUTUBE),
    ("https://example.com/song", None),
    ("https://soundcloud.com/label/song", None),
    ("", None),
])
def test_id_in_other_links(url, video_id):
    assert uploads.video_id_in_link(url) == video_id


@pytest.mark.parametrize(("message", "video_id"), [
    ("ERROR: [youtube] BBv1t8MYFyM: Video unavailable", _YOUTUBE),
    ("ERROR: [soundcloud] 850508830: This video is DRM protected", _SOUNDCLOUD),
    ("ERROR: unable to download video data: HTTP Error 403: Forbidden", None),
])
def test_id_in_a_yt_dlp_message(message, video_id):
    assert uploads.video_id_in_message(message) == video_id


@pytest.mark.parametrize("video_id", [_YOUTUBE, _SOUNDCLOUD])
def test_yt_dlp_agrees_on_the_page_and_the_history_line(video_id):
    # yt-dlp writes the history itself; if it spelled a line differently, songs would download again and again.
    from yt_dlp import YoutubeDL
    with YoutubeDL({"quiet": True}) as ydl:
        [ie] = [ie for key, ie in ydl._ies.items() if key != "Generic" and ie.suitable(uploads.page_url(video_id))]
        site_id = uploads.archive_line(video_id).split()[1]
        assert ydl._make_archive_id({"id": site_id, "extractor_key": ie.ie_key()}) == uploads.archive_line(video_id)
