# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project overview

Spotify-first music library downloader with a Homebrew-style live multi-bar dashboard. The user curates playlists in Spotify, tags them `[DJ]` in the description. The tool reads those playlists via the Spotify Web API, matches each track to an upload on YouTube or SoundCloud, downloads MP3 V0 with full ID3 tags + embedded cover art, and lands them in mood-named folders.

YouTube is the audio backend, with SoundCloud for songs it doesn't have (no Spotify decryption; the user explicitly ruled out account-ban-risk paths like librespot). The matcher is in-house: it asks YouTube for the song's ISRC (the code of one exact recording) first, then searches by words and scores the results with spotDL's signal set (artist coverage, exponential duration decay, a penalty for version words like live/cover/remix).

`download_playlists.sh` is a thin launcher; all logic lives in the `yt_playlists` package.

## Essential commands

### Setup and run

```bash
# Install runtime requirements (macOS)
brew install ffmpeg deno uv
# deno is REQUIRED: yt-dlp uses it to solve YouTube JS challenges. Without it the
# player_client set collapses to android_vr and 403 / "Sign in to confirm" errors
# become much more common.

# One-time auth setup (see README §Setup)
cp config/playlists.toml.example config/playlists.toml
cp .env.example .env  # paste your SPOTIFY_CLIENT_ID

# Run
./download_playlists.sh
```

### Development

```bash
# Unit tests (pure-function cases)
uv run --extra dev pytest

# Linter
uv run --extra dev ruff check yt_playlists/ tests/

# Direct invocation (bypasses launcher's .env sourcing — set env var first)
SPOTIFY_CLIENT_ID="..." uv run python -m yt_playlists [--debug] [--no-dashboard]

# CLI help
uv run python -m yt_playlists --help

# Diagnostic: list every Spotify playlist + tag-match verdict
uv run --env-file .env python diagnose_spotify.py

# Diagnostic: run discover + resolve + plan, no downloads (validates match quality)
uv run --env-file .env python diagnose_resolve.py [--doubles]

# Force re-auth with Spotify
./download_playlists.sh --logout
```

## Architecture

### Phases (orchestrated in `yt_playlists/pipeline.py::Pipeline`)

1. **DISCOVER** — `sources/spotify_discover.py` walks `GET /me/playlists`, filters by `[DJ]` tag in description; `sources/youtube.py` extracts each URL in `playlists.toml[sources.youtube]`. Both yield `DiscoveredPlaylist` records.
2. **RESOLVE** (Spotify only) — for each `SpotifyTrackMeta`: check `overrides.toml` → check `match_cache.json` → else search: by ISRC, then full title, bare song name, and the artist's "… - Topic" channel, stopping at the first upload `is_same_recording` recognises. When no search finds the exact recording, the first of these there is (`matcher.resolve`): the exact recording in the user's own YouTube playlists; another version of the right length on YouTube (remix, live, bootleg); the exact recording on SoundCloud; a longer version (`is_same_version_but_longer`), the user's own upload before the shortest on YouTube, so the folder doesn't get both. Else log to `unmatched.txt` with what was wrong with the closest upload. A saved longer version gives way when the user adds the exact recording to a YouTube playlist. Threading via `ThreadPoolExecutor(RESOLVE_PARALLEL=8)`. Resolutions cached; unmatched songs are searched again every run. A song in several playlists is looked up once. When a site refuses searches, all workers wait together (see Waiting for YouTube); songs it never answered for are `status=not-searched`, not unmatched, and get no longer version either: it would be saved and the right one never looked for again.
3. **PLAN** — `playlist_plan.plan()` groups results by sanitized folder name. Same-folder collisions (Spotify + YouTube target the same name — exact, case-sensitive) merge with an explicit `merge_note`. A YouTube video that `matcher.is_same_recording` says is one of the folder's Spotify songs is skipped (`PlannedFolder.skipped_copies`, a `copy-skipped` line each in the run log, count in the summary); a Spotify song that got a longer version is compared by that version's length (`ResolvedTrack.recording`), and one whose video is in `dead-videos.txt` doesn't count. A longer version is itself skipped as a copy when the Spotify playlist also has the full song. The rule leans to keeping: a wrong skip loses a song, a wrong keep is a duplicate. Remaining dedup is by `video_id`; Spotify-meta wins on conflicts.
4. **DOWNLOAD** — `downloader.Downloader` runs one `folder_download.FolderDownload` per folder, which builds its yt-dlp opts, including a `MetadataPP` that mutates `info_dict` at `pre_process` time so Spotify-canonical artist/title/album/date flows through `FFmpegMetadata` into the final ID3 tags. It also sets the `purl` tag by which files are recognised later.
5. **CLEAN UP** — `cleanup.plan_cleanup()` reads every MP3 in the planned folders (`local_files.scan_folder`: video id from the `purl` tag, artist, title, length) and `apply_cleanup()` moves song files a folder holds twice to `~/Music/_Removed from <OUTPUT_ROOT name> <date>/<folder>/` (`doubles.py`) and puts back artist tags an old version overwrote with the title's first part (`artist_fix.py`). Doubles are told from the plan, never from names: a Spotify song's own video saved twice, or a `skipped_copies` upload whose file is within `DOUBLES_MAX_LENGTH_GAP_S` of the song's file. A file in a Traktor playlist (`traktor_playlists.py`) never moves, and the whole step is skipped while Traktor runs. A moved copy is dropped from the archive so it can come back if its Spotify song leaves the playlist. `diagnose_resolve.py --doubles` previews it.
6. **SUMMARY** — `summary.render_final_summary()` shows per-folder source breakdown, songs left out, what the clean-up moved and fixed, and what the next run has to pick up (songs left and why, songs that failed, playlists not read).

### Module map

- `__main__.py` — CLI args, phase orchestration
- `config.py` — paths, thresholds, ports, tag regex (CENTRALIZED — no other module hardcodes these)
- `pipeline.py` — `Pipeline` class wraps the phase wiring
- `playlist_plan.py` — `PlannedFolder` dataclass + `plan()` dedup+merge logic
- `matcher.py` — pure `score(track, candidates)` + `resolve(track, search_fn)` I/O wrapper, which runs the searches in order (ISRC, then `build_search_queries`). `score` ranks with spotDL-style signals; `_refusal` rules out what can't be the song however well it scores: over `MATCH_MAX_LENGTH_GAP_S` off in length, another title, `MATCH_WRONG_SOUND_WORDS` on one side only (karaoke, cover, …), no artist (unless it's a "Release - Topic" upload of near-exact length). Also `is_same_recording(track, candidate)`: the stricter "this YouTube-playlist video is that Spotify song" check: every core title word, the same version (no version word on one side only, same remixer, same part number), and either the artist with length within `SAME_RECORDING_MAX_LENGTH_GAP_S`, or — for uploads that name no artist, but never on another artist's "X - Topic" channel — length within `SAME_RECORDING_TITLE_ONLY_MAX_GAP_S`
  Also `is_certainly_same_recording`, for uploads that no YouTube search found for the song (the user's playlists, SoundCloud): title words that nothing explains need a named artist and a near-exact length; and `is_same_version_but_longer`: up to `LONGER_VERSION_MAX_RATIO` times as long, names the artist, and neither title has a word that the other, the artist or `TITLE_FILLER_WORDS` don't explain
- `uploads.py` — the one place that knows sites and ids: `video_id` is a bare YouTube id or `soundcloud:<number>`; to and from page links (`purl` tag), history lines, and yt-dlp's messages
- `soundcloud.py` — `SoundCloud.find(track)`: `scsearchN:` via yt-dlp, then opens each upload that fits, because search results don't say which are protected, previews or blocked. Those are passed over; protection is never worked around
- `yt_search.py` — `YouTubeSearch`: `ytsearchN:` via yt-dlp with `extract_flat="in_playlist"` for performance, shared by all matcher workers. An empty list means YouTube has nothing; `NoAnswer` means it didn't answer
- `match_cache.py` — JSON cache with `version` envelope + atomic incremental writes + full SpotifyTrackMeta snapshots
- `overrides.py` — `spotify_overrides.toml` reader, checked BEFORE cache + matcher
- `tracks.py` — `Candidate` (+ `from_flat_entry`, shared by search and playlist scan), `SpotifyTrackMeta`, `UnresolvedTrack`, `ResolvedTrack`, `Unmatched` (`searched=False`: a site didn't answer), `SkippedCopy`, `PlannedFolder`
- `outcomes.py` — `OutcomeReason` (`DONE`/`EMPTY`/`GAVE_UP`/`STOPPED`/`ERROR`), `PlaylistOutcome` (+ `songs_left`, `songs_failed`, `gave_up`)
- `failures.py` — `Failure` (`REFUSED`/`NO_CONNECTION`/`VIDEO`/`UNCLEAR`) and `failure_in()`: the one place that reads yt-dlp's wording to tell why something wasn't sent
- `backoff.py` — `Backoff.turn()` (shared waiting, see Waiting for YouTube), `Tries` (how often one song is asked for), `ask()` for searches and playlists, `NoAnswer` / `GaveUp` / `Stopped`
- `archive.py` — `sanitize_name` (Windows-safe), `archive_path(<folder>__<id>.txt)` keyed by stable playlist ID
- `unavailable.py` — `UnavailableTracker` (per-run unavailable list, persistent `dead-videos.txt`, whose videos are never matched again)
- `run_log.py` — the run log: `configure()` once per process, `event()` for every line (see Logging below)
- `ydl_logger.py` — yt-dlp's logger interface → `ytdlp` events tagged with folder/video/Spotify id; also hands errors and warnings to whoever listens (`SongWatch`)
- `downloader.py` — PROVIDER-AGNOSTIC; eats `PlannedFolder` instances, picks the new songs, runs the folders side by side
- `folder_download.py` — `FolderDownload`: one folder's queue, song by song (ask, save into the library, or decide what a failure means); `SongWatch` (yt-dlp's hooks and messages for the current song); `ydl_opts()`
- `dashboard.py` — three `Dashboard` impls behind one Protocol: `BarDashboard` (rich Progress), `SummaryDashboard` (single live line), `PlainDashboard` (no TTY)
- `summary.py` — final report with per-folder source breakdown
- `orphan_cleaner.py` — `--clean-orphans` subcommand
- `file_names.py` — `FILE_NAME_TEMPLATE` (the downloader's outtmpl), `file_names_for()` (the name a download gets, via yt-dlp's own `prepare_filename`), `next_available_name()` (the " (2)" rule); the one place names are defined
- `local_files.py` — `LocalFile`, `scan_folder()` (ffprobe, `FILE_SCAN_PARALLEL` workers)
- `doubles.py` — `find_doubles()` (pure) + `move_out()`; `Why` is the log's `why=` value
- `artist_fix.py` — `find_artist_fixes()` (pure) + `fix_artist()` (ffmpeg `-c copy -id3v2_version 3` to a non-.mp3 temp file, then `os.replace`)
- `cleanup.py` — the CLEAN UP phase: `plan_cleanup()` (read-only), `apply_cleanup()` (moves, fixes, `double-moved` / `artist-fixed` / `*-failed` events), `CleanupReport`
- `traktor_playlists.py` — `playlist_track_keys()` from collection.nml; `path_key()` (NFC + casefold: the Mac disk ignores both)
- `traktor_sync.py`, `traktor_smartlists.py`, `discovery_dates.py` — `--sync-traktor-dates`: Traktor's Imported column from Spotify's added-at dates, plus the Sync smart lists
- `config_loader.py` — TOML reader for `playlists.toml`
- `sources/` — `Source` Protocol + impls
  - `sources/spotify_client.py` — spotipy HTTP wrapper (paging, retry); an expired or withdrawn sign-in (Spotify ends it 180 days after signing in) is dropped and the sign-in page opened again
  - `sources/spotify_discover.py` — `[DJ]` tag filter + `SpotifyTrackMeta` extraction
  - `sources/youtube.py` — yt-dlp `extract_flat` for YT URLs in config
- `auth/spotify_pkce.py` — PKCE flow on `127.0.0.1:8765`, port fail-fast, token chmod 600
- `postprocessors/spotify_metadata.py` — custom yt-dlp PP run at `pre_process` so mutations reach FFmpegMetadata

### Logging

One file, `logs/yt-playlists.log` (`config.RUN_LOG`), appended by every run; `run_log.py` documents the line shape. Rules for code that logs:

- Write every line with `run_log.event(log, "<event-name>", key=value, ...)` on a `logging.getLogger(__name__)` logger inside the `yt_playlists` package. Plain `log.info("text")` or a logger outside the package is formatted as a foreign library's `lib=… msg=…` line, and at WARNING+ also printed to the terminal.
- Event names are the grep surface the README documents (`scanned`, `resolved`, `copy-skipped`, `downloaded`, …): renaming one is a user-facing change. `spotify=` always holds a Spotify track id and `video=` an upload's id (`uploads.py`), on every event, so one grep on an id follows a song through a run.
- Never `logging.basicConfig()` or a bare `StreamHandler()`: they write over rich's live dashboard. `run_log.configure()` is the only setup; it is idempotent and `shutdown()` undoes it (tests use that).
- Every `YoutubeDL(...)` gets `logger=YDLLogger(...)` and `color: "never"`, or yt-dlp prints straight to the terminal with colour codes.
- The file rotates only at run start (`RUN_LOG_MAX_BYTES`, `RUN_LOG_BACKUPS`), so a run never spans two files. `unmatched.txt` is not a log: it's the paste-ready override list, rewritten each run.

### Waiting for YouTube (`backoff.py`)

YouTube limits a client without a sign-in to roughly 300 videos or 1000 page requests an hour, then refuses "for up to an hour" (yt-dlp wiki, Extractors). One song costs us ~6 requests (measured 2026-12-29), so a new computer's ~600 songs will meet the limit; an everyday run won't.

- **Every request to YouTube or SoundCloud goes through `Backoff.turn()`** (or `ask()`), before the request. A yt-dlp `match_filter` is too late: it runs after the video's page requests, so "skipping" the rest of a run still sends them.
- One `Backoff` for YouTube playlists + searches and one for SoundCloud's searches (both in `Pipeline`), one for downloads (`downloader.download_backoff()`, shared by all folders): their limits differ. The few SoundCloud downloads share the last one. After a pause one turn tests; as soon as it is answered (for a song: when sound comes in), the rest follow.
- What a failure does depends on its `Failure`:

| `Failure` | Waiting | The song |
|---|---|---|
| `REFUSED` | everyone, longer each time (`DOWNLOAD_PAUSES_S`), then `DOWNLOAD_PACE_AFTER_REFUSAL_S` between songs | back in the queue, as often as it takes |
| `NO_CONNECTION` | everyone, short waits first (`RECONNECT_PAUSES_S`) | back in the queue, `TRIES_WITHOUT_CONNECTION` in all |
| `UNCLEAR`, e.g. a 403 | nobody, unless `UNCLEAR_FAILURES_THAT_STOP` different songs fail in a row: one pause, then the run ends | `TRIES_WHEN_UNCLEAR`, then `songs_failed` |
| `VIDEO` (also a SoundCloud track that is protected, gone or only a preview) | nobody: the site did answer | listed as unavailable, its cached match dropped |

- **A 403 on a video is that song's own problem until many fail like it.** For searches and playlists a 403 is a refusal; on a single SoundCloud track it is that track's problem (`VIDEO`).
- YouTube words the request limit like an unavailable video ("Video unavailable. This content isn't available, try again later"), and yt-dlp sometimes mentions it only in a warning. So `failure_in` looks for refusals first, in errors and warnings, and nothing is recorded as unavailable before it has decided.
- Only a file that went through yt-dlp's last step (`SongWatch.saved_file`) goes into the library, one song at a time and before the next is asked for: yt-dlp's archive lists a song as soon as it is done, so one still in the temp folder when a waiting run is killed would never be downloaded again. If it can't be saved, it is taken out of the archive again.
- `download_playlists.sh` keeps the Mac awake (`caffeinate`) while a run waits; a closed lid still puts it to sleep.
- Not measured yet: a real limit. The pauses and the pace come from yt-dlp's documentation; the `download-paused` lines of the first run on an empty computer will show whether they fit.

### yt-dlp options (built in `folder_download.ydl_opts`)

- `format: config.AUDIO_FORMAT`: the best sound, never SoundCloud's 30-second preview. `soundcloud.py` asks with the same one
- `skip_unavailable_fragments: False`: SoundCloud sends a song in pieces, and yt-dlp would leave out a lost one and call the song finished
- `postprocessors`: `MetadataPP` (at `pre_process`; also parses `Artist - Title` for YT-only tracks) → FFmpegExtractAudio (MP3 V0) → FFmpegMetadata → EmbedThumbnail
- `extractor_args: {youtube: {player_client: ["default", "web_embedded"]}}` — `web_embedded` doesn't need PO Token; fallback when bot-check fires
- `remote_components: ["ejs:github"]` — fetches the EJS JS-challenge solver, runs it through deno
- `concurrent_fragment_downloads: 2` — 10 parallel × 5 fragments = 50 streams was tripping YouTube's 429
- `ignoreerrors: "only_download"` — playlist-level errors propagate; per-video errors get logged + skipped
- `retries` / `fragment_retries` / `extractor_retries: 0` — asking again is decided by `FolderDownload` and `Tries` alone

### Key design decisions

1. **Pure-Python pipeline**: uses `yt_dlp` as a library (`YoutubeDL` class), not subprocess. Progress arrives as structured dicts from `progress_hooks`. No stdout regex parsing.
2. **Audio comes from YouTube, then SoundCloud**: Spotify provides metadata. Audio decryption (librespot etc.) is ToS-violating + account-ban risk; copy protection on SoundCloud is respected the same way. SoundCloud has only what YouTube lacks: of 509 songs searched from nothing on 2026-12-29, YouTube had 502 in the right length, SoundCloud 3 more, and 2 came as longer versions.
3. **Matcher is in-house**: spotDL's matching logic ported (~150 lines) rather than depending on spotDL the package — Feb 2026 Spotify Dev Mode changes broke spotDL's shared Client ID model; per-user PKCE side-steps that fragility.
4. **`MetadataPP` runs at `pre_process`**: critical — `post_process` would append it AFTER `FFmpegMetadata`, by which time tags are already written. Pre-process mutates `info_dict` so the downstream postprocessor chain sees Spotify-canonical values.
5. **Archive key includes playlist ID**: `<folder>__<id>.txt` survives source-side playlist renames.
6. **Cache is schema-versioned**: `{"version": 1, "entries": {...}}`. Mismatch on load = treat as missing, don't crash.
7. **Fix the matcher before pinning a song**: the library must rebuild from the playlists alone on an empty computer, and `spotify_overrides.toml` isn't in git. When a song matches wrong, find the rule that let it through and add the real case to `tests/test_matcher.py`; an override is for songs no rule can tell apart.
8. **Folder name = playlist title (sanitized)**: Spotify-derived and YouTube-derived names merge when they collide. Logged at scan time so the merge is explicit.

### yt-dlp version pin

`pyproject.toml` pins yt-dlp to a **nightly (.dev) floor**. YouTube's 2026-08-17
enforcement wave broke every stable-2026.07.04 client for experiment-enrolled
videos (android_vr: 403 on all formats; web/android: SABR-only, no URLs; ios:
PO-token-gated; tv: DRM-flagged). The fix lives on master only (android_vr
dropped from defaults, new `visionos` client). Symptom if this regresses: a
single video 403s deterministically at download time and is left out run after
run ("N song(s) failed" in the summary); when it hits every video,
`UNCLEAR_FAILURES_THAT_STOP` in a row pause the run once and then end it.
PO token providers (bgutil) do NOT fix this class of failure — tested and
rejected 2026-08-19. Return to a stable floor once a release ships with these
changes.

### Configuration

- `OUTPUT_ROOT` env var overrides destination (default: `<repo parent>/Synced Music`).
- `REMOVED_FILES_ROOT` env var overrides where the clean-up's holding folders go (default `~/Music`; not next to `OUTPUT_ROOT`, because `~/Music/Download` is Traktor's music folder and it would import them back). `apply_cleanup` refuses a holding folder inside `OUTPUT_ROOT`.
- `SPOTIFY_CLIENT_ID` env var (from `.env`) is required.
- `SPOTIFY_REDIRECT_PORT` env var overrides default 8765 (must also update Spotify dev-app redirect URI to match).
- All tunables (`MATCH_THRESHOLD`, `MATCH_ARTIST_MIN_SIMILARITY`, `MATCH_ARTIST_MIN_WORDS`, `MATCH_MAX_LENGTH_GAP_S`, `MATCH_WRONG_SOUND_WORDS`, `VERSION_WORDS`, `SAME_RECORDING_MAX_LENGTH_GAP_S`, `SAME_RECORDING_TITLE_ONLY_MAX_GAP_S`, `LONGER_VERSION_MAX_RATIO`, `TITLE_FILLER_WORDS`, `SEARCH_PAUSES_S`, `SOUNDCLOUD_PAUSES_S`, `DOWNLOAD_PAUSES_S`, `DOWNLOAD_PACE_AFTER_REFUSAL_S`, `RECONNECT_PAUSES_S`, `UNCLEAR_FAILURES_THAT_STOP`, `DOUBLES_MAX_LENGTH_GAP_S`, `RESOLVE_PARALLEL`, `DOWNLOAD_STAGGER_SECONDS`, etc.) centralized in `yt_playlists/config.py`.

## Common development tasks

### Tuning the matcher

Score thresholds and signal weights are in `config.py`. The matcher's pure-function design means you can run `diagnose_resolve.py`, see the per-track decisions as `resolved` lines in `logs/diagnose-resolve.log` (its own log, so a dry run never looks like the last real run), tweak a constant, blow away `logs/match_cache.json` (only if changing scoring weights — threshold changes don't invalidate cached matches), and re-run for a fast iteration loop.

`MATCH_ARTIST_MIN_SIMILARITY`, `MATCH_ARTIST_MIN_WORDS`, `MATCH_WRONG_SOUND_WORDS` and `VERSION_WORDS` also feed `is_same_recording`, so changing them also changes which YouTube-playlist songs get skipped as copies — and, through the clean-up, which already-downloaded copies the next run moves out of the library (the `SAME_RECORDING_*` constants too). Preview with `diagnose_resolve.py --doubles` before a real run. Nothing caches those decisions; they're re-made every run. `TITLE_FILLER_WORDS` and `LONGER_VERSION_MAX_RATIO` decide which longer versions are taken; those already saved stay as they are until `logs/match_cache.json` is removed. `DOUBLES_MAX_LENGTH_GAP_S` is a separate, file-to-file check that tuning the copy check never loosens. `MATCH_THRESHOLD` and the scoring weights don't affect the skips.

### Adding a new dashboard mode

1. Subclass `Dashboard` in `dashboard.py`, implement `start/stop/add_playlist`.
2. Implement a `PlaylistTaskHandle` with `update_song`, `song_completed`, `playlist_completed`.
3. Add mode string to `make_dashboard()` factory and `__main__._pick_dashboard_mode`.

### Modifying download behavior

yt-dlp options live in `folder_download.ydl_opts`. Format string for paths is `outtmpl`. `FFmpegExtractAudio` does MP3 conversion (`preferredquality="0"` = LAME V0).

### Testing changes

```bash
uv run --extra dev pytest                 # full suite, ~2 s
uv run --extra dev ruff check yt_playlists/ tests/
```

Tests never touch Spotify, YouTube or SoundCloud. Matcher fixtures simulate ytsearch results so threshold/scoring changes can be regression-tested without network. The clean-up tests make 1-second MP3s with ffmpeg (already required) in `tmp_path`, because what they check — tags, cover art and sound surviving a rewrite, what `scan_folder` reads — only exists in real files.

### Linting

`ruff` is configured in `pyproject.toml`. Auto-fixes most issues with `ruff check --fix`.

## Output format

- Files: `<OUTPUT_ROOT>/<Sanitized Playlist Name>/Artist - Song Title.mp3` (`file_names.FILE_NAME_TEMPLATE`; the clean-up uses the same template to tell a current file from an old one)
- Title max 100 chars (yt-dlp `%(title).100s`)
- Audio quality: 0 (LAME V0 VBR, ~245 kbps avg)
- ID3v2.3 tags (broad compatibility) from Spotify-canonical metadata when available, falling back to an `Artist - Title` parse for YouTube-only tracks
- Cover art: video thumbnail embedded as APIC frame
- Filename uses Spotify's `,` separator for multi-artist tracks (not YouTube's `+ `)

## What this project is NOT

- **Not a Spotify ripper** — we never download audio from Spotify. Only metadata.
- **Not a continuous sync service** — runs on demand, not as a daemon.
- **Not for non-personal use** — Spotify's Feb 2026 Dev Mode changes cap each dev app to 5 users; this is personal-account scope.

## Old workflow being replaced

Pre-v0.3 was a 4-step manual workflow: curate in Spotify → mirror to YT playlist → sync via Soundiiz → download YT playlist via `download_playlists.sh`. The matcher in v0.3 replaces Soundiiz; metadata via Spotify Web API replaces the YT playlist mirror; net result is one step (`./download_playlists.sh`).
