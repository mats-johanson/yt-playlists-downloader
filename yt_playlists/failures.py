"""Why YouTube didn't send something, read from yt-dlp's messages.

These are log strings, not an API: yt-dlp passes on YouTube's wording and adds
its own. A message this module doesn't know counts as UNCLEAR, which is safe:
the song is tried once more and then left for the next run.
"""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum


class Failure(StrEnum):
    REFUSED = "refused"                 # YouTube refuses us, whatever we ask for
    NO_CONNECTION = "no-connection"     # the question or the answer got lost on the way
    VIDEO = "video"                     # YouTube answered: this one video can't be had
    UNCLEAR = "unclear"                 # one song's own trouble, unless many fail like this


_REFUSED_PHRASES = (
    "not a bot",                        # "Sign in to confirm you’re not a bot"
    "HTTP Error 429",
    # The request limit. YouTube words it as if the video were unavailable:
    # "Video unavailable. This content isn't available, try again later".
    "isn't available, try again later",
    "isn’t available, try again later",
    "rate-limited by YouTube",
    "captcha challenge",
)
_VIDEO_PHRASES = (
    "Video unavailable",
    "This video is not available",      # also "… from your location due to geo restriction"
    "Private video",
    "has been removed",
    "confirm your age",
    "available in your country",
    "members-only content",
    "this channel's members",
    "this channel’s members",
    "Premieres in",
)
_NO_CONNECTION_PHRASES = (
    "TransportError(",                  # yt-dlp's name for all of these, when it adds the cause
    "ProxyError(",
    "SSLError(",
    "timed out",
    "Connection aborted",
    "Failed to resolve",
    "Failed to establish a new connection",
)
# About one video's formats far more often than a refusal (yt-dlp issues; 2026-08-17).
_FORBIDDEN = "HTTP Error 403"


def failure_in(errors: Sequence[str], warnings: Sequence[str] = ()) -> Failure:
    """Why a video wasn't downloaded. yt-dlp gives some reasons only as a
    warning and then fails with a vague or even misleading error."""
    everything = [*errors, *warnings]
    if _any_in(_REFUSED_PHRASES, everything):
        return Failure.REFUSED
    if _any_in(_VIDEO_PHRASES, errors):
        return Failure.VIDEO
    if _any_in(_NO_CONNECTION_PHRASES, everything):
        return Failure.NO_CONNECTION
    return Failure.UNCLEAR


def failure_without_video(error: str) -> Failure:
    """Why a search or a playlist wasn't answered. A 403 is a refusal here:
    there is no single video it could be about."""
    failure = failure_in([error])
    return Failure.REFUSED if failure is Failure.UNCLEAR and _FORBIDDEN in error else failure


def _any_in(phrases: Sequence[str], messages: Sequence[str]) -> bool:
    return any(phrase in message for phrase in phrases for message in messages)
