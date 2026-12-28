import threading
import time
import uuid
from collections import OrderedDict
from typing import Callable

from app.common import get_logger
from .audio_detector import AudioDetector
from .audio_grabber import AudioGrabber
from .camera_event import CameraEvent
from .camera_watch import CameraWatch
from .detection_models import DetectionModels
from .detection_settings import DetectionSettings
from .face_detector import FaceDetector
from .feed_check import FeedCheck
from .fire_detector import FireDetector
from .fire_net import FireNet
from .frame_grabber import FrameGrabber
from .person_detector import PersonDetector
logger = get_logger()


class CameraDetector:
    """#273 movement, people and faces on the relayed cameras, on this node's cpu: one CameraWatch per camera (its
    thread, its ffmpeg reading go2rtc's loopback RTSP, never the camera), the PersonDetector and FaceDetector shared by
    all of them. the events are kept here, the last RING of them, until the hub has fetched them: the hub asks for what
    changed since the revision it saw (events_since) and stores them. boot tells the hub this node started anew (its
    revisions begin at 0 again). the CameraRelay owns it and tells it which cameras to watch (sync). the clips of the
    events the hub fetches chunk by chunk as they are sealed (clip, CameraEvent.clip_chunk), each forgotten once fetched,
    only the newest CLIP_CHUNKS of all events are kept (the hub may be away a while).
    a watchdog thread asks every watch once a WATCHDOG_SECONDS whether its stream still sends (CameraWatch.tick).
    #273 the AudioDetector is shared by all watches too (its model the registry's camera-audio, installed when a camera
    is first listened to), each watch reads its camera's sound with an AudioGrabber of its own.
    #296 the FireNet is shared too (its model the registry's camera-fire), each watch has a FireDetector of its own on it"""

    RING = 500
    WATCHDOG_SECONDS = 5.0
    CLIP_CHUNKS = 30        # the newest sealed chunks of the clips kept for the hub (at most MAX_CLIP_FRAMES small JPEGs each)

    def __init__(self, rtsp_url: Callable[[str], str], sharp_frame: Callable[[str], bytes | None],
                 models: DetectionModels | None = None, person: PersonDetector | None = None,
                 face: FaceDetector | None = None, grabber=FrameGrabber, clock=time.time, start_threads: bool = True,
                 audio: AudioDetector | None = None, audio_grabber=AudioGrabber, fire: FireNet | None = None):
        """rtsp_url: a go2rtc stream's loopback url (Go2rtcProcess.rtsp_url), sharp_frame: a camera's main stream frame
        (CameraRelay.frame) for the faces. grabber, audio_grabber, clock, start_threads: for tests"""
        self._rtsp_url = rtsp_url
        self._sharp_frame = sharp_frame
        person_models = models or DetectionModels(registry_name=DetectionModels.person_model())
        face_models = models or DetectionModels(registry_name=DetectionModels.FACES_REGISTRY_NAME)
        self._person = person or PersonDetector(person_models)
        self._face = face or FaceDetector(face_models)
        self._audio = audio or AudioDetector(DetectionModels(registry_name=AudioDetector.REGISTRY_NAME))
        self._fire = fire or FireNet(DetectionModels(registry_name=FireNet.REGISTRY_NAME))
        self._audio_grabber = audio_grabber
        self._grabber = grabber
        self._clock = clock
        self._start_threads = start_threads
        self._watches: dict[str, CameraWatch] = {}
        self._events: "OrderedDict[str, CameraEvent]" = OrderedDict()
        self._revision = 0
        self._boot = uuid.uuid4().hex
        self._lock = threading.Lock()
        self._stopped = threading.Event()
        self._watchdog: threading.Thread | None = None

    def sync(self, cameras: dict[str, str], feeds: dict[str, dict] | None = None,
             detection: dict[str, dict] | None = None) -> None:
        """the cameras to watch {camera name: the go2rtc stream to read}, all of them each time: new ones start, gone
        ones (or ones on another stream) stop. feeds: {camera name: {enabled, black_threshold}} what the hub wants of
        the camera's feed (CameraWatch.set_feed), detection: {camera name: DetectionSettings.from_dict's} what it wants
        detected, none given: the defaults"""
        for name in list(self._watches):
            watch = self._watches[name]
            if cameras.get(name) is None or watch.source_url() != self._rtsp_url(cameras[name]):
                self._watches.pop(name).stop()
        for name, stream in cameras.items():
            if name not in self._watches:
                url = self._rtsp_url(stream)
                watch = CameraWatch(name, self._grabber(url), self, clock=self._clock, audio=self._audio_grabber(url))
                self._watches[name] = watch
                if self._start_threads:
                    watch.start()
        for name, watch in self._watches.items():
            feed = (feeds or {}).get(name) or {}
            watch.set_feed(bool(feed.get("enabled", True)), int(feed.get("black_threshold", FeedCheck.DEFAULT_THRESHOLD)))
            watch.set_settings(DetectionSettings.from_dict((detection or {}).get(name)))
        if self._start_threads and self._watchdog is None:
            self._watchdog = threading.Thread(target=self._run_watchdog, name="detect-watchdog", daemon=True)
            self._watchdog.start()
        if cameras:
            logger.info(f"camera detection watches {len(cameras)} camera(s)")

    def fire_detector(self) -> FireDetector:
        """a new watch's FireDetector, on the shared FireNet"""
        return FireDetector(self._fire)

    def watched(self) -> list[str]:
        return sorted(self._watches)

    def watch(self, name: str) -> CameraWatch | None:
        return self._watches.get(name)

    def stop(self) -> None:
        self._stopped.set()
        for watch in self._watches.values():
            watch.stop()
        self._watches.clear()

    def _run_watchdog(self) -> None:
        while not self._stopped.wait(self.WATCHDOG_SECONDS):
            for watch in list(self._watches.values()):
                watch.tick(self._clock())

    def publish(self, event: CameraEvent) -> None:
        """an event is new or changed (CameraWatch): it gets the next revision. the oldest ended ones go past RING"""
        with self._lock:
            self._revision += 1
            event.set_revision(self._revision)
            self._events[event.uid()] = event
            self._events.move_to_end(event.uid())
            while len(self._events) > self.RING:
                self._events.popitem(last=False)
            kept = self.CLIP_CHUNKS
            for newer in reversed(self._events.values()):
                kept -= newer.keep_chunks(kept)

    def clip(self, uid: str, chunk: int | None = None) -> dict | None:
        """a sealed chunk of an event's clip (CameraEvent.clip_chunk), None for an unknown event or chunk (not sealed yet,
        forgotten). chunk given: the hub stores it now, it is forgotten here. None: the oldest one kept (a hub from
        before the chunks fetches the clip once it is complete, without a number), it stays"""
        with self._lock:
            event = self._events.get(uid)
            found = event.clip_chunk(chunk) if event is not None else None
            if found is not None and chunk is not None:
                event.drop_chunk(chunk)
            return found

    def events_since(self, revision: int) -> dict:
        """what changed after revision: {"boot", "revision" (the latest), "events": [CameraEvent.to_dict]}, oldest
        change first"""
        with self._lock:
            events = [event.to_dict() for event in self._events.values() if event.revision() > revision]
            return {"boot": self._boot, "revision": self._revision, "events": events}

    def live_detections(self) -> dict:
        """what the detection found last on each watched camera, for the live view:
        {"cameras": {camera name: {"boxes": [{kind, label, box, score}]}}}, the faces with their
        embedding (the hub names them)"""
        now = self._clock()
        cameras = {}
        for name, watch in list(self._watches.items()):
            cameras[name] = {"boxes": watch.live_boxes(now)}
        return {"cameras": cameras}

    def person_detector(self) -> PersonDetector:
        return self._person

    def face_detector(self) -> FaceDetector:
        return self._face

    def audio_detector(self) -> AudioDetector:
        return self._audio

    def sharp_frame(self, camera: str) -> bytes | None:
        try:
            return self._sharp_frame(camera)
        except Exception as e:
            logger.debug(f"no sharp frame of {camera}: {e!r}")
            return None
