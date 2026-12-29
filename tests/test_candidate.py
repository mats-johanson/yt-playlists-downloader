from yt_playlists.tracks import Candidate


def test_from_flat_entry_reads_listing_fields():
    entry = {"id": "abc", "title": "Artist - Song", "uploader": "Label", "duration": 228}
    assert Candidate.from_flat_entry(entry) == Candidate(
        video_id="abc", title="Artist - Song", uploader="Label", duration_s=228.0,
    )


def test_from_flat_entry_of_a_soundcloud_track_names_the_site():
    entry = {"id": "850508830", "ie_key": "Soundcloud", "title": "Passengers"}
    assert Candidate.from_flat_entry(entry).video_id == "soundcloud:850508830"


def test_from_flat_entry_falls_back_to_channel_and_tolerates_missing_fields():
    entry = {"id": "abc", "channel": "Some Channel"}
    assert Candidate.from_flat_entry(entry) == Candidate(
        video_id="abc", title="", uploader="Some Channel", duration_s=None,
    )
