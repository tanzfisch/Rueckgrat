"""#287/#294 surveillance event categories and priority-ordered alarm rules: how urgent each event is from the rules
(unmatched -> critical), what the companion hears and the notify alarm"""
import sqlite3
import time

from test_camera_access import client, hub, GUARD, WATCHER      # noqa: F401  (app.main with its stubs first)
from test_camera_face_groups import broker, pull, companion, surveillance_job, rows      # noqa: F401  (fixtures)
from test_camera_detection_settings import event_of
from app.utils import camera_broker
from app.common.camera_alarm_rules import CameraAlarmRules
from app.companion import prompts


class Sent:
    """the MessageQueue of the camera broker: what went to which user"""
    messages = []

    def send_data(self, data, user_id=None, session=None):
        Sent.messages.append((user_id, data))


def alerts(monkeypatch):
    Sent.messages = []
    monkeypatch.setattr(camera_broker, "MessageQueue", Sent)
    return Sent.messages


def test_the_kinds_have_default_categories_and_critical_notifies(broker):
    categories = broker.categories()
    assert categories["kinds"]["fire"] == "critical" and categories["kinds"]["animal"] == "not_important"
    assert categories["kinds"]["motion"] == "normal"
    assert categories["alarms"]["critical"] == ["notify"] and categories["alarms"]["normal"] == []
    assert categories["categories"] == ["critical", "important", "normal", "not_important"]
    assert categories["alarm_kinds"] == ["notify"]


def test_categories_and_alarms_are_changed_and_unknown_ones_refused(broker):
    changed = broker.update_categories({"animal": "critical"}, {"important": ["notify"]})
    assert changed["kinds"]["animal"] == "critical" and changed["alarms"]["important"] == ["notify"]
    assert broker.db.camera_kind_category("animal") == "critical"
    assert broker.update_categories({"unicorn": "critical"}) is None
    assert broker.update_categories({"animal": "urgent"}) is None
    assert broker.update_categories(alarms={"critical": ["siren"]}) is None
    assert broker.categories()["kinds"]["animal"] == "critical"


def test_a_critical_event_notifies_the_surveillance_users_once(broker, monkeypatch):
    sent = alerts(monkeypatch)
    pull(broker, event_of("f1", broker.cam, "fire", detail="flames"))
    pull(broker, event_of("f1", broker.cam, "fire", detail="flames", ended=time.time(), revision=2))
    guard = broker.db.get_user_id(GUARD)
    assert [user for user, _ in sent] == [guard]        # the watcher has no surveillance tool, the second pull is the same event
    alert = sent[0][1]["camera_alert"]
    assert alert["kind"] == "fire" and alert["category"] == "critical" and alert["camera"]


def test_a_category_without_alarms_notifies_nobody_until_it_gets_one(broker, monkeypatch):
    sent = alerts(monkeypatch)
    pull(broker, event_of("g1", broker.cam, "glass_break"))      # default rules: important (no notify yet)
    assert sent == []
    broker.update_categories(alarms={"important": ["notify"]})
    pull(broker, event_of("g2", broker.cam, "glass_break", revision=2))
    assert len(sent) == 1 and sent[0][1]["camera_alert"]["category"] == "important"


def test_unmatched_events_default_to_critical_for_alarms_and_companion(broker, monkeypatch):
    sent = alerts(monkeypatch)
    broker.update_alarm_rules([])                                # no rules: everything unmatched -> critical
    mia = companion(broker.db, GUARD)
    pull(broker, event_of("m1", broker.cam, "motion"))
    assert len(sent) == 1 and sent[0][1]["camera_alert"]["category"] == "critical"
    job = surveillance_job(broker, mia, 12)
    text = job.event_text(broker.db.get_camera_event(broker.list_events(0, 10 ** 10)[-1]["id"]))
    assert "CATEGORY: critical" in text


def test_an_old_event_fetched_again_sets_off_no_alarm(broker, monkeypatch):
    sent = alerts(monkeypatch)
    pull(broker, event_of("old", broker.cam, "fire", started=1000.0, ended=1010.0))
    assert sent == []


def test_the_companion_hears_the_category_from_alarm_rules(broker):
    broker.update_alarm_rules([{**RULE, "kinds": ["glass_break", "barking"], "category": "not_important"}])
    mia = companion(broker.db, GUARD)
    pull(broker, event_of("g1", broker.cam, "glass_break", detail="shatter"))
    job = surveillance_job(broker, mia, 12)
    text = job.event_text(broker.db.get_camera_event(broker.list_events(0, 10 ** 10)[-1]["id"]))
    assert "CATEGORY: not important" in text


def test_viewers_read_the_categories_and_managers_change_them(client):
    client.db.create_user("viewer", "x", surveillance_allowed=True)
    assert client.get("/cameras/categories").json()["kinds"]["fire"] == "critical"
    assert client.patch("/cameras/categories", json={"kinds": {"fire": "important"}}).json()["kinds"]["fire"] == "important"
    assert client.patch("/cameras/categories", json={"kinds": {"fire": "urgent"}}).status_code == 400
    client.user["name"] = "viewer"
    assert client.get("/cameras/categories").status_code == 200
    assert client.patch("/cameras/categories", json={"kinds": {"fire": "critical"}}).status_code == 403
    client.user["name"] = WATCHER
    assert client.get("/cameras/categories").status_code == 403


# ---------------------------------------------------------------- #294 the colours of the event kinds
def test_no_kind_has_a_colour_until_one_is_set_and_it_can_be_set_back(broker):
    assert broker.categories()["colors"] == {}
    changed = broker.update_categories(colors={"fire": "#42A5F5", "motion": "#ab47bc"})
    assert changed["colors"] == {"fire": "#42A5F5", "motion": "#AB47BC"}
    assert broker.update_categories({"animal": "critical"})["colors"] == changed["colors"]   # a category keeps the colours
    assert broker.update_categories(colors={"fire": None})["colors"] == {"motion": "#AB47BC"}


def test_an_unknown_kind_or_a_colour_that_is_not_hex_stores_nothing(broker):
    broker.update_categories({"animal": "critical"}, colors={"fire": "#42A5F5"})
    assert broker.update_categories({"animal": "normal"}, colors={"unicorn": "#42A5F5"}) is None
    assert broker.update_categories({"animal": "normal"}, colors={"motion": "blue"}) is None
    assert broker.update_categories(colors={"motion": "#12345"}) is None
    assert broker.categories()["kinds"]["animal"] == "critical" and broker.categories()["colors"] == {"fire": "#42A5F5"}


def test_the_colours_are_read_by_viewers_and_changed_by_managers(client):
    client.db.create_user("viewer", "x", surveillance_allowed=True)
    assert client.get("/cameras/categories").json()["colors"] == {}
    assert client.patch("/cameras/categories", json={"colors": {"person": "#26A69A"}}).json()["colors"] == {"person": "#26A69A"}
    assert client.patch("/cameras/categories", json={"colors": {"person": "teal"}}).status_code == 422
    assert client.patch("/cameras/categories", json={"colors": {"unicorn": "#26A69A"}}).status_code == 400
    assert client.patch("/cameras/categories", json={"colors": {"person": None}}).json()["colors"] == {}
    client.patch("/cameras/categories", json={"colors": {"person": "#26A69A"}})
    client.user["name"] = "viewer"
    assert client.get("/cameras/categories").json()["colors"] == {"person": "#26A69A"}
    assert client.patch("/cameras/categories", json={"colors": {"person": "#42A5F5"}}).status_code == 403


def test_colours_are_stored_in_upper_case_and_several_kinds_can_share_one(client):
    changed = client.patch("/cameras/categories", json={"colors": {"fire": "#FF6600", "motion": "#ff6600", "animal": "#FF6600"}})
    assert changed.json()["colors"] == {"fire": "#FF6600", "motion": "#FF6600", "animal": "#FF6600"}
    assert client.patch("/cameras/categories", json={"colors": {"person": "#ABCDEF"}}).json()["colors"]["person"] == "#ABCDEF"


# ---------------------------------------------------------------- #294 the priority-ordered alarm rules
DEFAULTS = CameraAlarmRules.DEFAULTS      # a new db's alarm rules

RULE = {"enabled": True, "kinds": [], "group_id": None, "camera_ids": [], "time_start": None, "time_end": None,
        "days": [], "category": "normal", "color": None}


def test_a_new_db_has_the_default_alarm_rules_in_their_order(broker):
    rules = broker.alarm_rules()
    assert [(r["kinds"], r["category"], r["color"]) for r in rules["rules"]] == list(DEFAULTS)
    assert "known_face" in rules["kinds"] and "unknown_face" in rules["kinds"]
    assert rules["categories"] == ["critical", "important", "normal", "not_important"]
    family = {**RULE, "kinds": ["known_face"], "group_id": 3, "color": "group", "category": "not_important"}
    night = {**RULE, "kinds": ["unknown_face", "person"], "camera_ids": [1, 2], "time_start": "22:00", "time_end": "06:00",
             "days": ["sat", "fri"], "category": "critical", "color": "#d32f2f"}
    stored = broker.update_alarm_rules([family, night])["rules"]
    assert [r["kinds"] for r in stored] == [["known_face"], ["unknown_face", "person"]]
    assert stored[1]["camera_ids"] == [1, 2] and stored[1]["color"] == "#D32F2F" and stored[1]["days"] == ["fri", "sat"]
    assert stored[0]["group_id"] == 3
    reordered = broker.update_alarm_rules([night, family])["rules"]
    assert [r["kinds"] for r in reordered] == [["unknown_face", "person"], ["known_face"]]
    assert [r["kinds"] for r in broker.alarm_rules()["rules"]] == [["unknown_face", "person"], ["known_face"]]
    assert broker.update_alarm_rules([])["rules"] == []


def test_legacy_single_kind_and_camera_id_rows_and_payloads_stay_compatible(client):
    # API accepts legacy single kind / camera_id
    legacy = {"enabled": True, "kind": "fire", "camera_id": 5, "category": "critical", "color": "#FF6600"}
    stored = client.put("/cameras/alarm-rules", json={"rules": [legacy]}).json()["rules"]
    assert stored[0]["kinds"] == ["fire"] and stored[0]["camera_ids"] == [5]
    # DB reads legacy rows that only populated kind / camera_id columns
    with sqlite3.connect(client.db.db_path) as conn:
        conn.execute("DELETE FROM camera_alarm_rules")
        conn.execute("""INSERT INTO camera_alarm_rules (position, enabled, kind, camera_id, category)
                        VALUES (0, 1, 'barking', 7, 'not_important')""")
    read_back = client.db.get_camera_alarm_rules()
    assert read_back[0]["kinds"] == ["barking"] and read_back[0]["camera_ids"] == [7]


def test_an_invalid_alarm_rule_stores_nothing(broker):
    broker.update_alarm_rules([{**RULE, "kinds": ["fire"], "color": "#FF6600"}])
    for bad in ({"kind": "face"}, {"kinds": ["face"]}, {"category": "urgent"}, {"color": "red"}, {"time_start": "22:00"},
                {"time_start": "25:00", "time_end": "06:00"}, {"days": ["monday"]}):
        assert broker.update_alarm_rules([RULE, {**RULE, **bad}]) is None
    assert [r["kinds"] for r in broker.alarm_rules()["rules"]] == [["fire"]]


def test_the_alarm_rules_are_read_by_viewers_and_changed_by_managers(client):
    assert [(r["kinds"], r["category"], r["color"]) for r in client.get("/cameras/alarm-rules").json()["rules"]] == list(DEFAULTS)
    rules = [{**RULE, "kinds": ["motion", "animal"], "camera_ids": [1, 2], "color": "#ff6600"},
             {**RULE, "kinds": ["barking"], "color": "#FF6600", "enabled": False}]
    stored = client.put("/cameras/alarm-rules", json={"rules": rules}).json()["rules"]
    assert [r["color"] for r in stored] == ["#FF6600", "#FF6600"] and stored[1]["enabled"] is False
    assert stored[0]["kinds"] == ["animal", "motion"] and stored[0]["camera_ids"] == [1, 2]
    assert client.put("/cameras/alarm-rules", json={"rules": [{**RULE, "kinds": ["face"]}]}).status_code == 400
    assert client.get("/cameras/categories").status_code == 200
    client.db.create_user("viewer", "x", surveillance_allowed=True)
    client.user["name"] = "viewer"
    assert [r["kinds"] for r in client.get("/cameras/alarm-rules").json()["rules"]] == [["animal", "motion"], ["barking"]]
    assert client.put("/cameras/alarm-rules", json={"rules": []}).status_code == 403


# ---------------------------------------------------------------- #316 the companion and not important events


def category_rule(kind, category):
    return {"kinds": [kind], "category": category, "color": None, "enabled": True}


def test_not_important_events_do_not_reach_the_companions_normal_and_above_do(broker):
    broker.update_settings(broker.cam, audio_enabled=False)
    mia = companion(broker.db, GUARD)
    now = time.time()
    pull(broker, event_of("m1", broker.cam, "motion", ended=now - 5))                  # not important by the default rules
    assert rows(broker.db, mia) == [] and broker.woken == []
    pull(broker, event_of("p1", broker.cam, "person", ended=now - 5, revision=2))      # normal
    assert len(rows(broker.db, mia)) == 1 and broker.woken == [1]
    broker.update_alarm_rules([category_rule("person", "important"), category_rule("motion", "normal")])
    pull(broker, event_of("m2", broker.cam, "motion", ended=now - 5, revision=3))      # normal now
    pull(broker, event_of("p2", broker.cam, "person", ended=now - 5, revision=4))      # important
    pull(broker, event_of("f1", broker.cam, "fire", ended=now - 5, revision=5))        # unmatched: critical
    assert len(rows(broker.db, mia)) == 4
    broker.update_alarm_rules([category_rule("person", "not_important")])
    pull(broker, event_of("p3", broker.cam, "person", ended=now - 5, revision=6))
    assert len(rows(broker.db, mia)) == 4


def test_a_not_important_event_stays_untold_when_its_rules_change_later(broker):
    broker.update_settings(broker.cam, audio_enabled=False)
    mia = companion(broker.db, GUARD)
    now = time.time()
    pull(broker, event_of("m1", broker.cam, "motion", ended=now - 5))
    broker.update_alarm_rules([category_rule("motion", "normal")])
    pull(broker, event_of("m1", broker.cam, "motion", ended=now - 5, revision=2))
    assert rows(broker.db, mia) == []


def test_the_surveillance_job_stays_quiet_for_an_event_that_is_not_important_now(broker):
    broker.update_alarm_rules([category_rule("person", "normal")])
    pull(broker, event_of("p1", broker.cam, "person", started=5000.0, ended=5010.0, revision=300))
    mia = companion(broker.db, GUARD)
    broker.update_alarm_rules([category_rule("person", "not_important")])           # the rule changed after the row
    job = surveillance_job(broker, mia, 12)
    job.step()
    assert job.prompts == [] and job.outcome == {"result": "not important", "message_id": None}


def test_the_surveillance_prompt_defaults_to_silent_for_normal_and_names_no_scores(broker):
    pull(broker, event_of("p1", broker.cam, "person", started=5000.0, ended=5010.0, revision=300))
    mia = companion(broker.db, GUARD)
    job = surveillance_job(broker, mia, 12, reply=prompts.TASK_SILENT)
    job.step()
    prompt = job.prompts[0]
    assert "IMPORTANCE" not in prompt and "CATEGORY: normal" in prompt
    assert "normal: routine. SILENT is the default" in prompt
    assert "critical: something serious" in prompt and "important: " in prompt
    assert "never write a message just to say that an event is routine" in prompt
    assert "reply with exactly SILENT and nothing else" in prompt
    assert "never mention or quote CATEGORY" in prompt


# ---------------------------------------------------------------- #316 the alarm rules' times in the users' timezone

def window_around(moment, minutes=60):
    """(time_start, time_end) as HH:MM, the hour around moment's time of day"""
    start = (moment.hour * 60 + moment.minute - minutes // 2) % 1440
    end = (start + minutes) % 1440
    return f"{start // 60:02d}:{start % 60:02d}", f"{end // 60:02d}:{end % 60:02d}"


def test_the_hub_checks_the_alarm_rules_times_in_the_surveillance_users_timezone(broker, monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    monkeypatch.setenv("TZ", "UTC")                                        # the hub container runs in UTC
    time.tzset()
    try:
        sent = alerts(monkeypatch)
        broker.db.set_device_timezone(broker.guard, "Pacific/Auckland")
        assert str(broker.db.surveillance_timezone()) == "Pacific/Auckland"
        now = time.time()
        nz, utc_now = datetime.fromtimestamp(now, ZoneInfo("Pacific/Auckland")), datetime.fromtimestamp(now, ZoneInfo("UTC"))
        start, end = window_around(nz)          # around now in NZ, 12-14 h away from now in UTC: not around it there
        assert not (window_around(utc_now) == (start, end))
        broker.update_alarm_rules([{**category_rule("person", "critical"), "time_start": start, "time_end": end},
                                   category_rule("person", "normal"), category_rule("motion", "not_important")])
        broker.update_settings(broker.cam, audio_enabled=False)
        mia = companion(broker.db, GUARD)
        pull(broker, event_of("p1", broker.cam, "person", started=now - 20, ended=now - 10))
        event = broker.db.get_camera_event(broker.list_events(0, 10 ** 10)[-1]["id"])
        assert broker.db.camera_event_category(event) == "critical"        # in UTC the window would not match: normal
        assert [m[1]["camera_alert"]["category"] for m in sent] == ["critical"]
        assert len(rows(broker.db, mia)) == 1
        job = surveillance_job(broker, mia, 12)
        assert "CATEGORY: critical" in job.event_text(event)
        start, end = window_around(utc_now)     # around now in UTC, not in NZ: the UTC window does not count
        broker.update_alarm_rules([{**category_rule("person", "critical"), "time_start": start, "time_end": end},
                                   category_rule("person", "normal")])
        pull(broker, event_of("p2", broker.cam, "person", started=now - 20, ended=now - 10, revision=2))
        event = broker.db.get_camera_event(broker.list_events(0, 10 ** 10)[-1]["id"])
        assert broker.db.camera_event_category(event) == "normal"
    finally:
        monkeypatch.undo()
        time.tzset()


def test_the_surveillance_timezone_prefers_the_managers_and_falls_back_to_the_default(broker, monkeypatch):
    db = broker.db
    monkeypatch.setattr("app.utils.clock.DEFAULT_TIMEZONE", "UTC")
    assert str(db.surveillance_timezone()) == "UTC"                       # nobody has a timezone
    db.set_device_timezone(db.get_user_id(WATCHER), "Europe/Berlin")       # no surveillance tool: does not count
    assert str(db.surveillance_timezone()) == "UTC"
    db.set_device_timezone(broker.guard, "Pacific/Auckland")
    assert str(db.surveillance_timezone()) == "Pacific/Auckland"
    db.set_user_timezone(broker.guard, "Pacific/Chatham")                 # the chosen one before the device's
    assert str(db.surveillance_timezone()) == "Pacific/Chatham"


# ---------------------------------------------------------------- critical events and the companion's quiet hours

def test_a_critical_event_gets_through_the_quiet_hours_normal_and_important_do_not(broker):
    mia = companion(broker.db, GUARD)
    broker.update_alarm_rules([category_rule("person", "normal"), category_rule("animal", "important")])
    pull(broker, event_of("p1", broker.cam, "person", started=5000.0, ended=5010.0, revision=300))
    normal = surveillance_job(broker, mia, 23)
    normal.step()
    assert normal.prompts == [] and normal.outcome == {"result": "quiet hours", "message_id": None}
    pull(broker, event_of("a1", broker.cam, "animal", started=5000.0, ended=5010.0, revision=301))
    important = surveillance_job(broker, mia, 23)
    important.step()
    assert important.prompts == [] and important.outcome == {"result": "quiet hours", "message_id": None}
    pull(broker, event_of("f1", broker.cam, "fire", started=5000.0, ended=5010.0, revision=302))    # unmatched: critical
    critical = surveillance_job(broker, mia, 23)
    critical.step()
    assert len(critical.prompts) == 1 and "CATEGORY: critical" in critical.prompts[0]
    assert critical.outcome["message_id"] is not None


def test_a_not_important_event_stays_untold_in_the_quiet_hours(broker):
    mia = companion(broker.db, GUARD)
    broker.update_alarm_rules([category_rule("person", "normal")])
    pull(broker, event_of("p1", broker.cam, "person", started=5000.0, ended=5010.0, revision=300))
    broker.update_alarm_rules([category_rule("person", "not_important")])
    job = surveillance_job(broker, mia, 23)
    job.step()
    assert job.prompts == [] and job.outcome == {"result": "not important", "message_id": None}
