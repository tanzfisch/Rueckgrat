"""Paths.get_cache_base_path: a source checkout, a packaged desktop app and Android. no window"""
import os
import sys
from pathlib import Path

import pytest

from app.utils.paths import Paths

CHECKOUT_CACHE = Path(__file__).resolve().parents[3] / "cache"


def test_a_checkout_uses_the_repo_cache(monkeypatch):
    monkeypatch.delenv("FLET_APP_STORAGE_CACHE", raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    assert Paths.get_cache_base_path() == CHECKOUT_CACHE
    assert Paths.get_image_path() == CHECKOUT_CACHE / "images"


def test_a_packaged_app_uses_flet_storage_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("FLET_APP_STORAGE_CACHE", str(tmp_path / "cache"))
    assert Paths.get_cache_base_path() == tmp_path / "cache"
    assert Paths.get_image_path() == tmp_path / "cache" / "images"


def test_android_keeps_the_relative_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "android")
    monkeypatch.setenv("FLET_APP_STORAGE_CACHE", str(tmp_path / "cache"))
    assert Paths.get_cache_base_path() == Path("../../cache")


def test_without_the_repo_or_flet_cache_it_uses_xdg(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("FLET_APP_STORAGE_CACHE", raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    # a packaged unpack has no changelog.md four parents above paths.py
    monkeypatch.setattr("app.utils.paths.__file__", str(tmp_path / "serious" / "app" / "utils" / "paths.py"))
    assert Paths.get_cache_base_path() == tmp_path / "rueckgrat"
