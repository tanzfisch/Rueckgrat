import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

from rueckgrat_client.common import get_logger
logger = get_logger()


class WindowsInstaller:
    """#285 how this Windows build updates itself (ClientUpdate): it was installed by its Inno setup (unins000.exe next to
    the exe), so the new setup runs silently in place, per user without admin rights, with /RELAUNCH=1 and the app quits.
    the setup closes what is left of it (CloseApplications) and starts it again ([Run] in rueckgrat-chat.iss).
    the zip or a run from python does not update itself"""
    SETUP_ARGS = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/RELAUNCH=1"]

    def __init__(self, exe: Optional[Path] = None):
        self._exe = Path(exe) if exe else self._process_exe()

    def kind(self) -> str:
        """"exe" (the setup) for an install by the setup, "" otherwise"""
        if self._exe.name.lower().startswith("python") or not (self._exe.parent / "unins000.exe").is_file():
            return ""
        return "exe"

    async def install(self, path: Path) -> bool:
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen([str(path), *self.SETUP_ARGS], creationflags=flags, close_fds=True)
        logger.info(f"started the update {path.name}, quitting")
        os._exit(0)

    @staticmethod
    def _process_exe() -> Path:
        """the exe of this process (the app's, python is embedded in it)"""
        if sys.platform == "win32":
            import ctypes
            buffer = ctypes.create_unicode_buffer(32768)
            ctypes.windll.kernel32.GetModuleFileNameW(None, buffer, len(buffer))
            return Path(buffer.value)
        return Path(sys.executable)
