from yt_playlists.matcher import (
    artist_similarity,
    build_search_query,
    forbidden_penalty,
    is_same_recording,
    resolve,
    score,
    strip_for_search,
    title_similarity,
)
from yt_playlists.tracks import ResolvedTrack, SpotifyTrackMeta, Unmatched, YtCandidate


def _track(**kw):
    base = dict(
        spotify_id="abc",
        title="Glue",
        artist="Bicep",
        album="Bicep",
        duration_ms=270_000,
        explicit=False,
        isrc=None,
        release_date=None,
    )
    base.update(kw)
    return SpotifyTrackMeta(**base)


def test_strip_for_search_drops_parentheticals_and_dash_suffix():
    assert strip_for_search("Some Song (Remastered 2019)") == "Some Song"
    assert strip_for_search("Title - 2019 Mix") == "Title"
    assert strip_for_search("Plain Title") == "Plain Title"


def test_build_search_query_uses_stripped_title():
    t = _track(title="Some Song (Remastered)")
    assert build_search_query(t) == "Bicep Some Song"


def test_artist_similarity_exact():
    t = _track()
    c = YtCandidate(video_id="x", title="Glue (Official Audio)", uploader="Bicep", duration_s=270)
    assert artist_similarity(t, c) > 0.0


def test_title_similarity_handles_accents():
    t = _track(title="Déjà Vu")
    c = YtCandidate(video_id="x", title="deja vu official audio", uploader="X", duration_s=200)
    assert title_similarity(t, c) > 0.3


def test_forbidden_penalty_hits_live_when_studio():
    t = _track(title="Glue")
    c = YtCandidate(video_id="x", title="Bicep Glue Live at Boiler Room", uploader="Boiler Room", duration_s=270)
    p = forbidden_penalty(t, c)
    assert p > 0


def test_forbidden_penalty_skips_live_when_already_in_track():
    t = _track(title="Glue (Live)")
    c = YtCandidate(video_id="x", title="Bicep Glue (Live at Boiler Room)", uploader="Boiler Room", duration_s=270)
    p = forbidden_penalty(t, c)
    assert p == 0


def test_score_picks_higher_artist_match():
    t = _track()
    cands = [
        YtCandidate(video_id="wrong", title="Glue Cover by John", uploader="John", duration_s=270),
        YtCandidate(video_id="right", title="Bicep - Glue", uploader="BicepVEVO", duration_s=270),
    ]
    best, _ = score(t, cands)
    assert best is not None
    assert best.candidate.video_id == "right"


def test_score_rejects_when_no_artist_match():
    t = _track()
    cands = [
        YtCandidate(video_id="w1", title="Random Song", uploader="Random", duration_s=270),
    ]
    best, _ = score(t, cands)
    assert best is None


def test_resolve_uses_fixture_search_fn():
    t = _track()
    def fake_search(query, n):
        assert "Bicep" in query and "Glue" in query
        return [
            YtCandidate(video_id="right", title="Bicep - Glue", uploader="BicepVEVO", duration_s=270),
        ]
    result = resolve(t, fake_search)
    assert isinstance(result, ResolvedTrack)
    assert result.youtube_video_id == "right"
    assert result.spotify is t


def test_resolve_returns_unmatched_when_no_candidates():
    t = _track()
    result = resolve(t, lambda q, n: [])
    assert isinstance(result, Unmatched)
    assert result.best_candidate_video_id is None


# --- is_same_recording: a YouTube-playlist video vs a Spotify song ---------
# A wrong "same" drops a song the user added by hand, so these pin the cases
# where `score()` would say "match" but the video is a different version.


def _video(title, *, uploader="Some Channel", duration_s=270.0):
    return YtCandidate(video_id="v", title=title, uploader=uploader, duration_s=duration_s)


def test_same_recording_other_upload_of_same_song():
    t = _track()
    assert is_same_recording(t, _video("Bicep - Glue (Official Audio)", duration_s=272))


def test_same_recording_ignores_feat_suffix_in_spotify_title():
    t = _track(title="Jerusalema (feat. Nomcebo Zikode)", artist="Master KG, Nomcebo Zikode",
               duration_ms=333_000)
    assert is_same_recording(t, _video("Master KG - Jerusalema", duration_s=335))


def test_same_recording_matches_whole_words_only():
    # "live" is a version word; "Alive" must not trip it.
    t = _track(title="Alive", artist="Empire of the Sun", duration_ms=200_000)
    assert is_same_recording(t, _video("Empire of the Sun - Alive", duration_s=201))


def test_same_recording_allows_version_word_the_spotify_song_has():
    t = _track(title="Cyclone - Dub Mix", artist="Dub Pistols", duration_ms=300_000)
    assert is_same_recording(t, _video("Dub Pistols - Cyclone (Dub Mix)", duration_s=301))


def test_extended_mix_is_not_the_same_recording():
    t = _track(title="Strobe", artist="deadmau5", duration_ms=210_000)
    assert not is_same_recording(t, _video("deadmau5 - Strobe (Extended Mix)", duration_s=637))


def test_bootleg_of_same_length_is_not_the_same_recording():
    # Real entry from the user's UKG playlist.
    t = _track(title="Superstylin'", artist="Groove Armada", duration_ms=299_000)
    v = _video("Groove Armada - Superstylin' (WillyJ Bootleg) [FREEDOWNLOAD]",
               uploader="SWL 2TON", duration_s=299)
    assert not is_same_recording(t, v)


def test_remix_of_similar_length_is_not_the_same_recording():
    t = _track(title="Opal", artist="Bicep", duration_ms=330_000)
    assert not is_same_recording(t, _video("Bicep - Opal (Four Tet Remix)", duration_s=335))


def test_plain_upload_is_not_the_spotify_remix():
    # Real pair from the match cache, lengths forced equal: the version word is
    # on the Spotify side this time.
    t = _track(title="Aerodynamic - Daft Punk Remix", artist="Daft Punk", duration_ms=371_000)
    assert not is_same_recording(t, _video("Daft Punk - Aerodynamic", duration_s=371))


def test_other_song_by_same_artist_is_not_the_same_recording():
    t = _track()
    assert not is_same_recording(t, _video("Bicep - Opal", duration_s=270))


def test_artistless_youtube_music_upload_with_near_exact_length_is_the_same_recording():
    # Real entry from the user's Deep playlist: YouTube Music lists only the
    # song title, and the channel names no artist.
    t = _track(title="Infrasona", artist="GSSG", duration_ms=373_740)
    assert is_same_recording(t, _video("Infrasona", uploader="Release - Topic", duration_s=374))


def test_artistless_upload_needs_near_exact_length():
    t = _track(title="Infrasona", artist="GSSG", duration_ms=373_740)
    assert not is_same_recording(t, _video("Infrasona", uploader="Release - Topic", duration_s=380))


def test_unknown_video_length_is_not_the_same_recording():
    t = _track()
    assert not is_same_recording(t, _video("Bicep - Glue", duration_s=None))


def test_unknown_spotify_length_is_not_the_same_recording():
    t = _track(duration_ms=0)
    assert not is_same_recording(t, _video("Bicep - Glue", duration_s=270))
