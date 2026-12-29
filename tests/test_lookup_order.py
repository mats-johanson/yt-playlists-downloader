"""The lookup step as a run uses it: YouTube, the user's own playlists, SoundCloud, connected in `Pipeline`."""

import io

import pytest
from rich.console import Console
from yt_dlp.utils import DownloadError

from yt_playlists import config, soundcloud, yt_search
from yt_playlists.discovery_dates import DiscoveryDates
from yt_playlists.match_cache import MatchCache
from yt_playlists.overrides import Overrides
from yt_playlists.pipeline import Pipeline
from yt_playlists.sources import DiscoveredPlaylist
from yt_playlists.tracks import Candidate, SpotifyTrackMeta, UnresolvedTrack
from yt_playlists.unavailable import UnavailableTracker


def _song(title):
    return SpotifyTrackMeta(
        spotify_id=title, title=title, artist="Bicep", album="", duration_ms=270_000, explicit=False,
    )


def _playlist(*tracks):
    return DiscoveredPlaylist(folder_name="Deep", archive_id="x", source_label="x", tracks=list(tracks))


@pytest.fixture
def look_up(tmp_path, monkeypatch):
    """`look_up(titles, on_youtube=…, on_soundcloud=…, own=…)` → {title: video id, or None when not looked up}"""
    monkeypatch.setattr(config, "RESOLVE_PARALLEL", 1)
    monkeypatch.setattr(config, "SOUNDCLOUD_PAUSES_S", ())

    def run(*titles, on_youtube=(), on_soundcloud=(), own=()):
        def ask_soundcloud(url):
            if isinstance(on_soundcloud, Exception):
                raise on_soundcloud
            return {"entries": on_soundcloud}

        monkeypatch.setattr(yt_search, "_search_once", lambda query, n: list(on_youtube))
        monkeypatch.setattr(soundcloud, "_extract", ask_soundcloud)
        pipeline = Pipeline(
            console=Console(file=io.StringIO()), spotify_tag="", youtube_urls=[],
            cache=MatchCache(tmp_path / "cache.json"), overrides=Overrides(tmp_path / "none.toml"),
            unavailable=UnavailableTracker(), discovery_dates=DiscoveryDates(tmp_path / "dates.json"),
            unmatched_log=tmp_path / "unmatched.txt",
        )
        [(_, resolved, _)] = pipeline.resolve_spotify(
            [_playlist(*(UnresolvedTrack(spotify=_song(t)) for t in titles))],
            [_playlist(*(UnresolvedTrack(youtube=c) for c in own))],
        )
        found = {r.spotify.title: r.video_id for r in resolved}
        return {title: found.get(title) for title in titles}

    return run


_ON_SOUNDCLOUD = {"id": "7", "ie_key": "Soundcloud", "title": "Bicep - Glue", "duration": 270.1}


def test_song_youtube_lacks_comes_from_soundcloud(look_up):
    assert look_up("Glue", on_soundcloud=[_ON_SOUNDCLOUD]) == {"Glue": "soundcloud:7"}


def test_upload_in_the_users_own_playlist_comes_before_soundcloud(look_up):
    own = [Candidate("own", "Bicep - Glue", duration_s=270)]
    assert look_up("Glue", on_soundcloud=[_ON_SOUNDCLOUD], own=own) == {"Glue": "own"}


def test_soundcloud_refusing_does_not_stop_the_songs_youtube_has(look_up):
    refused = DownloadError("ERROR: [soundcloud:search] a: Unable to download JSON metadata: HTTP Error 429")
    opal = [Candidate("opal", "Bicep - Opal", duration_s=270)]
    assert look_up("Glue", "Opal", on_youtube=opal, on_soundcloud=refused) == {"Glue": None, "Opal": "opal"}
