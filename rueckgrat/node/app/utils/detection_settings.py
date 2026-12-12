from .ignore_zones import IgnoreZones


class DetectionSettings:
    """#273 what the hub wants detected on one camera (its settings, CameraRelay.sync): which detectors run (DETECTORS, all
    on unless switched off; the faces only where people are looked for), whether its sound is listened to and for which
    AUDIO_CATEGORIES (on unless switched off; a camera without a microphone simply has nothing to hear), from which
    percentage smoke counts (smoke_threshold, keep_fire), and its IgnoreZones. motion switched off
    still lets the motion gate wake the other detectors, only an event that stays a movement is no event (the hub drops it)"""

    DETECTORS = ("motion", "person", "face", "animal", "fire")
    AUDIO_CATEGORIES = ("glass_break", "alarm", "barking", "baby_cry")
    SMOKE_THRESHOLD = 60        # percent

    def __init__(self, detectors: dict | None = None, audio: dict | None = None, zones: list[dict] | None = None,
                 smoke_threshold: float | None = None):
        self._detectors = {name: bool((detectors or {}).get(name, True)) for name in self.DETECTORS}
        audio = audio or {}
        self._audio = [name for name in self.AUDIO_CATEGORIES if audio.get("enabled", True) and audio.get(name, True)]
        self._zones = IgnoreZones(zones)
        try:
            threshold = float(self.SMOKE_THRESHOLD if smoke_threshold is None else smoke_threshold)
        except (TypeError, ValueError):
            threshold = float(self.SMOKE_THRESHOLD)
        self._smoke_threshold = min(100.0, max(0.0, threshold))

    @classmethod
    def from_dict(cls, data: dict | None) -> "DetectionSettings":
        """from the relay's sync: {"detectors": {name: bool}, "audio": {"enabled", category: bool}, "smoke_threshold":
        percent, "zones": [...]}"""
        data = data or {}
        return cls(data.get("detectors"), data.get("audio"), data.get("zones"), data.get("smoke_threshold"))

    def enabled(self, detector: str) -> bool:
        if detector == "face":
            return self._detectors["face"] and self._detectors["person"]
        return self._detectors.get(detector, False)

    def objects_wanted(self) -> bool:
        """the object detector (people and animals in one pass) has anything to look for"""
        return self.enabled("person") or self.enabled("animal")

    def audio_categories(self) -> list[str]:
        """what to listen for, [] while the sound is not listened to"""
        return list(self._audio)

    def keep_fire(self, found: list[dict]) -> list[dict]:
        """the fire detector's findings that count: flames always, smoke from the smoke threshold (percent) on"""
        return [d for d in found if d.get("label") != "smoke" or float(d.get("score") or 0) * 100 >= self._smoke_threshold - 1e-6]

    def zones(self) -> IgnoreZones:
        return self._zones
