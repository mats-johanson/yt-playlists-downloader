"""Paths, ports, thresholds, and the tag regex.

Every constant the rest of the package treats as tunable lives here.
TOML config overrides specific values at runtime; nothing else hardcodes them.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

# --- paths ---

PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_DIR.parent

OUTPUT_ROOT = Path(
    os.environ.get("OUTPUT_ROOT") or PROJECT_ROOT.parent / "Synced Music"
)

CONFIG_DIR = PROJECT_ROOT / "config"
PLAYLISTS_TOML = CONFIG_DIR / "playlists.toml"
OVERRIDES_TOML = CONFIG_DIR / "spotify_overrides.toml"

LOGS_DIR = PROJECT_ROOT / "logs"
ARCHIVES_DIR = LOGS_DIR / "archives"
MATCH_CACHE = LOGS_DIR / "match_cache.json"
# Every run appends here (see run_log.py); `grep run=<id>` shows one run.
# Rotated when a run starts and the file has reached RUN_LOG_MAX_BYTES,
# keeping RUN_LOG_BACKUPS older files (.1 newest). A normal run writes
# ~120 KB, mostly one ~190-byte `resolved` line per Spotify song (measured
# 2026-12-01 on 575 songs), so each file holds ~85 runs, ~340 in all.
# A --debug run writes yt-dlp's verbose output too: a few MB.
RUN_LOG = LOGS_DIR / "yt-playlists.log"
RUN_LOG_MAX_BYTES = 10 * 1024 * 1024
RUN_LOG_BACKUPS = 3
# The dry run (diagnose_resolve.py) logs separately so it never shows up as
# "the last run" in RUN_LOG.
DIAGNOSE_RUN_LOG = LOGS_DIR / "diagnose-resolve.log"
# Paste-ready "<spotify id> = <video id>" lines for spotify_overrides.toml;
# rewritten every run.
UNMATCHED_LOG = LOGS_DIR / "unmatched.txt"
# Persistent video-id ledger. Resists across runs; once a video here, the
# downloader refuses to attempt it again. Prevents re-spinning on known-dead
# content (account terminated, copyright, private, age-restricted).
DEAD_VIDEOS_FILE = LOGS_DIR / "dead-videos.txt"
# {video_id: {"added_at": ISO-8601, "source_playlist": "..."}}
# Populated during discover/resolve from Spotify's playlist_items.added_at
# (exact) and from YT-only playlist position (proxy). Consumed by the
# --sync-traktor-dates subcommand to overwrite Traktor's IMPORT_DATE so
# the library sorts by user discovery order, not by Traktor scan order.
DISCOVERY_DATES = LOGS_DIR / "discovery-dates.json"

# Traktor's library file: --sync-traktor-dates writes it; the clean-up reads its
# playlists so it never moves a file one of them uses. --traktor-nml overrides.
TRAKTOR_NML = Path.home() / "Documents" / "Native Instruments" / "Traktor 3.11.1" / "collection.nml"

USER_CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "yt-playlists"
SPOTIFY_TOKEN_FILE = USER_CONFIG_DIR / "spotify-token.json"

# --- parallelism / pacing ---

PARALLEL_JOBS = 10
FRAGMENT_CONCURRENCY = 2
DOWNLOAD_STAGGER_SECONDS = 1.0
RESOLVE_PARALLEL = 8                    # matcher workers
FILE_SCAN_PARALLEL = 8                  # ffprobe workers reading the library's tags; 8 read
                                        # 912 files in 7.7 s (2026-12-04), one alone takes ~50 s

# --- display ---

PLAYLIST_NAME_COL_WIDTH = 18

# --- Spotify ---

SPOTIFY_CLIENT_ID_ENV = "SPOTIFY_CLIENT_ID"
SPOTIFY_REDIRECT_PORT = int(os.environ.get("SPOTIFY_REDIRECT_PORT") or 8765)
SPOTIFY_REDIRECT_URI = f"http://127.0.0.1:{SPOTIFY_REDIRECT_PORT}/callback"
SPOTIFY_SCOPES = "playlist-read-private"

# Default tag — case-insensitive, word-bounded match. TOML can override.
# Format: a literal substring (e.g. "[DJ]"). The matcher wraps it with word
# boundaries at runtime so "seeing [DJ] play live" does NOT trigger.
DEFAULT_SPOTIFY_TAG = "[DJ]"


def spotify_tag_regex(tag: str) -> re.Pattern:
    """Word-bounded, case-insensitive match for `tag` in a description."""
    return re.compile(rf"(^|\s){re.escape(tag)}(\s|$)", re.IGNORECASE)


# --- Matcher signals (ported from spotDL signal weights) ---

# All weights apply in a 0..100-ish space; higher is better.
MATCH_DURATION_DECAY_PER_SEC = 0.05        # exp decay factor: score *= exp(-decay * delta_s)
MATCH_ARTIST_MIN_SIMILARITY = 0.4          # share of a credited artist's words the video must
                                            # have. Low, to catch long band names YT shortens:
                                            # "Joe Shirimani Na Bangoni Bandawu" appears as just
                                            # "Joe Shirimani".
MATCH_ARTIST_MIN_WORDS = 2                  # …and how many (a one-word name needs its one word).
                                            # Without this, one of two words was enough: "Daft
                                            # Hands" and "Daft Funk Live" passed for Daft Punk.
MATCH_VERSION_WORD_PENALTY = 15.0           # per VERSION_WORDS word only the video title has
MATCH_MAX_LENGTH_GAP_S = 10.0               # further off than this is another version, however well
                                            # the words match. Replayed 2026-12-29 over all 509
                                            # Spotify songs: of 498 picks, 8 were further off, all
                                            # wrong versions; most of the rest are within 3 s.
LONGER_VERSION_MAX_RATIO = 2.5              # When no upload has the song's length, one of the same
                                            # version may be up to this many times as long. Replayed
                                            # 2026-12-29 over all 509 Spotify songs with every upload
                                            # of the right length hidden: it picks for 70, at most 2.43
                                            # times as long. Uploads that only the title rules stop
                                            # (whole EPs, 1-hour loops) begin at 3.05 times.
TITLE_FILLER_WORDS = frozenset((
    # What a title may say without being about another song or version. Any other word that only
    # one side has rules out a longer version ("Wanna(Catchment) Vs Jack(Breach)" is a mashup), and
    # makes an upload from SoundCloud or the user's own playlists need a near-exact length.
    # Not "ep" or "album": those hold several songs. Not "extended": some are fans' own edits.
    "a", "and", "feat", "featuring", "ft", "the", "with",
    "audio", "hd", "hq", "lyric", "lyrics", "music", "official", "video", "visualiser", "visualizer",
    "12", "full", "mix", "mixed", "original", "remaster", "remastered", "version",
    "download", "free", "now", "out", "premiere",
))
MATCH_WRONG_SOUND_WORDS = (
    # Same length as the song but never the song, so refused outright, not just ranked lower.
    # Any word starting like this counts ("Karaokeversion", "Instrumentals", "минусовка").
    # Russian too: #ТАМАДА was matched to its "Караоке версия".
    "karaoke", "instrumental", "acapella", "acappella", "nightcore", "slowed", "sped", "8d",
    "cover", "tribute", "reaction", "tutorial",
    "караоке", "инструментал", "минус", "кавер",
)
MATCH_EXPLICIT_MISMATCH_PENALTY = 5.0
MATCH_THRESHOLD = 70.0                      # below this -> unmatched.
                                            # Tried 65 but it let in two false positives:
                                            #   - Cyrillic-vs-Latin transliteration cases where
                                            #     artist + duration matched but title_sim=0 → any
                                            #     same-duration track by the artist would pass.
                                            #   - Tracks where duration_sim was ~0.05 (1-min off)
                                            #     squeaked above 65 on artist+title alone.
                                            # 70 keeps the 0.4 artist_sim relaxation while
                                            # requiring corroborating signal strength.

# What to ask yt-dlp for: the best sound, but never SoundCloud's 30-second preview.
AUDIO_FORMAT = "bestaudio[format_id!*=preview]/best[format_id!*=preview]"

YT_SEARCH_CANDIDATES = 10                   # one page of YouTube results, so no slower than 5

SOUNDCLOUD_SEARCH_CANDIDATES = 10

# --- Waiting when a site doesn't answer (backoff.py) ---
# Each pause is followed by one test; a failed test starts the next pause, an answer
# starts the list over. Past the last pause, or MAX_WAIT in all, the run stops asking.

# Searches and playlist reading. Refusals began after ~900 searches in ~12 min and were over
# within 90 s (measured 2026-12-29); one yt-dlp user reports ~15 min (yt-dlp issue 18226).
# 509 songs matched from nothing took ~560 searches and weren't refused.
SEARCH_PAUSES_S = (60, 120, 240, 480)
SEARCH_MAX_WAIT_S = 30 * 60

# SoundCloud, asked only for the few songs YouTube doesn't have. It allows ~600 requests per
# 10 minutes (yt-dlp's wording) and a song takes ~10, so these are not expected to be used; short,
# so that SoundCloud being down costs a run little.
SOUNDCLOUD_PAUSES_S = (60, 120)
SOUNDCLOUD_MAX_WAIT_S = 3 * 60

# Downloads. YouTube limits a client without a sign-in "for up to an hour" (yt-dlp's wording),
# at ~300 videos or ~1000 page requests an hour (yt-dlp wiki, Extractors). The pauses add up to
# 95 min, so a limit that lasts the full hour is outwaited with room to spare.
DOWNLOAD_PAUSES_S = (5 * 60, 10 * 60, 20 * 60, 30 * 60, 30 * 60)
DOWNLOAD_MAX_WAIT_S = 4 * 60 * 60
DOWNLOAD_PACE_AFTER_REFUSAL_S = 22          # between two songs, all folders together, once refused.
                                            # One song costs ~6 requests (measured 2026-12-29), so
                                            # this is ~980 an hour. Not from the start: everyday
                                            # runs of a few songs never get near the limit.

# No internet: short waits first, since most drops are over in seconds; ~68 min in all.
RECONNECT_PAUSES_S = (10, 30, 60, 2 * 60, 5 * 60, 10 * 60, 20 * 60, 30 * 60)

TRIES_WHEN_UNCLEAR = 2                      # per song or search; the second after all the others
TRIES_WITHOUT_CONNECTION = 5                # each after a pause, so an outage uses them up slowly
UNCLEAR_FAILURES_THAT_STOP = 10             # different songs in a row. Lower and a few songs that
                                            # always fail with a 403 (2026-08-17) stop the good ones.

# --- Same-recording check (matcher.is_same_recording) ---
# Decides whether a video in a YouTube playlist is a copy of a song already in
# the same-named Spotify playlist, in which case it is skipped. Separate from
# MATCH_THRESHOLD on purpose: search ranks results that are already about the
# song and may settle for a remix or bootleg of the right length; this may not.
# Tuning these changes which YouTube-playlist songs get skipped — and, through
# the clean-up below, which already-downloaded copies get moved out of the
# library on the next run. Search uses them too, to tell the exact recording
# from other versions, and SAME_RECORDING_TITLE_ONLY_MAX_GAP_S for
# recording-code hits.

SAME_RECORDING_MAX_LENGTH_GAP_S = 10.0      # Measured 2026-12-01 over the 490 accepted matches
                                            # in logs/match_cache.json: 97% within 5 s of the
                                            # Spotify length, 98% within 10 s. Extended mixes and
                                            # radio edits differ by minutes.
SAME_RECORDING_TITLE_ONLY_MAX_GAP_S = 2.0   # Same check without the artist. YouTube Music uploads
                                            # list only the song title, on "Release - Topic" or
                                            # label channels. Their real copies in the 2026-12-01
                                            # run were all within 1.3 s (YouTube rounds to whole
                                            # seconds); across all 239,610 pairs of different
                                            # songs in the match cache, title + length within
                                            # 3 s matched none at their real lengths.
VERSION_WORDS = frozenset((
    # One of these (as a whole word), or of MATCH_WRONG_SOUND_WORDS, on only one
    # side — YouTube title or Spotify title — means a different version, even at
    # the same length. A video-side word the Spotify artist name explains ("Dub
    # Pistols") doesn't count. The same-recording check refuses such a video;
    # search takes it only when no search finds the exact recording.
    # No bare "mix": DJ music has "Original Mix" / "Club Mix" as the normal version.
    "live", "remix", "acoustic", "concert",
    "edit", "bootleg", "rework", "vip", "flip", "dub", "refix", "rmx",
    "mashup", "extended", "ремикс",
))

# --- Doubles clean-up (cleanup.py) ---
# A YouTube-playlist copy already on disk is moved out only when its file is
# this close in length to the Spotify song's own file. The copy check above
# compares a video's listed length with Spotify's; this compares the two files.
# Measured 2026-12-04 over the 44 such pairs in Synced Music: 37 within 1.08 s
# (median 0.06 s); the other 7 differ by 2.02–130 s — other edits the copy
# check let through. Tuning the copy check never loosens this.
DOUBLES_MAX_LENGTH_GAP_S = 2.0
# Moved-out files go to "<this>/_Removed from <OUTPUT_ROOT's name> <date>/<folder>/",
# never deleted. Not next to OUTPUT_ROOT: Traktor's music folder is ~/Music/Download,
# and it would import them back.
REMOVED_FILES_ROOT = Path(os.environ.get("REMOVED_FILES_ROOT") or Path.home() / "Music")

# --- dirs ---

def ensure_dirs() -> None:
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    ARCHIVES_DIR.mkdir(parents=True, exist_ok=True)
    USER_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
