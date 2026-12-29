"""What a run says when there is nothing to download."""

import argparse
import io

from rich.console import Console

from yt_playlists import __main__ as cli
from yt_playlists import config


class _NothingFound:
    unread_playlists = ["https://youtube.com/playlist?list=PL1"]
    own_playlists: list = []

    def __init__(self, **kw): ...
    def discover(self): return [], self.own_playlists

    def resolve_spotify(self, discovered, youtube):
        assert youtube is self.own_playlists    # the lookup prefers the user's own uploads
        return []

    def plan(self, resolved, youtube): return []


def test_unread_playlists_are_named_even_when_nothing_else_was_found(tmp_path, monkeypatch):
    for name in ("MATCH_CACHE", "OVERRIDES_TOML", "DISCOVERY_DATES", "DEAD_VIDEOS_FILE", "UNMATCHED_LOG"):
        monkeypatch.setattr(config, name, tmp_path / name)
    monkeypatch.setattr(config, "ensure_dirs", lambda: None)
    monkeypatch.setattr(cli, "Pipeline", _NothingFound)
    out = io.StringIO()
    args = argparse.Namespace(logout=False, clean_orphans=False, sync_traktor_dates=False, backfill_dates=False)
    assert cli._run(args, Console(file=out, width=200), "r1") == 0
    assert "couldn't be read" in out.getvalue() and "PL1" in out.getvalue()
