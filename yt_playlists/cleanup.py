"""The clean-up a run ends with, in the folders it planned.

Moves out song files a folder holds twice (doubles.py) and puts back artist
tags an older version broke (artist_fix.py). `plan_cleanup` only reads, so
`diagnose_resolve.py --doubles` can show what a run would change;
`apply_cleanup` makes the changes and logs each one.
"""

from __future__ import annotations

import logging
import subprocess
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .archive import archive_path
from .artist_fix import ArtistFix, find_artist_fixes, fix_artist
from .doubles import Double, find_doubles, move_out
from .file_names import file_names_for
from .local_files import scan_folder
from .run_log import event
from .tracks import PlannedFolder
from .traktor_playlists import path_key

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class FolderCleanup:
    folder: PlannedFolder
    doubles: list[Double]
    artist_fixes: list[ArtistFix]


@dataclass
class CleanupReport:
    holding_dir: Path
    moved: list[Double] = field(default_factory=list)
    fixed: list[ArtistFix] = field(default_factory=list)
    failures: int = 0
    traktor_open: bool = False      # nothing was changed: Traktor holds the library


def holding_folder(removed_root: Path, output_root: Path, day: date) -> Path:
    return removed_root / f"_Removed from {output_root.name} {day.isoformat()}"


def plan_cleanup(
    folders: list[PlannedFolder], *, output_root: Path, traktor_playlist_keys: set[str]
) -> list[FolderCleanup]:
    plans = []
    for folder in folders:
        files = scan_folder(output_root / folder.folder_name)
        doubles = find_doubles(
            folder, files,
            file_names=file_names_for(folder.info_overrides()),
            in_traktor_playlist=lambda f: path_key(f.path) in traktor_playlist_keys,
        )
        moving = {d.file.path for d in doubles}
        fixes = find_artist_fixes(folder, [f for f in files if f.path not in moving])
        plans.append(FolderCleanup(folder, doubles, fixes))
    return plans


def apply_cleanup(
    plans: list[FolderCleanup], *, output_root: Path, holding_dir: Path, archives_dir: Path
) -> CleanupReport:
    if holding_dir.resolve().is_relative_to(output_root.resolve()):
        raise ValueError(f"holding folder {holding_dir} is inside the library {output_root}")
    report = CleanupReport(holding_dir)
    for plan in plans:
        name = plan.folder.folder_name
        archive = archive_path(archives_dir, name, plan.folder.archive_id)
        for double in plan.doubles:
            _move(double, name, archive, report)
        for fix in plan.artist_fixes:
            _fix(fix, name, report)
    return report


def _move(double: Double, folder_name: str, archive: Path, report: CleanupReport) -> None:
    fields = dict(
        folder=folder_name, spotify=double.spotify_id, video=double.file.video_id,
        why=double.why.value, file=double.file.path.name, kept=double.kept.path.name,
    )
    try:
        move_out(double, holding_dir=report.holding_dir, archive=archive)
    except OSError as e:
        report.failures += 1
        event(_log, "double-move-failed", level=logging.WARNING, **fields, error=str(e))
        return
    report.moved.append(double)
    event(_log, "double-moved", **fields)


def _fix(fix: ArtistFix, folder_name: str, report: CleanupReport) -> None:
    fields = dict(
        folder=folder_name, spotify=fix.spotify_id, video=fix.file.video_id,
        file=fix.file.path.name, was=fix.file.artist, now=fix.artist,
    )
    try:
        fix_artist(fix)
    except (OSError, subprocess.CalledProcessError) as e:
        report.failures += 1
        event(_log, "artist-fix-failed", level=logging.WARNING, **fields, error=_reason(e))
        return
    report.fixed.append(fix)
    event(_log, "artist-fixed", **fields)


def _reason(error: Exception) -> str:
    """ffmpeg's own message when it failed, else the error itself."""
    stderr = getattr(error, "stderr", None)
    return stderr.strip() if stderr and stderr.strip() else str(error)
