"""Tests for `UnavailableTracker`'s per-run and persistent state."""

from yt_playlists.unavailable import UnavailableTracker
from yt_playlists.uploads import video_id_in_message


def _record(tracker, playlist, message):
    tracker.record_error(playlist, video_id_in_message(message), message)


def test_per_run_unavailable_recorded():
    tr = UnavailableTracker()
    _record(tr, "MyPlaylist", "[youtube] abc12345: Video unavailable in your region")
    assert len(tr.entries()) == 1
    assert tr.count_for("MyPlaylist") == 1


def test_soundcloud_track_that_became_protected_is_unavailable_but_not_for_good(tmp_path):
    # The next run then looks the song up anew, and SoundCloud's part passes it over.
    tr = UnavailableTracker(dead_videos_file=tmp_path / "dead.txt")
    _record(tr, "P", "ERROR: [soundcloud] 897564652: This video is DRM protected")
    [entry] = tr.entries()
    assert entry.video_id == "soundcloud:897564652"
    assert not tr.is_known_dead("soundcloud:897564652")


def test_rate_limited_video_is_not_recorded_as_unavailable():
    tr = UnavailableTracker()
    _record(tr, "P", "[youtube] abc123DEF45: Video unavailable. This content isn't available, try again later. "
                         "The current session has been rate-limited by YouTube for up to an hour.")
    assert tr.entries() == []


def test_reset_run_state_clears_per_run_only(tmp_path):
    dead = tmp_path / "dead.txt"
    tr = UnavailableTracker(dead_videos_file=dead)
    _record(tr, 
        "P",
        "[youtube] DEAD12345: Video unavailable. This video is no longer "
        "available because the YouTube account associated with this video "
        "has been terminated.",
    )
    assert tr.is_known_dead("DEAD12345")
    assert tr.count_for("P") == 1

    tr.reset_run_state()
    assert tr.count_for("P") == 0
    # Persistent dead-list survives reset.
    assert tr.is_known_dead("DEAD12345")


def test_dead_list_persists_across_instances(tmp_path):
    dead = tmp_path / "dead.txt"
    tr1 = UnavailableTracker(dead_videos_file=dead)
    _record(tr1, 
        "P",
        "[youtube] DEAD12345: Video unavailable. This video is no longer "
        "available due to a copyright claim by [Merlin] K7 Records",
    )
    assert tr1.is_known_dead("DEAD12345")

    # Fresh instance reads the same persistent file.
    tr2 = UnavailableTracker(dead_videos_file=dead)
    assert tr2.is_known_dead("DEAD12345")


def test_dead_list_uniques_not_duplicated(tmp_path):
    dead = tmp_path / "dead.txt"
    tr = UnavailableTracker(dead_videos_file=dead)
    for _ in range(3):
        _record(tr, 
            "P",
            "[youtube] SAME1234: Video unavailable. The YouTube account "
            "associated with this video has been terminated.",
        )
    assert dead.read_text().count("SAME1234") == 1


def test_transient_unavailable_not_marked_dead(tmp_path):
    """A bare 'Video unavailable' without a permanent-failure phrase should
    NOT land in the persistent dead-list — could still be a transient issue.
    """
    dead = tmp_path / "dead.txt"
    tr = UnavailableTracker(dead_videos_file=dead)
    _record(tr, "P", "[youtube] MAYBE12345: Video unavailable")
    assert not tr.is_known_dead("MAYBE12345")
    assert not dead.exists() or dead.read_text() == ""


def test_bare_403_never_marks_dead(tmp_path):
    """An HTTP 403 on the video data fetch is usually about that one video's
    format, sometimes YouTube refusing us. Either way the video is fine, so the
    dead-list must NOT grow.
    """
    dead = tmp_path / "dead.txt"
    tr = UnavailableTracker(dead_videos_file=dead)
    message = "[youtube] LIVE12345: ERROR: unable to download video data: HTTP Error 403: Forbidden"
    _record(tr, "MyPlaylist", message)
    assert tr.entries() == []
    assert not tr.is_known_dead("LIVE12345")
    assert not dead.exists() or dead.read_text() == ""


def test_known_dead_returns_false_for_unrelated():
    tr = UnavailableTracker()
    assert not tr.is_known_dead("LiveVidId")


def test_dead_file_comments_ignored(tmp_path):
    dead = tmp_path / "dead.txt"
    dead.write_text("# manually added\nDEAD12345\n\n# trailing\nDEAD67890\n")
    tr = UnavailableTracker(dead_videos_file=dead)
    assert tr.is_known_dead("DEAD12345")
    assert tr.is_known_dead("DEAD67890")


def test_age_restricted_video_is_skipped_for_good(tmp_path):
    # The tool has no YouTube sign-in, so it can never download this one; the others are fine.
    tr = UnavailableTracker(dead_videos_file=tmp_path / "dead.txt")
    _record(tr, "P", "ERROR: [youtube] abc123DEF45: Sign in to confirm your age. This video may be inappropriate")
    assert tr.is_known_dead("abc123DEF45")
