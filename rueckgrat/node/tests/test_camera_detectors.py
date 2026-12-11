"""#273 the camera detection's next stages on the node: the per camera settings (detectors, ignore zones, privacy zones),
animals and people counts from the one object detector pass, the FireDetector, the AudioDetector and AudioGrabber, and
the fire and sound events of the CameraWatch. no camera, no model, no ffmpeg: frames are drawn here, the nets are stand-ins"""
import io

import numpy as np
import pytest
from PIL import Image, ImageDraw

from app.utils.audio_detector import AudioDetector
from app.utils.audio_grabber import AudioGrabber
from app.utils.camera_event import CameraEvent
from app.utils.camera_watch import CameraWatch
from app.utils.detection_settings import DetectionSettings
from app.utils.fire_detector import FireDetector
from app.utils.ignore_zones import IgnoreZones
from app.utils.motion_gate import MotionGate
from app.utils.person_detector import PersonDetector
from test_camera_detection import (FakeGrabber, FakeNet, FakeProcess, Models, PERSON, detector, frame, jpeg, moving,
                                   play, STILL)


# ---------------------------------------------------------------- IgnoreZones, DetectionSettings
def test_zones_are_sorted_clamped_and_unknown_scopes_or_empty_boxes_dropped():
    zones = IgnoreZones([{"box": [0.6, 0.8, 0.2, -0.5], "scope": "fire"}, {"box": [0.1, 0.1, 0.1, 0.5]},
                         {"box": [0, 0, 1, 1], "scope": "toaster"}, {"name": "no box"}])
    assert zones.zones() == [{"box": [0.2, 0.0, 0.6, 0.8], "scope": "fire", "mask_snapshot": False}]


def test_a_detector_zone_leaves_the_others_alone_a_global_one_counts_for_all():
    zones = IgnoreZones([{"box": [0.0, 0.0, 0.5, 0.5], "scope": "fire"}, {"box": [0.5, 0.5, 1.0, 1.0], "scope": "all"}])
    fireplace, road = {"box": [0.1, 0.1, 0.3, 0.3]}, {"box": [0.6, 0.6, 0.9, 0.9]}
    assert zones.keep("fire", [fireplace, road]) == []
    assert zones.keep("person", [fireplace, road]) == [fireplace]
    mask = zones.mask("motion", 10, 10)
    assert mask[7, 7] and not mask[2, 2] and zones.mask("fire", 10, 10)[2, 2]
    assert IgnoreZones().mask("motion", 10, 10) is None


def test_a_privacy_zone_paints_the_picture_black_only_a_global_one_can():
    zones = IgnoreZones([{"box": [0.0, 0.0, 0.5, 1.0], "mask_snapshot": True}, {"box": [0.5, 0, 1, 1], "scope": "fire", "mask_snapshot": True}])
    assert zones.masks_pictures() and [z["mask_snapshot"] for z in zones.zones()] == [True, False]
    image = zones.black_out(Image.new("RGB", (100, 50), (250, 250, 250)))
    assert image.getpixel((10, 25)) == (0, 0, 0) and image.getpixel((90, 25)) == (250, 250, 250)
    blacked = Image.open(io.BytesIO(zones.black_out_jpeg(jpeg(Image.new("RGB", (100, 50), (250, 250, 250))))))
    assert max(blacked.getpixel((10, 25))) < 10 and min(blacked.getpixel((90, 25))) > 240
    assert IgnoreZones().black_out_jpeg(b"same") == b"same"


def test_settings_default_to_every_visual_detector_and_the_sound():
    settings = DetectionSettings()
    assert all(settings.enabled(name) for name in DetectionSettings.DETECTORS)
    assert settings.audio_categories() == list(DetectionSettings.AUDIO_CATEGORIES)      # on unless switched off
    assert DetectionSettings.from_dict({"audio": {"enabled": False}}).audio_categories() == []
    motion_only = DetectionSettings.from_dict({"detectors": {"person": False, "animal": False, "fire": False}})
    assert not motion_only.objects_wanted() and not motion_only.enabled("face") and motion_only.enabled("motion")
    monitor = DetectionSettings.from_dict({"audio": {"enabled": True, "glass_break": False, "alarm": False, "barking": False}})
    assert monitor.audio_categories() == ["baby_cry"]


def test_the_motion_gate_does_not_see_movement_inside_a_motion_zone():
    gate = MotionGate()
    gate.set_zones(IgnoreZones([{"box": [0.0, 0.0, 1.0, 1.0], "scope": "motion"}]))
    for t, image in [(0.0, frame())] + moving(0.5, 6):
        assert not gate.feed(image, t)


# ---------------------------------------------------------------- objects: animals and people in one pass
def test_the_one_pass_gives_the_people_and_the_animals_with_their_names():
    detector = PersonDetector(Models(), net=FakeNet())
    found = detector._objects(FakeNet().forward(None)[0].reshape(-1, 85), 1.0, 640, 360)
    assert len(found["people"]) == 1 and found["animals"][0]["label"] == "cat"
    assert found["animals"][0]["score"] == pytest.approx(0.81, abs=0.001)


def test_overlapping_boxes_of_one_class_are_kept_once():
    detector = PersonDetector(Models(), net=FakeNet())
    boxes = np.array([[0, 0, 10, 10], [1, 1, 10, 10], [50, 50, 10, 10]], dtype=np.float32)
    assert detector._suppressed(boxes, np.array([0.9, 0.8, 0.7])) == [0, 2]


DOG = {"box": [0.6, 0.6, 0.8, 0.9], "score": 0.8, "label": "dog"}


def test_an_event_goes_up_to_animal_then_person_and_counts_all_people_at_once():
    event = CameraEvent("cam1", 1.0, b"a")
    assert event.found_people([], b"b", [DOG]) and event.kind() == "animal" and event.boxes()[0]["label"] == "dog"
    assert not event.found_people([], b"c", [DOG])
    assert event.found_people([PERSON], b"d", [DOG]) and event.kind() == "person" and event.person_count() == 1
    three = [PERSON, {**PERSON, "box": [0.1, 0.1, 0.2, 0.4]}, {**PERSON, "box": [0.7, 0.1, 0.8, 0.4]}]
    assert event.found_people(three, b"e") and event.person_count() == 3 and event.snapshot() == b"e"
    assert not event.found_people([PERSON], b"f") and event.person_count() == 3
    assert event.to_dict()["person_count"] == 3 and [b["label"] for b in event.to_dict()["boxes"]] == ["person"] * 3


def test_the_watch_reports_animals_and_drops_people_inside_their_zone():
    det = detector()
    det.person_detector().people, det.person_detector().animals = [PERSON], [DOG]
    watch = CameraWatch("cam1", FakeGrabber("u"), det)
    watch.set_settings(DetectionSettings(zones=[{"box": [0.2, 0.2, 0.55, 0.7], "scope": "person"}]))
    play(watch, [(0.0, frame())] + moving(0.5, 4))
    assert watch.event().kind() == "animal" and watch.event().boxes()[0]["label"] == "dog"


def test_a_motion_only_camera_never_runs_the_object_detector():
    det = detector([PERSON])
    watch = CameraWatch("cam1", FakeGrabber("u"), det)
    watch.set_settings(DetectionSettings({"person": False, "animal": False}))
    play(watch, [(0.0, frame())] + moving(0.5, 6))
    assert watch.event().kind() == "motion" and det.person_detector().calls == 0


def test_a_privacy_zone_is_black_in_the_events_snapshot():
    det = detector()
    watch = CameraWatch("cam1", FakeGrabber("u"), det)
    watch.set_settings(DetectionSettings(zones=[{"box": [0.0, 0.0, 0.1, 1.0], "mask_snapshot": True}]))
    play(watch, [(0.0, frame())] + moving(0.5, 4))
    snapshot = Image.open(io.BytesIO(watch.event().snapshot())).convert("RGB")
    assert max(snapshot.getpixel((5, 90))) < 12 and min(snapshot.getpixel((100, 90))) > 60


# ---------------------------------------------------------------- FireDetector
def scene(size=(320, 180)) -> Image.Image:
    """a still, textured room"""
    image = Image.new("RGB", size, (90, 90, 90))
    draw = ImageDraw.Draw(image)
    for x in range(0, size[0], 16):
        draw.rectangle([x, 120, x + 7, 179], fill=(140, 140, 140))
    draw.rectangle([200, 20, 300, 60], fill=(50, 50, 50))
    return image


def flames(seed: int, at=(60, 60), still: bool = False) -> Image.Image:
    """an orange fire with a bright yellow core at at, its shape another each frame (still: the same lamp each time)"""
    rng = np.random.default_rng(0 if still else seed)
    image = scene()
    draw = ImageDraw.Draw(image)
    x, y = at
    for _ in range(6):
        w, h = int(rng.integers(8, 26)), int(rng.integers(15, 45))
        dx = int(rng.integers(-12, 12))
        draw.ellipse([x + dx, y + 50 - h, x + dx + w, y + 50], fill=(255, int(rng.integers(90, 160)), 0))
    draw.ellipse([x + 4, y + 30, x + 18, y + 48], fill=(255, 240, 150))
    return image


def run_fire(images, zones=None) -> list[list[dict]]:
    detector = FireDetector()
    return [detector.detect(image, zones) for image in images]


def test_flickering_flames_are_a_fire_after_three_frames_in_their_place():
    found = run_fire([scene()] + [flames(i) for i in range(6)])
    assert found[1] == [] and found[2] == []
    fire = found[-1][0]
    assert fire["kind"] == "fire" and fire["label"] == "fire" and fire["score"] > 0.5
    x0, y0, x1, y1 = fire["box"]
    assert 0.1 < x0 < 0.25 and x1 < 0.35 and 0.2 < y0 < 0.5 and y1 < 0.7


def test_a_steady_warm_lamp_is_no_fire():
    assert not any(run_fire([scene()] + [flames(0, still=True) for _ in range(8)]))


def test_a_fire_inside_a_fire_zone_is_left_out_other_zones_do_not_matter():
    images = [scene()] + [flames(i) for i in range(6)]
    assert not any(run_fire(images, IgnoreZones([{"box": [0.0, 0.0, 0.5, 1.0], "scope": "fire"}])))
    assert run_fire(images, IgnoreZones([{"box": [0.0, 0.0, 0.5, 1.0], "scope": "person"}]))[-1]


def test_an_orange_car_driving_through_is_no_fire():
    images = [scene()] + [flames(i, still=True, at=(10 + i * 50, 100)) for i in range(6)]
    assert not any(run_fire(images))


def smoky(share: float) -> Image.Image:
    """the room with a grey haze over its lower part, share of its width"""
    image = scene()
    haze = Image.new("RGB", image.size, (175, 175, 175))
    mask = Image.new("L", image.size, 0)
    ImageDraw.Draw(mask).rectangle([0, 100, int(image.width * share), 179], fill=180)
    return Image.composite(haze, image, mask)


def test_a_growing_grey_haze_is_smoke():
    found = run_fire([scene()] + [smoky(0.3 + 0.1 * i) for i in range(5)])
    smoke = [d for d in found[-1] if d["label"] == "smoke"]
    assert smoke and smoke[0]["kind"] == "fire" and smoke[0]["box"][1] > 0.4
    assert not any(run_fire([scene()] * 6))


def test_the_light_changing_at_once_starts_the_comparison_anew():
    detector = FireDetector()
    detector.detect(scene())
    assert detector.detect(Image.new("RGB", (320, 180), (240, 240, 240))) == []


# ---------------------------------------------------------------- the watch's fire events
class ScriptedFire:
    def __init__(self, script):
        self.script, self.calls = script, 0

    def detect(self, image, zones=None):
        self.calls += 1
        return [{"kind": "fire", "label": "fire", "box": [0.1, 0.1, 0.2, 0.3], "score": 0.8}] if self.script(self.calls) else []


def test_fire_opens_its_own_event_with_a_clip_and_ends_ten_seconds_after_the_last_flame():
    det = detector()
    fire = ScriptedFire(lambda call: 3 <= call <= 6)
    watch = CameraWatch("cam1", FakeGrabber("u"), det, fire=fire)
    for t in range(30):
        watch.process(STILL, float(t))
        if t == 4:
            assert watch.fire_event() is not None and watch.event() is None        # no movement needed
    events = [e for e in det.events_since(0)["events"] if e["kind"] == "fire"]
    assert events and events[-1]["started_at"] == 2.0 and events[-1]["ended_at"] == 5.0
    assert events[-1]["boxes"][0]["label"] == "fire" and events[-1]["clip_complete"] and events[-1]["clip"] >= 8


def test_fire_switched_off_is_never_looked_for():
    det = detector()
    fire = ScriptedFire(lambda call: True)
    watch = CameraWatch("cam1", FakeGrabber("u"), det, fire=fire)
    watch.set_settings(DetectionSettings({"fire": False}))
    for t in range(5):
        watch.process(STILL, float(t))
    assert fire.calls == 0 and watch.fire_event() is None


# ---------------------------------------------------------------- sound
def scores(**hot) -> np.ndarray:
    out = np.zeros((3, 521), dtype=np.float32)
    for index, value in hot.items():
        out[1, int(index[1:])] = value
    return out


def test_the_audio_detector_says_which_category_it_heard_and_by_which_class():
    detector = AudioDetector(Models(), scorer=lambda samples: scores(c437=0.7, c70=0.2, c20=0.5))
    heard = detector.detect(np.zeros(16000, dtype=np.float32), ["glass_break", "barking", "baby_cry"])
    assert heard == {"glass_break": {"score": 0.7, "label": "shatter"}, "baby_cry": {"score": 0.5, "label": "baby cry"}}
    assert detector.detect(np.zeros(16000, dtype=np.float32), ["alarm"]) == {}


def test_a_clinking_glass_needs_more_than_a_shatter():
    detector = AudioDetector(Models(), scorer=lambda samples: scores(c436=0.45))
    assert detector.detect(np.zeros(16000, dtype=np.float32), ["glass_break"]) == {}


def test_without_its_model_the_audio_detector_hears_nothing():
    detector = AudioDetector(Models())
    assert not detector.available() and detector.detect(np.zeros(16000, dtype=np.float32), ["alarm"]) == {}


def test_the_audio_grabber_reads_go2rtcs_loopback_audio_as_16k_mono_pcm():
    command = AudioGrabber("rtsp://127.0.0.1:8554/cam1_sub?video").command()
    assert command[command.index("-i") + 1] == "rtsp://127.0.0.1:8554/cam1_sub?audio"
    assert "-vn" in command and command[command.index("-ar") + 1] == "16000" and command[command.index("-f") + 1] == "s16le"


def test_the_audio_grabber_gives_the_last_two_seconds_every_second():
    pcm = (np.full(16000 * 3, 16384, dtype="<i2")).tobytes()
    grabber = AudioGrabber("rtsp://x?video", popen=lambda *a, **k: FakeProcess(pcm))
    assert grabber.start()
    chunks = list(grabber.chunks())
    assert len(chunks) == 3 and chunks[0].size == 16000 and chunks[-1].size == 32000
    assert chunks[-1].dtype == np.float32 and chunks[-1][0] == pytest.approx(0.5)


def test_a_sound_opens_its_event_and_ends_after_five_quiet_seconds():
    det = detector()
    watch = CameraWatch("cam1", FakeGrabber("u"), det)
    watch.set_settings(DetectionSettings(audio={"enabled": True, "barking": False}))
    watch.process(STILL, 9.0)
    watch.process_audio({"glass_break": {"score": 0.7, "label": "shatter"}, "barking": {"score": 0.9, "label": "bark"}}, 10.0)
    assert list(watch.audio_events()) == ["glass_break"]          # barking is not listened for on this camera
    event = watch.audio_events()["glass_break"]
    assert event.kind() == "glass_break" and event.detail() == "shatter" and event.snapshot() == STILL and not event.clip_complete()
    watch.process_audio({"glass_break": {"score": 0.6, "label": "shatter"}}, 12.0)
    watch.process_audio({}, 16.0)
    assert watch.audio_events() != {}
    watch.process_audio({}, 17.5)
    assert watch.audio_events() == {}
    last = [e for e in det.events_since(0)["events"] if e["uid"] == event.uid()][-1]
    assert last["ended_at"] == 12.0 and last["kind"] == "glass_break" and last["detail"] == "shatter"


GLASS = {"glass_break": {"score": 0.7, "label": "shatter"}}


def stills(start: float, end: float, step: float = 0.5):
    return [(start + i * step, frame()) for i in range(int((end - start) / step) + 1)]


def test_a_sound_gets_its_snapshot_and_the_clip_from_five_seconds_before_to_five_after():
    det = detector()
    watch = CameraWatch("cam1", FakeGrabber("u"), det)
    play(watch, stills(0.0, 9.5))
    watch.process_audio(GLASS, 10.0)
    event = watch.audio_events()["glass_break"]
    assert event.snapshot() == STILL and not event.clip_complete()
    play(watch, stills(10.0, 12.0))
    watch.process_audio(GLASS, 12.0)
    play(watch, stills(12.5, 17.0))
    watch.process_audio({}, 17.5)                               # 5 s quiet: the sound ended at 12
    assert watch.audio_events() == {} and event.ended_at() == 12.0
    assert event.clip_complete() and det.clip(event.uid()) is not None   # its post roll (to 17) is over already
    assert event.clip_times() == [float(t) for t in range(5, 18)]
    assert sum(t < 10.0 for t in event.clip_times()) == 5 and event.clip_times()[-1] == 17.0   # -5 s, +5 s after its end
    last = [e for e in det.events_since(0)["events"] if e["uid"] == event.uid()][-1]
    assert last["clip_complete"] and last["clip"] == len(event.clip_times())


def test_a_sound_before_any_frame_is_an_event_without_a_picture():
    det = detector()
    watch = CameraWatch("cam1", FakeGrabber("u"), det)
    watch.process_audio(GLASS, 10.0)
    event = watch.audio_events()["glass_break"]
    assert event.snapshot() == b"" and event.clip_times() == []
    play(watch, stills(10.5, 11.0))
    assert event.clip_times() == [10.5]
    assert [e for e in det.events_since(0)["events"] if e["uid"] == event.uid()]


def test_a_sounds_snapshot_and_clip_have_the_privacy_zones_black():
    watch = CameraWatch("cam1", FakeGrabber("u"), detector())
    watch.set_settings(DetectionSettings(zones=[{"box": [0.0, 0.0, 0.1, 1.0], "mask_snapshot": True}]))
    play(watch, stills(0.0, 9.5))
    watch.process_audio(GLASS, 10.0)
    event = watch.audio_events()["glass_break"]
    play(watch, stills(10.0, 17.0))
    watch.process_audio({}, 17.5)
    play(watch, stills(17.5, 19.0))
    assert event.clip_complete() and len(event.clip()) > 5
    import base64
    for picture in [event.snapshot()] + [base64.b64decode(f["image"]) for f in event.clip()]:
        image = Image.open(io.BytesIO(picture)).convert("RGB")
        assert max(image.getpixel((5, 90))) < 12 and min(image.getpixel((100, 90))) > 60


def test_stopping_finishes_the_clip_of_a_sound():
    watch = CameraWatch("cam1", FakeGrabber("u"), detector())
    play(watch, stills(0.0, 9.5))
    watch.process_audio(GLASS, 10.0)
    event = watch.audio_events()["glass_break"]
    watch.stop()
    assert event.ended() and event.clip_complete()


def test_sync_hands_each_watch_what_the_hub_wants_detected():
    det = detector()
    det.sync({"cam1": "cam1_sub", "cam2": "cam2_sub"}, None, {"cam1": {"detectors": {"fire": False}, "audio": {"enabled": True}}})
    assert not det.watch("cam1").settings().enabled("fire") and det.watch("cam1").settings().audio_categories()
    assert det.watch("cam2").settings().enabled("fire") and det.watch("cam2").settings().audio_categories()


# ---------------------------------------------------------------- the smoke threshold
def last_smoke(found) -> list[dict]:
    return [d for d in found[-1] if d["label"] == "smoke"]


def test_the_smoke_threshold_defaults_to_60_percent_and_stays_within_0_and_100():
    assert DetectionSettings().keep_fire([{"label": "smoke", "score": 0.6}]) and not DetectionSettings().keep_fire([{"label": "smoke", "score": 0.59}])
    assert DetectionSettings.from_dict({}).keep_fire([{"label": "smoke", "score": 0.6}])
    assert DetectionSettings.from_dict({"smoke_threshold": 0}).keep_fire([{"label": "smoke", "score": 0.48}])
    assert not DetectionSettings.from_dict({"smoke_threshold": 150}).keep_fire([{"label": "smoke", "score": 0.95}])
    assert DetectionSettings.from_dict({"smoke_threshold": "nonsense"}).keep_fire([{"label": "smoke", "score": 0.6}])


def test_smoke_below_the_threshold_does_not_count_flames_always_do():
    smoke = [scene()] + [smoky(0.3 + 0.1 * i) for i in range(5)]
    found = run_fire(smoke)
    score = last_smoke(found)[0]["score"]
    low = DetectionSettings.from_dict({"smoke_threshold": int(score * 100)})
    high = DetectionSettings.from_dict({"smoke_threshold": min(100, int(score * 100) + 1)})
    assert low.keep_fire(found[-1]) == found[-1]                           # at the threshold: counts
    assert not last_smoke([high.keep_fire(found[-1])])
    flames_found = run_fire([scene()] + [flames(i) for i in range(6)])[-1]
    assert DetectionSettings.from_dict({"smoke_threshold": 100}).keep_fire(flames_found) == flames_found


class WeakSmoke:
    def __init__(self, score):
        self.score = score

    def detect(self, image, zones=None):
        return [{"kind": "fire", "label": "smoke", "box": [0.1, 0.1, 0.9, 0.9], "score": self.score}]


def fire_events(threshold, score) -> list[dict]:
    det = detector()
    watch = CameraWatch("cam1", FakeGrabber("u"), det, fire=WeakSmoke(score))
    watch.set_settings(DetectionSettings.from_dict({"smoke_threshold": threshold}))
    for t in range(6):
        watch.process(STILL, float(t))
    return [e for e in det.events_since(0)["events"] if e["kind"] == "fire"]


def test_the_watch_opens_no_fire_event_for_smoke_below_the_cameras_threshold():
    assert fire_events(60, 0.52) == []
    assert fire_events(60, 0.8)
    assert fire_events(50, 0.52)
