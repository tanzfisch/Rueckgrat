"""#326 smoke on a static smoke-like surface (a plain bluish-grey wall the smoke model boxes in every frame) against real
smoke: the FireDetector checks the smoke boxes against the camera's SmokeBackground. no camera, no model: frames are
drawn here, the net is a stand-in"""
import numpy as np
from PIL import Image, ImageDraw

from app.utils.fire_detector import FireDetector

SIZE = (320, 180)
WALL = [0.5, 0.0, 1.0, 1.0]          # the right half of the picture, camera 2's bluish-grey wall
FLAME = {"label": "fire", "box": [0.1, 0.2, 0.3, 0.5], "score": 0.8}


class ScriptedNet:
    """the FireNet's findings, one list per frame"""
    def __init__(self, frames):
        self.frames = list(frames)

    def detect(self, rgb):
        return self.frames.pop(0) if self.frames else []


def wall(rng, shade: float = 0.0) -> Image.Image:
    """a room with a plain bluish-grey wall on the right, with 0..2 grey levels of camera noise"""
    picture = np.zeros((SIZE[1], SIZE[0], 3), dtype=np.float32)
    picture[:, :SIZE[0] // 2] = (90, 70, 50)
    picture[:, SIZE[0] // 2:] = (150 + shade, 155 + shade, 165 + shade)
    picture += rng.uniform(-1.0, 1.0, picture.shape)
    return Image.fromarray(np.clip(picture, 0, 255).astype(np.uint8))


def plume(image: Image.Image, x: int, radius: int, grey: int = 215) -> Image.Image:
    """a light grey smoke plume around x in the right half"""
    image = image.copy()
    ImageDraw.Draw(image).ellipse([x - radius, 90 - radius, x + radius, 90 + radius], fill=(grey, grey, grey + 3))
    return image


def smoke(score: float = 0.7, box=WALL) -> dict:
    return {"label": "smoke", "box": list(box), "score": score}


def run(images, findings) -> list[list[dict]]:
    detector = FireDetector(ScriptedNet(findings))
    return [detector.detect(image) for image in images]


def smokes(found: list[dict]) -> list[dict]:
    return [d for d in found if d["label"] == "smoke"]


def test_a_static_smoke_like_wall_from_the_first_frame_is_never_smoke():
    rng = np.random.default_rng(2)
    scores = rng.uniform(0.6, 0.793, 120)           # camera 2: 0.489..0.793 in every frame
    found = run([wall(rng) for _ in scores], [[smoke(float(max(0.6, s)))] for s in scores])
    assert not any(found)


def test_smoke_appearing_and_drifting_over_the_wall_is_detected_and_stays_while_it_is_there():
    rng = np.random.default_rng(3)
    images = [wall(rng) for _ in range(10)]
    images += [plume(wall(rng), 200 + 3 * i, 25 + i) for i in range(60)]       # grows and drifts for a minute
    found = run(images, [[smoke(0.75)]] * len(images))
    assert not any(found[:10])
    assert smokes(found[12]), "smoke confirmed within 3 frames of appearing"
    assert all(smokes(f) for f in found[12:]), "an ongoing plume is not learnt as background"


def test_smoke_that_is_gone_ends_and_the_wall_is_not_smoke_afterwards():
    rng = np.random.default_rng(4)
    images = [wall(rng) for _ in range(5)] + [plume(wall(rng), 240, 40) for _ in range(10)] + [wall(rng) for _ in range(30)]
    found = run(images, [[smoke(0.75)]] * len(images))
    assert smokes(found[10])
    assert not any(found[-20:]), "the wall again once the plume is gone and the background learnt it"


def test_sudden_smoke_over_almost_the_whole_picture_is_not_suppressed():
    rng = np.random.default_rng(5)
    images = [wall(rng) for _ in range(5)]
    images += [Image.fromarray(np.clip(np.full((SIZE[1], SIZE[0], 3), (205, 205, 208)) + rng.uniform(-1, 1, (SIZE[1], SIZE[0], 3)),
                                      0, 255).astype(np.uint8)) for _ in range(10)]
    found = run(images, [[smoke(0.8, (0.0, 0.0, 1.0, 1.0))]] * len(images))
    assert not any(found[:5])
    assert all(smokes(f) for f in found[7:])


def test_flames_on_a_static_picture_are_still_a_fire():
    rng = np.random.default_rng(6)
    found = run([wall(rng) for _ in range(5)], [[FLAME]] * 5)
    assert found[2] == [{"kind": "fire", "label": "fire", "box": FLAME["box"], "score": 0.8}]
    assert all(f == found[2] for f in found[2:])
