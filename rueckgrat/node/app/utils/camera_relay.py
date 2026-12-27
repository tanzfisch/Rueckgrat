import asyncio
import os
import threading

import requests

from app.common import get_logger
from app.common.camera import Camera, CameraCredentials, CameraStream
from app.common.camera.onvif_client import OnvifClient
from app.common.camera.discovery import DiscoveryManager
from app.common.camera.http_snapshot import HttpSnapshot
from app.common.camera.relay import Go2rtcProcess, Go2rtcRelay
from app.common.camera.stream_resolver import StreamResolver
from .ignore_zones import IgnoreZones
from .masked_live_stream import MaskedLiveStream
from .talk_session import TalkSession
logger = get_logger()

GO2RTC_BIN = os.getenv("GO2RTC_BIN", "go2rtc")
GO2RTC_API_PORT = int(os.getenv("GO2RTC_API_PORT", "1984"))
RELAYED = (CameraStream.MAIN, CameraStream.SUB)     # the kinds go2rtc relays, the snapshot is fetched here
TALK = "talk"       # go2rtc's stream for push-to-talk: the main stream's url again, nobody watches it (see start_talk)
NODE_PORT = int(os.getenv("NODE_PORT", "7346"))     # go2rtc reads the push-to-talk audio from this node over loopback
DETECTION = os.getenv("CAMERA_DETECTION", "true") == "true"     # #273 movement, people and faces (CameraDetector)


class CameraRelay:
    """#273 the node's camera_relay module: finds the cameras on its local network (needs the host network for the
    multicast discoveries), resolves their streams and relays them with go2rtc (an unmodified binary, its own process).
    the hub keeps the cameras and their credentials in its db and tells this module which streams to relay (sync); the
    credentials are only in this process's memory and go2rtc's, never on disk"""

    def __init__(self, process: Go2rtcProcess | None = None, discovery: DiscoveryManager | None = None,
                 resolver: StreamResolver | None = None, detector=None):
        """detector: the CameraDetector (tests), else made here when CAMERA_DETECTION is on and its libraries are there"""
        self._process = process or Go2rtcProcess(GO2RTC_BIN, GO2RTC_API_PORT)
        self._relay = Go2rtcRelay(self._process.api_url())
        self._discovery = discovery or DiscoveryManager()
        self._resolver = resolver or StreamResolver()
        self._snapshots: dict[str, tuple[str, CameraCredentials]] = {}    # camera name -> (snapshot url, credentials)
        self._sources: dict[str, str] = {}                                  # the last sync, go2rtc gets it again after a restart
        self._talks: dict[str, TalkSession] = {}                            # token -> push-to-talk session, one per camera
        self._zooms: dict[str, float] = {}                                  # #309 camera (uid or host) -> where its continuous zoom was left
        self._zoom_locks: dict[str, threading.Lock] = {}                    # #309 one zoom move per camera at a time
        self._zoom_locks_lock = threading.Lock()
        self._zones: dict[str, IgnoreZones] = {}                            # camera name -> its ignore zones (the last sync)
        self._live: dict[str, set] = {}                                      # camera name -> its open live streams (close())
        self._detector = detector if detector is not None else self._make_detector()

    def preload(self) -> None:
        if not self._process.start():
            raise RuntimeError("go2rtc could not be started")

    def ready(self) -> bool:
        """go2rtc runs (the hub asks every 30 s, a stopped go2rtc is started again then)"""
        return self._running()

    def stop(self) -> None:
        for live in self._live.values():
            for stream in list(live):
                stream.close()
        self._live = {}
        if self._detector is not None:
            self._detector.stop()
        self._process.stop()

    def detector(self):
        """#273 the CameraDetector, None when the detection is off (CAMERA_DETECTION) or numpy / OpenCV are missing"""
        return self._detector

    def events_since(self, revision: int) -> dict:
        """#273 the detection's events changed after revision (CameraDetector.events_since), none without detection"""
        if self._detector is None:
            return {"boot": "", "revision": 0, "events": [], "detection": False}
        return {**self._detector.events_since(revision), "detection": True}

    def live_detections(self) -> dict:
        """what the detection found last on each camera (CameraDetector.live_detections), none without detection"""
        if self._detector is None:
            return {"cameras": {}, "detection": False}
        return {**self._detector.live_detections(), "detection": True}

    def event_clip(self, uid: str, chunk: int | None = None) -> dict | None:
        """#273 a sealed chunk of an event's clip with its sound (CameraDetector.clip), None without detection or for an
        unknown one"""
        return self._detector.clip(uid, chunk) if self._detector is not None else None

    def scan(self, timeout: float) -> list[dict]:
        """the cameras on the local network now (Camera.to_dict), all discoverers at once"""
        return [camera.to_dict() for camera in asyncio.run(self._discovery.scan(timeout))]

    def resolve(self, camera: dict, username: str = "", password: str = "") -> list[dict]:
        """the streams of camera (Camera.to_dict) with the camera's login (CameraStream.to_dict, without credentials)"""
        return [stream.to_dict() for stream in self._resolver.resolve(Camera.from_dict(camera), CameraCredentials(username, password))]

    def info(self, camera: dict, username: str = "", password: str = "", streams: list[dict] | None = None) -> dict:
        """what camera (Camera.to_dict) tells about itself, with the camera's login (StreamResolver.info): its ONVIF
        device information, profiles, video sources, services and MAC, and its streams (streams: the ones resolve found,
        [CameraStream.to_dict], else resolved here). {} if it tells nothing"""
        found, login = Camera.from_dict(camera), CameraCredentials(username, password)
        if streams is None:
            streams = [stream.to_dict() for stream in self._resolver.resolve(found, login)]
        return self._resolver.info(found, login, streams)

    def zoom(self, camera: dict, username: str = "", password: str = "", direction: str = "",
             position: float | None = None) -> dict | None:
        """#309 the zoom of camera (Camera.to_dict) with the camera's login: where it is (direction "" and no position),
        or moved in or out a step, or to position (0.0 wide to 1.0 tele). {"supported", "position"} (OnvifClient.zoom).
        a camera with only continuous zoom (a Reolink P437) does not tell where its zoom is: this relay remembers where
        it left it (_zooms), so a later position starts from there. None if the camera has no ONVIF (only ONVIF moves a
        zoom)"""
        found = Camera.from_dict(camera)
        if not found.onvif_url():
            return None
        key = found.uid()
        with self._zoom_lock(key):
            client = OnvifClient(found.onvif_url(), CameraCredentials(username, password))
            if not direction and position is None:
                answer = client.zoom()
            else:
                answer = client.set_zoom(direction, position, self._zooms.get(key))
            if answer["supported"] and answer["position"] is not None:
                self._zooms[key] = answer["position"]
            elif answer["supported"] and key in self._zooms and (direction or position is not None):
                del self._zooms[key]        # a move failed: where it is now is unknown
            elif answer["supported"]:
                answer = {**answer, "position": self._zooms.get(key)}
            return answer

    def deterrence(self, camera: dict, username: str = "", password: str = "",
                   spotlight: bool = False, siren: bool = False, active: bool = True) -> dict | None:
        """#310 triggers or stops the camera's spotlight/floodlight or integrated siren via ONVIF / vendor command.
        None if the camera has no ONVIF url"""
        found = Camera.from_dict(camera)
        if not found.onvif_url():
            return None
        client = OnvifClient(found.onvif_url(), CameraCredentials(username, password))
        return client.trigger_deterrence(spotlight=spotlight, siren=siren, active=active, camera=camera)

    def flip(self, camera: dict, username: str = "", password: str = "", flipped: bool | None = None) -> dict | None:
        """whether camera (Camera.to_dict) turns its picture by 180 degrees itself (mounted upside down), set so first if
        flipped is given, through the CameraFlip of the camera's vendor or ONVIF, with the camera's login.
        {"supported", "flipped", "detail"}. None if the camera has no ONVIF url"""
        found = Camera.from_dict(camera)
        if not found.onvif_url():
            return None
        client = OnvifClient(found.onvif_url(), CameraCredentials(username, password))
        return client.flip_upside_down(flipped, camera)

    def privacy(self, camera: dict, username: str = "", password: str = "", cloud_password: str = "",
                privacy: bool | None = None) -> dict:
        """whether camera (Camera.to_dict) has its privacy mode on, set so first if privacy is given, through the
        CameraPrivacy of the camera's vendor, with the camera's login (and its TP-Link cloud password, if stored).
        {"supported", "privacy", "detail"}. a camera whose vendor has no privacy mode is not supported"""
        from app.common.camera.camera_privacies import CameraPrivacies
        found = Camera.from_dict(camera)
        onvif = OnvifClient(found.onvif_url(), CameraCredentials(username, password)) if found.onvif_url() else None
        control = CameraPrivacies.for_camera(camera, onvif, username, password, cloud_password)
        if control is None:
            return {"supported": False, "privacy": None, "detail": "the camera has no privacy mode"}
        try:
            state = control.get_privacy_mode() if privacy is None else control.set_privacy_mode(bool(privacy))
        except Exception as e:
            logger.debug(f"privacy mode of {found.host()} failed: {type(e).__name__}")
            state = None
        if state is None:
            return {"supported": False, "privacy": None,
                    "detail": control.detail() or "the camera did not switch its privacy mode as asked"}
        return {"supported": True, "privacy": state, "detail": ""}

    def _zoom_lock(self, key: str) -> threading.Lock:
        with self._zoom_locks_lock:
            return self._zoom_locks.setdefault(key, threading.Lock())

    def sync(self, cameras: list[dict]) -> bool:
        """the cameras to relay, all of them each time: [{name, username, password, streams: {kind: url}, detect, feed: {enabled, black_threshold},
        detection: {detectors, audio, zones}}]. go2rtc
        gets a stream "<name>_<kind>" for the main and sub stream and "<name>_talk" for push-to-talk (start_talk), the
        snapshot urls are kept here. the detection watches every camera (its sub stream, else its main) unless detect is
        false, its feed as feed says and what to detect as detection says (CameraDetector.sync)"""
        sources, snapshots, watched, feeds, detection, zones = {}, {}, {}, {}, {}, {}
        for camera in cameras:
            credentials = CameraCredentials(camera.get("username", ""), camera.get("password", ""))
            zones[camera["name"]] = IgnoreZones((camera.get("detection") or {}).get("zones"))
            streams = camera.get("streams") or {}
            for kind in RELAYED:
                if streams.get(kind):
                    name = self.stream_name(camera["name"], kind)
                    sources[name] = Go2rtcRelay.sources(name, credentials.apply_to(streams[kind]))
            if streams.get(CameraStream.MAIN):
                sources[self.stream_name(camera["name"], TALK)] = credentials.apply_to(streams[CameraStream.MAIN])
            if streams.get(CameraStream.SNAPSHOT):
                snapshots[camera["name"]] = (streams[CameraStream.SNAPSHOT], credentials)
            kind = next((k for k in (CameraStream.SUB, CameraStream.MAIN) if streams.get(k)), None)
            if kind and camera.get("detect", True):
                watched[camera["name"]] = self.stream_name(camera["name"], kind)
                feeds[camera["name"]] = camera.get("feed") or {}
                detection[camera["name"]] = camera.get("detection") or {}
        self._sources, self._snapshots = sources, snapshots
        self._sync_zones(zones)
        synced = self._running() and self._relay.sync(sources)
        if self._detector is not None:
            self._detector.sync(watched if synced else {}, feeds, detection)
        return synced

    def _sync_zones(self, zones: dict[str, IgnoreZones]) -> None:
        """the cameras' ignore zones of this sync. a camera whose privacy zones changed gets its open live streams closed:
        they showed the privacy zones as they were (unmasked, or with the old boxes)"""
        for name, live in self._live.items():
            if zones.get(name, IgnoreZones()).privacy_boxes() != self._zones.get(name, IgnoreZones()).privacy_boxes():
                for stream in list(live):
                    stream.close()
        self._zones = zones

    def zones(self, name: str) -> IgnoreZones:
        return self._zones.get(name, IgnoreZones())

    def live_stream(self, name: str, kind: str):
        """#273 the camera's live stream as MP4 for the hub to pass on: go2rtc's response, or for a camera with privacy
        zones a MaskedLiveStream that paints them black. it has iter_content(size) or chunks(), and close(). None if the
        stream is not relayed, False if the masked stream could not be started (never the unmasked one instead)"""
        url = self.mp4_url(name, kind)
        if url is None:
            return None
        zones = self.zones(name)
        if zones.masks_pictures():
            source = self._process.rtsp_url(self.stream_name(name, kind)).replace("?video", "?video&audio")
            stream = MaskedLiveStream(source, zones)
            if not stream.start():
                return False
        else:
            try:
                stream = requests.get(url, stream=True, timeout=(5, 30))
            except requests.RequestException as e:
                logger.warning(f"go2rtc live stream of {name}: {type(e).__name__}")
                return False
            if stream.status_code != 200:
                stream.close()
                return False
        self._live.setdefault(name, set()).add(stream)
        return stream

    def close_live_stream(self, name: str, stream) -> None:
        self._live.get(name, set()).discard(stream)
        stream.close()

    def mp4_url(self, name: str, kind: str) -> str | None:
        """where go2rtc plays the camera's stream as MP4, None if it does not relay it"""
        stream = self.stream_name(name, kind)
        if kind not in RELAYED or not self._running() or not self._relay.has(stream):
            return None
        return self._relay.mp4_url(stream)

    def snapshot(self, name: str) -> bytes | None:
        """one still image: from the camera's ONVIF snapshot url, else (none, or it failed) go2rtc's frame of its sub
        stream (frame), which needs no connection to the camera of its own"""
        url, credentials = self._snapshots.get(name, ("", None))
        image = HttpSnapshot(url, credentials).fetch() if url else None
        image = image or self.frame(name, CameraStream.SUB)
        return self.zones(name).black_out_jpeg(image) if image else image      # the privacy zones are black in the live stills too

    def frame(self, name: str, kind: str = CameraStream.MAIN) -> bytes | None:
        """#273 one JPEG of the camera's stream kind (the other one if go2rtc does not relay it) from go2rtc
        (Go2rtcRelay.frame), None if it relays none of them"""
        if not self._running():
            return None
        for candidate in (kind, *(k for k in RELAYED if k != kind)):
            stream = self.stream_name(name, candidate)
            if self._relay.has(stream):
                return self._relay.frame(stream)
        return None

    def start_talk(self, name: str) -> str | None:
        """push-to-talk to the camera's speaker: a session the audio goes through (feed it with talk_session(token),
        stop_talk(token) when it ends), its token. go2rtc plays it on the camera's talk stream, which nobody watches: so
        go2rtc opens an RTSP session with the backchannel for this talk alone (the session of a watched stream keeps a
        backchannel open for good in go2rtc 1.10 and reconnects for the next one) and closes it after the audio ended.
        one talk per camera, a new one ends the one before. None if go2rtc does not relay the camera or it takes no audio"""
        stream = self.stream_name(name, TALK)
        if not self._running() or not self._relay.has(stream):
            return None
        for token in [token for token, session in self._talks.items() if session.stream() == stream]:
            self.stop_talk(token)
        session = TalkSession(stream)
        self._talks[session.token()] = session
        if not self._relay.play_audio(stream, self.talk_url(session.token())):
            self.stop_talk(session.token())
            logger.info(f"camera {name} takes no audio (no RTSP backchannel)")
            return None
        return session.token()

    def talk_session(self, token: str) -> TalkSession | None:
        return self._talks.get(token)

    def stop_talk(self, token: str) -> None:
        """the talk's audio ends: go2rtc's ffmpeg reads the end, go2rtc closes its session with the camera"""
        session = self._talks.pop(token, None)
        if session is not None:
            session.close()

    @staticmethod
    def talk_url(token: str) -> str:
        """where go2rtc's ffmpeg reads the talk's audio: this node's own route, over loopback"""
        return f"http://127.0.0.1:{NODE_PORT}/cameras/talk/{token}"

    @staticmethod
    def stream_name(name: str, kind: str) -> str:
        return f"{name}_{kind}"

    def _make_detector(self):
        if not DETECTION:
            logger.info("camera detection is off (CAMERA_DETECTION)")
            return None
        try:
            from .camera_detector import CameraDetector
        except ImportError as e:
            logger.warning(f"camera detection is off, its libraries are missing: {e}")
            return None
        return CameraDetector(self._process.rtsp_url, self.frame)

    def _running(self) -> bool:
        """go2rtc runs, started again (with the last sync's streams) if it stopped"""
        if self._process.running():
            return True
        logger.warning("go2rtc is not running, starting it again")
        if not self._process.start():
            return False
        self._relay = Go2rtcRelay(self._process.api_url())
        return self._relay.sync(self._sources)
