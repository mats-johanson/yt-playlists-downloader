"""Signing in to Spotify, and signing in again when the old sign-in has expired."""

import pytest
import requests
from spotipy.exceptions import SpotifyException, SpotifyOauthError

from yt_playlists import config
from yt_playlists.auth.spotify_pkce import AuthError
from yt_playlists.sources import spotify_client

_EXPIRED = SpotifyOauthError(
    "error: invalid_grant, error_description: Refresh token expired",
    error="invalid_grant", error_description="Refresh token expired",
)
_SERVER_DOWN = SpotifyOauthError("error: server_error, error_description: None", error="server_error")


@pytest.fixture
def spotify(monkeypatch, tmp_path):
    """Script what each connection attempt meets; records whether a saved sign-in was there."""
    token = tmp_path / "spotify-token.json"
    token.write_text("{}")
    monkeypatch.setattr(config, "SPOTIFY_TOKEN_FILE", token)
    outcomes, had_token = [], []

    class FakeSpotify:
        def __init__(self, **kw):
            pass

        def current_user(self):
            had_token.append(token.exists())
            outcome = outcomes.pop(0)
            if outcome is not None:
                raise outcome

    monkeypatch.setattr(spotify_client, "get_auth_manager", lambda: None)
    monkeypatch.setattr(spotify_client.spotipy, "Spotify", FakeSpotify)
    return outcomes, had_token


def test_working_sign_in_is_kept(spotify):
    outcomes, had_token = spotify
    outcomes.append(None)
    spotify_client.make_client()
    assert had_token == [True]
    assert config.SPOTIFY_TOKEN_FILE.exists()


def test_expired_sign_in_is_dropped_and_asked_for_again(spotify, capsys):
    outcomes, had_token = spotify
    outcomes.extend([_EXPIRED, None])
    spotify_client.make_client()
    assert had_token == [True, False]   # the second attempt opens the sign-in page
    assert "expired" in capsys.readouterr().out


def test_withdrawn_sign_in_is_asked_for_again(spotify):
    # The saved token still looks valid here, but Spotify no longer accepts it.
    outcomes, had_token = spotify
    outcomes.extend([SpotifyException(401, -1, "Invalid access token"), None])
    spotify_client.make_client()
    assert had_token == [True, False]


def test_no_internet_is_said_plainly_and_keeps_the_sign_in(spotify):
    spotify[0].append(requests.ConnectionError("Failed to resolve 'api.spotify.com'"))
    with pytest.raises(AuthError, match="internet"):
        spotify_client.make_client()
    assert config.SPOTIFY_TOKEN_FILE.exists()


def test_sign_in_refused_twice_is_an_auth_error(spotify):
    spotify[0].extend([_EXPIRED, _EXPIRED])
    with pytest.raises(AuthError):
        spotify_client.make_client()


def test_spotify_being_down_keeps_the_saved_sign_in(spotify):
    spotify[0].append(_SERVER_DOWN)
    with pytest.raises(AuthError):
        spotify_client.make_client()
    assert config.SPOTIFY_TOKEN_FILE.exists()
