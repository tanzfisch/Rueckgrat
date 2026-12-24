import colorsys

import flet as ft
from ..common.i18n import t

from .app_dialog import AppDialog


class ColorChooserDialog(AppDialog):
    """a visual colour chooser with curated swatches, Hue / Saturation / Brightness sliders and a live preview
    (no hex typing). result(): the chosen "#RRGGBB" colour, None while cancelled"""

    WIDTH = 380
    DEFAULT_COLOR = "#42A5F5"
    PALETTE = (
        "#D32F2F", "#EF5350", "#FF7043", "#FF8F00", "#FFA726", "#FFCA28",
        "#FDD835", "#9CCC65", "#66BB6A", "#43A047", "#26A69A", "#00897B",
        "#26C6DA", "#29B6F6", "#42A5F5", "#1E88E5", "#5C6BC0", "#3949AB",
        "#7E57C2", "#AB47BC", "#8E24AA", "#EC407A", "#D81B60", "#F06292",
        "#8D6E63", "#6D4C41", "#78909C", "#546E7A", "#BDBDBD", "#616161",
    )

    def __init__(self, initial: str | None = None, on_done=None, **kwargs):
        self._on_done = on_done
        self._result: str | None = None
        self._color = self._valid_hex(initial) or self.DEFAULT_COLOR
        h, s, v = self._hex_to_hsv(self._color)
        self._preview = ft.Container(height=44, border_radius=8, bgcolor=self._color,
                                     border=ft.Border.all(1, ft.Colors.OUTLINE_VARIANT))
        self._swatches: dict[str, ft.Container] = {}
        swatch_rows = []
        for start in range(0, len(self.PALETTE), 6):
            row_controls = []
            for hex_code in self.PALETTE[start:start + 6]:
                tile = ft.Container(
                    width=48, height=30, border_radius=6, bgcolor=hex_code, ink=True,
                    border=self._swatch_border(hex_code),
                    on_click=lambda e, c=hex_code: self._swatch_clicked(c),
                )
                self._swatches[hex_code] = tile
                row_controls.append(tile)
            swatch_rows.append(ft.Row(row_controls, spacing=8, alignment=ft.MainAxisAlignment.SPACE_BETWEEN))

        self._hue = ft.Slider(min=0, max=360, divisions=360, value=h, expand=True, on_change=self._slider_changed)
        self._saturation = ft.Slider(min=0, max=100, divisions=100, value=s, expand=True, on_change=self._slider_changed)
        self._brightness = ft.Slider(min=0, max=100, divisions=100, value=v, expand=True, on_change=self._slider_changed)
        content = ft.Column([
            self._preview,
            ft.Column(swatch_rows, spacing=6),
            ft.Divider(),
            self._slider_row("Hue", self._hue),
            self._slider_row("Saturation", self._saturation),
            self._slider_row("Brightness", self._brightness),
        ], spacing=8, tight=True)
        super().__init__(
            title=ft.Text(t("common.choose_colour")),
            content=ft.Container(content, width=self.WIDTH),
            actions=[ft.TextButton(t("common.cancel"), on_click=self._cancel_clicked),
                     ft.TextButton(t("common.choose"), on_click=self._choose_clicked)],
            actions_alignment=ft.MainAxisAlignment.END,
            **kwargs,
        )

    @staticmethod
    def _slider_row(label: str, slider: ft.Slider) -> ft.Row:
        return ft.Row([ft.Text(label, width=82, size=13), slider], spacing=4,
                      vertical_alignment=ft.CrossAxisAlignment.CENTER)

    @staticmethod
    def _valid_hex(text: str | None) -> str | None:
        text = (text or "").strip().upper()
        if len(text) == 7 and text[0] == "#" and all(c in "0123456789ABCDEF" for c in text[1:]):
            return text
        return None

    @staticmethod
    def _hex_to_hsv(color: str) -> tuple[float, float, float]:
        r = int(color[1:3], 16) / 255.0
        g = int(color[3:5], 16) / 255.0
        b = int(color[5:7], 16) / 255.0
        h, s, v = colorsys.rgb_to_hsv(r, g, b)
        return round(h * 360), round(s * 100), round(v * 100)

    @staticmethod
    def _hsv_to_hex(h: float, s: float, v: float) -> str:
        r, g, b = colorsys.hsv_to_rgb((h % 360) / 360.0, max(0.0, min(1.0, s / 100.0)), max(0.0, min(1.0, v / 100.0)))
        return f"#{round(r * 255):02X}{round(g * 255):02X}{round(b * 255):02X}"

    def _swatch_border(self, hex_code: str) -> ft.Border:
        if hex_code == self._color:
            return ft.Border.all(3, ft.Colors.ON_SURFACE)
        return ft.Border.all(1, ft.Colors.OUTLINE_VARIANT)

    def color(self) -> str:
        """the colour currently shown in the chooser as #RRGGBB"""
        return self._color

    def result(self) -> str | None:
        return self._result

    def select_color(self, color: str) -> bool:
        """sets the chooser to a #RRGGBB colour, updating preview, sliders and swatch highlight"""
        valid = self._valid_hex(color)
        if valid is None:
            return False
        self._color = valid
        h, s, v = self._hex_to_hsv(valid)
        self._hue.value, self._saturation.value, self._brightness.value = h, s, v
        self._sync_visuals()
        return True

    def set_hsv(self, hue: float, saturation: float, brightness: float) -> str:
        """sets Hue (0..360), Saturation (0..100) and Brightness (0..100) and returns the resulting #RRGGBB"""
        self._hue.value = max(0, min(360, round(hue)))
        self._saturation.value = max(0, min(100, round(saturation)))
        self._brightness.value = max(0, min(100, round(brightness)))
        self._color = self._hsv_to_hex(self._hue.value, self._saturation.value, self._brightness.value)
        self._sync_visuals()
        return self._color

    def _sync_visuals(self) -> None:
        self._preview.bgcolor = self._color
        for hex_code, tile in self._swatches.items():
            tile.border = self._swatch_border(hex_code)
        self._refresh()

    def _swatch_clicked(self, hex_code: str) -> None:
        self.select_color(hex_code)

    def _slider_changed(self, e) -> None:
        self._color = self._hsv_to_hex(self._hue.value or 0, self._saturation.value or 0, self._brightness.value or 0)
        self._sync_visuals()

    async def _finish(self) -> None:
        self.open = False
        self._refresh()
        if self._on_done is not None:
            await self._on_done(self._result)

    async def _cancel_clicked(self, e) -> None:
        self._result = None
        await self._finish()

    async def _choose_clicked(self, e) -> None:
        self._result = self._color
        await self._finish()
