"""Read `config/playlists.toml`.

Schema:
  [sources.spotify]
  tag = "[DJ]"

  [sources.youtube]
  playlists = ["https://...", ...]
"""

from __future__ import annotations

import logging
import tomllib
from dataclasses import dataclass
from pathlib import Path

from . import config
from .run_log import event

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PlaylistsConfig:
    spotify_tag: str
    youtube_urls: list[str]


def load(path: Path | None = None) -> PlaylistsConfig:
    path = path or config.PLAYLISTS_TOML
    if not path.exists():
        # No config file is a valid state: use built-in defaults (default tag,
        # no YouTube extras). An absent file behaves identically to an empty one
        # so fresh users can run with zero config beyond SPOTIFY_CLIENT_ID.
        return PlaylistsConfig(
            spotify_tag=config.DEFAULT_SPOTIFY_TAG, youtube_urls=[]
        )
    with path.open("rb") as f:
        data = tomllib.load(f)

    sources = data.get("sources", {})
    spotify = sources.get("spotify", {}) or {}
    youtube = sources.get("youtube", {}) or {}

    tag = spotify.get("tag", config.DEFAULT_SPOTIFY_TAG)
    if not isinstance(tag, str) or not tag.strip():
        tag = config.DEFAULT_SPOTIFY_TAG

    entries = youtube.get("playlists", []) or []
    if not isinstance(entries, list):
        event(_log, "config-entry-ignored", level=logging.WARNING, file=path, value=entries,
              reason="sources.youtube.playlists is not a list")
        entries = []
    urls = []
    for entry in entries:
        if isinstance(entry, str) and entry.strip().lower().startswith("http"):
            urls.append(entry)
        else:
            event(_log, "config-entry-ignored", level=logging.WARNING, file=path, value=entry,
                  reason="not a link")

    return PlaylistsConfig(spotify_tag=tag, youtube_urls=urls)
