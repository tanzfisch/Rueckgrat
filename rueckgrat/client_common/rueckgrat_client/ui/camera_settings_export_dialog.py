import flet as ft
from ..common.i18n import t

from .app_dialog import AppDialog


class CameraSettingsExportDialog(AppDialog):
    """warns before the surveillance settings are exported: the .tar.gz file (#329) has the cameras' passwords in plain
    text and biometric data (the known people's faces). Cancel, or Export which calls on_export"""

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

        super().__init__(title=ft.Text(t("cameras.export_settings")),
                         content=ft.Column([ft.Icon(ft.Icons.WARNING_AMBER, color=ft.Colors.AMBER),
                                            ft.Text(t("camera_transfer.export_warning"), no_wrap=False)], spacing=8, tight=True,
                                           horizontal_alignment=ft.CrossAxisAlignment.CENTER),
                         actions=[ft.TextButton(t("common.cancel"), on_click=cancel),
                                  ft.FilledButton(t("camera_transfer.export_btn"), on_click=export)],
                         actions_alignment=ft.MainAxisAlignment.END, **kwargs)
