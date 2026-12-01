from yt_playlists.tracks import YtCandidate


def test_from_flat_entry_reads_listing_fields():
    entry = {"id": "abc", "title": "Artist - Song", "uploader": "Label", "duration": 228}
    assert YtCandidate.from_flat_entry(entry) == YtCandidate(
        video_id="abc", title="Artist - Song", uploader="Label", duration_s=228.0,
    )


def test_from_flat_entry_falls_back_to_channel_and_tolerates_missing_fields():
    entry = {"id": "abc", "channel": "Some Channel"}
    assert YtCandidate.from_flat_entry(entry) == YtCandidate(
        video_id="abc", title="", uploader="Some Channel", duration_s=None,
    )
