import base64
import uuid


class CameraEvent:
    """#273 one thing the camera detection saw on one camera: from the start of a motion to its end (#288 a movement is not cut
    at MAX_SECONDS any more, only a fire or a sound is).
    it begins as MOTION and only goes up (PERSON, FACE) as the stages find more, each time with the frame that showed it
    (snapshot) and what was found in it (boxes, the faces with their features). revision: the CameraDetector's count at
    its last change, the hub asks for what changed since the count it saw.
    its clip: one frame every CLIP_SECONDS from PRE_ROLL_SECONDS before its start (the CameraWatch's recent frames,
    seed_clip) to POST_ROLL_SECONDS after its end (add_frame while it goes on and after it ended). complete_clip when the
    post roll is over (or the stream ended), the hub fetches the clip then (CameraDetector.clip).
    FEED_INTERRUPTED is another kind of event: the camera's picture is gone (the stream stopped, or a black or flat
    colour screen came, CameraWatch), detail says which. it has no end but the picture's return (not MAX_SECONDS), no clip,
    and no snapshot (empty) while the stream itself is gone.
    a movement goes up by RANK: MOTION, ANIMAL (the object detector found animals: their labels, dog, cat, cow, ... in
    the boxes), PERSON, FACE. person_count: the most people seen in one frame at once, their boxes all of them.
    FIRE (flames or smoke, FireDetector) and the sounds (AUDIO_KINDS, AudioDetector) are events of their own (detected),
    beside the movement: a fire or a sound with its clip like a movement (detail: what was heard)"""

    MOTION, PERSON, FACE, FEED_INTERRUPTED = "motion", "person", "face", "feed_interrupted"
    ANIMAL, FIRE = "animal", "fire"
    GLASS_BREAK, ALARM, BARKING, BABY_CRY = "glass_break", "alarm", "barking", "baby_cry"
    AUDIO_KINDS = (GLASS_BREAK, ALARM, BARKING, BABY_CRY)
    KINDS = (MOTION, ANIMAL, PERSON, FACE, FEED_INTERRUPTED, FIRE) + AUDIO_KINDS
    RANK = {MOTION: 0, ANIMAL: 1, PERSON: 2, FACE: 3}
    MAX_SECONDS = 120           # a fire or a sound that goes on this long is cut, the next frame begins the next event
    MIN_MOTION_SECONDS = 2.0    # #288 a plain motion (nothing found in it) shorter than this is not published
    MAX_FACES = 4
    CLIP_SECONDS = 1.0          # one clip frame a second
    CLIP_JITTER = 0.25          # a frame that comes this much early still counts for the next second
    PRE_ROLL_SECONDS = 5.0
    POST_ROLL_SECONDS = 5.0
    MAX_CLIP_FRAMES = int(PRE_ROLL_SECONDS + MAX_SECONDS + POST_ROLL_SECONDS) + 2

    def __init__(self, camera: str, started_at: float, snapshot: bytes, region: list[float] | None = None):
        self._uid = uuid.uuid4().hex
        self._camera = camera
        self._kind = self.MOTION
        self._started_at = started_at
        self._last_seen = started_at
        self._ended_at: float | None = None
        self._snapshot = snapshot
        self._boxes = [{"kind": self.MOTION, "box": list(region)}] if region else []
        self._faces: list[dict] = []
        self._revision = 0
        self._clip: list[tuple[float, bytes]] = []
        self._clip_complete = False
        self._detail = ""
        self._person_count = 0

    @classmethod
    def interrupted(cls, camera: str, started_at: float, detail: str, snapshot: bytes = b"") -> "CameraEvent":
        """the camera's feed is interrupted since started_at (what is wrong: detail), snapshot: the bad frame, if one came"""
        event = cls(camera, started_at, snapshot)
        event._kind, event._detail, event._clip_complete = cls.FEED_INTERRUPTED, detail, True
        return event

    @classmethod
    def detected(cls, camera: str, kind: str, started_at: float, snapshot: bytes, boxes: list[dict] | None = None,
                 detail: str = "") -> "CameraEvent":
        """an event of its own (FIRE, a sound of AUDIO_KINDS) since started_at: its boxes ({kind, label, box, score}),
        what was heard (detail). each records its clip like a movement (-5 s / +5 s)"""
        event = cls(camera, started_at, snapshot)
        event._kind, event._boxes, event._detail = kind, [dict(b) for b in boxes or []], detail
        return event

    def uid(self) -> str:
        return self._uid

    def camera(self) -> str:
        """the camera's name at the relay (CameraRelay.sync)"""
        return self._camera

    def kind(self) -> str:
        return self._kind

    def snapshot(self) -> bytes:
        return self._snapshot

    def detail(self) -> str:
        """what is wrong with an interrupted feed: "stream lost", "black screen", ..."""
        return self._detail

    def set_interruption(self, detail: str, snapshot: bytes = b"") -> bool:
        """an interrupted feed is wrong in another way now (detail), with the bad frame if one came. True if it changed"""
        if detail == self._detail and not (snapshot and not self._snapshot):
            return False
        self._detail, self._snapshot = detail, snapshot or self._snapshot
        return True

    def set_detected(self, boxes: list[dict], snapshot: bytes, detail: str = "") -> bool:
        """an event of its own found more (other labels in its boxes, another sound): with this frame. True if it changed"""
        labels = sorted({b.get("label", "") for b in boxes})
        if labels == sorted({b.get("label", "") for b in self._boxes}) and detail == self._detail:
            return False
        self._boxes, self._detail = [dict(b) for b in boxes], detail
        self._snapshot = snapshot or self._snapshot
        return True

    def boxes(self) -> list[dict]:
        return [dict(b) for b in self._boxes]

    def person_count(self) -> int:
        return self._person_count

    def faces(self) -> list[dict]:
        return [dict(face) for face in self._faces]

    def started_at(self) -> float:
        return self._started_at

    def last_seen(self) -> float:
        """when it was last seen (or heard) going on"""
        return self._last_seen

    def ended_at(self) -> float | None:
        return self._ended_at

    def ended(self) -> bool:
        return self._ended_at is not None

    def revision(self) -> int:
        return self._revision

    def set_revision(self, revision: int) -> None:
        self._revision = revision

    def is_too_long(self, now: float) -> bool:
        """a fire or a sound that goes on for MAX_SECONDS ends this event, the next frame begins the next one (a movement
        goes on, #288)"""
        return now - self._started_at >= self.MAX_SECONDS

    def touch(self, now: float) -> None:
        """something still moves"""
        self._last_seen = now

    def end(self, now: float) -> None:
        """it is over (now): it ended with the last frame that moved (touch), a fire or a sound at most MAX_SECONDS after
        its start (an interrupted feed as long as it lasted)"""
        if self._kind == self.FEED_INTERRUPTED:
            self._ended_at = max(now, self._started_at)
        else:
            self._ended_at = min(max(self._last_seen, self._started_at), now)
            if self._kind == self.FIRE or self._kind in self.AUDIO_KINDS:
                self._ended_at = min(self._ended_at, self._started_at + self.MAX_SECONDS)

    def is_short_motion(self) -> bool:
        """#288 a plain motion (nothing found in it) that lasted less than MIN_MOTION_SECONDS: until its last frame that
        moved, or its end"""
        last = self._ended_at if self._ended_at is not None else self._last_seen
        return self._kind == self.MOTION and last - self._started_at < self.MIN_MOTION_SECONDS

    @classmethod
    def is_clip_time(cls, last: float | None, now: float) -> bool:
        """whether a frame taken at now is the next clip frame after the one taken at last (None: there is none yet)"""
        return last is None or now - last >= cls.CLIP_SECONDS - cls.CLIP_JITTER

    def seed_clip(self, recent: list[tuple[float, bytes]]) -> None:
        """the clip begins with the camera's recent frames [(taken at, jpeg)] of the PRE_ROLL_SECONDS before the start"""
        self._clip = [(t, jpeg) for t, jpeg in recent if self._started_at - self.PRE_ROLL_SECONDS <= t <= self._started_at]

    def add_frame(self, jpeg: bytes, now: float) -> None:
        """a frame of the camera taken at now: into the clip if it is the next second's, until POST_ROLL_SECONDS after
        the end"""
        if self._clip_complete or (self.ended() and now > self.clip_until()) or len(self._clip) >= self.MAX_CLIP_FRAMES:
            return
        if self.is_clip_time(self._clip[-1][0] if self._clip else None, now):
            self._clip.append((now, jpeg))

    def clip_until(self) -> float | None:
        """the end of the clip: POST_ROLL_SECONDS after the end, None while it goes on"""
        return None if self._ended_at is None else self._ended_at + self.POST_ROLL_SECONDS

    def clip_due(self, now: float) -> bool:
        """it ended and its post roll is over at now"""
        return self.ended() and now >= self.clip_until()

    def complete_clip(self) -> None:
        """no more frames: the clip is what it got up to the end of the post roll"""
        until = self.clip_until()
        if until is not None:
            self._clip = [(t, jpeg) for t, jpeg in self._clip if t <= until]
        self._clip_complete = True

    def clip_complete(self) -> bool:
        return self._clip_complete

    def clip_times(self) -> list[float]:
        """when its clip frames were taken"""
        return [t for t, _ in self._clip]

    def drop_clip(self) -> None:
        """forgets the clip's frames (the CameraDetector keeps only the newest clips)"""
        self._clip = []

    def clip(self) -> list[dict]:
        """the clip as the hub gets it (GET /cameras/events/{uid}/clip): [{at, image (base64 JPEG)}], oldest first"""
        return [{"at": t, "image": base64.b64encode(jpeg).decode()} for t, jpeg in list(self._clip)]

    def found_people(self, people: list[dict], snapshot: bytes, animals: list[dict] | None = None) -> bool:
        """the object detector found people or animals (PersonDetector.detect_objects): up to PERSON or ANIMAL with this
        frame and all their boxes, or more of them than before (person_count: all people at once, the newest snapshot
        shows them). a FACE keeps its sharp frame and boxes, only its count goes up. True if it changed"""
        animals = animals or []
        if (not people and not animals) or self._kind not in self.RANK:
            return False
        kind = self.PERSON if people else self.ANIMAL
        more = len(people) > self._person_count or len(animals) > self._animal_count()
        self._person_count = max(self._person_count, len(people))
        if self._kind == self.FACE or (self.RANK[kind] <= self.RANK[self._kind] and not more):
            return False
        self._kind, self._snapshot = max(kind, self._kind, key=self.RANK.get), snapshot
        self._boxes = self._object_boxes(people, animals)
        return True

    def _animal_count(self) -> int:
        return sum(1 for b in self._boxes if b["kind"] == self.ANIMAL)

    def _object_boxes(self, people: list[dict], animals: list[dict]) -> list[dict]:
        return [{"kind": self.PERSON, "label": self.PERSON, "box": p["box"], "score": p["score"]} for p in people] + \
               [{"kind": self.ANIMAL, "label": a.get("label", self.ANIMAL), "box": a["box"], "score": a["score"]} for a in animals]

    def found_faces(self, faces: list[dict], people: list[dict], snapshot: bytes) -> bool:
        """the FaceDetector found faces: FACE with this frame. more faces later (or more certain ones) replace them.
        True if it changed"""
        if not faces:
            return False
        if self._kind == self.FACE and (len(faces), max(f["score"] for f in faces)) <= \
                (len(self._faces), max(f["score"] for f in self._faces)):
            return False
        self._kind, self._snapshot = self.FACE, snapshot
        self._faces = [dict(face) for face in faces[:self.MAX_FACES]]
        self._person_count = max(self._person_count, len(people), len(self._faces))
        animals = [b for b in self._boxes if b["kind"] == self.ANIMAL]
        self._boxes = self._object_boxes(people, []) + animals + \
                      [{"kind": self.FACE, "label": self.FACE, "box": f["box"], "score": f["score"]} for f in self._faces]
        return True

    def to_dict(self) -> dict:
        """what the hub gets (GET /cameras/events): the snapshot as base64 JPEG, ended_at None while it goes on. clip:
        how many clip frames it has, clip_complete: the hub can fetch them (CameraDetector.clip)"""
        return {"uid": self._uid, "camera": self._camera, "kind": self._kind, "started_at": self._started_at,
                "ended_at": self._ended_at, "revision": self._revision, "boxes": [dict(b) for b in self._boxes],
                "faces": self.faces(), "image": base64.b64encode(self._snapshot).decode(),
                "clip": len(self._clip), "clip_complete": self._clip_complete, "detail": self._detail,
                "person_count": self._person_count}
