from urllib.parse import quote

import requests

from app.common import get_logger
from .relay import Relay
logger = get_logger()


class Go2rtcRelay(Relay):
    """go2rtc's streams through its http api (/api/streams). go2rtc runs without a config file (Go2rtcProcess), so the
    streams with their credentials stay in its memory: it answers an added stream with 400 "config file disabled" (it
    could not save it), which is fine, whether the stream is there is read back. go2rtc masks the credentials in what
    it lists, so the sources of the last sync are kept here to see what changed"""

    # a second source: the audio of this stream itself, from go2rtc's own RTSP server, as AAC (MP4 has no G.711).
    # it opens no second connection to the camera, and ffmpeg hands it over a pipe (an rtsp url as input makes
    # go2rtc wait for ffmpeg to publish over RTSP, which held the MP4 back for seconds or, with the C100, for good)
    AUDIO_SOURCE = "ffmpeg:{name}#audio=aac"
    # push-to-talk: go2rtc's ffmpeg reads the raw PCM at url (the input template "talk", Go2rtcProcess) and, with
    # audio=auto, encodes it to what the camera's backchannel takes (PCMA, PCMU, L16, AAC or Opus)
    TALK_SOURCE = "ffmpeg:{url}#input=talk#audio=auto"
    PLAY_TIMEOUT = 20       # seconds: go2rtc connects to the camera (and tries again without the backchannel) before it answers

    def __init__(self, api_url: str, timeout: float = 5.0):
        self._api_url = api_url.rstrip("/")
        self._timeout = timeout
        self._synced: dict[str, list[str]] = {}

    @classmethod
    def sources(cls, name: str, url: str) -> list[str]:
        """what go2rtc gets for the camera stream name: the stream itself (video and audio as the camera sends them)
        and, for listening, its audio as AAC. go2rtc starts the second one only while a viewer needs AAC, takes the
        video from the stream itself and, for a camera without audio, drops the second source right away"""
        return [url, cls.AUDIO_SOURCE.format(name=name)]

    def sync(self, sources: dict) -> bool:
        """sources {name: url} or {name: [source, ...]}"""
        sources = {name: [source] if isinstance(source, str) else list(source) for name, source in sources.items()}
        present = self._names()
        if present is None:
            return False
        for name in present - set(sources):
            self._request("DELETE", {"src": name})
        for name, source in sources.items():
            if name in present and self._synced.get(name) == source:
                continue
            if name in present:
                self._request("DELETE", {"src": name})
            self._request("PUT", [("name", name)] + [("src", s) for s in source])
        self._synced = dict(sources)
        missing = set(sources) - (self._names() or set())
        if missing:
            logger.error(f"go2rtc did not take the stream(s) {', '.join(sorted(missing))}")
        return not missing

    def has(self, name: str) -> bool:
        return name in (self._names() or set())

    def mp4_url(self, name: str) -> str:
        return f"{self._api_url}/api/stream.mp4?src={quote(name)}"

    def frame_url(self, name: str) -> str:
        """#273 one JPEG of the stream name, made by go2rtc from what it relays anyway: no connection to the camera of its
        own while the stream is watched (or read by the detection), else go2rtc's one connection for this frame"""
        return f"{self._api_url}/api/frame.jpeg?src={quote(name)}"

    def frame(self, name: str, timeout: float = 10.0) -> bytes | None:
        """the JPEG at frame_url (go2rtc waits for the next key frame), None if go2rtc has none"""
        try:
            response = requests.get(self.frame_url(name), timeout=timeout)
            if response.status_code == 200 and response.content.startswith(b"\xff\xd8"):
                return response.content
            logger.debug(f"go2rtc frame of {name}: {response.status_code}")
        except requests.RequestException as e:
            logger.debug(f"go2rtc frame of {name} failed: {type(e).__name__}")
        return None

    def play_audio(self, name: str, url: str) -> bool:
        """the audio at url to the camera's speaker through its RTSP backchannel (ONVIF Profile T): go2rtc connects to
        the camera of the stream name, asking for the backchannel, and answers at once, 500 "can't find consumer" if the
        camera offers none. name is best a stream nobody watches (CameraRelay's talk stream): go2rtc then opens a session
        for this audio alone and closes it a second after the audio at url ended"""
        return self._request("POST", {"dst": name, "src": self.TALK_SOURCE.format(url=url)}, self.PLAY_TIMEOUT) == 200

    def _names(self) -> set[str] | None:
        try:
            response = requests.get(f"{self._api_url}/api/streams", timeout=self._timeout)
            if response.status_code == 200:
                return set((response.json() or {}).keys())
            logger.error(f"go2rtc streams: {response.status_code}")
        except (requests.RequestException, ValueError) as e:
            logger.error(f"go2rtc not reachable: {type(e).__name__}")
        return None

    def _request(self, method: str, params: dict, timeout: float | None = None) -> int | None:
        """go2rtc's status code, None if it can't be reached. never logs params (the sources hold credentials)"""
        try:
            return requests.request(method, f"{self._api_url}/api/streams", params=params,
                                    timeout=timeout or self._timeout).status_code
        except requests.RequestException as e:
            logger.error(f"go2rtc {method} failed: {type(e).__name__}")
        return None
