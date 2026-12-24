"""Providers inside the app: which ones exist, separate connection pools, and a clean shutdown."""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.main import create_app
from app.modules.social.providers.base import Platform
from app.modules.social.providers.http import create_http_client
from tests.conftest import make_settings, production_settings

INSTAGRAM = {
    "ig_app_id": "1",
    "ig_app_secret": "s",
    "ig_config_id": "2",
    "ig_redirect_uri": "https://api.example/ig",
}
YOUTUBE = {"google_client_id": "1", "google_client_secret": "s", "google_redirect_uri": "https://api.example/yt"}


@pytest.mark.parametrize(
    ("configured", "expected"),
    [
        ({}, set()),
        (YOUTUBE, {Platform.YOUTUBE}),  # today: Instagram's keys haven't arrived yet
        (INSTAGRAM | YOUTUBE, {Platform.INSTAGRAM, Platform.YOUTUBE}),
    ],
)
def test_only_configured_platforms_are_available(configured: dict[str, str], expected: set[Platform]) -> None:
    app = create_app(make_settings(**configured))
    with TestClient(app):
        assert set(app.state.providers) == expected
        for platform, provider in app.state.providers.items():
            assert provider.platform is platform
            assert "https://api.example/" not in provider.authorize_url("s")  # escaped
            assert "state=s" in provider.authorize_url("s")


def test_each_platform_has_its_own_connections_closed_on_shutdown(monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[httpx.AsyncClient] = []

    def create() -> httpx.AsyncClient:
        created.append(create_http_client())
        return created[-1]

    monkeypatch.setattr("app.modules.social.providers.create_http_client", create)
    with TestClient(create_app(make_settings(**INSTAGRAM, **YOUTUBE))):
        assert len(created) == 2  # a platform that hangs can't use up the other one's connections
        assert not any(client.is_closed for client in created)
    assert all(client.is_closed for client in created)


@pytest.mark.parametrize("version", ["25.0", "v25", "v25.0/../x", ""])
def test_a_mistyped_graph_version_stops_startup(version: str) -> None:
    with pytest.raises(ValidationError):
        make_settings(ig_graph_version=version)


HALF = {"ig_app_id": "1", "ig_redirect_uri": "https://api.example/ig"}


def test_a_half_configured_platform_is_reported_but_does_not_stop_development(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # This is the owner's situation while waiting for Meta: the redirect URI is set, the keys aren't.
    app = create_app(make_settings(**HALF, **YOUTUBE))
    with TestClient(app):
        assert set(app.state.providers) == {Platform.YOUTUBE}
    output = capsys.readouterr().out
    assert "platform_partly_configured" in output
    assert "IG_APP_SECRET" in output
    assert "IG_CONFIG_ID" in output


def test_instagram_without_its_configuration_id_is_off() -> None:
    settings = make_settings(**{key: value for key, value in INSTAGRAM.items() if key != "ig_config_id"})
    assert not settings.instagram_configured  # so /auth/providers doesn't offer a button that can't work
    with TestClient(app := create_app(settings)):
        assert app.state.providers == {}


def test_an_unused_platform_is_not_reported(capsys: pytest.CaptureFixture[str]) -> None:
    with TestClient(create_app(make_settings())):
        pass
    assert "platform_partly_configured" not in capsys.readouterr().out


def test_production_refuses_a_half_configured_platform() -> None:
    with pytest.raises(ValidationError, match="IG_APP_SECRET"):
        production_settings(**HALF)
    production_settings(**INSTAGRAM, **YOUTUBE)


@pytest.mark.parametrize("uri", ["http://api.example/yt", "https:///yt", "https://"])
def test_production_refuses_an_unencrypted_or_incomplete_redirect_address(uri: str) -> None:
    with pytest.raises(ValidationError, match="GOOGLE_REDIRECT_URI"):
        production_settings(**YOUTUBE | {"google_redirect_uri": uri})
