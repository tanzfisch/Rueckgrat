"""a ```mermaid block of a bubble drawn as a diagram (flowchart, sequence, pie, xychart, gantt, ...). the hub draws it
(Hub.get_diagram: the same drawing as in its pdfs) and the png takes the code block's place. while it is drawn, and when
the hub can not draw it (a syntax error, an older hub), the code block stays. it is drawn in the active light or dark
mode on the colour of what it sits on; a mode switch builds the pages anew, so the new bubbles ask for the new mode.
a tap shows it in ImageOverlay"""
import struct
import flet as ft
from app.ui import theme
from rueckgrat_client.common.i18n import t
from app.utils import Hub
from .image_overlay import ImageOverlay

MAX_CACHED = 64     # drawn diagrams of this session. a bubble is built again for every streamed chunk and every reload
# (source, mode, background) -> png, None: the hub did not draw it, it is not asked again for that mode and background
_drawn: dict[tuple[str, str, str], bytes | None] = {}


class MermaidDiagram(ft.Container):
    def __init__(self, source: str, code: ft.Control, framed, background: str):
        """code: the block as the bubble shows code, framed(control): the control with the block's copy button,
        background: the colour it sits on (#rrggbb). drawn in the mode active now"""
        self._key = (source.strip(), theme.mode, background)
        self._code = code
        self._framed = framed
        png = _drawn.get(self._key)
        super().__init__(content=self._shown(png) if png else code)

    def did_mount(self):
        if self._key not in _drawn:
            self.page.run_thread(self._draw)

    def _draw(self):
        png = Hub.get_diagram(*self._key)
        _drawn[self._key] = png
        while len(_drawn) > MAX_CACHED:
            del _drawn[next(iter(_drawn))]
        if png and self.page:
            self.content = self._shown(png)
            self.update()

    @staticmethod
    def _width(png: bytes) -> float | None:
        """its width in css pixels: the hub draws at twice the size (IHDR width / 2), None for no png"""
        if len(png) < 24 or not png.startswith(b"\x89PNG"):
            return None
        return struct.unpack(">I", png[16:20])[0] / 2

    def _shown(self, png: bytes) -> ft.Control:
        async def enlarge(e):
            await ImageOverlay.open_fetched(self.page, "diagram.png", len(png), lambda: png)
        image = ft.Container(content=ft.Image(src=png, width=self._width(png), fit=ft.BoxFit.CONTAIN),
                             alignment=ft.Alignment.CENTER_LEFT, on_click=enlarge, tooltip=t("diagram.show"))
        return self._framed(image)
