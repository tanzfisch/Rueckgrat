import shutil
import subprocess

from app.common import get_logger
logger = get_logger()


class FrameGrabber:
    """#273 the frames the camera detection looks at: one ffmpeg (a child process, as go2rtc's) per camera reads the
    camera's stream from go2rtc's own RTSP server on loopback (Go2rtcProcess.rtsp_url), so the camera sees no
    connection of its own for it: go2rtc's one connection serves the viewers and this. ffmpeg decodes the video only,
    drops all but FPS frames a second (#302: 5, the clips record 5 a second), makes them at most WIDTH wide and writes them as JPEGs to its stdout (image2pipe),
    which frames() cuts apart at their end markers (the MJPEG encoder escapes 0xFF in the data, so FF D9 is an end)"""

    FPS = 5
    WIDTH = 640
    CHUNK = 64 * 1024
    MAX_BUFFER = 8 * 1024 * 1024    # a stdout without an end marker this long is no JPEG stream

    def __init__(self, source_url: str, fps: float = FPS, width: int = WIDTH, ffmpeg: str = "ffmpeg", popen=subprocess.Popen):
        self._source_url = source_url
        self._fps = fps
        self._width = width
        self._ffmpeg = ffmpeg
        self._popen = popen
        self._process = None

    def source_url(self) -> str:
        return self._source_url

    def fps(self) -> float:
        return self._fps

    def set_fps(self, fps: float) -> bool:
        """#302 frames a second from now on. True when it changed while ffmpeg ran: it is stopped then, and started
        again with the new rate (the next start)"""
        if fps == self._fps:
            return False
        self._fps = fps
        running = self.running()
        if running:
            self.stop()
        return running

    def command(self) -> list[str]:
        return [shutil.which(self._ffmpeg) or self._ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
                "-fflags", "nobuffer", "-flags", "low_delay", "-rtsp_transport", "tcp", "-i", self._source_url,
                "-an", "-vf", f"fps={self._fps:g},scale=w='min({self._width},iw)':h=-2", "-q:v", "5",
                "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1"]

    def start(self) -> bool:
        """ffmpeg runs afterwards, False if it can't be started (no ffmpeg)"""
        if self.running():
            return True
        try:
            self._process = self._popen(self.command(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL)
            return True
        except OSError as e:
            logger.error(f"ffmpeg for the camera detection not started: {e!r}")
            self._process = None
            return False

    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def stop(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(5)

    def frames(self):
        """the JPEGs as ffmpeg writes them, until it ends (the stream ended, stop()). blocks, for one thread"""
        if self._process is None:
            return
        buffer = bytearray()
        stdout = self._process.stdout
        while True:
            chunk = stdout.read1(self.CHUNK)      # what is there, without waiting for CHUNK bytes
            if not chunk:
                return
            buffer += chunk
            yield from self.split(buffer)
            if len(buffer) > self.MAX_BUFFER:
                logger.error("ffmpeg writes no JPEGs, the camera detection stops reading")
                return

    @staticmethod
    def split(buffer: bytearray) -> list[bytes]:
        """the complete JPEGs at the start of buffer, taken out of it (what comes before a start marker is dropped)"""
        images = []
        while True:
            start = buffer.find(b"\xff\xd8")
            if start < 0:
                del buffer[:-1 if buffer.endswith(b"\xff") else len(buffer)]     # a start marker may be cut in two
                return images
            end = buffer.find(b"\xff\xd9", start + 2)
            if end < 0:
                del buffer[:start]
                return images
            images.append(bytes(buffer[start:end + 2]))
            del buffer[:end + 2]
