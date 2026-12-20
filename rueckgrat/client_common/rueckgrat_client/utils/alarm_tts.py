"""#310 spoken TTS announcement on the client (e.g. 'Person at Door', 'Smoke detected in Garage'), degrading gracefully
when no local TTS engine is installed"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import threading

from ..common import get_logger

logger = get_logger()


class AlarmTts:
    """formats and speaks short alarm announcements asynchronously without blocking the UI"""

    def __init__(self):
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None

    @staticmethod
    def announcement_text(alert: dict) -> str:
        """builds a concise spoken phrase like 'Person at Door' or 'Smoke detected in Garage'"""
        camera = str(alert.get("camera") or "camera").strip()
        message = str(alert.get("message") or "").strip()
        kind = str(alert.get("kind") or "").strip()
        if message:
            spoken = message[0].upper() + message[1:]
        elif kind:
            spoken = kind.replace("_", " ").capitalize()
        else:
            spoken = "Alarm"
        # make phrasing natural: 'Person detected' -> 'Person at Door', 'Smoke detected' -> 'Smoke detected in Garage'
        lower = spoken.lower()
        if lower == "person detected":
            return f"Person at {camera}"
        if "smoke" in lower or "fire" in lower:
            return f"{spoken} in {camera}"
        return f"{spoken} at {camera}"

    def speak(self, text: str) -> bool:
        cleaned = " ".join(str(text or "").split()).strip()
        if not cleaned:
            return False
        self.stop()
        cmd, env = self._command(cleaned)
        if cmd is None:
            logger.info(f"alarm TTS skipped (no local speech engine found): {cleaned}")
            return False
        threading.Thread(target=self._run, args=(cmd, env), daemon=True, name="alarm-tts").start()
        return True

    def stop(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass

    @staticmethod
    def _command(text: str) -> tuple[list[str] | None, dict[str, str]]:
        env = dict(os.environ)
        system = platform.system()
        if system == "Darwin":
            say = shutil.which("say")
            return ([say, text], env) if say else (None, env)
        if system == "Windows":
            ps = shutil.which("powershell")
            if not ps:
                return None, env
            env["RG_ALARM_TTS"] = text
            script = (
                "Add-Type -AssemblyName System.Speech;"
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
                "$s.Speak($env:RG_ALARM_TTS);"
            )
            return [ps, "-NoProfile", "-NonInteractive", "-Command", script], env
        for engine in ("espeak-ng", "espeak", "spd-say"):
            binary = shutil.which(engine)
            if binary:
                return [binary, text], env
        return None, env

    def _run(self, cmd: list[str], env: dict[str, str]) -> None:
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if platform.system() == "Windows" else 0
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    env=env, creationflags=creationflags)
            with self._lock:
                self._proc = proc
            proc.wait(timeout=15)
        except Exception as e:
            logger.info(f"alarm TTS playback failed: {e!r}")
        finally:
            with self._lock:
                self._proc = None
