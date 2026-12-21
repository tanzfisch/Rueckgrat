"""#265 per-user location for localizing web searches only (never added to scene context)"""
import math
from typing import Optional

from app.common import get_logger
logger = get_logger()


class UserLocation:
    """resolves the user's websearch location: manual override first ("setting"), else phone GPS locality ("device")"""

    MAX_LENGTH = 200

    @classmethod
    def normalize(cls, location: Optional[str]) -> Optional[str]:
        if not isinstance(location, str):
            return None
        cleaned = " ".join(location.split())
        return cleaned or None

    @classmethod
    def resolve(cls, db, user_id: int) -> tuple[str, str]:
        """(location, source): manual override ("setting"), else phone location ("device"), else ("", "")"""
        if db is None or user_id is None:
            return "", ""
        for source, value in (("setting", db.get_user_location(user_id)), ("device", db.get_device_location(user_id))):
            cleaned = cls.normalize(value)
            if cleaned:
                return cleaned, source
        return "", ""

    @classmethod
    def for_user(cls, db, user_id: int) -> Optional[str]:
        location, _ = cls.resolve(db, user_id)
        return location or None

    @classmethod
    def valid_coordinates(cls, latitude: float, longitude: float) -> bool:
        try:
            lat, lon = float(latitude), float(longitude)
        except (TypeError, ValueError):
            return False
        return math.isfinite(lat) and math.isfinite(lon) and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0

    @classmethod
    def reverse_geocode(cls, latitude: float, longitude: float, geocoder=None) -> Optional[str]:
        if not cls.valid_coordinates(latitude, longitude):
            return None
        if geocoder is None:
            from app.tools.map_tool import MapTool
            geocoder = MapTool._geocoder
        try:
            return cls.normalize(geocoder.reverse_geocode(float(latitude), float(longitude)))
        except Exception as e:
            logger.warning(f"reverse geocoding user location failed: {e!r}")
            return None
