from collections import deque

import numpy as np
from PIL import Image

from .ignore_zones import IgnoreZones
from .smoke_background import SmokeBackground


class FireDetector:
    """#296 fire and smoke in a camera's picture, one per camera (it remembers the frames before), the FireNet (YOLOv8n of
    D-Fire) shared by all of them. a box inside one of the fire's ignore zones (or of all, its center) does not count.
    a box counts once it was there in CONFIRM of the last WINDOW frames (a box of its label overlapping it in each), the
    most certain box of the newest frame that was: its score is the CONFIRM-th best of those frames' (a smoke threshold
    then means smoke at least that certain in CONFIRM frames, DetectionSettings.keep_fire), flames from FIRE_SCORE on.
    #326 a smoke box whose inside did not change against the camera's SmokeBackground (a static smoke-like surface, e.g. a
    plain grey wall) does not count, flames always do"""

    WINDOW, CONFIRM = 5, 3
    FIRE_SCORE = 0.5
    FIRE, SMOKE = "fire", "smoke"

    def __init__(self, net):
        """net: the FireNet (or anything with its detect(rgb))"""
        self._net = net
        self._frames = {self.FIRE: deque(maxlen=self.WINDOW), self.SMOKE: deque(maxlen=self.WINDOW)}
        self._smoke_background = SmokeBackground()

    def detect(self, image: Image.Image, zones: IgnoreZones | None = None) -> list[dict]:
        """the frame (taken about a second after the one before): [{"kind": "fire", "label": FIRE or SMOKE, "box":
        [x0, y0, x1, y1] 0..1 of the picture, "score"}] of the cues that are confirmed, [] for none"""
        found = self._net.detect(np.asarray(image.convert("RGB")))
        if zones is not None:
            found = zones.keep(self.FIRE, found)
        self._smoke_background.feed(image)
        smoke = self._smoke_background.keep([d for d in found if d["label"] == self.SMOKE])
        confirmed = []
        for label, frames in self._frames.items():
            frames.append(smoke if label == self.SMOKE else [d for d in found if d["label"] == label])
            best = self._confirmed(frames)
            if best is not None and (label != self.FIRE or best["score"] >= self.FIRE_SCORE):
                confirmed.append({"kind": self.FIRE, "label": label, **best})
        # the background keeps the picture before the confirmed smoke, so an ongoing plume stays different from it
        self._smoke_background.hold([d["box"] for d in confirmed if d["label"] == self.SMOKE])
        self._smoke_background.learn()
        return confirmed

    def _confirmed(self, frames: deque) -> dict | None:
        best = None
        for box in frames[-1]:
            scores = sorted((max(d["score"] for d in hits) for hits in
                             ([d for d in frame if self._overlap(box["box"], d["box"])] for frame in frames) if hits), reverse=True)
            if len(scores) >= self.CONFIRM and (best is None or scores[self.CONFIRM - 1] > best["score"]):
                best = {"box": box["box"], "score": scores[self.CONFIRM - 1]}
        return best

    @staticmethod
    def _overlap(a, b) -> bool:
        return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]
