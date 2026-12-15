from pathlib import Path

import flet as ft

from app.ui.widgets import MessageBox
from rueckgrat_client.common import get_logger
logger = get_logger()

try:  # only bundled into the Android build (see pyproject.toml), absent on desktop
    from flet_apk_installer import ApkInstaller
except ImportError:
    ApkInstaller = None


class AndroidInstaller:
    """#285 the phone's installer for ClientUpdate: the local extension flet_apk_installer (Android's PackageInstaller,
    from Android 12 on without asking). Android first wants the user to let the app install apps: one dialog per run that
    opens that settings page, the update is installed at the next heartbeat after the switch is on"""

    def __init__(self, page: ft.Page):
        self._page = page
        self._service = None
        self._asked = False
        if ApkInstaller is not None and getattr(page, "platform", None) == ft.PagePlatform.ANDROID:
            self._service = ApkInstaller()
            page.services.append(self._service)
            page.update()

    def kind(self) -> str:
        return "apk" if self._service is not None else ""

    async def install(self, path: Path) -> bool:
        if not await self._service.can_install():
            if not self._asked:
                self._asked = True
                if await MessageBox.open(self._page, "A new version of Rückgrat is ready. Let Rückgrat install it: switch on "
                                                     "\"Allow from this source\" on the next page. Later updates install by "
                                                     "themselves.", title="Update", ok_text="Open settings"):
                    await self._service.open_install_settings()
            return False
        return await self._service.install(str(path))
