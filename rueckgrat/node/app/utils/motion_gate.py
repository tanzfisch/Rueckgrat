import numpy as np
from PIL import Image


class MotionGate:
    """#273 the cheap first stage of the camera detection: does something move in the picture? each frame, grey and
    WIDTH pixels wide, is compared with a running background (an exponential average of the frames before). a pixel has
    changed when it differs by more than PIXEL_THRESHOLD, the frame moves when more than ratio of its pixels changed.
    hysteresis: the motion starts once frames moved for START_SECONDS in a row (#302: a time, whatever the frame rate) (one flicker, a JPEG artefact is no motion)
    and ends quiet_seconds after the last moving frame, so one movement is one event and not a hundred. a frame where
    most of the picture changed at once (LIGHT_CHANGE: the light, the camera's night mode) starts the background anew.
    #273 the camera's ignore zones for motion (and for all, set_zones) are left out: their pixels never change"""

    WIDTH = 160
    PIXEL_THRESHOLD = 25        # of 255 grey levels
    LEARN_RATE = 0.02           # how much of each frame goes into the background (#302: 5 frames a second, was 0.05 at 2)
    LIGHT_CHANGE = 0.6

    START_SECONDS = 0.5         # #302 motion starts once frames moved for this long in a row, whatever the frame rate
    LEARN_SECONDS = 0.2         # the frames LEARN_RATE was set for: 5 a second

    def __init__(self, ratio: float = 0.01, start_seconds: float = START_SECONDS, quiet_seconds: float = 5.0):
        self._ratio = ratio
        self._start_seconds = start_seconds
        self._quiet_seconds = quiet_seconds
        self._background: np.ndarray | None = None
        self._moving_frames = 0
        self._moving_since: float | None = None     # the first of the moving frames in a row
        self._last_fed: float | None = None         # when the frame before was taken
        self._active = False
        self._last_motion = 0.0
        self._level = 0.0
        self._region: list[float] = []
        self._zones = None

    def set_zones(self, zones) -> None:
        """the camera's IgnoreZones (None: none)"""
        self._zones = zones

    def feed(self, image: Image.Image, now: float) -> bool:
        """the next frame (taken at now, seconds): whether there is motion now (is_active)"""
        grey = self._grey(image)
        if self._background is None or self._background.shape != grey.shape:
            self._reset(grey)
            self._last_fed = now
            return self._active
        changed = np.abs(grey - self._background) > self.PIXEL_THRESHOLD
        ignored = self._zones.mask("motion", grey.shape[1], grey.shape[0]) if self._zones is not None else None
        if ignored is not None:
            changed &= ~ignored
        self._level = float(changed.sum() / max(1, changed.size - (int(ignored.sum()) if ignored is not None else 0)))
        if self._level > self.LIGHT_CHANGE:
            self._reset(grey)
            self._last_fed = now
            return self._active
        self._background += self._learn_rate(now) * (grey - self._background)
        self._last_fed = now
        if self._level > self._ratio:
            self._moving_frames += 1
            if self._moving_since is None:
                self._moving_since = now
            self._region = self._bounds(changed)
            if self._moving_frames >= 2 and now - self._moving_since >= self._start_seconds - 1e-6:
                self._active = True
                self._last_motion = now
        else:
            self._moving_frames = 0
            self._moving_since = None
            if self._active and now - self._last_motion > self._quiet_seconds:
                self._active = False
                self._region = []
        return self._active

    def is_active(self) -> bool:
        return self._active

    def moved(self) -> bool:
        """the last frame itself moved (is_active stays on for the quiet time after)"""
        return self._active and self._moving_frames > 0

    def level(self) -> float:
        """the share of the last frame's pixels that changed (0..1)"""
        return self._level

    def region(self) -> list[float]:
        """where the last motion was: [x0, y0, x1, y1] of the changed pixels, 0..1 of the picture, [] without motion"""
        return list(self._region)

    def _learn_rate(self, now: float) -> float:
        """#302 how much this frame goes into the background: LEARN_RATE for a frame LEARN_SECONDS after the one before,
        scaled with the time since it, so the background follows at the same speed per second at any frame rate"""
        dt = self.LEARN_SECONDS if self._last_fed is None else max(0.0, now - self._last_fed)
        return 1.0 - (1.0 - self.LEARN_RATE) ** (dt / self.LEARN_SECONDS)

    def _reset(self, grey: np.ndarray) -> None:
        self._background = grey.copy()
        self._moving_frames = 0
        self._moving_since = None
        self._level = 0.0

    def _grey(self, image: Image.Image) -> np.ndarray:
        height = max(1, round(image.height * self.WIDTH / max(1, image.width)))
        return np.asarray(image.convert("L").resize((self.WIDTH, height), Image.BILINEAR), dtype=np.float32)

    @staticmethod
    def _bounds(changed: np.ndarray) -> list[float]:
        rows, cols = np.any(changed, axis=1), np.any(changed, axis=0)
        if not rows.any():
            return []
        top, bottom = np.argmax(rows), len(rows) - np.argmax(rows[::-1])
        left, right = np.argmax(cols), len(cols) - np.argmax(cols[::-1])
        height, width = changed.shape
        return [left / width, top / height, right / width, bottom / height]
