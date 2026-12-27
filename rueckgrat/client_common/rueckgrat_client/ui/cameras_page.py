import asyncio
import json
from datetime import datetime
from pathlib import Path
from collections import OrderedDict

import flet as ft
from rueckgrat_client.common.i18n import t

from rueckgrat_client.common.camera.ui.camera_grid import CameraGrid
from rueckgrat_client.common.camera.camera_stream import CameraStream
from rueckgrat_client.common.camera.ui.camera_tile import CameraTile
from rueckgrat_client.utils.hub import Hub
from rueckgrat_client.utils.camera_alarm_controller import CameraAlarmController
from .camera_dialog import CameraDialog
from .camera_clip_cache import CameraClipCache
from .camera_event_cell import CameraEventCell
from .camera_event_dialog import CameraEventDialog
from .camera_group_fields import CameraGroupFields
from .camera_people_dialog import CameraPeopleDialog
from .camera_categories_dialog import CameraCategoriesDialog
from .camera_settings_export_dialog import CameraSettingsExportDialog
from .camera_settings_import_dialog import CameraSettingsImportDialog
from .camera_timeline import CameraTimeline
from .camera_map import CameraMap
from .camera_priority_layout import CameraPriorityLayout
from ..ui import theme
from .app_dialog import AppDialog
from .talk_button import TalkButton


class CamerasPage(ft.Container):
    """#273 the user's cameras through the hub: all of them (sub streams) in a grid, one (main stream) on its own.
    a remote control and view only, the camera on its own can be zoomed and panned: scanning, streams and logins happen on the hub and its camera relay.
    shared by the surveillance app (manage: scan, a camera's name and login, log out) and chat's cameras tool
    (manage=False: watch, listen and talk only; reload() is for its page's header). close() stops it for good (players, stills, talking).
    #273 managing, the top bar switches between Live and Timeline: all cameras in a grid (CameraEventCell: the snapshot of
    the event at the playhead, what it was and when under it, a click shows that camera on its own, zoomable) under the
    CameraTimeline of what the camera detection saw. #273 in Timeline mode the bar has a toggle for the detection's boxes
    over the pictures (people, faces, animals, fire: toggle_boxes), and an event can be deleted from its cell (asked
    first, delete_event: the hub deletes it with its pictures, the timeline drops it at once).
    COD-95 only a user who may change the surveillance (Hub.surveillance_manage_allowed) gets Scan, a camera's name and
    login, "Who is this?", deletes events and changes people and groups; the others look at Live, the Timeline and the
    people (People, read only). #287 Alarms: the categories of the events and which notify (read only too)"""

    LIVE, TIMELINE, LIST, MAP = "live", "timeline", "list", "map"     # #293 List, #313 Map
    TIMELINE_CELL_RATIO = 1.45          # the camera's 16:9 and its two lines under it
    LIVE_BOXES_SECONDS = 1.0            # how often the live view asks the hub for the detection's latest boxes
    IMAGE_CACHE = 64                    # event snapshots kept while playing back
    NO_GROUP, NEW_GROUP = "0", "new"    # #273 "Who is this?": no group, a new group

    def __init__(self, on_logout=None, manage: bool = True, on_settings=None, priority_cameras=None,
                 on_priority_change=None, **kwargs):
        """on_logout: async, None: no log out button. manage: Scan and a camera's name and login (CameraDialog).
        on_settings: #286 shows a settings button instead of the log out one (the logout is in the settings' Account).
        priority_cameras: #312 the ids of the cameras shown bigger (this device's choice), on_priority_change(ids) is
        told when the user changes them, to keep them"""
        self._priority: set[int] = {int(i) for i in (priority_cameras or [])}
        self._on_priority_change = on_priority_change
        self._live_tiles: list[tuple[int, CameraTile]] = []
        self._software_video_rendering = False     # this device draws the streams with the CPU instead of the GPU
        self._live_layout: CameraPriorityLayout | None = None
        self._timeline_layout: CameraPriorityLayout | None = None
        self._on_logout = on_logout
        self._on_settings = on_settings
        self._manage = manage
        self._settings_picker: ft.FilePicker | None = None
        self._change = manage and Hub.surveillance_manage_allowed      # COD-95: may change the surveillance
        self._closed = False
        self._cameras: list[dict] = []
        self._single: dict | None = None
        self._single_tile: CameraTile | None = None
        self._single_content: ft.Control | None = None   # the single-camera view while it is the body, else None
        self._user_left_single = False    # the user clicked Back from the camera on its own: a late save keeps the grid
        self._talk: TalkButton | None = None
        self._mute = ft.IconButton(ft.Icons.VOLUME_OFF, tooltip=t("cameras.listen"), on_click=self._mute_clicked)
        # #309 the optical zoom of the camera on its own, a slider from wide to tele, shown only when it has one (ONVIF PTZ zoom)
        self._zoom_slider = ft.Slider(min=0.0, max=1.0, value=0.0, width=180, tooltip=t("cameras.zoom"), visible=False,
                                      on_change_end=self._zoom_changed)
        self._zoom_wide = ft.Icon(ft.Icons.ZOOM_OUT, size=18, visible=False)
        self._zoom_tele = ft.Icon(ft.Icons.ZOOM_IN, size=18, visible=False)
        self._info = ft.Text("")
        self._scan = ft.Button(t("cameras.scan"), icon=ft.Icons.RADAR, on_click=self._scan_clicked) if self._change else None
        # #273 the known people and their groups (CameraPeopleDialog)
        self._people = ft.Button(t("cameras.people"), icon=ft.Icons.GROUPS, on_click=self._people_clicked) if manage else None
        # #287 how urgent each kind of event is and which categories notify (CameraCategoriesDialog)
        self._alarms = ft.Button(t("cameras.alarms"), icon=ft.Icons.NOTIFICATIONS_ACTIVE, on_click=self._alarms_clicked) if manage else None
        self._grid = CameraGrid()
        self._body = ft.Container(self._grid, expand=True)
        # #312 which cameras show bigger in the Live and Timeline grids: a menu of the cameras, checked ones priority
        self._priority_menu = ft.PopupMenuButton(icon=ft.Icons.DASHBOARD_CUSTOMIZE, items=[], tooltip=t("cameras.priority"), visible=False,
                                                 menu_position=ft.PopupMenuPosition.UNDER)
        self._mode = self.LIVE
        self._timeline: CameraTimeline | None = None
        self._map: CameraMap | None = None
        self._cells: list[CameraEventCell] = []
        self._timeline_single: int | None = None     # the camera shown on its own in the timeline, None: the grid
        self._timeline_details: ft.Row | None = None  # what the event dialog told about that camera's event
        self._timeline_dialog: CameraEventDialog | None = None   # its clip controls, when the event has a clip
        self._timeline_details_event: dict | None = None         # the event those details are of
        self._clip_playhead: float | None = None     # #302 where the playhead was when the clip controls last saw it
        self._images: "OrderedDict[int, bytes]" = OrderedDict()
        self._clips = CameraClipCache(Hub)
        self._boxes_showing = False
        self._boxes_button = ft.IconButton(ft.Icons.CENTER_FOCUS_WEAK, selected_icon=ft.Icons.CENTER_FOCUS_STRONG,
                                           selected=False, tooltip=t("cameras.show_boxes"), visible=False,
                                           on_click=lambda e: self.toggle_boxes())
        self._live_boxes_running = False     # the live boxes loop runs
        self._live_pictures: dict[int, bytes] = {}   # a still of each live camera, for where its picture is in the tile
        self._refreshing = False
        self._unmounted = False
        self._modes = ft.SegmentedButton(
            segments=[ft.Segment(self.LIVE, label=t("cameras.tab_live"), icon=ft.Icons.VIDEOCAM),
                      ft.Segment(self.TIMELINE, label=t("cameras.tab_timeline"), icon=ft.Icons.TIMELINE),
                      ft.Segment(self.LIST, label=t("cameras.tab_list"), icon=ft.Icons.LIST),
                      ft.Segment(self.MAP, label=t("cameras.tab_map"), icon=ft.Icons.MAP)],
            selected=[self.LIVE], show_selected_icon=False, on_change=self._mode_changed) if manage else None
        # manage=False: the page's own header has the reload button (CameraViewerPage), not a second one here
        # the timeline refreshes itself, so its Reload only shows in Live mode
        self._reload = ft.IconButton(ft.Icons.REFRESH, tooltip=t("cameras.reload"), on_click=self._reload_clicked) if manage else None
        reload = [self._reload] if self._reload is not None else []
        # Scan, People and Alarms in one menu behind an icon-only button in the buttons' style (a user who may only
        # look has no Scan: COD-95)
        self._menu = None
        self._scan_item = None
        if manage:
            items = ([ft.PopupMenuItem(content=t("cameras.scan"), icon=ft.Icons.RADAR, on_click=self._scan_clicked)]
                     if self._scan is not None else [])
            items += [ft.PopupMenuItem(content=t("cameras.people"), icon=ft.Icons.GROUPS, on_click=self._people_clicked),
                      ft.PopupMenuItem(content=t("cameras.alarms"), icon=ft.Icons.NOTIFICATIONS_ACTIVE, on_click=self._alarms_clicked)]
            if self._change:        # the surveillance settings as a json file, only for a user who may change them
                items += [ft.PopupMenuItem(content=t("cameras.export_settings"), icon=ft.Icons.DOWNLOAD,
                                           on_click=self._export_settings_clicked),
                          ft.PopupMenuItem(content=t("cameras.import_settings"), icon=ft.Icons.UPLOAD,
                                           on_click=self._import_settings_clicked)]
            self._scan_item = items[0] if self._scan is not None else None
            self._menu = ft.PopupMenuButton(
                icon=ft.Icons.MENU,     # a plain icon button, like Settings on the right
                items=items, tooltip=t("cameras.manage_tooltip") if self._scan is not None else "People and Alarms",
                menu_position=ft.PopupMenuPosition.UNDER)
        menu = [self._menu] if self._menu is not None else []
        # the controls wrap onto another line in a narrow window instead of being clipped. the spacer pushing the
        # settings / log out button to the right cannot be in a wrapping row, so the controls wrap in a row of their own
        # #310 active alarm situation selector (Home / Away / Night / custom) & unified We're-safe / Snooze button
        self._situations: list[dict] = []
        self._active_situation_id: int | None = None
        self._snoozed_until: float = 0.0
        self._situation_label = ft.Text("Home", size=13)
        self._situation_menu = ft.PopupMenuButton(
            content=ft.Row([ft.Icon(ft.Icons.SHIELD_OUTLINED, size=18), self._situation_label], spacing=4, tight=True),
            items=[],
            tooltip=t("cameras.active_situation"),
            visible=False,
            menu_position=ft.PopupMenuPosition.UNDER,
        ) if manage else None
        self._safe_button = ft.OutlinedButton(
            t("cameras.we_are_safe_short"),
            icon=ft.Icons.CHECK_CIRCLE_OUTLINE,
            tooltip=t("alarms.we_are_safe"),
            on_click=self._safe_clicked,
        ) if manage else None
        alarm_bar = ([self._situation_menu, self._safe_button] if manage else [])
        self._bar_controls = ft.Row(menu + reload +
                                    ([self._modes] if self._modes else []) + [self._priority_menu] + alarm_bar,
                                    wrap=True, run_spacing=8, expand=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        bar = ft.Row([self._bar_controls], vertical_alignment=ft.CrossAxisAlignment.START)
        if on_settings is not None:
            bar.controls.append(ft.IconButton(ft.Icons.SETTINGS, tooltip=t("cameras.settings"), on_click=self._settings_clicked))
        elif on_logout is not None:
            bar.controls.append(ft.IconButton(ft.Icons.LOGOUT, tooltip=t("cameras.logout"), on_click=self._logout_clicked))
        self._bar = bar
        if not manage:
            # chat's cameras tool: the page's header is above, so the empty top bar takes no room (and no spacing) and
            # the cameras sit right under the header. its live boxes toggle is in that header (CameraViewerPage)
            bar.controls = []
            bar.visible = False
        # the status bar at the very bottom: the info text (loading ..., scanning ..., 3 cameras) under a subtle line
        self._info.size = 12
        self._status_bar = ft.Container(self._info, border=ft.Border.only(top=ft.BorderSide(1, ft.Colors.GREY_800)),
                                        padding=ft.Padding.symmetric(horizontal=8, vertical=3))
        super().__init__(expand=True, padding=ft.Padding.only(left=8, right=8, top=8),
                         content=ft.Column([bar, self._body, self._status_bar], expand=True, spacing=10 if manage else 0),
                         **kwargs)

    def is_managing(self) -> bool:
        return self._manage

    def is_closed(self) -> bool:
        return self._closed

    def single_camera(self) -> dict | None:
        """the camera shown on its own, None while the grid shows"""
        return self._single

    def talk_button(self) -> TalkButton | None:
        """the talk button of the camera on its own, None while the grid shows"""
        return self._talk

    def mode(self) -> str:
        """LIVE, TIMELINE, LIST or MAP"""
        return self._mode

    def camera_map(self) -> CameraMap | None:
        """#313 the surveillance map while Map mode shows"""
        return self._map if self._mode == self.MAP else None

    def timeline(self) -> CameraTimeline | None:
        """the timeline while it shows"""
        return self._timeline if self._mode in (self.TIMELINE, self.LIST) else None

    def timeline_cells(self) -> list[CameraEventCell]:
        return list(self._cells) if self._mode == self.TIMELINE else []

    def did_mount(self):
        self._unmounted = False
        CameraAlarmController.register_camera_switcher(self.open_camera_by_id)
        CameraAlarmController.register_state_listener(self._on_alarm_state_changed)
        if not self._closed:
            self.page.run_task(self.reload)

    def will_unmount(self):
        self._unmounted = True          # the timeline's auto refresh ends, and the live boxes loop
        CameraAlarmController.register_camera_switcher(None)
        CameraAlarmController.unregister_state_listener(self._on_alarm_state_changed)

    def close(self):
        """for good (chat leaves its cameras tool): talking stops, the tiles go and with them their players and stills"""
        self._closed = True
        self._live_boxes_running = False
        CameraAlarmController.register_camera_switcher(None)
        CameraAlarmController.unregister_state_listener(self._on_alarm_state_changed)
        if self._timeline is not None:
            self._timeline.close()
        if self._talk is not None and self._talk.is_talking():
            self.page.run_task(self._talk.stop)
        self._talk = None
        self._single = None
        self._single_tile = None
        self._grid.show([])
        self._body.content = self._grid
        self._update()

    async def reload(self, keep_view: bool = False):
        """loads the cameras anew and shows them. keep_view: the camera shown on its own in Live stays shown (with its
        new data), unless the user went back to all cameras or to another camera meanwhile"""
        cameras, available = await asyncio.to_thread(Hub.get_cameras)
        if self._closed:
            return
        if cameras is None:
            self._show_error("the hub did not answer")
            return
        self._cameras = cameras
        self._show_info("")
        if not available:
            self._show_error("the camera relay is not available on the hub")
        if self._scan_item is not None:
            self._scan_item.disabled = not available
        if self._mode == self.LIST:
            self.show_list()
        elif self._mode == self.TIMELINE:
            self.show_timeline()
        elif self._mode == self.MAP:
            self.show_map()
        else:
            single = self._single if keep_view and self._single_view_showing() else None
            fresh = next((c for c in cameras if single is not None and c.get("id") == single.get("id")), None)
            if fresh is not None:
                self._show_single(fresh)
            else:
                self._show_grid()
        if self._manage:
            await self._load_alarm_toolbar()

    def _update(self):
        try:
            self.update()
        except RuntimeError:
            pass    # not on a page (any more)

    def _show_info(self, text: str):
        """transient progress and results in the status bar at the bottom (connecting to the camera ..., scanning ...,
        loading ..., 3 cameras)"""
        self._info.value = text
        self._update()

    def _show_error(self, text: str):
        """an error as a message box (AppDialog.show_error), the status bar's text cleared"""
        self._show_info("")
        AppDialog.show_error(self, text)

    def _tile(self, camera: dict, kind: str, on_click) -> CameraTile:
        if not camera.get("enabled", True):
            return CameraTile(camera.get("name", ""), "", on_click=on_click, status="disabled", camera_disabled=True,
                              software_video_rendering=self._software_video_rendering)
        kinds = {stream["kind"]: stream for stream in camera.get("streams", [])}
        if kind not in kinds or not CameraStream(kind, "", kinds[kind].get("codec", "")).playable():
            kind = "main"       # no such stream, or one the relay cannot serve as MP4 (MJPEG): the main stream
        url = Hub.camera_stream_url(camera["id"], kind) if kind in kinds else ""
        status = "" if camera.get("status") == "ok" else camera.get("status", "")
        return CameraTile(camera.get("name", ""), url, Hub.auth_headers(), Hub.server_cert or "",
                          snapshot=lambda: Hub.get_camera_snapshot(camera["id"]), on_click=on_click, status=status,
                          software_video_rendering=self._software_video_rendering)

    def _single_view_showing(self) -> bool:
        """whether the camera on its own is what Live shows now, and the user did not click Back from it"""
        return (self._single is not None and self._single_content is not None
                and self._body.content is self._single_content and not self._user_left_single)

    def _back_to_grid(self):
        """the Back arrow of the camera on its own: all cameras. a save of that camera still on its way does not open it
        again when it finishes"""
        self._user_left_single = True
        self._show_grid()

    def _open_single(self, camera: dict):
        """the user clicked a camera in the grid: it on its own"""
        self._user_left_single = False
        self._show_single(camera)

    def _show_grid(self):
        self._single = None
        self._single_content = None
        self._single_tile = None
        self._talk = None       # unmounted with the single view: it stops talking itself
        self._show_zoom(None)
        self._live_tiles = [(camera["id"], self._tile(camera, "sub", lambda e, c=camera: self._open_single(c)))
                            for camera in self._cameras]
        self._body.content = self._live_grid()
        self._show_reload()                 # the boxes toggle shows in Live
        self._show_live_boxes_state()
        if not self._cameras:
            self._show_info(self._info.value or self._no_cameras_text())
        self._update()

    def _live_grid(self) -> ft.Control:
        """#312 the live tiles: the plain grid while none or all of them are priority cameras, otherwise the layout with
        the priority cameras bigger"""
        self._refresh_priority_menu()
        if CameraPriorityLayout.plan([i for i, _ in self._live_tiles], self._priority, 0)["uniform"]:
            self._live_layout = None
            self._grid.show([tile for _, tile in self._live_tiles])
            return self._grid
        if self._live_layout is None:
            self._live_layout = CameraPriorityLayout()
        self._live_layout.show(self._live_tiles, self._priority)
        return self._live_layout

    # ---- #312 priority cameras

    def priority_menu(self) -> ft.PopupMenuButton:
        """#312 the menu to pick the priority cameras (chat's cameras tool shows it in its header)"""
        return self._priority_menu

    def set_priority_cameras(self, ids, on_change=None) -> None:
        """#312 the priority cameras kept by the app, and where a change of them is kept (on_change(ids))"""
        self._priority = {int(i) for i in (ids or [])}
        self._on_priority_change = on_change

    def set_software_video_rendering(self, software: bool) -> None:
        """this device's choice (its settings): the camera streams are drawn by the CPU instead of the GPU, for machines
        whose GPU or driver shows them black or flickering. the tiles made from now on use it"""
        self._software_video_rendering = bool(software)

    def priority_cameras(self) -> list[int]:
        return sorted(self._priority)

    def set_priority(self, camera_id: int, priority: bool) -> None:
        """#312 a camera becomes a priority camera (shown bigger) or not: the grids anew, and kept by the app"""
        if priority:
            self._priority.add(int(camera_id))
        else:
            self._priority.discard(int(camera_id))
        self._priority_changed()

    def clear_priority(self) -> None:
        """#312 no priority cameras any more: the plain grid"""
        self._priority.clear()
        self._priority_changed()

    def _priority_changed(self) -> None:
        if self._on_priority_change is not None:
            self._on_priority_change(sorted(self._priority))
        if self._mode == self.LIVE and self._single is None:
            self._body.content = self._live_grid()
        elif self._mode == self.TIMELINE and self._timeline_single is None:
            self._layout_timeline()
        self._refresh_priority_menu()
        self._update()

    def _refresh_priority_menu(self) -> None:
        height = theme.scaled(40)
        chosen = sum(1 for camera in self._cameras if camera["id"] in self._priority)
        items = [ft.PopupMenuItem(content=ft.Text(t("cameras.priority"), size=12, color=ft.Colors.GREY_500),
                                  height=theme.scaled(30), disabled=True)]
        for camera in self._cameras:
            camera_id = camera["id"]
            items.append(ft.PopupMenuItem(
                content=camera.get("name", ""), height=height, checked=camera_id in self._priority,
                on_click=lambda e, c=camera_id: self.set_priority(c, c not in self._priority)))
        items.append(ft.PopupMenuItem(content=t("common.none"), height=height, on_click=lambda e: self.clear_priority()))
        self._priority_menu.items = items
        self._priority_menu.icon_color = ft.Colors.LIGHT_BLUE_300 if chosen else None
        self._priority_menu.visible = self._mode in (self.LIVE, self.TIMELINE) and bool(self._cameras)

    def _no_cameras_text(self) -> str:
        """the status bar's text while there are no cameras: in the surveillance app by a user who may scan (Scan is there),
        by one who may not, and in chat's cameras tool (manage=False)"""
        if self._change:
            return "no cameras yet, scan for them"
        if self._manage:
            return "no cameras yet, an admin has to add them"
        return "no cameras yet, the surveillance app scans for them"

    def show_live(self):
        """the live grid again: the timeline stops playing, its cells and their snapshots go"""
        self._timeline_single = None
        self._drop_timeline_dialog()
        self._timeline_details = None
        self._mode = self.LIVE
        if self._modes is not None:
            self._modes.selected = [self.LIVE]
        if self._timeline is not None:
            self._timeline.pause()
        self._cells = []
        self._show_reload()
        self._show_grid()

    def _show_reload(self):
        if self._reload is not None:
            self._reload.visible = self._mode == self.LIVE
        if self._boxes_button is not None:
            self._boxes_button.visible = self._mode in (self.TIMELINE, self.LIVE)
            if self._mode == self.LIVE and self._manage and self._boxes_button not in self._bar_controls.controls:
                self._bar_controls.controls.append(self._boxes_button)   # in the top bar while Live shows
            elif self._mode != self.LIVE and self._boxes_button in self._bar_controls.controls:
                self._bar_controls.controls.remove(self._boxes_button)   # the timeline's toolbar has it there
        self._priority_menu.visible = self._mode in (self.LIVE, self.TIMELINE) and bool(self._cameras)

    def _live_tiles_shown(self) -> list[tuple[int, CameraTile]]:
        """the live tiles on screen now: the camera on its own, or the grid's"""
        if self._mode != self.LIVE:
            return []
        if self._single is not None and self._single_tile is not None:
            return [(self._single["id"], self._single_tile)]
        return list(self._live_tiles)

    def _show_live_boxes_state(self) -> None:
        """the live tiles draw the detection's boxes while the toggle is on (and Live shows): they get the toggle's
        state, and the loop asking the hub for the latest boxes starts. switched off, their boxes go"""
        for _, tile in self._live_tiles_shown():
            tile.set_boxes_showing(self._boxes_showing)
            if not self._boxes_showing:
                tile.show_live_boxes(None, None)
        if self._boxes_showing and self._mode == self.LIVE and not self._live_boxes_running \
                and not self._closed and not self._unmounted:
            try:
                page = self.page
            except RuntimeError:
                page = None
            if page is not None:
                self._live_boxes_running = True
                page.run_task(self._live_boxes_loop)

    async def _live_boxes_loop(self) -> None:
        """while Live shows and the boxes are on: the detection's latest boxes from the hub every
        LIVE_BOXES_SECONDS, drawn on the live tiles. ends when Live is left, the boxes are switched off, the page is
        closed or unmounted"""
        try:
            while self._live_boxes_wanted():
                await self._refresh_live_boxes()
                await asyncio.sleep(self.LIVE_BOXES_SECONDS)
        finally:
            self._live_boxes_running = False

    def _live_boxes_wanted(self) -> bool:
        return self._boxes_showing and self._mode == self.LIVE and not self._closed and not self._unmounted

    async def _refresh_live_boxes(self) -> None:
        """one round: the latest boxes of each live tile, none for a camera the hub has none for (gone, stale)"""
        tiles = self._live_tiles_shown()
        if not tiles:
            return
        found = await asyncio.to_thread(Hub.get_camera_detections)
        if found is None or not self._live_boxes_wanted():
            return
        for camera_id, tile in tiles:
            if camera_id not in self._live_pictures:
                picture = await asyncio.to_thread(Hub.get_camera_snapshot, camera_id)
                if picture:
                    self._live_pictures[camera_id] = picture
            if not self._live_boxes_wanted():
                return
            tile.show_live_boxes(found.get(str(camera_id)) or [], self._live_pictures.get(camera_id))

    def boxes_showing(self) -> bool:
        return self._boxes_showing

    def boxes_button(self) -> ft.IconButton | None:
        return self._boxes_button

    def toggle_boxes(self) -> bool:
        """#273 the detection's boxes over the timeline's pictures on or off, the new state returned"""
        self._boxes_showing = not self._boxes_showing
        for cell in self._cells:
            cell.set_boxes_showing(self._boxes_showing)
        self._show_live_boxes_state()
        if self._boxes_button is not None:
            self._boxes_button.selected = self._boxes_showing
            self._boxes_button.tooltip = "Hide detection boxes" if self._boxes_showing else "Show detection boxes"
        self._update()
        return self._boxes_showing

    def show_list(self):
        """#293 the events of the timeline's range as a list only, newest first, with the timeline's range and its
        "Cameras" and "Types" filters (the same timeline, so they stay when switching between Timeline and List)"""
        self.show_timeline(list_view=True)

    def show_map(self):
        """#313 the surveillance map: background image with placed cameras, orientation and FOV cones"""
        self._timeline_single = None
        self._drop_timeline_dialog()
        self._timeline_details = None
        self._single = None
        self._single_tile = None
        self._talk = None
        self._show_zoom(None)
        if self._timeline is not None:
            self._timeline.pause()
        self._grid.show([])
        self._cells = []
        self._mode = self.MAP
        if self._modes is not None:
            self._modes.selected = [self.MAP]
        self._show_reload()
        if self._map is None:
            self._map = CameraMap(self._cameras, can_manage=self._change, on_open_camera=self._open_camera_from_map,
                                  on_error=self._show_error, on_info=self._show_info)
        else:
            self._map.set_cameras(self._cameras)
        self._body.content = self._map
        self._update()
        if self.page is not None:
            self.page.run_task(self._map.load)

    def _open_camera_from_map(self, camera: dict):
        """#313 clicking a placed camera on the map opens its single-camera view"""
        self._mode = self.LIVE
        if self._modes is not None:
            self._modes.selected = [self.LIVE]
        self._show_reload()
        self._user_left_single = False
        self._show_single(camera)

    def show_timeline(self, list_view: bool = False):
        """all cameras above the timeline (the same range and playhead as the last time), its events loaded anew.
        list_view: #293 the list of the events instead (show_list)"""
        self._mode = self.LIST if list_view else self.TIMELINE
        first_time = self._timeline is None
        if self._modes is not None:
            self._modes.selected = [self._mode]
        if list_view:
            self._timeline_single = None
            self._drop_timeline_dialog()
            self._timeline_details = None
        self._show_reload()
        self._single = None
        self._single_tile = None
        self._talk = None
        if self._timeline is None:
            self._timeline = CameraTimeline(Hub.get_camera_events, self._show_events, on_error=self._show_error,
                                            cameras=self._cameras,
                                            on_open_event=self._open_list_event, on_info=self._show_info)
        else:
            self._timeline.set_cameras(self._cameras)       # #305 a lane for each camera, the "Cameras" choice kept
        if self._boxes_button is not None:
            self._timeline.add_toolbar_control(self._boxes_button)   # the boxes toggle in the timeline's toolbar
        if self._timeline_single not in {camera["id"] for camera in self._cameras}:
            self._timeline_single = None        # the camera on its own is gone
            self._drop_timeline_dialog()
            self._timeline_details = None
        self._timeline_layout = None        # #312 its cells are made anew here
        self._cells = [CameraEventCell(camera, on_name=self._name_face if self._change else None, on_open=self._focus_timeline_camera,
                                       on_delete=self._confirm_delete if self._change else None) for camera in self._cameras]
        for cell in self._cells:
            cell.set_boxes_showing(self._boxes_showing)
        if self._timeline_single is not None and self._timeline is not None:
            self._show_events(self._timeline.active_events())     # the new cells show their events before the details are taken
        self._timeline.set_view(CameraTimeline.LIST if list_view else CameraTimeline.LANES)
        self.page.run_task(self._load_alarm_rules)       # #294 the alarm rules set in the Alarms dialog
        if list_view:
            self._body.content = self._timeline
        else:
            self._refresh_timeline_details()
            self._layout_timeline()
        self._update()
        if not self._closed:
            self.page.run_task(self._timeline.load, first_time)  # the first time the latest event, later where the playhead was
            if not self._refreshing and isinstance(self.page, ft.Page):
                self._refreshing = True
                self.page.run_task(self._auto_refresh)

    async def _auto_refresh(self):
        """while the timeline shows, its events (and a range ending at now) refreshed every REFRESH_SECONDS. it ends
        when Live shows again, the page closes or it is unmounted"""
        try:
            while self._refreshing_now():
                await asyncio.sleep(CameraTimeline.REFRESH_SECONDS)
                if self._refreshing_now():
                    await self._timeline.refresh()
        finally:
            self._refreshing = False

    def _refreshing_now(self) -> bool:
        return not self._closed and not self._unmounted and self._mode in (self.TIMELINE, self.LIST)

    def _show_events(self, events: list[dict]):
        """the timeline's playhead moved to these events (one per camera at most): each camera's cell shows its own, the
        others none. an event with a clip shows the frame of the playhead's second, any other the snapshot, a picture
        not loaded yet comes from the hub"""
        by_camera = {event["camera_id"]: event for event in events}
        at = self._timeline.position() if self._timeline is not None else None
        held = self._held_clip_frame(by_camera, at)
        jumped = self._timeline.current() if self._timeline is not None else None
        for cell in self._cells:
            event = by_camera.get(cell.camera_id())
            image = self._images.get(event["id"]) if event else None
            shown_at = None
            if event is not None and event.get("frames") and at is not None:
                on_detection = jumped is not None and jumped["id"] == event["id"] and \
                    isinstance(event.get("detected_at"), (int, float))      # #302 jumped to: the frame its boxes are on
                frame, frame_at = self._clip_frame(event, float(event["detected_at"]) if on_detection else at, on_detection)
                same = cell.event() is not None and cell.event()["id"] == event["id"]
                image = frame or (cell.picture() if same else None) or image     # until the frame is here: what showed
                shown_at = frame_at if frame else None
                if held is not None and cell.camera_id() == self._timeline_single and event["id"] == held[0]:
                    image, shown_at = held[1]   # #302 stepped or played with the clip controls: its frame stays
            snapshot = self._images.get(event["id"]) if event else None
            times = [f["at"] for f in (self._clips.frames(event["id"]) or [])] if event is not None else []
            stepped = held is not None and event is not None and cell.camera_id() == self._timeline_single and event["id"] == held[0]
            if not stepped and CameraEventCell.detection_snapshot_at(event, times, at):
                image, shown_at = snapshot, None     # #302 detected after the clip's cap: the snapshot, boxes full
            if cell.event() is not event or cell.picture() is not image or snapshot is not cell.snapshot() or \
                    shown_at != cell.shown_at() or times != cell.frame_times():
                cell.show(event, image, snapshot, shown_at, times)   # #302 shown_at tells whether the boxes are on their frame
            if event is not None and event.get("has_image") and event["id"] not in self._images:
                self.page.run_task(self._load_image, cell, event)
        if self._timeline_single is not None:
            self._refresh_timeline_details()

    def _held_clip_frame(self, by_camera: dict, at: float | None) -> tuple[int, tuple[bytes, float | None]] | None:
        """#302 (event id, (picture, taken at)) of the frame the clip controls under the camera on its own stepped or played to, while
        the playhead stays where it was: the timeline refreshes every few seconds and would show the playhead's frame
        again. the playhead moved: the clip follows it again. None: the playhead's frame"""
        dialog = self._timeline_dialog
        if dialog is None or at is None:
            return None
        moved = self._clip_playhead is not None and at != self._clip_playhead
        self._clip_playhead = at
        dialog.follow_playhead(at, moved)
        image = dialog.shown_frame()
        event = by_camera.get(self._timeline_single)
        if image is None or event is None or event["id"] != dialog.event()["id"]:
            return None
        index = dialog.frame_index()
        frames = dialog.clip_frames()
        return event["id"], (image, frames[index]["at"] if 0 <= index < len(frames) else None)

    def _clip_frame(self, event: dict, at: float, nearest: bool = False) -> tuple[bytes | None, float | None]:
        """(picture, taken at) of the event's clip at at, (None, None) while it is not here (it and the next one are
        fetched then). nearest: the frame nearest to at, not the latest at or before it (#302 the detection's frame)"""
        frames = self._clips.frames(event["id"])
        if self._clips.claim_frames(event["id"], event.get("frames")):
            self.page.run_task(self._load_clip, event["id"])          # not here yet, or the clip grew (a long event)
        if frames is None:
            return None, None
        index = self._clips.index_at(frames, at)
        if nearest and frames:
            index = min(range(len(frames)), key=lambda i: abs(frames[i]["at"] - at))
        for frame in frames[max(index, 0):index + 2]:       # the frame of this second and the one of the next
            if self._clips.claim_image(frame["id"]):
                self.page.run_task(self._load_clip, event["id"], frame["id"])
        if index < 0:
            return None, None
        return self._clips.image(frames[index]["id"]), frames[index]["at"]

    async def _load_clip(self, event_id: int, frame_id: int | None = None):
        """a frame list or a frame fetched: the cells show what is at the playhead now (not what it was at the fetch)"""
        if frame_id is None:
            loaded = await self._clips.fetch_frames(event_id)
        else:
            loaded = await self._clips.fetch_image(event_id, frame_id)
        if loaded and not self._closed and self._timeline is not None and self._mode in (self.TIMELINE, self.LIST):
            self._show_events(self._timeline.active_events())

    async def _load_image(self, cell: CameraEventCell, event: dict):
        image = await asyncio.to_thread(Hub.get_camera_event_image, event["id"])
        if image is None or self._closed:
            return
        self._images[event["id"]] = image
        while len(self._images) > self.IMAGE_CACHE:
            self._images.popitem(last=False)
        if cell.event() is not None and cell.event()["id"] == event["id"]:
            if event.get("frames") and self._timeline is not None:
                self._show_events(self._timeline.active_events())     # a clip's frame stays over its snapshot
            else:
                cell.show(cell.event(), image, image)

    def timeline_camera(self) -> int | None:
        """the camera shown on its own in the timeline, None while the timeline's grid shows"""
        return self._timeline_single if self._mode == self.TIMELINE else None

    def _timeline_cell(self) -> CameraEventCell | None:
        return next((cell for cell in self._cells if cell.camera_id() == self._timeline_single), None)

    def _layout_timeline(self):
        """the timeline above all cameras in a grid, or above the one camera shown on its own"""
        for cell in self._cells:
            cell.set_zoomable(False)
        cell = self._timeline_cell()
        if cell is None:
            self._timeline_single = None
            self._body.content = ft.Column([self._timeline, self._timeline_grid()], expand=True, spacing=0)
        else:
            cell.set_zoomable(True)
            cell.expand = True
            bar = ft.Row([ft.IconButton(ft.Icons.ARROW_BACK, tooltip=t("cameras.all_cameras"),
                                        on_click=lambda e: self._show_timeline_grid()),
                          ft.Text(cell.camera_name(), size=18)])
            rows = [self._timeline, bar, cell]
            if self._timeline_dialog is not None:
                rows.append(self._timeline_dialog.content.controls[1])      # the clip controls
            if self._timeline_details is not None:
                rows.append(self._timeline_details)
            self._body.content = ft.Column(rows, expand=True, spacing=0)
        self._update()

    def _timeline_grid(self) -> ft.Control:
        """#312 the timeline's cells: the plain grid while none or all of them are priority cameras, otherwise the
        layout with the priority cameras bigger"""
        self._refresh_priority_menu()
        if CameraPriorityLayout.plan([cell.camera_id() for cell in self._cells], self._priority, 0)["uniform"]:
            self._timeline_layout = None
            grid = CameraGrid(aspect_ratio=self.TIMELINE_CELL_RATIO)
            grid.show(self._cells)
            return grid
        if self._timeline_layout is None:
            self._timeline_layout = CameraPriorityLayout(aspect_ratio=self.TIMELINE_CELL_RATIO)
        self._timeline_layout.show([(cell.camera_id(), cell) for cell in self._cells], self._priority)
        return self._timeline_layout

    def _refresh_timeline_details(self):
        """what the camera on its own shows of its event under it: the details the event dialog had (and its clip
        controls, when the event has a clip). built anew when the playhead moved to another event"""
        cell = self._timeline_cell()
        if cell is None:
            return
        event = cell.event()
        shown = self._timeline_details_event
        same = event is not None and shown is not None and event["id"] == shown["id"] and \
            event.get("faces") == shown.get("faces") and event.get("transcript") == shown.get("transcript")  # #301 the transcript came
        if event is shown or (same and event.get("frames") == shown.get("frames") and event.get("audio_at") == shown.get("audio_at")):
            return
        self._timeline_details_event = event
        if same and self._timeline_dialog is not None:
            self.page.run_task(self._timeline_dialog.grow_clip, event)     # a long event's clip grew: its controls go on
            return
        self._drop_timeline_dialog()
        self._timeline_details = None
        if event is not None:
            dialog = CameraEventDialog(cell.camera_name(), event, cell.picture(), on_name=self._name_face if self._change else None, clip=Hub)
            if event.get("frames"):
                self._timeline_dialog = dialog
                dialog._show_picture = lambda image, cell=cell, dialog=dialog: cell.show_clip_frame(
                    image, dialog.shown_frame_time())
                dialog._refresh = self._update          # not shown as a dialog: the page draws its clip controls
                dialog.open = True                      # its clip plays while it is shown here
                if self._timeline is not None:          # #302 stepping starts from the playhead's frame
                    dialog.follow_playhead(self._timeline.position(), False)
                    self._clip_playhead = self._timeline.position()
                self.page.run_task(dialog.load_clip)
            self._timeline_details = dialog.content.controls[-1]
        if self._timeline_single is not None and self._body.content is not None:
            self._layout_timeline()

    def _drop_timeline_dialog(self):
        """#301 the clip controls of the camera on its own go: a clip they play stops, its sound with it"""
        if self._timeline_dialog is not None:
            self._timeline_dialog.stop_playing()
        self._timeline_dialog = None

    async def _open_list_event(self, event: dict):
        """#293 a click on an event in the list: the event dialog, its snapshot (from the cache or the hub), its clip
        and its faces, which can be named or changed there"""
        image = self._images.get(event["id"])
        if image is None and event.get("has_image"):
            image = await asyncio.to_thread(Hub.get_camera_event_image, event["id"])
            if image is not None:
                self._images[event["id"]] = image
        if self._closed:
            return
        name = next((c.get("name", "") for c in self._cameras if c["id"] == event["camera_id"]), "")
        self.page.show_dialog(CameraEventDialog(name, event, image, on_name=self._name_face if self._change else None,
                                                clip=Hub))

    def _focus_timeline_camera(self, cell: CameraEventCell):
        """a click on a camera in the timeline's grid: only this camera, large, with what its event knows under it"""
        self._timeline_single = cell.camera_id()
        self._timeline_details_event = None
        self._refresh_timeline_details()
        self._layout_timeline()

    def _show_timeline_grid(self):
        self._timeline_single = None
        self._drop_timeline_dialog()
        self._timeline_details = None
        self._layout_timeline()
        if self._timeline is not None:
            self._show_events(self._timeline.active_events())

    async def _name_face(self, event: dict, face: dict):
        """asks who the event's face is and their group (#273 one of the groups, none, or a new one: its name, what its
        people's events keep and its colour; without groups yet the new one's fields show at once): the hub knows them
        from then on, their next events say their name and are kept as their group asks. #308 the name is an editable
        dropdown of the people known already (one picked, or a new name typed), a face named already ("Change") starts
        with its name and can be made unknown again ("Not this person")"""
        groups, people = await asyncio.gather(asyncio.to_thread(Hub.get_camera_face_groups),
                                              asyncio.to_thread(Hub.get_camera_faces))
        groups, people = groups or [], people or []
        known = {person["name"]: person for person in people}
        name = ft.Dropdown(label=t("cameras.name"), editable=True, enable_filter=True, autofocus=True, text=face.get("name") or "",
                           options=[ft.DropdownOption(key=person["name"], text=person["name"])
                                    for person in sorted(people, key=lambda p: p["name"].lower())])
        new_group = CameraGroupFields(visible=not groups)
        group = ft.Dropdown(label=t("cameras.group"), value=self.NO_GROUP if groups else self.NEW_GROUP, visible=bool(groups),
                            options=[ft.DropdownOption(key=self.NO_GROUP, text=t("cameras.no_group"))] +
                                    [ft.DropdownOption(key=str(g["id"]), text=g["name"]) for g in groups] +
                                    [ft.DropdownOption(key=self.NEW_GROUP, text=t("cameras.new_group_ellipsis"))])
        if face.get("name") and groups:              # its group as it is, so saving it again leaves it
            group.value = str(face.get("group_id") or self.NO_GROUP)

        def group_selected(e):
            new_group.visible = group.value == self.NEW_GROUP
            self.page.update()
        group.on_select = group_selected

        def name_changed(e):
            """a known person picked or typed: their group, so it stays theirs unless changed"""
            person = known.get(self._typed_name(name))
            if person is not None and groups:
                group.value = str(person.get("group_id") or self.NO_GROUP)
                new_group.visible = False
                self.page.update()
        name.on_select = name.on_text_change = name_changed

        async def reload_timeline():
            if self._timeline is not None:
                await self._timeline.load(show_latest=False)

        async def save(e):
            dialog.open = False
            self.page.update()
            typed = self._typed_name(name)
            if typed:
                if group.value == self.NEW_GROUP:
                    chosen = {"group": new_group.values()} if new_group.values()["name"] else {}
                else:
                    chosen = {"group_id": int(group.value)} if group.value != self.NO_GROUP else {}
                named = await asyncio.to_thread(Hub.add_camera_face, typed, face["id"], **chosen)
                if named:
                    self._show_info(f"{named['name']} is known now")
                else:
                    self._show_error("the hub refused it")
                if named:
                    await reload_timeline()

        async def unknown(e):
            dialog.open = False
            self.page.update()
            if await asyncio.to_thread(Hub.clear_camera_event_face, face["id"]):
                self._show_info("unknown person now")
                await reload_timeline()
            else:
                self._show_error("the hub refused it")

        def cancel(e):
            dialog.open = False
            self.page.update()

        actions = [ft.TextButton(t("common.cancel"), on_click=cancel), ft.Button(t("common.save"), on_click=save)]
        if face.get("name"):
            actions.insert(0, ft.TextButton(t("cameras.not_this_person"), icon=ft.Icons.PERSON_OFF, on_click=unknown,
                                            tooltip=t("cameras.nobody_known")))
        dialog = AppDialog(fit_width=False, modal=False, title=ft.Text(t("cameras.who_is_this")),
                                content=ft.Column([name, group, new_group], tight=True, width=420),
                                actions=actions, actions_alignment=ft.MainAxisAlignment.END)
        self.page.show_dialog(dialog)

    @staticmethod
    def _typed_name(name: ft.Dropdown) -> str:
        """#308 the name in the editable name dropdown: what was typed or picked (its text), else the picked option"""
        return (name.text if name.text is not None else name.value or "").strip()[:100]

    async def _confirm_delete(self, event: dict):
        """#273 asks before an event is deleted (the app's way: Cancel, a red Delete), deletes it on Delete"""
        async def delete(e):
            dialog.open = False
            self.page.update()
            await self.delete_event(event)

        def cancel(e):
            dialog.open = False
            self.page.update()

        when = CameraEventDialog.time_text(event["started_at"])
        dialog = AppDialog(fit_width=False, modal=False, title=ft.Text(t("cameras.delete_event")),
                                content=ft.Text(t("cameras.delete_event_confirm", kind=event.get("message") or "event", camera=when)),
                                actions=[ft.TextButton(t("common.cancel"), on_click=cancel),
                                         ft.TextButton(t("common.delete"), on_click=delete, style=ft.ButtonStyle(color=ft.Colors.RED_400))],
                                actions_alignment=ft.MainAxisAlignment.END)
        self.page.show_dialog(dialog)

    async def delete_event(self, event: dict) -> bool:
        """#273 the hub deletes the event (its snapshot and clip too), the timeline drops it and shows what is at its
        playhead anew. False if the hub refused it"""
        if not await asyncio.to_thread(Hub.delete_camera_event, event["id"]):
            self._show_error("the hub refused it")
            return False
        self._images.pop(event["id"], None)
        if self._timeline is not None:
            self._timeline.remove_event(event["id"])
        self._show_info("event deleted")
        return True

    async def _mode_changed(self, e):
        selected = list(e.control.selected or [self._mode])
        if selected[0] != self._mode:
            self._info.value = ""       # what the other mode said (this camera takes no audio) does not belong here
            if selected[0] == self.TIMELINE:
                self.show_timeline()
            elif selected[0] == self.LIST:
                self.show_list()
            elif selected[0] == self.MAP:
                self.show_map()
            else:
                self.show_live()

    def _show_single(self, camera: dict):
        self._single = camera
        enabled = bool(camera.get("enabled", True))
        self._single_tile = self._tile(camera, "main", None)
        self._talk = TalkButton(camera["id"], self._single_tile, self._show_info, on_error=self._show_error) if enabled else None
        self._show_mute()
        self._show_zoom(None)
        controls = [ft.IconButton(ft.Icons.ARROW_BACK, tooltip=t("cameras.all_cameras"), on_click=lambda e: self._back_to_grid()),
                    ft.Text(camera.get("name", ""), size=18), ft.Container(expand=True)]
        if enabled:
            controls += [self._zoom_wide, self._zoom_slider, self._zoom_tele, self._mute, self._talk]
        if self._change:
            controls.append(ft.IconButton(ft.Icons.EDIT, tooltip=t("cameras.name_and_login"), on_click=lambda e: self._edit(camera)))
        bar = ft.Row(controls)
        self._single_tile.expand = True
        self._single_content = ft.Column([bar, self._zoomable(self._single_tile)], expand=True)
        self._show_live_boxes_state()
        self._body.content = self._single_content
        self._update()
        try:
            page = self.page
        except RuntimeError:
            page = None
        if enabled and page is not None:
            page.run_task(self._load_zoom, camera["id"])

    def zoom_slider(self) -> ft.Slider:
        """#309 the zoom slider of the camera on its own (visible only when it has an optical zoom)"""
        return self._zoom_slider

    async def _load_zoom(self, camera_id: int):
        """#309 asks the hub whether the camera on its own has an optical zoom and where it is, and shows the zoom
        slider if it has"""
        zoom = await asyncio.to_thread(Hub.get_camera_zoom, camera_id)
        if self._single is not None and self._single.get("id") == camera_id:
            self._show_zoom(zoom if zoom and zoom.get("supported") else None)

    def _show_zoom(self, zoom: dict | None):
        """the slider with the zoom's position (wide, 0.0, if it is not known), or hidden for None"""
        visible = zoom is not None
        self._zoom_slider.visible = self._zoom_wide.visible = self._zoom_tele.visible = visible
        if visible:
            position = zoom.get("position")
            self._zoom_slider.value = 0.0 if position is None else min(1.0, max(0.0, float(position)))
        self._update()

    async def _zoom_changed(self, e):
        """#309 the slider was released: the optical zoom moves to its position (0.0 wide to 1.0 tele). the slider is
        disabled until the camera is there, then shows where the zoom is"""
        if self._single is None:
            return
        camera_id = self._single["id"]
        position = min(1.0, max(0.0, float(self._zoom_slider.value)))
        self._zoom_slider.disabled = True
        self._update()
        zoom = await asyncio.to_thread(lambda: Hub.set_camera_zoom(camera_id, position=position))
        self._zoom_slider.disabled = False
        if self._single is None or self._single.get("id") != camera_id:
            return
        if zoom is None:
            self._show_error("the zoom could not be changed")
        elif not zoom.get("supported"):
            self._show_zoom(None)
        elif zoom.get("position") is not None:
            self._zoom_slider.value = min(1.0, max(0.0, float(zoom["position"])))
        self._update()

    @staticmethod
    def _zoomable(tile: CameraTile) -> ft.InteractiveViewer:
        """the camera on its own can be zoomed (pinch, trackpad scroll) and panned, like a full screen image
        (ImageOverlay). its bar stays outside, so back, listen and talk are always there and tappable"""
        return ft.InteractiveViewer(tile, expand=True, min_scale=1.0, max_scale=5.0, pan_enabled=True,
                                    scale_enabled=True, trackpad_scroll_causes_scale=True,
                                    clip_behavior=ft.ClipBehavior.HARD_EDGE)

    def _show_mute(self):
        muted = self._single_tile is None or self._single_tile.is_muted()
        self._mute.icon = ft.Icons.VOLUME_OFF if muted else ft.Icons.VOLUME_UP
        self._mute.tooltip = "Listen" if muted else "Mute"

    async def _mute_clicked(self, e):
        if self._single_tile is not None:
            self._single_tile.toggle_mute()
        self._show_mute()
        self._update()

    def _edit(self, camera: dict):
        camera_id = camera["id"]

        async def save(changes):
            await self._changed(lambda: self._save_camera(camera_id, changes), "saved")

        async def delete():
            if await asyncio.to_thread(Hub.delete_camera, camera_id):
                await self.reload()
            else:
                self._show_error("delete failed")

        async def flip(flipped):
            """the upside down flip, kept as soon as its switch changes"""
            saved = await asyncio.to_thread(Hub.update_camera_settings, camera_id, flip_upside_down=flipped)
            if saved:
                camera.setdefault("settings", {})["flip_upside_down"] = flipped
            return bool(saved)

        async def read_flip():
            """whether the camera turns its picture by 180 degrees itself, as the camera says"""
            flip = await asyncio.to_thread(Hub.get_camera_flip, camera_id)
            if not flip or not flip.get("supported") or flip.get("flipped") is None:
                return None
            camera.setdefault("settings", {})["flip_upside_down"] = bool(flip["flipped"])
            return bool(flip["flipped"])

        self.page.show_dialog(CameraDialog(camera, save, on_delete=delete, snapshot=lambda: Hub.get_camera_snapshot(camera_id),
                                           on_flip=flip, read_flip=read_flip))

    @staticmethod
    def _save_camera(camera_id: int, changes: dict) -> dict | None:
        """saves the name and login (and the feed interruption settings, if they changed). a new login looks the streams up on the hub already, otherwise they are looked up
        here (what the dialog's "Find streams" did), so one Save does both"""
        settings = changes.pop("settings", None)
        camera = Hub.update_camera(camera_id, **changes)
        if camera and camera.get("enabled", True) and "username" not in changes and "password" not in changes:
            camera = Hub.resolve_camera(camera_id) or camera
        if camera and settings:
            camera = Hub.update_camera_settings(camera_id, **settings) or camera
        return camera

    async def _changed(self, request, done: str):
        self._show_info("working ...")
        camera = await asyncio.to_thread(request)
        await self.reload(keep_view=True)      # a late save does not reopen the camera the user went back from
        if camera:
            self._show_info(f"{done}: {camera.get('status', '')}")
        else:
            self._show_error("the hub refused it")

    def _export_settings_clicked(self, e):
        """the surveillance settings and known people as a .tar.gz file, after the warning about the cameras'
        passwords and the faces"""
        if self._change:
            self.page.show_dialog(CameraSettingsExportDialog(self._export_settings))

    async def _export_settings(self):
        data = await asyncio.to_thread(Hub.export_camera_settings)
        if data is None:
            self._show_error("the settings could not be exported")
            return
        text = data     # #329 the .tar.gz bytes
        name = f"surveillance_settings_{datetime.now().strftime('%Y-%m-%d')}.tar.gz"
        try:
            if self._settings_picker is None:
                self._settings_picker = ft.FilePicker()
            path = await self._settings_picker.save_file(dialog_title="Export settings", file_name=name,
                                                         file_type=ft.FilePickerFileType.CUSTOM,
                                                         allowed_extensions=["gz"], src_bytes=text)
            if path and not getattr(self.page, "web", False) and not Path(path).is_file():
                await asyncio.to_thread(Path(path).write_bytes, text)      # a desktop that only chose the path
        except Exception as ex:
            self._show_error(f"the settings could not be saved: {ex}")
            return
        if path or getattr(self.page, "web", False):
            self._show_info("settings exported")

    async def _import_settings_clicked(self, e):
        """a surveillance settings file (.tar.gz, or an older json), then what is in it and Import"""
        if not self._change:
            return
        if self._settings_picker is None:
            self._settings_picker = ft.FilePicker()
        files = await self._settings_picker.pick_files(dialog_title="Import settings", file_type=ft.FilePickerFileType.CUSTOM,
                                                      allowed_extensions=["gz", "json"], with_data=True)
        if not files:
            return
        picked = files[0]
        try:
            raw = picked.bytes if getattr(picked, "bytes", None) else (
                await asyncio.to_thread(Path(picked.path).read_bytes) if picked.path else b"")
        except OSError:
            raw = b""
        data, raw = CameraSettingsImportDialog.read(raw)
        problem = CameraSettingsImportDialog.problem(data)
        if problem is not None:
            self._show_error(problem)
            return
        self.page.show_dialog(CameraSettingsImportDialog(data, picked.name,
                                                         on_import=lambda _data, raw=raw: self._import_settings(raw)))

    async def _import_settings(self, data):
        result, why = await asyncio.to_thread(Hub.import_camera_settings, data)
        if result is None:
            self._show_error(f"the settings were not imported: {why}")
            return
        if self._map is not None:
            await self._map.load()
        await self.reload()
        await self._alarms_changed()
        summary = CameraSettingsImportDialog.summary({'cameras': [None] * result.get('cameras', 0),
                                                     'people_groups': [None] * result.get('people_groups', 0),
                                                     'alarm_rules': [None] * result.get('alarm_rules', 0)})
        if "people_added" in result:     # #329
            summary += f", {result['people_added']} known people added"
        self._show_info(f"settings imported: {summary}")

    def _people_clicked(self, e):
        """#273 the known people and their groups"""
        self.page.show_dialog(CameraPeopleDialog(Hub, on_changed=self._people_changed, read_only=not self._change))

    def open_camera_by_id(self, camera_id: int) -> bool:
        """#310 switches to single-camera view for the triggering camera (auto_switch_camera)"""
        target = next((c for c in self._cameras if c.get("id") == camera_id), None)
        if target is None:
            return False
        self._mode = self.LIVE
        if self._modes is not None:
            self._modes.selected = [self.LIVE]
        self._show_single(target)
        return True

    def safe_button(self) -> ft.OutlinedButton | None:
        return self._safe_button

    def situation_menu(self) -> ft.PopupMenuButton | None:
        return self._situation_menu

    async def _load_alarm_toolbar(self) -> None:
        get_sit = getattr(Hub, "get_camera_alarm_situations", None)
        get_stat = getattr(Hub, "get_camera_alarm_status", None)
        if get_sit is None or get_stat is None:
            return
        data = await asyncio.to_thread(get_sit)
        status = await asyncio.to_thread(get_stat)
        if isinstance(data, dict):
            self._situations = list(data.get("situations") or [])
            self._active_situation_id = data.get("active_id")
            self._refresh_situation_menu()
        if isinstance(status, dict):
            self._snoozed_until = float(status.get("snoozed_until") or 0.0)
            self._refresh_safe_button()

    def _refresh_situation_menu(self) -> None:
        if self._situation_menu is None:
            return
        active = next((s for s in self._situations if s.get("id") == self._active_situation_id), None)
        if active is None and self._situations:
            active = self._situations[0]
        self._situation_label.value = active["name"] if active else "Situation"
        self._situation_menu.items = [
            ft.PopupMenuItem(
                content=f"✓ {s['name']}" if s.get("id") == self._active_situation_id else s["name"],
                on_click=lambda e, sid=s["id"]: self.page.run_task(self._activate_situation, sid) if self.page else None,
            )
            for s in self._situations
        ]
        self._situation_menu.visible = bool(self._situations)
        self._update()

    async def _activate_situation(self, situation_id: int) -> None:
        res = await asyncio.to_thread(Hub.activate_camera_alarm_situation, situation_id)
        if isinstance(res, dict):
            self._active_situation_id = res.get("id")
            self._refresh_situation_menu()
            self._show_info(f"Alarm situation: {res.get('name', '')}")

    def _refresh_safe_button(self) -> None:
        if self._safe_button is None:
            return
        import time as _time
        snoozed = max(self._snoozed_until, CameraAlarmController.snoozed_until()) > _time.time()
        if snoozed:
            self._safe_button.text = t("cameras.snoozed_resume")
            self._safe_button.icon = ft.Icons.NOTIFICATIONS_OFF_OUTLINED
        else:
            self._safe_button.text = t("cameras.we_are_safe_short")
            self._safe_button.icon = ft.Icons.CHECK_CIRCLE_OUTLINE
        self._update()

    def _on_alarm_state_changed(self) -> None:
        self._snoozed_until = max(self._snoozed_until, CameraAlarmController.snoozed_until())
        self._refresh_safe_button()

    def _safe_clicked(self, e) -> None:
        import time as _time
        snoozed = max(self._snoozed_until, CameraAlarmController.snoozed_until()) > _time.time()
        if snoozed:
            if self.page is not None:
                self.page.run_task(self._clear_snooze)
        else:
            CameraAlarmController.mark_safe()
            self._show_info("Marked safe — alarms snoozed")

    async def _clear_snooze(self) -> None:
        await asyncio.to_thread(Hub.clear_camera_alarm_snooze)
        self._snoozed_until = 0.0
        CameraAlarmController.handle_cleared({"snoozed_until": 0.0})
        self._refresh_safe_button()
        self._show_info("Alarms resumed")

    def _alarms_clicked(self, e):
        """#287 the categories of the events and their alarms"""
        self.page.show_dialog(CameraCategoriesDialog(Hub, on_changed=self._alarms_changed, read_only=not self._change))

    async def _alarms_changed(self):
        """#294 a category or an alarm rule changed: the timeline's colours anew"""
        if self._timeline is not None and self._mode in (self.TIMELINE, self.LIST):
            await self._load_alarm_rules()

    async def _load_alarm_rules(self) -> None:
        """#294 the priority-ordered alarm rules of the Alarms dialog, for the timeline's and the list's colours"""
        rules = await asyncio.to_thread(Hub.get_camera_alarm_rules)
        if rules is not None and self._timeline is not None:
            self._timeline.set_alarm_rules(rules.get("rules"))

    async def _people_changed(self):
        """a group or a person changed: the timeline's names and colours anew"""
        if self._timeline is not None and self._mode in (self.TIMELINE, self.LIST):
            await self._timeline.load(show_latest=False)

    async def _scan_clicked(self, e):
        if self._scan_item is not None:
            self._scan_item.disabled = True
        self._show_info("scanning the network ...")
        cameras = await asyncio.to_thread(Hub.scan_cameras)
        if self._scan_item is not None:
            self._scan_item.disabled = False
        if cameras is None:
            self._show_error("the scan failed")
            return
        await self.reload()
        self._show_info("1 camera" if len(cameras) == 1 else f"{len(cameras)} cameras")

    async def _reload_clicked(self, e):
        await self.reload()

    async def _logout_clicked(self, e):
        await self._on_logout()

    def _settings_clicked(self, e):
        self._on_settings()
