import asyncio
import hashlib
import json
import os
import platform
import re
import sys
import time
from pathlib import Path
from typing import Optional

from rueckgrat_client.common import get_logger
from .hub import Hub
from .github_release import GitHubRelease
from .update_manifest import UpdateManifest
from .linux_installer import LinuxInstaller
from .windows_installer import WindowsInstaller
logger = get_logger()


class ClientUpdate:
    """#285 the app updates itself without an app store, from the GitHub release of its hub's version (Hub.hub_version):
    the release carries an update entry per app and platform (UpdateManifest). its build with a higher code than this
    one (build.json in the assets, the build scripts write it) is downloaded into the cache, checked against the entry's sha256
    and size and handed to the platform's installer, right away (the phone's own settings decide the rest). GitHub is
    asked at the start, every few hours and when the hub's version changes, right away when the hub blocks this app.
    the installer: kind() is the file it takes ("apk", "exe", "deb", "AppImage", ...), "" when this install can't update
    itself, install(path) is True once it took the build (False: try again later).
    never for a source checkout or a build without build.json, nor while the "Updates" setting is off"""
    BUILD = "build.json"
    INTERVAL = 4 * 3600         # seconds between two looks at the same release
    _VERSION = re.compile(r"^v?\d+\.\d+\.\d+$")

    def __init__(self, app: str, config, installer, assets_dir: Optional[Path] = None, cache_dir: Optional[Path] = None):
        self._app = app
        self._config = config           # its auto_update: the "Updates" setting
        self._installer = installer     # None: no self-update on this platform
        assets = Path(assets_dir or os.getenv("FLET_ASSETS_DIR") or "assets")
        cache = Path(cache_dir or os.getenv("FLET_APP_STORAGE_CACHE") or Path.home() / ".cache")
        self._dir = cache / "update"
        self._build = self._read_json(assets / self.BUILD) or {}
        self._release = GitHubRelease()
        self._version = ""              # the hub's version at the last look
        self._looked = 0.0              # time.monotonic() of the last look
        self._busy = False
        self._done = 0                  # the code the installer took this run, not offered again
        self._checked = None            # (path, size, mtime) of the download whose sha256 matched

    @classmethod
    def for_platform(cls, app: str, config, page=None, android_installer=None) -> "ClientUpdate":
        """the installer of this platform: Android's is the app's own (an extension, chat only)"""
        if sys.platform == "android":
            installer = android_installer
        elif sys.platform == "win32":
            installer = WindowsInstaller(page=page)
        elif sys.platform.startswith("linux"):
            installer = LinuxInstaller(page)
        else:
            installer = None
        return cls(app, config, installer)

    def code(self) -> int:
        """this build's number, 0 without build.json"""
        code = self._build.get("code")
        return code if isinstance(code, int) else 0

    def enabled(self) -> bool:
        return (self.code() > 0 and self._installer is not None and not self._source_checkout()
                and getattr(self._config, "auto_update", True) and bool(self._installer.kind()))

    async def check(self, urgent: bool = False):
        """after a heartbeat: a look at the release of the hub's version when it changed or the last look is a while ago
        (urgent: right away), downloads and installs a newer build. one at a time"""
        version = Hub.hub_version()
        if self._busy or not self.enabled() or not self._VERSION.match(version):
            return
        if not urgent and version == self._version and time.monotonic() - self._looked < self.INTERVAL:
            return
        self._busy = True
        self._version, self._looked = version, time.monotonic()
        try:
            found = await asyncio.to_thread(self._newer, version)
            if found is None:
                return
            code, file = found
            path = await asyncio.to_thread(self._download, file)
            if path is not None and await self._installer.install(path):
                logger.info(f"update to build {code} handed to the installer")
                self._done = code
        except Exception as e:
            logger.error(f"update failed: {e!r}")
        finally:
            self._busy = False

    @staticmethod
    def platform() -> str:
        """the update entry's name of this platform"""
        if sys.platform == "android":
            return "android"
        if sys.platform == "win32":
            return "windows"
        machine = platform.machine().lower()
        return "linux-" + {"amd64": "x86_64", "arm64": "aarch64"}.get(machine, machine)

    def _newer(self, version: str) -> Optional[tuple[int, dict]]:
        """(code, file entry) of the release's build when it is newer than this one"""
        if not self._release.find(version):
            return None
        entry = UpdateManifest(self._release.text(f"rueckgrat-{self._app}-update-{self.platform()}.json"))
        build = entry.build(self._app, self.platform())
        if build is None or build["code"] <= max(self.code(), self._done):
            return None
        file = build["files"].get(self._installer.kind())
        return (build["code"], file) if file else None

    def _download(self, file: dict) -> Optional[Path]:
        """the build in the cache (older downloads are removed), None when it can't be had or does not match"""
        path = self._dir / file["file"]
        self._dir.mkdir(parents=True, exist_ok=True)
        for old in self._dir.iterdir():
            if old.name != path.name and old.is_file():
                old.unlink(missing_ok=True)
        if not path.is_file():
            logger.info(f"downloading the update {path.name}")
            if not self._release.download(path.name, path):
                return None
        if self._matches(path, file):
            return path
        logger.warning(f"the update {path.name} does not match its update entry, removed")
        path.unlink(missing_ok=True)
        return None

    def _matches(self, path: Path, file: dict) -> bool:
        stat = path.stat()
        if self._checked == (path, stat.st_size, stat.st_mtime_ns):
            return True
        if stat.st_size != file["size"]:
            return False
        sha = hashlib.sha256()
        with open(path, "rb") as f:
            while chunk := f.read(1024 * 1024):
                sha.update(chunk)
        if sha.hexdigest() != file["sha256"]:
            return False
        self._checked = (path, stat.st_size, stat.st_mtime_ns)
        return True

    @staticmethod
    def _source_checkout() -> bool:
        here = Path(__file__).resolve()
        return len(here.parents) > 4 and (here.parents[4] / ".git").exists()

    @staticmethod
    def _read_json(path: Path) -> Optional[dict]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None
