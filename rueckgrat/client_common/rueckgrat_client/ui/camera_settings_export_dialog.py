import flet as ft

from .app_dialog import AppDialog


class CameraSettingsExportDialog(AppDialog):
    """warns before the surveillance settings are exported: the json file has the cameras' passwords in plain text.
    Cancel, or Export JSON which calls on_export"""

    WARNING = ("The exported JSON file contains your camera passwords in plain text. "
               "Store it securely and don't share it publicly.")

    def __init__(self, on_export, **kwargs):
        self._on_export = on_export

        async def export(e):
            self.open = False
            try:
                self.update()
            except RuntimeError:
                pass                                # not on a page (tests)
            await self._on_export()

        def cancel(e):
            self.open = False
            try:
                self.update()
            except RuntimeError:
                pass                                # not on a page (tests)

        super().__init__(title=ft.Text("Export settings"),
                         content=ft.Column([ft.Icon(ft.Icons.WARNING_AMBER, color=ft.Colors.AMBER),
                                            ft.Text(self.WARNING, no_wrap=False)], spacing=8, tight=True,
                                           horizontal_alignment=ft.CrossAxisAlignment.CENTER),
                         actions=[ft.TextButton("Cancel", on_click=cancel),
                                  ft.FilledButton("Export JSON", on_click=export)],
                         actions_alignment=ft.MainAxisAlignment.END, **kwargs)
