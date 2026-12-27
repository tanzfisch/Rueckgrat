"""the camera settings' upside down flip: a switch in the shared CameraDialog (Surveillance, and Chat where it manages
cameras), kept as soon as it changes (no Save), back where it was if the hub did not take it, and its label in every
client language"""
import asyncio
import json
from pathlib import Path

import flet as ft

from rueckgrat_client.ui.camera_dialog import CameraDialog

SETTINGS = {"feed_interrupted_enabled": True, "feed_interrupted_grace_seconds": 300, "feed_interrupted_black_threshold": 8,
            "log_mode": "images", "motion_enabled": True, "person_enabled": True,
            "face_enabled": True, "animal_enabled": True, "fire_enabled": True, "audio_enabled": True,
            "glass_break_enabled": True, "alarm_enabled": True, "barking_enabled": True, "baby_cry_enabled": True,
            "ignore_zones": [], "flip_upside_down": False}
LOCALES = Path(__file__).resolve().parents[2] / "client_common" / "rueckgrat_client" / "common" / "locales"


async def nothing(*a):
    pass


def dialog(settings=SETTINGS, on_flip=None) -> CameraDialog:
    return CameraDialog({"id": 1, "name": "Barn", "label": "Barn", "settings": dict(settings)}, nothing, on_flip=on_flip)


def test_the_switch_shows_the_stored_flip_and_a_hub_without_it_shows_none():
    assert dialog().flip_switch().value is False
    assert dialog({**SETTINGS, "flip_upside_down": True}).flip_switch().value is True
    old = {k: v for k, v in SETTINGS.items() if k != "flip_upside_down"}
    assert dialog(old).flip_switch() is None
    assert "flip_upside_down" not in dialog(old).settings()


def test_the_flip_is_kept_as_soon_as_the_switch_changes():
    kept = []

    async def on_flip(flipped):
        kept.append(flipped)
        return True

    d = dialog(on_flip=on_flip)
    switch = d.flip_switch()
    assert switch.on_change is not None
    switch.value = True
    asyncio.run(switch.on_change(None))
    assert kept == [True]
    assert d.changes().get("settings", {}).get("flip_upside_down") is None      # kept already, Save sends nothing again
    switch.value = False
    asyncio.run(switch.on_change(None))
    assert kept == [True, False]


def test_a_flip_the_hub_did_not_take_goes_back():
    async def refused(flipped):
        return False

    d = dialog(on_flip=refused)
    d.flip_switch().value = True
    asyncio.run(d._flip_changed(None))
    assert d.flip_switch().value is False


def test_without_auto_save_save_carries_the_flip():
    d = dialog()
    assert d.flip_switch().on_change is None
    d.flip_switch().value = True
    assert d.changes()["settings"] == {"flip_upside_down": True}


def test_every_client_language_has_the_flip_label():
    files = sorted(LOCALES.glob("*.json"))
    assert len(files) == 11
    for f in files:
        label = json.loads(f.read_text(encoding="utf-8")).get("camera_dialog.flip_upside_down")
        assert isinstance(label, str) and label.strip(), f.name


def test_the_switch_shows_what_the_camera_says_when_the_dialog_opens():
    async def says_flipped():
        return True

    d = CameraDialog({"id": 1, "name": "Barn", "label": "Barn", "settings": dict(SETTINGS)}, nothing, read_flip=says_flipped)
    asyncio.run(d._show_camera_flip())
    assert d.flip_switch().value is True

    async def unknown():
        return None

    d = CameraDialog({"id": 1, "name": "Barn", "label": "Barn", "settings": dict(SETTINGS)}, nothing, read_flip=unknown)
    asyncio.run(d._show_camera_flip())
    assert d.flip_switch().value is False           # not readable: the stored setting stays


def test_a_late_read_does_not_overwrite_a_changed_switch():
    async def on_flip(flipped):
        return True

    async def says_not_flipped():
        return False

    d = CameraDialog({"id": 1, "name": "Barn", "label": "Barn", "settings": dict(SETTINGS)}, nothing,
                     on_flip=on_flip, read_flip=says_not_flipped)
    d.flip_switch().value = True
    asyncio.run(d._flip_changed(None))
    asyncio.run(d._show_camera_flip())
    assert d.flip_switch().value is True
