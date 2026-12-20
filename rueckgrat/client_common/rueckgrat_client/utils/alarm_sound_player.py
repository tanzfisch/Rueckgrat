"""#310 plays configurable built-in alarm sounds (siren, chime, urgent, beep) at a given volume, once or looping until stopped"""
from __future__ import annotations

import io
import math
import os
import platform
import shutil
import struct
import subprocess
import tempfile
import threading
import uuid
import wave

from ..common import get_logger

logger = get_logger()


class AlarmSoundPlayer:
    """synthesizes and plays built-in alarm sounds on a background thread until finished or stop() is called"""

    SOUNDS = ("siren", "chime", "urgent", "beep")
    SAMPLE_RATE = 22050

    def __init__(self):
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._playing = False

    def is_playing(self) -> bool:
        with self._lock:
            return self._playing

    def play(self, sound: str, volume: float = 0.8, loop: bool = False) -> bool:
        """starts playing sound ('siren', 'chime', 'urgent', 'beep') at volume (0.0..1.0), once or looping"""
        if not sound or sound not in self.SOUNDS:
            return False
        vol = max(0.0, min(1.0, float(volume)))
        if vol <= 0.0:
            return False
        self.stop()
        wav_bytes = self.synthesize_wav(sound, vol)
        stop_ev = threading.Event()
        with self._lock:
            self._stop_event = stop_ev
            self._playing = True
            self._thread = threading.Thread(
                target=self._run, args=(wav_bytes, bool(loop), stop_ev), daemon=True, name=f"alarm-sound-{sound}"
            )
            self._thread.start()
        return True

    def stop(self) -> None:
        with self._lock:
            self._stop_event.set()
            proc = self._proc
            self._proc = None
            self._playing = False
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
        if platform.system() == "Windows":
            try:
                import winsound
                winsound.PlaySound(None, 0)
            except Exception:
                pass

    def _run(self, wav_bytes: bytes, loop: bool, stop_ev: threading.Event) -> None:
        path = os.path.join(tempfile.gettempdir(), f"rueckgrat_cam_alarm_{uuid.uuid4().hex}.wav")
        try:
            with open(path, "wb") as f:
                f.write(wav_bytes)
            while not stop_ev.is_set():
                if not self._play_file_once(path, stop_ev):
                    break
                if not loop:
                    break
                stop_ev.wait(0.35)
        except Exception as e:
            logger.error(f"alarm sound playback failed: {e!r}")
        finally:
            with self._lock:
                if self._stop_event is stop_ev:
                    self._playing = False
            try:
                os.unlink(path)
            except OSError:
                pass

    def _play_file_once(self, path: str, stop_ev: threading.Event) -> bool:
        if platform.system() == "Windows":
            try:
                import winsound
                winsound.PlaySound(path, winsound.SND_FILENAME)
                return True
            except Exception as e:
                logger.info(f"alarm sound windows playback failed: {e!r}")
                return False
        player = shutil.which("aplay") or shutil.which("paplay") or shutil.which("afplay")
        if player is None:
            logger.info("alarm sound: no audio player (aplay, paplay, afplay) found")
            return False
        try:
            proc = subprocess.Popen([player, path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            logger.info(f"alarm sound player failed: {e!r}")
            return False
        with self._lock:
            if stop_ev.is_set():
                proc.kill()
                return False
            self._proc = proc
        proc.wait()
        with self._lock:
            if self._proc is proc:
                self._proc = None
        return True

    @classmethod
    def synthesize_wav(cls, sound: str, volume: float = 0.8) -> bytes:
        """generates a short 16-bit mono WAV clip for the named built-in sound"""
        sr = cls.SAMPLE_RATE
        amp = int(32767 * max(0.0, min(1.0, float(volume))) * 0.85)
        samples: list[int] = []
        if sound == "siren":
            # 1.2s sweeping two-tone siren
            total = int(sr * 1.2)
            phase = 0.0
            for i in range(total):
                t = i / sr
                freq = 750.0 + 350.0 * math.sin(2.0 * math.pi * 2.5 * t)
                phase += 2.0 * math.pi * freq / sr
                samples.append(int(amp * math.sin(phase)))
        elif sound == "urgent":
            # 3 rapid high beeps
            for _ in range(3):
                for i in range(int(sr * 0.16)):
                    samples.append(int(amp * math.sin(2.0 * math.pi * 1100.0 * i / sr)))
                samples.extend([0] * int(sr * 0.09))
        elif sound == "chime":
            # gentle two-note doorbell chime
            for freq, dur in ((587.33, 0.25), (880.0, 0.4)):
                n = int(sr * dur)
                for i in range(n):
                    env = max(0.0, 1.0 - (i / n))
                    samples.append(int(amp * env * math.sin(2.0 * math.pi * freq * i / sr)))
        else:
            # simple beep
            for i in range(int(sr * 0.3)):
                samples.append(int(amp * math.sin(2.0 * math.pi * 880.0 * i / sr)))

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(struct.pack(f"<{len(samples)}h", *samples))
        return buf.getvalue()
