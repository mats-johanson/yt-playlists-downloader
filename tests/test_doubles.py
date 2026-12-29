"""Finding and moving out song files a folder holds twice."""

from pathlib import Path

from yt_playlists.doubles import Double, Why, find_doubles, move_out
from yt_playlists.local_files import LocalFile
from yt_playlists.tracks import (
    PlannedFolder,
    ResolvedTrack,
    SkippedCopy,
    SpotifyTrackMeta,
    YtCandidate,
)

LIB = Path("/lib/DnB")


def _meta(sid):
    return SpotifyTrackMeta(spotify_id=sid, title="T", artist="A", album="", duration_ms=300_000,
                            explicit=False)


def _folder(songs, copies=()):
    """songs: {spotify id: its video}; copies: (copy video, spotify id) pairs."""
    return PlannedFolder(
        folder_name="DnB", archive_id="spotify:x",
        resolved=[ResolvedTrack(video, spotify=_meta(sid)) for sid, video in songs.items()],
        skipped_copies=[
            SkippedCopy(video=YtCandidate(video_id=video, title="T"), spotify=_meta(sid))
            for video, sid in copies
        ],
    )


def _file(name, video, duration_s=300.0):
    return LocalFile(path=LIB / name, video_id=video, artist="A", title="T", duration_s=duration_s)


def _find(folder, files, *, in_traktor=(), names=None):
    return find_doubles(
        folder, files,
        file_names=names or {r.youtube_video_id: "A - T.mp3" for r in folder.resolved},
        in_traktor_playlist=lambda f: f.path.name in in_traktor,
    )


def test_song_downloaded_twice_keeps_the_name_a_download_gets_today():
    old, today = _file("A - T (Original Mix).mp3", "v1"), _file("A - T.mp3", "v1")
    assert _find(_folder({"s1": "v1"}), [old, today]) == [
        Double(file=old, kept=today, why=Why.DOWNLOADED_TWICE, spotify_id="s1", song_video="v1"),
    ]


def test_name_comparison_ignores_case():
    old, today = _file("A - T (Original Mix).mp3", "v1"), _file("a - t.mp3", "v1")
    assert [d.file for d in _find(_folder({"s1": "v1"}), [old, today])] == [old]


def test_file_in_a_traktor_playlist_is_kept_even_under_an_old_name():
    old, today = _file("A - T (Original Mix).mp3", "v1"), _file("A - T.mp3", "v1")
    doubles = _find(_folder({"s1": "v1"}), [old, today], in_traktor={old.path.name})
    assert [(d.file, d.kept) for d in doubles] == [(today, old)]


def test_files_in_traktor_playlists_are_never_moved():
    a, b, c = _file("A - T.mp3", "v1"), _file("A - T (2).mp3", "v1"), _file("A - T (3).mp3", "v1")
    doubles = _find(_folder({"s1": "v1"}), [a, b, c], in_traktor={a.path.name, b.path.name})
    assert [d.file for d in doubles] == [c]


def test_youtube_only_song_downloaded_twice_is_left_alone():
    # Without a Spotify song there is no name to tell the current file by.
    assert _find(_folder({}), [_file("X.mp3", "y1"), _file("X (2).mp3", "y1")]) == []


def test_youtube_copy_of_a_spotify_song_moves_when_the_files_are_as_long():
    song, copy = _file("A - T.mp3", "v1", 340.8), _file("A - T (Minor Mix).mp3", "c1", 340.6)
    assert _find(_folder({"s1": "v1"}, copies=[("c1", "s1")]), [song, copy]) == [
        Double(file=copy, kept=song, why=Why.TWO_UPLOADS, spotify_id="s1", song_video="v1"),
    ]


def test_youtube_copy_of_another_length_stays():
    # Origin Unknown: the "(31 Seconds)" video is 11 s shorter than the Spotify song's file.
    song, copy = _file("A - T.mp3", "v1", 281.0), _file("A - T (31 Seconds).mp3", "c1", 269.9)
    assert _find(_folder({"s1": "v1"}, copies=[("c1", "s1")]), [song, copy]) == []


def test_youtube_copy_stays_when_the_spotify_song_has_no_file():
    copy = _file("A - T (Minor Mix).mp3", "c1")
    assert _find(_folder({"s1": "v1"}, copies=[("c1", "s1")]), [copy]) == []


def test_youtube_copy_in_a_traktor_playlist_is_kept_over_the_spotify_file():
    song, copy = _file("A - T.mp3", "v1"), _file("A - T (Minor Mix).mp3", "c1")
    doubles = _find(_folder({"s1": "v1"}, copies=[("c1", "s1")]), [song, copy],
                    in_traktor={copy.path.name})
    assert [(d.file, d.kept, d.why) for d in doubles] == [(song, copy, Why.TWO_UPLOADS)]


def test_files_without_a_youtube_link_or_outside_the_plan_are_left_alone():
    files = [_file("A - T.mp3", "v1"), _file("Hand added.mp3", None), _file("Removed.mp3", "gone"),
             _file("Removed (2).mp3", "gone")]
    assert _find(_folder({"s1": "v1"}), files) == []


def test_two_spotify_songs_on_one_video_are_one_song():
    old, today = _file("A - T.mp3", "v1"), _file("A - T - 31 Seconds.mp3", "v1")
    doubles = _find(_folder({"s1": "v1", "s2": "v1"}), [old, today],
                    names={"v1": "A - T - 31 Seconds.mp3"})
    assert [(d.file, d.kept) for d in doubles] == [(old, today)]


# --- moving out ---


def _write(path, content=b"mp3"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return LocalFile(path=path, video_id=None, artist="", title="", duration_s=None)


def test_move_out_puts_the_file_in_the_holding_folder_and_forgets_a_moved_copy(tmp_path):
    archive = tmp_path / "DnB__spotify_x.txt"
    archive.write_text("youtube v1\nyoutube c1\n", encoding="utf-8")
    kept = _write(tmp_path / "lib/DnB/A - T.mp3")
    copy = _write(tmp_path / "lib/DnB/A - T (Minor Mix).mp3")
    copy = LocalFile(path=copy.path, video_id="c1", artist="", title="", duration_s=None)
    holding = tmp_path / "held"

    dest = move_out(Double(copy, kept, Why.TWO_UPLOADS, "s1", song_video="v1"), holding_dir=holding,
                    archive=archive)

    assert dest == holding / "DnB" / "A - T (Minor Mix).mp3"
    assert dest.read_bytes() == b"mp3" and not copy.path.exists()
    assert archive.read_text(encoding="utf-8") == "youtube v1\n"   # it comes back if Spotify drops it


def test_move_out_of_a_second_download_keeps_the_archive_and_never_overwrites(tmp_path):
    archive = tmp_path / "DnB__spotify_x.txt"
    archive.write_text("youtube v1\n", encoding="utf-8")
    kept = _write(tmp_path / "lib/DnB/A - T.mp3")
    twice = _write(tmp_path / "lib/DnB/A - T (Original Mix).mp3", b"second")
    twice = LocalFile(path=twice.path, video_id="v1", artist="", title="", duration_s=None)
    _write(tmp_path / "held/DnB/A - T (Original Mix).mp3", b"held earlier")

    dest = move_out(Double(twice, kept, Why.DOWNLOADED_TWICE, "s1", song_video="v1"),
                    holding_dir=tmp_path / "held",
                    archive=archive)

    assert dest.name == "A - T (Original Mix) (2).mp3" and dest.read_bytes() == b"second"
    assert archive.read_text(encoding="utf-8") == "youtube v1\n"


def test_moving_the_spotify_songs_own_file_keeps_its_archive_line(tmp_path):
    # Traktor uses the YouTube copy, so the Spotify song's file goes; forgetting its video
    # would download it again next run, as a new double.
    archive = tmp_path / "DnB__spotify_x.txt"
    archive.write_text("youtube v1\n", encoding="utf-8")
    copy = _write(tmp_path / "lib/DnB/A - T (Minor Mix).mp3")
    own = _write(tmp_path / "lib/DnB/A - T.mp3")
    own = LocalFile(path=own.path, video_id="v1", artist="", title="", duration_s=None)

    move_out(Double(own, copy, Why.TWO_UPLOADS, "s1", song_video="v1"),
             holding_dir=tmp_path / "held", archive=archive)

    assert archive.read_text(encoding="utf-8") == "youtube v1\n"
