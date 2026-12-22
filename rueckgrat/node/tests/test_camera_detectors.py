"""#273 the camera detection's next stages on the node: the per camera settings (detectors, ignore zones, privacy zones),
animals and people counts from the one object detector pass, the FireDetector, the AudioDetector and AudioGrabber, and
the fire and sound events of the CameraWatch. no camera, no model, no ffmpeg: frames are drawn here, the nets are stand-ins"""
import io
import os

import numpy as np
import pytest
from PIL import Image, ImageDraw

from app.utils.audio_detector import AudioDetector
from app.utils.audio_grabber import AudioGrabber
from app.utils.camera_event import CameraEvent
from app.utils.camera_watch import CameraWatch
from app.utils.detection_settings import DetectionSettings
from test_camera_detection import FakeGrabber, ScriptedGate, feed, frame, scripted
from app.utils.fire_detector import FireDetector
from app.utils.fire_net import FireNet
from app.utils.ignore_zones import IgnoreZones
from app.utils.motion_gate import MotionGate
from app.utils.person_detector import PersonDetector
from app.utils.yolo_boxes import YoloBoxes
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
    found = detector.detect_objects(np.zeros((360, 640, 3), dtype=np.uint8))
    assert len(found["people"]) == 1 and found["animals"][0]["label"] == "cat"
    assert found["animals"][0]["score"] == pytest.approx(0.9, abs=0.001)


def test_overlapping_boxes_of_one_class_are_kept_once():
    boxes = np.array([[0, 0, 10, 10], [1, 1, 10, 10], [50, 50, 10, 10]], dtype=np.float32)
    assert YoloBoxes(640, 0.45).suppressed(boxes, np.array([0.9, 0.8, 0.7])) == [0, 2]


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
    play(watch, [(0.0, frame())] + moving(0.5, 8))      # #304 an animal counts from the second analysis in a row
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


# ---------------------------------------------------------------- FireDetector and FireNet
class ScriptedNet:
    """the FireNet's findings, one list per frame"""
    def __init__(self, frames):
        self.frames = list(frames)
        self.shapes = []

    def detect(self, rgb):
        self.shapes.append(rgb.shape)
        return self.frames.pop(0) if self.frames else []


FLAME = {"label": "fire", "box": [0.1, 0.2, 0.3, 0.5], "score": 0.8}


def smoke(score: float = 0.7, box=(0.0, 0.5, 0.6, 1.0)) -> dict:
    return {"label": "smoke", "box": list(box), "score": score}


def run_fire(frames, zones=None, image=None) -> list[list[dict]]:
    """image(i): the picture of frame i, default a black one"""
    detector = FireDetector(ScriptedNet(frames))
    image = image or (lambda i: Image.new("RGB", (320, 180)))
    return [detector.detect(image(i), zones) for i in range(len(frames))]


def test_flames_are_a_fire_once_seen_in_three_of_the_last_five_frames_in_their_place():
    found = run_fire([[FLAME], [], [FLAME], [FLAME], [FLAME]])
    assert found[0] == found[1] == found[2] == []
    assert found[3] == [{"kind": "fire", "label": "fire", "box": FLAME["box"], "score": 0.8}]


def test_flames_moving_on_are_no_fire():
    """a red car driving through: its box never overlaps the one before"""
    assert not any(run_fire([[{**FLAME, "box": [0.1 * i, 0.2, 0.1 * i + 0.08, 0.5]}] for i in range(6)]))


def test_unsure_flames_are_no_fire():
    assert not any(run_fire([[{**FLAME, "score": FireDetector.FIRE_SCORE - 0.01}]] * 5))


def changing_picture(i: int) -> Image.Image:
    """#326 smoke counts only where the picture changed against the background: every other frame is light grey"""
    return Image.new("RGB", (320, 180), (200, 200, 200) if i % 2 else (20, 20, 20))


def test_the_score_is_the_third_best_of_the_frames_it_was_seen_in():
    # the first frame is the background, its smoke (0.9) does not count: the third best of 0.5, 0.7 and 0.8 is 0.5
    found = run_fire([[smoke(0.9)], [smoke(0.5)], [smoke(0.7)], [smoke(0.8, (0.1, 0.6, 0.5, 0.9))]], image=changing_picture)
    assert found[-1] == [{"kind": "fire", "label": "smoke", "box": [0.1, 0.6, 0.5, 0.9], "score": 0.5}]


def test_a_fire_inside_a_fire_zone_is_left_out_other_zones_do_not_matter():
    frames = [[FLAME]] * 4
    assert not any(run_fire(frames, IgnoreZones([{"box": [0.0, 0.0, 0.5, 1.0], "scope": "fire"}])))
    assert run_fire(frames, IgnoreZones([{"box": [0.0, 0.0, 0.5, 1.0], "scope": "person"}]))[-1]


def test_the_net_gets_the_frame_as_rgb():
    net = ScriptedNet([])
    FireDetector(net).detect(Image.new("L", (320, 180)))
    assert net.shapes == [(180, 320, 3)]


class FakeFireNet:
    """YOLOv8's output (1 x 6 x 8400: cx, cy, w, h, smoke, fire) with a fire at (320, 100) and the same fire a bit
    less sure beside it, a weak smoke below"""
    def setInput(self, blob):
        self.input = blob

    def getUnconnectedOutLayersNames(self):
        return ["output0"]

    def forward(self, names):
        output = np.zeros((1, 6, 8400), dtype=np.float32)
        output[0, :, 0] = [320, 100, 64, 40, 0.0, 0.9]
        output[0, :, 1] = [322, 101, 64, 40, 0.0, 0.7]
        output[0, :, 2] = [320, 300, 100, 50, 0.2, 0.0]
        return [output]


class FireModels:
    def __init__(self, folder=None):
        self.folder = folder

    def path(self, name):
        path = self.folder / name if self.folder else None
        return path if path is not None and path.is_file() else None


def test_the_fire_net_finds_each_fire_once_in_the_frame():
    net = FireNet(FireModels(), net=FakeFireNet())
    found = net.detect(np.zeros((360, 640, 3), dtype=np.uint8))
    assert found == [{"label": "fire", "box": [0.45, 0.2222, 0.55, 0.3333], "score": 0.9}]       # the smoke is too weak
    assert float(net._net.input.max()) <= 1.0                                                     # 0..1 in


def test_the_fire_net_without_its_model_finds_nothing():
    net = FireNet(FireModels())
    assert not net.available() and net.detect(np.zeros((10, 10, 3), dtype=np.uint8)) == []


def test_a_model_that_is_not_the_expected_one_is_never_loaded(tmp_path):
    (tmp_path / FireNet.MODEL_FILE).write_bytes(b"not the model")
    net = FireNet(FireModels(tmp_path))
    assert not net.available()


def test_letterboxing_scales_into_the_top_left_and_boxes_come_back_to_the_frame():
    boxes = YoloBoxes(640, 0.45)
    blob, scale = boxes.letterbox(np.full((360, 1280, 3), 255, dtype=np.uint8), 1 / 255)
    assert blob.shape == (1, 3, 640, 640) and scale == 0.5
    assert blob[0, 0, 179, 0] == 1.0 and blob[0, 0, 181, 0] == pytest.approx(114 / 255)
    assert boxes.frame_box([320, 90, 320, 90], scale, 1280, 360) == [0.5, 0.5, 1.0, 1.0]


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



def test_a_long_fire_is_one_event_with_a_bounded_clip():
    """#288 a fire that goes on for minutes is one event (one alarm), not one every MAX_SECONDS"""
    det = detector()
    watch = CameraWatch("cam1", FakeGrabber("u"), det, fire=ScriptedFire(lambda call: 3 <= call <= 301))
    for t in five_fps(0.0, 329.0):
        watch.process(STILL, t)
    events = [e for e in det.events_since(0)["events"] if e["kind"] == "fire"]
    assert len({e["uid"] for e in events}) == 1
    assert events[-1]["started_at"] == 2.0 and events[-1]["ended_at"] == 300.0 and events[-1]["clip_complete"]
    assert events[-1]["clip_chunks"] == 3 and events[-1]["clip"] > 2 * CameraEvent.MAX_CLIP_FRAMES   # all of it, in chunks
    assert watch.fire_event() is None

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
    out = np.zeros((1, 527), dtype=np.float32)
    for index, value in hot.items():
        out[0, int(index[1:])] = value
    return out


def test_the_audio_detector_says_which_category_it_heard_and_by_which_class():
    detector = AudioDetector(Models(), scorer=lambda samples: scores(c443=0.7, c75=0.2, c23=0.5))
    heard = detector.detect(np.zeros(16000, dtype=np.float32), ["glass_break", "barking", "baby_cry"])
    assert heard == {"glass_break": {"score": 0.7, "label": "shatter"}, "baby_cry": {"score": 0.5, "label": "baby cry"}}
    assert detector.detect(np.zeros(16000, dtype=np.float32), ["alarm"]) == {}


def test_a_clinking_glass_needs_more_than_a_shatter():
    detector = AudioDetector(Models(), scorer=lambda samples: scores(c442=0.45))
    assert detector.detect(np.zeros(16000, dtype=np.float32), ["glass_break"]) == {}


def test_without_its_model_the_audio_detector_hears_nothing():
    detector = AudioDetector(Models())
    assert not detector.available() and detector.detect(np.zeros(16000, dtype=np.float32), ["alarm"]) == {}


def test_the_audio_detector_uses_the_classes_of_ceds_527_class_audioset_map():
    assert AudioDetector.CLASSES == 527
    assert AudioDetector.CATEGORIES == {
        "glass_break": {441: "glass", 442: "chink, clink", 443: "shatter", 470: "breaking"},
        "alarm": {388: "alarm", 396: "siren", 397: "civil defense siren", 399: "smoke alarm", 400: "fire alarm",
                  310: "car alarm"},
        "barking": {74: "dog", 75: "bark", 76: "yip", 77: "howl", 79: "growling"},
        "baby_cry": {23: "baby cry", 22: "crying, sobbing", 24: "whimper"},
    }
    assert AudioDetector.CLASS_THRESHOLDS == {441: 0.5, 442: 0.6, 24: 0.5}
    assert all(i in AudioDetector.CATEGORIES[c] for i, c in ((441, "glass_break"), (442, "glass_break"),
                                                             (24, "baby_cry")))


def test_a_whimper_needs_more_than_a_baby_cry():
    detector = AudioDetector(Models(), scorer=lambda samples: scores(c24=0.45))
    assert detector.detect(np.zeros(16000, dtype=np.float32), ["baby_cry"]) == {}
    detector = AudioDetector(Models(), scorer=lambda samples: scores(c23=0.45))
    assert detector.detect(np.zeros(16000, dtype=np.float32), ["baby_cry"]) == {"baby_cry": {"score": 0.45, "label": "baby cry"}}


def test_a_model_that_is_not_the_expected_ced_is_never_loaded(tmp_path):
    (tmp_path / AudioDetector.MODEL_FILE).write_bytes(b"not the model")
    detector = AudioDetector(Models(str(tmp_path)))
    assert not detector.available() and detector.detect(np.zeros(16000, dtype=np.float32), ["alarm"]) == {}


def real_ced(tmp_path) -> tuple[AudioDetector, dict]:
    """the real CED-Mini of RG_CED_MODELS (a folder with its model.onnx) and the sherpa test wavs of /tmp/rg306/wavs"""
    import wave
    models = os.getenv("RG_CED_MODELS", "")
    if not models:
        pytest.skip("RG_CED_MODELS is not set")
    clips = {}
    for name in ("6", "7", "8"):
        with wave.open(f"/tmp/rg306/wavs/{name}.wav") as w:
            clips[name] = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
    return AudioDetector(Models(models)), clips


def test_the_real_ced_hears_nothing_in_silence_and_the_sounds_of_the_test_wavs(tmp_path):
    detector, clips = real_ced(tmp_path)
    assert detector.available()
    every = ["glass_break", "alarm", "barking", "baby_cry"]
    assert detector.detect(np.zeros(32000, dtype=np.float32), every) == {}
    assert list(detector.detect(clips["6"][:32000], every)) == ["baby_cry"]
    assert list(detector.detect(clips["7"][:32000], every)) == ["alarm"]
    assert list(detector.detect(clips["8"][:32000], every)) == ["alarm"]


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


def five_fps(start: float, end: float) -> list[float]:
    return [round(start + i * 0.2, 3) for i in range(int((end - start) * 5 + 1e-6) + 1)]


def stills(start: float, end: float, step: float = 0.2):
    return [(start + i * step, frame()) for i in range(int((end - start) / step) + 1)]


def test_a_sound_gets_its_snapshot_and_the_clip_from_five_seconds_before_to_five_after():
    det = detector()
    watch = CameraWatch("cam1", FakeGrabber("u"), det)
    play(watch, stills(0.0, 9.8))
    watch.process_audio(GLASS, 10.0)
    event = watch.audio_events()["glass_break"]
    assert event.snapshot() == STILL and not event.clip_complete()
    play(watch, stills(10.0, 12.0))
    watch.process_audio(GLASS, 12.0)
    play(watch, stills(12.2, 17.0))
    watch.process_audio({}, 17.5)                               # 5 s quiet: the sound ended at 12
    assert watch.audio_events() == {} and event.ended_at() == 12.0
    assert event.clip_complete() and det.clip(event.uid()) is not None   # its post roll (to 17) is over already
    assert event.clip_times() == pytest.approx(five_fps(5.0, 17.0))
    assert sum(t < 10.0 for t in event.clip_times()) == 25 and event.clip_times()[-1] == 17.0   # -5 s, +5 s after its end
    last = [e for e in det.events_since(0)["events"] if e["uid"] == event.uid()][-1]
    assert last["clip_complete"] and last["clip"] == len(event.clip_times())



def test_a_long_sound_is_one_event_with_a_bounded_clip():
    """#288 an alarm sounding for minutes is one event (one alarm), not one every MAX_SECONDS"""
    det = detector()
    watch = CameraWatch("cam1", FakeGrabber("u"), det)
    for t in five_fps(0.0, 329.0):
        watch.process(STILL, t)
        watch.process_audio(GLASS if 10 <= t <= 300 else {}, t)
    events = [e for e in det.events_since(0)["events"] if e["kind"] == "glass_break"]
    assert len({e["uid"] for e in events}) == 1
    assert events[-1]["started_at"] == 10.0 and events[-1]["ended_at"] == 300.0 and events[-1]["clip_complete"]
    assert events[-1]["clip_chunks"] == 3 and events[-1]["clip"] > 2 * CameraEvent.MAX_CLIP_FRAMES   # all of it, in chunks
    assert watch.audio_events() == {}

def test_a_sound_before_any_frame_is_an_event_without_a_picture():
    det = detector()
    watch = CameraWatch("cam1", FakeGrabber("u"), det)
    watch.process_audio(GLASS, 10.0)
    event = watch.audio_events()["glass_break"]
    assert event.snapshot() == b"" and event.clip_times() == []
    play(watch, stills(10.5, 11.0))
    assert event.clip_times() == [10.5, 10.7, 10.9]      # #302 every 0.2 s
    assert [e for e in det.events_since(0)["events"] if e["uid"] == event.uid()]


def test_a_sounds_snapshot_and_clip_have_the_privacy_zones_black():
    watch = CameraWatch("cam1", FakeGrabber("u"), detector())
    watch.set_settings(DetectionSettings(zones=[{"box": [0.0, 0.0, 0.1, 1.0], "mask_snapshot": True}]))
    play(watch, stills(0.0, 9.8))
    watch.process_audio(GLASS, 10.0)
    event = watch.audio_events()["glass_break"]
    play(watch, stills(10.0, 17.0))
    watch.process_audio({}, 17.5)
    play(watch, stills(17.5, 19.0))
    assert event.clip_complete() and len(event.clip_chunk(0)["frames"]) > 5
    import base64
    for picture in [event.snapshot()] + [base64.b64decode(f["image"]) for f in event.clip_chunk(0)["frames"]]:
        image = Image.open(io.BytesIO(picture)).convert("RGB")
        assert max(image.getpixel((5, 90))) < 12 and min(image.getpixel((100, 90))) > 60


def test_stopping_finishes_the_clip_of_a_sound():
    watch = CameraWatch("cam1", FakeGrabber("u"), detector())
    play(watch, stills(0.0, 9.8))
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
    found = run_fire([[smoke(0.62), FLAME]] * 3)[-1]
    low, high = DetectionSettings.from_dict({"smoke_threshold": 62}), DetectionSettings.from_dict({"smoke_threshold": 63})
    assert low.keep_fire(found) == found                                   # at the threshold: counts
    assert [d["label"] for d in high.keep_fire(found)] == ["fire"]
    assert DetectionSettings.from_dict({"smoke_threshold": 100}).keep_fire([FLAME]) == [FLAME]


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


########### #302 recording fps and detection interval, per camera
class RateGrabber(FakeGrabber):
    """a FakeGrabber that runs (set_fps says so) and remembers its rates"""

    def __init__(self, url):
        super().__init__(url)
        self.fps, self.rates = None, []

    def set_fps(self, fps):
        changed = self.fps is not None and fps != self.fps
        self.fps = fps
        self.rates.append(fps)
        return changed


def rate_settings(fps=5, ms=1000):
    return DetectionSettings.from_dict({"recording_fps": fps, "detection_ms": ms})


def test_the_rates_have_their_defaults_and_stay_in_their_ranges():
    plain = DetectionSettings()
    assert plain.recording_fps() == 5 and plain.detection_seconds() == 1.0 and plain.grab_fps() == 5
    assert rate_settings(50, 10).recording_fps() == 15 and rate_settings(0, 10).recording_fps() == 1
    assert rate_settings(5, 50).detection_seconds() == 0.2 and rate_settings(5, 60000).detection_seconds() == 10.0
    assert rate_settings("x", None).recording_fps() == 5


def test_the_grabber_gets_the_frames_the_clips_or_the_detection_need():
    det = detector()
    grabber = RateGrabber("u")
    watch = CameraWatch("cam1", grabber, det)
    assert grabber.fps == 5                                          # the defaults
    watch.set_settings(rate_settings(10, 1000))
    assert grabber.fps == 10                                         # recording wants more
    watch.set_settings(rate_settings(1, 200))
    assert grabber.fps == 5                                          # detecting every 0.2 s wants more than recording at 1
    watch.set_settings(rate_settings(2, 4000))
    assert grabber.fps == 2


def test_the_clips_keep_the_recording_fps():
    for fps, expected in ((1, 1.0), (5, 0.2), (10, 0.1)):
        det, watch = scripted(lambda t: 10.0 <= t <= 12.0)
        watch.set_settings(rate_settings(fps, 1000))
        feed(watch, [round(i * 0.05, 3) for i in range(0, 601)])      # 20 frames a second in
        final = det.events_since(0)["events"][-1]
        times = [f["at"] for f in det.clip(final["uid"])["frames"]]
        steps = [b - a for a, b in zip(times, times[1:])]
        assert steps and all(abs(s - expected) < 0.051 for s in steps), (fps, steps[:5])


def test_people_and_fire_are_looked_for_every_detection_interval():
    for ms, looks in ((1000, 5), (2000, 3), (500, 9)):
        det = detector([PERSON])
        fire = ScriptedFire(lambda call: False)
        watch = CameraWatch("cam1", FakeGrabber("u"), det, gate=ScriptedGate(lambda t: t >= 0.0), fire=fire)
        watch.set_settings(rate_settings(10, ms))
        play(watch, [(round(i * 0.1, 3), frame()) for i in range(0, 41)])      # 0 .. 4 s, 10 frames a second
        assert det.person_detector().calls == looks, (ms, det.person_detector().calls)
        assert fire.calls == looks, (ms, fire.calls)


def test_motion_starts_after_about_half_a_second_of_moving_at_any_frame_rate():
    for step in (1.0, 0.5, 0.2, 0.1):
        gate = MotionGate()
        t = 0.0
        while t < 3.0:
            gate.feed(frame(), round(t, 3))
            t += step
        started = None
        first = round(t, 3)
        for i in range(int(3.0 / step) + 1):
            now = round(first + i * step, 3)
            if gate.feed(frame(40 + i * 6), now) and started is None:
                started = now - first
        assert started is not None and 0.5 - 1e-6 <= started <= 0.5 + step + 1e-6, (step, started)



# ---------------------------------------------------------------- #301 the camera's sound in the clips
import base64
import wave

from app.utils.clip_audio import ClipAudio


def tone(seconds: float, level: int = 1000) -> bytes:
    return np.full(int(16000 * seconds), level, dtype="<i2").tobytes()


def wav_of(audio: dict) -> tuple[int, int, bytes]:
    with wave.open(io.BytesIO(base64.b64decode(audio["wav"]))) as wav:
        return wav.getframerate(), wav.getnchannels(), wav.readframes(wav.getnframes())


def test_the_audio_grabber_keeps_the_pcm_of_each_hop_for_the_clips():
    pcm = tone(2.0, 16384) + tone(1.0, 100)
    grabber = AudioGrabber("rtsp://x?video", popen=lambda *a, **k: FakeProcess(pcm))
    assert grabber.start() and ClipAudio.RATE == AudioGrabber.RATE
    hops = []
    for _ in grabber.chunks():
        hops.append(grabber.hop())
    assert hops == [tone(1.0, 16384), tone(1.0, 16384), tone(1.0, 100)]


def test_clip_audio_joins_its_pieces_into_a_wav_with_silence_in_its_gaps():
    audio = ClipAudio()
    assert audio.to_dict() is None                                  # no microphone: no sound
    audio.add(tone(1.0, 10), 100.0)
    audio.add(tone(1.0, 20), 101.02)                                # a little late: straight after it
    audio.add(tone(1.0, 30), 104.0)                                 # ffmpeg started again: 2 s of silence before it
    data = audio.to_dict()
    rate, channels, pcm = wav_of(data)
    assert data["at"] == 100.0 and rate == 16000 and channels == 1
    assert pcm == tone(1.0, 10) + tone(1.0, 20) + bytes(64000) + tone(1.0, 30)
    audio.trim(103.0)
    assert audio.seconds() == 2.0


def test_an_event_records_the_sound_from_five_seconds_before_to_five_after_its_end():
    det = detector()
    watch = CameraWatch("cam1", FakeGrabber("u"), det)
    for second in range(0, 10):                                     # nothing yet: the recent sound only
        watch.record_audio(tone(1.0, second), float(second))
    play(watch, stills(0.0, 9.8))
    watch.process_audio(GLASS, 10.0)
    event = watch.audio_events()["glass_break"]
    for second in range(10, 20):
        watch.record_audio(tone(1.0, second), float(second))
        play(watch, stills(float(second), second + 0.8))
        watch.process_audio(GLASS if second <= 12 else {}, float(second))
    play(watch, stills(20.0, 21.0))
    assert event.clip_complete() and event.ended_at() == 12.0
    audio = det.clip(event.uid())["audio"]
    rate, _, pcm = wav_of(audio)
    assert audio["at"] == 5.0                                       # 5 s before its start
    assert pcm == b"".join(tone(1.0, s) for s in range(5, 18))      # to the end of its post roll (17)


def test_without_sound_listened_to_nothing_is_recorded_and_a_camera_without_microphone_has_none():
    assert DetectionSettings().records_audio() and not DetectionSettings(audio={"enabled": False}).records_audio()
    det = detector()
    watch = CameraWatch("cam1", FakeGrabber("u"), det)
    play(watch, stills(0.0, 9.8))
    watch.process_audio(GLASS, 10.0)
    event = watch.audio_events()["glass_break"]
    play(watch, stills(10.0, 17.0))
    watch.process_audio({}, 17.5)
    play(watch, stills(17.5, 18.0))
    assert event.clip_complete() and det.clip(event.uid())["frames"] and det.clip(event.uid())["audio"] is None


# ---------------------------------------------------------------- #304 D-FINE-S and the animal filters
PERSON_BOX = [0.13125, 0.456, 0.125, 0.25]


def objects(*items) -> dict:
    """what the PersonDetector makes of a net that answers these (COCO class, score, box cx cy w h)"""
    return PersonDetector(Models(), net=FakeNet(items)).detect_objects(np.zeros((360, 640, 3), dtype=np.uint8))


def test_the_coco_classes_are_zero_indexed_and_only_people_and_animals_count():
    found = objects((0, 0.9, PERSON_BOX), (16, 0.9, [0.7, 0.7, 0.1, 0.1]), (2, 0.95, [0.3, 0.3, 0.1, 0.1]))
    assert len(found["people"]) == 1 and [a["label"] for a in found["animals"]] == ["dog"]


def test_animals_need_more_certainty_than_people():
    found = objects((0, 0.55, PERSON_BOX), (15, 0.6, [0.7, 0.7, 0.1, 0.1]), (16, 0.75, [0.4, 0.8, 0.1, 0.1]))
    assert len(found["people"]) == 1 and [a["label"] for a in found["animals"]] == ["dog"]
    assert objects((0, 0.45, PERSON_BOX))["people"] == []


def test_an_animal_mostly_inside_a_person_is_left_out_one_beside_them_stays():
    # the person spans x 0.069..0.194, y 0.331..0.581
    found = objects((0, 0.9, PERSON_BOX), (16, 0.9, [0.13, 0.5, 0.08, 0.1]), (15, 0.9, [0.23, 0.5, 0.1, 0.1]))
    assert len(found["people"]) == 1 and [a["label"] for a in found["animals"]] == ["cat"]


def test_exotic_animals_are_not_reported():
    found = objects((20, 0.95, [0.3, 0.3, 0.2, 0.2]), (22, 0.95, [0.6, 0.3, 0.2, 0.2]), (23, 0.95, [0.8, 0.6, 0.1, 0.3]),
                    (19, 0.95, [0.5, 0.7, 0.2, 0.2]))
    assert [a["label"] for a in found["animals"]] == ["cow"] and PersonDetector.ANIMALS.keys().isdisjoint({20, 22, 23})


def test_boxes_are_kept_inside_the_frame():
    found = objects((0, 0.9, [0.05, 0.5, 0.2, 0.5]))
    assert found["people"][0]["box"] == [0.0, 0.25, 0.15, 0.75]


def test_a_model_that_is_not_the_expected_dfine_is_never_loaded(tmp_path):
    (tmp_path / PersonDetector.MODEL_FILE).write_bytes(b"not the model")
    detector = PersonDetector(Models(str(tmp_path)))
    assert not detector.available() and detector.detect_objects(np.zeros((10, 10, 3), dtype=np.uint8))["people"] == []


def test_the_real_dfine_finds_the_people_and_the_animals():
    models = os.getenv("RG_DFINE_MODELS", "")
    if not models:
        pytest.skip("RG_DFINE_MODELS is not set")
    detector = PersonDetector(Models(models))
    assert detector.available()
    found = detector.detect_objects(np.asarray(Image.open("/tmp/rg304/bus.jpg").convert("RGB")))
    assert len(found["people"]) >= 3 and found["people"][0]["score"] > 0.8
    found = detector.detect_objects(np.asarray(Image.open("/tmp/rg304/cats.jpg").convert("RGB")))
    assert [a["label"] for a in found["animals"]] == ["cat", "cat"]


def analysed(watch: CameraWatch, det, animals_per_analysis: list[list[dict]]) -> list[str]:
    """plays a movement with one analysis a second, the fake detector answering these animals; the event's kind after each"""
    kinds = []
    play(watch, [(0.0, frame())])
    for i, animals in enumerate(animals_per_analysis):
        det.person_detector().animals = animals
        play(watch, moving(0.5 + i * 1.0, 5, 0.2))
        kinds.append(watch.event().kind())
    return kinds


def test_an_animal_counts_only_when_seen_in_two_analyses_in_a_row():
    det = detector()
    watch = CameraWatch("cam1", FakeGrabber("u"), det)
    assert analysed(watch, det, [[DOG], [], [DOG], [DOG]]) == ["motion", "motion", "motion", "animal"]


def test_an_animal_of_another_kind_or_somewhere_else_does_not_confirm():
    det = detector()
    watch = CameraWatch("cam1", FakeGrabber("u"), det)
    cat = {**DOG, "label": "cat"}
    elsewhere = {**DOG, "box": [0.1, 0.1, 0.3, 0.4]}
    assert analysed(watch, det, [[DOG], [cat], [elsewhere], [elsewhere]]) == ["motion", "motion", "motion", "animal"]


def test_a_person_counts_at_the_first_analysis():
    det = detector([PERSON])
    watch = CameraWatch("cam1", FakeGrabber("u"), det)
    assert analysed(watch, det, [[]]) == ["person"]
