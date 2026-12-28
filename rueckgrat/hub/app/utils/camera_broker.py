import base64
import ipaddress
import io
import os
import threading
import uuid
from urllib.parse import urlsplit
import time
import wave
from array import array
from typing import Iterable, Optional

from requests.models import Response

from app.common import get_logger, MessageQueue
from app.common.camera import CameraStream
from app.utils import clock
from app.utils.db import ChatDB
from app.utils.clip_transcriber import ClipTranscriber
from app.utils.alarm_engine import AlarmEngine
logger = get_logger()

SCAN_SECONDS = 8            # how long the node's discoverers listen
RESOLVE_TIMEOUT = 90        # seconds for one camera's streams (ONVIF, else RTSP paths one after the other)
SYNC_TIMEOUT = 30
STREAM_TIMEOUT = (5, 30)    # connect, then the longest gap between two pieces of a live stream
TALK_START_TIMEOUT = 30     # the node's go2rtc connects to the camera and asks for its backchannel
TALK_TIMEOUT = (5, 60)      # connect, then the longest wait for the node's answer after the talk's audio ended
ZOOM_TIMEOUT = 30           # #309 the node asks the camera over ONVIF and waits for the lens to arrive
PRIVACY_TIMEOUT = 30        # the node logs in to the camera (a Tapo: its local API) and switches its privacy mode
EVENTS_POLL_SECONDS = 5     # #273 how often the hub fetches the detection's events from the node
EVENTS_TIMEOUT = 30
EVENT_DAYS = float(os.getenv("HUB_CAMERA_EVENT_DAYS", "14"))   # events (and their snapshots) older than this are deleted
PRUNE_SECONDS = 3600
RECHECK_SECONDS = 300       # at most one automatic scan for moved cameras in this time (a camera that is off never makes scans in a row)
FACE_MATCH_DISTANCE = 1 - 0.363     # SFace's cosine threshold as sqlite-vec's cosine distance
FEED_INTERRUPTED = "feed_interrupted"       # #273 the camera's picture is gone (stream lost, black or flat colour screen)
CAMERA_DOWN = "camera_down"                 # #273 an interrupted feed that lasted its camera's grace time (escalated here)
CAMERA_DISABLED = "camera_disabled"         # camera was disabled in settings (ended_at NULL while disabled)
CAMERA_ENABLED = "camera_enabled"           # camera was re-enabled in settings
ANIMAL, FIRE = "animal", "fire"             # #273 animals (the node's object detector), flames or smoke (its FireDetector)
AUDIO_KINDS = ("glass_break", "alarm", "barking", "baby_cry")     # #273 what the cameras' microphones heard (AudioDetector)
MESSAGES = {"motion": "movement detected", "person": "person detected", "face": "face detected",
            FEED_INTERRUPTED: "feed interrupted", CAMERA_DOWN: "camera down", ANIMAL: "animal detected",
            FIRE: "fire detected", "glass_break": "breaking glass heard", "alarm": "alarm heard",
            "barking": "barking heard", "baby_cry": "baby crying heard",
            CAMERA_DISABLED: "camera disabled", CAMERA_ENABLED: "camera enabled"}
URGENT_KINDS = (FIRE, "glass_break", "alarm")   # #273 the companions hear of them at once, not only once they ended
# #273 what an event keeps: the most detailed its faces' groups ask for (db CAMERA_LOG_MODES, most detailed first),
# images for an event without faces and for unknown or ungrouped faces; never more than its camera's log_mode allows
LOG_IMAGES, LOG_TEXT, LOG_NONE = "images", "text", "none"
LOG_MODES = (LOG_IMAGES, LOG_TEXT, LOG_NONE)
# #273 how much an event matters to a companion, 0.0 - 1.0: by its kind without faces, else its faces' most important
KIND_IMPORTANCE = {"motion": 0.1, "person": 0.5, "face": 0.5, FEED_INTERRUPTED: 0.2, CAMERA_DOWN: 0.9, ANIMAL: 0.3,
                   FIRE: 0.95, "glass_break": 0.9, "alarm": 0.9, "baby_cry": 0.75, "barking": 0.35,
                   CAMERA_DISABLED: 0.1, CAMERA_ENABLED: 0.1}
GROUP_PERSON_IMPORTANCE = 0.6   # #273 several people at once, none of them known
UNKNOWN_IMPORTANCE = 0.95       # an unknown or ungrouped face
GROUP_IMPORTANCE = {LOG_IMAGES: 0.8, LOG_TEXT: 0.4, LOG_NONE: 0.1}     # a new group's, unless it is given
GROUP_COLOR = "#66BB6A"
TRANSCRIPT_WAIT_SECONDS = 300   # #301 the companions wait this long at most for a clip's transcript (after its end)
NOTIFY_SECONDS = 3600           # #273 the companions hear only of events that ended this recently (a restarted hub fetches old ones again)
NOTIFIED_ENDED, NOTIFIED_KNOWN = 1, 2   # camera_events.notified: told it ended, told it with all its faces known


class CameraBroker:
    """#287 an event's kind has a category (ChatDB.CAMERA_CATEGORIES, e.g. fire critical, animals not important), the
    companions hear it and each category's alarms go off once per event (_alert, ALARMS: notify for now).
    #273 the cameras, shared by all users who may use them (the hub checks that): the hub keeps them with their streams and logins in its db, the node with the camera_relay
    service finds them, resolves their streams and relays them with go2rtc. the apps only talk to the hub (/cameras):
    they never see a login, the streams come to them through the hub. the logins go to the node only (resolve and the
    relay's sync), never into a log"""

    ALARM_SECONDS = NOTIFY_SECONDS      # #287 only events that went on this recently set off alarms (not old ones fetched again)

    def __init__(self, db, infrastructure, image_store=None):
        """image_store: where the events' snapshots go (ImageStore), None: events without them"""
        self._db = db
        self._infrastructure = infrastructure
        self._transcriber = ClipTranscriber(db, infrastructure, self._transcript_done)   # #301 what was said in the clips' sound
        self._transcripts_done: set[int] = set()    # #301 events whose clip sound was transcribed (or failed)
        self._next_chunks: dict[int, int] = {}      # the next chunk of an event's clip to fetch, while it is recorded
        self._without_clip: set[int] = set()        # events kept without pictures (log_mode): no chunk of their clip
        self._image_store = image_store
        self._boot = ""         # #273 the node's boot of the events fetched last, its revisions count from there
        self._revision = 0
        self._last_prune = 0.0
        self._wake = None       # #273 CompanionScheduler.wake: a camera event row for the companions is due
        self._stopped = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._recheck_lock = threading.Lock()    # one automatic scan for moved cameras at a time
        self._rechecked_at: Optional[float] = None   # time.monotonic of the last one
        self._info_checked: set[int] = set()     # the cameras whose info was read since the hub started (once each)
        self._test_deterrence_lock = threading.Lock()
        # #310 a test alarm's spotlight/siren: (camera_id, spotlight, siren) while the test holds them, None if none
        self._test_deterrence: Optional[tuple[int, bool, bool]] = None
        self._alarm_engine = AlarmEngine(
            db=self._db,
            send_to_users=self._send_alarm_to_users,
            trigger_deterrence=self.trigger_deterrence,
            talk_start=lambda cid: (t := self.start_talk(cid), 200 if t else 409),
            talk_send=self.talk,
            alarm_seconds=self.ALARM_SECONDS,
        )

    def start(self) -> None:
        """#273 fetches the detection's events every EVENTS_POLL_SECONDS (while there is a camera relay) and deletes old
        ones every PRUNE_SECONDS, in a thread of its own"""
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="camera-events", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stopped.set()

    def set_wake(self, wake) -> None:
        """#273 called when the companions got a camera event to hear of (CompanionScheduler.wake)"""
        self._wake = wake

    def tell_waiting(self, now: Optional[float] = None) -> int:
        """#301 the companions are told of the events that waited longer than TRANSCRIPT_WAIT_SECONDS for a transcript
        that never came (the clip never stored, the hub restarted while waiting): how many"""
        now = now or time.time()
        told = 0
        for event_id in self._db.camera_events_to_tell(now, TRANSCRIPT_WAIT_SECONDS, now - NOTIFY_SECONDS):
            self._transcripts_done.add(event_id)
            told += bool(self._notify(event_id, now))
        return told

    def check_feeds(self, now: Optional[float] = None) -> int:
        """#273 the interrupted feeds that go on past their camera's grace time become camera_down events, the companions
        hear of them (_notify) though the camera never came back: how many were escalated. every EVENTS_POLL_SECONDS"""
        escalated = 0
        for event_id in self._db.open_feed_events():
            if self._escalate(event_id, now):
                escalated += 1
                self._alert(event_id, now)
                self._notify(event_id, now)
        return escalated

    def _escalate(self, event_id: int, now: Optional[float] = None) -> bool:
        """#273 an interrupted feed that lasted (or lasts, at now) its camera's grace time becomes a camera_down event
        (ChatDB.escalate_camera_event). True if it did now"""
        event = self._db.get_camera_event(event_id)
        if event is None or event["kind"] != FEED_INTERRUPTED or not self.feed_past_grace(event, now):
            return False
        return self._db.escalate_camera_event(event_id)

    def pull(self) -> int:
        """#273 the events that changed at the node since the last pull, stored with their snapshots: how many. a node
        that started anew (another boot) is asked for all it has"""
        data = self._fetch_events(self._revision)
        if data is None:
            return 0
        if data.get("boot") != self._boot and self._revision:
            self._revision = 0
            data = self._fetch_events(0)
            if data is None:
                return 0
        stored = sum(1 for event in data.get("events", []) if self._store_event(event))
        self._boot, self._revision = data.get("boot", ""), int(data.get("revision") or 0)
        return stored

    def list_events(self, since: float, until: float, camera_id: Optional[int] = None) -> list[dict]:
        """#273 the events between since and until (unix seconds), oldest first (ChatDB.get_camera_events), each with its
        importance"""
        return [{**event, "importance": self.importance(event)} for event in self._db.get_camera_events(since, until, camera_id)]

    @staticmethod
    def log_mode(event: dict) -> str:
        """#273 what the event keeps: the most detailed its faces' groups ask for, images without faces and for unknown
        or ungrouped faces (family logging nothing next to a stranger: all of it)"""
        modes = [face.get("log_mode") or LOG_IMAGES for face in event.get("faces", [])]
        return min(modes, key=LOG_MODES.index) if modes else LOG_IMAGES

    @staticmethod
    def feed_past_grace(event: dict, now: Optional[float] = None) -> bool:
        """#273 the interrupted feed lasted (or lasts, at now) as long as its camera's grace time: it is camera_down"""
        grace = (event.get("feed") or {}).get("feed_interrupted_grace_seconds", ChatDB.CAMERA_SETTINGS["feed_interrupted_grace_seconds"][1])
        return (event.get("ended_at") or now or time.time()) - event["started_at"] >= grace

    @staticmethod
    def importance(event: dict) -> float:
        """#273 how much the event matters to a companion, 0.0 - 1.0: its faces' most important (an unknown or ungrouped
        one UNKNOWN_IMPORTANCE, else their group's), without faces by its kind (several people at once a bit more)"""
        faces = event.get("faces", [])
        if not faces:
            kind = KIND_IMPORTANCE.get(event.get("kind"), KIND_IMPORTANCE["motion"])
            return max(kind, GROUP_PERSON_IMPORTANCE) if (event.get("person_count") or 0) > 1 else kind
        return max(UNKNOWN_IMPORTANCE if face.get("group_id") is None else float(face["importance"]) for face in faces)

    def event_image(self, event_id: int) -> Optional[bytes]:
        """#273 the JPEG of the event, None for unknown events or without one"""
        event = self._db.get_camera_event(event_id)
        if event is None or not event["image_key"] or self._image_store is None:
            return None
        path = self._image_store.path(event["image_key"])
        return path.read_bytes() if path.is_file() else None

    def event_frames(self, event_id: int) -> Optional[list[dict]]:
        """#273 the clip of the event: [{id, at}], oldest first. None for unknown events"""
        frames = self._db.get_camera_event_frames(event_id)
        return None if frames is None else [{"id": f["id"], "at": f["at"]} for f in frames]

    def event_frame(self, event_id: int, frame_id: int) -> Optional[bytes]:
        """#273 the JPEG of one frame of the event's clip, None for unknown events or frames"""
        frame = next((f for f in self._db.get_camera_event_frames(event_id) or [] if f["id"] == frame_id), None)
        if frame is None or self._image_store is None:
            return None
        path = self._image_store.path(frame["image_key"])
        return path.read_bytes() if path.is_file() else None

    def event_audio(self, event_id: int) -> Optional[bytes]:
        """#301 the WAV of the sound of the event's clip, None for unknown events or without one"""
        event = self._db.get_camera_event(event_id)
        if event is None or not event["audio_key"] or self._image_store is None:
            return None
        path = self._image_store.path(event["audio_key"])
        return path.read_bytes() if path.is_file() else None

    MAP_MEDIA_TYPES = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}

    @staticmethod
    def _image_size(data: bytes) -> tuple[int, int]:
        """#313 (width, height) of a PNG, JPEG or WebP image from its header, (0, 0) if unrecognized"""
        if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24:
            return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
        if data.startswith(b"\xff\xd8"):
            index = 2
            sof = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
            while index + 9 < len(data):
                if data[index] != 0xFF:
                    index += 1
                    continue
                marker = data[index + 1]
                if marker == 0xFF or marker == 0x01 or 0xD0 <= marker <= 0xD8:
                    index += 1 if marker == 0xFF else 2
                    continue
                if marker in sof:
                    return int.from_bytes(data[index + 7:index + 9], "big"), int.from_bytes(data[index + 5:index + 7], "big")
                index += 2 + int.from_bytes(data[index + 2:index + 4], "big")
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 30:
            chunk = data[12:16]
            if chunk == b"VP8 " and len(data) >= 30:
                return int.from_bytes(data[26:28], "little") & 0x3FFF, int.from_bytes(data[28:30], "little") & 0x3FFF
            if chunk == b"VP8L" and len(data) >= 25:
                bits = int.from_bytes(data[21:25], "little")
                return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
            if chunk == b"VP8X" and len(data) >= 30:
                return int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1
        return 0, 0

    def camera_map(self) -> dict:
        """#313 surveillance map metadata and camera placements"""
        data = self._db.get_camera_map()
        has_image = bool(data["image_key"]) and self._image_store is not None and self._image_store.path(data["image_key"]).is_file()
        return {"image": has_image, "width": data["width"] if has_image else 0,
                "height": data["height"] if has_image else 0, "cameras": data["cameras"]}

    def map_image(self) -> Optional[tuple[bytes, str]]:
        """#313 (bytes, media_type) of the uploaded surveillance map image, or None if none is stored"""
        data = self._db.get_camera_map()
        image_key = data["image_key"]
        if not image_key or self._image_store is None:
            return None
        path = self._image_store.path(image_key)
        if not path.is_file():
            return None
        ext = path.suffix.lstrip(".").lower()
        return path.read_bytes(), self.MAP_MEDIA_TYPES.get(ext, "application/octet-stream")

    def set_map_image(self, data: bytes) -> dict:
        """#313 stores a PNG/JPEG/WebP map image via ImageStore, releasing the old one if unreferenced"""
        if self._image_store is None:
            raise ValueError("image store unavailable")
        file_key = self._image_store.store_uploaded_image(data)
        width, height = self._image_size(data)
        previous = self._db.set_camera_map_image(file_key, width, height)
        if previous and previous != file_key:
            self._image_store.release([previous])
        return self.camera_map()

    def delete_map_image(self) -> dict:
        """#313 removes the surveillance map image, releasing the file if unreferenced"""
        previous = self._db.clear_camera_map_image()
        if previous and self._image_store is not None:
            self._image_store.release([previous])
        return self.camera_map()

    def set_camera_map_position(self, camera_id: int, x: float, y: float, angle: float, fov: float,
                                range_: Optional[float] = None) -> Optional[dict]:
        """#313 places or updates a camera on the surveillance map (range_ None: its range stays)"""
        return self._db.set_camera_map_position(camera_id, x, y, angle, fov, range_)

    def clear_camera_map_position(self, camera_id: int) -> bool:
        """#313 unplaces a camera from the surveillance map"""
        return self._db.clear_camera_map_position(camera_id)

    def list_faces(self) -> list[dict]:
        return self._db.get_camera_faces()

    def add_face(self, user_id: int, name: str, event_face_id: int, group_id: Optional[int] = None) -> Optional[dict]:
        """#273 an event's face is name's (a known person from now on, their next events say so, in group_id when given):
        {id, name, event_id} with the event named anew, None for unknown faces. #308 a face named before (wrong) is
        named anew: the features it gave the person before go from them. the companions hear of the event once more
        when that made all its faces known (_notify). what the event keeps stays: a group counts for the next events"""
        face = self._db.add_camera_face(user_id, name, event_face_id, group_id)
        if face is not None:
            self._keep_face_crop(face["id"], event_face_id)      # #329
            self._relabel_event(face["event_id"])
        return face

    def _keep_face_crop(self, face_id: int, event_face_id: int) -> None:
        """#329 keeps the picture of the named face with the person (CameraFaceCrop), while the event's snapshot is
        still there"""
        crop = self._face_crop(event_face_id)
        if crop is not None:
            self._db.set_camera_face_crop(face_id, event_face_id, crop)

    def _face_crop(self, event_face_id: int) -> Optional[bytes]:
        from app.utils.camera_face_crop import CameraFaceCrop
        picture = self._db.camera_event_face_picture(event_face_id)
        if picture is None or self._image_store is None:
            return None
        path = self._image_store.path(picture[0])
        if not path.is_file():
            return None
        return CameraFaceCrop.cut(path.read_bytes(), picture[1])

    def _fill_missing_face_crops(self) -> None:
        """#329 people named before #329 get their crops now, if their event's snapshot is still there"""
        for sample in self._db.camera_face_samples_without_crop():
            event_face_id = sample["event_face_id"]
            if event_face_id is None:
                event_face_id = self._db.camera_event_face_by_embedding(sample["face_id"], sample["embedding"])
            crop = self._face_crop(event_face_id) if event_face_id is not None else None
            if crop is not None:
                self._db.set_camera_face_sample_crop(sample["id"], crop)

    def clear_face(self, event_face_id: int) -> bool:
        """#308 an event's face is nobody known again (named wrong): the features it gave that person go, the event
        named anew without it. what the event keeps stays. False for an unknown face"""
        event_id = self._db.clear_camera_event_face(event_face_id)
        if event_id is None:
            return False
        self._relabel_event(event_id)
        return True

    def _relabel_event(self, event_id: int) -> None:
        """#273 an event named anew by its faces' names now, the companions told (_notify)"""
        event = self._db.get_camera_event(event_id)
        names = sorted({f["name"] for f in event["faces"] if f["name"]})
        self._db.set_camera_event_label(event["id"], ", ".join(names),
                                        self.message(event["kind"], names, "", event["boxes"], event["person_count"]))
        self._notify(event["id"])

    def update_face(self, face_id: int, name: Optional[str] = None, group_id: Optional[int] = None) -> bool:
        """#273 a known person's name and group (group_id 0: none), for their next events. False for an unknown person,
        a taken name or an unknown group"""
        if group_id and self._db.get_camera_face_group(group_id) is None:
            return False
        return self._db.update_camera_face(face_id, name, group_id)

    def list_groups(self) -> list[dict]:
        return self._db.get_camera_face_groups()

    def group(self, name: str) -> Optional[dict]:
        """#273 the group of that name, None if there is none"""
        return next((group for group in self.list_groups() if group["name"] == name), None)

    def create_group(self, name: str, log_mode: str = LOG_IMAGES, color: Optional[str] = None,
                     importance: Optional[float] = None) -> Optional[dict]:
        """#273 a new group of known people, its importance by its log_mode unless given (GROUP_IMPORTANCE). None when
        the name is taken"""
        return self._db.create_camera_face_group(name, log_mode, color or GROUP_COLOR,
                                                 GROUP_IMPORTANCE[log_mode] if importance is None else importance)

    def update_group(self, group_id: int, **changes) -> Optional[dict]:
        """#273 a group's name, log_mode, color, importance: for the next events, the past ones stay as they are"""
        return self._db.update_camera_face_group(group_id, **changes)

    def delete_group(self, group_id: int) -> bool:
        return self._db.delete_camera_face_group(group_id)

    def delete_face(self, face_id: int) -> bool:
        return self._db.delete_camera_face(face_id)

    def prune(self, now: Optional[float] = None) -> int:
        """#273/#300 deletes camera events by live age and size limits and removes unreferenced media: how many files"""
        from app.utils.storage_retention import CameraMediaStorage, StoragePolicy
        policy = StoragePolicy(self._db)
        result = CameraMediaStorage(self._db, self._image_store).prune(policy.limit_for("camera"), now=now)
        return int(result["removed_files"])

    def delete_event(self, event_id: int) -> bool:
        """#273 a user deleted the event (ChatDB.delete_camera_event): its pictures go too. False for an unknown one"""
        keys = self._db.delete_camera_event(event_id)
        if keys is None:
            return False
        self._forget_images(keys)
        return True

    def update_settings(self, camera_id: int, **settings) -> Optional[dict]:
        """#273 the camera's settings (ChatDB.CAMERA_SETTINGS, the ones given): the node's relay hears of them (sync).
        None for unknown cameras"""
        if not self._db.update_camera_settings(camera_id, **settings):
            return None
        self.sync()
        return self._db.get_camera(camera_id)

    @staticmethod
    def message(kind: str, names: list[str], detail: str = "", boxes: Optional[list] = None, person_count: int = 0) -> str:
        """what the apps show under the camera: the known people's names (and how many others were there), else what was
        seen: how many people at once, which animals, fire or smoke, what was heard (detail), what is wrong with an
        interrupted feed or a camera down (detail)"""
        if kind in (FEED_INTERRUPTED, CAMERA_DOWN) and detail:
            return f"{MESSAGES[kind]}: {detail}"
        if kind in AUDIO_KINDS:
            return f"{MESSAGES[kind]} ({detail})" if detail else MESSAGES[kind]
        labels = lambda box_kind: list(dict.fromkeys(b.get("label") or box_kind for b in boxes or [] if b.get("kind") == box_kind))
        if kind == FIRE:
            return f"{CameraBroker._join(labels(FIRE) or [FIRE])} detected"
        animals = labels(ANIMAL)
        others = max(0, person_count - len(names))
        if names:
            text = CameraBroker._join(names + ([f"{others} other{'s' if others > 1 else ''}"] if others else []))
        elif kind in ("person", "face") and person_count > 1:
            text = f"{person_count} people"
        elif kind == ANIMAL and animals:
            return f"{CameraBroker._join(animals)} detected"
        else:
            text = MESSAGES.get(kind, f"{kind} detected").removesuffix(" detected")
        return f"{text} detected" + (f" with {CameraBroker._join(animals)}" if animals and kind != ANIMAL else "")

    @staticmethod
    def _join(words: list[str]) -> str:
        """a, b and c"""
        return f"{', '.join(words[:-1])} and {words[-1]}" if len(words) > 1 else words[0]

    @staticmethod
    def detection(settings: dict) -> dict:
        """#273 what the node's detection does on a camera (its DetectionSettings) from the camera's settings"""
        return {"detectors": {name: bool(settings.get(f"{name}_enabled", True)) for name in ChatDB.CAMERA_DETECTORS},
                "audio": {"enabled": bool(settings.get("audio_enabled", True)),
                          **{name: bool(settings.get(f"{name}_enabled", True)) for name in ChatDB.CAMERA_AUDIO_CATEGORIES}},
                "smoke_threshold": int(settings.get("smoke_threshold", 60)),
                "recording_fps": int(settings.get("recording_fps", 5)),
                "detection_ms": int(settings.get("detection_ms", 1000)),
                "zones": list(settings.get("ignore_zones") or [])}

    @staticmethod
    def camera_id(name: str) -> Optional[int]:
        """the camera of a name at the relay (stream_name), None for another name"""
        return int(name[3:]) if name.startswith("cam") and name[3:].isdigit() else None

    def available(self) -> bool:
        return self._infrastructure.available("cameras")

    def scan(self, user_id: int) -> Optional[list[dict]]:
        """looks for cameras now (the node's discoverers, all at once), keeps them, resolves the streams of the ones that
        have none yet and relays them. new ones are the user's. all cameras afterwards, None if the node could not scan"""
        found = self._scan_node()
        if found is None:
            return None
        ids = self._db.save_cameras(user_id, found)
        self._refresh(ids)
        logger.info(f"camera scan: {len(found)} found, {len(ids)} kept")
        return self._db.get_cameras()

    def _scan_node(self) -> Optional[list[dict]]:
        """what the node's discoverers find now (Camera.to_dict, with mac), None if the node could not scan"""
        response = self._infrastructure.cameras("post", "/cameras/scan", timeout=SCAN_SECONDS + 60, json={"timeout": SCAN_SECONDS})
        if response is None or response.status_code != 200:
            logger.error(f"camera scan failed: {response.status_code if response is not None else 'no camera relay'}")
            return None
        return response.json().get("cameras", [])

    def _refresh(self, ids: list[int]) -> None:
        """the streams of the enabled cameras ids that have none yet, resolved, then the relay gets every enabled camera (sync)"""
        all_cameras = self._db.get_cameras()
        hosts = {camera["id"]: camera["host"] for camera in all_cameras}
        enabled = {camera["id"] for camera in all_cameras if camera.get("enabled", True)}
        streams = {camera["id"]: camera["streams"] for camera in self._db.relay_cameras()}
        for camera_id in ids:
            if camera_id not in enabled:
                continue
            # none yet, or still at another address (a camera moved before its mac was known, found again by its uid)
            if not streams.get(camera_id) or any(self._url_host(url) not in ("", hosts.get(camera_id))
                                                and self._is_address(self._url_host(url)) for url in streams[camera_id].values()):
                self._resolve(camera_id)
        self.sync()

    def recheck_later(self) -> None:
        """an automatic scan for moved cameras (recheck) in a thread of its own, so the caller (an event, a failed stream
        or snapshot) does not wait for it"""
        if self._recheck_due():
            threading.Thread(target=self.recheck, name="camera-recheck", daemon=True).start()

    def _recheck_due(self) -> bool:
        return self._rechecked_at is None or time.monotonic() - self._rechecked_at >= RECHECK_SECONDS

    def recheck(self) -> list[int]:
        """a camera is unreachable (its feed interrupted, its stream or snapshot failed): looks for the cameras again (the
        node's scan) and keeps what it finds for the known cameras only (ChatDB.save_cameras, add_new False), so a camera
        found at another address by its uid or its mac is moved there with its streams, and relays them again. at most once
        in RECHECK_SECONDS, and one at a time. the ids of the known cameras found, [] if none or not due"""
        if not self._recheck_lock.acquire(blocking=False):
            return []
        try:
            if not self._recheck_due():
                return []
            self._rechecked_at = time.monotonic()
            found = self._scan_node()
            if not found:
                return []
            ids = self._db.save_cameras(0, found, add_new=False)
            self._refresh(ids)
            logger.info(f"camera recheck: {len(found)} found, {len(ids)} known cameras kept")
            return ids
        finally:
            self._recheck_lock.release()

    def _record_state_event(self, camera_id: int, kind: str, started_at: float, ended_at: Optional[float]) -> Optional[int]:
        """logs a camera_disabled / camera_enabled event via the existing camera_events table"""
        user_id = self._db.camera_user(camera_id)
        if user_id is None:
            return None
        event = {"uid": f"{kind}:{camera_id}:{uuid.uuid4().hex}", "kind": kind,
                 "started_at": started_at, "ended_at": ended_at}
        saved = self._db.save_camera_event(camera_id, user_id, event, "", MESSAGES[kind], "", [])
        if saved is None:
            return None
        event_id, _ = saved
        self._db.set_camera_event_notified(event_id, NOTIFIED_ENDED)
        self._alert(event_id)
        return event_id

    def update(self, camera_id: int, label: Optional[str] = None, username: Optional[str] = None,
               password: Optional[str] = None, enabled: Optional[bool] = None,
               cloud_password: Optional[str] = None) -> Optional[dict]:
        """the label, login, enabled state and TP-Link cloud password. a new login resolves the streams again. toggling
        enabled logs camera_disabled / camera_enabled events and syncs the relay, and switches the camera's own privacy
        mode if its vendor has one (a Tapo): off before it is enabled again, on after it is disabled. None for unknown
        cameras"""
        before = self._db.get_camera(camera_id)
        if before is None:
            return None
        was_enabled = bool(before.get("enabled", True))
        now_enabled = was_enabled if enabled is None else bool(enabled)
        if not was_enabled and now_enabled:
            self._privacy_mode(camera_id, False, username=username, password=password,
                               cloud_password=cloud_password)     # lens open before its stream is relayed
        if not self._db.update_camera(camera_id, label, username, password, enabled, cloud_password):
            return None
        if was_enabled and not now_enabled:
            now = time.time()
            self._db.close_open_camera_events(camera_id, now)
            self._record_state_event(camera_id, CAMERA_DISABLED, now, None)
            self.sync()
            self._privacy_mode(camera_id, True)
        elif not was_enabled and now_enabled:
            now = time.time()
            self._db.close_open_camera_events(camera_id, now, (CAMERA_DISABLED,))
            self._record_state_event(camera_id, CAMERA_ENABLED, now, now)
            if username is not None or password is not None:
                self._resolve(camera_id)
            self.sync()
        elif now_enabled and (username is not None or password is not None):
            self._resolve(camera_id)
            self.sync()
        return self._db.get_camera(camera_id)

    def resolve(self, camera_id: int) -> Optional[dict]:
        """the camera's streams again (e.g. it was set up differently), None for unknown cameras"""
        camera = self._db.get_camera(camera_id)
        if camera is None:
            return None
        if not camera.get("enabled", True):
            return camera
        self._resolve(camera_id)
        self.sync()
        return self._db.get_camera(camera_id)

    def delete(self, camera_id: int) -> bool:
        if not self._db.delete_camera(camera_id):
            return False
        self.sync()
        return True

    def stream(self, camera_id: int, kind: str) -> Optional[Response]:
        """the node's open MP4 response of the camera's main or sub stream (the caller passes it on and closes it). a
        stream the relay does not know (the node restarted) is synced once more. None for unknown cameras or no stream"""
        camera = self._db.get_camera(camera_id)
        if kind not in (CameraStream.MAIN, CameraStream.SUB) or camera is None or not camera.get("enabled", True):
            return None
        route = f"/cameras/{self.stream_name(camera_id)}/{self._playable_kind(camera_id, kind)}.mp4"
        response = self._infrastructure.cameras("get", route, timeout=STREAM_TIMEOUT, stream=True)
        if response is not None and response.status_code == 404 and self.sync():
            response.close()
            response = self._infrastructure.cameras("get", route, timeout=STREAM_TIMEOUT, stream=True)
        if response is None or response.status_code != 200:
            if response is not None:
                response.close()
            if response is not None:
                self.recheck_later()      # the relay is there but has no picture of it
            return None
        return response

    def _playable_kind(self, camera_id: int, kind: str) -> str:
        """kind, unless the camera has no such stream the relay can serve as MP4 (a sub stream in MJPEG, e.g. a Tapo
        C100): then the main stream, which every viewer can play"""
        streams = {s["kind"]: s for s in (self._db.get_camera(camera_id) or {}).get("streams", [])}
        wanted = streams.get(kind)
        if wanted is not None and CameraStream(kind, "", wanted.get("codec", "")).playable():
            return kind
        return CameraStream.MAIN if kind != CameraStream.MAIN and CameraStream.MAIN in streams else kind

    def start_talk(self, camera_id: int) -> Optional[str]:
        """push-to-talk to the camera's speaker: the token of the node's session the audio goes through (talk), None for
        unknown cameras, a camera that takes no audio (no RTSP backchannel) or no camera relay. a stream the relay does not
        know (the node restarted) is synced once more"""
        camera = self._db.get_camera(camera_id)
        if camera is None or not camera.get("enabled", True):
            return None
        route = f"/cameras/{self.stream_name(camera_id)}/talk"
        response = self._infrastructure.cameras("post", route, timeout=TALK_START_TIMEOUT)
        if response is not None and response.status_code == 404 and self.sync():
            response = self._infrastructure.cameras("post", route, timeout=TALK_START_TIMEOUT)
        if response is None or response.status_code != 200:
            logger.info(f"camera {camera_id} talk not started: {response.status_code if response is not None else 'no camera relay'}")
            return None
        return response.json().get("token")

    def talk(self, token: str, audio: Iterable[bytes]) -> bool:
        """the talk's audio (raw PCM 16 bit 16 kHz mono) to the node as it comes, one streamed upload: blocks until audio
        ends, which ends the talk. False if the node did not take it"""
        response = self._infrastructure.cameras("put", f"/cameras/talk/{token}", timeout=TALK_TIMEOUT, data=audio)
        return response is not None and response.status_code == 200

    def snapshot(self, camera_id: int) -> Optional[bytes]:
        camera = self._db.get_camera(camera_id)
        if camera is None or not camera.get("enabled", True):
            return None
        route = f"/cameras/{self.stream_name(camera_id)}/snapshot"
        response = self._infrastructure.cameras("get", route, timeout=15)
        if response is not None and response.status_code == 404 and self.sync():
            response = self._infrastructure.cameras("get", route, timeout=15)
        if response is not None and response.status_code != 200:
            self.recheck_later()
        return response.content if response is not None and response.status_code == 200 else None

    def zoom(self, camera_id: int, direction: str = "", position: Optional[float] = None) -> Optional[dict]:
        """#309 the camera's optical zoom: {"supported", "position"} (position 0.0 wide to 1.0 tele, None if unknown), moved
        in or out a step (direction) or to position if given. the node asks the camera over ONVIF with its login, which
        the hub keeps (camera_source). supported False for a camera without ONVIF or without a zoom. None for unknown
        cameras or no camera relay, or if the node refused"""
        camera = self._db.get_camera(camera_id)
        if camera is None or not camera.get("enabled", True):
            return None
        source = self._db.camera_source(camera_id)
        if source is None:
            return None
        if not source["camera"].get("onvif_url"):
            return {"supported": False, "position": None}
        response = self._infrastructure.cameras("post", "/cameras/zoom", timeout=ZOOM_TIMEOUT,
                                                json={**source, "direction": direction, "position": position})
        if response is None:
            return None
        if response.status_code == 404:
            return {"supported": False, "position": None}
        if response.status_code != 200:
            logger.info(f"zoom of camera {camera_id} failed: {response.status_code}")
            return None
        answer = response.json()
        return {"supported": bool(answer.get("supported")), "position": answer.get("position")}

    def trigger_deterrence(self, camera_id: int, spotlight: bool = False, siren: bool = False,
                           active: bool = True, test: bool = False) -> Optional[dict]:
        """#310 triggers or stops a camera's spotlight/floodlight or siren via the node's ONVIF/vendor endpoint"""
        camera = self._db.get_camera(camera_id)
        if camera is None or not camera.get("enabled", True):
            return None
        source = self._db.camera_source(camera_id)
        if source is None:
            return None
        if not source["camera"].get("onvif_url"):
            return {"supported": False, "spotlight": False, "siren": False, "detail": "the camera has no ONVIF"}
        if active and not test:
            with self._test_deterrence_lock:
                if self._test_deterrence is not None and self._test_deterrence[0] == int(camera_id):
                    self._test_deterrence = None     # a real alarm holds them now
        response = self._infrastructure.cameras(
            "post", "/cameras/deterrence", timeout=ZOOM_TIMEOUT,
            json={**source, "spotlight": bool(spotlight), "siren": bool(siren), "active": bool(active)},
        )
        if response is None or response.status_code != 200:
            logger.info(f"deterrence of camera {camera_id} failed: {response.status_code if response is not None else 'no relay'}")
            return None
        return response.json()

    def flip(self, camera_id: int, flipped: Optional[bool] = None) -> Optional[dict]:
        """whether the camera turns its picture by 180 degrees itself (mounted upside down), set so first if flipped is
        given. the node asks the camera (its vendor command or ONVIF) with its login, which the hub keeps
        (camera_source). {"supported", "flipped", "detail"}: supported False if the camera has no ONVIF or no rotation
        setting, or did not take it. a state the camera reports is kept as its setting flip_upside_down. None for an
        unknown camera or no camera relay, or if the node refused"""
        if self._db.get_camera(camera_id) is None:
            return None
        source = self._db.camera_source(camera_id)
        if source is None:
            return None
        if not source["camera"].get("onvif_url"):
            return {"supported": False, "flipped": None, "detail": "the camera has no ONVIF"}
        response = self._infrastructure.cameras("post", "/cameras/flip", timeout=ZOOM_TIMEOUT,
                                                json={**source, "flipped": flipped})
        if response is None or response.status_code != 200:
            logger.info(f"flip of camera {camera_id} failed: {response.status_code if response is not None else 'no relay'}")
            return None
        answer = response.json()
        result = {"supported": bool(answer.get("supported")), "flipped": answer.get("flipped"),
                  "detail": str(answer.get("detail") or "")}
        if result["supported"] and result["flipped"] is not None:
            self._db.update_camera_settings(camera_id, flip_upside_down=bool(result["flipped"]))
        return result

    def _privacy_mode(self, camera_id: int, privacy: bool, username: Optional[str] = None,
                      password: Optional[str] = None, cloud_password: Optional[str] = None) -> None:
        """the camera's own privacy mode on or off, through the node (POST /cameras/privacy). best effort: a camera
        whose vendor has no privacy mode, or that does not take it, is enabled and disabled as before"""
        try:
            source = self._db.camera_source(camera_id)
            if source is None:
                return
            if username is not None:
                source["username"] = username
            if password is not None:
                source["password"] = password
            if cloud_password is not None:
                source["cloud_password"] = cloud_password
            response = self._infrastructure.cameras("post", "/cameras/privacy", timeout=PRIVACY_TIMEOUT,
                                                    json={**source, "privacy": privacy})
            if response is None or response.status_code != 200:
                logger.warning(f"privacy mode of camera {camera_id} not switched: "
                               f"{response.status_code if response is not None else 'no relay'}")
                return
            answer = response.json()
            if not answer.get("supported"):
                logger.warning(f"privacy mode of camera {camera_id} not switched: {answer.get('detail') or 'not supported'}")
        except Exception as e:
            logger.warning(f"privacy mode of camera {camera_id} not switched: {type(e).__name__}")

    def sync(self) -> bool:
        """the relay gets every camera with streams, with their logins"""
        cameras = [{"name": self.stream_name(camera["id"]), "username": camera["username"], "password": camera["password"],
                    "streams": camera["streams"], "feed": camera["feed"], "detection": self.detection(camera["settings"])}
                   for camera in self._db.relay_cameras()]
        response = self._infrastructure.cameras("put", "/cameras/streams", timeout=SYNC_TIMEOUT, json={"cameras": cameras})
        if response is None or response.status_code != 200:
            logger.error(f"camera relay sync failed: {response.status_code if response is not None else 'no camera relay'}")
            return False
        return True

    @staticmethod
    def _url_host(url: str) -> str:
        return urlsplit(url).hostname or ""

    @staticmethod
    def _is_address(host: str) -> bool:
        try:
            ipaddress.ip_address(host)
            return True
        except ValueError:
            return False

    @staticmethod
    def stream_name(camera_id: int) -> str:
        """the camera's name at the relay"""
        return f"cam{camera_id}"

    def live_detections(self) -> dict:
        """what the detection found last on each camera, for the live view: {"cameras": {camera id: [{kind, label,
        box, score}]}}, the faces with their names (unknown: "face", as the node's label). a camera that is disabled or
        gone is left out, its boxes are never shown. no camera relay or no detection: no cameras"""
        response = self._infrastructure.cameras("get", "/cameras/detections", timeout=EVENTS_TIMEOUT)
        if response is None or response.status_code != 200:
            return {"cameras": {}, "detection": False}
        data = response.json()
        enabled = {self.stream_name(c["id"]): c["id"] for c in self._db.get_cameras() if c.get("enabled", True)}
        cameras = {}
        for name, found in (data.get("cameras") or {}).items():
            if name not in enabled:
                continue
            boxes = []
            for box in found.get("boxes") or []:
                if len(box.get("box") or []) != 4:
                    continue
                item = {k: v for k, v in box.items() if k != "embedding"}
                if box.get("kind") == "face" and box.get("embedding"):
                    known = self._db.match_camera_face(array("f", box["embedding"]).tobytes(), FACE_MATCH_DISTANCE)
                    if known and known[1]:
                        item["label"] = known[1]
                boxes.append(item)
            cameras[str(enabled[name])] = boxes
        return {"cameras": cameras, "detection": bool(data.get("detection", True))}

    def _fetch_events(self, revision: int) -> Optional[dict]:
        response = self._infrastructure.cameras("get", f"/cameras/events?since={int(revision)}", timeout=EVENTS_TIMEOUT)
        if response is None or response.status_code != 200:
            return None
        return response.json()

    def _store_event(self, event: dict) -> bool:
        """one event of the node (CameraEvent.to_dict) into the db: its snapshot into the image store, its faces named
        if they are known people, then kept as their groups ask (log_mode: text drops the pictures, none forgets the
        event for good) and the companions told when it ended (_notify). False for an event of an unknown camera
        (deleted meanwhile) or one forgotten before"""
        camera_id = self.camera_id(event.get("camera", ""))
        user_id = self._db.camera_user(camera_id) if camera_id is not None else None
        if user_id is None or self._db.camera_event_suppressed(event.get("uid", "")):
            return False
        camera = self._db.get_camera(camera_id)
        if camera is None or not camera.get("enabled", True):
            return False
        settings = camera["settings"]
        if event.get("kind") == "motion" and not settings["motion_enabled"]:
            return False        # #273 a movement alone is no event on this camera (a later person, animal, ... is)
        image_key = ""
        if event.get("image") and self._image_store is not None:
            try:
                image_key = self._image_store.store_uploaded_image(base64.b64decode(event["image"]))
            except ValueError as e:
                logger.warning(f"snapshot of a camera {camera_id} event not stored: {e}")
        faces, names = [], set()
        for face in event.get("faces") or []:
            embedding = array("f", face.get("embedding") or []).tobytes()
            known = self._db.match_camera_face(embedding, FACE_MATCH_DISTANCE) if embedding else None
            if known:
                names.add(known[1])
            faces.append({"box": face.get("box", []), "score": face.get("score", 0), "embedding": embedding,
                          "face_id": known[0] if known else None})
        names = sorted(names)
        message = self.message(event["kind"], names, event.get("detail") or "", event.get("boxes"), int(event.get("person_count") or 0))
        saved = self._db.save_camera_event(camera_id, user_id, event, ", ".join(names), message, image_key, faces)
        if saved is None:
            return False
        event_id, old_key = saved
        if event.get("kind") == FEED_INTERRUPTED and not event.get("ended_at"):
            self.recheck_later()        # the camera may have got another address
        self._forget_images([old_key] if old_key else [])
        if event["kind"] in (FEED_INTERRUPTED, CAMERA_DOWN) and not settings["feed_interrupted_enabled"]:
            self._forget_images(self._db.reduce_camera_event(event_id, True))       # switched off: forgotten for good
            return False
        self._escalate(event_id)        # an interrupted feed that lasted its camera's grace time is camera_down
        mode = max(self.log_mode(self._db.get_camera_event(event_id)), settings.get("log_mode") or LOG_IMAGES, key=LOG_MODES.index)
        if mode != LOG_IMAGES:
            self._without_clip.add(event_id)            # its later chunks never bring pictures or sound back
            self._next_chunks.pop(event_id, None)
            self._forget_images(self._db.reduce_camera_event(event_id, mode == LOG_NONE))
            if mode == LOG_NONE:
                return True
        elif self._image_store is not None and event_id not in self._without_clip:
            self._store_clips(event_id, event)
        self._alert(event_id)
        self._notify(event_id)
        return True

    def _forget_images(self, keys: list[str]) -> None:
        """the image files of keys no event, clip frame or message needs any more"""
        for key in keys:
            if self._image_store is not None and not self._db.camera_image_in_use(key):
                self._image_store.remove(key)

    def _notify(self, event_id: int, now: Optional[float] = None) -> bool:
        """#273 the companions that hear of the camera events (ChatDB.surveillance_companions) get a calendar row each
        (kind SURVEILLANCE_KIND, note "<event id>: <message>", SurveillanceJob) once the event ended, and once more when
        all its faces became known later (someone named them). not for events that ended longer than NOTIFY_SECONDS ago.
        only a camera_down event, an interrupted feed that lasted its camera's grace time (going on or ended): a short
        interruption is no news. #316 not for an event that is not important by the alarm rules (it counts as told, so a
        later rule change or a transcript does not bring it up again). True if the companions were told now"""
        now = now or time.time()
        event = self._db.get_camera_event(event_id)
        if event is None or (event["ended_at"] and now - event["ended_at"] > NOTIFY_SECONDS):
            return False
        if event["kind"] == FEED_INTERRUPTED:
            return False
        if event["kind"] in (CAMERA_DOWN, *URGENT_KINDS):
            notified = NOTIFIED_ENDED       # #273 at once, also while it goes on
        elif not event["ended_at"]:
            return False
        else:
            notified = NOTIFIED_KNOWN if all(face["name"] for face in event["faces"]) else NOTIFIED_ENDED
        if event["notified"] >= notified:
            return False
        if self._waits_for_transcript(event, now):
            return False                # #301 the companions are not time critical: told once the transcript is known
        self._db.set_camera_event_notified(event_id, notified)
        if self._db.camera_event_category(event) == "not_important":
            return False                # #316 not important by the alarm rules: the companions hear nothing of it
        companions = self._db.surveillance_companions()
        for companion in companions:
            self._db.add_companion_row(companion["id"], clock.to_db(clock.now()), self._db.SURVEILLANCE_KIND,
                                       f"{event_id}: {event['message']}")
        if companions and self._wake is not None:
            self._wake()
        return True

    def categories(self) -> dict:
        """#287 the category of each event kind and the alarms of each category (ChatDB.get_camera_categories), with the
        categories and alarms there are"""
        return {**self._db.get_camera_categories(), "categories": list(self._db.CAMERA_CATEGORIES),
                "alarm_kinds": list(self._db.CAMERA_ALARMS), "colors": self._db.get_camera_kind_colors()}

    def update_categories(self, kinds: Optional[dict] = None, alarms: Optional[dict] = None,
                          colors: Optional[dict] = None) -> Optional[dict]:
        """#287 the categories of the kinds given and the alarms of the categories given, for the next events. #294 and
        the colours of the kinds given (None: the kind's own colour again). None for an unknown kind, category or alarm,
        or a colour that is not "#RRGGBB". checked before anything is stored"""
        if colors and not self._db._camera_kind_colors_valid(colors):
            return None
        if not self._db.set_camera_categories(kinds, alarms):
            return None
        return self.categories() if self._db.set_camera_kind_colors(colors or {}) else None

    def alarm_rules(self) -> dict:
        """#294 the priority-ordered alarm rules, with the kinds, categories and days a rule can have"""
        from app.common.camera_alarm_rules import CameraAlarmRules
        return {"rules": self._db.get_camera_alarm_rules(), "kinds": list(CameraAlarmRules.KINDS),
                "categories": list(self._db.CAMERA_CATEGORIES), "days": list(CameraAlarmRules.DAYS)}

    def update_alarm_rules(self, rules: list[dict]) -> Optional[dict]:
        """#294 all alarm rules in their order. None for a rule that is not valid"""
        return self.alarm_rules() if self._db.set_camera_alarm_rules(rules) else None

    def export_archive(self) -> bytes:
        """#329 the surveillance settings and the known people (with their features and face crops) as one .tar.gz
        (CameraSettingsArchive)"""
        from app.utils.camera_settings_archive import CameraSettingsArchive
        from app.utils.face_embedder import FaceEmbedder
        self._fill_missing_face_crops()
        return CameraSettingsArchive.pack(self.export_settings(), self._db.export_camera_people(), FaceEmbedder.MODEL)

    def import_archive(self, user_id: int, raw: bytes) -> tuple[Optional[dict], Optional[str]]:
        """#329 an export file: the .tar.gz (settings and known people, merged) or an older settings json.
        (counts, None) or (None, why), then nothing is stored"""
        from app.utils.camera_settings_archive import CameraSettingsArchive
        settings, people, problem = CameraSettingsArchive.unpack(raw)
        if problem is not None:
            return None, problem
        problem = self._db.camera_settings_import_problem(settings)
        if problem is not None:
            return None, problem
        prepared = self._imported_people(people) if people is not None else None
        result, problem = self.import_settings(user_id, settings)
        if problem is not None:
            return None, problem
        if prepared is not None:
            result.update(self._db.merge_camera_people(user_id, prepared[0]))
            result["samples_not_imported"] = prepared[1]
        return result, None

    def _imported_people(self, people: dict) -> tuple[list[dict], int]:
        """#329 the imported people ready to merge (merge_camera_people): their features as they are if they were made
        with this hub's face model, else made anew from their crops. samples that cannot be used are counted"""
        from app.utils.face_embedder import FaceEmbedder
        same_model = (people.get("model") or FaceEmbedder.MODEL) == FaceEmbedder.MODEL
        embedder = None if same_model else FaceEmbedder()
        skipped = 0
        ready = []
        for person in people["people"]:
            samples = []
            for sample in person.get("samples") or []:
                embedding = sample.get("embedding")
                if not same_model:
                    embedding = embedder.embed(sample["crop"]) if sample.get("crop") else None
                if not embedding or len(embedding) != 128 * 4:
                    skipped += 1
                    continue
                samples.append({"embedding": embedding, "crop": sample.get("crop")})
            ready.append({"name": person["name"].strip(), "group": person.get("group"), "samples": samples})
        if skipped:
            logger.warning(f"{skipped} imported face samples not used (no usable features or crop)")
        return ready, skipped

    def export_settings(self) -> dict:
        """the surveillance settings as one json object (ChatDB.export_camera_settings), the map background image as
        base64 in camera_map.image (None: no image). the cameras' logins are in it in plain text"""
        data = self._db.export_camera_settings()
        image_key = data["camera_map"].pop("_image_key")
        image = self.map_image() if image_key else None
        if image is not None:
            data["camera_map"]["image"] = base64.b64encode(image[0]).decode("ascii")
        # #310 the uploaded warning clips and alarm scripts, so the names in the situations find their files on
        # another hub
        data["alarm_clips"] = self._alarm_files_for_export("clip")
        data["alarm_scripts"] = self._alarm_files_for_export("script")
        return data

    def _alarm_file_owner(self, kind: str):
        return self._alarm_engine.clip_player() if kind == "clip" else self._alarm_engine.script_runner()

    def _alarm_files_for_export(self, kind: str) -> list[dict]:
        owner = self._alarm_file_owner(kind)
        files = []
        for name in (owner.list_clips() if kind == "clip" else owner.list_scripts()):
            try:
                files.append({"name": name, "data": base64.b64encode((owner.directory() / name).read_bytes()).decode("ascii")})
            except OSError:
                pass
        return files

    def import_settings(self, user_id: int, data) -> tuple[Optional[dict], Optional[str]]:
        """stores exported surveillance settings (ChatDB.import_camera_settings). (counts, None), or (None, why) for a
        file that is not valid: then nothing is stored. the map image: stored when the file has one, removed when it
        has camera_map.image null, kept when the file has no camera_map. the relay hears of the cameras afterwards"""
        problem = self._db.camera_settings_import_problem(data)
        if problem is not None:
            return None, problem
        camera_map = data.get("camera_map") or {}
        image = None
        if camera_map.get("image"):
            try:
                image = base64.b64decode(camera_map["image"], validate=True)
            except ValueError:
                return None, "the map image is not valid"
            if self._image_size(image) == (0, 0):
                return None, "the map image is not a PNG, JPEG or WebP image"
        alarm_files = {}     # #310 checked before anything is stored
        from app.common.alarm_situation import AlarmSituation
        for key, kind in (("alarm_clips", "clip"), ("alarm_scripts", "script")):
            if key not in data:
                continue
            alarm_files[kind] = []
            for f in data[key]:
                valid = AlarmSituation.valid_clip_name(f["name"]) if kind == "clip" else AlarmSituation.valid_script_name(f["name"])
                if not valid:
                    return None, f"a {'warning clip' if kind == 'clip' else 'script'} name is not valid"
                try:
                    alarm_files[kind].append((f["name"], base64.b64decode(f["data"], validate=True)))
                except ValueError:
                    return None, "a warning clip or script is not valid"
        result = self._db.import_camera_settings(user_id, data)
        for kind, files in alarm_files.items():
            owner = self._alarm_file_owner(kind)
            if not files:
                continue
            owner.directory().mkdir(parents=True, exist_ok=True)
            for name, content in files:
                (owner.directory() / name).write_bytes(content)     # same name: the exported file replaces it
            result["alarm_clips" if kind == "clip" else "alarm_scripts"] = len(files)
        if image is not None:
            self.set_map_image(image)
        elif "image" in camera_map and camera_map["image"] is None and "camera_map" in data:
            self.delete_map_image()
        self.sync()
        result.pop("camera_ids", None)
        return result, None

    def alarm_engine(self) -> AlarmEngine:
        return self._alarm_engine

    def alarm_status(self, now: Optional[float] = None) -> dict:
        return self._alarm_engine.status(now)

    def store_alarm_file(self, kind: str, filename: str, data: bytes, overwrite: bool = False,
                         keep_both: bool = False) -> dict:
        """#310 a warning clip ("clip") or script ("script") uploaded from an app, stored in the hub's alarm clips or
        scripts folder. {"name", kind list} or {"exists": True}; ValueError for a file that is not accepted"""
        engine = self._alarm_engine
        owner = engine.clip_player() if kind == "clip" else engine.script_runner()
        stored = owner.store(filename, data, overwrite, keep_both)
        key = "warning_clips" if kind == "clip" else "scripts"
        return {**stored, key: owner.list_clips() if kind == "clip" else owner.list_scripts()}

    def start_test_deterrence(self, camera_id: int, spotlight: bool, siren: bool) -> Optional[dict]:
        """#310 a test alarm's camera spotlight and/or siren on camera_id, switched as a real alarm switches them.
        a test deterrence still on (this or another camera) is switched off first. stores nothing"""
        self.stop_test_deterrence()
        result = self.trigger_deterrence(camera_id, spotlight, siren, True, test=True)
        with self._test_deterrence_lock:     # after the switch: switching on is not a real alarm taking over
            self._test_deterrence = (int(camera_id), bool(spotlight), bool(siren))
        if result is None or not result.get("supported"):
            logger.info(f"test deterrence of camera {camera_id}: {(result or {}).get('detail', 'no answer')}")
        return result

    def stop_test_deterrence(self) -> None:
        """#310 switches off the spotlight and siren a test alarm switched on (Stop / We're safe of a test alarm).
        not if a real alarm switched them on since: that alarm switches them off itself"""
        with self._test_deterrence_lock:
            test, self._test_deterrence = self._test_deterrence, None
        if test is not None:
            self.trigger_deterrence(test[0], test[1], test[2], False)

    def play_test_warning_clip(self, camera_id: int, filename: str) -> bool:
        """#310 a test alarm's warning clip on the camera's speaker, the playback of a real alarm. stores nothing"""
        return self._alarm_engine.clip_player().play_test(camera_id, filename)

    def stop_test_warning_clip(self) -> None:
        """#310 ends the test alarm's warning clip"""
        self._alarm_engine.clip_player().stop_test()

    def list_alarm_situations(self) -> list[dict]:
        return self._db.get_alarm_situations()

    def create_alarm_situation(self, name: str, controls: Optional[dict] = None,
                               categories: Optional[dict] = None) -> Optional[dict]:
        return self._db.create_alarm_situation(name, controls, categories)

    def update_alarm_situation(self, situation_id: int, name: Optional[str] = None,
                               controls: Optional[dict] = None, categories: Optional[dict] = None) -> Optional[dict]:
        return self._db.update_alarm_situation(situation_id, name, controls, categories)

    def delete_alarm_situation(self, situation_id: int) -> bool:
        return self._db.delete_alarm_situation(situation_id)

    def activate_alarm_situation(self, situation_id: int) -> Optional[dict]:
        return self._db.set_active_alarm_situation(situation_id)

    def mark_alarm_safe(self, user_id: Optional[int] = None, event_id: Optional[int] = None,
                        snooze_minutes: Optional[int] = None, now: Optional[float] = None) -> dict:
        return self._alarm_engine.mark_safe(user_id=user_id, event_id=event_id, snooze_minutes=snooze_minutes, now=now)

    def clear_alarm_snooze(self) -> dict:
        return self._alarm_engine.clear_snooze()

    def tick_alarms(self, now: Optional[float] = None) -> int:
        return self._alarm_engine.tick(now)

    def _send_alarm_to_users(self, payload: dict) -> None:
        for user_id in self._db.surveillance_users():
            MessageQueue().send_data(payload, user_id=user_id, session=None)

    def _alert(self, event_id: int, now: Optional[float] = None) -> bool:
        """#287/#310 evaluates the event against the active alarm situation (persistence, escalation, known-person delay,
        cooldown, global snooze, client actions, camera deterrence, warning clip, script). True if an alarm or pre-alarm fired"""
        now = now or time.time()
        event = self._db.get_camera_event(event_id)
        if event is None:
            return False
        category = self._db.camera_event_category(event)
        outcome = self._alarm_engine.evaluate(event, category, now=now)
        return outcome in ("fired", "pre_alarm", "delayed_known_person")

    # #287 what an alarm of ChatDB.CAMERA_ALARMS does: the method called with the event and its category
    ALARMS = {"notify": "_alarm_notify"}

    def _alarm_notify(self, event: dict, category: str) -> None:
        """#287 a notification on the apps (chat, surveillance) of every user who may use the surveillance tool: the
        camera_alert message, waiting for an app that is not connected"""
        camera = (self._db.get_camera(event["camera_id"]) or {}).get("name") or f"camera {event['camera_id']}"
        alert = {"event_id": event["id"], "camera_id": event["camera_id"], "camera": camera, "kind": event["kind"],
                 "category": category, "message": event["message"] or MESSAGES.get(event["kind"], event["kind"]),
                 "started_at": event["started_at"]}
        for user_id in self._db.surveillance_users():
            MessageQueue().send_data({"camera_alert": alert}, user_id=user_id, session=None)
        logger.info(f"camera event {event['id']} ({event['kind']}, {category}): notified")

    def _store_clips(self, event_id: int, event: dict) -> None:
        """#273 the event's clip from the node into the image store: each chunk sealed since the last pull (clip_chunks,
        the node keeps them from clip_first on and forgets each once fetched), the frames after the ones before, the
        sound joined to the sound before. its sound is transcribed once the last chunk is here (clip_complete). a node
        from before the chunks (no clip_chunks): its whole clip once it is complete"""
        chunks = event.get("clip_chunks")
        if not isinstance(chunks, int):
            if event.get("clip_complete") and event.get("clip") and not self._db.get_camera_event_frames(event_id) and \
                    self._store_clip(event_id, event["uid"]):
                self._transcribe(event_id)
            return
        number = max(self._next_chunks.get(event_id, 0), int(event.get("clip_first") or 0))
        fetched = False
        while number < chunks and self._store_clip(event_id, event["uid"], number):
            number, fetched = number + 1, True
        if event.get("clip_complete") and number >= chunks:
            self._next_chunks.pop(event_id, None)
            if fetched:
                self._transcribe(event_id)
        else:
            self._next_chunks[event_id] = number

    def _store_clip(self, event_id: int, uid: str, chunk: Optional[int] = None) -> bool:
        """#273 a chunk of the event's clip from the node (GET /cameras/events/{uid}/clip?chunk=, without: the whole clip
        of a node from before the chunks) into the image store, after the frames and the sound before. False: not
        fetched"""
        route = f"/cameras/events/{uid}/clip" + (f"?chunk={int(chunk)}" if chunk is not None else "")
        response = self._infrastructure.cameras("get", route, timeout=EVENTS_TIMEOUT)
        if response is None or response.status_code != 200:
            logger.info(f"clip of camera event {event_id} not fetched: {response.status_code if response is not None else 'no camera relay'}")
            return False
        frames = []
        for frame in response.json().get("frames", []):
            try:
                frames.append((float(frame["at"]), self._image_store.store_uploaded_image(base64.b64decode(frame["image"]))))
            except (KeyError, ValueError) as e:
                logger.warning(f"a clip frame of camera event {event_id} not stored: {e}")
        before = self._db.get_camera_event(event_id) or {}
        audio = self._store_clip_audio(event_id, response.json().get("audio"), before)
        if frames or audio:
            self._db.save_camera_event_frames(event_id, frames, audio)
        if audio and before.get("audio_key") and before["audio_key"] != audio[1]:
            self._forget_images([before["audio_key"]])     # the sound joined anew replaced it
        return True

    def _store_clip_audio(self, event_id: int, audio: Optional[dict], event: dict) -> Optional[tuple[float, str]]:
        """#301 a chunk's sound from the node ({at, wav (base64)}, None: a camera without a microphone) into the image
        store, joined to the event's sound before (joined_audio): (when the event's sound begins, its key), None without
        or when it has it already"""
        if not audio:
            return None
        try:
            at, wav = float(audio["at"]), base64.b64decode(audio["wav"])
            if event.get("audio_key") and event.get("audio_at") is not None:
                path = self._image_store.path(event["audio_key"])
                before = path.read_bytes() if path.is_file() else b""
                wav, at = self.joined_audio(before, float(event["audio_at"]), wav, at), float(event["audio_at"])
                if wav is None:
                    return None
            return at, self._image_store.store_uploaded_audio(wav)
        except (KeyError, TypeError, ValueError) as e:
            logger.warning(f"the sound of camera event {event_id} not stored: {e}")
            return None

    @staticmethod
    def joined_audio(before: bytes, before_at: float, wav: bytes, at: float) -> Optional[bytes]:
        """#301 the WAV (16 bit mono) of the sound before (beginning at before_at) with a chunk's sound (wav, beginning at
        at) at its place: a gap between them silence, a part they share the chunk's. None: nothing new (the chunk
        is in it already, or begins before it) or a chunk that can't be read or has another rate"""
        rate, pcm = ClipTranscriber.wav_pcm(wav)
        old_rate, old = ClipTranscriber.wav_pcm(before)
        if not pcm or (old and old_rate != rate):
            return None
        start = round((at - before_at) * rate) * 2
        if start < 0 or start + len(pcm) <= len(old):
            return None
        out = io.BytesIO()
        with wave.open(out, "wb") as data:
            data.setnchannels(1)
            data.setsampwidth(2)
            data.setframerate(rate)
            data.writeframes(old[:start] + bytes(max(0, start - len(old))) + pcm)
        return out.getvalue()

    def _transcribe(self, event_id: int) -> None:
        """#301 the event's whole clip sound to the speech to text (once its last chunk is stored), the companions told
        without a transcript when there is no speech to text node. nothing without sound"""
        event = self._db.get_camera_event(event_id)
        if event is None or not event["audio_key"] or self._image_store is None:
            return
        path = self._image_store.path(event["audio_key"])
        if not self._transcriber.add(event_id, path.read_bytes() if path.is_file() else b""):
            self._transcript_done(event_id)         # no speech to text node: the companions are told without it

    def _transcript_done(self, event_id: int) -> None:
        """#301 the clip's sound was transcribed (or not): the companions that waited for it are told now"""
        self._transcripts_done.add(event_id)
        self._notify(event_id)

    def _waits_for_transcript(self, event: dict, now: float) -> bool:
        """#301 whether the companions wait for the clip's transcript: the event may have sound (its camera records it,
        a speech to text node is there), the transcript is not known yet, and the event ended less than
        TRANSCRIPT_WAIT_SECONDS ago (or goes on)"""
        if event.get("transcript") or event["id"] in self._transcripts_done or not self._transcriber.available():
            return False
        if event["ended_at"] and now - event["ended_at"] > TRANSCRIPT_WAIT_SECONDS:
            return False
        camera = self._db.get_camera(event["camera_id"])
        if camera is None or not (camera.get("settings") or {}).get("audio_enabled", True):
            return False
        frames = self._db.get_camera_event_frames(event["id"])
        if frames and event.get("audio_at") is None:
            return False                                # the clip is stored and has no sound
        return event["kind"] not in (FEED_INTERRUPTED, CAMERA_DOWN)

    def _run(self) -> None:
        while not self._stopped.wait(EVENTS_POLL_SECONDS):
            try:
                if self.available():
                    self.pull()
                    self._read_missing_info()
                self.check_feeds()
                self.tick_alarms()
                self.tell_waiting()
                if time.monotonic() - self._last_prune > PRUNE_SECONDS:
                    self._last_prune = time.monotonic()
                    self.prune()
            except Exception as e:
                logger.error(f"camera events failed: {e!r}")

    def _read_missing_info(self) -> None:
        """the enabled cameras that have streams but whose info was never read (added before the info was kept), each
        resolved once more while the hub runs (which reads it), so it shows in their settings without scanning or saving
        them again"""
        for camera in self._db.get_cameras():
            if (camera["id"] in self._info_checked or camera.get("info") or not camera.get("streams")
                    or not camera.get("enabled", True)):
                continue
            self._info_checked.add(camera["id"])
            self._resolve(camera["id"])

    def _resolve(self, camera_id: int) -> None:
        source = self._db.camera_source(camera_id)
        if source is None:
            return
        response = self._infrastructure.cameras("post", "/cameras/resolve", timeout=RESOLVE_TIMEOUT, json=source)
        if response is None or response.status_code != 200:
            logger.error(f"streams of camera {camera_id} not resolved: {response.status_code if response is not None else 'no camera relay'}")
            return
        answer = response.json()
        streams = answer.get("streams", [])
        if any(s["kind"] in (CameraStream.MAIN, CameraStream.SUB) for s in streams):
            status = "ok"
        else:
            status = "no stream found" if source["username"] else "needs login"
        self._db.set_camera_streams(camera_id, streams, status)
        info = answer.get("info")       # a node from before does not send it
        if isinstance(info, dict) and info:
            self._db.set_camera_info(camera_id, info)
