import io
import threading
import time
from collections import deque

import numpy as np
from PIL import Image

from app.common import get_logger
from .camera_event import CameraEvent
from .clip_audio import ClipAudio
from .detection_settings import DetectionSettings
from .feed_check import FeedCheck
from .fire_detector import FireDetector
from .motion_gate import MotionGate
logger = get_logger()


class CameraWatch:
    """#273 the detection of one camera: its thread reads the camera's frames (FrameGrabber), every frame goes through
    the MotionGate, a moving one opens the camera's event (CameraEvent) or keeps it open. while it moves, at most every
    ANALYSE_SECONDS the PersonDetector looks at the frame and, where it found people, at most every FACE_SECONDS the
    FaceDetector at a sharp frame (the main stream through go2rtc, CameraDetector.sharp_frame; the frame itself if there
    is none). each change goes to the CameraDetector (publish). ffmpeg ending (the stream went, go2rtc restarted) ends
    the open event, it reads again after RESTART_SECONDS.
    the clips (CameraEvent.add_frame): it keeps the frames of the last PRE_ROLL_SECONDS, 5 a second (#302), for the start of
    the next event (seed_clip). every frame goes to the open event and to the ended ones still in their post roll
    (closing), a new event does not wait for them. one whose post roll is over is published once more with its complete
    clip, so the hub fetches it. a long event is published each time a chunk of its clip was sealed (full), so the hub
    fetches that chunk while the event goes on.
    the feed: a camera whose picture is gone is a FEED_INTERRUPTED event: no frame at all, or frames that are black or one
    flat colour (FeedCheck), for FEED_SECONDS (a dropped frame is no event). no frames is noticed by tick (the CameraDetector's
    watchdog calls it: the thread that reads the frames may sit in a blocked read). the event starts when the picture went
    (the last good frame, the first bad one) and ends with the first good frame. whether to look at the feed at all and the
    FeedCheck's threshold come from the hub per camera (set_feed).
    #273 what to detect comes from the hub per camera too (set_settings, DetectionSettings): which detectors run, the
    ignore zones (the MotionGate leaves theirs out, a detection inside one of its detector's zones does not count, a
    privacy zone is painted black in every frame before anything looks at it) and what to listen for.
    fire: every FIRE_SECONDS, moving or not, the camera's FireDetector looks at the frame; confirmed flames or smoke open a
    FIRE event (with its clip like a movement's), it ends FIRE_QUIET_SECONDS after the last frame that still showed them.
    sound: a second thread reads the camera's audio (AudioGrabber) while anything is to be listened for, the
    CameraDetector's AudioDetector says what it heard (process_audio): each category heard opens its event (the latest
    frame as its snapshot, its clip from -5 s to +5 s like a movement's), it ends AUDIO_QUIET_SECONDS after it was heard last. a camera without a microphone
    (ffmpeg ends at once) is tried again after AUDIO_RETRY_SECONDS"""

    ANALYSE_SECONDS = 1.0
    FACE_SECONDS = 3.0
    FIRE_SECONDS = 1.0
    FIRE_QUIET_SECONDS = 10.0
    AUDIO_QUIET_SECONDS = 5.0
    AUDIO_IDLE_SECONDS = 10.0
    AUDIO_RETRY_SECONDS = 60.0
    NO_AUDIO_SECONDS = 5.0      # ffmpeg ending sooner: the camera sends no sound
    RESTART_SECONDS = 10.0
    FEED_SECONDS = 10.0
    STREAM_LOST = "stream lost"
    ANIMAL_OVERLAP = 0.3    # #304 an animal seen again overlapping the one of the analysis before by more than this
    LIVE_STALE_SECONDS = 3.0    # live boxes older than this (and than 2.5 detection intervals) are not shown any more

    def __init__(self, camera: str, grabber, detector, gate: MotionGate | None = None, clock=time.time, audio=None,
                 fire: FireDetector | None = None):
        """camera: its name at the relay, grabber: FrameGrabber of its stream, detector: the CameraDetector it reports to,
        audio: AudioGrabber of its sound (None: never listened to), fire: its FireDetector (tests, else the detector's)"""
        self._camera = camera
        self._grabber = grabber
        self._detector = detector
        self._gate = gate or MotionGate()
        self._clock = clock
        self._settings = DetectionSettings()
        self._fire = fire or detector.fire_detector()
        self._fire_event: CameraEvent | None = None
        self._last_fire = float("-inf")
        self._audio = audio
        self._audio_events: dict[str, CameraEvent] = {}
        self._audio_thread: threading.Thread | None = None
        self._said_no_audio = False
        self._latest = b""                                        # the last frame, a sound's snapshot
        self._event: CameraEvent | None = None
        self._recent: deque[tuple[float, bytes]] = deque()     # the last PRE_ROLL_SECONDS, 5 frames a second (#302)
        self._recent_audio: deque[tuple[float, bytes]] = deque()   # #301 the sound of the last PRE_ROLL_SECONDS
        self._closing: list[CameraEvent] = []                   # ended, still in their post roll
        self._last_analysis = self._last_face = float("-inf")     # never yet
        self._last_animals: list[dict] = []                      # #304 the animals of the analysis before, of this event
        self._feed_check: FeedCheck | None = FeedCheck()          # None: the hub wants no feed events of this camera
        self._feed_event: CameraEvent | None = None
        self._last_frame = clock()                                # a camera that never sends one is lost too
        self._bad_since: float | None = None                      # the feed is bad since then
        self._feed_lock = threading.Lock()                        # the frames' thread and the watchdog's
        self._clip_lock = threading.RLock()                       # the clips: the frames' thread, the audio's, the hub's settings
        self._stopped = threading.Event()
        self._restart = threading.Event()       # #302 the grabber's rate changed: start it again without the restart wait
        self._thread: threading.Thread | None = None
        self._grabber.set_fps(self._settings.grab_fps())
        # what the detection found last, for the live view: the objects (people, animals) and faces of the last
        # analysis, the fire of the last fire check, each with when, None while there is none
        self._live_lock = threading.Lock()
        self._live_objects: tuple[float, list[dict]] | None = None
        self._live_faces: tuple[float, list[dict]] | None = None
        self._live_fire: tuple[float, list[dict]] | None = None

    def camera(self) -> str:
        return self._camera

    def source_url(self) -> str:
        return self._grabber.source_url()

    def event(self) -> CameraEvent | None:
        """the open event, None while nothing moves"""
        return self._event

    def closing(self) -> list[CameraEvent]:
        """the ended events still recording their post roll"""
        return list(self._closing)

    def feed_event(self) -> CameraEvent | None:
        """the open FEED_INTERRUPTED event, None while the picture is there"""
        return self._feed_event

    def set_feed(self, enabled: bool, threshold: int = FeedCheck.DEFAULT_THRESHOLD) -> None:
        """what the hub wants for this camera's feed (the camera's settings): off ends the open event, a threshold of 0
        checks the stream only, not the picture"""
        with self._feed_lock:
            self._feed_check = FeedCheck(threshold) if enabled else None
            if self._feed_check is None:
                self._feed_ok(self._clock())

    def fire_event(self) -> CameraEvent | None:
        """the open FIRE event, None while there is no fire"""
        return self._fire_event

    def audio_events(self) -> dict[str, CameraEvent]:
        """the open sound events by their category"""
        return dict(self._audio_events)

    def live_boxes(self, now: float) -> list[dict]:
        """what the detection found last on this camera, for the live view: [{kind, label, box, score}], the faces
        with their embedding (the hub names them). objects and faces not newer than LIVE_STALE_SECONDS (2.5 detection
        intervals if longer) are left out, so boxes of something gone disappear; none while nothing moves, the movement's
        end clears them"""
        stale = max(self.LIVE_STALE_SECONDS, 2.5 * self._settings.detection_seconds())
        with self._live_lock:
            objects = self._live_objects if self._live_objects and now - self._live_objects[0] <= stale else None
            faces = self._live_faces if objects and self._live_faces and now - self._live_faces[0] <= stale else None
            fire = self._live_fire if self._live_fire and now - self._live_fire[0] <= stale else None
        boxes = [dict(b) for b in (objects[1] if objects else [])]
        boxes += [dict(b) for b in (fire[1] if fire else [])]
        boxes += [dict(f) for f in (faces[1] if faces else [])]
        return boxes

    def _set_live(self, objects: list[dict] | None = None, faces: list[dict] | None = None,
                  fire: list[dict] | None = None, now: float = 0.0, clear_objects: bool = False) -> None:
        """keeps what an analysis found (None: unchanged). clear_objects: the movement ended, objects and faces go"""
        with self._live_lock:
            if clear_objects:
                self._live_objects = self._live_faces = None
            if objects is not None:
                self._live_objects = (now, [dict(b) for b in objects])
                if not any(b["kind"] == CameraEvent.PERSON for b in objects):
                    self._live_faces = None
            if faces is not None:
                self._live_faces = (now, [dict(f) for f in faces]) if faces else None
            if fire is not None:
                self._live_fire = (now, [dict(b) for b in fire]) if fire else None

    def settings(self) -> DetectionSettings:
        return self._settings

    def set_settings(self, settings: DetectionSettings) -> None:
        """what the hub wants detected on this camera now: a detector switched off ends its open event. #302 the
        grabber gets the frames a second the clips and the detection need, the clips the recording fps"""
        self._settings = settings
        if self._grabber.set_fps(settings.grab_fps()):
            self._restart.set()
        with self._clip_lock:
            for event in [self._event, self._fire_event, *self._audio_events.values(), *self._closing]:
                if event is not None:
                    event.set_clip_seconds(settings.clip_seconds())
        if hasattr(self._gate, "set_zones"):
            self._gate.set_zones(settings.zones())
        now = self._clock()
        with self._clip_lock:
            self._end_disabled(settings, now)

    def _end_disabled(self, settings: DetectionSettings, now: float) -> None:
        if not settings.enabled("fire") and self._fire_event is not None:
            self._end_fire(now)
        for category in [c for c in self._audio_events if c not in settings.audio_categories()]:
            self._close(self._audio_events.pop(category), now)

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name=f"detect-{self._camera}", daemon=True)
            self._thread.start()
        if self._audio is not None and self._audio_thread is None:
            self._audio_thread = threading.Thread(target=self._run_audio, name=f"listen-{self._camera}", daemon=True)
            self._audio_thread.start()

    def stop(self) -> None:
        self._stopped.set()
        self._grabber.stop()
        if self._audio is not None:
            self._audio.stop()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(10)
        self._thread = None
        self._end(self._clock())
        self._end_fire(self._clock())
        with self._clip_lock:
            for category in list(self._audio_events):
                self._close(self._audio_events.pop(category), self._clock())
            self._flush()
        with self._feed_lock:
            self._feed_ok(self._clock())

    def tick(self, now: float) -> None:
        """the watchdog: no frame for FEED_SECONDS is a lost stream"""
        with self._feed_lock:
            if self._feed_check is not None and not self._stopped.is_set() and now - self._last_frame >= self.FEED_SECONDS:
                self._feed_bad(self.STREAM_LOST, now, since=self._last_frame)

    def process(self, jpeg: bytes, now: float) -> None:
        """one frame of the camera, taken at now"""
        try:
            image = Image.open(io.BytesIO(jpeg))
            image.load()
        except Exception:
            return      # a broken frame, the next one comes in half a second
        self._check_feed(image, jpeg, now)
        zones = self._settings.zones()
        if zones.masks_pictures():
            image = zones.black_out(image)          # the privacy zones are in no picture the hub gets
            jpeg = self._jpeg(image)
        self._latest = jpeg
        moving = self._gate.feed(image, now)
        self._record(jpeg, now)
        if self._settings.enabled("fire") and now - self._last_fire >= self._settings.detection_seconds():
            self._last_fire = now
            self._check_fire(image, jpeg, now)
        if self._event is not None and not moving:
            self._end(now)
            self._set_live(clear_objects=True)      # nothing moves any more: no live boxes of the movement
        if not moving:
            return
        if self._event is None:
            self._event = CameraEvent(self._camera, now, jpeg, self._gate.region())
            self._event.set_clip_seconds(self._settings.clip_seconds())
            self._event.seed_clip(list(self._recent), list(self._recent_audio))
            self._last_analysis = self._last_face = float("-inf")
            self._last_animals = []
            self._publish(self._event)
        was_short = self._event.is_short_motion()
        if self._gate.moved():
            self._event.touch(now)
        if was_short and not self._event.is_short_motion():
            self._publish(self._event)          # #288 a plain motion long enough now
        if now - self._last_analysis >= self._settings.detection_seconds():
            self._last_analysis = now
            self._analyse(image, jpeg, now)

    def _check_feed(self, image: Image.Image, jpeg: bytes, now: float) -> None:
        with self._feed_lock:
            self._last_frame = now
            problem = self._feed_check.problem(image) if self._feed_check is not None else ""
            if problem:
                self._feed_bad(problem, now, jpeg)
            else:
                self._feed_ok(now)

    def _feed_bad(self, reason: str, now: float, jpeg: bytes = b"", since: float | None = None) -> None:
        """the feed is bad (reason) at now, since since (now): once it is for FEED_SECONDS the event opens, or changes its
        reason (with the bad frame, if there is one)"""
        if self._bad_since is None:
            self._bad_since = now if since is None else since
        if now - self._bad_since < self.FEED_SECONDS:
            return
        if self._feed_event is None:
            self._feed_event = CameraEvent.interrupted(self._camera, self._bad_since, reason, jpeg)
            self._detector.publish(self._feed_event)
        elif self._feed_event.set_interruption(reason, jpeg):
            self._detector.publish(self._feed_event)

    def _feed_ok(self, now: float) -> None:
        """the picture is there (or nobody wants it watched): an open event ends"""
        self._bad_since = None
        if self._feed_event is not None:
            event, self._feed_event = self._feed_event, None
            event.end(now)
            self._detector.publish(event)

    def _analyse(self, image: Image.Image, jpeg: bytes, now: float) -> None:
        """the people and animals in the frame (the ones the camera's settings want, outside their ignore zones), the
        faces of the people"""
        settings = self._settings
        if not settings.objects_wanted():
            self._set_live(clear_objects=True)
            return
        found = self._detector.person_detector().detect_objects(np.asarray(image.convert("RGB")))
        zones = settings.zones()
        people = zones.keep("person", found["people"]) if settings.enabled("person") else []
        animals = zones.keep("animal", found["animals"]) if settings.enabled("animal") else []
        animals, self._last_animals = self._confirmed_animals(animals, self._last_animals), animals     # #304
        self._set_live(objects=CameraEvent.object_boxes(people, animals), now=now)     # this frame's, for the live view
        changed = self._event.found_people(people, jpeg, animals, now)
        if people and settings.enabled("face") and now - self._last_face >= self.FACE_SECONDS and \
                self._detector.face_detector().available():
            self._last_face = now
            sharp, sharp_jpeg = self._sharp(image, jpeg)
            faces = self._detector.face_detector().detect(np.asarray(sharp.convert("RGB")), people)
            self._set_live(faces=[{"kind": CameraEvent.FACE, "label": CameraEvent.FACE, "box": list(f["box"]),
                                   "score": f["score"], "embedding": list(f.get("embedding") or [])}
                                  for f in faces[:CameraEvent.MAX_FACES]], now=now)
            changed = self._event.found_faces(faces, people, sharp_jpeg, now) or changed      # #302 this frame's time
        if changed:
            self._publish(self._event)

    @classmethod
    def _confirmed_animals(cls, animals: list[dict], before: list[dict]) -> list[dict]:
        """#304 the animals of this analysis that were there in the one before too: one of the same kind overlapping it
        by more than ANIMAL_OVERLAP (a single frame's false animal does not count). people count at once"""
        return [a for a in animals if any(b.get("label") == a.get("label") and cls._iou(a["box"], b["box"]) > cls.ANIMAL_OVERLAP
                                          for b in before)]

    @staticmethod
    def _iou(a: list[float], b: list[float]) -> float:
        """intersection over union of two boxes [x0, y0, x1, y1]"""
        inter = max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
        union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
        return inter / union if union > 0 else 0.0

    def _sharp(self, image: Image.Image, jpeg: bytes) -> tuple[Image.Image, bytes]:
        """the main stream's frame now (the boxes are shares of the picture, they fit it too), else this frame"""
        sharp = self._detector.sharp_frame(self._camera)
        if sharp:
            try:
                decoded = Image.open(io.BytesIO(sharp))
                decoded.load()
                zones = self._settings.zones()
                if zones.masks_pictures():
                    decoded = zones.black_out(decoded)
                    sharp = self._jpeg(decoded)
                return decoded, sharp
            except Exception:
                pass
        return image, jpeg

    def _check_fire(self, image: Image.Image, jpeg: bytes, now: float) -> None:
        """flames or smoke in the frame (FireDetector, outside the fire's ignore zones): the FIRE event opens or goes on,
        FIRE_QUIET_SECONDS without them end it"""
        found = self._settings.keep_fire(self._fire.detect(image, self._settings.zones()))     # smoke from its threshold on
        self._set_live(fire=found, now=now)          # this frame's fire, for the live view
        event = self._fire_event
        if found and event is None:                 # #288 a fire is one event until it stops, however long
            self._fire_event = CameraEvent.detected(self._camera, CameraEvent.FIRE, now, jpeg, found)
            self._fire_event.seed_clip(list(self._recent), list(self._recent_audio))
            self._fire_event.set_clip_seconds(self._settings.clip_seconds())
            self._detector.publish(self._fire_event)
        elif found:
            event.touch(now)
            if event.set_detected(found, jpeg, at=now):
                self._detector.publish(event)
        elif event is not None and now - event.last_seen() > self.FIRE_QUIET_SECONDS:
            self._end_fire(now)

    def _end_fire(self, now: float) -> None:
        if self._fire_event is not None:
            event, self._fire_event = self._fire_event, None
            with self._clip_lock:
                self._close(event, now)

    def process_audio(self, heard: dict[str, dict], now: float) -> None:
        """what the AudioDetector heard in the camera's sound at now ({category: {score, label}}): each category's event
        opens (the latest frame its snapshot, its clip from the recent frames) or goes on, one not heard for
        AUDIO_QUIET_SECONDS ends and records its post roll like a movement"""
        with self._clip_lock:
            self._hear(heard, now)

    def _hear(self, heard: dict[str, dict], now: float) -> None:
        for category, sound in heard.items():
            if category not in self._settings.audio_categories():
                continue
            event = self._audio_events.get(category)
            if event is None:                       # #288 a sound is one event until it stops, however long
                event = CameraEvent.detected(self._camera, category, now, self._latest, detail=sound.get("label", ""))
                event.seed_clip(list(self._recent), list(self._recent_audio))
                event.set_clip_seconds(self._settings.clip_seconds())
                self._audio_events[category] = event
                self._detector.publish(event)
            else:
                event.touch(now)
        for category, event in list(self._audio_events.items()):
            if category not in heard and now - event.last_seen() > self.AUDIO_QUIET_SECONDS:
                self._close(self._audio_events.pop(category), now)

    def _listening(self, audio_detector) -> bool:
        """the sound is listened for anything: categories wanted and the AudioDetector has its model"""
        return bool(self._settings.audio_categories()) and audio_detector is not None and audio_detector.available()

    def record_audio(self, pcm: bytes, at: float) -> None:
        """#301 a piece of the camera's sound heard from at on: into the recent sound (the last PRE_ROLL_SECONDS, for
        the start of the next event) and the clips of the open events and of the ended ones in their post roll. an event
        whose clip sealed a chunk is published"""
        with self._clip_lock:
            self._recent_audio.append((at, pcm))
            while self._recent_audio and \
                    self._recent_audio[0][0] + ClipAudio.piece_seconds(self._recent_audio[0][1]) < at - CameraEvent.PRE_ROLL_SECONDS:
                self._recent_audio.popleft()
            for event in [self._event, self._fire_event, *self._audio_events.values(), *self._closing]:
                if event is not None and event.add_audio(pcm, at):
                    self._publish(event)

    def _run_audio(self) -> None:
        """listens to the camera while its settings want anything heard and the AudioDetector has its model"""
        while not self._stopped.is_set():
            audio_detector = self._detector.audio_detector()
            if not self._listening(audio_detector) and not self._settings.records_audio():
                self._stopped.wait(self.AUDIO_IDLE_SECONDS)
                continue
            started = self._clock()
            if self._audio.start():
                try:
                    for samples in self._audio.chunks():
                        listening = self._listening(audio_detector)
                        if self._stopped.is_set() or not (listening or self._settings.records_audio()):
                            break
                        now = self._clock()
                        if self._settings.records_audio():      # #301 the sound into the clips
                            pcm = self._audio.hop()
                            self.record_audio(pcm, now - ClipAudio.piece_seconds(pcm))
                        if listening:
                            self.process_audio(audio_detector.detect(samples, self._settings.audio_categories()), now)
                except Exception as e:
                    logger.error(f"listening to camera {self._camera} failed: {e!r}")
                self._audio.stop()
            if self._clock() - started < self.NO_AUDIO_SECONDS:
                if not self._said_no_audio:
                    self._said_no_audio = True
                    logger.info(f"camera {self._camera} sends no sound, trying again every {self.AUDIO_RETRY_SECONDS:.0f} s")
                self._stopped.wait(self.AUDIO_RETRY_SECONDS)
            else:
                self._stopped.wait(self.RESTART_SECONDS)

    @staticmethod
    def _jpeg(image: Image.Image) -> bytes:
        out = io.BytesIO()
        image.convert("RGB").save(out, "JPEG", quality=85)
        return out.getvalue()

    def _record(self, jpeg: bytes, now: float) -> None:
        """the frame into the recent ones (5 a second, the last PRE_ROLL_SECONDS), the open events' clips (movement,
        fire, sounds) and the clips of the ended ones in their post roll. one whose post roll is over is published with
        its complete clip, one whose clip sealed a chunk too"""
        with self._clip_lock:
            if CameraEvent.is_clip_time(self._recent[-1][0] if self._recent else None, now, self._settings.clip_seconds()):
                self._recent.append((now, jpeg))
            while self._recent and self._recent[0][0] < now - CameraEvent.PRE_ROLL_SECONDS:
                self._recent.popleft()
            for event in [self._event, self._fire_event, *self._audio_events.values()]:
                if event is not None and event.add_frame(jpeg, now):
                    self._publish(event)
            for event in list(self._closing):
                if event.add_frame(jpeg, now):
                    self._publish(event)
                if event.clip_due(now):
                    self._complete(event)

    def _end(self, now: float) -> None:
        """the open event ended: published, with its complete clip when its post roll is over already (the motion
        ended quiet_seconds ago), else it records its post roll (closing)"""
        if self._event is not None:
            event, self._event = self._event, None
            with self._clip_lock:
                self._close(event, now)

    def _publish(self, event: CameraEvent) -> None:
        """#288 an event of the movement to the CameraDetector, unless it is a plain motion shorter than
        MIN_MOTION_SECONDS (one that ends so short is never published)"""
        if not event.is_short_motion():
            self._detector.publish(event)

    def _close(self, event: CameraEvent, now: float) -> None:
        """an event ended at now: published, with its complete clip when its post roll is over already, else it
        records its post roll (closing). one without a clip (a lost stream) is complete as it is"""
        event.end(now)
        if not event.clip_complete():
            if event.clip_due(now):
                event.complete_clip()
            else:
                self._closing.append(event)
        self._publish(event)

    def _complete(self, event: CameraEvent) -> None:
        event.complete_clip()
        self._closing.remove(event)
        self._publish(event)

    def _flush(self) -> None:
        """no more frames (the stream ended, stopped): the post rolls end with what they got"""
        for event in list(self._closing):
            self._complete(event)
        self._recent.clear()

    def _run(self) -> None:
        while not self._stopped.is_set():
            if self._grabber.start():
                try:
                    for jpeg in self._grabber.frames():
                        if self._stopped.is_set():
                            break
                        self.process(jpeg, self._clock())
                except Exception as e:
                    logger.error(f"camera detection of {self._camera} failed: {e!r}")
                self._grabber.stop()
                if not self._restart.is_set():      # #302 a new rate is no lost stream: the open events and clips go on
                    self._end(self._clock())
                    with self._clip_lock:
                        self._flush()
            if self._restart.is_set():
                self._restart.clear()
            else:
                self._stopped.wait(self.RESTART_SECONDS)
