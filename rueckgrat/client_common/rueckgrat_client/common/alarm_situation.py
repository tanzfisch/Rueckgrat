"""#310 user-configurable alarm situation sets (e.g. Home, Away, Night): per-category alarm actions and false-alarm /
escalation controls. shared by the hub (app.common) and the apps (rueckgrat_client.common)"""
from __future__ import annotations

import os
import re


class AlarmSituation:
    """one named alarm situation with its false-alarm/escalation controls and per-category action configuration"""

    CATEGORIES = ("critical", "important", "normal", "not_important")
    SOUNDS = ("", "siren", "chime", "urgent", "beep")
    SOUND_LABELS = {"": "None", "siren": "Siren", "chime": "Chime", "urgent": "Urgent", "beep": "Beep"}
    SCRIPT_EXTENSIONS = (".py", ".sh")
    CLIP_EXTENSIONS = (".wav", ".mp3", ".ogg", ".flac", ".m4a")
    _SAFE_FILENAME = re.compile(r"^[A-Za-z0-9._ -]+$")
    DEFAULT_FLASH_COLOR = "#EF5350"
    _HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")

    DEFAULT_CONTROLS = {
        "persistence_seconds": 0.0,
        "persistence_count": 1,
        "escalation_delay_seconds": 0.0,
        "known_person_delay_seconds": 30.0,
        "camera_cooldown_seconds": 30.0,
        "snooze_minutes": 15,
    }

    DEFAULT_CATEGORY_ACTIONS = {
        "notify": False,
        "sound": "",
        "sound_volume": 0.8,
        "sound_loop": False,
        "flash_overlay": False,
        "flash_color": DEFAULT_FLASH_COLOR,
        "bring_to_front": False,
        "auto_switch_camera": False,
        "tts_announcement": False,
        "camera_spotlight": False,
        "camera_siren": False,
        "warning_clip": "",
        "script": "",
    }

    def __init__(self, name: str, controls: dict | None = None, categories: dict | None = None,
                 situation_id: int | None = None, is_active: bool = False):
        self._id = situation_id
        self._name = self.validate_name(name) or "Unnamed"
        self._is_active = bool(is_active)
        self._controls = self.normalize_controls(controls)
        self._categories = self.normalize_categories(categories)

    def id(self) -> int | None:
        return self._id

    def name(self) -> str:
        return self._name

    def is_active(self) -> bool:
        return self._is_active

    def controls(self) -> dict:
        return dict(self._controls)

    def categories(self) -> dict:
        return {cat: dict(cfg) for cat, cfg in self._categories.items()}

    def category_actions(self, category: str) -> dict:
        return dict(self._categories.get(category, self.DEFAULT_CATEGORY_ACTIONS))

    def has_any_action(self, category: str) -> bool:
        return self.category_has_action(self.category_actions(category))

    def to_dict(self) -> dict:
        return {
            "id": self._id,
            "name": self._name,
            "is_active": self._is_active,
            "controls": self.controls(),
            "categories": self.categories(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "AlarmSituation":
        return cls(
            name=str(data.get("name", "")),
            controls=data.get("controls"),
            categories=data.get("categories"),
            situation_id=data.get("id"),
            is_active=bool(data.get("is_active", False)),
        )

    @classmethod
    def defaults(cls) -> list["AlarmSituation"]:
        """the built-in situation presets seeded on first setup: Home (active), Away, Night"""
        home_cats = cls.normalize_categories({
            "critical": {
                "notify": True,
                "sound": "siren",
                "sound_volume": 0.8,
                "sound_loop": True,
                "flash_overlay": True,
                "bring_to_front": True,
                "auto_switch_camera": True,
                "tts_announcement": True,
            },
        })
        away_cats = cls.normalize_categories({
            "critical": {
                "notify": True,
                "sound": "siren",
                "sound_volume": 1.0,
                "sound_loop": True,
                "flash_overlay": True,
                "bring_to_front": True,
                "auto_switch_camera": True,
                "tts_announcement": True,
                "camera_spotlight": True,
                "camera_siren": True,
            },
            "important": {
                "notify": True,
                "sound": "urgent",
                "sound_volume": 0.8,
                "sound_loop": False,
                "flash_overlay": True,
                "bring_to_front": False,
                "auto_switch_camera": False,
                "tts_announcement": True,
                "camera_spotlight": True,
            },
        })
        night_cats = cls.normalize_categories({
            "critical": {
                "notify": True,
                "sound": "siren",
                "sound_volume": 1.0,
                "sound_loop": True,
                "flash_overlay": True,
                "bring_to_front": True,
                "auto_switch_camera": True,
                "tts_announcement": True,
                "camera_spotlight": True,
            },
            "important": {
                "notify": True,
                "sound": "chime",
                "sound_volume": 0.6,
                "sound_loop": False,
                "tts_announcement": True,
                "camera_spotlight": True,
            },
        })
        return [
            cls("Home", dict(cls.DEFAULT_CONTROLS), home_cats, is_active=True),
            cls("Away", {
                **cls.DEFAULT_CONTROLS,
                "persistence_seconds": 3.0,
                "persistence_count": 2,
                "escalation_delay_seconds": 15.0,
                "camera_cooldown_seconds": 60.0,
            }, away_cats, is_active=False),
            cls("Night", {
                **cls.DEFAULT_CONTROLS,
                "persistence_seconds": 2.0,
                "persistence_count": 1,
                "escalation_delay_seconds": 10.0,
                "camera_cooldown_seconds": 45.0,
            }, night_cats, is_active=False),
        ]

    @staticmethod
    def validate_name(name: str | None) -> str | None:
        cleaned = " ".join(str(name or "").split()).strip()
        if not cleaned or len(cleaned) > 64:
            return None
        return cleaned

    @classmethod
    def valid_script_name(cls, name: str | None) -> bool:
        if not name:
            return True
        if not isinstance(name, str):
            return False
        base = os.path.basename(name)
        if base != name or name.startswith(".") or ".." in name:
            return False
        if not cls._SAFE_FILENAME.match(name):
            return False
        return name.lower().endswith(cls.SCRIPT_EXTENSIONS)

    @classmethod
    def normalize_flash_color(cls, color: str | None) -> str:
        if isinstance(color, str):
            text = color.strip()
            if cls._HEX_COLOR.match(text):
                return text.upper()
        return cls.DEFAULT_FLASH_COLOR

    @classmethod
    def valid_clip_name(cls, name: str | None) -> bool:
        if not name:
            return True
        if not isinstance(name, str):
            return False
        base = os.path.basename(name)
        if base != name or name.startswith(".") or ".." in name:
            return False
        if not cls._SAFE_FILENAME.match(name):
            return False
        return name.lower().endswith(cls.CLIP_EXTENSIONS)

    @classmethod
    def normalize_controls(cls, controls: dict | None) -> dict:
        raw = controls if isinstance(controls, dict) else {}
        return {
            "persistence_seconds": cls._clamp_float(raw.get("persistence_seconds"), cls.DEFAULT_CONTROLS["persistence_seconds"], 0.0, 300.0),
            "persistence_count": cls._clamp_int(raw.get("persistence_count"), cls.DEFAULT_CONTROLS["persistence_count"], 1, 20),
            "escalation_delay_seconds": cls._clamp_float(raw.get("escalation_delay_seconds"), cls.DEFAULT_CONTROLS["escalation_delay_seconds"], 0.0, 300.0),
            "known_person_delay_seconds": cls._clamp_float(raw.get("known_person_delay_seconds"), cls.DEFAULT_CONTROLS["known_person_delay_seconds"], 0.0, 600.0),
            "camera_cooldown_seconds": cls._clamp_float(raw.get("camera_cooldown_seconds"), cls.DEFAULT_CONTROLS["camera_cooldown_seconds"], 0.0, 3600.0),
            "snooze_minutes": cls._clamp_int(raw.get("snooze_minutes"), cls.DEFAULT_CONTROLS["snooze_minutes"], 1, 1440),
        }

    @classmethod
    def normalize_category_actions(cls, actions: dict | None) -> dict:
        raw = actions if isinstance(actions, dict) else {}
        sound = str(raw.get("sound", cls.DEFAULT_CATEGORY_ACTIONS["sound"]) or "")
        if sound not in cls.SOUNDS:
            sound = ""
        warning_clip = str(raw.get("warning_clip", "") or "").strip()
        if not cls.valid_clip_name(warning_clip):
            warning_clip = ""
        script = str(raw.get("script", "") or "").strip()
        if not cls.valid_script_name(script):
            script = ""
        return {
            "notify": bool(raw.get("notify", cls.DEFAULT_CATEGORY_ACTIONS["notify"])),
            "sound": sound,
            "sound_volume": cls._clamp_float(raw.get("sound_volume"), cls.DEFAULT_CATEGORY_ACTIONS["sound_volume"], 0.0, 1.0),
            "sound_loop": bool(raw.get("sound_loop", cls.DEFAULT_CATEGORY_ACTIONS["sound_loop"])),
            "flash_overlay": bool(raw.get("flash_overlay", cls.DEFAULT_CATEGORY_ACTIONS["flash_overlay"])),
            "flash_color": cls.normalize_flash_color(raw.get("flash_color")),
            "bring_to_front": bool(raw.get("bring_to_front", cls.DEFAULT_CATEGORY_ACTIONS["bring_to_front"])),
            "auto_switch_camera": bool(raw.get("auto_switch_camera", cls.DEFAULT_CATEGORY_ACTIONS["auto_switch_camera"])),
            "tts_announcement": bool(raw.get("tts_announcement", cls.DEFAULT_CATEGORY_ACTIONS["tts_announcement"])),
            "camera_spotlight": bool(raw.get("camera_spotlight", cls.DEFAULT_CATEGORY_ACTIONS["camera_spotlight"])),
            "camera_siren": bool(raw.get("camera_siren", cls.DEFAULT_CATEGORY_ACTIONS["camera_siren"])),
            "warning_clip": warning_clip,
            "script": script,
        }

    @classmethod
    def normalize_categories(cls, categories: dict | None) -> dict:
        raw = categories if isinstance(categories, dict) else {}
        return {cat: cls.normalize_category_actions(raw.get(cat)) for cat in cls.CATEGORIES}

    @classmethod
    def category_has_action(cls, actions: dict | None) -> bool:
        if not isinstance(actions, dict):
            return False
        return bool(
            actions.get("notify")
            or actions.get("sound")
            or actions.get("flash_overlay")
            or actions.get("bring_to_front")
            or actions.get("auto_switch_camera")
            or actions.get("tts_announcement")
            or actions.get("camera_spotlight")
            or actions.get("camera_siren")
            or actions.get("warning_clip")
            or actions.get("script")
        )

    @staticmethod
    def _clamp_float(value, default: float, low: float, high: float) -> float:
        try:
            num = float(value)
        except (TypeError, ValueError):
            return default
        if num != num:  # NaN
            return default
        return min(max(num, low), high)

    @staticmethod
    def _clamp_int(value, default: int, low: int, high: int) -> int:
        try:
            num = int(round(float(value)))
        except (TypeError, ValueError):
            return default
        return min(max(num, low), high)
