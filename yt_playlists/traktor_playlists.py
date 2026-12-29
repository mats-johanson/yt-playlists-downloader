"""Which files the user put in their own Traktor playlists.

Read from Traktor's collection.nml, where each playlist entry names its file as
"<volume>/:<folder>/:…/:<file>". Smart lists and Traktor's history keep no
entries there, so every entry is one the user added. The doubles clean-up never
moves such a file: Traktor would show the playlist entry as missing.
"""

from __future__ import annotations

import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path

BOOT_VOLUME = "Macintosh HD"   # how Traktor names the startup disk; other disks sit in /Volumes


def path_key(path: Path | str) -> str:
    """One spelling per file: the Mac's disk ignores case and Unicode form, and so must we."""
    return unicodedata.normalize("NFC", str(path)).casefold()


def playlist_track_keys(nml_path: Path) -> set[str]:
    """`path_key` of every file in a Traktor playlist; empty if the collection can't be read."""
    try:
        root = ET.parse(nml_path).getroot()
    except (OSError, ET.ParseError):
        return set()
    return {
        path_key(_entry_path(key.attrib["KEY"]))
        for key in root.iterfind("PLAYLISTS//PLAYLIST/ENTRY/PRIMARYKEY[@TYPE='TRACK']")
    }


def _entry_path(key: str) -> str:
    volume, _, rest = key.partition("/:")
    path = "/" + rest.replace("/:", "/")
    return path if volume == BOOT_VOLUME else f"/Volumes/{volume}{path}"
