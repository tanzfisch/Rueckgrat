"""#310 plays a pre-recorded warning audio clip from a dedicated hub directory over a camera's two-way speaker
via the existing CameraBroker talk_start / talk (go2rtc backchannel) path"""
from __future__ import annotations

import io
import os
import shutil
import struct
import subprocess
import threading
import wave
from pathlib import Path
from typing import Callable, Iterable, Optional

from app.common import get_logger
from app.common.alarm_situation import AlarmSituation

logger = get_logger()

DEFAULT_CLIPS_DIR = Path(os.getenv("HUB_ALARM_CLIPS_DIR", "/hub/files/alarm_clips"))
TARGET_RATE = 16000
CHUNK_BYTES = 3200  # 100 ms of 16 kHz 16-bit mono PCM


class WarningClipPlayer:
    """lists warning clips and streams a selected clip as 16 kHz 16-bit mono PCM to a camera's speaker"""

    def __init__(self, talk_start: Callable[[int], tuple[Optional[str], int]],
                 talk_send: Callable[[str, Iterable[bytes]], bool],
                 clips_dir: Optional[Path] = None):
        self._talk_start = talk_start
        self._talk_send = talk_send
        self._dir = Path(clips_dir) if clips_dir is not None else DEFAULT_CLIPS_DIR
        self._test_lock = threading.Lock()
        self._test_stop: Optional[threading.Event] = None     # the test warning clip playing now, set to stop it
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

    def directory(self) -> Path:
        return self._dir

    def list_clips(self) -> list[str]:
        """available audio clip filenames in the warning clips directory"""
        if not self._dir.is_dir():
            return []
        names = []
        try:
            for entry in sorted(self._dir.iterdir(), key=lambda p: p.name.lower()):
                if entry.is_file() and AlarmSituation.valid_clip_name(entry.name):
                    names.append(entry.name)
        except OSError as e:
            logger.warning(f"alarm warning clips listing failed: {e!r}")
        return names

    MAX_UPLOAD_BYTES = 50 * 1024 * 1024

    def store(self, filename: str, data: bytes, overwrite: bool = False, keep_both: bool = False) -> dict:
        """#310 a warning clip uploaded from an app onto the hub. returns {"name": the stored name} or {"exists": True}
        when the name is taken and neither overwrite nor keep_both (then the next free "name-2", "name-3" ...).
        ValueError for a name that is not a warning clip, an empty file or one over MAX_UPLOAD_BYTES"""
        if not filename or not AlarmSituation.valid_clip_name(filename):
            raise ValueError("not a warning clip (audio)")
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
        tmp.replace(target)
        return {"name": target.name}

    def resolve(self, filename: str) -> Optional[Path]:
        if not filename or not AlarmSituation.valid_clip_name(filename):
            return None
        candidate = (self._dir / filename).resolve()
        try:
            root = self._dir.resolve()
        except OSError:
            return None
        if candidate.parent != root or not candidate.is_file():
            return None
        return candidate

    def play(self, camera_id: int, filename: str, async_run: bool = True,
             stop: Optional[threading.Event] = None) -> bool:
        """streams the clip to camera_id's speaker; False if clip missing/invalid. stop (a test clip): set to end the
        stream early"""
        path = self.resolve(filename)
        if path is None:
            logger.warning(f"alarm warning clip rejected or not found: {filename!r}")
            return False
        if async_run:
            threading.Thread(target=self._stream_clip, args=(camera_id, path, stop), daemon=True,
                             name=f"alarm-clip-cam{camera_id}").start()
            return True
        return self._stream_clip(camera_id, path, stop)

    def play_test(self, camera_id: int, filename: str) -> bool:
        """#310 a test alarm's warning clip on camera_id's speaker, through the same playback as a real alarm. a test
        clip still playing is stopped first. nothing is stored, marked or snoozed. False if the clip is missing/invalid"""
        if self.resolve(filename) is None:
            logger.warning(f"test warning clip rejected or not found: {filename!r}")
            return False
        stop = threading.Event()
        with self._test_lock:
            if self._test_stop is not None:
                self._test_stop.set()
            self._test_stop = stop
        return self.play(camera_id, filename, stop=stop)

    def stop_test(self) -> None:
        """#310 ends the test warning clip playing now (Stop / We're safe of a test alarm)"""
        with self._test_lock:
            if self._test_stop is not None:
                self._test_stop.set()
                self._test_stop = None

    def _stream_clip(self, camera_id: int, path: Path, stop: Optional[threading.Event] = None) -> bool:
        pcm = self.decode_to_pcm16k(path)
        if not pcm:
            logger.warning(f"alarm warning clip could not be decoded: {path.name}")
            return False
        if stop is not None and stop.is_set():
            return False
        token, status = self._talk_start(camera_id)
        if not token:
            logger.info(f"camera {camera_id} cannot play warning clip {path.name} (status {status})")
            return False

        def chunks():
            for i in range(0, len(pcm), CHUNK_BYTES):
                if stop is not None and stop.is_set():
                    return      # the end of the audio ends the talk: the camera stops playing
                yield pcm[i:i + CHUNK_BYTES]

        ok = self._talk_send(token, chunks())
        if not ok:
            logger.warning(f"camera {camera_id} warning clip stream failed for {path.name}")
        return ok

    @classmethod
    def decode_to_pcm16k(cls, path: Path) -> bytes:
        """decodes a wav (natively) or any audio file (via ffmpeg, or without ffmpeg via soundfile: mp3, flac, ogg ...)
        into 16 kHz 16-bit signed LE mono PCM"""
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg:
            try:
                proc = subprocess.run(
                    [ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(path),
                     "-f", "s16le", "-acodec", "pcm_s16le", "-ac", "1", "-ar", str(TARGET_RATE), "pipe:1"],
                    capture_output=True,
                    timeout=30,
                )
                if proc.returncode == 0 and proc.stdout:
                    return proc.stdout
            except Exception as e:
                logger.debug(f"ffmpeg decode of {path.name} failed, falling back to wave: {e!r}")
        if path.suffix.lower() == ".wav":
            return cls._decode_wav_pcm(path.read_bytes())
        return cls._decode_with_soundfile(path)

    @classmethod
    def _decode_with_soundfile(cls, path: Path) -> bytes:
        """#310 mp3, flac, ogg ... without ffmpeg (the hub image has none): soundfile (libsndfile) decodes them into a
        16-bit wav in memory, then the wav path mixes down and resamples"""
        try:
            import soundfile as sf
            data, rate = sf.read(str(path), dtype="int16", always_2d=True)
        except Exception as e:
            logger.debug(f"soundfile decode of {path.name} failed: {e!r}")
            return b""
        if data.size == 0 or rate <= 0:
            return b""
        buf = io.BytesIO()
        try:
            with wave.open(buf, "wb") as wf:
                wf.setnchannels(int(data.shape[1]))
                wf.setsampwidth(2)
                wf.setframerate(int(rate))
                wf.writeframes(data.astype("<i2").tobytes())
        except Exception:
            return b""
        return cls._decode_wav_pcm(buf.getvalue())

    @staticmethod
    def _decode_wav_pcm(data: bytes) -> bytes:
        try:
            with wave.open(io.BytesIO(data), "rb") as wf:
                channels = wf.getnchannels()
                width = wf.getsampwidth()
                rate = wf.getframerate()
                frames = wf.readframes(wf.getnframes())
        except Exception:
            return b""
        if width != 2 or channels < 1 or rate <= 0 or not frames:
            return b""
        sample_count = len(frames) // (2 * channels)
        if sample_count == 0:
            return b""
        samples = struct.unpack(f"<{sample_count * channels}h", frames[:sample_count * channels * 2])
        if channels > 1:
            mono = [int(sum(samples[i:i + channels]) / channels) for i in range(0, len(samples), channels)]
        else:
            mono = list(samples)
        if rate != TARGET_RATE:
            out_len = max(1, int(round(len(mono) * TARGET_RATE / rate)))
            resampled = [mono[min(len(mono) - 1, int(i * rate / TARGET_RATE))] for i in range(out_len)]
            mono = resampled
        return struct.pack(f"<{len(mono)}h", *mono)
