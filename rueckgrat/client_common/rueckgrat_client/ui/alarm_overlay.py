"""#310 flashing red border overlay and alarm / pre-alarm banner with the unified We're-safe / False-alarm / Snooze button"""
from __future__ import annotations

import asyncio
from typing import Callable

import flet as ft

from ..common.alarm_situation import AlarmSituation
from ..common.i18n import t


class AlarmOverlay:
    """manages a visual flashing red border + banner on a Flet Page overlay while an alarm or pre-alarm is active"""

    RED_BRIGHT = "#EF5350"
    RED_DIM = "#66EF5350"
    AMBER = "#FFA726"

    def __init__(self, on_safe: Callable[[], None]):
        self._on_safe = on_safe
        self._page: ft.Page | None = None
        self._container: ft.Container | None = None   # the flashing border around the window, click-through
        self._banner: ft.Container | None = None      # the banner with the We're-safe button, at the top
        self._title_text: ft.Text | None = None
        self._detail_text: ft.Text | None = None
        self._active = False
        self._flash = False
        self._flash_on = True
        self._flash_color = self.RED_BRIGHT
        self._flash_dim = self.RED_DIM
        self._task: asyncio.Task | None = None

    def attach(self, page: ft.Page) -> None:
        self._page = page

    def is_visible(self) -> bool:
        return self._active

    @classmethod
    def dim_color(cls, color: str) -> str:
        return "#66" + AlarmSituation.normalize_flash_color(color)[1:]

    def show(self, title: str, detail: str, flash: bool = True, pre_alarm: bool = False,
             color: str | None = None) -> None:
        self._active = True
        self._flash = bool(flash) and not pre_alarm
        self._flash_color = AlarmSituation.normalize_flash_color(color)
        self._flash_dim = self.dim_color(self._flash_color)
        if self._page is None:
            return
        try:
            self._page.run_task(self._mount_async, title, detail, pre_alarm)
        except Exception:
            pass

    def hide(self) -> None:
        self._active = False
        self._flash = False
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = None
        if self._page is not None:
            try:
                for control in (self._container, self._banner):
                    if control is not None and control in self._page.overlay:
                        self._page.overlay.remove(control)
                self._page.update()
            except Exception:
                pass
        self._container = None
        self._banner = None

    async def _mount_async(self, title: str, detail: str, pre_alarm: bool) -> None:
        if self._page is None or not self._active:
            return
        accent = self.AMBER if pre_alarm else self.RED_BRIGHT
        self._title_text = ft.Text(title, size=16, weight=ft.FontWeight.BOLD, color=ft.Colors.WHITE)
        self._detail_text = ft.Text(detail, size=13, color=ft.Colors.WHITE_70)
        safe_btn = ft.Button(
            t("alarms.we_are_safe"),
            icon=ft.Icons.CHECK_CIRCLE_OUTLINE,
            bgcolor=ft.Colors.WHITE,
            color=ft.Colors.BLACK,
            on_click=lambda e: self._on_safe(),
        )
        banner = ft.Container(
            bgcolor=accent,
            padding=ft.Padding.symmetric(horizontal=16, vertical=10),
            border_radius=8,
            content=ft.Row(
                controls=[
                    ft.Icon(ft.Icons.WARNING_AMBER_ROUNDED, color=ft.Colors.WHITE, size=24),
                    ft.Column([self._title_text, self._detail_text], spacing=2, expand=True),
                    safe_btn,
                ],
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )
        for control in (self._container, self._banner):
            if control is not None and control in self._page.overlay:
                self._page.overlay.remove(control)
        self._container = None
        if self._flash:
            # around the whole window; clicks go through to what is under it
            self._container = ft.Container(
                left=0,
                top=0,
                right=0,
                bottom=0,
                border=ft.Border.all(8, self._flash_color),
                ignore_interactions=True,
            )
            self._page.overlay.append(self._container)
        # the banner is its own overlay entry, only as tall as it is, so it stays clickable
        self._banner = ft.Container(
            left=0,
            top=0,
            right=0,
            padding=12,
            content=ft.Column([banner], alignment=ft.MainAxisAlignment.START, tight=True),
        )
        self._page.overlay.append(self._banner)
        self._page.update()
        if self._flash:
            if self._task is not None and not self._task.done():
                self._task.cancel()
            self._task = asyncio.create_task(self._flash_loop())

    async def _flash_loop(self) -> None:
        try:
            while self._active and self._flash and self._container is not None and self._page is not None:
                self._flash_on = not self._flash_on
                self._container.border = ft.Border.all(8, self._flash_color if self._flash_on else self._flash_dim)
                try:
                    self._page.update()
                except Exception:
                    break
                await asyncio.sleep(0.45)
        except asyncio.CancelledError:
            pass
