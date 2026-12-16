import base64
import os
import threading
import time
from array import array
from typing import Iterable, Optional

from requests.models import Response

from app.common import get_logger, MessageQueue
from app.common.camera import CameraStream
from app.utils import clock
from app.utils.db import ChatDB
logger = get_logger()

SCAN_SECONDS = 8            # how long the node's discoverers listen
RESOLVE_TIMEOUT = 90        # seconds for one camera's streams (ONVIF, else RTSP paths one after the other)
SYNC_TIMEOUT = 30
STREAM_TIMEOUT = (5, 30)    # connect, then the longest gap between two pieces of a live stream
TALK_START_TIMEOUT = 30     # the node's go2rtc connects to the camera and asks for its backchannel
TALK_TIMEOUT = (5, 60)      # connect, then the longest wait for the node's answer after the talk's audio ended
EVENTS_POLL_SECONDS = 5     # #273 how often the hub fetches the detection's events from the node
EVENTS_TIMEOUT = 30
EVENT_DAYS = float(os.getenv("HUB_CAMERA_EVENT_DAYS", "14"))   # events (and their snapshots) older than this are deleted
PRUNE_SECONDS = 3600
FACE_MATCH_DISTANCE = 1 - 0.363     # SFace's cosine threshold as sqlite-vec's cosine distance
FEED_INTERRUPTED = "feed_interrupted"       # #273 the camera's picture is gone (stream lost, black or flat colour screen)
CAMERA_DOWN = "camera_down"                 # #273 an interrupted feed that lasted its camera's grace time (escalated here)
ANIMAL, FIRE = "animal", "fire"             # #273 animals (the node's object detector), flames or smoke (its FireDetector)
AUDIO_KINDS = ("glass_break", "alarm", "barking", "baby_cry")     # #273 what the cameras' microphones heard (AudioDetector)
MESSAGES = {"motion": "movement detected", "person": "person detected", "face": "face detected",
            FEED_INTERRUPTED: "feed interrupted", CAMERA_DOWN: "camera down", ANIMAL: "animal detected",
            FIRE: "fire detected", "glass_break": "breaking glass heard", "alarm": "alarm heard",
            "barking": "barking heard", "baby_cry": "baby crying heard"}
URGENT_KINDS = (FIRE, "glass_break", "alarm")   # #273 the companions hear of them at once, not only once they ended
# #273 what an event keeps: the most detailed its faces' groups ask for (db CAMERA_LOG_MODES, most detailed first),
# images for an event without faces and for unknown or ungrouped faces; never more than its camera's log_mode allows
LOG_IMAGES, LOG_TEXT, LOG_NONE = "images", "text", "none"
LOG_MODES = (LOG_IMAGES, LOG_TEXT, LOG_NONE)
# #273 how much an event matters to a companion, 0.0 - 1.0: by its kind without faces, else its faces' most important
KIND_IMPORTANCE = {"motion": 0.1, "person": 0.5, "face": 0.5, FEED_INTERRUPTED: 0.2, CAMERA_DOWN: 0.9, ANIMAL: 0.3,
                   FIRE: 0.95, "glass_break": 0.9, "alarm": 0.9, "baby_cry": 0.75, "barking": 0.35}
GROUP_PERSON_IMPORTANCE = 0.6   # #273 several people at once, none of them known
UNKNOWN_IMPORTANCE = 0.95       # an unknown or ungrouped face
GROUP_IMPORTANCE = {LOG_IMAGES: 0.8, LOG_TEXT: 0.4, LOG_NONE: 0.1}     # a new group's, unless it is given
GROUP_COLOR = "#66BB6A"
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
        self._image_store = image_store
        self._boot = ""         # #273 the node's boot of the events fetched last, its revisions count from there
        self._revision = 0
        self._last_prune = 0.0
        self._wake = None       # #273 CompanionScheduler.wake: a camera event row for the companions is due
        self._stopped = threading.Event()
        self._thread: Optional[threading.Thread] = None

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
        """#273 the clip of the event: [{id, at}], one frame a second, oldest first. None for unknown events"""
        frames = self._db.get_camera_event_frames(event_id)
        return None if frames is None else [{"id": f["id"], "at": f["at"]} for f in frames]

    def event_frame(self, event_id: int, frame_id: int) -> Optional[bytes]:
        """#273 the JPEG of one frame of the event's clip, None for unknown events or frames"""
        frame = next((f for f in self._db.get_camera_event_frames(event_id) or [] if f["id"] == frame_id), None)
        if frame is None or self._image_store is None:
            return None
        path = self._image_store.path(frame["image_key"])
        return path.read_bytes() if path.is_file() else None

    def list_faces(self) -> list[dict]:
        return self._db.get_camera_faces()

    def add_face(self, user_id: int, name: str, event_face_id: int, group_id: Optional[int] = None) -> Optional[dict]:
        """#273 an event's face is name's (a known person from now on, their next events say so, in group_id when given):
        {id, name, event_id} with the event named anew, None for unknown faces. the companions hear of the event once more
        when that made all its faces known (_notify). what the event keeps stays: a group counts for the next events"""
        face = self._db.add_camera_face(user_id, name, event_face_id, group_id)
        if face is not None:
            event = self._db.get_camera_event(face["event_id"])
            names = sorted({f["name"] for f in event["faces"] if f["name"]})
            self._db.set_camera_event_label(event["id"], ", ".join(names),
                                            self.message(event["kind"], names, "", event["boxes"], event["person_count"]))
            self._notify(event["id"])
        return face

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
        """#273 deletes the events older than EVENT_DAYS and the snapshots and clip frames nobody needs any more: how
        many images"""
        keys = self._db.prune_camera_events((now or time.time()) - EVENT_DAYS * 86400)
        for key in keys:
            if self._image_store is not None:
                self._image_store.remove(key)
        return len(keys)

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
        response = self._infrastructure.cameras("post", "/cameras/scan", timeout=SCAN_SECONDS + 60, json={"timeout": SCAN_SECONDS})
        if response is None or response.status_code != 200:
            logger.error(f"camera scan failed: {response.status_code if response is not None else 'no camera relay'}")
            return None
        found = response.json().get("cameras", [])
        ids = self._db.save_cameras(user_id, found)
        streamless = {camera["id"] for camera in self._db.get_cameras() if not camera["streams"]}
        for camera_id in ids:
            if camera_id in streamless:
                self._resolve(camera_id)
        self.sync()
        logger.info(f"camera scan: {len(found)} found, {len(ids)} kept")
        return self._db.get_cameras()

    def update(self, camera_id: int, label: Optional[str] = None, username: Optional[str] = None,
               password: Optional[str] = None) -> Optional[dict]:
        """the label and the camera's login. a new login resolves the streams again. None for unknown cameras"""
        if not self._db.update_camera(camera_id, label, username, password):
            return None
        if username is not None or password is not None:
            self._resolve(camera_id)
            self.sync()
        return self._db.get_camera(camera_id)

    def resolve(self, camera_id: int) -> Optional[dict]:
        """the camera's streams again (e.g. it was set up differently), None for unknown cameras"""
        if self._db.get_camera(camera_id) is None:
            return None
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
        if kind not in (CameraStream.MAIN, CameraStream.SUB) or self._db.get_camera(camera_id) is None:
            return None
        route = f"/cameras/{self.stream_name(camera_id)}/{self._playable_kind(camera_id, kind)}.mp4"
        response = self._infrastructure.cameras("get", route, timeout=STREAM_TIMEOUT, stream=True)
        if response is not None and response.status_code == 404 and self.sync():
            response.close()
            response = self._infrastructure.cameras("get", route, timeout=STREAM_TIMEOUT, stream=True)
        if response is None or response.status_code != 200:
            if response is not None:
                response.close()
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
        if self._db.get_camera(camera_id) is None:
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
        if self._db.get_camera(camera_id) is None:
            return None
        route = f"/cameras/{self.stream_name(camera_id)}/snapshot"
        response = self._infrastructure.cameras("get", route, timeout=15)
        if response is not None and response.status_code == 404 and self.sync():
            response = self._infrastructure.cameras("get", route, timeout=15)
        return response.content if response is not None and response.status_code == 200 else None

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
    def stream_name(camera_id: int) -> str:
        """the camera's name at the relay"""
        return f"cam{camera_id}"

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
        settings = self._db.get_camera(camera_id)["settings"]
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
        self._forget_images([old_key] if old_key else [])
        if event["kind"] in (FEED_INTERRUPTED, CAMERA_DOWN) and not settings["feed_interrupted_enabled"]:
            self._forget_images(self._db.reduce_camera_event(event_id, True))       # switched off: forgotten for good
            return False
        self._escalate(event_id)        # an interrupted feed that lasted its camera's grace time is camera_down
        mode = max(self.log_mode(self._db.get_camera_event(event_id)), settings.get("log_mode") or LOG_IMAGES, key=LOG_MODES.index)
        if mode != LOG_IMAGES:
            self._forget_images(self._db.reduce_camera_event(event_id, mode == LOG_NONE))
            if mode == LOG_NONE:
                return True
        elif event.get("clip_complete") and event.get("clip") and self._image_store is not None and \
                not self._db.get_camera_event_frames(event_id):
            self._store_clip(event_id, event["uid"])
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
        interruption is no news. True if the companions were told now"""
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
        self._db.set_camera_event_notified(event_id, notified)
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
                "alarm_kinds": list(self._db.CAMERA_ALARMS)}

    def update_categories(self, kinds: Optional[dict] = None, alarms: Optional[dict] = None) -> Optional[dict]:
        """#287 the categories of the kinds given and the alarms of the categories given, for the next events. None for
        an unknown kind, category or alarm"""
        return self.categories() if self._db.set_camera_categories(kinds, alarms) else None

    def _alert(self, event_id: int, now: Optional[float] = None) -> bool:
        """#287 the alarms of the event's category, once per event, as soon as it is stored (a fire while it burns). not
        for events that ended longer than ALARM_SECONDS ago (a restarted hub fetches old ones again), nor for a short interrupted feed's own category unless it
        has alarms. True if alarms went off now"""
        now = now or time.time()
        event = self._db.get_camera_event(event_id)
        if event is None or event["alerted"] or now - (event["ended_at"] or now) > self.ALARM_SECONDS:
            return False
        category = self._db.camera_kind_category(event["kind"])
        alarms = [alarm for alarm in self._db.get_camera_categories()["alarms"].get(category, []) if alarm in self.ALARMS]
        if not alarms or not self._db.set_camera_event_alerted(event_id):
            return False
        for alarm in alarms:
            getattr(self, self.ALARMS[alarm])(event, category)
        return True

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

    def _store_clip(self, event_id: int, uid: str) -> None:
        """#273 the event's complete clip from the node (GET /cameras/events/{uid}/clip) into the image store, once"""
        response = self._infrastructure.cameras("get", f"/cameras/events/{uid}/clip", timeout=EVENTS_TIMEOUT)
        if response is None or response.status_code != 200:
            logger.info(f"clip of camera event {event_id} not fetched: {response.status_code if response is not None else 'no camera relay'}")
            return
        frames = []
        for frame in response.json().get("frames", []):
            try:
                frames.append((float(frame["at"]), self._image_store.store_uploaded_image(base64.b64decode(frame["image"]))))
            except (KeyError, ValueError) as e:
                logger.warning(f"a clip frame of camera event {event_id} not stored: {e}")
        if frames:
            self._db.save_camera_event_frames(event_id, frames)

    def _run(self) -> None:
        while not self._stopped.wait(EVENTS_POLL_SECONDS):
            try:
                if self.available():
                    self.pull()
                self.check_feeds()
                if time.monotonic() - self._last_prune > PRUNE_SECONDS:
                    self._last_prune = time.monotonic()
                    self.prune()
            except Exception as e:
                logger.error(f"camera events failed: {e!r}")

    def _resolve(self, camera_id: int) -> None:
        source = self._db.camera_source(camera_id)
        if source is None:
            return
        response = self._infrastructure.cameras("post", "/cameras/resolve", timeout=RESOLVE_TIMEOUT, json=source)
        if response is None or response.status_code != 200:
            logger.error(f"streams of camera {camera_id} not resolved: {response.status_code if response is not None else 'no camera relay'}")
            return
        streams = response.json().get("streams", [])
        if any(s["kind"] in (CameraStream.MAIN, CameraStream.SUB) for s in streams):
            status = "ok"
        else:
            status = "no stream found" if source["username"] else "needs login"
        self._db.set_camera_streams(camera_id, streams, status)
