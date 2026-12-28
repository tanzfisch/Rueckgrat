"""#273 the camera viewer in chat: the surveillance app's CamerasPage (shared, rueckgrat_client) without managing, as the
cameras tool. small tests of the parts, no window and no camera: flet controls are made but never put on a page,
the hub is a stand-in"""
import asyncio
from types import SimpleNamespace

import flet as ft
import pytest

from app.utils import Hub, Capabilities
from app.ui.widgets import CamerasPage, SideMenu
from rueckgrat_client.ui.talk_button import TalkButton
from app.ui.widgets.header import Header, TOOLS
from app.ui.camera_viewer_page import CameraViewerPage
import app.main as chat_main

CAMERAS = [{"id": 1, "name": "porch", "status": "ok", "streams": [{"kind": "main", "codec": "h264"}, {"kind": "sub", "codec": "h264"}]},
           {"id": 2, "name": "shed", "status": "offline", "streams": [{"kind": "main", "codec": "h264"}]}]


class Navigator:
    def __init__(self):
        self.opened = []

    def __call__(self, page_name, **kwargs):
        self.opened.append((page_name, kwargs))

    def back(self):
        return True


class FakePage:
    """runs nothing, records the tasks a control hands over"""
    def __init__(self):
        self.tasks = []
        self.width = 600
        self.on_resize = None
        self.views = []

    def run_task(self, handler, *args):
        self.tasks.append((handler, args))

    def update(self, *controls):
        pass


@pytest.fixture
def hub(monkeypatch):
    asked = {"get_cameras": 0, "scan": 0}

    def get_cameras(cls):
        asked["get_cameras"] += 1
        return list(CAMERAS), True

    def scan(cls):
        asked["scan"] += 1
        return []

    monkeypatch.setattr(Hub, "access_token", "token")
    monkeypatch.setattr(Hub, "cameras_allowed", True)
    monkeypatch.setattr(Hub, "surveillance_manage_allowed", True)     # COD-95: the surveillance user of these tests may change it
    monkeypatch.setattr(Hub, "url", "https://hub.invalid", raising=False)     # never asked: no tile is mounted
    monkeypatch.setattr(Hub, "get_cameras", classmethod(get_cameras))
    monkeypatch.setattr(Hub, "scan_cameras", classmethod(scan))
    monkeypatch.setattr(Hub, "get_camera_snapshot", classmethod(lambda cls, camera_id: None))
    return asked


@pytest.fixture
def page(monkeypatch):
    """the page the controls are on: tasks are recorded, update() draws nothing"""
    fake = FakePage()
    for cls in (CamerasPage, SideMenu, CameraViewerPage):
        monkeypatch.setattr(cls, "page", property(lambda self: fake), raising=False)
    monkeypatch.setattr(SideMenu, "_page", lambda self: fake)
    monkeypatch.setattr(SideMenu, "update", lambda self: None)
    return fake


def icons(control) -> list:
    """the icons of the buttons in a control tree"""
    found = []

    def walk(c):
        if isinstance(c, (ft.IconButton, ft.Button)) and getattr(c, "icon", None) is not None:
            found.append(c.icon)
        if isinstance(c, ft.PopupMenuButton):
            found.extend(item.icon for item in c.items or [] if item.icon is not None)   # Scan in the menu
        for child in (getattr(c, "controls", None) or []) + ([c.content] if isinstance(getattr(c, "content", None), ft.Control) else []):
            walk(child)
    walk(control)
    return found


def bar(cameras: CamerasPage) -> ft.Row:
    return cameras.content.controls[0]


def body(cameras: CamerasPage) -> ft.Control:
    return cameras.content.controls[1].content


########### the viewer without managing
def test_viewer_has_no_scan_and_no_logout():
    viewer = CamerasPage(manage=False)
    assert not viewer.is_managing()
    assert ft.Icons.RADAR not in icons(bar(viewer))          # no Scan
    assert ft.Icons.LOGOUT not in icons(bar(viewer))         # chat logs out in its settings
    assert ft.Icons.REFRESH not in icons(bar(viewer))        # the page's header has it


def test_surveillance_keeps_scan_and_logout(monkeypatch):
    monkeypatch.setattr(Hub, "surveillance_manage_allowed", True)
    async def logout():
        pass
    managed = CamerasPage(logout)
    assert managed.is_managing()
    assert ft.Icons.RADAR in icons(bar(managed)) and ft.Icons.LOGOUT in icons(bar(managed))
    assert ft.Icons.REFRESH in icons(bar(managed))


def test_viewer_shows_the_grid(hub, page):
    viewer = CamerasPage(manage=False)
    asyncio.run(viewer.reload())
    assert hub["get_cameras"] == 1
    assert len(body(viewer).controls) == 2 and viewer.single_camera() is None


def test_viewer_without_cameras_does_not_offer_a_scan(hub, page, monkeypatch):
    monkeypatch.setattr(Hub, "get_cameras", classmethod(lambda cls: ([], True)))
    viewer = CamerasPage(manage=False)
    asyncio.run(viewer.reload())
    assert "surveillance app" in viewer._status_bar.content.value      # in the status bar at the bottom


def test_viewer_single_camera_listens_and_talks_but_does_not_edit(hub, page):
    viewer = CamerasPage(manage=False)
    asyncio.run(viewer.reload())
    viewer._show_single(CAMERAS[0])
    single_bar = body(viewer).controls[0]
    assert viewer.single_camera() == CAMERAS[0]
    assert isinstance(viewer.talk_button(), TalkButton) and viewer.talk_button() in single_bar.controls
    assert ft.Icons.VOLUME_OFF in icons(single_bar)       # Listen
    assert ft.Icons.ARROW_BACK in icons(single_bar)       # back to the grid
    assert ft.Icons.EDIT not in icons(single_bar)         # no name and login


def test_surveillance_single_camera_edits(hub, page):
    managed = CamerasPage(lambda: None)
    asyncio.run(managed.reload())
    managed._show_single(CAMERAS[0])
    single_bar = body(managed).controls[0]
    assert ft.Icons.EDIT in icons(single_bar) and isinstance(managed.talk_button(), TalkButton)


def test_listen_toggles_the_tile(hub, page):
    viewer = CamerasPage(manage=False)
    asyncio.run(viewer.reload())
    viewer._show_single(CAMERAS[0])
    asyncio.run(viewer._mute_clicked(None))
    assert viewer._mute.icon == ft.Icons.VOLUME_UP
    asyncio.run(viewer._mute_clicked(None))
    assert viewer._mute.icon == ft.Icons.VOLUME_OFF


def test_back_to_the_grid_drops_the_talk_button(hub, page):
    viewer = CamerasPage(manage=False)
    asyncio.run(viewer.reload())
    viewer._show_single(CAMERAS[0])
    viewer._show_grid()
    assert viewer.talk_button() is None and viewer.single_camera() is None


########### close: leaving the cameras tool
def test_close_stops_talking_and_drops_the_tiles(hub, page, monkeypatch):
    viewer = CamerasPage(manage=False)
    asyncio.run(viewer.reload())
    viewer._show_single(CAMERAS[0])
    talk = viewer.talk_button()
    monkeypatch.setattr(talk, "is_talking", lambda: True)
    viewer.close()
    assert viewer.is_closed() and viewer.talk_button() is None and viewer.single_camera() is None
    assert (talk.stop, ()) in page.tasks                  # the talk ends (the mic off, the hub told)
    assert body(viewer).controls == []                    # no tiles: no players, no stills


def test_close_without_talking_schedules_nothing(hub, page):
    viewer = CamerasPage(manage=False)
    asyncio.run(viewer.reload())
    viewer._show_single(CAMERAS[0])
    page.tasks.clear()      # #309 showing the camera asks whether it has an optical zoom
    viewer.close()
    assert page.tasks == []


def test_a_reload_after_close_shows_nothing(hub, page):
    viewer = CamerasPage(manage=False)
    viewer.close()
    asyncio.run(viewer.reload())
    assert body(viewer).controls == []
    viewer.did_mount()
    assert page.tasks == []                               # no reload either


########### the cameras tool in chat
def test_cameras_is_a_chat_tool(hub):
    assert ("cameras", ft.Icons.VIDEOCAM, "cameras", ()) in TOOLS
    assert "cameras" in [route for route, icon, label in Header.offered_tools()]
    assert chat_main.PAGES["cameras"] is CameraViewerPage


def test_page_shows_the_viewer_without_managing(hub, page):
    tool = CameraViewerPage(Navigator())
    assert not tool.cameras().is_managing()


def test_leaving_the_page_closes_the_viewer(hub, page):
    tool = CameraViewerPage(Navigator())
    tool.on_enter()
    tool.on_leave()
    assert tool.cameras().is_closed()


def test_app_navigation_closes_the_viewer_it_leaves(hub, page, monkeypatch):
    """App._show: the page before gets on_leave, so the cameras tool stops when another page opens"""
    app = chat_main.App.__new__(chat_main.App)
    app.page = page
    app.navigator = chat_main.Navigator(lambda name, **kw: None, lambda: True)
    app.current_page, app._current_name = None, None
    app._stack = [("cameras", {})]
    monkeypatch.setattr(chat_main.App, "create_page", lambda self, name: CameraViewerPage(self.navigator))
    app._show("cameras")
    first = app.current_page
    assert isinstance(first, CameraViewerPage) and not first.cameras().is_closed()
    app._show("cameras")
    assert first.cameras().is_closed() and not app.current_page.cameras().is_closed()


########### labels and the reload button in the header
def texts(control) -> list[str]:
    found = []

    def walk(c):
        if isinstance(c, ft.Text):
            found.append(c.value)
        for child in (getattr(c, "controls", None) or []) + ([c.content] if isinstance(getattr(c, "content", None), ft.Control) else []):
            walk(child)
    walk(control)
    return found


def test_cameras_page_has_no_cameras_label(hub, page):
    tool = CameraViewerPage(Navigator())
    assert "Cameras" not in texts(tool)


def test_reload_button_is_in_the_header_and_reloads(hub, page):
    tool = CameraViewerPage(Navigator())
    actions = tool._header.controls[2]      # back, the spacer, the page's buttons (a row of their own), tools, menu
    assert isinstance(actions, ft.Row) and tool.reload_button() in actions.controls
    assert ft.Icons.REFRESH not in icons(bar(tool.cameras()))
    tool.reload_button().on_click(None)
    assert (tool.cameras().reload, ()) in page.tasks


def test_backroom_page_has_no_label(hub, page):
    from app.ui.backroom_page import BackroomPage
    assert "Backroom" not in texts(BackroomPage(Navigator()))



########### zoom and pan of the camera on its own
def viewers(control) -> list:
    """the InteractiveViewers in a control tree"""
    found = []

    def walk(c):
        if isinstance(c, ft.InteractiveViewer):
            found.append(c)
        for child in (getattr(c, "controls", None) or []) + ([c.content] if isinstance(getattr(c, "content", None), ft.Control) else []):
            walk(child)
    walk(control)
    return found


def test_single_camera_zooms_and_pans_but_its_bar_does_not(hub, page):
    viewer = CamerasPage(manage=False)
    asyncio.run(viewer.reload())
    viewer._show_single(CAMERAS[0])
    column = body(viewer)
    zoom = column.controls[1]
    assert isinstance(zoom, ft.InteractiveViewer) and zoom.content is viewer._single_tile
    assert zoom.min_scale == 1.0 and zoom.max_scale >= 4.0
    assert zoom.pan_enabled and zoom.scale_enabled and zoom.trackpad_scroll_causes_scale
    bar_ = column.controls[0]
    assert viewers(bar_) == []
    assert ft.Icons.ARROW_BACK in icons(bar_) and ft.Icons.VOLUME_OFF in icons(bar_)
    assert viewer.talk_button() in bar_.controls


def test_grid_tiles_do_not_zoom(hub, page):
    viewer = CamerasPage(manage=False)
    asyncio.run(viewer.reload())
    assert len(body(viewer).controls) == 2 and viewers(viewer) == []


def test_back_to_the_grid_drops_the_zoomed_tile(hub, page):
    viewer = CamerasPage(manage=False)
    asyncio.run(viewer.reload())
    viewer._show_single(CAMERAS[0])
    viewer._show_grid()
    assert viewer._single_tile is None and viewers(viewer) == []


def test_close_drops_the_zoomed_tile(hub, page):
    viewer = CamerasPage(manage=False)
    asyncio.run(viewer.reload())
    viewer._show_single(CAMERAS[0])
    viewer.close()
    assert viewer._single_tile is None and viewers(viewer) == [] and body(viewer).controls == []



########### the camera dialog
from rueckgrat_client.ui.camera_dialog import CameraDialog


async def nothing(*a):
    pass


def dialog_texts(dialog) -> list[str]:
    return [c.value for c in dialog.content.controls if isinstance(c, ft.Text)]


def test_dialog_does_not_repeat_the_title_or_show_ok():
    dialog = CameraDialog({"id": 1, "name": "C100", "model": "C100", "host": "C100", "status": "ok", "streams": []}, nothing, on_delete=nothing)
    assert dialog.title.value == "C100" and dialog_texts(dialog) == []


def test_dialog_shows_new_details_and_a_status_that_needs_attention():
    dialog = CameraDialog({"id": 1, "name": "porch", "vendor": "TP-Link", "model": "C200", "host": "192.168.1.5",
                           "status": "needs login", "streams": []}, nothing, on_delete=nothing)
    assert dialog_texts(dialog) == ["TP-Link C200", "needs login"]


def test_dialog_has_no_counters_and_no_find_streams():
    dialog = CameraDialog({"id": 1, "name": "C100", "status": "ok"}, nothing, nothing, nothing)   # the old 4 arguments
    assert all(field.counter == "" for field in dialog.content.controls if isinstance(field, ft.TextField))
    assert [a.text if hasattr(a, "text") else a.content for a in dialog.actions] == ["Delete", "Cancel", "Save"]
    assert dialog.actions_alignment == ft.MainAxisAlignment.SPACE_BETWEEN


SETTINGS = {"feed_interrupted_enabled": True, "feed_interrupted_grace_seconds": 300, "feed_interrupted_black_threshold": 8}
WITH_SETTINGS = {"id": 1, "name": "Master", "model": "C100", "host": "C100", "status": "ok", "streams": [], "settings": SETTINGS}


def feed_card(dialog) -> ft.Container:
    return dialog.content.controls[-1]


def feed_fields(dialog) -> list[ft.TextField]:
    return [field for row in feed_card(dialog).content.controls if isinstance(row, ft.Row) for field in row.controls]


def test_a_camera_with_settings_gets_a_feed_card_inside_its_dialog_as_wide_as_the_dialog():
    dialog = CameraDialog(WITH_SETTINGS, nothing, on_delete=nothing)
    card = feed_card(dialog)
    assert isinstance(card, ft.Container) and dialog.content.width == CameraDialog.WIDTH and dialog.content.controls[-1] is card
    expected = [dialog._label, dialog._username, dialog._password] + ([dialog._cloud_password] if dialog._cloud_password is not None else [])
    assert dialog.content.controls[-1 - len(expected):-1] == expected       # the existing fields stay (a Tapo also gets its cloud password)
    fields = feed_fields(dialog)
    assert [f.label for f in fields] == ["Escalate after (min)", "Black level (0-50)"]       # no importance fields
    assert all(f.expand and f.counter == "" for f in fields)                    # two of equal width, aligned with each other
    assert [len(r.controls) for r in card.content.controls if isinstance(r, ft.Row)] == [2]
    assert [f.value for f in fields] == ["5", "8"] and dialog._feed_enabled.value is True
    assert fields[0].helper == "becomes camera down"
    assert not any(isinstance(c, ft.TextField) and "mportance" in (c.label or "") for c in card.content.controls)
    assert [a.text if hasattr(a, "text") else a.content for a in dialog.actions] == ["Delete", "Cancel", "Save"]


def test_a_camera_without_settings_has_no_card():
    dialog = CameraDialog({"id": 1, "name": "C100", "status": "ok"}, nothing, on_delete=nothing)
    assert not any(isinstance(c, ft.Container) for c in dialog.content.controls) and dialog.settings() == {}
    assert dialog.changes() == {"label": "C100"}


def test_the_dialog_reports_only_the_settings_that_changed_in_the_hubs_units():
    dialog = CameraDialog(WITH_SETTINGS, nothing, on_delete=nothing)
    assert dialog.changes() == {"label": "Master"} and dialog.settings() == SETTINGS         # nothing touched: no settings
    dialog._feed_grace.value, dialog._feed_black.value, dialog._feed_enabled.value = "10", "0,0", False
    assert dialog.changes() == {"label": "Master", "settings": {"feed_interrupted_grace_seconds": 600,
                                                                "feed_interrupted_black_threshold": 0,
                                                                "feed_interrupted_enabled": False}}


def test_a_number_outside_its_range_or_no_number_is_shown_on_its_field_and_not_saved():
    dialog = CameraDialog(WITH_SETTINGS, nothing, on_delete=nothing)
    dialog._feed_black.value, dialog._feed_grace.value = "99", "-4"
    assert not dialog.valid()
    assert dialog._feed_black.error_text == "0 to 50" and dialog._feed_grace.error_text == "0 to 10080"
    assert "settings" not in dialog.changes()                  # nothing clamped: the settings stay as they were
    dialog._feed_black.value, dialog._feed_grace.value = "high", "5"
    assert not dialog.valid() and dialog._feed_black.error_text == "not a number" and dialog._feed_grace.error_text is None
    dialog._feed_black.value = ""
    assert not dialog.valid() and dialog._feed_black.error_text == "not a number"
    dialog._feed_black.value = "50"
    assert dialog.valid() and dialog._feed_black.error_text is None
    assert dialog.changes()["settings"] == {"feed_interrupted_black_threshold": 50}


def test_save_with_a_bad_number_keeps_the_dialog_open_and_sends_nothing():
    saved = []

    async def on_save(changes):
        saved.append(changes)

    dialog = CameraDialog(WITH_SETTINGS, on_save, on_delete=nothing)
    dialog.update = lambda: None
    dialog.open = True
    dialog._feed_grace.value = "abc"
    asyncio.run(dialog._save(None))
    assert saved == [] and dialog.open and dialog._feed_grace.error_text == "not a number"
    dialog._feed_grace.value = "2"
    asyncio.run(dialog._save(None))
    assert saved == [{"label": "Master", "settings": {"feed_interrupted_grace_seconds": 120}}] and not dialog.open


def test_save_hands_the_changed_settings_to_its_owner_and_close():
    saved = []

    async def on_save(changes):
        saved.append(changes)

    dialog = CameraDialog(WITH_SETTINGS, on_save, on_delete=nothing)
    dialog.update = lambda: None
    dialog._feed_black.value = "0"
    asyncio.run(dialog._save(None))
    assert saved == [{"label": "Master", "settings": {"feed_interrupted_black_threshold": 0}}] and not dialog.open


def test_the_page_saves_the_settings_apart_from_the_name_and_login(monkeypatch):
    calls = []
    monkeypatch.setattr(Hub, "update_camera", classmethod(lambda cls, i, **c: calls.append(("update", c)) or {"status": "ok"}))
    monkeypatch.setattr(Hub, "resolve_camera", classmethod(lambda cls, i: calls.append(("resolve", i)) or {"status": "ok"}))
    monkeypatch.setattr(Hub, "update_camera_settings", classmethod(lambda cls, i, **s: calls.append(("settings", s)) or {"status": "ok", "settings": s}))
    camera = CamerasPage._save_camera(1, {"label": "porch", "settings": {"feed_interrupted_grace_seconds": 60}})
    assert camera["settings"] == {"feed_interrupted_grace_seconds": 60}
    assert calls == [("update", {"label": "porch"}), ("resolve", 1), ("settings", {"feed_interrupted_grace_seconds": 60})]
    calls.clear()
    monkeypatch.setattr(Hub, "update_camera_settings", classmethod(lambda cls, i, **s: None))    # the hub refused them: the camera as it was
    assert CamerasPage._save_camera(1, {"label": "porch", "settings": {"feed_interrupted_enabled": False}}) == {"status": "ok"}


def test_the_hub_client_patches_the_settings_route(monkeypatch):
    sent = []
    monkeypatch.setattr(Hub, "_json", classmethod(lambda cls, send, path, timeout=10, **kw: sent.append((send.__name__, path, kw["json"])) or {"camera": {"id": 4}}))
    assert Hub.update_camera_settings(4, feed_interrupted_enabled=False) == {"id": 4}
    assert sent == [("patch", "/cameras/4/settings", {"feed_interrupted_enabled": False})]


def test_save_without_a_login_looks_the_streams_up(monkeypatch):
    calls = []
    monkeypatch.setattr(Hub, "update_camera", classmethod(lambda cls, i, **c: calls.append(("update", c)) or {"status": "ok"}))
    monkeypatch.setattr(Hub, "resolve_camera", classmethod(lambda cls, i: calls.append(("resolve", i)) or {"status": "ok", "resolved": True}))
    assert CamerasPage._save_camera(1, {"label": "porch"}) == {"status": "ok", "resolved": True}
    assert calls == [("update", {"label": "porch"}), ("resolve", 1)]


def test_save_with_a_login_leaves_the_lookup_to_the_hub(monkeypatch):
    calls = []
    monkeypatch.setattr(Hub, "update_camera", classmethod(lambda cls, i, **c: calls.append("update") or {"status": "ok"}))
    monkeypatch.setattr(Hub, "resolve_camera", classmethod(lambda cls, i: calls.append("resolve") or None))
    assert CamerasPage._save_camera(1, {"label": "porch", "username": "u", "password": "p"}) == {"status": "ok"}
    assert calls == ["update"]


########### who may use the cameras (#273: the hub says it at login, surveillance_allowed includes the cameras)
@pytest.mark.parametrize("cameras, surveillance, offered", [(False, False, False), (True, False, True), (False, True, True), (True, True, True)])
def test_the_cameras_tool_is_offered_only_to_users_who_may_use_the_cameras(monkeypatch, cameras, surveillance, offered):
    monkeypatch.setattr(Hub, "cameras_allowed", cameras)
    monkeypatch.setattr(Hub, "surveillance_allowed", surveillance)
    assert ("cameras" in [route for route, icon, label in Header.offered_tools()]) == offered
    assert Hub.camera_access() == offered
    assert ("cameras" in [tile.data for tile in Header.tool_tiles(lambda route: None)]) == offered
    assert [route for route, icon, label in Header.offered_tools() if route != "cameras"] == \
        [route for route, _, _, needs in TOOLS if route != "cameras" and Capabilities.has(*needs)]      # nothing else hides


def test_the_cameras_page_opened_without_access_says_so_and_asks_nothing(hub, page, monkeypatch):
    monkeypatch.setattr(Hub, "cameras_allowed", False)
    tool = CameraViewerPage(Navigator())
    assert "Your account has no access to the cameras." in texts(tool)
    assert not tool.reload_button().visible

    def contains(control, wanted) -> bool:
        return control is wanted or any(contains(c, wanted) for c in (getattr(control, "controls", None) or []) +
                                        ([control.content] if isinstance(getattr(control, "content", None), ft.Control) else []))
    assert not contains(tool, tool.cameras()) and contains(tool, tool._header)
    tool.reload()
    tool.on_enter()
    tool.on_leave()
    assert page.tasks == [] and hub["get_cameras"] == 0


def test_the_session_keeps_the_camera_permissions_and_logout_forgets_them(monkeypatch):
    for name, value in (("cameras_allowed", False), ("surveillance_allowed", False), ("nsfw_allowed", False), ("access_token", ""),
                        ("refresh_token", ""), ("user_id", -1), ("user_name", ""), ("token_time", 0.0)):
        monkeypatch.setattr(Hub, name, value)
    monkeypatch.setattr(Hub, "config", SimpleNamespace(refresh_token=""), raising=False)
    monkeypatch.setattr(Hub, "close_connection", classmethod(lambda cls: asyncio.sleep(0)))
    Hub._set_session({"access_token": "a", "refresh_token": "r", "user_id": 3, "cameras_allowed": True, "surveillance_allowed": True})
    assert Hub.cameras_allowed and Hub.surveillance_allowed and Hub.camera_access()
    Hub._set_session({"access_token": "a", "refresh_token": "r", "user_id": 3})      # an older hub does not tell: no access
    assert not Hub.cameras_allowed and not Hub.surveillance_allowed and not Hub.camera_access()
    Hub._set_session({"access_token": "a", "refresh_token": "r", "user_id": 3, "cameras_allowed": True})
    assert Hub.camera_access() and not Hub.surveillance_allowed
    monkeypatch.setattr(Hub, "access_token", "")        # nothing to revoke at the hub
    asyncio.run(Hub.logout())
    assert not Hub.cameras_allowed and not Hub.surveillance_allowed and not Hub.camera_access()


def test_a_tiles_still_image_fills_the_tile_instead_of_staying_its_pixel_size():
    """a Stack lays its children out loosely: every layer is positioned on all sides, so a still image (timeline
    snapshots, the fallback stills) scales up (CONTAIN) and is centred when the tile is larger than the image"""
    from rueckgrat_client.common.camera.ui.camera_tile import CameraTile
    tile = CameraTile("Master")
    layers = tile.content.controls
    assert all((layer.left, layer.top, layer.right, layer.bottom) == (0, 0, 0, 0) for layer in layers[:-1])   # not the name badge
    image = layers[-3]                                  # under the detection boxes (#273) and the name badge
    assert isinstance(image, ft.Image)                  # the still itself is positioned: tight constraints reach it,
    assert image.fit == ft.BoxFit.CONTAIN               # so CONTAIN scales it up (a Container with alignment would loosen them)
    video = CameraTile("Master", "https://hub.invalid/stream")._video
    if video is not None:
        assert (video.left, video.top, video.right, video.bottom) == (0, 0, 0, 0)
