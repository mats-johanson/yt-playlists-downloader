"""What is already on disk in a library folder, read from the MP3s themselves.

The downloader tags every MP3 with the YouTube page it came from (the `purl`
tag yt-dlp writes), so a file's video id survives renames and moves. Files
without one were put there by hand; the clean-up never touches them.
"""

from __future__ import annotations

import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from . import config


@dataclass(frozen=True)
class LocalFile:
    path: Path
    video_id: str | None        # None: not downloaded by this tool
    artist: str
    title: str
    duration_s: float | None


def video_id_from_purl(url: str) -> str | None:
    """The id in "https://www.youtube.com/watch?v=<id>", the form yt-dlp writes."""
    if "v=" not in url:
        return None
    return url.split("v=", 1)[1].split("&", 1)[0] or None


def scan_folder(folder: Path) -> list[LocalFile]:
    """Every MP3 directly in `folder` (the downloader writes no subfolders)."""
    if not folder.is_dir():
        return []
    mp3s = sorted(p for p in folder.iterdir() if p.suffix.lower() == ".mp3" and p.is_file())
    with ThreadPoolExecutor(max_workers=config.FILE_SCAN_PARALLEL) as pool:
        return list(pool.map(read_file, mp3s))


def read_file(path: Path) -> LocalFile:
    result = subprocess.run(
        ["ffprobe", "-v", "quiet", "-print_format", "json",
         "-show_entries", "format=duration:format_tags=purl,artist,title", str(path)],
        capture_output=True, text=True, check=False,
    )
    fmt = json.loads(result.stdout or "{}").get("format", {})
    tags = {key.lower(): value for key, value in (fmt.get("tags") or {}).items()}
    duration = fmt.get("duration")
    return LocalFile(
        path=path,
        video_id=video_id_from_purl(tags.get("purl", "")),
        artist=tags.get("artist", ""),
        title=tags.get("title", ""),
        duration_s=float(duration) if duration not in (None, "N/A") else None,
    )
