"""#294 the priority-ordered alarm rules of the surveillance events: who (a group of the known people), what (the kind of
event, faces as known or unknown), where (a camera) and when (a time of day, days of the week) decide an event's alarm
category and its colour on the timeline. the first rule that matches, from the top, wins; an event no rule matches is
red. shared by the apps (the timeline's colours) and the hub (checks the rules it stores, app/common)"""
import re
import time


class CameraAlarmRules:
    """the rules as the hub keeps them ([{id, enabled, kind, group_id, camera_id, time_start, time_end, days, category,
    color}], in their order) and what they give an event ({id, camera_id, kind, started_at, faces})"""

    DEFAULT_COLOR = "#EF5350"           # red: an event no rule matches
    KNOWN_FACE, UNKNOWN_FACE = "known_face", "unknown_face"
    # the kinds a rule's "what" can be, None: any kind
    KINDS = ("known_face", "unknown_face", "person", "fire", "animal", "motion", "glass_break", "alarm", "barking",
             "baby_cry", "feed_interrupted", "camera_down", "camera_disabled", "camera_enabled")
    DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    CATEGORIES = ("critical", "important", "normal", "not_important")      # the hub's CAMERA_CATEGORIES
    CATEGORY_COLORS = {"critical": "#EF5350", "important": "#FFA726", "normal": "#42A5F5", "not_important": "#78909C"}
    GROUP, CATEGORY = "group", "category"   # a rule's colour: the colour of the event's people's group, or of its category
    # the rules of a db that gets camera_alarm_rules for the first time (a fresh install): (kind, category, colour).
    # smoke is a fire event, so fire covers it. known people show their group's colour
    DEFAULTS = (("fire", "critical", None), ("unknown_face", "important", None),
                ("known_face", "normal", GROUP), ("person", "normal", None),
                ("animal", "not_important", None), ("motion", "not_important", None), ("barking", "not_important", None))
    _TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
    _HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")

    def __init__(self, rules: list[dict] | None = None):
        self._rules = [dict(rule) for rule in rules or []]

    def rules(self) -> list[dict]:
        return [dict(rule) for rule in self._rules]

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
    def _in_time(cls, rule: dict, at: float) -> bool:
        """the event's local time is in the rule's time of day and days. a window from later to earlier (22:00-06:00)
        goes over midnight and belongs to the day it starts on; start == end: the whole day"""
        local = time.localtime(at)
        minute, weekday = local.tm_hour * 60 + local.tm_min, local.tm_wday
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
    def matches(cls, rule: dict, event: dict) -> bool:
        if not rule.get("enabled", True):
            return False
        if rule.get("kind") and rule["kind"] != cls.kind_of(event):
            return False
        if rule.get("group_id") is not None and rule["group_id"] not in cls.group_ids(event):
            return False
        if rule.get("camera_id") is not None and rule["camera_id"] != event.get("camera_id"):
            return False
        return cls._in_time(rule, float(event.get("started_at") or 0))

    def matching_rule(self, event: dict) -> dict | None:
        """the first rule, from the top, that matches the event, None for none"""
        return next((dict(rule) for rule in self._rules if self.matches(rule, event)), None)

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

    def kind_color(self, kind: str, events: list[dict]) -> str:
        """the colour of a kind in "Types": the first rule that names the kind, else the colour most of the loaded events
        of the kind have, red without any"""
        for rule in self._rules:
            if rule.get("enabled", True) and rule.get("kind") == kind and rule.get("color") not in (None, self.GROUP, self.CATEGORY):
                return rule["color"]
        counts: dict[str, int] = {}
        for event in events:
            if self.kind_of(event) == kind:
                color = self.color(event)
                counts[color] = counts.get(color, 0) + 1
        if counts:
            return max(counts, key=lambda color: counts[color])
        for rule in self._rules:
            if rule.get("enabled", True) and rule.get("kind") == kind:
                return self.CATEGORY_COLORS.get(rule.get("category"), self.DEFAULT_COLOR)
        return self.DEFAULT_COLOR

    # ---------------------------------------------------------------- the rules as the hub stores them
    @classmethod
    def normalized(cls, rule: dict) -> dict | None:
        """a rule as stored: empty strings as None (any), days in the week's order without doubles, a colour in upper
        case. None when it is not valid: an unknown kind, day, category or colour, a time not HH:MM, or only one of the
        two times"""
        def empty(value):
            return None if value in (None, "", "any") else value

        kind, color = empty(rule.get("kind")), empty(rule.get("color"))
        start, end = empty(rule.get("time_start")), empty(rule.get("time_end"))
        days = list(dict.fromkeys(rule.get("days") or []))
        category = rule.get("category") or "normal"
        group_id, camera_id = rule.get("group_id"), rule.get("camera_id")
        if kind is not None and kind not in cls.KINDS:
            return None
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
        if any(v is not None and (not isinstance(v, int) or isinstance(v, bool)) for v in (group_id, camera_id)):
            return None
        return {"enabled": bool(rule.get("enabled", True)), "kind": kind, "group_id": group_id, "camera_id": camera_id,
                "time_start": start, "time_end": end, "days": [day for day in cls.DAYS if day in days],
                "category": category, "color": color}
