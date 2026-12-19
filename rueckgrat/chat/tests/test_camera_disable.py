"""Camera enabled/disabled UI: CameraDialog switch, Live view large disabled icon,
Timeline view disabled icon during camera_disabled intervals, Types filter and List mode."""
import asyncio

import flet as ft

from app.utils import Hub
from app.ui.widgets import CamerasPage
from rueckgrat_client.ui.camera_dialog import CameraDialog
from rueckgrat_client.ui.camera_event_cell import CameraEventCell
from rueckgrat_client.ui.camera_event_dialog import CameraEventDialog
from rueckgrat_client.ui.camera_timeline import CameraTimeline

NOW = 1_800_000_000.0


def make_camera(cam_id=1, name="Front", enabled=True):
    return {"id": cam_id, "name": name, "label": name, "host": "192.168.1.10", "status": "ok",
            "enabled": enabled, "has_login": True,
            "streams": [{"kind": "main", "codec": "h264"}, {"kind": "sub", "codec": "h264"}]}


def make_event(event_id, camera_id, started, ended=None, kind="camera_disabled", message="camera disabled"):
    return {"id": event_id, "camera_id": camera_id, "kind": kind, "started_at": started, "ended_at": ended,
            "label": "", "message": message, "boxes": [], "has_image": False, "faces": []}


def test_camera_dialog_enabled_switch_and_changes():
    cam = make_camera(enabled=True)
    dialog = CameraDialog(cam, on_save=lambda c: None)
    assert dialog._enabled.value is True
    # Unchanged enabled is not included in changes
    assert "enabled" not in dialog.changes()

    dialog._enabled.value = False
    assert dialog.changes()["enabled"] is False

    cam_off = make_camera(enabled=False)
    dialog_off = CameraDialog(cam_off, on_save=lambda c: None)
    assert dialog_off._enabled.value is False
    assert "enabled" not in dialog_off.changes()
    dialog_off._enabled.value = True
    assert dialog_off.changes()["enabled"] is True


def test_save_camera_skips_resolve_when_disabled(monkeypatch):
    calls = []
    monkeypatch.setattr(Hub, "update_camera", classmethod(lambda cls, cid, **kw: (calls.append(("update", kw)), make_camera(cid, enabled=kw.get("enabled", True)))[1]))
    monkeypatch.setattr(Hub, "resolve_camera", classmethod(lambda cls, cid: (calls.append(("resolve", cid)), make_camera(cid))[1]))

    cam = CamerasPage._save_camera(1, {"label": "Front", "enabled": False})
    assert cam["enabled"] is False
    assert calls == [("update", {"label": "Front", "enabled": False})]


def test_live_view_shows_large_disabled_icon_and_skips_stream(monkeypatch):
    monkeypatch.setattr(Hub, "surveillance_manage_allowed", True)
    monkeypatch.setattr(Hub, "url", "https://hub", raising=False)
    monkeypatch.setattr(Hub, "auth_headers", classmethod(lambda cls: {}))
    page = CamerasPage(manage=True)
    cam_on = make_camera(1, "Porch", enabled=True)
    cam_off = make_camera(2, "Garage", enabled=False)
    page._cameras = [cam_on, cam_off]
    page._show_grid()

    tiles = page._grid.controls
    assert len(tiles) == 2
    assert tiles[0].is_camera_disabled() is False
    assert tiles[1].is_camera_disabled() is True
    assert tiles[1]._video is None
    assert tiles[1]._has_no_stills() is True
    assert tiles[1]._disabled_overlay.visible is True
    assert isinstance(tiles[1]._disabled_overlay.content, ft.Icon)
    assert tiles[1]._disabled_overlay.content.icon == ft.Icons.VIDEOCAM_OFF
    assert tiles[1]._disabled_overlay.content.size >= 56

    # Single-camera view of disabled camera keeps Edit button, skips Talk
    page._show_single(cam_off)
    assert page.single_camera() == cam_off
    assert page._single_tile.is_camera_disabled() is True
    assert page.talk_button() is None


def test_timeline_shows_disabled_icon_during_disabled_interval():
    cams = [make_camera(1, "Front", enabled=True), make_camera(2, "Side", enabled=False)]
    # Camera 1 was disabled from NOW-1800 to NOW-600, then re-enabled at NOW-600
    # Camera 2 was disabled 3 days ago and is still disabled (ended_at=None)
    events = [
        make_event(1, 2, NOW - 3 * 86400, None, "camera_disabled", "camera disabled"),
        make_event(2, 1, NOW - 2400, NOW - 2390, "motion", "movement detected"),
        make_event(3, 1, NOW - 1800, NOW - 600, "camera_disabled", "camera disabled"),
        make_event(4, 1, NOW - 600, NOW - 600, "camera_enabled", "camera enabled"),
    ]
    shown = []
    tl = CameraTimeline(lambda s, u: list(events), shown.append, now=lambda: NOW, cameras=cams)
    asyncio.run(tl.load(show_latest=False))

    cell1 = CameraEventCell(cams[0])
    cell2 = CameraEventCell(cams[1])

    def apply_at(ts):
        tl.seek(ts)
        by_cam = {e["camera_id"]: e for e in tl.active_events()}
        cell1.show(by_cam.get(1))
        cell2.show(by_cam.get(2))

    # Before cam 1 disabled (during motion): cam 1 not disabled, cam 2 is disabled
    apply_at(NOW - 2395)
    assert cell1.is_camera_disabled() is False
    assert cell1.caption() == "movement detected"
    assert cell2.is_camera_disabled() is True
    assert cell2.caption() == "camera disabled"

    # During cam 1 disabled interval: both disabled
    apply_at(NOW - 1200)
    assert cell1.is_camera_disabled() is True
    assert cell1.caption() == "camera disabled"
    assert cell2.is_camera_disabled() is True

    # Right when cam 1 re-enabled: cam 1 shows camera enabled (not disabled icon), cam 2 still disabled
    apply_at(NOW - 600)
    assert cell1.is_camera_disabled() is False
    assert cell1.caption() == "camera enabled"
    assert cell2.is_camera_disabled() is True

    # After cam 1 re-enabled and hold elapsed: cam 1 normal empty, cam 2 still disabled
    apply_at(NOW - 100)
    assert cell1.is_camera_disabled() is False
    assert cell1.caption() == ""
    assert cell2.is_camera_disabled() is True

    # Kinds filter and List mode include both camera_disabled and camera_enabled
    assert "camera_disabled" in tl.kinds()
    assert "camera_enabled" in tl.kinds()
    list_kinds = [e["kind"] for e in tl.list_events()]
    assert "camera_disabled" in list_kinds and "camera_enabled" in list_kinds


def test_event_dialog_placeholder_for_disable_and_enable_events():
    ev_dis = make_event(10, 1, NOW - 600, NOW - 300, "camera_disabled", "camera disabled")
    ev_en = make_event(11, 1, NOW - 300, NOW - 300, "camera_enabled", "camera enabled")
    d_dis = CameraEventDialog("Front", ev_dis, None)
    d_en = CameraEventDialog("Front", ev_en, None)
    assert isinstance(d_dis.content.controls[0].content.controls[0], ft.Icon)
    assert d_dis.content.controls[0].content.controls[0].icon == ft.Icons.VIDEOCAM_OFF
    assert d_en.content.controls[0].content.controls[0].icon == ft.Icons.VIDEOCAM
