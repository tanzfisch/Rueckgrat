import flet as ft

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
                 ft.Text("Cameras, groups of people and categories in the file are added or updated, cameras and groups "
                         "not in it stay. The alarm rules are replaced by the ones in the file.", no_wrap=False,
                         size=12, color=ft.Colors.GREY_500)]
        super().__init__(title=ft.Text("Import settings"), content=ft.Column(lines, spacing=8, tight=True),
                         actions=[ft.TextButton("Cancel", on_click=cancel),
                                  ft.FilledButton("Import", on_click=do_import)],
                         actions_alignment=ft.MainAxisAlignment.END, **kwargs)

    @staticmethod
    def summary(data: dict) -> str:
        """what the file has: "2 cameras, 1 group of people, 7 alarm rules"""
        def count(key, one, many):
            n = len(data.get(key) or []) if isinstance(data.get(key) or [], list) else 0
            return f"{n} {one if n == 1 else many}"
        return ", ".join([count("cameras", "camera", "cameras"), count("people_groups", "group of people", "groups of people"),
                          count("alarm_rules", "alarm rule", "alarm rules")])

    @staticmethod
    def problem(data) -> str | None:
        """why a chosen file is not a surveillance settings export, None when it looks like one (the hub checks it)"""
        if not isinstance(data, dict) or "version" not in data or not any(
                key in data for key in ("cameras", "people_groups", "alarm_rules", "categories", "camera_map")):
            return "this is not a surveillance settings file"
        return None
