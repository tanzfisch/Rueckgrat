import io
import json

from PIL import Image

from app.common import get_logger
logger = get_logger()


class CameraFaceCrop:
    """#329 the picture of a face an event's snapshot shows, kept with the known person it was named as (a JPEG in
    camera_face_embeddings.crop), so the person can be exported with their face and recognised again after a
    reinstall, also when the face model changed (FaceEmbedder makes the features from it anew). the face's box with
    MARGIN of its size around it, so the face finder sees the whole head, at most MAX_SIDE pixels"""

    MARGIN = 0.6
    MAX_SIDE = 640
    QUALITY = 92

    @classmethod
    def cut(cls, snapshot: bytes, box) -> bytes | None:
        """the crop (JPEG) of the face in box ([x0, y0, x1, y1], 0..1 of the snapshot), None if the snapshot or the box
        is not usable"""
        try:
            x0, y0, x1, y1 = (float(v) for v in (json.loads(box) if isinstance(box, str) else box))
        except (TypeError, ValueError):
            return None
        if not (x1 > x0 and y1 > y0):
            return None
        try:
            with Image.open(io.BytesIO(snapshot)) as image:
                image = image.convert("RGB")
                width, height = image.size
                mx, my = (x1 - x0) * cls.MARGIN, (y1 - y0) * cls.MARGIN
                left, top = max(0, int((x0 - mx) * width)), max(0, int((y0 - my) * height))
                right, bottom = min(width, int(round((x1 + mx) * width))), min(height, int(round((y1 + my) * height)))
                if right - left < 8 or bottom - top < 8:
                    return None
                crop = image.crop((left, top, right, bottom))
                if max(crop.size) > cls.MAX_SIDE:
                    crop.thumbnail((cls.MAX_SIDE, cls.MAX_SIDE))
                out = io.BytesIO()
                crop.save(out, "JPEG", quality=cls.QUALITY)
                return out.getvalue()
        except Exception as e:
            logger.warning(f"face crop not made: {e!r}")
            return None
