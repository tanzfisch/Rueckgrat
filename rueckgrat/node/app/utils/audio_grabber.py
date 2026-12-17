import shutil

import numpy as np

from .frame_grabber import FrameGrabber


class AudioGrabber(FrameGrabber):
    """#273 the sound the AudioDetector listens to: one ffmpeg per listened camera reads the camera's audio from go2rtc's
    own RTSP server on loopback (?audio of the stream the FrameGrabber reads the video of: go2rtc's one connection to the
    camera serves it too) and writes it as 16 kHz mono 16 bit PCM to its stdout. chunks() gives the last WINDOW_SECONDS of
    it every HOP_SECONDS. a camera without a microphone: ffmpeg ends at once"""

    RATE = 16000
    WINDOW_SECONDS = 2.0
    HOP_SECONDS = 1.0

    def __init__(self, video_url: str, ffmpeg: str = "ffmpeg", popen=None):
        kwargs = {"popen": popen} if popen is not None else {}
        super().__init__(self.audio_url(video_url), ffmpeg=ffmpeg, **kwargs)
        self._hop = b""

    def hop(self) -> bytes:
        """#301 the PCM that came with the last chunk (HOP_SECONDS of it), for the clips"""
        return self._hop

    @staticmethod
    def audio_url(video_url: str) -> str:
        """go2rtc's loopback url of the same stream, its audio only"""
        base, _, _ = video_url.partition("?")
        return f"{base}?audio"

    def command(self) -> list[str]:
        return [shutil.which(self._ffmpeg) or self._ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
                "-rtsp_transport", "tcp", "-i", self._source_url, "-vn", "-ac", "1", "-ar", str(self.RATE),
                "-f", "s16le", "pipe:1"]

    def chunks(self):
        """the sound as float32 -1..1: the last WINDOW_SECONDS (fewer at the start) every HOP_SECONDS, until ffmpeg
        ends. blocks, for one thread"""
        if self._process is None:
            return
        window, hop = int(self.RATE * self.WINDOW_SECONDS) * 2, int(self.RATE * self.HOP_SECONDS) * 2
        buffer, pending = bytearray(), bytearray()
        stdout = self._process.stdout
        while True:
            chunk = stdout.read1(self.CHUNK)
            if not chunk:
                return
            pending += chunk
            while len(pending) >= hop:          # a hop at a time, also when ffmpeg wrote several at once
                self._hop = bytes(pending[:hop])
                buffer += self._hop
                del pending[:hop]
                del buffer[:max(0, len(buffer) - window)]
                yield np.frombuffer(bytes(buffer), dtype="<i2").astype(np.float32) / 32768.0
