import numpy as np
from PIL import Image


class FeedCheck:
    """#273 is the picture of a camera still a picture? a black screen (the camera lost its sensor, the lens is covered, the
    stream shows nothing) or one flat colour (the "no signal" or error screen of a camera or an encoder, a text or a clock
    on it covers only a few pixels) is no feed. the frame, grey and WIDTH pixels wide, is judged by its LOW and HIGH
    percentile of the grey levels, so a bit of text on it does not count: black when even the HIGH percentile is no
    brighter than the threshold, flat when the HIGH and LOW percentile are no further apart than half of it. threshold
    0..MAX_THRESHOLD grey levels of 255 (the hub's feed_interrupted_black_threshold), 0 looks at no picture"""

    WIDTH = 64
    LOW, HIGH = 3, 97
    MAX_THRESHOLD = 50
    DEFAULT_THRESHOLD = 8
    BLACK, FLAT = "black screen", "flat colour screen"

    def __init__(self, threshold: int = DEFAULT_THRESHOLD):
        self._threshold = max(0, min(int(threshold), self.MAX_THRESHOLD))

    def threshold(self) -> int:
        return self._threshold

    def problem(self, image: Image.Image) -> str:
        """what is wrong with the picture (BLACK, FLAT), "" if nothing is"""
        if self._threshold <= 0:
            return ""
        height = max(1, round(image.height * self.WIDTH / max(1, image.width)))
        grey = np.asarray(image.convert("L").resize((self.WIDTH, height), Image.BILINEAR), dtype=np.float32)
        low, high = np.percentile(grey, [self.LOW, self.HIGH])
        if high <= self._threshold:
            return self.BLACK
        if high - low <= max(1.0, self._threshold / 2):
            return self.FLAT
        return ""
