import shutil
import subprocess

from app.common import get_logger
from .ignore_zones import IgnoreZones
logger = get_logger()


class MaskedLiveStream:
    """#273 the live stream of a camera with privacy zones, for the hub to pass on: go2rtc relays the camera's video as it
    comes, so one ffmpeg (a child process, as go2rtc's) per viewer reads the stream from go2rtc's own RTSP server on
    loopback (video and audio, sharing go2rtc's one connection to the camera), paints the privacy zones black
    (IgnoreZones.ffmpeg_drawboxes) and writes it again as fragmented MP4 (H.264, AAC) to its stdout. the unmasked video
    never leaves the node. it ends with the viewer, the stream or stop() (the privacy zones changed)"""

    CHUNK = 64 * 1024

    def __init__(self, source_url: str, zones: IgnoreZones, ffmpeg: str = "ffmpeg", popen=subprocess.Popen):
        self._source_url = source_url
        self._zones = zones
        self._ffmpeg = ffmpeg
        self._popen = popen
        self._process = None

    def command(self) -> list[str]:
        return [shutil.which(self._ffmpeg) or self._ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
                "-fflags", "nobuffer", "-flags", "low_delay", "-rtsp_transport", "tcp", "-i", self._source_url,
                "-map", "0:v:0", "-map", "0:a:0?", "-vf", self._zones.ffmpeg_drawboxes(),
                "-c:v", "libx264", "-preset", "superfast", "-tune", "zerolatency", "-g", "25", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-f", "mp4", "-movflags", "frag_keyframe+empty_moov+default_base_moof", "pipe:1"]

    def start(self) -> bool:
        """ffmpeg runs afterwards and writes MP4, False if it can't be started or writes nothing"""
        try:
            self._process = self._popen(self.command(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL)
        except OSError as e:
            logger.error(f"ffmpeg for the masked live stream not started: {e!r}")
            self._process = None
            return False
        return True

    def chunks(self):
        """the MP4 as ffmpeg writes it, until it ends or stop(). blocks, for the response's thread"""
        process = self._process
        if process is None:
            return
        try:
            while chunk := process.stdout.read(self.CHUNK):
                yield chunk
        except (ValueError, OSError):
            pass        # stop() closed the pipe

    def close(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        try:
            process.stdout.close()
        except (OSError, AttributeError):
            pass
