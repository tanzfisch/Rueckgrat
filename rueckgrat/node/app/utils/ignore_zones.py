import io

import numpy as np
from PIL import Image, ImageDraw


class IgnoreZones:
    """#273 the parts of a camera's picture the detection leaves alone (the hub's camera setting ignore_zones):
    rectangles [x0, y0, x1, y1] in shares of the picture (0..1), each for all detectors (scope ALL) or for one of them
    (SCOPES: a fireplace is no fire, the road is no motion, but a person there still is one). a detection is inside a zone
    when its center is, the MotionGate leaves the zone's pixels out. a zone for all with mask_snapshot is a privacy zone:
    its part of every picture is painted black (black_out) before anything looks at it, so it is in no snapshot, clip or
    sharp frame the hub gets. the masks are made once per scope and picture size"""

    ALL = "all"
    SCOPES = (ALL, "motion", "person", "animal", "fire")

    def __init__(self, zones: list[dict] | None = None):
        self._zones = [zone for zone in (self._valid(z) for z in zones or []) if zone is not None]
        self._masks: dict[tuple[str, int, int], np.ndarray | None] = {}

    @classmethod
    def _valid(cls, zone) -> dict | None:
        """the zone with its box sorted and inside the picture, None for one that is no rectangle or of an unknown scope"""
        try:
            x0, y0, x1, y1 = (min(1.0, max(0.0, float(v))) for v in zone["box"])
        except (KeyError, TypeError, ValueError):
            return None
        (x0, x1), (y0, y1) = sorted((x0, x1)), sorted((y0, y1))
        scope = zone.get("scope") or cls.ALL
        if x1 <= x0 or y1 <= y0 or scope not in cls.SCOPES:
            return None
        return {"box": [x0, y0, x1, y1], "scope": scope, "mask_snapshot": bool(zone.get("mask_snapshot")) and scope == cls.ALL}

    def zones(self) -> list[dict]:
        return [dict(zone, box=list(zone["box"])) for zone in self._zones]

    def boxes(self, scope: str) -> list[list[float]]:
        """the boxes that count for the detector scope: its own zones and the ones for all"""
        return [zone["box"] for zone in self._zones if zone["scope"] in (self.ALL, scope)]

    def contains(self, scope: str, x: float, y: float) -> bool:
        return any(x0 <= x <= x1 and y0 <= y <= y1 for x0, y0, x1, y1 in self.boxes(scope))

    def keep(self, scope: str, detections: list[dict]) -> list[dict]:
        """the detections (with a "box") of the detector scope whose center is in none of its zones"""
        return [d for d in detections if not self.contains(scope, (d["box"][0] + d["box"][2]) / 2, (d["box"][1] + d["box"][3]) / 2)]

    def mask(self, scope: str, width: int, height: int) -> np.ndarray | None:
        """height x width, True where the detector scope looks at nothing. None without a zone for it"""
        key = (scope, width, height)
        if key not in self._masks:
            boxes = self.boxes(scope)
            mask = None
            if boxes:
                mask = np.zeros((height, width), dtype=bool)
                for x0, y0, x1, y1 in boxes:
                    mask[int(y0 * height):max(int(y0 * height) + 1, round(y1 * height)),
                         int(x0 * width):max(int(x0 * width) + 1, round(x1 * width))] = True
            self._masks[key] = mask
        return self._masks[key]

    def masks_pictures(self) -> bool:
        """a privacy zone paints the pictures black there"""
        return any(zone["mask_snapshot"] for zone in self._zones)

    def black_out(self, image: Image.Image) -> Image.Image:
        """the picture with its privacy zones black (the picture itself without any)"""
        if not self.masks_pictures():
            return image
        image = image.convert("RGB")
        draw = ImageDraw.Draw(image)
        for zone in self._zones:
            if zone["mask_snapshot"]:
                x0, y0, x1, y1 = zone["box"]
                draw.rectangle([x0 * image.width, y0 * image.height, x1 * image.width - 1, y1 * image.height - 1], fill=(0, 0, 0))
        return image

    def black_out_jpeg(self, jpeg: bytes, quality: int = 85) -> bytes:
        """a JPEG with its privacy zones black, the same bytes without any (or for one that is no JPEG)"""
        if not self.masks_pictures() or not jpeg:
            return jpeg
        try:
            image = Image.open(io.BytesIO(jpeg))
            image.load()
        except Exception:
            return jpeg
        out = io.BytesIO()
        self.black_out(image).save(out, "JPEG", quality=quality)
        return out.getvalue()

    def privacy_boxes(self) -> list[list[float]]:
        """the boxes of the privacy zones (black in every picture)"""
        return [list(zone["box"]) for zone in self._zones if zone["mask_snapshot"]]

    def ffmpeg_drawboxes(self) -> str:
        """#273 the privacy zones as ffmpeg drawbox filters (a video filter chain) for the live stream, which ffmpeg
        re-encodes with them painted black (MaskedLiveStream). "" without a privacy zone"""
        return ",".join(f"drawbox=x=iw*{x0:.6f}:y=ih*{y0:.6f}:w=iw*{x1 - x0:.6f}:h=ih*{y1 - y0:.6f}:color=black:t=fill"
                        for x0, y0, x1, y1 in self.privacy_boxes())
