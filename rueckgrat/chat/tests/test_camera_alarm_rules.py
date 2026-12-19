"""#294 the priority-ordered alarm rules (CameraAlarmRules): who, what (one or more kinds), where (one or more
cameras) and when give an event its category and colour, the first rule that matches wins, an event no rule matches is
critical and red"""
import calendar
import time

from rueckgrat_client.common.camera_alarm_rules import CameraAlarmRules


def at(day, hour, minute=0):
    """unix seconds of a local time in December 2026 (7th is a Monday)"""
    return time.mktime((2026, 12, day, hour, minute, 0, 0, 0, -1))


def rule(**changes):
    return {"enabled": True, "kinds": [], "group_id": None, "camera_ids": [], "time_start": None, "time_end": None,
            "days": [], "category": "normal", "color": None, **changes}


def event(kind="motion", camera_id=1, started=None, faces=()):
    return {"id": 1, "camera_id": camera_id, "kind": kind, "started_at": at(9, 12) if started is None else started,
            "faces": list(faces)}


def face(name="", group_id=None, color=None, importance=0.5):
    return {"id": 1, "name": name, "group_id": group_id, "color": color, "importance": importance}


def test_face_events_are_known_or_unknown_faces():
    assert CameraAlarmRules.kind_of(event("face", faces=[face("Ann", 3)])) == "known_face"
    assert CameraAlarmRules.kind_of(event("face", faces=[face()])) == "unknown_face"
    assert CameraAlarmRules.kind_of(event("face")) == "unknown_face"
    assert CameraAlarmRules.kind_of(event("face", faces=[face("Ann", 3), face()])) == "unknown_face"   # a stranger too
    assert CameraAlarmRules.kind_of(event("person")) == "person"


def test_the_first_matching_rule_wins_and_an_unmatched_event_is_critical_red():
    rules = CameraAlarmRules([rule(kinds=["known_face"], group_id=4, color="#D32F2F", category="critical"),
                              rule(kinds=["known_face"], color="group", category="not_important")])
    assert rules.resolve(event("face", faces=[face("Zed", 4, "#AB47BC")])) == ("#D32F2F", "critical")
    assert rules.resolve(event("face", faces=[face("Ann", 3, "#66BB6A")])) == ("#66BB6A", "not_important")
    assert rules.resolve(event("motion")) == ("#EF5350", None)
    assert rules.event_category(event("motion")) == "critical"
    assert CameraAlarmRules().color(event("fire")) == "#EF5350" == CameraAlarmRules.DEFAULT_COLOR


def test_multiple_kinds_and_multiple_cameras_match():
    rules = CameraAlarmRules([
        rule(kinds=["animal", "motion", "barking"], camera_ids=[1, 3], category="not_important", color="#78909C"),
        rule(kinds=["fire", "alarm"], category="critical", color="#D32F2F"),
    ])
    assert rules.resolve(event("animal", camera_id=1)) == ("#78909C", "not_important")
    assert rules.resolve(event("barking", camera_id=3)) == ("#78909C", "not_important")
    assert rules.resolve(event("motion", camera_id=2)) == ("#EF5350", None)          # camera 2 not in [1, 3]
    assert rules.resolve(event("alarm", camera_id=9)) == ("#D32F2F", "critical")
    assert rules.kind_color("barking", []) == "#78909C"


def test_people_groups_and_cameras_must_match_including_legacy_single_fields():
    rules = CameraAlarmRules([{"enabled": True, "group_id": 3, "camera_id": 2, "color": "#66BB6A", "category": "normal"}])
    assert rules.color(event("face", camera_id=2, faces=[face("Ann", 3)])) == "#66BB6A"
    assert rules.color(event("face", camera_id=1, faces=[face("Ann", 3)])) == "#EF5350"     # another camera
    assert rules.color(event("face", camera_id=2, faces=[face("Bob", 5)])) == "#EF5350"     # another group
    assert rules.color(event("person", camera_id=2)) == "#EF5350"                          # nobody known
    assert CameraAlarmRules([rule(camera_ids=[2], color="#42A5F5")]).color(event("motion", camera_id=2)) == "#42A5F5"


def test_time_windows_by_day_and_over_midnight():
    day = CameraAlarmRules([rule(time_start="08:00", time_end="18:00", color="#42A5F5")])
    assert day.color(event(started=at(9, 8))) == "#42A5F5" and day.color(event(started=at(9, 17, 59))) == "#42A5F5"
    assert day.color(event(started=at(9, 18))) == "#EF5350" and day.color(event(started=at(9, 7, 59))) == "#EF5350"
    night = CameraAlarmRules([rule(time_start="22:00", time_end="06:00", color="#AB47BC")])
    assert night.color(event(started=at(9, 23))) == "#AB47BC" and night.color(event(started=at(10, 5, 59))) == "#AB47BC"
    assert night.color(event(started=at(9, 21, 59))) == "#EF5350" and night.color(event(started=at(10, 6))) == "#EF5350"


def test_days_of_the_week_and_the_night_belongs_to_the_day_it_starts():
    assert time.localtime(at(11, 12)).tm_wday == 4                                   # Friday
    friday_night = CameraAlarmRules([rule(time_start="22:00", time_end="06:00", days=["fri"], color="#AB47BC")])
    assert friday_night.color(event(started=at(11, 23))) == "#AB47BC"                # Friday 23:00
    assert friday_night.color(event(started=at(12, 3))) == "#AB47BC"                 # Saturday 03:00: Friday night
    assert friday_night.color(event(started=at(12, 23))) == "#EF5350"                # Saturday night
    assert friday_night.color(event(started=at(11, 3))) == "#EF5350"                 # Friday 03:00: Thursday night
    weekend = CameraAlarmRules([rule(days=["sat", "sun"], color="#8D6E63")])
    assert weekend.color(event(started=at(12, 12))) == "#8D6E63" and weekend.color(event(started=at(13, 1))) == "#8D6E63"
    assert weekend.color(event(started=at(11, 12))) == "#EF5350"


def test_disabled_rules_are_skipped_and_rules_can_share_a_colour():
    rules = CameraAlarmRules([rule(kinds=["motion"], color="#123456", enabled=False),
                              rule(kinds=["motion"], color="#26C6DA"), rule(kinds=["animal"], color="#26C6DA")])
    assert rules.color(event("motion")) == "#26C6DA" and rules.color(event("animal")) == "#26C6DA"


def test_colours_from_the_category_and_the_group():
    rules = CameraAlarmRules([rule(kinds=["fire"], category="critical"), rule(kinds=["animal"], category="not_important", color="category"),
                              rule(kinds=["known_face"], color="group")])
    assert rules.resolve(event("fire")) == ("#EF5350", "critical")
    assert rules.color(event("animal")) == "#78909C"
    assert rules.color(event("face", faces=[face("Cy")])) == "#EF5350"                # known, no group: red
    two = [face("Ann", 3, "#66BB6A", 0.1), face("Bob", 5, "#42A5F5", 0.9)]
    assert rules.color(event("face", faces=two)) == "#42A5F5"                        # the most important group's colour


def test_rules_are_checked_and_normalized():
    n = CameraAlarmRules.normalized
    assert n({"kind": "", "color": "#abcdef", "days": ["sun", "mon", "sun"]}) == rule(color="#ABCDEF", days=["mon", "sun"])
    assert n({"kind": "fire", "camera_id": 2}) == rule(kinds=["fire"], camera_ids=[2])
    assert n({"kinds": ["barking", "animal", "barking"], "camera_ids": [3, 1, 3]}) == rule(
        kinds=["animal", "barking"], camera_ids=[3, 1])
    assert n({"color": "GROUP"})["color"] == "group"
    assert n({"kind": "face"}) is None and n({"kinds": ["face"]}) is None and n({"kinds": "fire"}) is None
    assert n({"camera_ids": ["1"]}) is None and n({"camera_ids": [True]}) is None
    assert n({"category": "urgent"}) is None and n({"color": "red"}) is None
    assert n({"time_start": "22:00"}) is None and n({"time_start": "24:00", "time_end": "06:00"}) is None
    assert n({"days": ["monday"]}) is None and n({"group_id": "3"}) is None
    assert n({"time_start": "22:00", "time_end": "06:00"})["time_end"] == "06:00"
    assert calendar.day_name[0] == "Monday" and CameraAlarmRules.DAYS[0] == "mon"


# ---------------------------------------------------------------- #316 the rules' times in a given timezone

def utc(day, hour, minute=0):
    """unix seconds of a UTC time in December 2026"""
    from datetime import datetime, timezone
    return datetime(2026, 12, day, hour, minute, tzinfo=timezone.utc).timestamp()


def test_a_given_timezone_decides_the_time_window_instead_of_the_local_time(monkeypatch):
    from zoneinfo import ZoneInfo
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    try:
        night = [rule(time_start="22:00", time_end="04:00", color="#AB47BC")]
        at_2220_nz = utc(19, 9, 20)                                       # 09:20 UTC = 22:20 NZDT
        assert CameraAlarmRules(night, ZoneInfo("Pacific/Auckland")).color(event(started=at_2220_nz)) == "#AB47BC"
        assert CameraAlarmRules(night, ZoneInfo("UTC")).color(event(started=at_2220_nz)) == "#EF5350"
        assert CameraAlarmRules(night).color(event(started=at_2220_nz)) == "#EF5350"      # no tz: the local time (UTC)
    finally:
        monkeypatch.undo()
        time.tzset()


def test_a_given_timezone_decides_the_weekday_too():
    from zoneinfo import ZoneInfo
    sunday = CameraAlarmRules([rule(days=["sun"], color="#8D6E63")], ZoneInfo("Pacific/Auckland"))
    saturday_utc = utc(19, 12)                                            # Saturday 12:00 UTC = Sunday 01:00 NZDT
    assert sunday.color(event(started=saturday_utc)) == "#8D6E63"
    assert CameraAlarmRules([rule(days=["sun"], color="#8D6E63")], ZoneInfo("UTC")).color(
        event(started=saturday_utc)) == "#EF5350"
    friday_night = CameraAlarmRules([rule(time_start="22:00", time_end="06:00", days=["fri"], color="#AB47BC")],
                                    ZoneInfo("Pacific/Auckland"))
    assert friday_night.color(event(started=utc(18, 14))) == "#AB47BC"     # Saturday 03:00 NZDT: Friday night
    assert friday_night.color(event(started=utc(17, 14))) == "#EF5350"     # Friday 03:00 NZDT: Thursday night
