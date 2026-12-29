"""The names downloaded songs get on disk.

The downloader saves each song through yt-dlp's output template, then moves
it into its folder under that name, or with " (2)", " (3)"… added if the name
is taken. The doubles clean-up asks the same template which name a download
would get today, so it can tell a current file from one an older version of
the downloader named differently. yt-dlp options that change names
(`restrictfilenames`, `windowsfilenames`, `trim_file_name`) would have to be
given to both; neither sets any.
"""

from __future__ import annotations

from pathlib import Path

from yt_dlp import YoutubeDL

FILE_NAME_TEMPLATE = "%(artist&{} - |)s%(title).100s.%(ext)s"
_SAVED_AS = "mp3"   # FFmpegExtractAudio converts every download to MP3


def file_names_for(fields_by_video: dict[str, dict]) -> dict[str, str]:
    """`{video id: file name}` a download gets from these info_dict fields.

    `fields_by_video` is `PlannedFolder.info_overrides()`'s shape: what the
    metadata postprocessor writes into yt-dlp's info_dict before it names the file.
    """
    with YoutubeDL({"outtmpl": FILE_NAME_TEMPLATE, "quiet": True, "no_warnings": True}) as ydl:
        return {
            video: Path(ydl.prepare_filename({**fields, "id": video, "ext": _SAVED_AS})).name
            for video, fields in fields_by_video.items()
        }


def next_available_name(dest: Path) -> Path:
    """`dest`, or the first of "<name> (2)", "<name> (3)"… not already taken."""
    if not dest.exists():
        return dest
    n = 2
    while (candidate := dest.with_name(f"{dest.stem} ({n}){dest.suffix}")).exists():
        n += 1
    return candidate
