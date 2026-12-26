"""export and import of the surveillance settings and known people as a .tar.gz file (#329, older json files still
import): the menu items (managers only), the warning about
the cameras' passwords, the hub calls and the confirmation before an import. no window, the hub is a stand-in"""
import asyncio
import json
from types import SimpleNamespace

import flet as ft
import pytest

from app.utils import Hub
from rueckgrat_client.ui.camera_settings_export_dialog import CameraSettingsExportDialog
from rueckgrat_client.ui.camera_settings_import_dialog import CameraSettingsImportDialog
from tests.test_camera_timeline import managed, page  # noqa: F401  (the page fixture)

DATA = {"version": 1, "exported_at": "2026-12-19T00:00:00+00:00",
        "cameras": [{"uid": "a", "host": "1", "password": "pw"}, {"uid": "b", "host": "2"}],
        "people_groups": [{"name": "Family"}], "alarm_rules": [{}, {}, {}], "categories": {}, "camera_map": {}}


def make_archive() -> bytes:
    import tarfile
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for name, content in (("settings.json", {**DATA, "version": 2}),
                              ("people.json", {"version": 2, "model": "m", "people": [{"name": "Ann", "samples": []}] })):
            raw = json.dumps(content).encode()
            info = tarfile.TarInfo(name)
            info.size = len(raw)
            tar.addfile(info, io.BytesIO(raw))
    return out.getvalue()


import io
ARCHIVE = make_archive()


def menu_texts(cameras) -> list:
    return [item.content for item in cameras._menu.items]


def texts(control) -> list:
    found = [control.value] if isinstance(control, ft.Text) else []
    for name in ("content", "controls", "actions"):
        child = getattr(control, name, None)
        for c in child if isinstance(child, list) else [child] if isinstance(child, ft.Control) else []:
            found += texts(c)
    return found


def buttons(dialog) -> dict:
    return {(b.content if isinstance(b.content, str) else b.text): b for b in dialog.actions}


class Picker:
    """ft.FilePicker stand-in"""
    saved = []
    files = []

    async def save_file(self, **kwargs):
        Picker.saved.append(kwargs)
        return "/nonexistent-cod168/settings.json"

    async def pick_files(self, **kwargs):
        return Picker.files


class Dialogs:
    def __init__(self, page, monkeypatch):
        self.shown = []
        monkeypatch.setattr(page, "show_dialog", lambda d: self.shown.append(d), raising=False)
        monkeypatch.setattr(page, "update", lambda *a: None, raising=False)


def test_managers_have_export_and_import_in_the_menu_viewers_not(page, monkeypatch):
    cameras = managed(page)
    assert menu_texts(cameras)[-2:] == ["Export settings", "Import settings"]
    monkeypatch.setattr(Hub, "surveillance_manage_allowed", False)
    viewer = managed(page)
    assert "Export settings" not in menu_texts(viewer) and "Import settings" not in menu_texts(viewer)


def test_the_export_warns_about_the_camera_passwords_before_saving(page, monkeypatch):
    dialogs = Dialogs(page, monkeypatch)
    calls = []
    monkeypatch.setattr(Hub, "export_camera_settings", lambda: calls.append("export") or ARCHIVE)
    Picker.saved = []
    monkeypatch.setattr(ft, "FilePicker", Picker)
    written = {}
    from pathlib import Path
    monkeypatch.setattr(Path, "is_file", lambda self: False)
    monkeypatch.setattr(Path, "write_bytes", lambda self, data: written.setdefault(str(self), data))
    cameras = managed(page)
    cameras._export_settings_clicked(None)
    dialog = dialogs.shown[-1]
    assert isinstance(dialog, CameraSettingsExportDialog)
    assert ("The exported file contains your camera passwords in plain text and biometric data (the known people's faces "
            "and face features). Store it securely and don't share it publicly.") in texts(dialog)
    assert set(buttons(dialog)) == {"Cancel", "Export"} and calls == [] and Picker.saved == []
    asyncio.run(buttons(dialog)["Export"].on_click(None))
    assert calls == ["export"] and len(Picker.saved) == 1
    assert Picker.saved[0]["file_name"].startswith("surveillance_settings_") and Picker.saved[0]["file_name"].endswith(".tar.gz")
    assert Picker.saved[0]["src_bytes"] == ARCHIVE


def test_cancelling_the_export_warning_exports_nothing(page, monkeypatch):
    dialogs = Dialogs(page, monkeypatch)
    calls = []
    monkeypatch.setattr(Hub, "export_camera_settings", lambda: calls.append("export") or ARCHIVE)
    cameras = managed(page)
    cameras._export_settings_clicked(None)
    buttons(dialogs.shown[-1])["Cancel"].on_click(None)
    assert calls == []


def test_the_import_shows_what_is_in_the_file_and_imports_it_on_import(page, monkeypatch):
    dialogs = Dialogs(page, monkeypatch)
    imported = []
    monkeypatch.setattr(Hub, "import_camera_settings",
                        lambda data: imported.append(data) or ({"cameras": 2, "cameras_added": 1, "people_groups": 1,
                                                                 "alarm_rules": 3}, ""))
    monkeypatch.setattr(Hub, "get_cameras", lambda: ([], True))
    Picker.files = [SimpleNamespace(name="settings.json", bytes=json.dumps(DATA).encode(), path=None)]
    monkeypatch.setattr(ft, "FilePicker", Picker)
    cameras = managed(page)
    asyncio.run(cameras._import_settings_clicked(None))
    dialog = dialogs.shown[-1]
    assert isinstance(dialog, CameraSettingsImportDialog)
    assert "2 cameras, 1 group of people, 3 alarm rules" in texts(dialog) and imported == []
    asyncio.run(buttons(dialog)["Import"].on_click(None))
    assert imported == [json.dumps(DATA).encode()]


def test_a_file_that_is_not_a_settings_export_is_not_offered_for_import(page, monkeypatch):
    dialogs = Dialogs(page, monkeypatch)
    Picker.files = [SimpleNamespace(name="other.json", bytes=b'{"profile": {}}', path=None)]
    monkeypatch.setattr(ft, "FilePicker", Picker)
    cameras = managed(page)
    asyncio.run(cameras._import_settings_clicked(None))
    assert not any(isinstance(d, CameraSettingsImportDialog) for d in dialogs.shown)
    Picker.files = [SimpleNamespace(name="broken.json", bytes=b"{oops", path=None)]
    asyncio.run(cameras._import_settings_clicked(None))
    assert not any(isinstance(d, CameraSettingsImportDialog) for d in dialogs.shown)


def test_the_hub_client_calls_the_export_and_import_routes(monkeypatch):
    import requests
    calls = []

    def get(url, **kwargs):
        calls.append(("GET", url))
        return SimpleNamespace(status_code=200, content=ARCHIVE)

    def post(url, **kwargs):
        calls.append(("POST", url, kwargs["data"]))
        return SimpleNamespace(status_code=400, reason="Bad Request", json=lambda: {"detail": "unknown version 2"})

    monkeypatch.setattr(Hub, "url", "https://hub", raising=False)
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(requests, "post", post)
    assert Hub.export_camera_settings() == ARCHIVE
    assert calls[0] == ("GET", f"{Hub.url}/cameras/settings/export")
    assert Hub.import_camera_settings(ARCHIVE) == (None, "unknown version 2")
    assert calls[1] == ("POST", f"{Hub.url}/cameras/settings/import", ARCHIVE)


def test_the_tar_gz_export_is_read_for_import_and_shows_its_known_people(page, monkeypatch):
    dialogs = Dialogs(page, monkeypatch)
    imported = []
    monkeypatch.setattr(Hub, "import_camera_settings", lambda data: imported.append(data) or (
        {"cameras": 2, "people_groups": 1, "alarm_rules": 3, "people_added": 1}, ""))
    monkeypatch.setattr(Hub, "get_cameras", lambda: ([], True))
    Picker.files = [SimpleNamespace(name="settings.tar.gz", bytes=ARCHIVE, path=None)]
    monkeypatch.setattr(ft, "FilePicker", Picker)
    cameras = managed(page)
    asyncio.run(cameras._import_settings_clicked(None))
    dialog = dialogs.shown[-1]
    assert isinstance(dialog, CameraSettingsImportDialog)
    assert "2 cameras, 1 group of people, 3 alarm rules, 1 known person" in texts(dialog)
    asyncio.run(buttons(dialog)["Import"].on_click(None))
    assert imported == [ARCHIVE]


def test_the_export_warning_is_translated_in_every_language():
    import json as j
    from pathlib import Path
    locales = Path(__file__).resolve().parents[2] / "client_common" / "rueckgrat_client" / "common" / "locales"
    files = sorted(locales.glob("*.json"))
    assert len(files) == 11
    for f in files:
        catalog = j.loads(f.read_text())
        assert catalog["camera_transfer.export_warning"].strip() and catalog["camera_transfer.export_btn"].strip(), f.name
