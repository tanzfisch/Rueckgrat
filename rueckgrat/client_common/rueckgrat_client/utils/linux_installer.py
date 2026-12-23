import asyncio
import os
import shlex
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path
from typing import Optional

import flet as ft

from rueckgrat_client.common import get_logger
from rueckgrat_client.ui.app_dialog import AppDialog
from rueckgrat_client.ui.copy_button import CopyButton
logger = get_logger()


class LinuxInstaller:
    """#285 how this Linux build updates itself (ClientUpdate): an AppImage is replaced, the tar.gz's folder (unpacked
    anywhere the user may write) is swapped for the new one, then the app starts again. a deb, rpm or Arch package is the
    system's: the user gets the one line that installs the downloaded package, like other apps' terminal update prompt.
    a run from python (a source checkout, run.sh) does not update itself"""
    # the package's tool that knows the file, and the command that installs the new package
    PACKAGES = (("deb", ["dpkg-query", "-S"]), ("rpm", ["rpm", "-qf"]), ("archlinux", ["pacman", "-Qo"]))

    def __init__(self, page=None, exe: Optional[Path] = None, appimage: Optional[str] = None):
        self._page = page
        self._exe = Path(exe) if exe else Path(os.path.realpath("/proc/self/exe"))
        self._appimage = os.getenv("APPIMAGE", "") if appimage is None else appimage
        self._kind: Optional[str] = None

    def kind(self) -> str:
        """the manifest's file kind this install takes, "" when it can't update itself"""
        if self._kind is None:
            self._kind = self._detect()
        return self._kind

    async def install(self, path: Path) -> bool:
        kind = self.kind()
        if kind in ("deb", "rpm", "archlinux"):
            self._offer(self.command(path))
            return True
        if kind == "AppImage":
            await asyncio.to_thread(self._replace_appimage, path)
            self._restart(Path(self._appimage))
        elif kind == "tar.gz":
            await asyncio.to_thread(self._swap_bundle, path)
            self._restart(self._exe)
        return False

    def command(self, path: Path) -> str:
        """the line that installs the downloaded package with the system's package manager"""
        file = shlex.quote(str(path))
        if self.kind() == "deb":
            return f"sudo apt install {file}"
        if self.kind() == "archlinux":
            return f"sudo pacman -U {file}"
        for tool in ("dnf", "zypper"):
            if shutil.which(tool):
                return f"sudo {tool} install {file}"
        return f"sudo rpm -U {file}"

    def _detect(self) -> str:
        if self._appimage:
            appimage = Path(self._appimage)
            return "AppImage" if appimage.is_file() and os.access(appimage.parent, os.W_OK) else ""
        if self._exe.name.startswith("python"):
            return ""
        if str(self._exe).startswith("/opt/rueckgrat-"):
            for kind, query in self.PACKAGES:
                if shutil.which(query[0]) and subprocess.run([*query, str(self._exe)], capture_output=True).returncode == 0:
                    return kind
            return ""
        bundle = self._exe.parent
        if (bundle / "lib").is_dir() and (bundle / "data").is_dir() and os.access(bundle.parent, os.W_OK):
            return "tar.gz"
        return ""

    def _replace_appimage(self, path: Path):
        target = Path(self._appimage)
        new = target.with_name(f".{target.name}.new")
        shutil.copyfile(path, new)
        new.chmod(0o755)
        os.replace(new, target)     # the running one keeps its file open (its mount)
        logger.info(f"updated {target}")

    def _swap_bundle(self, path: Path):
        """the tar.gz holds one folder (rueckgrat-<app>/), it takes the place of this one"""
        bundle = self._exe.parent
        with tempfile.TemporaryDirectory(prefix=f".{bundle.name}.", dir=bundle.parent) as tmp:
            with tarfile.open(path) as tar:
                if hasattr(tarfile, "data_filter"):
                    tar.extractall(tmp, filter="data")
                else:
                    tar.extractall(tmp)
            folders = [p for p in Path(tmp).iterdir() if p.is_dir()]
            if len(folders) != 1 or not (folders[0] / self._exe.name).is_file():
                raise ValueError(f"{path.name} is not a bundle of {self._exe.name}")
            old = Path(tmp) / "old"
            os.rename(bundle, old)
            os.rename(folders[0], bundle)
        logger.info(f"updated {bundle}")

    @staticmethod
    def _restart(exe: Path):
        """the new build in a process of its own, this one ends"""
        env = {k: v for k, v in os.environ.items()
               if k not in ("APPIMAGE", "APPDIR", "ARGV0", "OWD")
               and not k.upper().startswith(("FLET_", "SERIOUS_PYTHON", "PYTHON"))}
        subprocess.Popen([str(exe)], env=env, start_new_session=True, close_fds=True)
        os._exit(0)

    def _offer(self, command: str):
        """one dialog with the line to copy into a terminal"""
        if self._page is None:
            logger.info(f"an update is ready: {command}")
            return
        dialog = None

        def close(e):
            dialog.open = False
            self._page.update()

        dialog = AppDialog(title=ft.Text("Update ready"), content=ft.Column(tight=True, controls=[
            ft.Text("A new version is downloaded. Install it in a terminal:"),
            ft.Row([ft.Text(command, selectable=True, font_family="monospace", expand=True),
                    CopyButton(command, tooltip="Copy command")], vertical_alignment=ft.CrossAxisAlignment.CENTER)]),
            actions=[ft.TextButton("Close", on_click=close)], actions_alignment=ft.MainAxisAlignment.END)
        self._page.show_dialog(dialog)
