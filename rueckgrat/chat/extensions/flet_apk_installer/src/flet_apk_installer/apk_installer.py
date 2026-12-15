import flet as ft

__all__ = ["ApkInstaller"]


@ft.control("ApkInstaller")
class ApkInstaller(ft.Service):
    """
    #285 installs an update of this app from an apk file the app downloaded (Android's PackageInstaller). From Android 12
    on without asking, once the user let the app install apps ("install unknown apps"). Android installs an apk only
    with the signature of the installed app.

    Add it to `page.services`. Android only, every call answers False elsewhere.
    """

    async def can_install(self, timeout: float = 10) -> bool:
        """True if the user let this app install apps (always before Android 8)."""
        return bool(await self._invoke_method("can_install", timeout=timeout))

    async def open_install_settings(self, timeout: float = 10) -> bool:
        """Opens Android's "install unknown apps" page of this app. False before Android 8, where there is none."""
        return bool(await self._invoke_method("open_install_settings", timeout=timeout))

    async def install(self, path: str, timeout: float = 600) -> bool:
        """Hands the apk to Android: True once it is committed (Android asks or installs, then the app restarts)."""
        return bool(await self._invoke_method("install", {"path": path}, timeout=timeout))
