import base64
import uuid

from .clip_audio import ClipAudio


class CameraEvent:
    """#273 one thing the camera detection saw on one camera: from the start of a motion to its end (#288 not cut at
    MAX_SECONDS any more, a movement, a fire or a sound is one event until it stops, its clip is recorded in chunks of
    at most MAX_CLIP_FRAMES frames and CHUNK_SECONDS of sound, so a long event is recorded whole).
    it begins as MOTION and only goes up (PERSON, FACE) as the stages find more, each time with the frame that showed it
    (snapshot) and what was found in it (boxes, the faces with their features). revision: the CameraDetector's count at
    its last change, the hub asks for what changed since the count it saw.
    its clip: one frame every CLIP_SECONDS (#302: 5 a second) from PRE_ROLL_SECONDS before its start (the CameraWatch's recent frames,
    seed_clip) to POST_ROLL_SECONDS after its end (add_frame while it goes on and after it ended). complete_clip when the
    post roll is over (or the stream ended), the hub fetches the clip then (CameraDetector.clip).
    a chunk that is full (max_clip_frames at its frame rate, or CHUNK_SECONDS of sound) is sealed: numbered 0, 1, 2, ...
    and kept for the hub, the next frame begins the next chunk. complete_clip seals the last one. the hub fetches the
    sealed chunks (clip_chunk) while the event goes on, the node forgets each once fetched (drop_chunk) or when it keeps
    too many (keep_chunks), clip_first is the oldest one it still has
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
    MAX_SECONDS = 120           # #288 a chunk of the clip: MAX_SECONDS and its pre and post roll (MAX_CLIP_FRAMES)
    MIN_MOTION_SECONDS = 2.0    # #288 a plain motion (nothing found in it) shorter than this is not published
    MAX_FACES = 4
    CLIP_SECONDS = 0.2          # #302 one clip frame every 0.2 s: 5 a second (was 1)
    CLIP_JITTER = 0.06          # a frame that comes this much early still counts for the next one
    PRE_ROLL_SECONDS = 5.0
    POST_ROLL_SECONDS = 5.0
    CHUNK_SECONDS = PRE_ROLL_SECONDS + MAX_SECONDS + POST_ROLL_SECONDS     # the most sound a chunk of the clip keeps
    MAX_CLIP_FRAMES = int(CHUNK_SECONDS / CLIP_SECONDS) + 2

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
        self._clip: list[tuple[float, bytes]] = []                  # the chunk recording now
        self._chunks: dict[int, tuple[list[tuple[float, bytes]], ClipAudio]] = {}    # the sealed ones still kept, by number
        self._clip_chunks = 0           # how many chunks were sealed, also the ones fetched and forgotten
        self._sealed_frames = 0         # their frames
        self._last_clip: float | None = None    # when the clip's last frame was taken
        self._clip_complete = False
        self._clip_seconds = self.CLIP_SECONDS
        self._audio = ClipAudio()           # #301 the camera's sound over the clip
        self._detail = ""
        self._person_count = 0
        self._detected_at = started_at      # #302 when the frame its snapshot and boxes come from was taken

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

    def detected_at(self) -> float:
        """#302 when the frame the snapshot and the boxes come from was taken: the frame the detection ran on (for faces
        the sub stream's frame, also when the snapshot is the sharp main stream's). a jump to the event goes there"""
        return self._detected_at

    def set_detected(self, boxes: list[dict], snapshot: bytes, detail: str = "", at: float | None = None) -> bool:
        """an event of its own found more (other labels in its boxes, another sound): with this frame. True if it changed"""
        labels = sorted({b.get("label", "") for b in boxes})
        if labels == sorted({b.get("label", "") for b in self._boxes}) and detail == self._detail:
            return False
        self._boxes, self._detail = [dict(b) for b in boxes], detail
        self._snapshot = snapshot or self._snapshot
        if snapshot and at is not None:
            self._detected_at = at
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

    def touch(self, now: float) -> None:
        """something still moves"""
        self._last_seen = now

    def end(self, now: float) -> None:
        """it is over (now): it ended with the last frame that moved (or the last flame, the last sound heard, touch), an
        interrupted feed as long as it lasted"""
        if self._kind == self.FEED_INTERRUPTED:
            self._ended_at = max(now, self._started_at)
        else:
            self._ended_at = min(max(self._last_seen, self._started_at), now)

    def is_short_motion(self) -> bool:
        """#288 a plain motion (nothing found in it) that lasted less than MIN_MOTION_SECONDS: until its last frame that
        moved, or its end"""
        last = self._ended_at if self._ended_at is not None else self._last_seen
        return self._kind == self.MOTION and last - self._started_at < self.MIN_MOTION_SECONDS

    @classmethod
    def is_clip_time(cls, last: float | None, now: float, clip_seconds: float = CLIP_SECONDS) -> bool:
        """whether a frame taken at now is the next clip frame after the one taken at last (None: there is none yet),
        clip frames clip_seconds apart (#302: the camera's recording fps)"""
        return last is None or now - last >= clip_seconds - min(cls.CLIP_JITTER, clip_seconds * cls.CLIP_JITTER / cls.CLIP_SECONDS)

    @classmethod
    def max_clip_frames(cls, clip_seconds: float = CLIP_SECONDS) -> int:
        """#302 the most frames a chunk of the clip keeps: CHUNK_SECONDS at its frame rate"""
        return int(cls.CHUNK_SECONDS / clip_seconds) + 2

    def set_clip_seconds(self, clip_seconds: float) -> None:
        """#302 the time between two frames of its clip (the camera's recording fps), for the frames still to come"""
        self._clip_seconds = clip_seconds

    def seed_clip(self, recent: list[tuple[float, bytes]], audio: list[tuple[float, bytes]] = ()) -> None:
        """the clip begins with the camera's recent frames [(taken at, jpeg)] of the PRE_ROLL_SECONDS before the start,
        #301 its sound with the recent sound [(heard from, pcm)] of then"""
        self._clip = [(t, jpeg) for t, jpeg in recent if self._started_at - self.PRE_ROLL_SECONDS <= t <= self._started_at]
        self._last_clip = self._clip[-1][0] if self._clip else None
        self._audio.seed(list(audio), self._started_at - self.PRE_ROLL_SECONDS, self._started_at)

    def add_frame(self, jpeg: bytes, now: float) -> bool:
        """a frame of the camera taken at now: into the clip if it is the next one at its frame rate, until
        POST_ROLL_SECONDS after the end. a full chunk is sealed first, the frame begins the next one. True: a chunk was
        sealed (the hub is to hear of it)"""
        clip_seconds = self._clip_seconds
        if self._clip_complete or (self.ended() and now > self.clip_until()) or \
                not self.is_clip_time(self._last_clip, now, clip_seconds):
            return False
        sealed = len(self._clip) >= self.max_clip_frames(clip_seconds) and self._seal()
        self._clip.append((now, jpeg))
        self._last_clip = now
        return sealed

    def add_audio(self, pcm: bytes, at: float) -> bool:
        """#301 a piece of the camera's sound heard from at on: into the clip's sound until POST_ROLL_SECONDS after the
        end. a chunk with CHUNK_SECONDS of sound is sealed first, the piece begins the next one. True: a chunk was sealed"""
        if self._clip_complete or (self.ended() and at > self.clip_until()):
            return False
        sealed = self._audio.seconds() >= self.CHUNK_SECONDS and self._seal()
        self._audio.add(pcm, at)
        return sealed

    def _seal(self) -> bool:
        """the chunk recording now is kept for the hub with the next number, a new one begins. False: it had nothing"""
        if not self._clip and not self._audio.seconds():
            return False
        self._chunks[self._clip_chunks] = (self._clip, self._audio)
        self._sealed_frames += len(self._clip)
        self._clip_chunks += 1
        self._clip, self._audio = [], ClipAudio()
        return True

    def clip_until(self) -> float | None:
        """the end of the clip: POST_ROLL_SECONDS after the end, None while it goes on"""
        return None if self._ended_at is None else self._ended_at + self.POST_ROLL_SECONDS

    def clip_due(self, now: float) -> bool:
        """it ended and its post roll is over at now"""
        return self.ended() and now >= self.clip_until()

    def complete_clip(self) -> None:
        """no more frames: the clip is what it got up to the end of the post roll, its last chunk sealed"""
        until = self.clip_until()
        if until is not None:
            self._clip = [(t, jpeg) for t, jpeg in self._clip if t <= until]
            self._audio.trim(until)
        self._seal()
        self._clip_complete = True

    def clip_complete(self) -> bool:
        return self._clip_complete

    def clip_times(self) -> list[float]:
        """when the frames it still keeps were taken: of its sealed chunks and of the one recording now"""
        chunks = self._chunks
        return [t for number in sorted(list(chunks)) for t, _ in chunks.get(number, ([], None))[0]] + \
               [t for t, _ in list(self._clip)]

    def clip_chunks(self) -> int:
        """how many chunks of its clip were sealed (also the ones the hub fetched)"""
        return self._clip_chunks

    def clip_first(self) -> int:
        """the number of the oldest sealed chunk it still keeps, clip_chunks() when it keeps none"""
        return min(list(self._chunks), default=self._clip_chunks)

    def clip_chunk(self, number: int | None = None) -> dict | None:
        """a sealed chunk of the clip as the hub gets it (GET /cameras/events/{uid}/clip): {"chunk": its number,
        "frames": [{at, image (base64 JPEG)}] oldest first, "audio": #301 its sound (ClipAudio.to_dict) or None}. number
        None: the oldest one kept. None when it is not kept (not sealed yet, forgotten)"""
        number = self.clip_first() if number is None else number
        chunk = self._chunks.get(number)
        if chunk is None:
            return None
        frames, audio = chunk
        return {"chunk": number, "frames": [{"at": t, "image": base64.b64encode(jpeg).decode()} for t, jpeg in frames],
                "audio": audio.to_dict()}

    def drop_chunk(self, number: int) -> None:
        """forgets a sealed chunk (the hub fetched it)"""
        self._chunks.pop(number, None)

    def keep_chunks(self, count: int) -> int:
        """forgets all but its newest count sealed chunks (the CameraDetector keeps only so many): how many it keeps"""
        for number in sorted(list(self._chunks))[:max(0, len(self._chunks) - max(0, count))]:
            self._chunks.pop(number, None)
        return len(self._chunks)

    def found_people(self, people: list[dict], snapshot: bytes, animals: list[dict] | None = None,
                     at: float | None = None) -> bool:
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
        if at is not None:
            self._detected_at = at
        return True

    def _animal_count(self) -> int:
        return sum(1 for b in self._boxes if b["kind"] == self.ANIMAL)

    def _object_boxes(self, people: list[dict], animals: list[dict]) -> list[dict]:
        return self.object_boxes(people, animals)

    @classmethod
    def object_boxes(cls, people: list[dict], animals: list[dict]) -> list[dict]:
        """the boxes of the people and animals the object detector found: [{kind, label, box, score}]"""
        return [{"kind": cls.PERSON, "label": cls.PERSON, "box": p["box"], "score": p["score"]} for p in people] + \
               [{"kind": cls.ANIMAL, "label": a.get("label", cls.ANIMAL), "box": a["box"], "score": a["score"]} for a in animals]

    def found_faces(self, faces: list[dict], people: list[dict], snapshot: bytes, at: float | None = None) -> bool:
        """the FaceDetector found faces: FACE with this frame. more faces later (or more certain ones) replace them.
        True if it changed"""
        if not faces:
            return False
        if self._kind == self.FACE and (len(faces), max(f["score"] for f in faces)) <= \
                (len(self._faces), max(f["score"] for f in self._faces)):
            return False
        self._kind, self._snapshot = self.FACE, snapshot
        if at is not None:
            self._detected_at = at
        self._faces = [dict(face) for face in faces[:self.MAX_FACES]]
        self._person_count = max(self._person_count, len(people), len(self._faces))
        animals = [b for b in self._boxes if b["kind"] == self.ANIMAL]
        self._boxes = self._object_boxes(people, []) + animals + \
                      [{"kind": self.FACE, "label": self.FACE, "box": f["box"], "score": f["score"]} for f in self._faces]
        return True

    def to_dict(self) -> dict:
        """what the hub gets (GET /cameras/events): the snapshot as base64 JPEG, ended_at None while it goes on. clip:
        how many clip frames it recorded, clip_chunks: how many chunks of them were sealed for the hub to fetch
        (CameraDetector.clip), clip_first: the oldest one still kept, clip_complete: the last chunk is sealed"""
        return {"uid": self._uid, "camera": self._camera, "kind": self._kind, "started_at": self._started_at,
                "ended_at": self._ended_at, "revision": self._revision, "boxes": [dict(b) for b in self._boxes],
                "faces": self.faces(), "image": base64.b64encode(self._snapshot).decode(),
                "clip": self._sealed_frames + len(self._clip), "clip_chunks": self._clip_chunks,
                "clip_first": self.clip_first(), "clip_complete": self._clip_complete, "detail": self._detail,
                "person_count": self._person_count, "detected_at": self._detected_at}
