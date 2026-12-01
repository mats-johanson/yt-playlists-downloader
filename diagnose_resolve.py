"""Dry-run: discover + resolve + plan; print results; no downloads.

Logs to logs/diagnose-resolve.log, not the main run log, so a dry run never
shows up as "the last run" there. Unmatched tracks go to unmatched.diag.txt so
the production unmatched.txt the user just curated isn't clobbered. New
matches do land in the match cache and discovery dates, as a real run's would.

Run via:  uv run python diagnose_resolve.py
"""

import logging
import sys

from rich.console import Console

from yt_playlists import config
from yt_playlists.config_loader import load as load_config
from yt_playlists.discovery_dates import DiscoveryDates
from yt_playlists.match_cache import MatchCache
from yt_playlists.overrides import Overrides
from yt_playlists.pipeline import Pipeline
from yt_playlists.run_log import configure as configure_run_log
from yt_playlists.run_log import event, new_run_id
from yt_playlists.unavailable import UnavailableTracker

_log = logging.getLogger("yt_playlists.diagnose")


def main() -> int:
    console = Console(highlight=False)
    config.ensure_dirs()
    run_id = new_run_id()
    configure_run_log(config.DIAGNOSE_RUN_LOG, run_id=run_id, verbose=False)
    event(_log, "run-started", args="diagnose_resolve.py")

    cfg = load_config()

    diag_unmatched = config.LOGS_DIR / "unmatched.diag.txt"
    diag_unmatched.write_text("", encoding="utf-8")

    pipeline = Pipeline(
        console=console,
        spotify_tag=cfg.spotify_tag,
        youtube_urls=cfg.youtube_urls,
        cache=MatchCache(config.MATCH_CACHE),
        overrides=Overrides(config.OVERRIDES_TOML),
        unavailable=UnavailableTracker(dead_videos_file=config.DEAD_VIDEOS_FILE),
        discovery_dates=DiscoveryDates(config.DISCOVERY_DATES),
        unmatched_log=diag_unmatched,
    )

    spotify_discovered, youtube_discovered = pipeline.discover()
    spotify_resolved = pipeline.resolve_spotify(spotify_discovered)
    folders = pipeline.plan(spotify_resolved, youtube_discovered)

    console.print()
    console.print(f"[bold]Result:[/] {len(folders)} folder(s) planned.")
    for f in folders:
        n_matched = sum(1 for r in f.resolved if r.match_reason and "matched" in r.match_reason)
        n_cache = sum(1 for r in f.resolved if r.match_reason == "cache")
        n_override = sum(1 for r in f.resolved if r.match_reason == "override")
        console.print(
            f"  [bold]{f.folder_name}[/]  resolved={len(f.resolved)} "
            f"(matched={n_matched} cache={n_cache} override={n_override}) "
            f"unmatched={len(f.unmatched)} copies-skipped={len(f.skipped_copies)}"
        )
    console.print()
    console.print(f"Detail: grep 'run={run_id} ' {config.DIAGNOSE_RUN_LOG}")
    console.print(f"Unmatched (paste-ready): {diag_unmatched}")
    event(_log, "run-finished", status="done", exit_code=0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
