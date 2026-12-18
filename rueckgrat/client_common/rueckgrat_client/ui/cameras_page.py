import asyncio
from collections import OrderedDict

import flet as ft

from rueckgrat_client.common.camera.ui.camera_grid import CameraGrid
from rueckgrat_client.common.camera.camera_stream import CameraStream
from rueckgrat_client.common.camera.ui.camera_tile import CameraTile
from rueckgrat_client.utils.hub import Hub
from .camera_dialog import CameraDialog
from .camera_clip_cache import CameraClipCache
from .camera_event_cell import CameraEventCell
from .camera_event_dialog import CameraEventDialog
from .camera_group_fields import CameraGroupFields
from .camera_people_dialog import CameraPeopleDialog
from .camera_categories_dialog import CameraCategoriesDialog
from .camera_timeline import CameraTimeline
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

    LIVE, TIMELINE = "live", "timeline"
    TIMELINE_CELL_RATIO = 1.45          # the camera's 16:9 and its two lines under it
    IMAGE_CACHE = 64                    # event snapshots kept while playing back
    NO_GROUP, NEW_GROUP = "0", "new"    # #273 "Who is this?": no group, a new group

    def __init__(self, on_logout=None, manage: bool = True, on_settings=None, **kwargs):
        """on_logout: async, None: no log out button. manage: Scan and a camera's name and login (CameraDialog).
        on_settings: #286 shows a settings button instead of the log out one (the logout is in the settings' Account)"""
        self._on_logout = on_logout
        self._on_settings = on_settings
        self._manage = manage
        self._change = manage and Hub.surveillance_manage_allowed      # COD-95: may change the surveillance
        self._closed = False
        self._cameras: list[dict] = []
        self._single: dict | None = None
        self._single_tile: CameraTile | None = None
        self._talk: TalkButton | None = None
        self._mute = ft.IconButton(ft.Icons.VOLUME_OFF, tooltip="Listen", on_click=self._mute_clicked)
        # #309 the optical zoom of the camera on its own, a slider from wide to tele, shown only when it has one (ONVIF PTZ zoom)
        self._zoom_slider = ft.Slider(min=0.0, max=1.0, value=0.0, width=180, tooltip="Zoom", visible=False,
                                      on_change_end=self._zoom_changed)
        self._zoom_wide = ft.Icon(ft.Icons.ZOOM_OUT, size=18, visible=False)
        self._zoom_tele = ft.Icon(ft.Icons.ZOOM_IN, size=18, visible=False)
        self._info = ft.Text("")
        self._scan = ft.Button("Scan", icon=ft.Icons.RADAR, on_click=self._scan_clicked) if self._change else None
        # #273 the known people and their groups (CameraPeopleDialog)
        self._people = ft.Button("People", icon=ft.Icons.GROUPS, on_click=self._people_clicked) if manage else None
        # #287 how urgent each kind of event is and which categories notify (CameraCategoriesDialog)
        self._alarms = ft.Button("Alarms", icon=ft.Icons.NOTIFICATIONS_ACTIVE, on_click=self._alarms_clicked) if manage else None
        self._grid = CameraGrid()
        self._body = ft.Container(self._grid, expand=True)
        self._mode = self.LIVE
        self._timeline: CameraTimeline | None = None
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
                                           selected=False, tooltip="Show detection boxes", visible=False,
                                           on_click=lambda e: self.toggle_boxes()) if manage else None
        self._refreshing = False
        self._unmounted = False
        self._modes = ft.SegmentedButton(
            segments=[ft.Segment(self.LIVE, label="Live", icon=ft.Icons.VIDEOCAM),
                      ft.Segment(self.TIMELINE, label="Timeline", icon=ft.Icons.TIMELINE)],
            selected=[self.LIVE], show_selected_icon=False, on_change=self._mode_changed) if manage else None
        # manage=False: the page's own header has the reload button (CameraViewerPage), not a second one here
        # the timeline refreshes itself, so its Reload only shows in Live mode
        self._reload = ft.IconButton(ft.Icons.REFRESH, tooltip="Reload", on_click=self._reload_clicked) if manage else None
        reload = [self._reload] if self._reload is not None else []
        boxes = [self._boxes_button] if self._boxes_button is not None else []
        scan = [self._scan] if self._scan is not None else []      # COD-95: a user who may only look has no Scan (None is no control)
        bar = ft.Row((scan + [self._people, self._alarms] if manage else []) + reload + ([self._modes] if self._modes else []) +
                     boxes + [self._info, ft.Container(expand=True)])
        if on_settings is not None:
            bar.controls.append(ft.IconButton(ft.Icons.SETTINGS, tooltip="Settings", on_click=self._settings_clicked))
        elif on_logout is not None:
            bar.controls.append(ft.IconButton(ft.Icons.LOGOUT, tooltip="Log out", on_click=self._logout_clicked))
        self._bar = bar
        if not manage:
            # chat's cameras tool: the page's header is above, the bar only holds the info text, so while it is empty it
            # takes no room (and no spacing) and the cameras sit right under the header
            bar.visible = bool(self._info.value)
        super().__init__(expand=True, padding=8, content=ft.Column([bar, self._body], expand=True, spacing=10 if manage else 0),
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
        """LIVE or TIMELINE"""
        return self._mode

    def timeline(self) -> CameraTimeline | None:
        """the timeline while it shows"""
        return self._timeline if self._mode == self.TIMELINE else None

    def timeline_cells(self) -> list[CameraEventCell]:
        return list(self._cells) if self._mode == self.TIMELINE else []

    def did_mount(self):
        self._unmounted = False
        if not self._closed:
            self.page.run_task(self.reload)

    def will_unmount(self):
        self._unmounted = True          # the timeline's auto refresh ends

    def close(self):
        """for good (chat leaves its cameras tool): talking stops, the tiles go and with them their players and stills"""
        self._closed = True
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

    async def reload(self):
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
        if self._scan is not None:
            self._scan.disabled = not available
        if self._mode == self.TIMELINE:
            self.show_timeline()
        else:
            self._show_grid()

    def _update(self):
        try:
            self.update()
        except RuntimeError:
            pass    # not on a page (any more)

    def _show_info(self, text: str):
        """transient progress and results in the top bar (connecting to the camera ..., scanning ..., 3 cameras)"""
        self._info.value = text
        if not self._manage:
            self._bar.visible = bool(text)
        self._update()

    def _show_error(self, text: str):
        """an error as a message box (AppDialog.show_error), the top bar's text cleared"""
        self._show_info("")
        AppDialog.show_error(self, text)

    def _tile(self, camera: dict, kind: str, on_click) -> CameraTile:
        kinds = {stream["kind"]: stream for stream in camera.get("streams", [])}
        if kind not in kinds or not CameraStream(kind, "", kinds[kind].get("codec", "")).playable():
            kind = "main"       # no such stream, or one the relay cannot serve as MP4 (MJPEG): the main stream
        url = Hub.camera_stream_url(camera["id"], kind) if kind in kinds else ""
        status = "" if camera.get("status") == "ok" else camera.get("status", "")
        return CameraTile(camera.get("name", ""), url, Hub.auth_headers(), Hub.server_cert or "",
                          snapshot=lambda: Hub.get_camera_snapshot(camera["id"]), on_click=on_click, status=status)

    def _show_grid(self):
        self._single = None
        self._single_tile = None
        self._talk = None       # unmounted with the single view: it stops talking itself
        self._show_zoom(None)
        self._grid.show([self._tile(camera, "sub", lambda e, c=camera: self._show_single(c)) for camera in self._cameras])
        if not self._cameras:
            self._show_info(self._info.value or self._no_cameras_text())
        self._body.content = self._grid
        self._update()

    def _no_cameras_text(self) -> str:
        """the top bar's text while there are no cameras: in the surveillance app by a user who may scan (Scan is there),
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
            self._boxes_button.visible = self._mode == self.TIMELINE

    def boxes_showing(self) -> bool:
        return self._boxes_showing

    def boxes_button(self) -> ft.IconButton | None:
        return self._boxes_button

    def toggle_boxes(self) -> bool:
        """#273 the detection's boxes over the timeline's pictures on or off, the new state returned"""
        self._boxes_showing = not self._boxes_showing
        for cell in self._cells:
            cell.set_boxes_showing(self._boxes_showing)
        if self._boxes_button is not None:
            self._boxes_button.selected = self._boxes_showing
            self._boxes_button.tooltip = "Hide detection boxes" if self._boxes_showing else "Show detection boxes"
        self._update()
        return self._boxes_showing

    def show_timeline(self):
        """all cameras above the timeline (the same range and playhead as the last time), its events loaded anew"""
        self._mode = self.TIMELINE
        if self._modes is not None:
            self._modes.selected = [self.TIMELINE]
        self._show_reload()
        self._single = None
        self._single_tile = None
        self._talk = None
        if self._timeline is None:
            self._timeline = CameraTimeline(Hub.get_camera_events, self._show_events, on_error=self._show_error)
        if self._timeline_single not in {camera["id"] for camera in self._cameras}:
            self._timeline_single = None        # the camera on its own is gone
            self._drop_timeline_dialog()
            self._timeline_details = None
        self._cells = [CameraEventCell(camera, on_name=self._name_face if self._change else None, on_open=self._focus_timeline_camera,
                                       on_delete=self._confirm_delete if self._change else None) for camera in self._cameras]
        for cell in self._cells:
            cell.set_boxes_showing(self._boxes_showing)
        if self._timeline_single is not None and self._timeline is not None:
            self._show_events(self._timeline.active_events())     # the new cells show their events before the details are taken
        self._refresh_timeline_details()
        self._layout_timeline()
        self._update()
        if not self._closed:
            self.page.run_task(self._timeline.load)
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
        return not self._closed and not self._unmounted and self._mode == self.TIMELINE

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
        if loaded and not self._closed and self._timeline is not None and self._mode == self.TIMELINE:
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
            grid = CameraGrid(aspect_ratio=self.TIMELINE_CELL_RATIO)
            grid.show(self._cells)
            self._body.content = ft.Column([self._timeline, grid], expand=True, spacing=0)
        else:
            cell.set_zoomable(True)
            cell.expand = True
            bar = ft.Row([ft.IconButton(ft.Icons.ARROW_BACK, tooltip="All cameras",
                                        on_click=lambda e: self._show_timeline_grid()),
                          ft.Text(cell.camera_name(), size=18)])
            rows = [self._timeline, bar, cell]
            if self._timeline_dialog is not None:
                rows.append(self._timeline_dialog.content.controls[1])      # the clip controls
            if self._timeline_details is not None:
                rows.append(self._timeline_details)
            self._body.content = ft.Column(rows, expand=True, spacing=0)
        self._update()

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
        from then on, their next events say their name and are kept as their group asks"""
        groups = await asyncio.to_thread(Hub.get_camera_face_groups) or []
        name = ft.TextField(label="Name", autofocus=True, max_length=100, counter="")
        new_group = CameraGroupFields(visible=not groups)
        group = ft.Dropdown(label="Group", value=self.NO_GROUP if groups else self.NEW_GROUP, visible=bool(groups),
                            options=[ft.DropdownOption(key=self.NO_GROUP, text="no group")] +
                                    [ft.DropdownOption(key=str(g["id"]), text=g["name"]) for g in groups] +
                                    [ft.DropdownOption(key=self.NEW_GROUP, text="New group…")])

        def group_selected(e):
            new_group.visible = group.value == self.NEW_GROUP
            self.page.update()
        group.on_select = group_selected

        async def save(e):
            dialog.open = False
            self.page.update()
            if name.value and name.value.strip():
                if group.value == self.NEW_GROUP:
                    chosen = {"group": new_group.values()} if new_group.values()["name"] else {}
                else:
                    chosen = {"group_id": int(group.value)} if group.value != self.NO_GROUP else {}
                named = await asyncio.to_thread(Hub.add_camera_face, name.value.strip(), face["id"], **chosen)
                if named:
                    self._show_info(f"{named['name']} is known now")
                else:
                    self._show_error("the hub refused it")
                if named and self._timeline is not None:
                    await self._timeline.load(show_latest=False)

        def cancel(e):
            dialog.open = False
            self.page.update()

        dialog = ft.AlertDialog(modal=False, title=ft.Text("Who is this?"),
                                content=ft.Column([name, group, new_group], tight=True, width=420),
                                actions=[ft.TextButton("Cancel", on_click=cancel), ft.Button("Save", on_click=save)],
                                actions_alignment=ft.MainAxisAlignment.END)
        name.on_submit = save
        self.page.show_dialog(dialog)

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
        dialog = ft.AlertDialog(modal=False, title=ft.Text("Delete event"),
                                content=ft.Text(f"Delete \"{event.get('message') or 'event'}\" of {when}? Its snapshot and clip go too."),
                                actions=[ft.TextButton("Cancel", on_click=cancel),
                                         ft.TextButton("Delete", on_click=delete, style=ft.ButtonStyle(color=ft.Colors.RED_400))],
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
            self.show_timeline() if selected[0] == self.TIMELINE else self.show_live()

    def _show_single(self, camera: dict):
        self._single = camera
        self._single_tile = self._tile(camera, "main", None)
        self._talk = TalkButton(camera["id"], self._single_tile, self._show_info, on_error=self._show_error)
        self._show_mute()
        bar = ft.Row([ft.IconButton(ft.Icons.ARROW_BACK, tooltip="All cameras", on_click=lambda e: self._show_grid()),
                      ft.Text(camera.get("name", ""), size=18), ft.Container(expand=True), self._zoom_wide, self._zoom_slider, self._zoom_tele,
                      self._mute, self._talk])
        if self._change:
            bar.controls.append(ft.IconButton(ft.Icons.EDIT, tooltip="Name and login", on_click=lambda e: self._edit(camera)))
        self._single_tile.expand = True
        self._body.content = ft.Column([bar, self._zoomable(self._single_tile)], expand=True)
        self._update()
        self.page.run_task(self._load_zoom, camera["id"])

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

        self.page.show_dialog(CameraDialog(camera, save, on_delete=delete, snapshot=lambda: Hub.get_camera_snapshot(camera_id)))

    @staticmethod
    def _save_camera(camera_id: int, changes: dict) -> dict | None:
        """saves the name and login (and the feed interruption settings, if they changed). a new login looks the streams up on the hub already, otherwise they are looked up
        here (what the dialog's "Find streams" did), so one Save does both"""
        settings = changes.pop("settings", None)
        camera = Hub.update_camera(camera_id, **changes)
        if camera and "username" not in changes and "password" not in changes:
            camera = Hub.resolve_camera(camera_id) or camera
        if camera and settings:
            camera = Hub.update_camera_settings(camera_id, **settings) or camera
        return camera

    async def _changed(self, request, done: str):
        self._show_info("working ...")
        camera = await asyncio.to_thread(request)
        await self.reload()
        if camera:
            self._show_info(f"{done}: {camera.get('status', '')}")
        else:
            self._show_error("the hub refused it")
        if camera:
            self._show_single(camera)

    def _people_clicked(self, e):
        """#273 the known people and their groups"""
        self.page.show_dialog(CameraPeopleDialog(Hub, on_changed=self._people_changed, read_only=not self._change))

    def _alarms_clicked(self, e):
        """#287 the categories of the events and their alarms"""
        self.page.show_dialog(CameraCategoriesDialog(Hub, read_only=not self._change))

    async def _people_changed(self):
        """a group or a person changed: the timeline's names and colours anew"""
        if self._timeline is not None and self._mode == self.TIMELINE:
            await self._timeline.load(show_latest=False)

    async def _scan_clicked(self, e):
        self._scan.disabled = True
        self._show_info("scanning the network ...")
        cameras = await asyncio.to_thread(Hub.scan_cameras)
        self._scan.disabled = False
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
