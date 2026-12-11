from collections import deque

import numpy as np
from PIL import Image

from .ignore_zones import IgnoreZones


class FireDetector:
    """#273 fire and smoke in a camera's picture, on the cpu with numpy only (no model, no download), one per camera: it
    compares each frame with the ones before. the frame is looked at WIDTH pixels wide, the ignore zones of fire (and of
    all) are left out first.
    flames: pixels of flame colour (the YCbCr rules of Celik and Demirel: brighter than the picture, Cr above Y above Cb,
    Cr well above Cb, R >= G > B, R bright) with a bright core (CORE) that flicker: of the flame pixels of this frame and the
    one before, FLICKER changed their brightness or came and went. a lamp, a sunset or an orange wall stays still and is
    no fire.
    smoke: grey pixels (low saturation, not dark) that are not in the slowly learned background, where the picture got
    blurrier than the background (its edges fade behind the haze), SMOKE_AREA of the picture at least.
    a cue counts once it was there in CONFIRM of the last WINDOW frames, flames in about the same place each time (a red
    car driving through moves on, a fire stays). the picture changing at once (LIGHT_CHANGE: the light, the night mode)
    starts the comparison anew"""

    WIDTH = 160
    FLAME_RED = 150
    FLAME_CHROMA = 40           # Cr - Cb
    CORE = 190                  # the brightest flame pixel is at least this bright (Y)
    FLAME_AREA = 0.002          # of the picture
    FLICKER, FLICKER_LEVEL = 0.25, 18
    SMOKE_SATURATION, SMOKE_DARK, SMOKE_BRIGHT = 25, 60, 235
    SMOKE_NEW, SMOKE_BLUR, SMOKE_AREA = 12, 0.6, 0.02
    LEARN_RATE = 0.02
    LIGHT_CHANGE = 0.6
    WINDOW, CONFIRM = 5, 3
    FIRE, SMOKE = "fire", "smoke"

    def __init__(self):
        self._grey: np.ndarray | None = None
        self._flame: np.ndarray | None = None
        self._background: np.ndarray | None = None
        self._background_edges: np.ndarray | None = None
        self._flames: deque = deque(maxlen=self.WINDOW)     # the flame box of each frame, None: no flames
        self._smokes: deque = deque(maxlen=self.WINDOW)

    def detect(self, image: Image.Image, zones: IgnoreZones | None = None) -> list[dict]:
        """the frame (taken about a second after the one before): [{"kind": "fire", "label": FIRE or SMOKE, "box":
        [x0, y0, x1, y1] 0..1 of the picture, "score"}] of the cues that are confirmed, [] for none"""
        height = max(1, round(image.height * self.WIDTH / max(1, image.width)))
        rgb = np.asarray(image.convert("RGB").resize((self.WIDTH, height), Image.BILINEAR), dtype=np.float32)
        ignored = zones.mask(self.FIRE, self.WIDTH, height) if zones is not None else None
        r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
        y = 0.299 * r + 0.587 * g + 0.114 * b
        if self._grey is None or self._grey.shape != y.shape or (np.abs(y - self._grey) > self.FLICKER_LEVEL).mean() > self.LIGHT_CHANGE:
            self._reset(y, rgb)
            return []
        flame, flicker = self._flame_cue(rgb, y, ignored)
        smoke = self._smoke_cue(rgb, y, ignored)
        self._flames.append(self._bounds(flame) if flame is not None else None)
        self._smokes.append(self._bounds(smoke) if smoke is not None else None)
        found = []
        if self._confirmed_flames():
            found.append({"kind": self.FIRE, "label": self.FIRE, "box": self._flames[-1],
                          "score": round(min(0.99, 0.5 + flicker / 2 + float(flame.mean()) * 5), 3)})
        if self._confirmed(self._smokes):
            found.append({"kind": self.FIRE, "label": self.SMOKE, "box": self._smokes[-1],
                          "score": round(min(0.95, 0.4 + float(smoke.mean()) * 4), 3)})
        return found

    def _reset(self, y: np.ndarray, rgb: np.ndarray) -> None:
        self._grey, self._flame = y, np.zeros(y.shape, dtype=bool)
        self._background, self._background_edges = y.copy(), self._edges(y)
        self._flames.clear()
        self._smokes.clear()

    def _flame_cue(self, rgb: np.ndarray, y: np.ndarray, ignored: np.ndarray | None) -> tuple[np.ndarray | None, float]:
        """the flame pixels when they flicker and are enough (else None), and how much they flicker"""
        r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
        cb = 128 - 0.168736 * r - 0.331264 * g + 0.5 * b
        cr = 128 + 0.5 * r - 0.418688 * g - 0.081312 * b
        flame = (r > self.FLAME_RED) & (r >= g) & (g > b) & (y > cb) & (cr > cb) & (cr - cb > self.FLAME_CHROMA) & (y > y.mean())
        if ignored is not None:
            flame &= ~ignored
        previous, grey = self._flame, self._grey
        self._flame, self._grey = flame, y
        region = flame | previous
        if flame.mean() < self.FLAME_AREA or not region.any() or y[flame].max() < self.CORE:
            return None, 0.0
        changed = (np.abs(y - grey) > self.FLICKER_LEVEL) | (flame ^ previous)
        flicker = float((changed & region).sum() / region.sum())
        return (flame if flicker >= self.FLICKER else None), flicker

    def _smoke_cue(self, rgb: np.ndarray, y: np.ndarray, ignored: np.ndarray | None) -> np.ndarray | None:
        """the smoke pixels when they are enough, else None. the background learns slowly, so smoke stays new a while"""
        saturation = rgb.max(axis=2) - rgb.min(axis=2)
        edges = self._edges(y)
        smoke = (saturation < self.SMOKE_SATURATION) & (y > self.SMOKE_DARK) & (y < self.SMOKE_BRIGHT) & \
                (np.abs(y - self._background) > self.SMOKE_NEW) & (edges < self._background_edges * self.SMOKE_BLUR)
        if ignored is not None:
            smoke &= ~ignored
        self._background += self.LEARN_RATE * (y - self._background)
        self._background_edges += self.LEARN_RATE * (edges - self._background_edges)
        return smoke if smoke.mean() >= self.SMOKE_AREA else None

    def _confirmed_flames(self) -> bool:
        """flames in CONFIRM of the last WINDOW frames, each time overlapping the last one's"""
        if not self._confirmed(self._flames) or self._flames[-1] is None:
            return False
        last = self._flames[-1]
        hits = [box for box in self._flames if box is not None]
        return sum(1 for box in hits if self._overlap(box, last)) >= self.CONFIRM

    def _confirmed(self, history: deque) -> bool:
        return history and history[-1] is not None and sum(1 for box in history if box is not None) >= self.CONFIRM

    @staticmethod
    def _overlap(a: list[float], b: list[float]) -> bool:
        return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]

    @staticmethod
    def _edges(y: np.ndarray) -> np.ndarray:
        """how sharp the picture is at each pixel: its brightness's change to the right and down neighbour"""
        dx = np.abs(np.diff(y, axis=1, append=y[:, -1:]))
        dy = np.abs(np.diff(y, axis=0, append=y[-1:, :]))
        return dx + dy

    @staticmethod
    def _bounds(mask: np.ndarray) -> list[float]:
        rows, cols = np.any(mask, axis=1), np.any(mask, axis=0)
        top, bottom = int(np.argmax(rows)), len(rows) - int(np.argmax(rows[::-1]))
        left, right = int(np.argmax(cols)), len(cols) - int(np.argmax(cols[::-1]))
        height, width = mask.shape
        return [round(left / width, 4), round(top / height, 4), round(right / width, 4), round(bottom / height, 4)]
