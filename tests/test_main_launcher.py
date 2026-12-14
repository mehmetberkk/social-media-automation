"""Başlatıcı (app.main) varsayılan /studio açılış URL'i ve CLI testleri."""

from __future__ import annotations

from app.config import Settings
from app.main import parse_args, resolve_launch_url


def test_resolve_launch_url_defaults_to_studio_when_bundle_present() -> None:
    studio_settings = Settings(_env_file=None, default_ui="studio")
    assert (
        resolve_launch_url(
            "http://127.0.0.1:8000",
            studio_settings,
            studio_bundle_exists=True,
        )
        == "http://127.0.0.1:8000/studio"
    )
    assert (
        resolve_launch_url(
            "http://127.0.0.1:8000/",
            studio_settings,
            studio_bundle_exists=False,
        )
        == "http://127.0.0.1:8000/"
    )


def test_resolve_launch_url_respects_classic_config_and_cli_override() -> None:
    classic_settings = Settings(_env_file=None, default_ui="classic")
    assert (
        resolve_launch_url(
            "http://127.0.0.1:8000",
            classic_settings,
            studio_bundle_exists=True,
        )
        == "http://127.0.0.1:8000/"
    )
    assert (
        resolve_launch_url(
            "http://127.0.0.1:8000",
            classic_settings,
            ui_override="studio",
            studio_bundle_exists=True,
        )
        == "http://127.0.0.1:8000/studio"
    )
    studio_settings = Settings(_env_file=None, default_ui="studio")
    assert (
        resolve_launch_url(
            "http://127.0.0.1:8000",
            studio_settings,
            ui_override="classic",
            studio_bundle_exists=True,
        )
        == "http://127.0.0.1:8000/"
    )
    args = parse_args(["--ui", "classic", "--no-browser"])
    assert args.ui == "classic"
    assert args.no_browser is True
