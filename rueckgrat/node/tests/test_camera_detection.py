"""#273 the camera detection on the node: the motion gate, the person and face stages (with stand-ins for the nets,
the real OpenCV models only where RG_DETECTION_MODELS points at them), the frame grabber, the events and the relay's
snapshot fallback. no camera, no go2rtc, no download: frames are drawn here, the go2rtc api is a loopback stand-in"""
import base64
import http.server
import io
import os
import subprocess
import threading
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from app.utils.camera_event import CameraEvent
from app.utils.camera_detector import CameraDetector
from app.utils.camera_watch import CameraWatch
from app.utils.face_detector import FaceDetector
from app.utils.frame_grabber import FrameGrabber
from app.utils.motion_gate import MotionGate
from app.utils.person_detector import PersonDetector
from app.utils.yolo_boxes import YoloBoxes

MODELS = os.getenv("RG_DETECTION_MODELS", "")
IMAGE = os.getenv("RG_DETECTION_IMAGE", "")     # a photo with a person and a face in it, for the real models


def frame(block_x: int | None = None, light: int = 90, size=(320, 180)) -> Image.Image:
    """a still scene (a few grey shapes), with a white block at block_x if given"""
    image = Image.new("RGB", size, (light, light, light))
    draw = ImageDraw.Draw(image)
    draw.rectangle([20, 120, 120, 170], fill=(light + 40,) * 3)
    draw.rectangle([200, 20, 300, 60], fill=(light - 40,) * 3)
    if block_x is not None:
        draw.rectangle([block_x, 60, block_x + 30, 110], fill=(250, 250, 250))
    return image


def jpeg(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, "JPEG", quality=90)
    return out.getvalue()


# ---------------------------------------------------------------- MotionGate
def test_a_still_scene_never_moves():
    gate = MotionGate()
    assert not any(gate.feed(frame(), t * 0.5) for t in range(20))
    assert gate.level() < 0.01 and gate.region() == []


def test_a_moving_block_starts_motion_after_four_frames_and_ends_after_the_quiet_time():
    gate = MotionGate(quiet_seconds=5.0)
    for t in range(10):
        gate.feed(frame(), t * 0.2)
    assert not gate.feed(frame(100), 2.0)      # one changed frame is no motion yet
    assert not gate.feed(frame(105), 2.2) and not gate.feed(frame(110), 2.4)   # #302 nor two or three, at 5 frames a second
    assert gate.feed(frame(110), 2.6)
    x0, y0, x1, y1 = gate.region()
    assert 0.25 < x0 < 0.4 and 0.3 < y0 < 0.4 and 0.4 < x1 < 0.5 and 0.6 < y1 < 0.65
    assert gate.feed(frame(), 3.0)              # still moving: quiet for less than 5 s
    assert gate.feed(frame(), 7.0)
    assert not gate.feed(frame(), 8.0) and gate.region() == []


def test_the_light_changing_at_once_is_no_motion():
    gate = MotionGate()
    gate.feed(frame(light=90), 0)
    assert not gate.feed(frame(light=200), 0.5) and not gate.feed(frame(light=200), 1.0)


def test_another_frame_size_starts_the_background_anew():
    gate = MotionGate()
    gate.feed(frame(), 0)
    assert not gate.feed(frame(size=(640, 480)), 0.5)


# ---------------------------------------------------------------- PersonDetector
def logit(p: float) -> float:
    return float(np.log(p / (1 - p)))


class FakeNet:
    """#304 D-FINE-S's outputs with one person (center 0.13125, 0.456 of the frame, size 0.125 x 0.25: 84, 164 to
    164, 324 of the 640 x 640 input) and a cat (class 15) somewhere else"""
    def __init__(self, objects=((0, 0.9, [0.13125, 0.456, 0.125, 0.25]), (15, 0.9, [0.7, 0.7, 0.1, 0.1]))):
        """objects: (COCO class, score, box cx cy w h 0..1) of the queries"""
        self.input = None
        self._objects = objects

    def __call__(self, pixels):
        self.input = pixels
        logits = np.full((1, 300, 80), -10.0, dtype=np.float32)
        boxes = np.zeros((1, 300, 4), dtype=np.float32)
        for q, (cls, score, box) in enumerate(self._objects):
            logits[0, q, cls] = logit(score)
            boxes[0, q] = box
        return logits, boxes


class Models:
    def __init__(self, folder: str = ""):
        self._folder = Path(folder) if folder else None

    def path(self, name):
        if self._folder is None:
            return None
        path = self._folder / name
        return path if path.is_file() else None


def test_person_boxes_come_back_in_shares_of_the_frame():
    net = FakeNet()
    detector = PersonDetector(Models(), net=net)
    rgb = np.zeros((360, 640, 3), dtype=np.uint8)
    rgb[5:20, 10:40] = (255, 0, 0)                      # stretched to 640 x 640, stays red in the first channel
    people = detector.detect(rgb)
    assert net.input.shape == (1, 3, 640, 640) and net.input.dtype == np.float32
    assert net.input[0, 0].max() == pytest.approx(1.0) and net.input[0, 1].max() == 0.0
    assert len(people) == 1 and people[0]["score"] == pytest.approx(0.9, abs=0.001)
    x0, y0, x1, y1 = people[0]["box"]
    assert (x0, y0, x1, y1) == pytest.approx((44 / 640, 0.331, 124 / 640, 0.581), abs=0.002)


def test_without_its_model_the_person_detector_finds_nobody():
    detector = PersonDetector(Models())
    assert not detector.available() and detector.detect(np.zeros((10, 10, 3), dtype=np.uint8)) == []


# ---------------------------------------------------------------- FaceDetector
class FakeYuNet:
    def __init__(self):
        self.sizes = []

    def setInputSize(self, size):
        self.sizes.append(size)

    def detect(self, image):
        h, w = image.shape[:2]
        row = np.zeros(15, dtype=np.float32)
        row[:4] = [w * 0.25, h * 0.25, w * 0.5, h * 0.5]
        row[14] = 0.95
        return 1, np.array([row])


class FakeSFace:
    def alignCrop(self, image, row):
        return image

    def feature(self, aligned):
        return np.ones((1, 128), dtype=np.float32)


def test_faces_are_looked_for_in_the_head_of_each_person_and_scaled_up():
    yunet = FakeYuNet()
    detector = FaceDetector(Models(), detector=yunet, recognizer=FakeSFace())
    rgb = np.zeros((360, 640, 3), dtype=np.uint8)
    faces = detector.detect(rgb, [{"box": [0.5, 0.0, 0.6, 1.0], "score": 0.9}])
    assert len(faces) == 1 and len(faces[0]["embedding"]) == 128 and faces[0]["score"] == 0.95
    assert min(yunet.sizes[0]) >= 64 and max(yunet.sizes[0]) >= FaceDetector.MIN_CROP     # the 64 x 216 head, scaled up
    x0, y0, x1, y1 = faces[0]["box"]
    assert (x0, y0, x1, y1) == pytest.approx((0.525, 0.15, 0.575, 0.45), abs=0.01)


def test_the_same_face_in_two_overlapping_people_counts_once():
    detector = FaceDetector(Models(), detector=FakeYuNet(), recognizer=FakeSFace())
    rgb = np.zeros((360, 640, 3), dtype=np.uint8)
    person = {"box": [0.5, 0.0, 0.6, 1.0], "score": 0.9}
    assert len(detector.detect(rgb, [person, dict(person)])) == 1


def test_similarity_is_the_cosine():
    assert FaceDetector.similarity([1, 0], [1, 0]) == pytest.approx(1.0)
    assert FaceDetector.similarity([1, 0], [0, 1]) == pytest.approx(0.0)
    assert FaceDetector.similarity([0, 0], [1, 0]) == 0.0


@pytest.mark.skipif(not MODELS, reason="RG_DETECTION_MODELS is not set")
def test_the_real_models_load_and_find_nothing_in_an_empty_frame():
    person, face = PersonDetector(Models(MODELS)), FaceDetector(Models(MODELS))
    assert person.available() and face.available()
    empty = np.full((360, 640, 3), 90, dtype=np.uint8)
    assert person.detect(empty) == [] and face.detect(empty) == []


@pytest.mark.skipif(not (MODELS and IMAGE), reason="RG_DETECTION_MODELS / RG_DETECTION_IMAGE are not set")
def test_the_real_models_find_the_person_and_the_face_of_a_photo():
    rgb = np.asarray(Image.open(IMAGE).convert("RGB"))
    people = PersonDetector(Models(MODELS)).detect(rgb)
    assert people and people[0]["score"] > 0.5
    face = FaceDetector(Models(MODELS))
    faces = face.detect(rgb, people)
    assert faces and len(faces[0]["embedding"]) == 128
    again = face.detect(rgb)            # the whole frame: the same face, the same feature
    assert FaceDetector.similarity(faces[0]["embedding"], again[0]["embedding"]) > FaceDetector.MATCH_COSINE


# ---------------------------------------------------------------- FrameGrabber
def test_split_takes_the_complete_jpegs_and_keeps_the_rest():
    a, b = jpeg(frame()), jpeg(frame(100))
    buffer = bytearray(b"junk" + a + b + b[:10])
    assert FrameGrabber.split(buffer) == [a, b] and bytes(buffer) == b[:10]
    buffer += b[10:]
    assert FrameGrabber.split(buffer) == [b] and buffer == bytearray()
    buffer = bytearray(b"xx\xff")
    assert FrameGrabber.split(buffer) == [] and buffer == bytearray(b"\xff")     # maybe the first half of a start


def test_the_grabber_reads_go2rtcs_loopback_rtsp_video_only():
    command = FrameGrabber("rtsp://127.0.0.1:8554/cam1_sub?video").command()
    assert command[command.index("-i") + 1] == "rtsp://127.0.0.1:8554/cam1_sub?video"
    assert "-an" in command and command[-1] == "pipe:1" and "fps=5" in command[command.index("-vf") + 1]


class FakeProcess:
    def __init__(self, data: bytes):
        self.stdout = io.BufferedReader(io.BytesIO(data), buffer_size=7)
        self.ended = False

    def poll(self):
        return 0 if self.ended else None

    def terminate(self):
        self.ended = True

    def wait(self, timeout=None):
        return 0


def test_frames_come_out_one_by_one():
    images = [jpeg(frame(x)) for x in (10, 50, 90)]
    grabber = FrameGrabber("rtsp://x", popen=lambda *a, **k: FakeProcess(b"".join(images)))
    assert grabber.start() and list(grabber.frames()) == images
    grabber.stop()
    assert not grabber.running()


@pytest.mark.skipif(subprocess.run(["which", "ffmpeg"], capture_output=True).returncode != 0, reason="no ffmpeg")
def test_the_real_ffmpeg_writes_small_jpegs_at_the_frame_rate():
    """the grabber's own ffmpeg command, its input a test picture instead of go2rtc (no RTSP server needed)"""
    def popen(command, **kwargs):
        i = command.index("-i")
        command = [c for c in command[:i] if c not in ("-rtsp_transport", "tcp")] + \
                  ["-f", "lavfi", "-i", "testsrc=size=1280x720:rate=10:duration=3"] + command[i + 2:]
        return subprocess.Popen(command, **kwargs)
    grabber = FrameGrabber("rtsp://unused", popen=popen)
    assert grabber.start()
    images = list(grabber.frames())
    grabber.stop()
    assert 13 <= len(images) <= 17      # 3 s at 5 fps
    assert Image.open(io.BytesIO(images[0])).size == (640, 360)


# ---------------------------------------------------------------- CameraWatch, CameraDetector, CameraEvent
class FakePeople:
    def __init__(self, people=None, animals=None):
        self.people = people or []
        self.animals = animals or []
        self.calls = 0

    def detect(self, rgb):
        return self.detect_objects(rgb)["people"]

    def detect_objects(self, rgb):
        self.calls += 1
        return {"people": [dict(p) for p in self.people], "animals": [dict(a) for a in self.animals]}


class FakeFaces:
    def __init__(self, faces=None):
        self.faces = faces or []
        self.calls = 0

    def available(self):
        return True

    def detect(self, rgb, people=None):
        self.calls += 1
        return [dict(f) for f in self.faces]


class FakeGrabber:
    def __init__(self, url):
        self.url, self.stopped = url, False

    def source_url(self):
        return self.url

    def set_fps(self, fps):
        self.fps = fps
        return False

    def stop(self):
        self.stopped = True


PERSON = {"box": [0.3, 0.3, 0.5, 0.6], "score": 0.9}
FACE = {"box": [0.35, 0.32, 0.4, 0.4], "score": 0.92, "embedding": [0.1] * 128}


class NoFire:
    def detect(self, rgb):
        return []


def detector(people=None, faces=None, sharp=None):
    return CameraDetector(lambda stream: f"rtsp://127.0.0.1:8554/{stream}?video", lambda camera: sharp,
                          person=FakePeople(people), face=FakeFaces(faces), grabber=FakeGrabber, start_threads=False,
                          fire=NoFire())


def play(watch: CameraWatch, frames: list[tuple[float, Image.Image]]):
    for t, image in frames:
        watch.process(jpeg(image), t)


def moving(start: float, count: int, step: float = 0.5):
    return [(start + i * step, frame(40 + i * 12)) for i in range(count)]


def test_one_movement_is_one_event_that_ends_after_the_quiet_time():
    det = detector()
    watch = CameraWatch("cam1", FakeGrabber("u"), det)
    play(watch, [(t * 0.2, frame()) for t in range(10)] + moving(2.0, 16, 0.2) + [(t, frame()) for t in (6.0, 8.0, 10.0, 10.2)])
    events = det.events_since(0)["events"]
    assert {e["uid"] for e in events} == {events[0]["uid"]}         # one event, published as it changed
    last = events[-1]
    assert last["kind"] == "motion" and last["ended_at"] == pytest.approx(5.0) and last["started_at"] == 2.6
    assert last["boxes"][0]["kind"] == "motion" and base64.b64decode(last["image"]).startswith(b"\xff\xd8")
    assert watch.event() is None and det.person_detector().calls >= 2


def test_people_and_faces_raise_the_event_with_the_sharp_frame():
    sharp = jpeg(frame(10, size=(1280, 720)))
    det = detector([PERSON], [FACE], sharp=sharp)
    watch = CameraWatch("cam1", FakeGrabber("u"), det)
    play(watch, [(0.0, frame())] + moving(0.5, 4))
    event = watch.event()
    assert event.kind() == "face" and event.snapshot() == sharp
    data = det.events_since(0)
    latest = [e for e in data["events"] if e["uid"] == event.uid()][-1]
    assert [b["kind"] for b in latest["boxes"]] == ["person", "face"] and len(latest["faces"][0]["embedding"]) == 128
    assert det.face_detector().calls == 1           # at most every FACE_SECONDS


def test_events_since_gives_only_what_changed_after_the_revision():
    det = detector()
    a = CameraEvent("cam1", 1.0, b"\xff\xd8a\xff\xd9")
    b = CameraEvent("cam2", 2.0, b"\xff\xd8b\xff\xd9")
    det.publish(a)
    det.publish(b)
    first = det.events_since(0)
    assert first["revision"] == 2 and [e["uid"] for e in first["events"]] == [a.uid(), b.uid()]
    a.end(5.0)
    det.publish(a)
    later = det.events_since(2)
    assert [e["uid"] for e in later["events"]] == [a.uid()] and later["events"][0]["ended_at"] == 1.0
    assert later["boot"] == first["boot"] and det.events_since(3)["events"] == []


def test_the_ring_keeps_the_newest():
    det = detector()
    det.RING = 3
    events = [CameraEvent("cam1", float(i), b"x") for i in range(5)]
    for event in events:
        det.publish(event)
    assert [e["uid"] for e in det.events_since(0)["events"]] == [e.uid() for e in events[2:]]


def test_a_face_event_is_only_replaced_by_more_or_more_certain_faces():
    event = CameraEvent("cam1", 0.0, b"a")
    assert event.found_people([PERSON], b"b") and event.kind() == "person"
    assert event.found_faces([FACE], [PERSON], b"c") and event.snapshot() == b"c"
    assert not event.found_faces([{**FACE, "score": 0.5}], [PERSON], b"d")
    assert event.found_faces([FACE, {**FACE, "box": [0.6, 0.3, 0.7, 0.4]}], [PERSON], b"e") and len(event.faces()) == 2
    assert not event.found_people([PERSON], b"f") and event.kind() == "face"


def test_sync_starts_and_stops_the_watches():
    det = detector()
    det.sync({"cam1": "cam1_sub", "cam2": "cam2_main"})
    assert det.watched() == ["cam1", "cam2"]
    first = det.watch("cam1")
    det.sync({"cam1": "cam1_sub"})
    assert det.watched() == ["cam1"] and det.watch("cam1") is first
    det.sync({"cam1": "cam1_main"})          # another stream: a new watch
    assert det.watch("cam1") is not first and first._grabber.stopped
    det.stop()
    assert det.watched() == []


# ---------------------------------------------------------------- the events' clips: 5 s before, 5 fps (#302), 5 s after
class ScriptedGate:
    """a MotionGate that moves when script(now) says so"""

    def __init__(self, script):
        self._script, self._moving = script, False

    def feed(self, image, now):
        self._moving = bool(self._script(now))
        return self._moving

    def moved(self):
        return self._moving

    def region(self):
        return []


STILL = jpeg(frame())


def scripted(script):
    det = detector()
    return det, CameraWatch("cam1", FakeGrabber("u"), det, gate=ScriptedGate(script))


def feed(watch: CameraWatch, times):
    for t in times:
        watch.process(STILL, t)


def five_fps(start: float, end: float) -> list[float]:
    return [round(start + i * 0.2, 3) for i in range(int((end - start) * 5 + 1e-6) + 1)]



def published(det: CameraDetector, uid: str) -> list[dict]:
    return [e for e in det.events_since(0)["events"] if e["uid"] == uid]


def test_the_clip_is_5_s_before_the_start_the_event_and_5_s_after_its_end_at_five_frames_a_second():
    det, watch = scripted(lambda t: 10.0 <= t <= 14.0)
    feed(watch, five_fps(0.0, 14.8))                 # 5 fps in, the motion from 10 to 14
    event = watch.closing()[0]
    assert event.started_at() == 10.0 and event.ended_at() == 14.0 and not event.clip_complete()
    assert event.clip_until() == 19.0
    feed(watch, five_fps(15.0, 25.0))
    assert watch.closing() == [] and event.clip_complete()
    assert event.clip_times() == five_fps(5.0, 19.0)       # 5..9 before, 10..14 the event, 15..19 after
    assert sum(t < 10.0 for t in event.clip_times()) == 25 and sum(t > 14.0 for t in event.clip_times()) == 25


def test_a_short_event_gets_the_10_second_window_at_5_fps():
    det, watch = scripted(lambda t: 10.0 <= t <= 12.0)      # #288 a plain motion of 2 s is published
    feed(watch, five_fps(0.0, 30.0))
    data = det.events_since(0)
    assert len({e["uid"] for e in data["events"]}) == 1
    final = data["events"][-1]
    assert final["started_at"] == 10.0 and final["ended_at"] == 12.0 and final["clip_complete"] and final["clip"] == 61
    clip = det.clip(final["uid"])["frames"]
    assert [f["at"] for f in clip] == five_fps(5.0, 17.0)     # 5 s before to 5 s after, five frames a second
    assert base64.b64decode(clip[0]["image"]) == STILL


def test_the_clip_takes_five_frames_a_second_of_jittery_frames():
    times = [10.0 + i * 0.2 + (0.03 if i % 2 else -0.02) for i in range(0, 51)]   # 10..20 s, a little off each time
    det, watch = scripted(lambda t: 10.0 <= t < 20.0)
    feed(watch, [t - 10.0 for t in times] + times + [30.0, 31.0])
    event = [e for e in det.events_since(0)["events"]][-1]
    taken = [f["at"] for f in det.clip(event["uid"])["frames"]]
    steps = [b - a for a, b in zip(taken, taken[1:])]
    assert steps and all(0.14 <= s <= 0.3 for s in steps)
    assert 60 <= event["clip"] <= 75


def test_a_new_event_during_the_post_roll_does_not_stop_the_one_before():
    det, watch = scripted(lambda t: 10.0 <= t <= 14.0 or 16.0 <= t <= 17.0)
    feed(watch, five_fps(0.0, 16.0))
    first, second = watch.closing()[0], watch.event()
    assert second is not None and second is not first and second.started_at() == 16.0
    feed(watch, five_fps(16.2, 30.0))
    assert first.clip_complete() and second.clip_complete() and watch.closing() == []
    assert first.clip_times() == five_fps(5.0, 19.0)
    assert second.clip_times() == five_fps(11.0, 22.0)   # its own 5 s before, frames shared with the first


def test_the_end_of_the_post_roll_publishes_the_event_once_more():
    det, watch = scripted(lambda t: 10.0 <= t <= 14.0)
    feed(watch, five_fps(0.0, 14.8))
    uid = watch.closing()[0].uid()
    ended = published(det, uid)[-1]
    assert ended["ended_at"] == 14.0 and not ended["clip_complete"] and det.clip(uid) is None    # still recording
    feed(watch, five_fps(15.0, 18.8))
    assert det.events_since(ended["revision"])["events"] == []                                 # nothing new yet
    feed(watch, [19.0])
    later = det.events_since(ended["revision"])["events"]
    assert [e["uid"] for e in later] == [uid] and later[0]["revision"] > ended["revision"]
    assert later[0]["clip_complete"] and later[0]["clip"] == 71 and len(det.clip(uid)["frames"]) == 71
    assert later[0]["clip_chunks"] == 1 and later[0]["clip_first"] == 0          # the whole clip is its one chunk


def test_a_motion_that_ended_quiet_seconds_ago_has_its_post_roll_already():
    det, watch = scripted(lambda t: 10.0 <= t <= 14.0)
    watch._gate = MotionGate()          # the real gate: the event ends quiet_seconds (5 s) after the last motion
    play(watch, [(t * 0.2, frame()) for t in range(10)] + moving(2.0, 16, 0.2) + [(4.4 + i * 0.2, frame()) for i in range(32)])
    events = det.events_since(0)["events"]
    final = events[-1]
    assert final["ended_at"] == pytest.approx(5.0) and final["clip_complete"] and watch.closing() == []
    assert [f["at"] for f in det.clip(final["uid"])["frames"]][-1] <= 10.0


def test_a_stream_that_ends_completes_the_post_rolls_with_what_they_got():
    det, watch = scripted(lambda t: 10.0 <= t <= 14.0)
    feed(watch, five_fps(0.0, 16.0))
    event = watch.closing()[0]
    watch.stop()
    assert event.clip_complete() and event.clip_times()[-1] == 16.0 and watch.closing() == []
    assert published(det, event.uid())[-1]["clip_complete"]


def test_a_long_motion_is_one_event_and_records_its_whole_clip_in_chunks():
    det, watch = scripted(lambda t: 10.0 <= t <= 300.0)
    feed(watch, five_fps(0.0, 320.0))
    events = det.events_since(0)["events"]
    assert len({e["uid"] for e in events}) == 1                     # #288 not cut at MAX_SECONDS
    final = events[-1]
    assert final["started_at"] == 10.0 and final["ended_at"] == 300.0 and final["clip_complete"]
    assert final["clip_chunks"] == 3 and final["clip_first"] == 0 and final["clip"] == len(five_fps(5.0, 305.0))
    chunks = [det.clip(final["uid"], number) for number in range(3)]
    assert [c["chunk"] for c in chunks] == [0, 1, 2]
    assert [len(c["frames"]) for c in chunks] == [CameraEvent.MAX_CLIP_FRAMES, CameraEvent.MAX_CLIP_FRAMES,
                                                  len(five_fps(5.0, 305.0)) - 2 * CameraEvent.MAX_CLIP_FRAMES]
    times = [f["at"] for c in chunks for f in c["frames"]]
    assert times == five_fps(5.0, 305.0)                            # all of it, -5 s to +5 s, no frame twice
    assert det.clip(final["uid"], 0) is None and det.clip(final["uid"]) is None     # fetched: forgotten on the node
    assert det.events_since(0)["events"][-1]["clip_first"] == 3 and watch.event() is None


def test_a_full_chunk_is_sealed_and_published_while_the_event_goes_on():
    det, watch = scripted(lambda t: t >= 10.0)
    last = round(5.0 + (CameraEvent.MAX_CLIP_FRAMES - 1) * 0.2, 3)        # the last frame of the first chunk
    feed(watch, five_fps(0.0, last))
    going = det.events_since(0)["events"][-1]
    assert going["ended_at"] is None and going["clip_chunks"] == 0 and det.clip(going["uid"]) is None
    feed(watch, [round(last + 0.2, 3)])                             # the next frame begins the next chunk
    sealed = det.events_since(going["revision"])["events"]
    assert [e["uid"] for e in sealed] == [going["uid"]] and not sealed[0]["clip_complete"]
    assert sealed[0]["clip_chunks"] == 1 and sealed[0]["clip_first"] == 0 and sealed[0]["clip"] == CameraEvent.MAX_CLIP_FRAMES + 1
    assert [f["at"] for f in det.clip(going["uid"])["frames"]] == five_fps(5.0, last)    # without a number: it stays
    chunk = det.clip(going["uid"], 0)
    assert chunk["chunk"] == 0 and len(chunk["frames"]) == CameraEvent.MAX_CLIP_FRAMES
    assert det.clip(going["uid"], 0) is None and watch.event().clip_times() == [round(last + 0.2, 3)]
    assert det.events_since(0)["events"][-1]["clip_first"] == 1


def test_a_chunk_is_sealed_by_its_sound_too_and_the_last_one_on_completion():
    event = CameraEvent("cam1", 0.0, b"x")
    second = bytes(32000)                                           # 1 s of 16 kHz mono silence
    assert not any(event.add_audio(second, float(t)) for t in range(int(CameraEvent.CHUNK_SECONDS)))
    assert event.add_frame(b"f", 129.5) is False and event.clip_chunks() == 0
    assert event.add_audio(second, CameraEvent.CHUNK_SECONDS)       # full: sealed, the piece begins the next chunk
    first = event.clip_chunk(0)
    assert event.clip_chunks() == 1 and first["audio"]["at"] == 0.0 and [f["at"] for f in first["frames"]] == [129.5]
    event.add_frame(b"g", 131.0)
    event.touch(131.0)
    event.end(131.0)
    event.complete_clip()
    last = event.clip_chunk(1)
    assert event.clip_complete() and event.clip_chunks() == 2 and last["audio"]["at"] == CameraEvent.CHUNK_SECONDS
    assert [f["at"] for f in last["frames"]] == [131.0] and event.clip_chunk(2) is None
    nothing = CameraEvent("cam1", 0.0, b"x")
    nothing.end(0.0)
    nothing.complete_clip()                                         # no frames, no sound: no chunk
    assert nothing.clip_chunks() == 0 and nothing.clip_chunk() is None and nothing.to_dict()["clip_first"] == 0


def test_a_long_fire_stays_one_event_until_its_last_flame():
    event = CameraEvent.detected("cam1", CameraEvent.FIRE, 100.0, b"x")
    event.touch(100.0 + 3 * CameraEvent.MAX_SECONDS)
    event.end(100.0 + 3 * CameraEvent.MAX_SECONDS + 10)
    assert event.ended_at() == 100.0 + 3 * CameraEvent.MAX_SECONDS          # #288 not cut at MAX_SECONDS any more


def test_a_plain_motion_shorter_than_two_seconds_is_not_published():
    det, watch = scripted(lambda t: 10.0 <= t <= 11.0)
    feed(watch, five_fps(0.0, 30.0))
    assert det.events_since(0)["events"] == [] and watch.event() is None and watch.closing() == []


def test_a_plain_motion_is_published_once_it_lasted_two_seconds():
    det, watch = scripted(lambda t: t >= 10.0)
    feed(watch, five_fps(0.0, 11.5))
    assert det.events_since(0)["events"] == []                   # 1.5 s so far, still plain motion
    feed(watch, [12.0])
    events = det.events_since(0)["events"]
    assert len(events) == 1 and events[0]["started_at"] == 10.0 and events[0]["ended_at"] is None


def test_a_short_motion_with_a_person_in_it_is_published():
    det = detector([PERSON])
    watch = CameraWatch("cam1", FakeGrabber("u"), det, gate=ScriptedGate(lambda t: t == 10.0))
    feed(watch, five_fps(0.0, 30.0))
    events = det.events_since(0)["events"]
    assert events and {e["kind"] for e in events} == {"person"} and events[-1]["ended_at"] == 10.0


def test_only_the_newest_chunks_are_kept():
    det = detector()
    det.CLIP_CHUNKS = 2
    events = []
    for i in range(4):
        event = CameraEvent("cam1", float(i * 100), b"x")
        event.add_frame(b"f", float(i * 100))
        event.end(float(i * 100))
        event.complete_clip()
        det.publish(event)
        events.append(event)
    assert [len(e.clip_times()) for e in events] == [0, 0, 1, 1]
    assert det.clip(events[0].uid()) is None and len(det.clip(events[3].uid())["frames"]) == 1 and det.clip("unknown") is None
    long = CameraEvent("cam1", 1000.0, b"x")
    for t in range(3):                                              # three chunks of one frame each
        long.add_frame(b"f", 1000.0 + t)
        long._seal()
    det.publish(long)                                               # the newest: its last two are kept, no other
    assert long.clip_first() == 1 and long.clip_chunks() == 3 and [len(e.clip_times()) for e in events] == [0, 0, 0, 0]
    assert det.clip(long.uid(), 0) is None and det.clip(long.uid(), 2)["frames"][0]["at"] == 1002.0


# ---------------------------------------------------------------- CameraRelay: snapshot fallback, detection sync
class Go2rtcStandIn(http.server.BaseHTTPRequestHandler):
    """go2rtc's api: its streams and a frame of cam7_sub"""
    streams = {"cam7_main": {}, "cam7_sub": {}, "cam7_talk": {}}
    frames = []

    def do_GET(self):
        if self.path.startswith("/api/streams"):
            body, kind = __import__("json").dumps(self.streams).encode(), "application/json"
        elif self.path.startswith("/api/frame.jpeg"):
            self.frames.append(self.path)
            body, kind = jpeg(frame()), "image/jpeg"
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_PUT(self):
        self.send_response(400)
        self.end_headers()

    do_DELETE = do_PUT

    def log_message(self, *args):
        pass


class StandInProcess:
    def __init__(self, port):
        self._port = port

    def api_url(self):
        return f"http://127.0.0.1:{self._port}"

    def rtsp_url(self, name):
        return f"rtsp://127.0.0.1:8554/{name}?video"

    def running(self):
        return True

    def start(self):
        return True

    def stop(self):
        pass


@pytest.fixture
def go2rtc():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Go2rtcStandIn)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Go2rtcStandIn.frames = []
    yield server.server_address[1]
    server.shutdown()


class RecordingDetector:
    def __init__(self):
        self.synced, self.feeds, self.stopped = None, None, False

    def sync(self, cameras, feeds=None, detection=None):
        self.synced, self.feeds, self.detection = cameras, feeds, detection

    def events_since(self, revision):
        return {"boot": "b", "revision": 1, "events": []}

    def stop(self):
        self.stopped = True


def test_a_camera_without_onvif_snapshot_gets_go2rtcs_frame(go2rtc):
    from app.utils.camera_relay import CameraRelay
    relay = CameraRelay(process=StandInProcess(go2rtc), detector=RecordingDetector())
    image = relay.snapshot("cam7")
    assert image.startswith(b"\xff\xd8") and Go2rtcStandIn.frames == ["/api/frame.jpeg?src=cam7_sub"]
    assert relay.frame("cam7").startswith(b"\xff\xd8") and Go2rtcStandIn.frames[-1] == "/api/frame.jpeg?src=cam7_main"
    assert relay.snapshot("cam9") is None       # not relayed


def test_sync_tells_the_detection_which_streams_to_watch(go2rtc):
    from app.utils.camera_relay import CameraRelay
    recording = RecordingDetector()
    relay = CameraRelay(process=StandInProcess(go2rtc), detector=recording)
    relay.sync([{"name": "cam7", "streams": {"main": "rtsp://a/1", "sub": "rtsp://a/2"}},
                {"name": "cam8", "streams": {"main": "rtsp://b/1"}},
                {"name": "cam9", "streams": {"main": "rtsp://c/1"}, "detect": False}])
    # the stand-in takes no streams (400), so the relay reports the sync failed: the detection watches nothing then
    assert recording.synced == {}
    relay._relay.sync = lambda sources: True
    feed = {"enabled": False, "black_threshold": 20}
    relay.sync([{"name": "cam7", "streams": {"main": "rtsp://a/1", "sub": "rtsp://a/2"}, "feed": feed},
                {"name": "cam8", "streams": {"main": "rtsp://b/1"}},
                {"name": "cam9", "streams": {"main": "rtsp://c/1"}, "detect": False}])
    assert recording.synced == {"cam7": "cam7_sub", "cam8": "cam8_main"}
    assert recording.feeds == {"cam7": feed, "cam8": {}}        # what the hub wants of each feed goes on to the watches
    assert relay.events_since(0)["detection"] is True
    relay.stop()
    assert recording.stopped


def test_without_detection_there_are_no_events(go2rtc, monkeypatch):
    import app.utils.camera_relay as camera_relay
    monkeypatch.setattr(camera_relay, "DETECTION", False)
    relay = camera_relay.CameraRelay(process=StandInProcess(go2rtc))
    assert relay.detector() is None and relay.events_since(0) == {"boot": "", "revision": 0, "events": [], "detection": False}


def test_the_events_route_passes_the_revision_on(monkeypatch):
    from fastapi.testclient import TestClient
    import app.main as node_main

    class Modules:
        def ready(self, service):
            return service == "camera_relay"

    asked = []

    class Relay:
        def events_since(self, revision):
            asked.append(revision)
            return {"boot": "b", "revision": 4, "events": [], "detection": True}

    monkeypatch.setattr(node_main.app.state, "modules", Modules(), raising=False)
    monkeypatch.setattr(node_main.app.state, "cameras", Relay(), raising=False)
    client = TestClient(node_main.app)
    assert client.get("/cameras/events?since=3").json()["revision"] == 4 and asked == [3]
    assert client.get("/cameras/events?since=-5").status_code == 200 and asked[-1] == 0



def test_the_clip_route_gives_a_complete_clip_and_404_otherwise(monkeypatch):
    from fastapi.testclient import TestClient
    import app.main as node_main

    class Modules:
        def ready(self, service):
            return service == "camera_relay"

    asked = []

    class Relay:
        def event_clip(self, uid, chunk=None):
            asked.append(chunk)
            return {"chunk": chunk or 0, "frames": [{"at": 5.0, "image": "eA=="}],
                    "audio": {"at": 4.0, "wav": "UklGRg=="}} if uid == "done" else None

    monkeypatch.setattr(node_main.app.state, "modules", Modules(), raising=False)
    monkeypatch.setattr(node_main.app.state, "cameras", Relay(), raising=False)
    client = TestClient(node_main.app)
    assert client.get("/cameras/events/done/clip").json() == {"chunk": 0, "frames": [{"at": 5.0, "image": "eA=="}],
                                                              "audio": {"at": 4.0, "wav": "UklGRg=="}}     # #301 its sound
    assert client.get("/cameras/events/done/clip?chunk=2").json()["chunk"] == 2 and asked == [None, 2]
    assert client.get("/cameras/events/recording/clip").status_code == 404


# ---------------------------------------------------------------- the feed: FeedCheck, FEED_INTERRUPTED events
from app.utils.feed_check import FeedCheck

BLACK = Image.new("RGB", (320, 180), (0, 0, 0))
BLUE = Image.new("RGB", (320, 180), (20, 40, 200))


def with_text(image: Image.Image) -> Image.Image:
    """an error text or a clock on it: a few pixels of the picture"""
    image = image.copy()
    ImageDraw.Draw(image).rectangle([10, 10, 60, 18], fill=(255, 255, 255))
    return image


def dark_scene() -> Image.Image:
    """a night picture: dark (level 10), with a few things in it up to level 45"""
    image = Image.new("RGB", (320, 180), (10, 10, 10))
    draw = ImageDraw.Draw(image)
    draw.rectangle([20, 120, 120, 170], fill=(30, 30, 30))
    draw.rectangle([200, 20, 300, 80], fill=(45, 45, 45))
    return image


def test_black_and_flat_colour_screens_are_no_feed_a_scene_is():
    check = FeedCheck()
    assert check.problem(BLACK) == FeedCheck.BLACK and check.problem(with_text(BLACK)) == FeedCheck.BLACK
    assert check.problem(BLUE) == FeedCheck.FLAT and check.problem(with_text(BLUE)) == FeedCheck.FLAT
    assert check.problem(Image.new("RGB", (320, 180), (250, 250, 250))) == FeedCheck.FLAT
    assert check.problem(frame()) == "" and check.problem(frame(light=30)) == ""


def test_the_threshold_says_how_dark_is_black_and_zero_looks_at_no_picture():
    night = dark_scene()
    assert FeedCheck(8).problem(night) == "" and FeedCheck(50).problem(night) == FeedCheck.BLACK
    assert FeedCheck(0).problem(BLACK) == "" and FeedCheck(0).problem(BLUE) == ""
    assert FeedCheck(999).threshold() == FeedCheck.MAX_THRESHOLD and FeedCheck(-3).threshold() == 0


def feed_events(det: CameraDetector) -> list[dict]:
    return [e for e in det.events_since(0)["events"] if e["kind"] == "feed_interrupted"]


def seconds(start: float, end: float, step: float = 0.5) -> list[float]:
    return [start + i * step for i in range(int((end - start) / step) + 1)]


def test_a_black_screen_for_ten_seconds_is_an_event_that_ends_with_the_picture():
    det = detector()
    watch = CameraWatch("cam1", FakeGrabber("u"), det, clock=lambda: 0.0)
    play(watch, [(t, frame()) for t in seconds(0, 4)] + [(t, BLACK) for t in seconds(5, 14.5)])
    assert feed_events(det) == [] and watch.feed_event() is None           # 9.5 s of black: not yet
    play(watch, [(15.0, BLACK)])
    event = feed_events(det)[-1]
    assert event["started_at"] == 5.0 and event["ended_at"] is None and event["detail"] == "black screen"
    assert base64.b64decode(event["image"]).startswith(b"\xff\xd8") and event["clip"] == 0 and watch.feed_event() is not None
    revision = det.events_since(0)["revision"]
    play(watch, [(t, BLACK) for t in seconds(15.5, 30)])
    assert det.events_since(revision)["events"] == []                      # going on changes nothing
    play(watch, [(31.0, frame())])
    ended = feed_events(det)[-1]
    assert ended["uid"] == event["uid"] and ended["ended_at"] == 31.0 and watch.feed_event() is None


def test_a_few_bad_frames_are_no_event():
    det = detector()
    watch = CameraWatch("cam1", FakeGrabber("u"), det, clock=lambda: 0.0)
    play(watch, [(t, frame()) for t in seconds(0, 4)] + [(t, BLACK) for t in seconds(5, 8)] + [(t, frame()) for t in seconds(8.5, 30)]
         + [(t, BLUE) for t in seconds(30, 36)] + [(t, frame()) for t in seconds(36.5, 50)])
    assert feed_events(det) == []


def test_a_stream_that_sends_nothing_is_lost_without_a_snapshot_and_comes_back():
    det = detector()
    now = [0.0]
    watch = CameraWatch("cam1", FakeGrabber("u"), det, clock=lambda: now[0])
    play(watch, [(t, frame()) for t in seconds(0, 5)])
    watch.tick(14.0)
    assert feed_events(det) == []                                           # 9 s without a frame
    watch.tick(15.0)
    event = feed_events(det)[-1]
    assert event["started_at"] == 5.0 and event["detail"] == "stream lost" and event["image"] == "" and event["ended_at"] is None
    revision = det.events_since(0)["revision"]
    watch.tick(100.0)
    assert det.events_since(revision)["events"] == []
    watch.process(jpeg(frame()), 120.0)
    assert feed_events(det)[-1]["ended_at"] == 120.0 and watch.feed_event() is None


def test_a_feed_that_is_down_for_hours_is_one_event_that_is_not_cut_at_two_minutes():
    det = detector()
    watch = CameraWatch("cam1", FakeGrabber("u"), det, clock=lambda: 0.0)
    watch.tick(20.0)
    watch.tick(7200.0)
    assert len({e["uid"] for e in feed_events(det)}) == 1
    watch.process(jpeg(frame()), 7300.0)
    assert feed_events(det)[-1]["ended_at"] == 7300.0       # a camera that never sent a frame is lost since the start (0)
    assert feed_events(det)[-1]["started_at"] == 0.0


def test_the_reason_changes_and_a_bad_frame_becomes_the_snapshot():
    det = detector()
    watch = CameraWatch("cam1", FakeGrabber("u"), det, clock=lambda: 0.0)
    play(watch, [(0.0, frame())])
    watch.tick(12.0)
    assert feed_events(det)[-1]["detail"] == "stream lost" and feed_events(det)[-1]["image"] == ""
    play(watch, [(13.0, BLUE)])
    event = feed_events(det)[-1]
    assert event["detail"] == "flat colour screen" and event["started_at"] == 0.0 and event["image"]
    assert len({e["uid"] for e in feed_events(det)}) == 1


def test_the_hub_can_turn_the_feed_off_or_check_the_stream_only():
    det = detector()
    watch = CameraWatch("cam1", FakeGrabber("u"), det, clock=lambda: 0.0)
    play(watch, [(t, BLACK) for t in seconds(0, 12)])
    assert watch.feed_event() is not None
    watch.set_feed(False)
    assert watch.feed_event() is None and feed_events(det)[-1]["ended_at"] is not None
    count = len(feed_events(det))
    play(watch, [(t, BLACK) for t in seconds(13, 40)])
    watch.tick(100.0)
    assert len(feed_events(det)) == count                                    # off: nothing, not even a lost stream
    watch.set_feed(True, 0)                                                  # the stream only
    play(watch, [(t, BLACK) for t in seconds(100, 130)])
    assert watch.feed_event() is None
    watch.tick(200.0)
    assert watch.feed_event() is not None and watch.feed_event().detail() == "stream lost"


def test_sync_gives_the_watches_what_the_hub_wants_of_their_feeds():
    det = detector()
    det.sync({"cam1": "cam1_sub", "cam2": "cam2_sub"}, {"cam1": {"enabled": False}, "cam2": {"enabled": True, "black_threshold": 50}})
    for name in ("cam1", "cam2"):
        play(det.watch(name), [(t, dark_scene()) for t in seconds(0, 12)])
    assert det.watch("cam1").feed_event() is None and det.watch("cam2").feed_event().detail() == "black screen"
    det.sync({"cam1": "cam1_sub", "cam2": "cam2_sub"})                       # no word from the hub: the defaults
    play(det.watch("cam2"), [(13.0, dark_scene())])
    assert det.watch("cam2").feed_event() is None


def test_the_watchdog_thread_notices_a_stream_that_sends_nothing():
    det = detector()
    now = [0.0]
    det._clock = lambda: now[0]
    det.sync({"cam1": "cam1_sub"})
    watch = det.watch("cam1")
    watch._clock, watch._last_frame = det._clock, 0.0
    now[0] = 60.0
    det.WATCHDOG_SECONDS = 0.01
    thread = threading.Thread(target=det._run_watchdog, daemon=True)
    thread.start()
    for _ in range(200):
        if watch.feed_event() is not None:
            break
        threading.Event().wait(0.01)
    opened = watch.feed_event() is not None
    det.stop()
    thread.join(2)
    assert opened and feed_events(det)[-1]["detail"] == "stream lost" and feed_events(det)[-1]["ended_at"] == 60.0   # stop ends it


def test_an_interrupted_feed_event_has_no_clip_and_no_end_but_the_pictures_return():
    event = CameraEvent.interrupted("cam1", 100.0, "stream lost")
    assert event.kind() == "feed_interrupted" and event.snapshot() == b"" and event.clip_complete() and event.clip_times() == []
    event.end(100.0 + 10 * CameraEvent.MAX_SECONDS)
    assert event.ended_at() == 100.0 + 10 * CameraEvent.MAX_SECONDS
    assert event.set_interruption("black screen", b"jpeg") and event.snapshot() == b"jpeg" and not event.set_interruption("black screen")


########### #302 the time of the frame the snapshot and the boxes come from
def test_an_event_sends_when_the_frame_of_its_boxes_was_taken():
    det = detector()
    watch = CameraWatch("cam1", FakeGrabber("u"), det)
    play(watch, [(t * 0.2, frame()) for t in range(10)] + moving(2.0, 16, 0.2) + [(t, frame()) for t in (6.0, 8.0, 10.0)])
    last = det.events_since(0)["events"][-1]
    assert last["kind"] == "motion" and last["detected_at"] == last["started_at"]      # the motion's own frame

    det = detector([PERSON])
    watch = CameraWatch("cam1", FakeGrabber("u"), det)
    play(watch, [(0.0, frame())] + moving(0.5, 4))
    event = watch.event()
    assert event.kind() == "person" and event.detected_at() >= event.started_at()
    assert event.detected_at() in event.clip_times()                                  # a frame of its clip
    assert [e for e in det.events_since(0)["events"] if e["uid"] == event.uid()][-1]["detected_at"] == event.detected_at()


def test_a_face_event_sends_the_time_of_the_sub_stream_frame_not_the_sharp_snapshot():
    sharp = jpeg(frame(10, size=(1280, 720)))
    det = detector([PERSON], [FACE], sharp=sharp)
    watch = CameraWatch("cam1", FakeGrabber("u"), det)
    play(watch, [(0.0, frame())] + moving(0.5, 4))
    event = watch.event()
    assert event.kind() == "face" and event.snapshot() == sharp
    assert event.detected_at() in event.clip_times()
