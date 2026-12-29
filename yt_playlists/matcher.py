"""Spotify track → upload resolution.

Split into:
- `score(track, candidates) -> Match | NoMatch`  — pure function; testable
                                                   with fixture data.
- `resolve(track, search_fn) -> ResolvedTrack | Unmatched` — thin I/O wrapper.
- `is_same_recording(track, candidate) -> bool` — stricter pure check for
  "this YouTube-playlist video is a copy of that Spotify song".
- `is_certainly_same_recording(track, candidate) -> bool` — stricter still: good
  enough to download an upload that no YouTube search found for the song.
- `is_same_version_but_longer(track, candidate) -> bool` — what `resolve` settles
  for when nobody has the right length.

`resolve` asks YouTube for the song's ISRC first: the code that names one exact
recording, which YouTube indexes for uploads that labels deliver. Only when that
finds nothing does it search by words and let `score` choose.

Signal set ported from spotDL (artist similarity, exponential duration decay,
a penalty for version words like live/bootleg/remix the original title lacks).
On top of the score, `_refusal` rules out uploads that can't be the song, and an
upload `is_same_recording` recognises always goes before one it doesn't.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from . import config
from .tracks import Candidate, ResolvedTrack, SpotifyTrackMeta, Unmatched

# Unicode letter (any script) + decimal digit. Matches Cyrillic, Estonian õäöü,
# CJK, etc. The earlier [a-z0-9]+ silently dropped non-Latin scripts entirely.
_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_PARENTHETICAL_RE = re.compile(r"[\(\[\{][^\)\]\}]*[\)\]\}]")
_SUFFIX_DASH_RE = re.compile(r"\s+-\s+.*$")  # " - 2019 Remaster", " - Live", etc.
_FEATURING_RE = re.compile(r"\s+(?:feat|ft|featuring)\b.*?(?=\s-\s|$)", re.IGNORECASE)
_BRACKETED_GUEST_RE = re.compile(r"[\(\[]\s*(?:feat|ft|featuring|with)\b[^\)\]]*[\)\]]", re.IGNORECASE)
_PART_RE = re.compile(r"\bpart\s*(\d+|[ivx]+)\b")
_YEAR_RE = re.compile(r"(?:19|20)\d\d")
_APOSTROPHES = str.maketrans("", "", "'’‘ʼ`´")
_SPELLED_OUT = {"pt": "part"}

# Channels YouTube fills from label deliveries end in " - Topic"; most name the artist
# ("Burial - Topic"), these name nobody.
_AUTOMATIC_CHANNEL_SUFFIX = " - Topic"
_NAMELESS_CHANNELS = ("Release - Topic", "Various Artists - Topic")


# ---------------------------------------------------------------------------
# Pure functions
# ---------------------------------------------------------------------------


def normalize_text(s: str) -> str:
    """Lowercase, strip accents/diacritics, keep underlying letters (incl. Cyrillic/CJK).

    Use NFKD to decompose accented letters into base+combining, then drop the
    combining marks (Unicode category Mn). Crucially do NOT `encode("ascii", "ignore")`
    — that wipes Cyrillic/Greek/CJK entirely, which is what caused tracks like
    `ЗОМБ — Даже не половина` to score 0 against any candidate.
    Apostrophes go too: "It's" and "Its" are one word.
    """
    s = unicodedata.normalize("NFKD", s.translate(_APOSTROPHES))
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return s.lower()


def tokens(s: str) -> set[str]:
    return {_SPELLED_OUT.get(word, word) for word in _TOKEN_RE.findall(normalize_text(s))}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def coverage(needle: set[str], haystack: set[str]) -> float:
    """Fraction of `needle` tokens present in `haystack`. Asymmetric on purpose:
    a candidate title with extra words (year, "Official Video") shouldn't penalize
    the match when the track's own tokens are fully present."""
    if not needle:
        return 0.0
    return len(needle & haystack) / len(needle)


def strip_for_search(title: str) -> str:
    """The song's own name: the title without `(Remastered)`, `- 2019 Mix`, `feat. X`.
    A title that is nothing but such a part stays whole."""
    return _name_outside_brackets(title) or title.strip()


def _name_outside_brackets(title: str) -> str:
    out = _PARENTHETICAL_RE.sub("", title)
    out = _SUFFIX_DASH_RE.sub("", out)
    return _FEATURING_RE.sub("", out).strip()


_ARTIST_SPLIT_RE = re.compile(r"\s*[,&]\s*|\s+(?:feat\.?|ft\.?|with)\s+", re.IGNORECASE)


def _individual_artists(track: SpotifyTrackMeta) -> list[str]:
    """The credited artists, without tags like the country in "Antares (UK)"."""
    names = (a.strip() for a in _ARTIST_SPLIT_RE.split(track.artist))
    return [_PARENTHETICAL_RE.sub("", a).strip() or a for a in names if a]


def name_queries(track: SpotifyTrackMeta) -> list[str]:
    """Word searches for `track` that work on any site, in the order to try them.

    The full title finds the right mix; the bare song name finds uploads that
    don't spell the version the way Spotify does.
    """
    song = strip_for_search(track.title)
    if not song:
        return []
    return _without_repeats(f"{track.artist} {track.title}", f"{track.artist} {song}")


def build_search_queries(track: SpotifyTrackMeta) -> list[str]:
    """`name_queries`, then one that reaches the artist's automatic YouTube channel,
    which the others often miss for lesser-known songs."""
    by_name = name_queries(track)
    if not by_name:
        return []
    main_artist = next(iter(_individual_artists(track)), "")
    return _without_repeats(*by_name, f"{strip_for_search(track.title)} {main_artist} Topic")


def _without_repeats(*queries: str) -> list[str]:
    return list(dict.fromkeys(" ".join(q.split()) for q in queries))


def artist_similarity(track: SpotifyTrackMeta, candidate: Candidate) -> float:
    """For multi-artist tracks, take the MAX coverage across individual artists.

    Spotify often lists 2–5 collaborators in `artist`; YouTube titles typically
    credit only the primary (or the most-searchable) one. Averaging coverage
    across ALL token sets unfairly penalizes legitimate matches; we instead
    reward "any one credited artist is clearly present in the candidate".
    Falls back to the previous combined-tokens behaviour when the artist string
    doesn't split into multiples.
    """
    if not track.artist:
        return 0.0
    haystack = tokens(f"{candidate.uploader or ''} {candidate.title}")
    individual_artists = _individual_artists(track)
    if not individual_artists:
        return 0.0
    return max(_share_named(a, haystack) for a in individual_artists)


def _names_artist(track: SpotifyTrackMeta, candidate: Candidate) -> bool:
    """The video or its channel names one of the credited artists."""
    words = tokens(f"{candidate.uploader or ''} {candidate.title}")
    return any(_is_named(artist, words) for artist in _individual_artists(track))


def _is_named(artist: str, words: set[str]) -> bool:
    name = tokens(artist)
    share = _share_named(artist, words)
    enough_words = share * len(name) >= min(config.MATCH_ARTIST_MIN_WORDS, len(name))
    return enough_words and share >= config.MATCH_ARTIST_MIN_SIMILARITY


def _share_named(artist: str, words: set[str]) -> float:
    """How much of the artist's name is in `words`; "Atom TM" is all of "AtomTM"."""
    written_together = "".join(_TOKEN_RE.findall(normalize_text(artist)))
    return 1.0 if written_together in words else coverage(tokens(artist), words)


def title_similarity(track: SpotifyTrackMeta, candidate: Candidate) -> float:
    """Coverage of track-title tokens in candidate title."""
    return coverage(tokens(track.title), tokens(candidate.title))


def duration_score(track: SpotifyTrackMeta, candidate: Candidate) -> float:
    """Exponential decay over seconds delta. 0s diff → 1.0; 10s diff → ~0.61."""
    if candidate.duration_s is None or track.duration_s <= 0:
        return 0.5  # neutral when unknown
    delta = abs(candidate.duration_s - track.duration_s)
    return math.exp(-config.MATCH_DURATION_DECAY_PER_SEC * delta)


def forbidden_penalty(track: SpotifyTrackMeta, candidate: Candidate) -> float:
    """Rank down videos whose title has version words the Spotify song doesn't.

    E.g., a studio track matched to a 'Live' or 'Bootleg' video.
    """
    added = _only_in_video(_version_words, track, candidate)
    return config.MATCH_VERSION_WORD_PENALTY * len(added)


@dataclass(frozen=True)
class _Score:
    candidate: Candidate
    score: float
    artist_sim: float
    title_sim: float
    duration_sim: float
    penalty: float


def score_candidate(track: SpotifyTrackMeta, candidate: Candidate) -> _Score:
    """Combine signals into a 0..100 score."""
    a = artist_similarity(track, candidate)
    t = title_similarity(track, candidate)
    d = duration_score(track, candidate)
    base = 40 * a + 30 * t + 30 * d
    penalty = forbidden_penalty(track, candidate)
    return _Score(candidate, base - penalty, a, t, d, penalty)


def score(
    track: SpotifyTrackMeta, candidates: list[Candidate]
) -> tuple[_Score | None, list[_Score]]:
    """Return (best, all_ranked): the exact recording first, then by score.
    best is None if no candidate can be the song."""
    if not candidates:
        return None, []
    ranked = sorted(
        (score_candidate(track, c) for c in candidates),
        key=lambda s: _preference(track, s),
        reverse=True,
    )
    best = next((s for s in ranked if _refusal(track, s) is None), None)
    return best, ranked


def _refusal(track: SpotifyTrackMeta, scored: _Score) -> str | None:
    """Why this upload can't be the song, in words for the log; None if it can."""
    candidate = scored.candidate
    if not _core_title_covered(track, candidate):
        return "closest upload has another title"
    gap = _length_gap(track, candidate)
    if gap is None:
        return "closest upload has no known length"
    if gap > config.MATCH_MAX_LENGTH_GAP_S:
        lengths = f"closest upload is {candidate.duration_s:.0f} s long, the song {track.duration_s:.0f} s"
        if _may_be_longer_version(track, candidate) and not is_same_version_but_longer(track, candidate):
            return f"{lengths}, and its title doesn't say it's the same version"
        return lengths
    if added := _only_in_video(_wrong_sounds, track, candidate):
        return f"closest upload has another sound ({', '.join(sorted(added))})"
    if missing := _wrong_sounds(track.title) - _wrong_sounds(candidate.title):
        return f"closest upload isn't the {', '.join(sorted(missing))} version"
    if _names_nobody(candidate) and is_same_recording(track, candidate):
        return None   # naming no artist costs it the score, but title and length settle it
    if not _names_artist(track, candidate):
        return "closest upload doesn't name the artist"
    if scored.score < config.MATCH_THRESHOLD:
        return f"below threshold (best score {scored.score:.1f} < {config.MATCH_THRESHOLD})"
    return None


def _preference(track: SpotifyTrackMeta, scored: _Score) -> tuple[bool, float]:
    """Sort key: a fan version that names the artist can outscore the exact upload that doesn't."""
    return is_same_recording(track, scored.candidate), scored.score


def _names_nobody(candidate: Candidate) -> bool:
    return candidate.uploader in _NAMELESS_CHANNELS


def _is_another_artists_channel(track: SpotifyTrackMeta, candidate: Candidate) -> bool:
    """An automatic channel that names an artist, and not one of the song's."""
    return (
        (candidate.uploader or "").endswith(_AUTOMATIC_CHANNEL_SUFFIX)
        and not _names_nobody(candidate)
        and not _names_artist(track, candidate)
    )


def is_same_recording(track: SpotifyTrackMeta, candidate: Candidate) -> bool:
    """Is `candidate` the very recording `track` is, not just the same song?

    Stricter than `score()`, which picks from search results already about this
    track and settles for a remix or bootleg of the right length when there is
    nothing better. Here a wrong "yes" means a song the user added to a YouTube
    playlist never gets downloaded, so every signal must agree and anything
    unknown counts as "no".

    The artist is the one signal that may be missing: YouTube Music uploads
    name only the song, on channels like "Release - Topic". A near-exact
    length then stands in for it.
    """
    gap = _length_gap(track, candidate)
    if gap is None or gap > config.SAME_RECORDING_MAX_LENGTH_GAP_S:
        return False
    if not _core_title_covered(track, candidate) or _versions_differ(track, candidate):
        return False
    return _names_artist(track, candidate) or (
        gap <= config.SAME_RECORDING_TITLE_ONLY_MAX_GAP_S
        and bool(_name_outside_brackets(track.title))     # "(Intro)" alone says too little
        and not _is_another_artists_channel(track, candidate)
    )


def is_certainly_same_recording(track: SpotifyTrackMeta, candidate: Candidate) -> bool:
    """`is_same_recording`, strict enough to download `candidate` as the song.

    For uploads no YouTube search found for it: the user's playlists hold other
    songs too, and on SoundCloud anyone uploads anything. If the title has words
    nothing explains ("Re-Fix", "Groove Express"), the upload has to name the
    artist and be as long as the song almost to the second.
    """
    if not is_same_recording(track, candidate):
        return False
    return not _unexplained_words(track, candidate) or (
        _names_artist(track, candidate)
        and _length_gap(track, candidate) <= config.SAME_RECORDING_TITLE_ONLY_MAX_GAP_S
    )


def is_same_version_but_longer(track: SpotifyTrackMeta, candidate: Candidate) -> bool:
    """Spotify often has a shortened version where YouTube has just the full one.

    Without the length to go by, the titles have to settle it: the artist, and
    no word on either side that tells of another version or another song.
    """
    return (
        _may_be_longer_version(track, candidate)
        and _core_title_covered(track, candidate)
        and _names_artist(track, candidate)
        and not _versions_differ(track, candidate)
        and not _telling_words(_whose_version(track.title) - tokens(candidate.title))
        and not _unexplained_words(track, candidate)
    )


def _may_be_longer_version(track: SpotifyTrackMeta, candidate: Candidate) -> bool:
    """By its length alone."""
    if candidate.duration_s is None or track.duration_s <= 0:
        return False
    shortest = track.duration_s + config.MATCH_MAX_LENGTH_GAP_S
    return shortest < candidate.duration_s <= track.duration_s * config.LONGER_VERSION_MAX_RATIO


def _unexplained_words(track: SpotifyTrackMeta, candidate: Candidate) -> set[str]:
    """Words of the video title that Spotify's title and artist don't have. The album
    explains nothing: an upload called like the album may hold several of its songs."""
    return _telling_words(tokens(candidate.title) - tokens(f"{track.title} {track.artist}"))


def _telling_words(words: set[str]) -> set[str]:
    """`words` without years and those any video title may carry."""
    return {word for word in words - config.TITLE_FILLER_WORDS if not _YEAR_RE.fullmatch(word)}


def _length_gap(track: SpotifyTrackMeta, candidate: Candidate) -> float | None:
    """Seconds between the two lengths; None when either is unknown."""
    if candidate.duration_s is None or track.duration_s <= 0:
        return None
    return abs(candidate.duration_s - track.duration_s)


def _core_title_covered(track: SpotifyTrackMeta, candidate: Candidate) -> bool:
    """Every word of the Spotify title, minus "(feat. …)" / "- Radio Edit"-style
    tails, appears in the video title. "and" doesn't count: it may be an "&"."""
    words = tokens(strip_for_search(track.title))
    return coverage(words - {"and"} or words, tokens(candidate.title)) == 1.0


def _versions_differ(track: SpotifyTrackMeta, candidate: Candidate) -> bool:
    """The titles name different versions of the song: a version word ("remix",
    "bootleg", …) on one side only, another remixer, or another part number."""
    named = _version_words(track.title)
    if named - _version_words(candidate.title) or _only_in_video(_version_words, track, candidate):
        return True
    if _part_numbers(track.title) != _part_numbers(candidate.title):
        return True
    return bool(named) and not _whose_version(track.title) <= tokens(candidate.title)


def _version_words(title: str) -> set[str]:
    """Whole words only: "Alive" is not "live"."""
    return (tokens(title) & config.VERSION_WORDS) | _wrong_sounds(title)


def _wrong_sounds(title: str) -> set[str]:
    words = tokens(title)
    return {start for start in config.MATCH_WRONG_SOUND_WORDS if any(w.startswith(start) for w in words)}


def _only_in_video(
    words_in: Callable[[str], set[str]], track: SpotifyTrackMeta, candidate: Candidate
) -> set[str]:
    """What `words_in` finds in the video title but not in the song's title. A word
    the Spotify artist explains ("Dub Pistols" → "dub") doesn't count."""
    return words_in(candidate.title) - words_in(track.title) - words_in(track.artist)


def _whose_version(title: str) -> set[str]:
    """The words that tell one remix from another: all but the guests, whom video
    titles often leave out, and words every version may carry."""
    without_guests = _FEATURING_RE.sub("", _BRACKETED_GUEST_RE.sub("", title))
    return tokens(without_guests) - {"and", "mix", "version", "original"}


def _part_numbers(title: str) -> set[str]:
    return set(_PART_RE.findall(re.sub(r"\bpt\b\.?", "part", normalize_text(title))))


# ---------------------------------------------------------------------------
# I/O wrapper
# ---------------------------------------------------------------------------

SearchFn = Callable[[str, int], list[Candidate]]
FindFn = Callable[[SpotifyTrackMeta], Candidate | None]


def resolve(
    track: SpotifyTrackMeta,
    search_fn: SearchFn,
    *,
    own_uploads: Sequence[Candidate],
    find_on_soundcloud: FindFn,
) -> ResolvedTrack | Unmatched:
    """The upload to download for `track`: the first of these there is.

    1. the exact recording on YouTube, by its code, then by words;
    2. the exact recording in the user's own YouTube playlists (`own_uploads`);
    3. another version of the right length on YouTube;
    4. the exact recording on SoundCloud;
    5. a longer version: the user's own, else the shortest on YouTube.

    `search_fn(query, n_candidates) -> list[Candidate]` is injected so tests
    can supply fixture data. It raises when YouTube doesn't answer; an empty
    list means YouTube has nothing. `find_on_soundcloud` raises likewise.
    """
    by_code = _find_by_recording_code(track, search_fn)
    if by_code is not None:
        return by_code
    best, seen = _search_by_words(track, search_fn)
    if best is not None and is_same_recording(track, best.candidate):
        return _matched_by_words(track, best)
    if own := find_in_own_playlists(track, own_uploads):
        return own
    if best is not None:
        return _matched_by_words(track, best)
    if upload := find_on_soundcloud(track):
        return _matched(track, upload, "found on SoundCloud")
    if longer := _longer_version(track, [s.candidate for s in seen], own_uploads):
        return _matched(
            track, longer, f"longer version ({longer.duration_s:.0f} s, the song {track.duration_s:.0f} s)"
        )
    return _unmatched(track, seen)


def find_in_own_playlists(track: SpotifyTrackMeta, own_uploads: Sequence[Candidate]) -> ResolvedTrack | None:
    """The exact recording, if the user has it in a YouTube playlist."""
    own = next((c for c in own_uploads if is_certainly_same_recording(track, c)), None)
    return _matched(track, own, "in one of your YouTube playlists") if own else None


def _search_by_words(track: SpotifyTrackMeta, search_fn: SearchFn) -> tuple[_Score | None, list[_Score]]:
    """(best, everything seen). best: the exact recording, as soon as a search finds
    it, else the best other version of the right length."""
    seen: list[_Score] = []
    other_version: _Score | None = None
    for query in build_search_queries(track):
        best, ranked = score(track, search_fn(query, config.YT_SEARCH_CANDIDATES))
        seen += ranked
        if best is not None and is_same_recording(track, best.candidate):
            return best, seen
        if best is not None and (other_version is None or best.score > other_version.score):
            other_version = best
    return other_version, seen


def _longer_version(
    track: SpotifyTrackMeta, found: Sequence[Candidate], own_uploads: Sequence[Candidate]
) -> Candidate | None:
    """The user's own upload goes first, or the folder would get theirs and another.
    One that doesn't name the artist is recognised by the length of the one found."""
    if own := _shortest_longer_version(track, own_uploads):
        return own
    shortest = _shortest_longer_version(track, found)
    if shortest is None:
        return None
    full_song = track.lasting(shortest.duration_s)
    return next((c for c in own_uploads if is_certainly_same_recording(full_song, c)), shortest)


def _shortest_longer_version(track: SpotifyTrackMeta, uploads: Sequence[Candidate]) -> Candidate | None:
    longer = [c for c in uploads if is_same_version_but_longer(track, c)]
    return min(longer, key=lambda c: c.duration_s, default=None)


def _matched(track: SpotifyTrackMeta, upload: Candidate, reason: str) -> ResolvedTrack:
    return ResolvedTrack(
        video_id=upload.video_id, spotify=track, match_reason=reason, length_s=upload.duration_s,
    )


def _matched_by_words(track: SpotifyTrackMeta, best: _Score) -> ResolvedTrack:
    return ResolvedTrack(
        video_id=best.candidate.video_id,
        spotify=track,
        match_score=best.score,
        match_reason=(
            f"matched artist_sim={best.artist_sim:.2f} title_sim={best.title_sim:.2f} "
            f"duration_sim={best.duration_sim:.2f} penalty={best.penalty:.1f}"
        ),
        length_s=best.candidate.duration_s,
    )


def _find_by_recording_code(track: SpotifyTrackMeta, search_fn: SearchFn) -> ResolvedTrack | None:
    """The upload YouTube lists under the song's ISRC, if it is as long as the song.

    Measured 2026-12-29: 464 of 501 codes found an upload that long, and all 464
    had the song's title. The artist alone is accepted too, because titles may be
    spelled in another alphabet; neither means the hit isn't about the code.
    """
    if not track.isrc:
        return None
    for candidate in search_fn(track.isrc, 1):
        gap = _length_gap(track, candidate)
        if (
            gap is not None
            and gap <= config.SAME_RECORDING_TITLE_ONLY_MAX_GAP_S
            and (_core_title_covered(track, candidate) or _names_artist(track, candidate))
            and not _only_in_video(_wrong_sounds, track, candidate)
        ):
            return _matched(track, candidate, f"matched recording code {track.isrc}")
    return None


def _unmatched(track: SpotifyTrackMeta, seen: list[_Score]) -> Unmatched:
    """Keeps the closest upload as a starting suggestion the user can override with."""
    if not seen:
        return Unmatched(
            spotify=track, best_candidate_video_id=None, best_score=0.0,
            reason="YouTube found nothing",
        )
    closest = max(seen, key=lambda s: (_core_title_covered(track, s.candidate), s.score))
    return Unmatched(
        spotify=track,
        best_candidate_video_id=closest.candidate.video_id,
        best_score=closest.score,
        reason=_refusal(track, closest) or "",
    )
