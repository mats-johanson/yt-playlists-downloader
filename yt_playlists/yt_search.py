"""yt-dlp's `ytsearchN:` extractor wrapped to return matcher-ready candidates.

Uses `extract_flat="in_playlist"` so we get flat metadata (id, title, duration,
uploader) per candidate without a full info fetch each. Detail fetch only on
the eventual winner during the download phase.

"YouTube has nothing" and "YouTube didn't answer" are different: the first is an
empty list, the second a `NoAnswer`. YouTube refuses searches for a while after
many of them; matching a whole library from nothing can get there, and without
the difference every song after that point would be reported unmatched.
"""

from __future__ import annotations

import logging

from yt_dlp import YoutubeDL

from .backoff import Backoff, NoAnswer, ask
from .run_log import event
from .tracks import YtCandidate
from .ydl_logger import YDLLogger

_log = logging.getLogger(__name__)

_SEARCH_OPTS = {
    "extract_flat": "in_playlist",
    "quiet": True,
    "color": "never",          # messages go to the run log, not a terminal
    "noprogress": True,
    "skip_download": True,
    "force_ipv4": True,
    "extractor_args": {"youtube": {
        "player_client": ["default", "web_embedded"],
        # Without this, a reply with its results missing looks like "nothing found".
        "raise_incomplete_data": ["1"],
    }},
}


class YouTubeSearch:
    """`search(query, n)` for all matcher workers of one run; they wait together
    (`backoff`) when YouTube doesn't answer. Raises NoAnswer when it never answers."""

    def __init__(self, backoff: Backoff):
        self._backoff = backoff

    def __call__(self, query: str, n: int) -> list[YtCandidate]:
        return ask(self._backoff, query, lambda: _search_logged(query, n))


def _search_logged(query: str, n: int) -> list[YtCandidate]:
    try:
        return _search_once(query, n)
    except Exception as e:
        event(_log, "search-failed", level=logging.WARNING, query=query, error=str(e))
        raise


def _search_once(query: str, n: int) -> list[YtCandidate]:
    with YoutubeDL({**_SEARCH_OPTS, "logger": YDLLogger(f"search: {query}")}) as ydl:
        info = ydl.extract_info(f"ytsearch{n}:{query}", download=False)
    if info is None:
        raise NoAnswer("YouTube sent an empty reply")
    return [
        YtCandidate.from_flat_entry(entry)
        for entry in info.get("entries") or []
        if entry and entry.get("id")
    ]
