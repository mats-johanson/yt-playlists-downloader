from yt_playlists.playlist_plan import plan
from yt_playlists.sources import DiscoveredPlaylist
from yt_playlists.tracks import ResolvedTrack, SpotifyTrackMeta, UnresolvedTrack, YtCandidate


def _meta(sid="s1", artist="A", title="T", duration_ms=0):
    return SpotifyTrackMeta(
        spotify_id=sid, title=title, artist=artist, album="",
        duration_ms=duration_ms, explicit=False, isrc=None, release_date=None,
    )


def _spotify_dpl(folder="Cool", tracks=None):
    return DiscoveredPlaylist(
        folder_name=folder,
        archive_id=f"spotify:{folder}",
        source_label=f"spotify:{folder}",
        tracks=tracks or [],
    )


def _video(video_id, title=None, duration_s=None):
    return YtCandidate(video_id=video_id, title=title or video_id, duration_s=duration_s)


def _yt_dpl(folder="Cool", videos=None):
    tracks = [
        UnresolvedTrack(youtube=v if isinstance(v, YtCandidate) else _video(v))
        for v in (videos or [])
    ]
    return DiscoveredPlaylist(
        folder_name=folder, archive_id=f"youtube:{folder}",
        source_label=f"youtube:{folder}", tracks=tracks,
    )


def _nothing_dead(_video_id: str) -> bool:
    return False


def _plan(spotify_resolved, youtube_discovered, *, is_known_dead=_nothing_dead):
    return plan(spotify_resolved, youtube_discovered, is_known_dead=is_known_dead)


_GLUE = _meta("glue", artist="Bicep", title="Glue", duration_ms=270_000)
_GLUE_OTHER_UPLOAD = _video("glue_other_upload", "Bicep - Glue (Official Audio)", 271)


def test_single_spotify_folder():
    dpl = _spotify_dpl("Cool")
    resolved = [ResolvedTrack(youtube_video_id="v1", spotify=_meta())]
    result = _plan([(dpl, resolved, [])], [])
    assert len(result) == 1
    assert result[0].folder_name == "Cool"
    assert len(result[0].resolved) == 1
    assert result[0].merge_note is None


def test_spotify_youtube_merge_with_note():
    sdpl = _spotify_dpl("Cool")
    sresolved = [ResolvedTrack(youtube_video_id="v_spotify", spotify=_meta())]
    ydpl = _yt_dpl("Cool", ["v_youtube"])
    result = _plan([(sdpl, sresolved, [])], [ydpl])
    assert len(result) == 1
    folder = result[0]
    assert folder.folder_name == "Cool"
    assert len(folder.resolved) == 2
    assert folder.merge_note is not None
    assert "youtube:Cool" in folder.merge_note


def test_same_video_id_dedup_spotify_wins_metadata():
    # Spotify resolved video X with metadata; YouTube source ALSO contains X.
    # Result: 1 entry for X, carrying Spotify metadata.
    sdpl = _spotify_dpl("Cool")
    sresolved = [ResolvedTrack(youtube_video_id="shared", spotify=_meta())]
    ydpl = _yt_dpl("Cool", ["shared"])
    result = _plan([(sdpl, sresolved, [])], [ydpl])
    folder = result[0]
    assert len(folder.resolved) == 1
    assert folder.resolved[0].spotify is not None


def test_different_folders_stay_separate():
    a = _spotify_dpl("Cool")
    b = _spotify_dpl("Deep")
    result = _plan(
        [
            (a, [ResolvedTrack(youtube_video_id="va", spotify=_meta("sa"))], []),
            (b, [ResolvedTrack(youtube_video_id="vb", spotify=_meta("sb"))], []),
        ],
        [],
    )
    assert {f.folder_name for f in result} == {"Cool", "Deep"}
    assert all(f.merge_note is None for f in result)


# --- YouTube copies of songs already in the same-named Spotify playlist ----


def test_youtube_copy_of_spotify_song_is_skipped():
    sresolved = [ResolvedTrack(youtube_video_id="glue_spotify_pick", spotify=_GLUE)]
    ydpl = _yt_dpl("Deep", [_GLUE_OTHER_UPLOAD])
    folder = _plan([(_spotify_dpl("Deep"), sresolved, [])], [ydpl])[0]
    assert [r.youtube_video_id for r in folder.resolved] == ["glue_spotify_pick"]
    assert len(folder.skipped_copies) == 1
    assert folder.skipped_copies[0].video == _GLUE_OTHER_UPLOAD
    assert folder.skipped_copies[0].spotify == _GLUE


def test_youtube_video_that_is_the_spotify_pick_is_merged_not_counted_as_a_copy():
    # A copy is another upload of the song; the very video the Spotify song uses is the song.
    sresolved = [ResolvedTrack(youtube_video_id="glue_other_upload", spotify=_GLUE)]
    ydpl = _yt_dpl("Deep", [_GLUE_OTHER_UPLOAD])
    folder = _plan([(_spotify_dpl("Deep"), sresolved, [])], [ydpl])[0]
    assert [(r.youtube_video_id, r.spotify) for r in folder.resolved] == [("glue_other_upload", _GLUE)]
    assert folder.skipped_copies == []


def test_youtube_song_not_in_spotify_playlist_is_kept():
    sresolved = [ResolvedTrack(youtube_video_id="glue_spotify_pick", spotify=_GLUE)]
    bootleg = _video("bootleg", "Bicep - Glue (Someone Bootleg)", 270)
    ydpl = _yt_dpl("Deep", [bootleg])
    folder = _plan([(_spotify_dpl("Deep"), sresolved, [])], [ydpl])[0]
    assert {r.youtube_video_id for r in folder.resolved} == {"glue_spotify_pick", "bootleg"}
    assert folder.skipped_copies == []


def test_youtube_copy_is_kept_when_spotify_pick_is_dead():
    # The Spotify song's video is known to be gone, so the YouTube copy is the
    # only way the song reaches the folder.
    sresolved = [ResolvedTrack(youtube_video_id="dead_pick", spotify=_GLUE)]
    ydpl = _yt_dpl("Deep", [_GLUE_OTHER_UPLOAD])
    folder = _plan(
        [(_spotify_dpl("Deep"), sresolved, [])], [ydpl],
        is_known_dead=lambda video_id: video_id == "dead_pick",
    )[0]
    assert "glue_other_upload" in {r.youtube_video_id for r in folder.resolved}
    assert folder.skipped_copies == []


def test_youtube_copy_is_only_skipped_within_its_own_folder():
    sresolved = [ResolvedTrack(youtube_video_id="glue_spotify_pick", spotify=_GLUE)]
    ydpl = _yt_dpl("Other", [_GLUE_OTHER_UPLOAD])
    folders = {f.folder_name: f for f in _plan([(_spotify_dpl("Deep"), sresolved, [])], [ydpl])}
    assert [r.youtube_video_id for r in folders["Other"].resolved] == ["glue_other_upload"]
    assert folders["Other"].skipped_copies == []
