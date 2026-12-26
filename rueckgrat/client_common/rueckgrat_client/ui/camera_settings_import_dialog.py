import io
import json
import tarfile

import flet as ft
from ..common.i18n import t

from .app_dialog import AppDialog


class CameraSettingsImportDialog(AppDialog):
    """asks before a surveillance settings file is imported, saying what is in it (summary). Cancel, or Import which
    calls on_import"""

    def __init__(self, data: dict, file_name: str = "", on_import=None, **kwargs):
        self._on_import = on_import

        async def do_import(e):
            self.open = False
            try:
                self.update()
            except RuntimeError:
                pass                                # not on a page (tests)
            if self._on_import is not None:
                await self._on_import(data)

        def cancel(e):
            self.open = False
            try:
                self.update()
            except RuntimeError:
                pass                                # not on a page (tests)

        lines = [ft.Text(f"Import {file_name}?" if file_name else "Import this file?", no_wrap=False),
                 ft.Text(self.summary(data), no_wrap=False),
                 ft.Text(t("camera_transfer.import_desc"), no_wrap=False,
                         size=12, color=ft.Colors.GREY_500)]
        super().__init__(title=ft.Text(t("cameras.import_settings")), content=ft.Column(lines, spacing=8, tight=True),
                         actions=[ft.TextButton(t("common.cancel"), on_click=cancel),
                                  ft.FilledButton(t("camera_transfer.import_btn"), on_click=do_import)],
                         actions_alignment=ft.MainAxisAlignment.END, **kwargs)

    @staticmethod
    def summary(data: dict) -> str:
        """what the file has: "2 cameras, 1 group of people, 7 alarm rules"""
        def count(key, one, many):
            n = len(data.get(key) or []) if isinstance(data.get(key) or [], list) else 0
            return f"{n} {one if n == 1 else many}"
        parts = [count("cameras", "camera", "cameras"), count("people_groups", "group of people", "groups of people"),
                 count("alarm_rules", "alarm rule", "alarm rules")]
        if "people" in data:     # #329 the .tar.gz with the known people
            parts.append(count("people", "known person", "known people"))
        return ", ".join(parts)

    @staticmethod
    def read(raw: bytes) -> tuple[dict | None, bytes | None]:
        """#329 a chosen file: (what is in it, the bytes to send to the hub). the .tar.gz export: its settings.json with
        the known people of people.json under "people"; an older json export: the json. (None, None) if it is neither"""
        if raw[:2] == b"\x1f\x8b":
            try:
                with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
                    names = tar.getnames()
                    if "settings.json" not in names:
                        return None, None
                    data = json.loads(tar.extractfile("settings.json").read().decode("utf-8"))
                    if "people.json" in names and isinstance(data, dict):
                        people = json.loads(tar.extractfile("people.json").read().decode("utf-8"))
                        data["people"] = people.get("people") if isinstance(people, dict) else []
            except (tarfile.TarError, OSError, EOFError, ValueError, UnicodeDecodeError, AttributeError):
                return None, None
            return data, raw
        try:
            return json.loads(raw.decode("utf-8")), raw
        except (ValueError, UnicodeDecodeError):
            return None, None

    @staticmethod
    def problem(data) -> str | None:
        """why a chosen file is not a surveillance settings export, None when it looks like one (the hub checks it)"""
        if not isinstance(data, dict) or "version" not in data or not any(
                key in data for key in ("cameras", "people_groups", "alarm_rules", "categories", "camera_map")):
            return "this is not a surveillance settings file"
        return None
