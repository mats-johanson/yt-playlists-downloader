"""Finds a song on SoundCloud, for when YouTube has no upload of the right length.

Only the exact recording counts, and only when it plays. Many tracks there are copy-protected,
a preview, or blocked in this country, which the search results don't say, so each upload that
fits is opened before it is picked. A protected one is passed over, never worked around.
"""

from __future__ import annotations

import logging

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

from . import config, uploads
from .backoff import Backoff, NoAnswer, ask
from .failures import Failure, failure_in
from .matcher import is_certainly_same_recording, name_queries
from .run_log import event
from .tracks import Candidate, SpotifyTrackMeta
from .ydl_logger import YDLLogger

_log = logging.getLogger(__name__)

_OPTS = {
    "format": config.AUDIO_FORMAT,  # as the download will ask, so what is found here can be had
    "extract_flat": "in_playlist",
    "quiet": True,
    "color": "never",               # messages go to the run log, not a terminal
    "noprogress": True,
    "force_ipv4": True,
    "extractor_retries": 0,         # `Backoff` decides about asking again
}


class SoundCloud:
    """`find(track)` for all matcher workers of one run; they wait together (`backoff`)
    when SoundCloud doesn't answer. Raises NoAnswer when it never answers."""

    def __init__(self, backoff: Backoff):
        self._backoff = backoff

    def find(self, track: SpotifyTrackMeta) -> Candidate | None:
        passed_over: set[str] = set()
        for query in name_queries(track):
            for upload in ask(self._backoff, query, lambda query=query: _search(query)):
                if upload.video_id in passed_over or not is_certainly_same_recording(track, upload):
                    continue
                if ask(self._backoff, upload.video_id, lambda upload=upload: _plays(upload)):
                    return upload
                passed_over.add(upload.video_id)
        return None


def _search(query: str) -> list[Candidate]:
    found = _extract(f"scsearch{config.SOUNDCLOUD_SEARCH_CANDIDATES}:{query}")
    return [Candidate.from_flat_entry(entry) for entry in found.get("entries") or [] if entry]


def _plays(upload: Candidate) -> bool:
    try:
        _extract(uploads.page_url(upload.video_id))
    except DownloadError as e:
        if failure_in([str(e)]) is not Failure.VIDEO:
            raise
        event(_log, "soundcloud-passed-over", video=upload.video_id, video_title=upload.title)
        return False
    return True


def _extract(url: str) -> dict:
    with YoutubeDL({**_OPTS, "logger": YDLLogger(f"soundcloud: {url}")}) as ydl:
        info = ydl.extract_info(url, download=False)
    if info is None:
        raise NoAnswer("SoundCloud sent an empty reply")
    return info
