"""#294 the priority-ordered alarm rules of the surveillance events: who (a group of the known people), what (one or more
kinds of event, faces as known or unknown), where (one or more cameras) and when (a time of day, days of the week)
decide an event's alarm category and its colour on the timeline. the first rule that matches, from the top, wins; an
event no rule matches is critical and red. shared by the apps (the timeline's colours) and the hub (checks the rules
it stores, app/common)"""
from datetime import datetime, tzinfo
import re
import time


class CameraAlarmRules:
    """the rules as the hub keeps them ([{id, enabled, kinds, group_id, camera_ids, time_start, time_end, days,
    category, color}], in their order) and what they give an event ({id, camera_id, kind, started_at, faces})"""

    DEFAULT_COLOR = "#EF5350"           # red: an event no rule matches
    DEFAULT_CATEGORY = "critical"       # an event no rule matches is critical
    KNOWN_FACE, UNKNOWN_FACE = "known_face", "unknown_face"
    # the kinds a rule's "what" can have, empty: any kind
    KINDS = ("known_face", "unknown_face", "person", "fire", "animal", "motion", "glass_break", "alarm", "barking",
             "baby_cry", "feed_interrupted", "camera_down", "camera_disabled", "camera_enabled")
    DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    CATEGORIES = ("critical", "important", "normal", "not_important")      # the hub's CAMERA_CATEGORIES
    CATEGORY_COLORS = {"critical": "#EF5350", "important": "#FFA726", "normal": "#42A5F5", "not_important": "#78909C"}
    GROUP, CATEGORY = "group", "category"   # a rule's colour: the colour of the event's people's group, or of its category
    # the rules of a db that gets camera_alarm_rules for the first time (a fresh install): (kinds, category, colour).
    # smoke is a fire event, so fire covers it. known people show their group's colour
    DEFAULTS = (
        (["fire", "alarm"], "critical", None),
        (["unknown_face", "glass_break", "baby_cry", "camera_down"], "important", None),
        (["known_face"], "normal", GROUP),
        (["person", "feed_interrupted"], "normal", None),
        (["animal", "motion", "barking", "camera_disabled", "camera_enabled"], "not_important", None),
    )
    _TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
    _HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")

    def __init__(self, rules: list[dict] | None = None, tz: tzinfo | None = None):
        self._rules = [dict(rule) for rule in rules or []]
        self._tz = tz       # #316 the timezone the rules' times of day and days are in, None: the local time

    def rules(self) -> list[dict]:
        return [dict(rule) for rule in self._rules]

    @staticmethod
    def rule_kinds(rule: dict) -> list[str]:
        """the event kinds a rule matches (empty: any kind), accepting both kinds and legacy single kind"""
        if "kinds" in rule and rule["kinds"] is not None:
            return list(rule["kinds"])
        kind = rule.get("kind")
        return [] if kind in (None, "", "any") else [kind]

    @staticmethod
    def rule_camera_ids(rule: dict) -> list[int]:
        """the camera ids a rule matches (empty: any camera), accepting both camera_ids and legacy single camera_id"""
        if "camera_ids" in rule and rule["camera_ids"] is not None:
            return list(rule["camera_ids"])
        camera_id = rule.get("camera_id")
        return [] if camera_id in (None, "", "any") else [camera_id]

    # ---------------------------------------------------------------- what an event is
    @staticmethod
    def face_known(face: dict) -> bool:
        """a face of a known person (named)"""
        return bool(face.get("name"))

    @classmethod
    def kind_of(cls, event: dict) -> str:
        """the event's kind for the rules and "Types": a face event is a known face when it has faces and every one is a
        known person, else an unknown face"""
        kind = event.get("kind") or ""
        if kind != "face":
            return kind
        faces = event.get("faces") or []
        return cls.KNOWN_FACE if faces and all(cls.face_known(face) for face in faces) else cls.UNKNOWN_FACE

    @classmethod
    def group_ids(cls, event: dict) -> set:
        """the groups of the event's known people"""
        return {face.get("group_id") for face in event.get("faces") or []
                if cls.face_known(face) and face.get("group_id") is not None}

    @staticmethod
    def _minutes(text: str) -> int:
        hours, minutes = text.split(":")
        return int(hours) * 60 + int(minutes)

    @classmethod
    def _in_time(cls, rule: dict, at: float, tz: tzinfo | None = None) -> bool:
        """the event's local time (in tz, else the local time) is in the rule's time of day and days. a window from later to earlier (22:00-06:00)
        goes over midnight and belongs to the day it starts on; start == end: the whole day"""
        if tz is None:
            local = time.localtime(at)
            minute, weekday = local.tm_hour * 60 + local.tm_min, local.tm_wday
        else:
            local_dt = datetime.fromtimestamp(at, tz)
            minute, weekday = local_dt.hour * 60 + local_dt.minute, local_dt.weekday()
        start, end = rule.get("time_start"), rule.get("time_end")
        days = rule.get("days") or []
        if start and end:
            first, last = cls._minutes(start), cls._minutes(end)
            if first < last:
                inside = first <= minute < last
            elif first > last:
                inside = minute >= first or minute < last
                if minute < last:
                    weekday = (weekday - 1) % 7          # after midnight: the day before
            else:
                inside = True
            if not inside:
                return False
        return not days or cls.DAYS[weekday] in days

    @classmethod
    def matches(cls, rule: dict, event: dict, tz: tzinfo | None = None) -> bool:
        if not rule.get("enabled", True):
            return False
        kinds = cls.rule_kinds(rule)
        if kinds and cls.kind_of(event) not in kinds:
            return False
        if rule.get("group_id") is not None and rule["group_id"] not in cls.group_ids(event):
            return False
        camera_ids = cls.rule_camera_ids(rule)
        if camera_ids and event.get("camera_id") not in camera_ids:
            return False
        return cls._in_time(rule, float(event.get("started_at") or 0), tz)

    def matching_rule(self, event: dict) -> dict | None:
        """the first rule, from the top, that matches the event, None for none"""
        return next((dict(rule) for rule in self._rules if self.matches(rule, event, self._tz)), None)

    @classmethod
    def _group_color(cls, event: dict) -> str | None:
        """the colour of the group of the event's most important known face"""
        faces = [face for face in event.get("faces") or [] if cls.face_known(face) and face.get("group_id") is not None]
        if not faces:
            return None
        return max(faces, key=lambda face: face.get("importance") or 0).get("color") or None

    def resolve(self, event: dict) -> tuple[str, str | None]:
        """(colour, category) of the event by the first rule that matches it: the rule's colour, "group" the colour of
        its people's group (red without one), "category" or none the colour of its category. red and no category when
        no rule matches"""
        rule = self.matching_rule(event)
        if rule is None:
            return self.DEFAULT_COLOR, None
        category = rule.get("category")
        color = rule.get("color")
        if color == self.GROUP:
            color = self._group_color(event) or self.DEFAULT_COLOR
        elif not color or color == self.CATEGORY:
            color = self.CATEGORY_COLORS.get(category, self.DEFAULT_COLOR)
        return color, category

    def color(self, event: dict) -> str:
        return self.resolve(event)[0]

    def event_category(self, event: dict) -> str:
        """the urgency category of an event by the rules, critical when no rule matches"""
        return self.resolve(event)[1] or self.DEFAULT_CATEGORY

    def kind_color(self, kind: str, events: list[dict]) -> str:
        """the colour of a kind in "Types": the first rule that names the kind, else the colour most of the loaded events
        of the kind have, red without any"""
        for rule in self._rules:
            if rule.get("enabled", True) and kind in self.rule_kinds(rule) and rule.get("color") not in (None, self.GROUP, self.CATEGORY):
                return rule["color"]
        counts: dict[str, int] = {}
        for event in events:
            if self.kind_of(event) == kind:
                color = self.color(event)
                counts[color] = counts.get(color, 0) + 1
        if counts:
            return max(counts, key=lambda color: counts[color])
        for rule in self._rules:
            if rule.get("enabled", True) and kind in self.rule_kinds(rule):
                return self.CATEGORY_COLORS.get(rule.get("category"), self.DEFAULT_COLOR)
        return self.DEFAULT_COLOR

    # ---------------------------------------------------------------- the rules as the hub stores them
    @classmethod
    def normalized(cls, rule: dict) -> dict | None:
        """a rule as stored: kinds in KINDS' order without doubles, camera_ids without doubles, days in the week's
        order without doubles, a colour in upper case. accepts both kinds/camera_ids lists and legacy single
        kind/camera_id. None when it is not valid"""
        def empty(value):
            return None if value in (None, "", "any") else value

        kind = empty(rule.get("kind"))
        if kind is not None and (not isinstance(kind, str) or kind not in cls.KINDS):
            return None
        if "kinds" in rule and rule["kinds"] is not None:
            raw_kinds = rule["kinds"]
            if not isinstance(raw_kinds, list) or any(not isinstance(k, str) or k not in cls.KINDS for k in raw_kinds):
                return None
            kinds = [k for k in cls.KINDS if k in raw_kinds]
            if not kinds and kind is not None:
                kinds = [kind]
        else:
            kinds = [kind] if kind is not None else []

        camera_id = empty(rule.get("camera_id"))
        if camera_id is not None and (not isinstance(camera_id, int) or isinstance(camera_id, bool)):
            return None
        if "camera_ids" in rule and rule["camera_ids"] is not None:
            raw_cameras = rule["camera_ids"]
            if not isinstance(raw_cameras, list) or any(not isinstance(c, int) or isinstance(c, bool) for c in raw_cameras):
                return None
            camera_ids = list(dict.fromkeys(raw_cameras))
            if not camera_ids and camera_id is not None:
                camera_ids = [camera_id]
        else:
            camera_ids = [camera_id] if camera_id is not None else []

        color = empty(rule.get("color"))
        start, end = empty(rule.get("time_start")), empty(rule.get("time_end"))
        days = list(dict.fromkeys(rule.get("days") or []))
        category = rule.get("category") or "normal"
        group_id = rule.get("group_id")
        if category not in cls.CATEGORIES:
            return None
        if any(day not in cls.DAYS for day in days):
            return None
        if (start is None) != (end is None):
            return None
        if any(t is not None and not (isinstance(t, str) and cls._TIME.match(t)) for t in (start, end)):
            return None
        if color is not None:
            if not isinstance(color, str):
                return None
            if color.lower() in (cls.GROUP, cls.CATEGORY):
                color = color.lower()
            elif cls._HEX.match(color):
                color = color.upper()
            else:
                return None
        if group_id is not None and (not isinstance(group_id, int) or isinstance(group_id, bool)):
            return None
        return {"enabled": bool(rule.get("enabled", True)), "kinds": kinds, "group_id": group_id,
                "camera_ids": camera_ids, "time_start": start, "time_end": end,
                "days": [day for day in cls.DAYS if day in days], "category": category, "color": color}
