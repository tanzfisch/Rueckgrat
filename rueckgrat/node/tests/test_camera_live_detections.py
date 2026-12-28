"""the detection boxes in the live view: what the node's detection found last on each camera (CameraWatch.
live_boxes, CameraDetector.live_detections), cleared when the object is gone, the movement ends or it gets stale"""
import io

from PIL import Image, ImageDraw

from app.utils.camera_detector import CameraDetector
from app.utils.camera_relay import CameraRelay
from app.utils.camera_watch import CameraWatch


def frame(block_x: int | None = None, light: int = 90, size=(320, 180)) -> Image.Image:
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


class FakePeople:
    def __init__(self, people=None, animals=None):
        self.people = people or []
        self.animals = animals or []

    def detect(self, rgb):
        return self.detect_objects(rgb)["people"]

    def detect_objects(self, rgb):
        return {"people": [dict(p) for p in self.people], "animals": [dict(a) for a in self.animals]}


class FakeFaces:
    def __init__(self, faces=None):
        self.faces = faces or []

    def available(self):
        return True

    def detect(self, rgb, people=None):
        return [dict(f) for f in self.faces]


class FakeGrabber:
    def __init__(self, url):
        self.url = url

    def source_url(self):
        return self.url

    def set_fps(self, fps):
        return False

    def stop(self):
        pass


class NoFire:
    def __init__(self, found=None):
        self.found = found or []

    def detect(self, image, zones=None):
        return [dict(f) for f in self.found]


PERSON = {"box": [0.3, 0.3, 0.5, 0.6], "score": 0.9}
FACE = {"box": [0.35, 0.32, 0.4, 0.4], "score": 0.92, "embedding": [0.1] * 128}


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def detector(people=None, faces=None, fire=None):
    return CameraDetector(lambda stream: f"rtsp://127.0.0.1:8554/{stream}?video", lambda camera: None,
                          person=FakePeople(people), face=FakeFaces(faces), grabber=FakeGrabber, start_threads=False,
                          fire=NoFire(fire), clock=Clock())


def play(watch, frames):
    for t, image in frames:
        watch._detector._clock.now = t
        watch.process(jpeg(image), t)


def moving(start, count, step=0.5):
    return [(start + i * step, frame(40 + (i % 7) * 12)) for i in range(count)]


def watched(det, name="cam1"):
    det.sync({name: "sub"})
    return det.watch(name)


def test_the_live_boxes_are_what_the_last_analysis_found():
    det = detector([PERSON], [FACE])
    watch = watched(det)
    assert det.live_detections() == {"cameras": {"cam1": {"boxes": []}}}
    play(watch, [(0.0, frame())] + moving(0.5, 4))
    boxes = det.live_detections()["cameras"]["cam1"]["boxes"]
    assert [b["kind"] for b in boxes] == ["person", "face"]
    assert boxes[0]["box"] == PERSON["box"] and boxes[1]["embedding"] == FACE["embedding"]


def test_the_live_boxes_follow_the_latest_analysis_even_when_the_event_keeps_its_best():
    det = detector([PERSON])
    watch = watched(det)
    play(watch, [(0.0, frame())] + moving(0.5, 4))
    assert [b["kind"] for b in watch.live_boxes(2.0)] == ["person"]
    det.person_detector().people = []                  # the person left, something still moves
    end = 2.0 + 1.5
    play(watch, moving(end, 4))
    assert watch.event() is not None and watch.event().kind() == "person"   # the event keeps the person
    assert watch.live_boxes(end + 1.5) == []                                 # the live view does not


def test_the_live_boxes_go_when_the_movement_ends():
    det = detector([PERSON], [FACE])
    watch = watched(det)
    play(watch, [(0.0, frame())] + moving(0.5, 4))
    last = 0.5 + 3 * 0.5
    assert watch.live_boxes(last)
    play(watch, [(last + t, frame()) for t in (1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 8.2)])   # still, the movement ends
    assert watch.event() is None
    assert watch.live_boxes(last + 8.2) == []


def test_live_boxes_that_are_not_refreshed_get_stale():
    det = detector([PERSON])
    watch = watched(det)
    play(watch, [(0.0, frame())] + moving(0.5, 4))
    assert watch.live_boxes(2.0)
    assert watch.live_boxes(2.0 + CameraWatch.LIVE_STALE_SECONDS + 0.1) == []


def test_fire_is_in_the_live_boxes_while_it_is_seen():
    fire = [{"kind": "fire", "label": "fire", "box": [0.1, 0.1, 0.3, 0.3], "score": 0.8}]
    net = NoFire(fire)
    det = detector()
    det._fire = net
    watch = watched(det)
    play(watch, [(float(i), frame()) for i in range(5)])          # a fire counts once seen in several frames
    assert [b["kind"] for b in watch.live_boxes(4.0)] == ["fire"]
    assert [b["kind"] for b in det.live_detections()["cameras"]["cam1"]["boxes"]] == ["fire"]
    net.found = []
    play(watch, [(5.0 + i, frame()) for i in range(6)])
    assert watch.live_boxes(10.0) == []


def test_the_relay_has_no_live_detections_without_detection():
    relay = CameraRelay.__new__(CameraRelay)
    relay._detector = None
    assert relay.live_detections() == {"cameras": {}, "detection": False}
    relay._detector = detector([PERSON])
    assert relay.live_detections() == {"cameras": {}, "detection": True}

