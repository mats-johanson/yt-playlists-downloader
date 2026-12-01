"""yt-dlp's `ytsearchN:` extractor wrapped to return matcher-ready candidates.

Uses `extract_flat="in_playlist"` so we get flat metadata (id, title, duration,
uploader) per candidate without a full info fetch each. Detail fetch only on
the eventual winner during the download phase.

A shared `UnavailableTracker` short-circuits the search if a global YouTube
bot-block has already been observed. Without that hook, the download phase's
circuit-breaker would still let 487 ytsearch calls fan out during resolve and
each one would burn through 5 candidates worth of failing extraction, badly
polluting the match cache with `Unmatched` rows.
"""

from __future__ import annotations

import logging

from yt_dlp import YoutubeDL

from .run_log import event
from .tracks import YtCandidate
from .unavailable import UnavailableTracker
from .ydl_logger import YDLLogger

_log = logging.getLogger(__name__)

_SEARCH_OPTS = {
    "extract_flat": "in_playlist",
    "quiet": True,
    "color": "never",          # messages go to the run log, not a terminal
    "noprogress": True,
    "skip_download": True,
    "force_ipv4": True,
    "extractor_args": {"youtube": {"player_client": ["default", "web_embedded"]}},
}


def youtube_search(
    query: str,
    n: int = 5,
    *,
    unavailable: UnavailableTracker | None = None,
) -> list[YtCandidate]:
    """Return up to `n` candidate YouTube videos for `query`.

    If `unavailable` is provided and any prior search/download in this run
    tripped YouTube's bot-check, returns `[]` without contacting YouTube.
    """
    if unavailable is not None and unavailable.any_bot_blocked():
        event(_log, "search-skipped", query=query, reason="bot-block")
        return []
    url = f"ytsearch{n}:{query}"
    try:
        with YoutubeDL({**_SEARCH_OPTS, "logger": YDLLogger(f"search: {query}")}) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:  # noqa: BLE001 — a failed search is an unmatched track, not a crash
        event(_log, "search-failed", level=logging.WARNING, query=query, error=str(e))
        return []
    if not info:
        event(_log, "search-failed", level=logging.WARNING, query=query, error="no search results info")
        return []
    return [
        YtCandidate.from_flat_entry(entry)
        for entry in info.get("entries") or []
        if entry and entry.get("id")
    ]
