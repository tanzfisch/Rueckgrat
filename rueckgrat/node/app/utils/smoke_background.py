import numpy as np
from PIL import Image


class SmokeBackground:
    """#326 the background a camera's smoke is checked against, one per camera (FireDetector): a running average of the
    grey frames (WIDTH pixels wide), like the MotionGate's. the smoke model also boxes static smoke-like surfaces (a plain
    bluish-grey wall, clouds, a fogged corner) in every frame, which the 3 of 5 frames confirmation cannot tell from smoke.
    real smoke appears, drifts or thickens, so a smoke box counts only when the picture inside it changed against the
    background: at least CHANGED_RATIO of its pixels differ by more than PIXEL_THRESHOLD grey levels, or it differs by
    MEAN_DELTA on average. a static surface stays like the background and does not count. the background is the first
    frame, so a surface there from the start differs by nothing and is left out from the first frames on.
    the background learns the frames slowly, but not inside the smoke that is confirmed (hold): an ongoing plume is not
    learnt as background and stays different. when almost all of the picture changed against the background
    (FULL_FRAME_CHANGE, e.g. heavy smoke filling the room, or the light), every smoke box counts"""

    WIDTH = 160
    PIXEL_THRESHOLD = 12        # of 255 grey levels, well above the camera noise (a static wall: 0..2 on average)
    CHANGED_RATIO = 0.05        # of the box's pixels
    MEAN_DELTA = 6.0            # grey levels, on average over the box
    FULL_FRAME_CHANGE = 0.6     # of the picture's pixels
    LEARN_RATE = 0.05           # how much of each frame goes into the background (looked at about once a second)

    def __init__(self):
        self._background: np.ndarray | None = None
        self._held: np.ndarray | None = None         # the pixels of the smoke confirmed in the frame before
        self._last_grey: np.ndarray | None = None

    def feed(self, image: Image.Image) -> None:
        """the next frame the fire is looked for in. the background is compared with it as it is (keep), and learns it
        afterwards (learn), outside the smoke held"""
        self._last_grey = self._grey(image)
        if self._background is None or self._background.shape != self._last_grey.shape:
            self._background = self._last_grey.copy()
            self._held = np.zeros(self._last_grey.shape, dtype=bool)

    def learn(self) -> None:
        """the frame fed last goes into the background, outside the smoke held"""
        learnt = self._background + self.LEARN_RATE * (self._last_grey - self._background)
        self._background = np.where(self._held, self._background, learnt)

    def keep(self, boxes: list[dict]) -> list[dict]:
        """the smoke boxes (0..1 of the picture) of the frame fed last whose inside changed against the background"""
        if self._background is None:
            return []
        if self._full_frame_changed():
            return list(boxes)
        return [box for box in boxes if self._changed(box["box"])]

    def hold(self, boxes: list[list[float]]) -> None:
        """the confirmed smoke boxes of the frame fed last: the background does not learn their inside from the next frame.
        [] when no smoke is confirmed, the background learns everything again"""
        if self._background is None:
            return
        self._held = np.zeros(self._background.shape, dtype=bool)
        for box in boxes:
            rows, cols = self._area(box)
            self._held[rows, cols] = True

    def _changed(self, box: list[float]) -> bool:
        rows, cols = self._area(box)
        delta = np.abs(self._last_grey[rows, cols] - self._background[rows, cols])
        if delta.size == 0:
            return False
        return float((delta > self.PIXEL_THRESHOLD).mean()) >= self.CHANGED_RATIO or float(delta.mean()) >= self.MEAN_DELTA

    def _full_frame_changed(self) -> bool:
        return float((np.abs(self._last_grey - self._background) > self.PIXEL_THRESHOLD).mean()) >= self.FULL_FRAME_CHANGE

    def _area(self, box: list[float]) -> tuple[slice, slice]:
        height, width = self._background.shape
        x0, y0, x1, y1 = (min(box[0], box[2]), min(box[1], box[3]), max(box[0], box[2]), max(box[1], box[3]))
        left, right = int(np.floor(x0 * width)), int(np.ceil(x1 * width))
        top, bottom = int(np.floor(y0 * height)), int(np.ceil(y1 * height))
        left, right = max(0, min(left, width - 1)), max(1, min(right, width))
        top, bottom = max(0, min(top, height - 1)), max(1, min(bottom, height))
        return slice(top, max(bottom, top + 1)), slice(left, max(right, left + 1))

    def _grey(self, image: Image.Image) -> np.ndarray:
        height = max(1, round(image.height * self.WIDTH / max(1, image.width)))
        return np.asarray(image.convert("L").resize((self.WIDTH, height), Image.BILINEAR), dtype=np.float32)
