"""The id the tool knows an upload by, whichever site it is on.

Matches, download history, dates and the link tag in every MP3 are keyed by this
id, called `video_id` everywhere. A YouTube id stands as it is, so all that was
saved while YouTube was the only site still counts. A SoundCloud track is
"soundcloud:<its number>". No other module looks inside an id.
"""

from __future__ import annotations

import re

_SOUNDCLOUD = "soundcloud:"

_SOUNDCLOUD_PAGE = "https://api.soundcloud.com/tracks/"
_YOUTUBE_PAGE = "https://www.youtube.com/watch?v="

# yt-dlp's message prefix: "[youtube] dQw4w9WgXcQ: Video unavailable". A log string, not
# an API: if its shape ever changes, messages silently stop being tied to their songs.
_IN_MESSAGE_RE = re.compile(r"\[youtube\]\s+(?P<youtube>[A-Za-z0-9_-]{6,}):|\[soundcloud\]\s+(?P<soundcloud>\d+):")


def video_id_of(info: dict) -> str:
    """The id of what yt-dlp describes in a search result, playlist entry or info_dict."""
    site = info.get("extractor_key") or info.get("ie_key") or ""
    return _on_soundcloud(info["id"]) if site.lower() == "soundcloud" else info["id"]


def page_url(video_id: str) -> str:
    """The page yt-dlp downloads it from; also what the MP3's link tag says."""
    if number := _soundcloud_number(video_id):
        return f"{_SOUNDCLOUD_PAGE}{number}"
    return f"{_YOUTUBE_PAGE}{video_id}"


def video_id_in_link(url: str) -> str | None:
    """The other way around; None when the link holds no id."""
    if url.startswith(_SOUNDCLOUD_PAGE):
        return _on_soundcloud(url.removeprefix(_SOUNDCLOUD_PAGE))
    if "v=" not in url:
        return None
    return url.split("v=", 1)[1].split("&", 1)[0] or None


def video_id_in_message(message: str) -> str | None:
    """The upload a yt-dlp error or warning is about, when it names one."""
    match = _IN_MESSAGE_RE.search(message)
    if not match:
        return None
    return match["youtube"] or _on_soundcloud(match["soundcloud"])


def archive_line(video_id: str) -> str:
    """How yt-dlp writes it into a download archive."""
    if number := _soundcloud_number(video_id):
        return f"soundcloud {number}"
    return f"youtube {video_id}"


def _on_soundcloud(number: str) -> str:
    return f"{_SOUNDCLOUD}{number}"


def _soundcloud_number(video_id: str) -> str | None:
    return video_id.removeprefix(_SOUNDCLOUD) if video_id.startswith(_SOUNDCLOUD) else None
