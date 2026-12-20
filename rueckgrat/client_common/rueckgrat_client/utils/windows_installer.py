import asyncio
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

import flet as ft

from rueckgrat_client.common import get_logger
from rueckgrat_client.ui.app_dialog import AppDialog
logger = get_logger()


class WindowsInstaller:
    """#285 how this Windows build updates itself (ClientUpdate): it was installed by its Inno setup (unins000.exe next to
    the exe), so the new setup runs silently in place, per user without admin rights, with /RELAUNCH=1 and the app quits.
    the setup closes what is left of it (CloseApplications) and starts it again ([Run] in rueckgrat-chat.iss).
    the zip or a run from python does not update itself. #291 with a page the user is asked first, the window closes and
    opens again: later keeps the update for the next look (ClientUpdate tries again)"""
    SETUP_ARGS = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/RELAUNCH=1"]
    # #322 Flet / embedded Python runtime variables must not leak into Inno Setup and the relaunched app
    INHERITED_ENV_PREFIXES = ("FLET_", "SERIOUS_PYTHON", "PYTHON")

    def __init__(self, exe: Optional[Path] = None, page=None):
        self._page = page
        self._exe = Path(exe) if exe else self._process_exe()

    def kind(self) -> str:
        """"exe" (the setup) for an install by the setup, "" otherwise"""
        if self._exe.name.lower().startswith("python") or not (self._exe.parent / "unins000.exe").is_file():
            return ""
        return "exe"

    async def install(self, path: Path) -> bool:
        if self._page is not None and not await self._ask():
            logger.info(f"update {path.name} postponed")
            return False
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen([str(path), *self.SETUP_ARGS], env=self.clean_env(), creationflags=flags, close_fds=True)
        logger.info(f"started the update {path.name}, quitting")
        os._exit(0)

    async def _ask(self) -> bool:
        """#291 one dialog: restart now (True) or later (False, also when dismissed)"""
        loop = asyncio.get_running_loop()
        future = loop.create_future()

        def settle(restart: bool):
            loop.call_soon_threadsafe(lambda: future.done() or future.set_result(restart))

        def answer(restart: bool):
            settle(restart)
            self._page.pop_dialog()

        dialog = AppDialog(title=ft.Text("Update ready"),
                           content=ft.Text("A new version is downloaded. Rückgrat closes and starts again to install it."),
                           actions=[ft.TextButton("Later", on_click=lambda e: answer(False)),
                                    ft.FilledButton("Restart now", on_click=lambda e: answer(True))],
                           actions_alignment=ft.MainAxisAlignment.END, on_dismiss=lambda e: settle(False))
        self._page.show_dialog(dialog)
        return await future

    @classmethod
    def clean_env(cls, env: Optional[dict[str, str]] = None) -> dict[str, str]:
        """#322 copy of the environment without Flet / embedded Python runtime variables of this running process"""
        source = os.environ if env is None else env
        return {k: v for k, v in source.items() if not k.upper().startswith(cls.INHERITED_ENV_PREFIXES)}

    @staticmethod
    def _process_exe() -> Path:
        """the exe of this process (the app's, python is embedded in it)"""
        if sys.platform == "win32":
            import ctypes
            buffer = ctypes.create_unicode_buffer(32768)
            ctypes.windll.kernel32.GetModuleFileNameW(None, buffer, len(buffer))
            return Path(buffer.value)
        return Path(sys.executable)
