"""Downloading songs when YouTube doesn't cooperate, with a scripted yt-dlp."""

import io
from pathlib import Path

import pytest
from rich.console import Console
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadCancelled

from yt_playlists import downloader as downloader_module
from yt_playlists import folder_download, run_log, uploads
from yt_playlists.backoff import Backoff
from yt_playlists.dashboard import make_dashboard
from yt_playlists.downloader import Downloader
from yt_playlists.failures import Failure
from yt_playlists.match_cache import MatchCache
from yt_playlists.outcomes import OutcomeReason
from yt_playlists.tracks import PlannedFolder, ResolvedTrack, SpotifyTrackMeta
from yt_playlists.unavailable import UnavailableTracker

# YouTube's own words, as yt-dlp passes them on.
_LIMIT = (
    "ERROR: [youtube] {v}: Video unavailable. This content isn't available, try again later. The current "
    "session has been rate-limited by YouTube for up to an hour. It is recommended to use `-t sleep`"
)
_FORBIDDEN = "ERROR: unable to download video data: HTTP Error 403: Forbidden"
_TIMEOUT = "ERROR: unable to download video data: HTTPSConnectionPool(host='x.googlevideo.com'): Read timed out."
_PRIVATE = "ERROR: [youtube] {v}: Private video. Sign in if you've been granted access"
_SAVED = "saved"
_HALF_MADE = "half made"     # ffmpeg was cut off: an MP3 is there, but yt-dlp reports a failure


class _Run:
    """One Downloader in a temporary library; `script[video]` lists what happens each time it is asked for."""

    def __init__(self, tmp_path, monkeypatch, console):
        self.root, self.script, self.asked, self.waits, self.now = tmp_path, {}, [], [], 0.0
        self.pages: list[str] = []
        self.saved_at_pause: list[int] = []
        self.left_from_before: list[str] = []
        self.on_download = lambda video: None
        run = self

        class FakeYoutubeDL:
            def __init__(self, params):
                self.params = params

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def add_post_processor(self, pp, when):
                pass

            def download(self, urls):
                run.pages += urls
                run._download(self.params, uploads.video_id_in_link(urls[0]))

        monkeypatch.setattr(folder_download, "YoutubeDL", FakeYoutubeDL)
        self.unavailable = UnavailableTracker(dead_videos_file=tmp_path / "dead.txt")
        self.cache = MatchCache(tmp_path / "cache.json")
        self.backoff = Backoff(
            "download", pauses_s=(300, 600), reconnect_pauses_s=(10, 30, 60), max_wait_s=10_000, unclear_in_a_row=4,
            clock=lambda: self.now, wait=self._wait,
        )
        self.downloader = Downloader(
            archives_dir=tmp_path / "archives", output_root=tmp_path / "music",
            dashboard=make_dashboard(console, mode="plain"), unavailable=self.unavailable, cache=self.cache,
            backoff=self.backoff,
        )

    def _wait(self, seconds):
        assert len(self.waits) < 100, "waiting forever"
        self.waits.append(seconds)
        self.saved_at_pause.append(len(self.files()))
        self.now += seconds

    def _download(self, params, video):
        self.asked.append(video)
        temp = Path(params["outtmpl"]).parent
        self.left_from_before += [p.name for p in temp.iterdir()]
        self.on_download(video)
        what = self.script[video].pop(0) if self.script.get(video) else _SAVED
        if what in (_SAVED, _HALF_MADE):
            for hook in params["progress_hooks"]:
                hook({"status": "downloading", "info_dict": {"id": video, "title": video}})
            path = temp / f"{video}.mp3"
            path.write_bytes(b"mp3")
        if what == _SAVED:
            info = {"id": video, "title": video, "filepath": str(path)}
            for hook in params["postprocessor_hooks"]:
                hook({"status": "finished", "postprocessor": "MoveFiles", "info_dict": info})
            archive = Path(params["download_archive"])
            archive.parent.mkdir(exist_ok=True)
            with archive.open("a") as f:
                f.write(f"{uploads.archive_line(video)}\n")
        elif what == _HALF_MADE:
            params["logger"].error("ERROR: Postprocessing: Conversion failed!")
        elif isinstance(what, BaseException):
            raise what
        else:
            *warnings, error = what if isinstance(what, tuple) else (what,)
            for warning in warnings:
                params["logger"].warning(warning)
            params["logger"].error(error.format(v=video))

    def files(self):
        return sorted(p.stem for p in (self.root / "music").rglob("*.mp3"))

    def archived(self):
        return {line for p in (self.root / "archives").glob("*") for line in p.read_text().split() if line != "youtube"}

    def download(self, *videos, folder="Deep"):
        tracks = []
        for v in videos:
            song = SpotifyTrackMeta(spotify_id=f"sp-{v}", title=v, artist="A", album="", duration_ms=1, explicit=False)
            tracks.append(ResolvedTrack(v, spotify=song))
            self.cache.put(tracks[-1])
        [outcome] = self.downloader.download_all([PlannedFolder(folder, f"spotify:{folder}", resolved=tracks)])
        return outcome


@pytest.fixture
def run(tmp_path, monkeypatch):
    return _Run(tmp_path, monkeypatch, Console(file=io.StringIO()))


def _songs(n):
    return [f"song{i:02}" for i in range(n)]


def test_everyday_run_never_waits(run):
    outcome = run.download(*_songs(3))
    assert (outcome.reason, outcome.songs_done, outcome.songs_left) == (OutcomeReason.DONE, 3, 0)
    assert run.waits == []


def test_rate_limit_pauses_and_then_gets_every_song(run):
    run.script["song01"] = [_LIMIT]
    outcome = run.download(*_songs(3))
    assert run.files() == _songs(3)
    assert run.waits == [300]
    assert outcome.reason is OutcomeReason.DONE


def test_the_limit_may_come_back_more_often_than_there_are_pauses(run):
    run.script = {v: [_LIMIT] for v in _songs(10)[::2]}
    run.download(*_songs(10))
    assert run.files() == _songs(10)
    assert set(run.waits) == {300}


def test_rate_limited_song_is_not_taken_for_an_unavailable_one(run):
    run.script["song00"] = [_LIMIT]
    run.download("song00")
    assert run.unavailable.entries() == []
    assert run.cache.get("sp-song00") is not None


def test_limit_that_yt_dlp_only_warns_about_is_waited_out_too(run):
    run.script["song00"] = [("HTTP Error 429: Too Many Requests", "ERROR: [youtube] {v}: Video unavailable")]
    run.download("song00")
    assert (run.waits, run.files()) == ([300], ["song00"])
    assert run.unavailable.entries() == []


def test_incoming_sound_counts_as_an_answer_before_the_song_is_finished():
    class Turn:
        said = 0

        def answered(self):
            self.said += 1

    class Handle:
        def update_song(self, **kw): ...

    turn, watch = Turn(), folder_download.SongWatch(Handle(), is_stopped=lambda: False)
    watch.start(turn)
    watch.on_progress({"status": "downloading"})
    assert turn.said == 1


def test_ctrl_c_ends_the_waiting_of_the_other_folders(run):
    run.script["song00"] = [KeyboardInterrupt()]
    with pytest.raises(KeyboardInterrupt):
        run.download("song00")
    assert run.backoff.is_stopped


def test_finished_songs_are_in_the_library_before_the_wait(run):
    run.script["song02"] = [_LIMIT]
    run.download(*_songs(3))
    assert run.saved_at_pause == [2]


def test_nothing_is_asked_while_youtube_keeps_refusing(run):
    run.script = {v: [_LIMIT] * 9 for v in _songs(9)}
    outcome = run.download(*_songs(9))
    assert len(run.asked) == 3          # the first song, and one test after each pause
    assert (outcome.reason, outcome.gave_up) == (OutcomeReason.GAVE_UP, Failure.REFUSED)
    assert outcome.songs_left == 9


def test_next_folder_is_not_asked_for_after_giving_up(run):
    run.script["song00"] = [_LIMIT] * 9
    run.download("song00")
    asked = len(run.asked)
    outcome = run.download("song01", folder="Cool")
    assert len(run.asked) == asked
    assert (outcome.reason, outcome.songs_left) == (OutcomeReason.GAVE_UP, 1)


@pytest.mark.parametrize("problem", [_FORBIDDEN, _HALF_MADE, "ERROR: strange"])
def test_one_song_with_its_own_problem_is_tried_twice_and_does_not_stop_the_others(run, problem):
    run.script["song00"] = [problem] * 9
    outcome = run.download(*_songs(3))
    assert run.files() == ["song01", "song02"]
    assert run.asked == ["song00", "song01", "song02", "song00"]
    assert run.waits == []
    assert (outcome.reason, outcome.songs_done, outcome.songs_failed) == (OutcomeReason.DONE, 2, 1)
    assert run.archived() == {"song01", "song02"}


def test_passing_problem_is_cured_by_asking_again(run):
    run.script["song00"] = [_FORBIDDEN]
    outcome = run.download("song00", "song01")
    assert run.files() == ["song00", "song01"]
    assert outcome.songs_failed == 0


def test_songs_hit_by_a_passing_block_are_all_fetched_after_it(run):
    run.script = {v: [_FORBIDDEN] for v in _songs(4)}
    outcome = run.download(*_songs(8))
    assert run.files() == _songs(8)
    assert run.waits == [300]
    assert outcome.songs_failed == 0


def test_when_every_song_fails_the_run_stops_and_does_not_blame_the_limit(run):
    run.script = {v: [_FORBIDDEN] * 9 for v in _songs(20)}
    outcome = run.download(*_songs(20))
    assert run.waits == [300]
    assert len(run.asked) == 8
    assert (outcome.gave_up, outcome.songs_left) == (Failure.UNCLEAR, 20)


def test_lost_connection_loses_no_song(run):
    offline_until = 60
    run.on_download = lambda v: run.script.update({v: [_TIMEOUT] if run.now < offline_until else []})
    outcome = run.download(*_songs(6))
    assert run.files() == _songs(6)
    assert run.waits == [10, 30, 60]
    assert (outcome.songs_failed, outcome.songs_left) == (0, 0)


def test_song_that_always_times_out_ends_and_is_counted(run):
    run.script["song00"] = [_TIMEOUT] * 99
    outcome = run.download(*_songs(3))
    assert run.files() == ["song01", "song02"]
    assert outcome.songs_failed + outcome.songs_left == 1


def test_unavailable_song_is_skipped_and_looked_up_anew_next_time(run):
    run.script["song00xyz"] = [_PRIVATE]
    outcome = run.download("song00xyz", "song01")
    assert run.files() == ["song01"]
    assert run.unavailable.is_known_dead("song00xyz")
    assert run.cache.get("sp-song00xyz") is None
    assert run.asked == ["song00xyz", "song01"]
    assert (run.waits, outcome.songs_left, outcome.songs_failed) == ([], 0, 0)


def test_soundcloud_song_is_fetched_from_soundcloud_and_only_once(run):
    run.download("soundcloud:7")
    assert run.pages == ["https://api.soundcloud.com/tracks/7"]
    run.download("soundcloud:7")
    assert len(run.pages) == 1


def test_soundcloud_song_that_became_blocked_is_looked_up_anew_next_time(run):
    run.script["soundcloud:7"] = ["ERROR: [soundcloud] This video is not available from your location due to geo restriction"]
    run.download("soundcloud:7")
    assert [e.video_id for e in run.unavailable.entries()] == ["soundcloud:7"]
    assert run.cache.get("sp-soundcloud:7") is None


def test_two_songs_with_the_same_upload_are_one_download(run):
    outcome = run.download("song00", "song00")
    assert (run.asked, outcome.songs_failed) == (["song00"], 0)


def test_every_try_starts_in_an_empty_folder(run):
    run.script["song00"] = [_HALF_MADE]
    run.download(*_songs(2))
    assert run.left_from_before == []
    assert run.files() == _songs(2)


def test_song_that_cannot_be_saved_is_fetched_again_by_the_next_run(run):
    def lock_library(video):
        if video == "song01":
            (run.root / "music" / "Deep").chmod(0o500)

    run.on_download = lock_library
    outcome = run.download(*_songs(3))
    (run.root / "music" / "Deep").chmod(0o700)
    assert (outcome.reason, outcome.songs_done, outcome.songs_left) == (OutcomeReason.ERROR, 1, 2)
    assert run.archived() == {"song00"}


def test_stopping_ends_the_song_being_downloaded_and_blames_nobody(run, tmp_path):
    run_log.configure(tmp_path / "run.log", run_id="r1", verbose=False)
    try:
        run.on_download = lambda video: video == "song01" and run.backoff.stop()
        outcome = run.download(*_songs(3))
    finally:
        run_log.shutdown()
    assert run.files() == ["song00"]
    assert outcome.reason is OutcomeReason.STOPPED
    assert "download-skipped" not in (tmp_path / "run.log").read_text()


def test_yt_dlp_lets_our_stop_through(tmp_path):
    # yt-dlp turns most exceptions from a hook into an error message and carries on.
    song = tmp_path / "song.mp3"
    song.write_bytes(b"ID3" + b"\0" * 4096)

    def stop(d):
        raise DownloadCancelled

    opts = {"enable_file_urls": True, "quiet": True, "noprogress": True, "ignoreerrors": "only_download",
            "outtmpl": str(tmp_path / "out.mp3"), "progress_hooks": [stop]}
    with YoutubeDL(opts) as ydl, pytest.raises(DownloadCancelled):
        ydl.download([song.as_uri()])


def test_downloads_wait_the_way_config_says(monkeypatch):
    asked_for = {}
    monkeypatch.setattr(downloader_module, "Backoff", lambda what, **kw: asked_for.update(kw))
    announce = object()
    downloader_module.download_backoff(on_pause=announce)
    config = downloader_module.config
    assert asked_for["on_pause"] is announce
    assert asked_for["pace_after_refusal_s"] == config.DOWNLOAD_PACE_AFTER_REFUSAL_S
    assert sum(config.DOWNLOAD_PAUSES_S) > 60 * 60      # the limit alone lasts "up to an hour"
    assert 2 * sum(config.DOWNLOAD_PAUSES_S) <= config.DOWNLOAD_MAX_WAIT_S
