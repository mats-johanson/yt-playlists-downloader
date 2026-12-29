import pytest

from yt_playlists.matcher import (
    artist_similarity,
    build_search_queries,
    forbidden_penalty,
    is_certainly_same_recording,
    is_same_recording,
    is_same_version_but_longer,
    score,
    strip_for_search,
    title_similarity,
)
from yt_playlists.matcher import resolve as resolve_with
from yt_playlists.tracks import Candidate, ResolvedTrack, SpotifyTrackMeta, Unmatched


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


def _nowhere(track):
    return None


def resolve(track, search, *, own_uploads=(), find_on_soundcloud=_nowhere):
    return resolve_with(track, search, own_uploads=own_uploads, find_on_soundcloud=find_on_soundcloud)


def _video(title, *, uploader="Some Channel", duration_s=270.0):
    return Candidate(video_id="v", title=title, uploader=uploader, duration_s=duration_s)


def test_strip_for_search_drops_parentheticals_and_dash_suffix():
    assert strip_for_search("Some Song (Remastered 2019)") == "Some Song"
    assert strip_for_search("Title - 2019 Mix") == "Title"
    assert strip_for_search("Plain Title") == "Plain Title"


def test_strip_for_search_keeps_a_title_that_is_all_brackets():
    assert strip_for_search("(Intro)") == "(Intro)"


def test_search_queries_go_from_the_full_title_to_the_artist_channel():
    # Benny Benassi: without "Benny Extra Long Mix" the search mostly returned other versions.
    t = _track(artist="Benny Benassi, The Biz", title="Love Is Gonna Save Us - Benny Extra Long Mix")
    assert build_search_queries(t) == [
        "Benny Benassi, The Biz Love Is Gonna Save Us - Benny Extra Long Mix",
        "Benny Benassi, The Biz Love Is Gonna Save Us",
        "Love Is Gonna Save Us Benny Benassi Topic",
    ]


def test_strip_for_search_drops_guests_named_outside_brackets():
    assert strip_for_search("Rinse & Repeat feat. Kah-Lo - Radio Edit") == "Rinse & Repeat"
    assert strip_for_search("Left Foot Forward") == "Left Foot Forward"


def test_search_queries_are_not_repeated_for_a_plain_title():
    assert build_search_queries(_track()) == ["Bicep Glue", "Glue Bicep Topic"]


def test_artist_similarity_exact():
    t = _track()
    c = Candidate(video_id="x", title="Glue (Official Audio)", uploader="Bicep", duration_s=270)
    assert artist_similarity(t, c) > 0.0


def test_title_similarity_handles_accents():
    t = _track(title="Déjà Vu")
    c = Candidate(video_id="x", title="deja vu official audio", uploader="X", duration_s=200)
    assert title_similarity(t, c) > 0.3


def test_forbidden_penalty_hits_live_when_studio():
    t = _track(title="Glue")
    c = Candidate(video_id="x", title="Bicep Glue Live at Boiler Room", uploader="Boiler Room", duration_s=270)
    p = forbidden_penalty(t, c)
    assert p > 0


def test_forbidden_penalty_skips_live_when_already_in_track():
    t = _track(title="Glue (Live)")
    c = Candidate(video_id="x", title="Bicep Glue (Live at Boiler Room)", uploader="Boiler Room", duration_s=270)
    p = forbidden_penalty(t, c)
    assert p == 0


def test_score_picks_higher_artist_match():
    t = _track()
    cands = [
        Candidate(video_id="wrong", title="Glue Cover by John", uploader="John", duration_s=270),
        Candidate(video_id="right", title="Bicep - Glue", uploader="BicepVEVO", duration_s=270),
    ]
    best, _ = score(t, cands)
    assert best is not None
    assert best.candidate.video_id == "right"


def test_score_rejects_when_no_artist_match():
    t = _track()
    cands = [
        Candidate(video_id="w1", title="Random Song", uploader="Random", duration_s=270),
    ]
    best, _ = score(t, cands)
    assert best is None


# --- score: which uploads are never the song --------------------------------
# Real cases from the 2026-12-29 replay of all 509 Spotify songs.


def _pick(track, *videos):
    best, _ = score(track, list(videos))
    return best.candidate.title if best else None


def test_upload_of_another_length_is_refused_even_with_the_exact_title():
    t = _track(title="FS Melody", artist="Jeigo", duration_ms=232_000)
    assert _pick(t, _video("Jeigo – FS Melody", duration_s=434)) is None


def test_upload_without_a_length_is_refused():
    assert _pick(_track(), _video("Bicep - Glue", duration_s=None)) is None


def test_karaoke_in_russian_is_refused():
    t = _track(title="#ТАМАДА - Оригинал микс", artist="MiyaGi, Endspiel", duration_ms=259_280)
    karaoke = _video("#тамада (Караоке версия)", uploader="Miyagi & Andy Panda - Topic", duration_s=259)
    single = _video("#тамада (Сингл)", uploader="Miyagi & Andy Panda - Topic", duration_s=260)
    assert _pick(t, karaoke) is None
    assert _pick(t, karaoke, single) == "#тамада (Сингл)"


def test_instrumental_is_accepted_when_spotify_has_the_instrumental():
    t = _track(title="It's up to Me - Instrumental", artist="Chaos In The CBD", duration_ms=370_000)
    assert _pick(t, _video("Chaos In The CBD - It's Up To Me (Instrumental)", duration_s=371))


def test_other_song_sharing_only_the_mix_name_is_refused():
    t = _track(title="In My Heart - Original Mix", artist="David Glass", duration_ms=400_000)
    assert _pick(t, _video("Lets Go House (Original Mix)", uploader="David Glass - Topic", duration_s=400)) is None


def test_plain_upload_beats_a_rework_of_the_same_length():
    t = _track(title="Archangel", artist="Burial", duration_ms=238_000)
    rework = _video("Burial - Archangel (Uppermost Rework)", duration_s=238)
    plain = _video("Burial - Archangel", duration_s=240)
    assert _pick(t, rework, plain) == "Burial - Archangel"


def test_version_word_inside_another_word_is_no_penalty():
    assert forbidden_penalty(_track(), _video("Bicep - Glue (Discovery Records)")) == 0


def test_automatic_channel_upload_without_the_artist_needs_near_exact_length():
    t = _track(title="4U", artist="Pavv", duration_ms=261_200)
    assert _pick(t, _video("4U", uploader="Release - Topic", duration_s=262)) == "4U"
    assert _pick(t, _video("4U", uploader="Release - Topic", duration_s=266)) is None


def test_ordinary_channel_without_the_artist_is_refused():
    # Same title and length on somebody's own channel: a different song.
    t = _track(title="Bellamor", artist="Pastacas", duration_ms=200_000)
    assert _pick(t, _video("Bellamor", uploader="Vanesa Martinez", duration_s=200)) is None


def test_half_an_artist_name_is_not_the_artist():
    t = _track(title="Harder, Better, Faster, Stronger", artist="Daft Punk", duration_ms=224_000)
    assert _pick(t, _video("Daft Hands - Harder, Better, Faster, Stronger", duration_s=225)) is None


def test_two_words_of_a_long_artist_name_are_enough():
    t = _track(title="Ndzi Teke Riendzo", artist="Joe Shirimani Na Bangoni Bandawu")
    assert _pick(t, _video("Joe Shirimani - Ndzi Teke Riendzo"))


def test_country_tag_is_not_part_of_the_artist_name():
    t = _track(title="Power of The People", artist="Antares (UK)")
    assert _pick(t, _video("Antares - Power of The People (Original Mix)", uploader="KONFLICT."))


def test_artist_name_written_as_one_word_is_the_artist():
    t = _track(title="Ich bin meine Maschine", artist="Atom TM")
    assert _pick(t, _video("Ich bin meine Maschine", uploader="AtomTM - Topic"))


def test_automatic_channel_of_another_artist_is_refused():
    t = _track(title="Home", artist="Bicep", duration_ms=212_000)
    assert _pick(t, _video("Home", uploader="Michael Buble - Topic", duration_s=213)) is None


def test_versions_that_are_never_the_song_are_refused():
    for version in ("Acapella", "8D Audio", "REACTION", "Piano Tutorial", "Karaokeversion", "Instrumentals",
                    "инструментальная версия", "cover by John", "Tribute to Bicep", "кавер"):
        assert _pick(_track(), _video(f"Bicep - Glue ({version})")) is None, version


def test_song_named_like_a_version_is_accepted():
    t = _track(title="Cover Me", artist="Björk")
    assert _pick(t, _video("Björk - Cover Me"))


def test_vocal_upload_is_not_the_instrumental():
    t = _track(title="It's up to Me - Instrumental", artist="Chaos In The CBD")
    assert _pick(t, _video("Chaos In The CBD - It's Up To Me")) is None


def test_spelling_of_the_title_does_not_matter():
    for ours, theirs in (("It's up to Me", "Its Up To Me"), ("Dont Stop", "Don’t Stop"), ("Rinse and Repeat", "Rinse & Repeat"),
                         ("Groove Pt. 2", "Groove Part 2"), ("Glue feat. Someone", "Glue")):
        assert _pick(_track(title=ours), _video(f"Bicep - {theirs}")), ours


def test_exact_upload_beats_a_live_one_that_names_the_artist():
    t = _track(title="4U", artist="Pavv", duration_ms=261_000)
    live = _video("Pavv - 4U (Live)", duration_s=262)
    assert _pick(t, live, _video("4U", uploader="Release - Topic", duration_s=261)) == "4U"


# --- resolve: the order searches are tried in --------------------------------


class _FakeSearch:
    """Answers from {query: results}; remembers what was asked."""

    def __init__(self, answers):
        self.answers, self.asked = answers, []

    def __call__(self, query, n):
        self.asked.append(query)
        return self.answers.get(query, [])


def test_recording_code_is_searched_first_and_settles_it():
    t = _track(isrc="GBCFB1700339", duration_ms=270_000)
    search = _FakeSearch({"GBCFB1700339": [_video("Glue", uploader="Release - Topic", duration_s=270)]})
    result = resolve(t, search)
    assert isinstance(result, ResolvedTrack)
    assert result.match_score is None and "recording code" in result.match_reason
    assert search.asked == ["GBCFB1700339"]


def test_recording_code_hit_needs_no_matching_title():
    # The code names the recording, so a transliterated title is fine.
    t = _track(isrc="UAX1", title="Босорканя", artist="Alina Pash", duration_ms=177_000)
    search = _FakeSearch({"UAX1": [_video("Bosorkanya", uploader="Alina Pash", duration_s=177)]})
    assert isinstance(resolve(t, search), ResolvedTrack)


def test_recording_code_hit_of_another_length_is_ignored():
    t = _track(isrc="GBCFB1700339")
    search = _FakeSearch({
        "GBCFB1700339": [_video("Some DJ set", duration_s=3600)],
        "Bicep Glue": [_video("Bicep - Glue", duration_s=270)],
    })
    result = resolve(t, search)
    assert isinstance(result, ResolvedTrack) and result.match_score is not None
    assert result.length_s == 270
    assert search.asked == ["GBCFB1700339", "Bicep Glue"]


def test_recording_code_hit_about_something_else_is_ignored():
    t = _track(isrc="GBCFB1700339")
    search = _FakeSearch({"GBCFB1700339": [_video("Rick Astley - Never Gonna Give You Up", duration_s=270)]})
    assert isinstance(resolve(t, search), Unmatched)


def test_other_version_is_used_only_when_no_search_finds_the_exact_one():
    t = _track(title="Archangel", artist="Burial", duration_ms=240_000)
    rework = Candidate("rework", "Burial - Archangel (Uppermost Rework)", duration_s=240)
    exact = Candidate("exact", "Archangel", uploader="Burial - Topic", duration_s=241)
    first, second = build_search_queries(t)
    assert resolve(t, _FakeSearch({first: [rework], second: [exact]})).video_id == "exact"
    assert resolve(t, _FakeSearch({first: [rework]})).video_id == "rework"


def test_exact_upload_ends_the_search():
    search = _FakeSearch({"Bicep Glue": [_video("Bicep - Glue")]})
    resolve(_track(), search)
    assert search.asked == ["Bicep Glue"]


def test_next_search_is_tried_when_the_first_finds_nothing_good():
    # Zaka Zaka: title searches returned only the 243 s version.
    t = _track(title="Zaka Zaka", artist="Toxicated Keys, Danger De Talented", duration_ms=292_000)
    search = _FakeSearch({
        "Toxicated Keys, Danger De Talented Zaka Zaka": [_video("Toxicated Keys - Zaka Zaka", duration_s=243)],
        "Zaka Zaka Toxicated Keys Topic": [_video("Zaka Zaka", uploader="Toxicated Keys - Topic", duration_s=293)],
    })
    result = resolve(t, search)
    assert isinstance(result, ResolvedTrack)
    assert len(search.asked) == 2


def test_unmatched_says_what_was_wrong_with_the_closest_upload():
    t = _track(title="Submarine - Original Mix", artist="Philth", duration_ms=337_000)
    result = resolve(t, lambda q, n: [_video("Philth - Submarine", duration_s=130)])
    assert isinstance(result, Unmatched)
    assert result.best_candidate_video_id == "v"
    assert result.reason == "closest upload is 130 s long, the song 337 s"


def test_closest_upload_is_the_right_song_before_a_better_scoring_other_one():
    t = _track(title="Submarine - Original Mix", artist="Philth", duration_ms=337_000)
    other = Candidate("other", "Regrets (Original Mix)", uploader="Philth - Topic", duration_s=337)
    vip = Candidate("vip", "Submarine", uploader="Someone", duration_s=130)
    result = resolve(t, lambda q, n: [other, vip])
    assert result.best_candidate_video_id == "vip"


def test_resolve_uses_fixture_search_fn():
    t = _track()
    def fake_search(query, n):
        assert "Bicep" in query and "Glue" in query
        return [
            Candidate(video_id="right", title="Bicep - Glue", uploader="BicepVEVO", duration_s=270),
        ]
    result = resolve(t, fake_search)
    assert isinstance(result, ResolvedTrack)
    assert result.video_id == "right"
    assert result.spotify is t


def test_resolve_returns_unmatched_when_no_candidates():
    t = _track()
    result = resolve(t, lambda q, n: [])
    assert isinstance(result, Unmatched)
    assert result.best_candidate_video_id is None


# --- resolve: when YouTube has no upload of the right length ------------------
# Jeigo and Catchment: Spotify has a shortened version, YouTube only the full one.

_JEIGO = _track(title="FS Melody", artist="Jeigo", album="We Are Not Nothing", duration_ms=232_258)
_FULL = Candidate("full", "Jeigo - FS Melody", uploader="Pets Recordings", duration_s=435)
_ON_SOUNDCLOUD = Candidate("soundcloud:1", "FS Melody", uploader="PETS Recordings", duration_s=232.3)


def _never(track):
    raise AssertionError("YouTube has the song")


def test_soundcloud_is_asked_only_when_youtube_has_nothing():
    resolve(_track(), lambda q, n: [_video("Bicep - Glue")], find_on_soundcloud=_never)
    resolve(_track(), lambda q, n: [_video("Bicep - Glue (Someone Bootleg)")], find_on_soundcloud=_never)


def test_right_length_on_soundcloud_goes_before_a_longer_version():
    result = resolve(_JEIGO, lambda q, n: [_FULL], find_on_soundcloud=lambda track: _ON_SOUNDCLOUD)
    assert (result.video_id, result.is_longer_version) == ("soundcloud:1", False)


def test_longer_version_is_taken_when_nobody_has_the_right_length():
    result = resolve(_JEIGO, lambda q, n: [_FULL], find_on_soundcloud=_nowhere)
    assert (result.video_id, result.length_s, result.is_longer_version) == ("full", 435, True)
    assert result.match_reason == "longer version (435 s, the song 232 s)"


def test_shortest_longer_version_is_taken():
    longest = Candidate("longest", "Jeigo - FS Melody (Original Mix)", duration_s=560)
    assert resolve(_JEIGO, lambda q, n: [longest, _FULL]).video_id == "full"


def test_longer_version_in_the_users_own_playlist_goes_before_other_uploads_of_it():
    # Real case: his upload names no artist, but is as long as the full version the search found.
    own = Candidate("own", "FS Melody (Original Mix)", uploader="Release - Topic", duration_s=434)
    result = resolve(_JEIGO, lambda q, n: [_FULL], own_uploads=[_video("Bicep - Opal"), own])
    assert (result.video_id, result.length_s) == ("own", 434)


def test_own_longer_version_is_used_whatever_the_search_finds():
    # Otherwise the folder would get both: they are too far apart in length to be told for copies.
    own = Candidate("own", "Jeigo - FS Melody (Original Mix)", duration_s=450)
    assert resolve(_JEIGO, lambda q, n: [_FULL], own_uploads=[own]).video_id == "own"
    assert resolve(_JEIGO, lambda q, n: [], own_uploads=[own]).video_id == "own"


def test_right_length_in_the_users_own_playlist_goes_before_soundcloud_and_longer_versions():
    own = Candidate("own", "Jeigo - FS Melody", uploader="Somebody", duration_s=232)
    result = resolve(_JEIGO, lambda q, n: [_FULL], own_uploads=[own], find_on_soundcloud=_never)
    assert (result.video_id, result.is_longer_version) == ("own", False)


def test_exact_upload_in_the_users_own_playlist_goes_before_a_bootleg():
    own = Candidate("own", "Bicep - Glue", duration_s=270)
    bootleg = Candidate("bootleg", "Bicep - Glue (Someone Bootleg)", duration_s=270)
    exact = Candidate("exact", "Bicep - Glue", duration_s=271)
    assert resolve(_track(), lambda q, n: [bootleg], own_uploads=[own]).video_id == "own"
    assert resolve(_track(), lambda q, n: [bootleg, exact], own_uploads=[own]).video_id == "exact"


def test_other_song_in_the_users_own_playlist_is_not_taken_for_this_one():
    # Real upload: the word and the length fit by chance, and nothing names the artist.
    t = _track(title="Groove", artist="Vigro Deep", album="", duration_ms=390_000)
    other = _video("Gudfella & Airrica - Groove Express", duration_s=391)
    assert isinstance(resolve(t, lambda q, n: [], own_uploads=[other]), Unmatched)


def test_unmatched_says_when_a_longer_upload_was_refused_for_its_title():
    result = resolve(_WANNA, lambda q, n: [_video("Catchment - Wanna (Extended)", duration_s=342)])
    assert result.reason == "closest upload is 342 s long, the song 204 s, and its title doesn't say it's the same version"


# --- is_certainly_same_recording: uploads that no search picked for the song -----

@pytest.mark.parametrize(("title", "off_s", "certain"), [
    ("Bicep - Glue", 8, True),
    ("B2. Bicep - Glue [JOULE010]", 1, True),       # as Lakür's on SoundCloud
    ("Bicep - Glue (Somebody Re-Fix)", 7, False),
    ("Bicep - Glue (Slow + Reverb)", 7, False),
    ("Glue", 1, True),
    ("Glue Express", 1, False),
])
def test_words_nothing_explains_need_the_artist_and_a_near_exact_length(title, off_s, certain):
    assert is_certainly_same_recording(_track(), _video(title, duration_s=270 + off_s)) is certain


# --- is_same_version_but_longer ------------------------------------------------------

_WANNA = _track(title="Wanna", artist="Catchment", album="Wanna", duration_ms=204_250)


@pytest.mark.parametrize("title", [
    "Catchment - Wanna", "Wanna (Original Mix)", "Catchment - Wanna [Official Audio] 2017",
    'Catchment - Wanna (12" Version)',
])
def test_full_version_of_a_shortened_song(title):
    assert is_same_version_but_longer(_WANNA, _video(title, uploader="Catchment - Topic", duration_s=342))


@pytest.mark.parametrize(("title", "duration_s"), [
    ("Wanna(Catchment) Vs Jack(Breach) Dj Will Santos", 286),       # real search result
    ("Catchment - Wanna (Kink Remix)", 342),
    ("Catchment - Wanna (Live)", 342),
    ("Catchment - Wanna (Karaoke)", 342),
    ("Catchment - Wanna (Slow + Reverb)", 342),
    ("Catchment - Wanna (Extended)", 342),      # official as often as a fan's own edit
    ("Catchment - Wanna 2", 342),
    ("Catchment - Wanna (Full EP)", 480),
    ("Catchment - Wanna Loop", 480),
    ("Somebody - Wanna", 342),
    ("Catchment - Jack", 342),
    ("Catchment - Wanna", 3600),
    ("Catchment - Wanna", 612),     # 3 times as long
    ("Wanna", 342),                 # nobody says it's theirs
    ("Catchment - Jack / Wanna", 600),
    ("Catchment - Wanna", 212),     # as long as the song, not longer
    ("Catchment - Wanna", 130),
    ("Catchment - Wanna", None),
])
def test_not_a_longer_version_of_the_song(title, duration_s):
    assert not is_same_version_but_longer(_WANNA, _video(title, uploader="Somebody", duration_s=duration_s))


@pytest.mark.parametrize(("ours", "theirs", "same"), [
    # Real songs whose mix has no word that tells versions apart.
    ("Rave (Dirt Mix)", "Head High - Rave", False),
    ("Rave (Dirt Mix)", "Head High - Rave (Dirt Mix)", True),
    ("Nectar Collector - Marco Faraone Warehouse Mix", "Head High - Nectar Collector (Original Mix)", False),
    ("The Push - Mixed", "Head High - The Push", True),
    ("Hey DJ - 2019 Remaster", "Head High - Hey DJ", True),
    ("Hey DJ - 2019 Edit", "Head High - Hey DJ (2012 Edit)", False),
    ("Music", "Head High (Official Video)", False),
])
def test_longer_version_is_of_the_same_mix(ours, theirs, same):
    t = _track(title=ours, artist="Head High", album="", duration_ms=200_000)
    assert is_same_version_but_longer(t, _video(theirs, duration_s=400)) is same


def test_two_songs_in_one_upload_are_not_a_longer_version_even_if_the_album_is_called_that():
    t = _track(title="Bby", artist="Overmono", album="Diamond Cut / Bby", duration_ms=270_000)
    assert not is_same_version_but_longer(t, _video("Overmono - Diamond Cut / Bby", duration_s=640))


def test_longer_version_of_a_remix_is_by_the_same_remixer():
    t = _track(title="Opal - Four Tet Remix", artist="Bicep, Four Tet", duration_ms=200_000)
    assert is_same_version_but_longer(t, _video("Bicep - Opal (Four Tet Remix)", duration_s=400))
    assert not is_same_version_but_longer(t, _video("Bicep - Opal (Hammer Remix)", duration_s=400))
    assert not is_same_version_but_longer(t, _video("Bicep - Opal", duration_s=400))


# --- is_same_recording: a YouTube-playlist video vs a Spotify song ---------
# A wrong "same" drops a song the user added by hand, so these pin the cases
# where `score()` would say "match" but the video is a different version.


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


def test_remix_by_somebody_else_is_not_the_same_recording():
    # Spotify credits the remixer as an artist too, which must not hide the difference.
    t = _track(title="Opal - Four Tet Remix", artist="Bicep, Four Tet", duration_ms=335_000)
    assert not is_same_recording(t, _video("Bicep - Opal (Hammer Remix)", duration_s=334))
    assert is_same_recording(t, _video("Bicep - Opal (Four Tet Remix)", duration_s=334))


def test_guest_missing_from_the_video_title_is_still_the_same_recording():
    t = _track(title="Rinse & Repeat (feat. Kah-Lo) - Radio Edit", artist="Riton, Kah-Lo")
    assert is_same_recording(t, _video("Riton - Rinse & Repeat (Radio Edit)"))


def test_other_part_is_not_the_same_recording():
    t = _track(title="Groove (Pt. 1)")
    assert not is_same_recording(t, _video("Bicep - Groove (Pt. 2)"))
    assert is_same_recording(t, _video("Bicep - Groove, Part 1"))


def test_acapella_is_not_the_same_recording():
    assert not is_same_recording(_track(), _video("Bicep - Glue (Acapella)"))


def test_all_bracket_title_needs_the_artist():
    t = _track(title="(Intro)", duration_ms=60_000)
    assert not is_same_recording(t, _video("Someone Else - Intro", duration_s=61))
    assert is_same_recording(t, _video("Bicep - Intro", duration_s=61))


def test_same_title_on_another_artists_automatic_channel_is_not_the_same_recording():
    t = _track(title="Home", duration_ms=212_000)
    assert not is_same_recording(t, _video("Home", uploader="Michael Buble - Topic", duration_s=213))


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
