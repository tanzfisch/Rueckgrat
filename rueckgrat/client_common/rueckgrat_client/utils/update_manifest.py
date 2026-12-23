import json
import re
from typing import Optional

from rueckgrat_client.common import get_logger
logger = get_logger()


class UpdateManifest:
    """#285 a build's update entry as the release carries it next to the build (scripts/build_packages.sh update_entry,
    windows_installer.ps1): {app: {platform: {version, code, files: {kind: {file, sha256, size}}}}}. the downloads are
    checked against its sha256 and size"""
    _FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
    _SHA256 = re.compile(r"^[0-9a-f]{64}$")

    def __init__(self, text: Optional[str]):
        try:
            data = json.loads(text) if text else None
        except ValueError:
            data = None
        self._data = data if isinstance(data, dict) else {}

    def build(self, app: str, platform: str) -> Optional[dict]:
        """the build of the app for the platform ({version, code, files}), None without one or when it is not well formed"""
        entry = self._data.get(app, {})
        entry = entry.get(platform) if isinstance(entry, dict) else None
        if not isinstance(entry, dict) or not isinstance(entry.get("code"), int) or not isinstance(entry.get("files"), dict):
            return None
        for kind, file in entry["files"].items():
            if not (isinstance(file, dict) and isinstance(file.get("file"), str) and self._FILE.match(file["file"])
                    and isinstance(file.get("sha256"), str) and self._SHA256.match(file["sha256"])
                    and isinstance(file.get("size"), int) and file["size"] > 0):
                logger.warning(f"update entry: {app} {platform} {kind} is not well formed")
                return None
        return entry
