import flet as ft
import flet.canvas as cv


class CameraBoxes(cv.Canvas):
    """#273 what the camera detection found, drawn over a camera's still (CameraTile): each box (shares 0..1 of the
    picture: {kind, label, box, score}) as an outline in its kind's colour (COLORS) with its label. the still is shown
    letterboxed (BoxFit.CONTAIN keeps its aspect ratio: centred, black bars at the sides or above and below), so the boxes
    are drawn where the picture is (picture_rect), not over the whole tile. the canvas fills the tile, its size comes with
    on_resize, the picture's size from the JPEG's header (no image library: the surveillance app has none). switched off
    (set_showing) or without boxes it draws nothing. a box without a rectangle (a sound) is not drawn"""

    COLORS = {"person": ft.Colors.ORANGE_600, "face": ft.Colors.LIGHT_BLUE_300, "animal": ft.Colors.TEAL_400,
              "fire": "#FF3D00", "motion": ft.Colors.AMBER_400}
    OTHER_COLOR = ft.Colors.WHITE
    STROKE = 2
    LABEL_SIZE = 11
    LABEL_HEIGHT = 15
    FADED = 0.4                 # #302 the opacity of boxes on a frame that is not the one they were detected on
    SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}    # the JPEG frame headers

    def __init__(self, **kwargs):
        super().__init__(shapes=[], left=0, top=0, right=0, bottom=0, visible=False, resize_interval=100,
                         on_resize=self._resized, **kwargs)
        self._boxes: list[dict] = []
        self._picture = (0, 0)
        self._canvas_size = (0.0, 0.0)
        self._showing = False
        self._faded = False

    def boxes(self) -> list[dict]:
        return [dict(b) for b in self._boxes]

    def is_showing(self) -> bool:
        return self._showing

    def show(self, boxes: list[dict] | None, picture: bytes | None, faded: bool = False) -> None:
        """the boxes of what picture (the JPEG the tile shows) shows, None or []: none. faded: the picture is not the
        frame the boxes were detected on, they are drawn at FADED"""
        self._boxes = [dict(b) for b in boxes or [] if len(b.get("box") or []) == 4]
        self._faded = bool(faded)
        self._picture = self.jpeg_size(picture) if picture else (0, 0)
        self._redraw()

    def set_showing(self, showing: bool) -> None:
        self._showing = bool(showing)
        self._redraw()

    def set_canvas_size(self, width: float, height: float) -> None:
        """the size the canvas has on the screen (on_resize; tests)"""
        self._canvas_size = (float(width), float(height))
        self._redraw()

    def picture_rect(self, width: float, height: float) -> tuple[float, float, float, float]:
        """where the picture is on a canvas of width x height: (left, top, width, height), all of it without a picture size"""
        picture_width, picture_height = self._picture
        if picture_width <= 0 or picture_height <= 0 or width <= 0 or height <= 0:
            return 0.0, 0.0, float(width), float(height)
        scale = min(width / picture_width, height / picture_height)
        shown_width, shown_height = picture_width * scale, picture_height * scale
        return (width - shown_width) / 2, (height - shown_height) / 2, shown_width, shown_height

    def shapes_for(self, width: float, height: float) -> list[cv.Shape]:
        """the outlines and labels on a canvas of width x height"""
        left, top, shown_width, shown_height = self.picture_rect(width, height)
        shapes: list[cv.Shape] = []
        for box in self._boxes:
            x0, y0, x1, y1 = (min(1.0, max(0.0, float(v))) for v in box["box"])
            color = self.COLORS.get(box.get("kind"), self.OTHER_COLOR)
            if self._faded:
                color = ft.Colors.with_opacity(self.FADED, color)
            x, y = left + x0 * shown_width, top + y0 * shown_height
            shapes.append(cv.Rect(x, y, max(1.0, (x1 - x0) * shown_width), max(1.0, (y1 - y0) * shown_height),
                                  paint=ft.Paint(color=color, stroke_width=self.STROKE, style=ft.PaintingStyle.STROKE)))
            shapes.append(cv.Text(x + self.STROKE, max(top, y - self.LABEL_HEIGHT) if y - top >= self.LABEL_HEIGHT else y + self.STROKE,
                                  self.label(box), style=ft.TextStyle(size=self.LABEL_SIZE, color=ft.Colors.BLACK, bgcolor=color)))
        return shapes

    @staticmethod
    def label(box: dict) -> str:
        """dog 81%, Martin, person"""
        label = box.get("label") or box.get("kind") or ""
        return f"{label} {round(float(box['score']) * 100)}%" if box.get("score") and box.get("kind") != "face" else label

    @classmethod
    def jpeg_size(cls, data: bytes) -> tuple[int, int]:
        """(width, height) of a JPEG from its frame header, (0, 0) for anything else"""
        index = 2
        if not data.startswith(b"\xff\xd8"):
            return 0, 0
        while index + 9 < len(data):
            if data[index] != 0xFF:
                index += 1
                continue
            marker = data[index + 1]
            if marker == 0xFF or marker == 0x01 or 0xD0 <= marker <= 0xD8:
                index += 1 if marker == 0xFF else 2
                continue
            if marker in cls.SOF:
                return int.from_bytes(data[index + 7:index + 9], "big"), int.from_bytes(data[index + 5:index + 7], "big")
            index += 2 + int.from_bytes(data[index + 2:index + 4], "big")
        return 0, 0

    def _resized(self, e) -> None:
        self.set_canvas_size(e.width, e.height)

    def _redraw(self) -> None:
        self.visible = self._showing and bool(self._boxes)
        self.shapes = self.shapes_for(*self._canvas_size) if self.visible and self._canvas_size[0] else []
        try:
            if self.page:
                self.update()
        except (RuntimeError, AttributeError):
            pass        # not on a page (yet)
