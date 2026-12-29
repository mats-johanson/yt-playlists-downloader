"""Telling apart why YouTube didn't send something, from yt-dlp's real wording."""

import pytest

from yt_playlists.failures import Failure, failure_in, failure_without_video

_RATE_LIMIT = (
    "ERROR: [youtube] abc123DEF45: Video unavailable. This content isn't available, try again later. The current "
    "session has been rate-limited by YouTube for up to an hour. It is recommended to use `-t sleep`"
)


@pytest.mark.parametrize("message", [
    "Sign in to confirm you're not a bot",
    "ERROR: [youtube] abc123DEF45: Sign in to confirm you’re not a bot.",
    "HTTP Error 429: Too Many Requests",
    _RATE_LIMIT,
    "Video unavailable. This content isn’t available, try again later",
    "Watch on YouTube. YouTube is requiring a captcha challenge before playback",
])
def test_refusals(message):
    assert failure_in([message]) is Failure.REFUSED


# Captured 2026-12-29 from yt-dlp with no name lookup, a silent server and a dropped connection.
@pytest.mark.parametrize("message", [
    "[youtube] a: Unable to download API page: HTTPSConnection(host='www.youtube.com', port=443): Failed to resolve "
    "'www.youtube.com' ([Errno 8] nodename nor servname provided, or not known) (caused by TransportError(\"…\"))",
    "unable to download video data: HTTPSConnectionPool(host='x.googlevideo.com', port=443): Read timed out.",
    "unable to download video data: ('Connection aborted.', ConnectionResetError(54, 'Connection reset by peer'))",
    "('Unable to connect to proxy', NewConnectionError(\"…: Failed to establish a new connection: [Errno 61]\"))",
])
def test_no_connection(message):
    assert failure_in([message]) is Failure.NO_CONNECTION


@pytest.mark.parametrize("message", [
    "Video unavailable",
    "This video is not available",
    "Private video. Sign in if you've been granted access to this video",
    "Sign in to confirm your age. This video may be inappropriate for some users.",
    "The uploader has not made this video available in your country",
    "This video is not available from your location due to geo restriction",
    "Join this channel to get access to members-only content like this video, and other exclusive perks.",
    "Premieres in 3 hours",
])
def test_problem_of_the_video_itself(message):
    assert failure_in([message]) is Failure.VIDEO


# Captured 2026-12-29.
@pytest.mark.parametrize("message", [
    "ERROR: [soundcloud] 897564652: This video is DRM protected",
    "ERROR: [soundcloud] 1: Unable to download JSON metadata: HTTP Error 404: Not Found (caused by <HTTPError 404: "
    "Not Found>)",
    "ERROR: [soundcloud] 329480093: Requested format is not available. Use --list-formats for a list of available formats",
])
def test_soundcloud_track_that_is_protected_gone_or_only_a_preview(message):
    assert failure_in([message]) is Failure.VIDEO


@pytest.mark.parametrize("message", [
    "ERROR: [youtube] abc123DEF45: This video is DRM protected",     # YouTube says so of any video at times
    "unable to download video data: HTTP Error 403: Forbidden",
    "Requested format is not available",
    "The page needs to be reloaded.",
    "HTTP Error 500: Internal Server Error",
    "Postprocessing: Conversion failed!",
])
def test_anything_else_is_unclear(message):
    assert failure_in([message]) is Failure.UNCLEAR


def test_refusal_given_only_as_a_warning_explains_a_vague_or_misleading_error():
    warning = ["Unable to download webpage: HTTP Error 429: Too Many Requests"]
    assert failure_in(["Failed to extract any player response"], warning) is Failure.REFUSED
    assert failure_in(["Video unavailable. This video is not available"], warning) is Failure.REFUSED


def test_problem_of_the_video_wins_over_a_connection_warning():
    assert failure_in(["Private video"], ["Read timed out."]) is Failure.VIDEO


def test_only_the_error_says_what_is_wrong_with_the_video():
    # One of yt-dlp's clients may warn that the video is unavailable to it while another gets it.
    assert failure_in(["Read timed out."], ["Video unavailable"]) is Failure.NO_CONNECTION


def test_nothing_saved_without_a_word_is_unclear():
    assert failure_in([]) is Failure.UNCLEAR


def test_403_is_a_refusal_when_no_video_is_involved():
    assert failure_without_video("ERROR: [soundcloud:search] a: HTTP Error 403: Forbidden") is Failure.REFUSED
    assert failure_without_video("HTTP Error 403: Forbidden") is Failure.REFUSED
    assert failure_without_video("Read timed out.") is Failure.NO_CONNECTION
    assert failure_without_video("The playlist does not exist") is Failure.UNCLEAR
