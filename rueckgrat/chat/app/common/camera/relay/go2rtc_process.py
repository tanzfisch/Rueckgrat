import json
import os
import shutil
import subprocess
import time

import requests

from app.common import get_logger
logger = get_logger()


class Go2rtcProcess:
    """an unmodified go2rtc binary as a child process. its config is passed inline (-c with json): no config file, so
    go2rtc can't write the streams and their credentials to disk. only its http api listens, on loopback (the node's
    endpoints pass its MP4 on); its own RTSP server listens on loopback only (ffmpeg sources use it), its WebRTC, RTMP and SRTP servers are off. its output is dropped, it could
    name a stream's source"""

    # push-to-talk audio (Go2rtcRelay.play_audio) as ffmpeg reads it: raw PCM, 16 bit little endian, mono, 16 kHz (what
    # the apps record, AudioStreamer), no header, so ffmpeg starts at once instead of probing the input
    TALK_INPUT = "-fflags nobuffer -flags low_delay -probesize 32 -analyzeduration 0 -f s16le -ar 16000 -ac 1 -i {input}"

    RTSP_PORT = 8554    # go2rtc's own RTSP server, loopback only (config)

    def __init__(self, binary: str = "go2rtc", api_port: int = 1984, popen=subprocess.Popen):
        self._binary = binary
        self._api_port = api_port
        self._popen = popen
        self._process = None

    def api_url(self) -> str:
        return f"http://127.0.0.1:{self._api_port}"

    def rtsp_url(self, name: str) -> str:
        """#273 the stream name from go2rtc's own RTSP server on loopback, its video only (?video): a reader there shares
        go2rtc's one connection to the camera with the viewers (the detection's FrameGrabber)"""
        return f"rtsp://127.0.0.1:{self.RTSP_PORT}/{name}?video"

    def config(self) -> str:
        return json.dumps({
            "api": {"listen": f"127.0.0.1:{self._api_port}"},
            # loopback only: ffmpeg sources (audio to AAC) hand their output to go2rtc over its own RTSP server
            "rtsp": {"listen": f"127.0.0.1:{self.RTSP_PORT}"},
            "webrtc": {"listen": ""},
            "rtmp": {"listen": ""},
            "srtp": {"listen": ""},
            "log": {"level": "error"},
            "ffmpeg": {"talk": self.TALK_INPUT},     # an input template, ffmpeg sources pick it with #input=talk
        })

    def binary(self) -> str | None:
        """the binary's path: the configured path, else go2rtc on the PATH. None if there is none"""
        if os.path.isfile(self._binary) and os.access(self._binary, os.X_OK):
            return self._binary
        return shutil.which(self._binary)

    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def start(self, ready_seconds: float = 10.0) -> bool:
        """starts go2rtc if it does not run and waits until its api answers. False if it could not be started"""
        if self.running():
            return True
        binary = self.binary()
        if binary is None:
            logger.error(f"go2rtc not found ({self._binary}), set GO2RTC_BIN or put it on the PATH")
            return False
        self._process = self._popen([binary, "-c", self.config()], stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + ready_seconds
        while time.monotonic() < deadline:
            if not self.running():
                logger.error("go2rtc stopped right after its start")
                return False
            try:
                if requests.get(f"{self.api_url()}/api", timeout=1).status_code == 200:
                    logger.info(f"go2rtc runs, api at {self.api_url()}")
                    return True
            except requests.RequestException:
                pass
            time.sleep(0.2)
        logger.error("go2rtc's api did not answer in time")
        self.stop()
        return False

    def stop(self) -> None:
        if self._process is None:
            return
        if self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(5)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait(5)
        self._process = None
