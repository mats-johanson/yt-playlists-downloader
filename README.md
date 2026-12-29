# Spotify Crate Downloader

Download your Spotify playlists as fully-tagged MP3s, organized into mood-named folders.
You curate playlists in Spotify; this tool finds each track on YouTube (or on SoundCloud, when
YouTube doesn't have it), downloads it as MP3 V0, and writes proper ID3 tags from Spotify's
metadata plus cover art.

Files land in `../Synced Music/<Playlist Name>/Artist - Title.mp3`.

> Audio comes from YouTube and SoundCloud. Spotify is used only for your track lists and
> metadata — nothing is ever downloaded from Spotify.

## 1. Get the code

```bash
git clone https://github.com/mats-johanson/yt-playlists-downloader.git
cd yt-playlists-downloader
```

Everything below runs from inside this folder.

## 2. Install the tools

```bash
brew install ffmpeg deno uv
```

(macOS. `ffmpeg` converts audio, `deno` solves YouTube's bot challenges, `uv` runs the app.
Everything Python is installed automatically on first run.)

## 3. Connect your Spotify account

The tool reads playlists through Spotify's API, which needs a free personal "app" for the login:

1. Open <https://developer.spotify.com/dashboard> and click **Create app**.
2. Set **Redirect URI** to exactly `http://127.0.0.1:8765/callback`, tick the **Web API**, save.
3. Copy the app's **Client ID** (you don't need the secret).
4. Put it in a `.env` file at the project root:
   ```bash
   cp .env.example .env      # then paste your Client ID into SPOTIFY_CLIENT_ID
   ```

The first run opens your browser once to approve access; the login is cached after that.

## 4. Pick which playlists to download

In Spotify, add **`[DJ]`** anywhere in the **description** of each playlist you want downloaded.
That's the whole selection mechanism — tagged playlists are in, everything else is ignored.

## 5. Run

```bash
./download_playlists.sh
```

You'll see a live progress bar per playlist. When it finishes you get a summary of what
downloaded and anything that couldn't be matched. Re-run any time — already-downloaded tracks
are skipped, so it only fetches what's new.

### Songs saved twice

Older versions of the tool sometimes saved a song twice in one folder: the same video under an
old and a new name, or a YouTube-playlist upload of a song the Spotify playlist already has.
Each run ends by moving the extra file out, to `~/Music/_Removed from Synced Music <date>/<folder>/`
— never deleting it. The file that stays is the one in your Traktor playlists, or else the one
named the way a download is named today. A file in a Traktor playlist is never moved, and nothing
is touched while Traktor is open. Two uploads only count as one song when the planner skips the
YouTube one as a copy and the two files are within 2 seconds of each other in length. YouTube-only
songs and files the tool didn't download are left alone.

The same step puts back the artist tag on songs an older version tagged with the first part of
the title instead (artist "Submarine" for "Submarine - Original Mix").

rekordbox and Traktor show a moved file as missing; the song's other file is still in the folder.
To see what a run would move and fix before it does, run
`uv run --env-file .env python diagnose_resolve.py --doubles` — it changes nothing.

---

## Fixing a wrong match

The tool first asks YouTube for the exact recording Spotify has, by its recording code, and only
then searches by artist and title. An exact upload in one of your own YouTube playlists comes next,
before a remix or bootleg of the same length. If there is no upload of the right length at all, it
looks for the exact recording on SoundCloud; copy-protected tracks there are passed over. If that
fails too, it takes a longer version from YouTube, when the title says it is the same artist, song
and mix: Spotify sometimes has a shortened version where YouTube has only the full one. It would
rather leave a song out than download a karaoke version or a mashup.

The summary names the songs that came in a longer version. When you find the right one, add it to
a YouTube playlist with the same name: the next run downloads it. The longer file stays until you
delete it.

After a run, `logs/unmatched.txt` lists the songs it left out, with what was wrong with the
closest upload. They are looked up again on every run. The best fix
for one that YouTube does have is adding the video to a YouTube playlist with the same name (see
[Options](#options)); that also works on a new computer. To pin a video on this computer only, drop
a line into `config/spotify_overrides.toml`:

```toml
# <spotify_track_id> = "<youtube_video_id>"
"3n3Ppam7vgaVa1iaRUc9Lp" = "dQw4w9WgXcQ"
```

The end-of-run summary also counts the songs that were skipped because the Spotify playlist already
has them, mostly uploads in your YouTube playlists; the log lists each one as a `copy-skipped` line,
with the Spotify track id and the skipped video id. If the file you got for that song is the wrong
video, the same override line fixes it.

## The log

Every run appends to `logs/yt-playlists.log`: one line per thing that happened, each starting with
the time, the run's id and what happened. The summary at the end of a run prints the command
that shows just that run. To find something across runs, search the file:

```bash
grep 'run=20261201-220305 ' logs/yt-playlists.log      # everything one run did
grep -E 'scanned|not-tagged' logs/yt-playlists.log | grep 'Tribal'   # was Tribal read?
grep '3n3Ppam7vgaVa1iaRUc9Lp' logs/yt-playlists.log    # one Spotify song: matched, downloaded, failed?
grep 'Opal' logs/yt-playlists.log                      # any song, playlist or file by name
grep -E ' (WARNING|ERROR) ' logs/yt-playlists.log      # what went wrong
```

Line types: `scanned` / `not-tagged` (playlists read), `resolved` (a Spotify song matched to a
video, or not; `status=not-searched` means YouTube or SoundCloud didn't answer),
`soundcloud-passed-over` (the right track, but protected, only a preview, blocked here or deleted),
`search-paused` / `soundcloud-paused` / `download-paused` (waiting; `why=refused`, `no-connection` or
`unclear`), `search-given-up` / `soundcloud-given-up` / `download-given-up` (waiting didn't help; the
next run goes on), `sign-in-expired`, `planned` and `copy-skipped` (what each folder will get),
`download-queued`, `downloaded`, `download-skipped`, `unavailable`, `playlist-finished`, `double-moved` (a song
file moved out as a double: `why=downloaded-twice` or `why=two-uploads`, with the file kept),
`artist-fixed`, `double-move-failed` / `artist-fix-failed`, `cleanup-skipped` (Traktor was open),
`ytdlp` (YouTube's and SoundCloud's own messages), `run-started` / `run-finished`. When the file reaches 10 MB the next run starts a fresh
one; the last three old ones are kept as `yt-playlists.log.1` … `.3`.

## Options

```
./download_playlists.sh [--no-dashboard] [--debug] [--logout] [--clean-orphans]
```

| Flag | Effect |
|---|---|
| `--no-dashboard` | Single-line progress instead of the multi-bar view |
| `--debug` | Also write yt-dlp's verbose output to `logs/yt-playlists.log` |
| `--logout` | Forget the Spotify login (re-auth on next run) |
| `--clean-orphans` | Reset download history for folders you've deleted |

- Set `OUTPUT_ROOT=/path/to/music` to change where files are saved, and
  `REMOVED_FILES_ROOT=/path` to change where moved-out doubles go (default `~/Music`; keep it
  outside the folders Traktor or rekordbox import).
- Want to add a YouTube playlist that isn't on Spotify, or use a tag other than `[DJ]`?
  `cp config/playlists.toml.example config/playlists.toml` and edit it. Optional — the tool
  runs fine without it.
- A YouTube playlist with exactly the same name as a `[DJ]` Spotify playlist (same capitals and
  spaces) downloads into the same folder. Its songs that are already in the Spotify playlist are
  skipped, so you can add the extras — remixes, bootlegs, songs Spotify doesn't have — to the
  YouTube playlist. When it isn't sure a video is the same recording (different length, or
  "remix", "edit", "dub"… on only one side) it downloads it anyway. Such copies an older version
  already downloaded are moved out (see [Songs saved twice](#songs-saved-twice)).

## Troubleshooting

| Symptom | Fix |
|---|---|
| **"No Spotify playlists matched [DJ]"** | Make sure `[DJ]` is in the playlist *description* (not the title). Spotify caches edits ~30s. |
| **"Port 8765 in use"** | Set `SPOTIFY_REDIRECT_PORT=8766` in `.env` **and** update the Redirect URI in your Spotify app to match. |
| **Login refused** | `./download_playlists.sh --logout`, then run again. An expired login (Spotify ends it after 180 days) opens the sign-in page by itself. |
| **"… asked us to slow down"** | Nothing to do: it waits and carries on by itself. YouTube allows only so many songs an hour, so filling a new computer takes several hours, with a wait of up to an hour or so in between. Keep the lid open: a closed Mac goes to sleep. You can also stop it and run it again later; finished songs are kept. |
| **"… Spotify song(s) not looked up"** | YouTube or SoundCloud didn't answer. The next run looks for them again. If only SoundCloud keeps failing, the rest of your songs aren't affected. |
| **"No answer over the internet"** | It waits for the connection to come back and carries on. |
| **"… song(s) are still to download"** | The run waited as long as it could. The message says why; finished songs are kept, and the next run gets the rest. |
| **"… song(s) failed"** | A few songs had trouble of their own. The next run tries them again. |
| **"Song after song failed"** | The downloader itself needs fixing. Check that `deno` is installed (`brew install deno`) and run again, which also updates yt-dlp. |
| **A playlist isn't downloading** | `grep -E 'scanned\|not-tagged\|scan-failed' logs/yt-playlists.log \| grep '<name>'`. No `scanned` line in the last run: on Spotify it lost its `[DJ]` tag (`not-tagged`); on YouTube the link couldn't be read (`scan-failed` says why). |

## For developers

Architecture, module map, matcher tuning, and the full file layout live in
[`CLAUDE.md`](CLAUDE.md). Tests: `uv run --extra dev pytest`.
