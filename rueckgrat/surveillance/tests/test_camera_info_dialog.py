"""what a camera tells about itself in its settings dialog (CameraDialog): folded away behind an info button next to
its vendor and model, only what it told. serialized the way Flet sends it, no window"""
import flet as ft

from rueckgrat_client.ui.camera_dialog import CameraDialog
from test_surveillance_layout import SETTINGS, holes, nothing, sent

INFO = {"vendor": "Reolink", "model": "P437", "firmware": "v3.1.0", "serial": "SN123", "hardware_id": "IPC_523",
        "mac": "ec:71:db:00:11:22", "capabilities": ["Media", "Events", "PTZ"],
        "sources": [{"width": 3840, "height": 2160, "fps": 20.0, "lens": [2.8]}],
        "streams": [{"kind": "main", "codec": "H265", "width": 3840, "height": 2160},
                    {"kind": "sub", "codec": "H264", "width": 640, "height": 360}],
        "profiles": [{"name": "main", "codec": "H265", "width": 3840, "height": 2160, "fps": 20, "bitrate": 6144,
                      "audio": "AAC 16 kHz", "audio_output": True, "ptz": True}]}
CAMERA = {"id": 1, "name": "porch", "vendor": "Reolink", "model": "P437", "host": "192.168.1.5", "status": "ok",
          "streams": [], "settings": dict(SETTINGS)}


def texts(control) -> list[str]:
    found = [control.value] if isinstance(control, ft.Text) and control.value else []
    for name in ("controls", "content"):
        child = getattr(control, name, None)
        for c in (child if isinstance(child, list) else [child] if isinstance(child, ft.Control) else []):
            found += texts(c)
    return found


def buttons(control) -> list:
    found = [control] if isinstance(control, ft.IconButton) else []
    for name in ("controls", "content"):
        child = getattr(control, name, None)
        for c in (child if isinstance(child, list) else [child] if isinstance(child, ft.Control) else []):
            found += buttons(c)
    return found


def test_without_info_the_dialog_is_as_before():
    for camera in (CAMERA, {**CAMERA, "info": {}}):
        dialog = CameraDialog(camera, nothing, snapshot=lambda: None)
        assert texts(dialog.content)[:1] == ["Reolink P437"]
        assert not [b for b in buttons(dialog.content) if b.tooltip == "Camera details"]
        assert holes(sent(dialog)) == []


def test_the_info_is_next_to_the_model_folded_away_until_the_button():
    dialog = CameraDialog({**CAMERA, "info": INFO}, nothing, snapshot=lambda: None)
    row = dialog.content.controls[0]
    assert isinstance(row, ft.Row) and row.controls[0].value == "Reolink P437"
    assert [b.tooltip for b in buttons(row)] == ["Camera details"]
    assert dialog._details_box.visible is False
    dialog._toggle_details(None)
    assert dialog._details_box.visible is True
    shown = texts(dialog._details_box)
    assert shown[:8] == ["Firmware", "v3.1.0", "Serial", "SN123", "Hardware ID", "IPC_523", "MAC", "ec:71:db:00:11:22"]
    assert "3840x2160, 20 fps" in shown and "2.8 mm" in shown and "Media, Events, PTZ" in shown
    assert "H265 3840x2160" in shown and "Profile main" in shown
    assert "H265 3840x2160, 20 fps, 6144 kbit/s, audio AAC 16 kHz, audio out, PTZ" in shown
    assert "Reolink" not in shown and "P437" not in shown
    assert holes(sent(dialog)) == []


def test_an_rtsp_only_camera_shows_its_streams_and_unknown_fields_are_left_out():
    dialog = CameraDialog({**CAMERA, "vendor": "", "model": "", "info": {"streams": [{"kind": "main", "codec": "H264"}]}},
                          nothing, snapshot=lambda: None)
    shown = texts(dialog._details_box)
    assert shown == ["Main", "H264"]
    assert holes(sent(dialog)) == []


def test_without_a_subtitle_the_details_are_shown_directly():
    dialog = CameraDialog({"id": 1, "name": "C100", "model": "C100", "host": "C100", "status": "ok", "streams": [],
                           "info": {"firmware": "2.0"}}, nothing, snapshot=lambda: None)
    assert texts(dialog.content)[:2] == ["Firmware", "2.0"]
    assert holes(sent(dialog)) == []
