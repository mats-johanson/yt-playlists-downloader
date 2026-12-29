"""Which files sit in the user's own Traktor playlists."""

from pathlib import Path

from yt_playlists.traktor_playlists import path_key, playlist_track_keys

_NML = """<?xml version="1.0" encoding="UTF-8" standalone="no" ?>
<NML VERSION="20"><PLAYLISTS><NODE TYPE="FOLDER" NAME="$ROOT"><SUBNODES COUNT="2">
<NODE TYPE="PLAYLIST" NAME="2025 õhtu"><PLAYLIST ENTRIES="2" TYPE="LIST" UUID="u1">
<ENTRY><PRIMARYKEY TYPE="TRACK" KEY="Macintosh HD/:Users/:mats/:Synced Music/:DnB/:Philth - Submarine (Original Mix).mp3"></PRIMARYKEY></ENTRY>
<ENTRY><PRIMARYKEY TYPE="TRACK" KEY="Music Drive/:Sets/:Hu？ - Kosmos.mp3"></PRIMARYKEY></ENTRY>
</PLAYLIST></NODE>
<NODE TYPE="SMARTLIST" NAME="DnB"><SMARTLIST UUID="u2"><SEARCH_EXPRESSION VERSION="1" QUERY="$FILEPATH % &quot;DnB&quot;"></SEARCH_EXPRESSION></SMARTLIST></NODE>
</SUBNODES></NODE></PLAYLISTS></NML>
"""


def test_reads_playlist_entries_on_the_startup_disk_and_other_volumes(tmp_path):
    nml = tmp_path / "collection.nml"
    nml.write_text(_NML, encoding="utf-8")
    assert playlist_track_keys(nml) == {
        path_key("/Users/mats/Synced Music/DnB/Philth - Submarine (Original Mix).mp3"),
        path_key("/Volumes/Music Drive/Sets/Hu？ - Kosmos.mp3"),
    }


def test_key_ignores_case_and_unicode_form():
    # The Mac volume ignores case, and Traktor may store a name in another case or form.
    decomposed = "/Music/Suvepäev/HU？ - Linnasuve laul.mp3"
    assert path_key(Path(decomposed)) == path_key("/Music/Suvepäev/Hu？ - Linnasuve laul.mp3")


def test_missing_or_broken_collection_protects_nothing(tmp_path):
    broken = tmp_path / "collection.nml"
    broken.write_text("<NML", encoding="utf-8")
    assert playlist_track_keys(tmp_path / "missing.nml") == set()
    assert playlist_track_keys(broken) == set()
