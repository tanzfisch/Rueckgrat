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
    RECORDING_FPS = 5           # #302 frames a second the clips keep
    RECORDING_FPS_RANGE = (1, 15)
    DETECTION_SECONDS = 1.0     # #302 every how many seconds people and fire are looked for
    DETECTION_SECONDS_RANGE = (0.2, 10.0)

    def __init__(self, detectors: dict | None = None, audio: dict | None = None, zones: list[dict] | None = None,
                 smoke_threshold: float | None = None, recording_fps: float | None = None,
                 detection_ms: float | None = None):
        self._detectors = {name: bool((detectors or {}).get(name, True)) for name in self.DETECTORS}
        audio = audio or {}
        self._audio = [name for name in self.AUDIO_CATEGORIES if audio.get("enabled", True) and audio.get(name, True)]
        self._records_audio = bool(audio.get("enabled", True))     # #301 the camera's sound in its clips
        self._zones = IgnoreZones(zones)
        try:
            threshold = float(self.SMOKE_THRESHOLD if smoke_threshold is None else smoke_threshold)
        except (TypeError, ValueError):
            threshold = float(self.SMOKE_THRESHOLD)
        self._smoke_threshold = min(100.0, max(0.0, threshold))
        self._recording_fps = self._bounded(recording_fps, self.RECORDING_FPS, self.RECORDING_FPS_RANGE)
        self._detection_seconds = self._bounded(None if detection_ms is None else self._number(detection_ms, 1000.0) / 1000.0,
                                                self.DETECTION_SECONDS, self.DETECTION_SECONDS_RANGE)

    @staticmethod
    def _number(value, default: float) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    @classmethod
    def _bounded(cls, value, default: float, bounds: tuple[float, float]) -> float:
        return min(bounds[1], max(bounds[0], cls._number(default if value is None else value, default)))

    @classmethod
    def from_dict(cls, data: dict | None) -> "DetectionSettings":
        """from the relay's sync: {"detectors": {name: bool}, "audio": {"enabled", category: bool}, "smoke_threshold":
        percent, "zones": [...]}"""
        data = data or {}
        return cls(data.get("detectors"), data.get("audio"), data.get("zones"), data.get("smoke_threshold"),
                   data.get("recording_fps"), data.get("detection_ms"))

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

    def records_audio(self) -> bool:
        """#301 the camera's sound goes into its clips: while it is listened to at all (audio enabled)"""
        return self._records_audio

    def keep_fire(self, found: list[dict]) -> list[dict]:
        """the fire detector's findings that count: flames always, smoke from the smoke threshold (percent) on"""
        return [d for d in found if d.get("label") != "smoke" or float(d.get("score") or 0) * 100 >= self._smoke_threshold - 1e-6]

    def recording_fps(self) -> float:
        """#302 frames a second the clips keep"""
        return self._recording_fps

    def clip_seconds(self) -> float:
        """#302 the time between two clip frames"""
        return 1.0 / self._recording_fps

    def detection_seconds(self) -> float:
        """#302 every how many seconds people and fire are looked for"""
        return self._detection_seconds

    def grab_fps(self) -> float:
        """#302 frames a second the FrameGrabber delivers: enough for the clips and for the detection, whichever wants more"""
        return max(self._recording_fps, 1.0 / self._detection_seconds)

    def zones(self) -> IgnoreZones:
        return self._zones
