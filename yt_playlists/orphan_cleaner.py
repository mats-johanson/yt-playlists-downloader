from __future__ import annotations

import logging
from pathlib import Path

from rich.console import Console

from .archive import count_archived, folder_of_archive
from .run_log import event

_log = logging.getLogger(__name__)


def clean_orphans(
    console: Console, archives_dir: Path, output_root: Path
) -> int:
    """Empty archive files whose corresponding output folder is missing/empty."""
    console.print("Cleaning orphaned archive entries...\n")
    total_cleaned = 0

    if not archives_dir.is_dir():
        console.print("No archives directory; nothing to clean.")
        return 0

    for archive in sorted(archives_dir.glob("*.txt")):
        folder = folder_of_archive(archive)
        playlist_dir = output_root / folder
        mp3s_present = playlist_dir.is_dir() and any(playlist_dir.glob("*.mp3"))

        if mp3s_present:
            continue

        count = count_archived(archive)
        if count == 0:
            continue

        console.print(
            f"  Clearing {count} entries from [bold]{folder}[/] archive "
            f"(folder missing/empty)"
        )
        archive.write_text("", encoding="utf-8")
        event(_log, "archive-emptied", folder=folder, archive=archive.name, entries=count)
        total_cleaned += count

    console.print(f"\nCleaned [bold]{total_cleaned}[/] orphaned archive entries")
    return total_cleaned
