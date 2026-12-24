import asyncio
import math
from pathlib import Path

import flet as ft
from ..common.i18n import t
import flet.canvas as cv

from .app_dialog import AppDialog
from rueckgrat_client.utils.hub import Hub


class CameraMap(ft.Column):
    """#313 surveillance map: an uploaded property/floorplan background image with placed cameras showing their
    location, orientation (compass degrees, 0=up/north) and FOV cone. Managers can upload/replace the image,
    place/drag cameras, adjust orientation/FOV, and remove placements. All surveillance users can view the map
    and click a placed camera to open its single-camera stream."""

    DEFAULT_ANGLE = 0.0
    DEFAULT_FOV = 90.0
    MIN_FOV = 10.0
    MAX_FOV = 180.0
    MIN_RANGE = 0.03            # #313 a camera's range: how far its FOV cone reaches, in shares of the shown image's
    MAX_RANGE = 1.0             # shorter side
    DEFAULT_RANGE_SHARE = 0.16  # the cone of a camera without a range: 16 % of the shorter side, between 42 and 130 px
    DEFAULT_RANGE_MIN_PX = 42.0
    DEFAULT_RANGE_MAX_PX = 130.0
    HIT_RADIUS = 22.0
    IMAGE_EXTENSIONS = ["png", "jpg", "jpeg", "webp"]
    COMPASS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")

    CONE_FILL = "#4D42A5F5"
    CONE_STROKE = "#CC42A5F5"
    SELECTED_CONE_FILL = "#73FFB300"
    SELECTED_CONE_STROKE = "#FFFFB300"
    MARKER_FILL = "#1E88E5"
    SELECTED_MARKER_FILL = "#FFB300"
    MARKER_RING = "#FFFFFF"
    LABEL_BG = "#CC1A1A1A"

    def __init__(self, cameras: list[dict], can_manage: bool = False, on_open_camera=None, on_error=None, on_info=None, **kwargs):
        self._can_manage = bool(can_manage)
        self._on_open_camera = on_open_camera
        self._on_error = on_error
        self._on_info = on_info
        self._editing = False
        self._image_bytes: bytes | None = None
        self._image_size: tuple[int, int] = (0, 0)
        self._canvas_size: tuple[float, float] = (0.0, 0.0)
        self._source_cameras: dict[int, dict] = {c["id"]: dict(c) for c in cameras}
        self._cameras: list[dict] = [self._blank_entry(c) for c in cameras]
        self._selected_id: int | None = None
        self._dragging_id: int | None = None
        self._file_picker: ft.FilePicker | None = None

        self._hint = ft.Text("", size=12, color=ft.Colors.GREY_400)
        self._edit_button = ft.Button(t("common.edit"), icon=ft.Icons.EDIT, on_click=self._toggle_edit) if self._can_manage else None
        self._upload_button = ft.Button(t("camera_map.upload_image"), icon=ft.Icons.UPLOAD_FILE, on_click=self._pick_image) if self._can_manage else None
        self._remove_image_button = ft.IconButton(
            ft.Icons.DELETE_OUTLINE, tooltip=t("camera_map.remove_image"), visible=False, on_click=self._remove_image_clicked
        ) if self._can_manage else None

        toolbar_controls: list[ft.Control] = []
        if self._edit_button is not None:
            toolbar_controls.append(self._edit_button)
        if self._upload_button is not None:
            toolbar_controls.append(self._upload_button)
        if self._remove_image_button is not None:
            toolbar_controls.append(self._remove_image_button)
        toolbar_controls.append(self._hint)
        self._toolbar = ft.Row(toolbar_controls, spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)

        self._bg_image = ft.Image(src=b"", fit=ft.BoxFit.CONTAIN, left=0, top=0, right=0, bottom=0)
        self._canvas = cv.Canvas(shapes=[], expand=True, on_resize=self._canvas_resized)
        self._gesture = ft.GestureDetector(
            content=self._canvas,
            left=0, top=0, right=0, bottom=0,
            on_tap_up=self._map_tapped,
            on_pan_start=self._pan_started,
            on_pan_update=self._pan_updated,
            on_pan_end=self._pan_ended,
        )
        self._map_stack = ft.Stack([self._bg_image, self._gesture], expand=True)

        empty_controls: list[ft.Control] = [
            ft.Icon(ft.Icons.MAP_OUTLINED, size=48, color=ft.Colors.GREY_500),
            ft.Text("No map image uploaded yet" if self._can_manage else "No map image uploaded yet. An admin can upload one.",
                    size=15, color=ft.Colors.GREY_400),
        ]
        if self._can_manage:
            empty_controls.append(ft.Button(t("camera_map.upload_map_image"), icon=ft.Icons.UPLOAD_FILE, on_click=self._pick_image))
        self._empty_view = ft.Container(
            content=ft.Column(empty_controls, horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                              alignment=ft.MainAxisAlignment.CENTER, spacing=12),
            alignment=ft.Alignment(0, 0),
            expand=True,
        )
        self._stage = ft.Container(
            content=self._empty_view,
            expand=True,
            bgcolor=ft.Colors.with_opacity(0.06, ft.Colors.WHITE),
            border_radius=8,
            clip_behavior=ft.ClipBehavior.HARD_EDGE,
        )

        self._angle_text = ft.Text("0° N", size=12, width=54)
        self._angle_slider = ft.Slider(min=0, max=359, divisions=359, value=0, width=180,
                                       on_change=self._angle_changing, on_change_end=self._slider_committed)
        self._fov_text = ft.Text("90°", size=12, width=38)
        self._fov_slider = ft.Slider(min=self.MIN_FOV, max=self.MAX_FOV, divisions=170, value=self.DEFAULT_FOV, width=150,
                                     on_change=self._fov_changing, on_change_end=self._slider_committed)
        self._range_text = ft.Text("16%", size=12, width=38)
        self._range_slider = ft.Slider(min=self.MIN_RANGE, max=self.MAX_RANGE, divisions=97, value=self.DEFAULT_RANGE_SHARE,
                                       width=150, on_change=self._range_changing, on_change_end=self._slider_committed)
        self._unplace_button = ft.TextButton(t("camera_map.remove_from_map"), icon=ft.Icons.LOCATION_OFF, on_click=self._unplace_clicked)
        self._place_hint = ft.Text("", size=12, color=ft.Colors.GREY_400)
        self._camera_chips = ft.Row([], wrap=True, spacing=6, run_spacing=6)
        self._placed_controls = ft.Row([
            ft.Text(t("camera_map.orientation"), size=12), self._angle_slider, self._angle_text,
            ft.Text(t("camera_map.fov"), size=12), self._fov_slider, self._fov_text,
            ft.Text(t("camera_map.range"), size=12), self._range_slider, self._range_text,
            self._unplace_button,
        ], wrap=True, spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER, visible=False)
        self._edit_panel = ft.Container(
            content=ft.Column([self._camera_chips, self._place_hint, self._placed_controls], spacing=8),
            padding=10,
            border_radius=8,
            bgcolor=ft.Colors.with_opacity(0.05, ft.Colors.WHITE),
            visible=False,
        )

        super().__init__([self._toolbar, self._stage, self._edit_panel], expand=True, spacing=8, **kwargs)
        self._sync_ui()

    @staticmethod
    def _blank_entry(camera: dict) -> dict:
        return {"id": camera["id"], "name": camera.get("name", ""), "x": None, "y": None, "angle": None, "fov": None, "range": None}

    @staticmethod
    def compass_label(angle: float) -> str:
        """e.g. '0° N', '135° SE'"""
        deg = round(float(angle)) % 360
        sector = int((deg + 22.5) // 45) % 8
        return f"{deg}° {CameraMap.COMPASS[sector]}"

    @staticmethod
    def image_size(data: bytes) -> tuple[int, int]:
        """(width, height) of a PNG, JPEG or WebP image from its header, (0, 0) otherwise"""
        if not data:
            return 0, 0
        if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24:
            return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
        if data.startswith(b"\xff\xd8"):
            index = 2
            sof = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
            while index + 9 < len(data):
                if data[index] != 0xFF:
                    index += 1
                    continue
                marker = data[index + 1]
                if marker == 0xFF or marker == 0x01 or 0xD0 <= marker <= 0xD8:
                    index += 1 if marker == 0xFF else 2
                    continue
                if marker in sof:
                    return int.from_bytes(data[index + 7:index + 9], "big"), int.from_bytes(data[index + 5:index + 7], "big")
                index += 2 + int.from_bytes(data[index + 2:index + 4], "big")
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 30:
            chunk = data[12:16]
            if chunk == b"VP8 " and len(data) >= 30:
                return int.from_bytes(data[26:28], "little") & 0x3FFF, int.from_bytes(data[28:30], "little") & 0x3FFF
            if chunk == b"VP8L" and len(data) >= 25:
                bits = int.from_bytes(data[21:25], "little")
                return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
            if chunk == b"VP8X" and len(data) >= 30:
                return int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1
        return 0, 0

    def is_editing(self) -> bool:
        return self._editing

    def set_editing(self, editing: bool) -> None:
        self._editing = bool(editing) and self._can_manage
        if self._editing and self._selected_id is None and self._cameras:
            self._selected_id = self._cameras[0]["id"]
        if not self._editing:
            self._dragging_id = None
        self._sync_ui()
        self._redraw()
        self._update()

    def has_image(self) -> bool:
        return bool(self._image_bytes)

    def cameras(self) -> list[dict]:
        return [dict(c) for c in self._cameras]

    def selected_camera_id(self) -> int | None:
        return self._selected_id

    def select_camera(self, camera_id: int | None) -> None:
        self._selected_id = camera_id if any(c["id"] == camera_id for c in self._cameras) else None
        self._sync_ui()
        self._redraw()
        self._update()

    def set_cameras(self, cameras: list[dict]) -> None:
        """updates the known camera list while preserving existing map placements"""
        self._source_cameras = {c["id"]: dict(c) for c in cameras}
        existing = {c["id"]: c for c in self._cameras}
        merged: list[dict] = []
        for cam in cameras:
            prev = existing.get(cam["id"])
            if prev is not None:
                entry = dict(prev)
                entry["name"] = cam.get("name", entry["name"])
                merged.append(entry)
            else:
                merged.append(self._blank_entry(cam))
        self._cameras = merged
        if self._selected_id is not None and not any(c["id"] == self._selected_id for c in self._cameras):
            self._selected_id = None
        self._sync_ui()
        self._redraw()
        self._update()

    def set_canvas_size(self, width: float, height: float) -> None:
        self._canvas_size = (float(width), float(height))
        self._redraw()

    def image_rect(self, width: float, height: float) -> tuple[float, float, float, float]:
        """(left, top, shown_width, shown_height) of the letterboxed background image on a canvas of width x height"""
        img_w, img_h = self._image_size
        if img_w <= 0 or img_h <= 0 or width <= 0 or height <= 0:
            return 0.0, 0.0, float(width), float(height)
        scale = min(width / img_w, height / img_h)
        shown_w, shown_h = img_w * scale, img_h * scale
        return (width - shown_w) / 2.0, (height - shown_h) / 2.0, shown_w, shown_h

    def to_canvas(self, x: float, y: float, width: float | None = None, height: float | None = None) -> tuple[float, float]:
        w = self._canvas_size[0] if width is None else float(width)
        h = self._canvas_size[1] if height is None else float(height)
        left, top, shown_w, shown_h = self.image_rect(w, h)
        return left + float(x) * shown_w, top + float(y) * shown_h

    def to_normalized(self, px: float, py: float, width: float | None = None, height: float | None = None) -> tuple[float, float] | None:
        w = self._canvas_size[0] if width is None else float(width)
        h = self._canvas_size[1] if height is None else float(height)
        left, top, shown_w, shown_h = self.image_rect(w, h)
        if shown_w <= 0 or shown_h <= 0:
            return None
        nx = min(1.0, max(0.0, (float(px) - left) / shown_w))
        ny = min(1.0, max(0.0, (float(py) - top) / shown_h))
        return nx, ny

    def hit_test(self, px: float, py: float) -> int | None:
        """id of the placed camera marker nearest to (px, py) within HIT_RADIUS, or None"""
        if self._canvas_size[0] <= 0 or self._canvas_size[1] <= 0:
            return None
        best_id: int | None = None
        best_dist = self.HIT_RADIUS
        for cam in self._cameras:
            if not self._is_placed(cam):
                continue
            cx, cy = self.to_canvas(cam["x"], cam["y"])
            dist = math.hypot(px - cx, py - cy)
            if dist <= best_dist:
                best_dist = dist
                best_id = cam["id"]
        return best_id

    @staticmethod
    def _is_placed(camera: dict) -> bool:
        return camera.get("x") is not None and camera.get("y") is not None

    def _camera_by_id(self, camera_id: int | None) -> dict | None:
        return next((c for c in self._cameras if c["id"] == camera_id), None)

    def shapes_for(self, width: float, height: float) -> list[cv.Shape]:
        """FOV cones, camera markers, and labels for all placed cameras on a canvas of width x height"""
        if not self.has_image() or width <= 0 or height <= 0:
            return []
        left, top, shown_w, shown_h = self.image_rect(width, height)
        if shown_w <= 0 or shown_h <= 0:
            return []
        shapes: list[cv.Shape] = []
        # Draw cones first so markers and labels stay crisp on top
        for cam in self._cameras:
            if not self._is_placed(cam):
                continue
            selected = self._editing and cam["id"] == self._selected_id
            cx, cy = self.to_canvas(cam["x"], cam["y"], width, height)
            angle = float(cam["angle"] if cam.get("angle") is not None else self.DEFAULT_ANGLE)
            fov = float(cam["fov"] if cam.get("fov") is not None else self.DEFAULT_FOV)
            cone_radius = self.cone_radius(cam, shown_w, shown_h)
            center_rad = math.radians(angle - 90.0)
            half_rad = math.radians(fov / 2.0)
            steps = max(8, int(round(fov / 6.0)))
            elements: list = [cv.Path.MoveTo(cx, cy)]
            for i in range(steps + 1):
                theta = center_rad - half_rad + (2.0 * half_rad * i / steps)
                elements.append(cv.Path.LineTo(cx + math.cos(theta) * cone_radius, cy + math.sin(theta) * cone_radius))
            elements.append(cv.Path.Close())
            fill_color = self.SELECTED_CONE_FILL if selected else self.CONE_FILL
            stroke_color = self.SELECTED_CONE_STROKE if selected else self.CONE_STROKE
            shapes.append(cv.Path(elements=elements, paint=ft.Paint(color=fill_color, style=ft.PaintingStyle.FILL)))
            shapes.append(cv.Path(elements=elements, paint=ft.Paint(color=stroke_color, stroke_width=1.5, style=ft.PaintingStyle.STROKE)))

        for cam in self._cameras:
            if not self._is_placed(cam):
                continue
            selected = self._editing and cam["id"] == self._selected_id
            cx, cy = self.to_canvas(cam["x"], cam["y"], width, height)
            r_outer = 10.5 if selected else 8.5
            r_inner = 8.0 if selected else 6.5
            shapes.append(cv.Circle(cx, cy, r_outer, paint=ft.Paint(color=self.MARKER_RING, style=ft.PaintingStyle.FILL)))
            shapes.append(cv.Circle(cx, cy, r_inner, paint=ft.Paint(
                color=self.SELECTED_MARKER_FILL if selected else self.MARKER_FILL, style=ft.PaintingStyle.FILL
            )))
            label_y = cy + r_outer + 3.0 if cy + r_outer + 20.0 <= top + shown_h else cy - r_outer - 18.0
            shapes.append(cv.Text(
                cx, label_y, f" {cam.get('name', '')} ",
                alignment=ft.Alignment(0, -1),
                style=ft.TextStyle(size=12, weight=ft.FontWeight.W_600, color=ft.Colors.WHITE, bgcolor=self.LABEL_BG),
            ))
        return shapes

    async def load(self) -> None:
        """fetches map metadata and background image from the hub"""
        meta = await asyncio.to_thread(Hub.get_camera_map)
        if meta is None:
            self._notify_error("failed loading camera map")
            return
        self._apply_meta(meta)
        if meta.get("image"):
            data = await asyncio.to_thread(Hub.get_camera_map_image)
            if data:
                self._image_bytes = data
                if self._image_size[0] <= 0 or self._image_size[1] <= 0:
                    self._image_size = self.image_size(data)
            else:
                self._image_bytes = None
        else:
            self._image_bytes = None
        self._sync_ui()
        self._redraw()
        self._update()

    def _apply_meta(self, meta: dict) -> None:
        w, h = int(meta.get("width") or 0), int(meta.get("height") or 0)
        if w > 0 and h > 0:
            self._image_size = (w, h)
        elif not meta.get("image"):
            self._image_size = (0, 0)
        hub_cams = meta.get("cameras")
        if isinstance(hub_cams, list):
            self._cameras = [dict(c) for c in hub_cams]
            for c in hub_cams:
                if c["id"] not in self._source_cameras:
                    self._source_cameras[c["id"]] = dict(c)
        if self._selected_id is not None and not any(c["id"] == self._selected_id for c in self._cameras):
            self._selected_id = None

    async def upload_image_bytes(self, data: bytes) -> bool:
        """uploads raw PNG/JPEG/WebP bytes to the hub as the map background"""
        if not self._can_manage:
            return False
        meta = await asyncio.to_thread(Hub.upload_camera_map_image, data)
        if meta is None:
            self._notify_error("the hub refused the map image")
            return False
        self._image_bytes = data
        self._image_size = (int(meta.get("width") or 0), int(meta.get("height") or 0))
        if self._image_size[0] <= 0 or self._image_size[1] <= 0:
            self._image_size = self.image_size(data)
        self._apply_meta(meta)
        self._sync_ui()
        self._redraw()
        self._update()
        self._notify_info("map image updated")
        return True

    async def remove_image(self) -> bool:
        if not self._can_manage:
            return False
        meta = await asyncio.to_thread(Hub.delete_camera_map_image)
        if meta is None:
            self._notify_error("failed removing map image")
            return False
        self._image_bytes = None
        self._image_size = (0, 0)
        self._apply_meta(meta)
        self._sync_ui()
        self._redraw()
        self._update()
        self._notify_info("map image removed")
        return True

    @classmethod
    def cone_radius(cls, camera: dict, shown_w: float, shown_h: float) -> float:
        """#313 the radius of the camera's FOV cone on the shown image: its range in shares of the image's shorter side,
        without a range the default size (16 % of it, 42 to 130 px)"""
        shorter = min(shown_w, shown_h)
        if camera.get("range") is None:
            return max(cls.DEFAULT_RANGE_MIN_PX, min(cls.DEFAULT_RANGE_MAX_PX, shorter * cls.DEFAULT_RANGE_SHARE))
        return shorter * min(cls.MAX_RANGE, max(cls.MIN_RANGE, float(camera["range"])))

    def shown_range(self, camera: dict) -> float:
        """the camera's range as the Range slider shows it: its own, or the share its default cone has of the shown image"""
        if camera.get("range") is not None:
            return min(self.MAX_RANGE, max(self.MIN_RANGE, float(camera["range"])))
        _, _, shown_w, shown_h = self.image_rect(*self._canvas_size)
        shorter = min(shown_w, shown_h)
        if shorter <= 0:
            return self.DEFAULT_RANGE_SHARE
        return min(self.MAX_RANGE, max(self.MIN_RANGE, self.cone_radius(camera, shown_w, shown_h) / shorter))

    async def place_camera(self, camera_id: int, x: float, y: float, angle: float | None = None, fov: float | None = None,
                           range: float | None = None) -> bool:
        if not self._can_manage:
            return False
        cam = self._camera_by_id(camera_id)
        if cam is None:
            return False
        nx = min(1.0, max(0.0, float(x)))
        ny = min(1.0, max(0.0, float(y)))
        ang = float(self.DEFAULT_ANGLE if angle is None else angle) % 360.0
        fv = min(self.MAX_FOV, max(self.MIN_FOV, float(self.DEFAULT_FOV if fov is None else fov)))
        if range is None:
            range = cam.get("range")        # keeps the camera's range when it is moved or turned
        rg = None if range is None else min(self.MAX_RANGE, max(self.MIN_RANGE, float(range)))
        saved = await asyncio.to_thread(Hub.set_camera_map_position, camera_id, nx, ny, ang, fv, rg)
        if saved is None:
            self._notify_error("failed saving camera position")
            return False
        cam.update(x=saved["x"], y=saved["y"], angle=saved["angle"], fov=saved["fov"], range=saved.get("range", rg))
        self._selected_id = camera_id
        self._sync_ui()
        self._redraw()
        self._update()
        return True

    async def unplace_camera(self, camera_id: int) -> bool:
        if not self._can_manage:
            return False
        cam = self._camera_by_id(camera_id)
        if cam is None:
            return False
        ok = await asyncio.to_thread(Hub.clear_camera_map_position, camera_id)
        if not ok:
            self._notify_error("failed removing camera from map")
            return False
        cam.update(x=None, y=None, angle=None, fov=None, range=None)
        self._sync_ui()
        self._redraw()
        self._update()
        return True

    def _toggle_edit(self, e) -> None:
        self.set_editing(not self._editing)

    async def _pick_image(self, e) -> None:
        if not self._can_manage or self.page is None:
            return
        if self._file_picker is None:
            self._file_picker = ft.FilePicker()
        if getattr(self.page, "web", False):
            files = await self._file_picker.pick_files(
                dialog_title="Select map image", file_type=ft.FilePickerFileType.IMAGE, with_data=True
            )
        else:
            files = await self._file_picker.pick_files(
                dialog_title="Select map image", file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=self.IMAGE_EXTENSIONS,
            )
        if not files:
            return
        picked = files[0]
        data = picked.bytes if getattr(picked, "bytes", None) else (Path(picked.path).read_bytes() if picked.path else b"")
        if data:
            await self.upload_image_bytes(data)

    async def _remove_image_clicked(self, e) -> None:
        """asks before removing the map background image (Cancel, red Remove)"""
        page = getattr(self, "page", None)
        if page is None or not hasattr(page, "show_dialog"):
            await self.remove_image()
            return

        async def confirm(ev):
            dialog.open = False
            try:
                dialog.update()
            except (RuntimeError, AttributeError):
                pass
            await self.remove_image()

        def cancel(ev):
            dialog.open = False
            try:
                dialog.update()
            except (RuntimeError, AttributeError):
                pass

        dialog = AppDialog(
            title=ft.Text(t("camera_map.remove_image")),
            content=ft.Text(t("camera_map.remove_image_confirm"), no_wrap=False),
            actions=[ft.TextButton(t("common.cancel"), on_click=cancel),
                     ft.TextButton(t("common.remove"), on_click=confirm, style=ft.ButtonStyle(color=ft.Colors.RED_400))],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        page.show_dialog(dialog)

    def _canvas_resized(self, e) -> None:
        self.set_canvas_size(e.width, e.height)

    async def _map_tapped(self, e) -> None:
        if not self.has_image():
            return
        pos = getattr(e, "local_position", None)
        px = pos.x if pos is not None else getattr(e, "local_x", 0.0)
        py = pos.y if pos is not None else getattr(e, "local_y", 0.0)
        hit = self.hit_test(px, py)
        if not self._editing:
            if hit is not None and self._on_open_camera is not None:
                source = self._source_cameras.get(hit) or self._camera_by_id(hit)
                if source is not None:
                    self._on_open_camera(source)
            return
        if hit is not None:
            self.select_camera(hit)
            return
        selected = self._camera_by_id(self._selected_id)
        if selected is not None and not self._is_placed(selected):
            norm = self.to_normalized(px, py)
            if norm is not None:
                await self.place_camera(selected["id"], norm[0], norm[1])

    def _pan_started(self, e) -> None:
        if not self._editing or not self.has_image():
            return
        pos = getattr(e, "local_position", None)
        px = pos.x if pos is not None else getattr(e, "local_x", 0.0)
        py = pos.y if pos is not None else getattr(e, "local_y", 0.0)
        hit = self.hit_test(px, py)
        if hit is not None:
            self._dragging_id = hit
            self.select_camera(hit)

    def _pan_updated(self, e) -> None:
        if not self._editing or self._dragging_id is None:
            return
        cam = self._camera_by_id(self._dragging_id)
        if cam is None:
            return
        pos = getattr(e, "local_position", None)
        px = pos.x if pos is not None else getattr(e, "local_x", 0.0)
        py = pos.y if pos is not None else getattr(e, "local_y", 0.0)
        norm = self.to_normalized(px, py)
        if norm is not None:
            cam["x"], cam["y"] = norm
            self._redraw()

    async def _pan_ended(self, e) -> None:
        if not self._editing or self._dragging_id is None:
            return
        cam_id = self._dragging_id
        self._dragging_id = None
        cam = self._camera_by_id(cam_id)
        if cam is not None and self._is_placed(cam):
            await self.place_camera(cam_id, cam["x"], cam["y"], cam.get("angle"), cam.get("fov"), cam.get("range"))

    def _angle_changing(self, e) -> None:
        cam = self._camera_by_id(self._selected_id)
        if cam is None or not self._is_placed(cam):
            return
        cam["angle"] = float(e.control.value) % 360.0
        self._angle_text.value = self.compass_label(cam["angle"])
        self._redraw()
        self._update()

    def _fov_changing(self, e) -> None:
        cam = self._camera_by_id(self._selected_id)
        if cam is None or not self._is_placed(cam):
            return
        cam["fov"] = float(e.control.value)
        self._fov_text.value = f"{round(cam['fov'])}°"
        self._redraw()
        self._update()

    def _range_changing(self, e) -> None:
        cam = self._camera_by_id(self._selected_id)
        if cam is None or not self._is_placed(cam):
            return
        cam["range"] = min(self.MAX_RANGE, max(self.MIN_RANGE, float(e.control.value)))
        self._range_text.value = f"{round(cam['range'] * 100)}%"
        self._redraw()
        self._update()

    async def _slider_committed(self, e) -> None:
        cam = self._camera_by_id(self._selected_id)
        if cam is not None and self._is_placed(cam):
            await self.place_camera(cam["id"], cam["x"], cam["y"], cam.get("angle"), cam.get("fov"), cam.get("range"))

    async def _unplace_clicked(self, e) -> None:
        if self._selected_id is not None:
            await self.unplace_camera(self._selected_id)

    def _chip_clicked(self, camera_id: int) -> None:
        self.select_camera(camera_id)

    def _sync_ui(self) -> None:
        has_img = self.has_image()
        if has_img:
            self._bg_image.src = self._image_bytes
            self._stage.content = self._map_stack
        else:
            self._stage.content = self._empty_view

        if self._edit_button is not None:
            self._edit_button.content = "Done" if self._editing else "Edit"
            self._edit_button.icon = ft.Icons.CHECK if self._editing else ft.Icons.EDIT
            self._edit_button.disabled = not has_img
        if self._upload_button is not None:
            self._upload_button.content = "Change image" if has_img else "Upload image"
        if self._remove_image_button is not None:
            self._remove_image_button.visible = has_img and self._editing

        if not has_img:
            self._hint.value = ""
        elif self._editing:
            self._hint.value = t("camera_map.hint_edit")
        else:
            self._hint.value = "Click a camera to open its stream" if any(self._is_placed(c) for c in self._cameras) else ""

        self._edit_panel.visible = self._can_manage and self._editing and has_img
        if self._edit_panel.visible:
            chips: list[ft.Control] = []
            for cam in self._cameras:
                placed = self._is_placed(cam)
                selected = cam["id"] == self._selected_id
                chips.append(ft.Button(
                    cam.get("name", ""),
                    icon=ft.Icons.LOCATION_ON if placed else ft.Icons.ADD_LOCATION_ALT_OUTLINED,
                    style=ft.ButtonStyle(
                        bgcolor=ft.Colors.AMBER_700 if selected else None,
                        color=ft.Colors.BLACK if selected else None,
                    ),
                    on_click=lambda e, cid=cam["id"]: self._chip_clicked(cid),
                ))
            self._camera_chips.controls = chips
            selected_cam = self._camera_by_id(self._selected_id)
            if selected_cam is None:
                self._place_hint.value = t("camera_map.hint_select")
                self._place_hint.visible = True
                self._placed_controls.visible = False
            elif not self._is_placed(selected_cam):
                self._place_hint.value = t("camera_map.hint_place", name=selected_cam.get('name', 'camera'))
                self._place_hint.visible = True
                self._placed_controls.visible = False
            else:
                angle = float(selected_cam["angle"] if selected_cam.get("angle") is not None else self.DEFAULT_ANGLE) % 360.0
                fov = float(selected_cam["fov"] if selected_cam.get("fov") is not None else self.DEFAULT_FOV)
                self._angle_slider.value = round(angle) % 360
                self._angle_text.value = self.compass_label(angle)
                self._fov_slider.value = min(self.MAX_FOV, max(self.MIN_FOV, round(fov)))
                self._fov_text.value = f"{round(fov)}°"
                shown_range = self.shown_range(selected_cam)
                self._range_slider.value = shown_range
                self._range_text.value = f"{round(shown_range * 100)}%"
                self._place_hint.visible = False
                self._placed_controls.visible = True

    def _redraw(self) -> None:
        self._canvas.shapes = self.shapes_for(*self._canvas_size) if self.has_image() and self._canvas_size[0] > 0 else []
        try:
            if self._canvas.page:
                self._canvas.update()
        except (RuntimeError, AttributeError):
            pass

    def _update(self) -> None:
        try:
            if self.page:
                self.update()
        except (RuntimeError, AttributeError):
            pass

    def _notify_error(self, text: str) -> None:
        if self._on_error is not None:
            self._on_error(text)

    def _notify_info(self, text: str) -> None:
        if self._on_info is not None:
            self._on_info(text)
