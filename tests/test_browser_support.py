"""Any-Chromium support: profile map, binary lookup, resolve precedence."""

import shutil
from pathlib import Path

import pytest

from tweetkb.chrome_debug import (
    default_profile_for,
    find_browser_binary,
    resolve_browser_profile,
)


def test_known_mac_profiles_resolve_under_home(tmp_path):
    chrome = default_profile_for("Google Chrome", platform="darwin", home=tmp_path)
    assert chrome == tmp_path / "Library/Application Support/Google/Chrome"
    brave = default_profile_for("Brave Browser", platform="darwin", home=tmp_path)
    assert brave == tmp_path / "Library/Application Support/BraveSoftware/Brave-Browser"


def test_linux_and_windows_profiles_differ(tmp_path):
    assert default_profile_for("Google Chrome", platform="linux", home=tmp_path) == tmp_path / ".config/google-chrome"
    win = default_profile_for("Brave Browser", platform="win32", home=tmp_path)
    assert win == tmp_path / "AppData/Local/BraveSoftware/Brave-Browser/User Data"


def test_unknown_browser_or_platform_has_no_default(tmp_path):
    assert default_profile_for("Lynx", platform="darwin", home=tmp_path) is None
    assert default_profile_for("Google Chrome", platform="plan9", home=tmp_path) is None


def test_resolve_prefers_explicit_then_env_then_map(tmp_path, monkeypatch):
    mapped = resolve_browser_profile("Google Chrome")
    assert mapped.name == "Chrome"

    explicit = resolve_browser_profile("Lynx", explicit="~/custom-profile")
    assert explicit == Path.home() / "custom-profile"

    monkeypatch.setenv("TWEETKB_BROWSER_PROFILE", str(tmp_path / "env-profile"))
    assert resolve_browser_profile("Google Chrome") == tmp_path / "env-profile"

    with pytest.raises(ValueError, match="Unknown browser"):
        monkeypatch.delenv("TWEETKB_BROWSER_PROFILE")
        resolve_browser_profile("Lynx")


def test_find_browser_binary_prefers_path_then_bundle(tmp_path, monkeypatch):
    fake = tmp_path / "brave-browser"
    fake.write_text("#!/bin/sh\n")
    monkeypatch.setattr(shutil, "which", lambda name: str(fake) if name == "brave-browser" else None)
    assert find_browser_binary("Brave Browser") == fake

    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert find_browser_binary("No Such Browser") is None
