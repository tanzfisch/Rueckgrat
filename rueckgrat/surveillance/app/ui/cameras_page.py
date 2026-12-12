import asyncio

import flet as ft

from app.common.camera.ui.camera_grid import CameraGrid
from app.common.camera.camera_stream import CameraStream
from app.common.camera.ui.camera_tile import CameraTile
from app.utils.hub import Hub
from .camera_dialog import CameraDialog


class CamerasPage(ft.Container):
    """#273 the user's cameras through the hub: all of them (sub streams) in a grid, one (main stream) on its own.
    a remote control and view only: scanning, streams and logins happen on the hub and its camera relay"""

    def __init__(self, on_logout, **kwargs):
        self._on_logout = on_logout
        self._cameras: list[dict] = []
        self._single: dict | None = None
        self._single_tile: CameraTile | None = None
        self._mute = ft.IconButton(ft.Icons.VOLUME_OFF, tooltip="Listen", on_click=self._mute_clicked)
        self._info = ft.Text("")
        self._scan = ft.Button("Scan", icon=ft.Icons.RADAR, on_click=self._scan_clicked)
        self._grid = CameraGrid()
        self._body = ft.Container(self._grid, expand=True)
        bar = ft.Row([self._scan, ft.IconButton(ft.Icons.REFRESH, tooltip="Reload", on_click=self._reload_clicked),
                      self._info, ft.Container(expand=True),
                      ft.IconButton(ft.Icons.LOGOUT, tooltip="Log out", on_click=self._logout_clicked)])
        super().__init__(expand=True, padding=8, content=ft.Column([bar, self._body], expand=True), **kwargs)

    def did_mount(self):
        self.page.run_task(self.reload)

    async def reload(self):
        cameras, available = await asyncio.to_thread(Hub.get_cameras)
        if cameras is None:
            self._show_info("the hub did not answer")
            return
        self._cameras = cameras
        self._show_info("" if available else "the camera relay is not available on the hub")
        self._scan.disabled = not available
        self._show_grid()

    def _show_info(self, text: str):
        self._info.value = text
        self.update()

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
        self._grid.show([self._tile(camera, "sub", lambda e, c=camera: self._show_single(c)) for camera in self._cameras])
        if not self._cameras:
            self._show_info(self._info.value or "no cameras yet, scan for them")
        self._body.content = self._grid
        self.update()

    def _show_single(self, camera: dict):
        self._single = camera
        bar = ft.Row([ft.IconButton(ft.Icons.ARROW_BACK, tooltip="All cameras", on_click=lambda e: self._show_grid()),
                      ft.Text(camera.get("name", ""), size=18), ft.Container(expand=True),
                      ft.IconButton(ft.Icons.EDIT, tooltip="Name and login", on_click=lambda e: self._edit(camera))])
        self._single_tile = self._tile(camera, "main", None)
        self._show_mute()
        bar.controls.insert(3, self._mute)
        self._body.content = ft.Column([bar, self._single_tile], expand=True)
        self._body.content.controls[1].expand = True
        self.update()

    def _show_mute(self):
        muted = self._single_tile is None or self._single_tile.is_muted()
        self._mute.icon = ft.Icons.VOLUME_OFF if muted else ft.Icons.VOLUME_UP
        self._mute.tooltip = "Listen" if muted else "Mute"

    async def _mute_clicked(self, e):
        if self._single_tile is not None:
            self._single_tile.toggle_mute()
        self._show_mute()
        self.update()

    def _edit(self, camera: dict):
        camera_id = camera["id"]

        async def save(changes):
            await self._changed(lambda: Hub.update_camera(camera_id, **changes), "saved")

        async def resolve():
            await self._changed(lambda: Hub.resolve_camera(camera_id), "streams looked up")

        async def delete():
            if await asyncio.to_thread(Hub.delete_camera, camera_id):
                await self.reload()
            else:
                self._show_info("delete failed")

        self.page.show_dialog(CameraDialog(camera, save, resolve, delete))

    async def _changed(self, request, done: str):
        self._show_info("working ...")
        camera = await asyncio.to_thread(request)
        await self.reload()
        self._show_info(f"{done}: {camera.get('status', '')}" if camera else "the hub refused it")
        if camera:
            self._show_single(camera)

    async def _scan_clicked(self, e):
        self._scan.disabled = True
        self._show_info("scanning the network ...")
        cameras = await asyncio.to_thread(Hub.scan_cameras)
        self._scan.disabled = False
        if cameras is None:
            self._show_info("the scan failed")
            return
        await self.reload()
        self._show_info(f"{len(cameras)} cameras")

    async def _reload_clicked(self, e):
        await self.reload()

    async def _logout_clicked(self, e):
        await self._on_logout()
