"""End-of-run summary with per-folder source breakdown + unmatched section."""

from __future__ import annotations

import shlex
from pathlib import Path

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from .archive import total_archived
from .cleanup import CleanupReport
from .config import PLAYLIST_NAME_COL_WIDTH
from .failures import Failure
from .outcomes import OutcomeReason, PlaylistOutcome
from .tracks import PlannedFolder
from .unavailable import UnavailableTracker


def _truncate(name: str, width: int) -> str:
    if len(name) > width:
        return name[: width - 1] + "…"
    return name


def render_discovered(console: Console, folders: list[PlannedFolder]) -> None:
    if not folders:
        console.print("[yellow]No playlists matched any source.[/]")
        return
    console.print(f"[bold]{len(folders)}[/] folder(s) planned:\n")
    for f in folders:
        spotify_n = sum(1 for r in f.resolved if r.spotify is not None)
        yt_only_n = sum(1 for r in f.resolved if r.spotify is None)
        line = f"  [bold]{escape(f.folder_name)}[/] — {len(f.resolved)} track(s)"
        if spotify_n:
            line += f" (Spotify: {spotify_n})"
        if yt_only_n:
            line += f" (YouTube: {yt_only_n})"
        unmatched_n = sum(1 for u in f.unmatched if u.searched)
        if unmatched_n:
            line += f" [red]+{unmatched_n} unmatched[/]"
        if not_searched_n := len(f.unmatched) - unmatched_n:
            line += f" [yellow]+{not_searched_n} not looked up[/]"
        if f.skipped_copies:
            line += (
                f" [dim]({len(f.skipped_copies)} song(s) skipped — "
                f"already in the Spotify playlist)[/]"
            )
        if f.merge_note:
            line += f" [dim]← merge: {escape(f.merge_note)}[/]"
        console.print(line)
    console.print()


def _outcome_row(outcome: PlaylistOutcome, unavailable_count: int) -> str:
    name = f"{_truncate(outcome.name, PLAYLIST_NAME_COL_WIDTH):<{PLAYLIST_NAME_COL_WIDTH}}"
    failed = f"{outcome.songs_failed} failed" if outcome.songs_failed else ""
    if outcome.reason is OutcomeReason.DONE:
        return f"  [green]✓[/] {name} {outcome.songs_done:>3}" + (f" [yellow]+{failed}[/]" if failed else "")
    if outcome.reason is OutcomeReason.EMPTY:
        unavailable = f"{unavailable_count} unavailable" if unavailable_count else ""
        return f"  [dim]•[/] {name} [dim]{', '.join(filter(None, (unavailable, failed)))}[/]"
    return f"  [red]✗[/] {name} [red]{outcome.songs_done} done, {outcome.songs_left} left[/]"


def _grep(run_log: Path, run_id: str, event: str = "") -> str:
    """The command that shows this run's lines (of one event) in the run log."""
    pattern = f"run={run_id} " + (f"[A-Z]* {event} " if event else "")
    return f"grep {shlex.quote(pattern)} {shlex.quote(str(run_log))}"


def _render_skipped_copies(
    console: Console, folders: list[PlannedFolder], run_log: Path, run_id: str
) -> None:
    """Songs left out because the same-named Spotify playlist already has them —
    listed so a wrong skip can be spotted and overridden."""
    skipped = sorted(
        ((f.folder_name, len(f.skipped_copies)) for f in folders if f.skipped_copies),
        key=lambda item: item[0].lower(),
    )
    if not skipped:
        return
    total = sum(n for _, n in skipped)
    console.print(
        f"\n[dim]{total} song(s) skipped — the Spotify playlist of the same name already has them:[/]"
    )
    for name, n in skipped:
        console.print(f"  [dim]{escape(name)}: {n}[/]")
    console.print(f"  [dim]→ which songs: {escape(_grep(run_log, run_id, 'copy-skipped'))}[/]")


def render_longer_versions(console: Console, folders: list[PlannedFolder]) -> None:
    longer = {r.spotify.spotify_id: r for f in folders for r in f.resolved if r.is_longer_version}
    if not longer:
        return
    console.print(f"\n[dim]{len(longer)} song(s) are longer than on Spotify — nobody has them in the same length:[/]")
    for song in sorted(longer.values(), key=lambda r: (r.spotify.artist.lower(), r.spotify.title.lower())):
        lengths = f"{_minutes(song.length_s)} instead of {_minutes(song.spotify.duration_s)}"
        console.print(f"  [dim]{escape(song.spotify.artist)} — {escape(song.spotify.title)} ({lengths})[/]")


def _minutes(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02}"


def _render_cleanup(console: Console, cleanup: CleanupReport, run_log: Path, run_id: str) -> None:
    """What the clean-up changed in the library, so the user can follow up in their DJ apps."""
    if cleanup.traktor_open:
        console.print(
            "\n[yellow]Traktor is open[/], so songs saved twice and broken artist tags were left "
            "as they are. Close Traktor and run again to clean them up."
        )
        return
    if cleanup.moved:
        by_folder: dict[str, int] = {}
        for double in cleanup.moved:
            name = double.file.path.parent.name
            by_folder[name] = by_folder.get(name, 0) + 1
        console.print(
            f"\n{len(cleanup.moved)} song file(s) were in a folder twice; the extra ones were "
            f"moved to {escape(str(cleanup.holding_dir))}:"
        )
        for name in sorted(by_folder, key=str.lower):
            console.print(f"  [dim]{escape(name)}: {by_folder[name]}[/]")
        console.print(
            "  [dim]rekordbox and Traktor show the moved files as missing; the song's other "
            "file is still in the same folder.[/]"
        )
        console.print(f"  [dim]→ which ones: {escape(_grep(run_log, run_id, 'double-moved'))}[/]")
    if cleanup.fixed:
        console.print(
            f"\nFixed the artist tag of {len(cleanup.fixed)} song(s), where an older version had "
            f"put part of the title instead"
        )
        console.print(f"  [dim]→ which ones: {escape(_grep(run_log, run_id, 'artist-fixed'))}[/]")
    if cleanup.failures:
        console.print(
            f"\n[red]{cleanup.failures} file(s) couldn't be moved or fixed[/] — "
            f"see: {escape(_grep(run_log, run_id, '[a-z-]*-failed'))}"
        )


_WHY_SONGS_ARE_LEFT = {
    Failure.REFUSED: (
        "YouTube or SoundCloud stopped answering. Run again later: the limit can last an hour, sometimes a day."
    ),
    Failure.NO_CONNECTION: "The internet connection didn't come back. Run again when it works.",
    Failure.UNCLEAR: (
        "Song after song failed, so the downloader itself probably needs fixing. Check that deno is "
        "installed (brew install deno), then run again, which also updates yt-dlp."
    ),
}


def render_unread_playlists(console: Console, urls: list[str], run_log: Path, run_id: str) -> None:
    if not urls:
        return
    console.print(f"\n[yellow]{len(urls)} YouTube playlist(s) couldn't be read[/] this time:")
    for url in urls:
        console.print(f"  [dim]{escape(url)}[/]")
    console.print(f"  [dim]→ why: {escape(_grep(run_log, run_id, 'scan-failed'))}[/]")


def render_unfinished(
    console: Console, outcomes: list[PlaylistOutcome], unread_playlists: list[str], run_log: Path, run_id: str
) -> None:
    """What the next run has to pick up."""
    render_unread_playlists(console, unread_playlists, run_log, run_id)
    ytdlp_errors = _grep(run_log, run_id, "ytdlp")
    if failed := sum(o.songs_failed for o in outcomes):
        console.print(f"\n[yellow]{failed} song(s) failed[/] this time. The next run tries them again.")
        console.print(f"  [dim]→ why: {escape(ytdlp_errors)}[/]")
    for outcome in outcomes:
        if outcome.reason is OutcomeReason.ERROR:
            console.print(
                f"\n[bold red]{escape(outcome.name)} ended early[/] with {outcome.songs_left} song(s) still to "
                f"download. Is the disk full, or the folder locked?"
            )
            console.print(f"  [dim]→ why: {escape(_grep(run_log, run_id, 'download-crashed'))}[/]")
    for failure, why in _WHY_SONGS_ARE_LEFT.items():
        if left := sum(o.songs_left for o in outcomes if o.gave_up is failure):
            console.print(f"\n[bold yellow]{left} song(s) are still to download.[/] {why}")
            console.print(f"  [dim]→ why: {escape(ytdlp_errors)}[/]")


def render_final_summary(
    console: Console,
    outcomes: list[PlaylistOutcome],
    folders: list[PlannedFolder],
    *,
    cleanup: CleanupReport,
    archives_dir: Path,
    unavailable: UnavailableTracker,
    output_root: Path,
    unmatched_log: Path,
    run_log: Path,
    run_id: str,
    unread_playlists: list[str],
) -> None:
    total_downloaded = sum(o.songs_done for o in outcomes)
    console.rule()
    console.print(f"Done — [bold]{total_downloaded}[/] songs downloaded\n")

    grid = Table.grid(padding=(0, 4))
    grid.add_column()
    grid.add_column()
    rows = [
        _outcome_row(o, unavailable.count_for(o.name))
        for o in sorted(outcomes, key=lambda x: x.name.lower())
    ]
    for i in range(0, len(rows), 2):
        left = rows[i]
        right = rows[i + 1] if i + 1 < len(rows) else ""
        grid.add_row(left, right)
    console.print(grid)

    archived = total_archived(archives_dir)
    if archived:
        console.print(f"\n[dim]{archived} total songs in archive[/]")

    # Songs without a file: the user can add an upload they know of by hand.
    unmatched = [u for f in folders for u in f.unmatched]
    total_unmatched = sum(1 for u in unmatched if u.searched)
    not_searched = len(unmatched) - total_unmatched
    if not_searched:
        console.print(
            f"\n[yellow]{not_searched} Spotify song(s) not looked up[/] — "
            f"YouTube or SoundCloud stopped answering. Run again later to get them."
        )
    if total_unmatched:
        console.print(
            f"\n[yellow]{total_unmatched} Spotify song(s) left out[/] — neither YouTube nor SoundCloud "
            f"has the right version. What came closest: {unmatched_log}\n"
            f"  [dim]If you know a good upload, add it to a YouTube playlist with the same name.[/]"
        )

    render_longer_versions(console, folders)
    _render_skipped_copies(console, folders, run_log, run_id)
    _render_cleanup(console, cleanup, run_log, run_id)

    entries = unavailable.entries()
    if entries:
        console.print("\nUnavailable videos:")
        for e in entries:
            console.print(f"  [red]✗[/] [dim]{e.playlist}:[/] {e.url}")

    render_unfinished(console, outcomes, unread_playlists, run_log, run_id)

    console.print(f"\n[dim]Files saved to: {output_root}[/]")
    console.print(f"[dim]Everything this run did: {escape(_grep(run_log, run_id))}[/]")
