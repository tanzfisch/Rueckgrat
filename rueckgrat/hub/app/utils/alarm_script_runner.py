"""#310 runs user-defined Python (.py) or bash (.sh) scripts from a dedicated hub directory when an alarm fires"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Optional

from app.common import get_logger
from app.common.alarm_situation import AlarmSituation

logger = get_logger()

DEFAULT_SCRIPTS_DIR = Path(os.getenv("HUB_ALARM_SCRIPTS_DIR", "/hub/files/alarm_scripts"))
DEFAULT_TIMEOUT = 30.0


class AlarmScriptRunner:
    """executes user-defined .py or .sh alarm scripts asynchronously with JSON payload on stdin and RUECKGRAT_ALARM_* env vars"""

    def __init__(self, scripts_dir: Optional[Path] = None, timeout: float = DEFAULT_TIMEOUT):
        self._dir = Path(scripts_dir) if scripts_dir is not None else DEFAULT_SCRIPTS_DIR
        self._timeout = max(1.0, float(timeout))
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

    def directory(self) -> Path:
        return self._dir

    def list_scripts(self) -> list[str]:
        """available .py and .sh script filenames in the scripts directory (flat basenames only)"""
        if not self._dir.is_dir():
            return []
        names = []
        try:
            for entry in sorted(self._dir.iterdir(), key=lambda p: p.name.lower()):
                if entry.is_file() and AlarmSituation.valid_script_name(entry.name):
                    names.append(entry.name)
        except OSError as e:
            logger.warning(f"alarm scripts listing failed: {e!r}")
        return names

    MAX_UPLOAD_BYTES = 1024 * 1024

    def store(self, filename: str, data: bytes, overwrite: bool = False, keep_both: bool = False) -> dict:
        """#310 a script uploaded from an app onto the hub. returns {"name": the stored name} or {"exists": True}
        when the name is taken and neither overwrite nor keep_both (then the next free "name-2", "name-3" ...).
        ValueError for a name that is not a script, an empty file or one over MAX_UPLOAD_BYTES"""
        if not filename or not AlarmSituation.valid_script_name(filename):
            raise ValueError("not a script (.py or .sh)")
        if not data:
            raise ValueError("the file is empty")
        if len(data) > self.MAX_UPLOAD_BYTES:
            raise ValueError("the file is too large")
        self._dir.mkdir(parents=True, exist_ok=True)
        target = self._dir / filename
        if target.exists() and not overwrite:
            if not keep_both:
                return {"exists": True, "name": filename}
            stem, suffix = Path(filename).stem, Path(filename).suffix
            n = 2
            while (self._dir / f"{stem}-{n}{suffix}").exists():
                n += 1
            target = self._dir / f"{stem}-{n}{suffix}"
        tmp = self._dir / f".{target.name}.upload"
        tmp.write_bytes(data)
        if target.name.lower().endswith(".sh") or target.name.lower().endswith(".py"):
            tmp.chmod(0o755)
        tmp.replace(target)
        return {"name": target.name}

    def resolve(self, filename: str) -> Optional[Path]:
        """validates filename (no path traversal, .py or .sh only) and returns its Path if it exists"""
        if not filename or not AlarmSituation.valid_script_name(filename):
            return None
        candidate = (self._dir / filename).resolve()
        try:
            root = self._dir.resolve()
        except OSError:
            return None
        if candidate.parent != root or not candidate.is_file():
            return None
        return candidate

    def run(self, filename: str, payload: dict, async_run: bool = True) -> bool:
        """starts the script with payload as JSON on stdin and key fields in RUECKGRAT_ALARM_* env vars.
        returns True if started (or succeeded when async_run=False), False if rejected or missing"""
        path = self.resolve(filename)
        if path is None:
            logger.warning(f"alarm script rejected or not found: {filename!r}")
            return False
        cmd = self._command_for(path)
        if cmd is None:
            logger.warning(f"no interpreter found for alarm script: {filename!r}")
            return False
        if async_run:
            threading.Thread(target=self._execute, args=(cmd, path.name, payload), daemon=True,
                             name=f"alarm-script-{path.name}").start()
            return True
        return self._execute(cmd, path.name, payload)

    @staticmethod
    def _command_for(path: Path) -> Optional[list[str]]:
        lower = path.name.lower()
        if lower.endswith(".py"):
            return [sys.executable, str(path)]
        if lower.endswith(".sh"):
            shell_bin = shutil.which("bash") or shutil.which("sh")
            return [shell_bin, str(path)] if shell_bin else None
        return None

    @staticmethod
    def build_env(payload: dict) -> dict[str, str]:
        env = dict(os.environ)
        env["RUECKGRAT_ALARM_EVENT_ID"] = str(payload.get("event_id", ""))
        env["RUECKGRAT_ALARM_CAMERA_ID"] = str(payload.get("camera_id", ""))
        env["RUECKGRAT_ALARM_CAMERA"] = str(payload.get("camera", ""))
        env["RUECKGRAT_ALARM_KIND"] = str(payload.get("kind", ""))
        env["RUECKGRAT_ALARM_CATEGORY"] = str(payload.get("category", ""))
        env["RUECKGRAT_ALARM_MESSAGE"] = str(payload.get("message", ""))
        env["RUECKGRAT_ALARM_SITUATION"] = str(payload.get("situation", ""))
        env["RUECKGRAT_ALARM_STAGE"] = str(payload.get("stage", "active"))
        return env

    def _execute(self, cmd: list[str], name: str, payload: dict) -> bool:
        stdin_data = json.dumps(payload)
        env = self.build_env(payload)
        try:
            result = subprocess.run(
                cmd,
                input=stdin_data,
                text=True,
                capture_output=True,
                timeout=self._timeout,
                cwd=str(self._dir),
                env=env,
            )
            if result.returncode != 0:
                logger.warning(f"alarm script {name} exited with {result.returncode}: {result.stderr.strip()[:300]}")
                return False
            logger.info(f"alarm script {name} finished ok")
            return True
        except subprocess.TimeoutExpired:
            logger.warning(f"alarm script {name} timed out after {self._timeout}s")
            return False
        except Exception as e:
            logger.error(f"alarm script {name} failed: {e!r}")
            return False
