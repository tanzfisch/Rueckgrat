"""#273 a camera's feed interruption (the node's event kind feed_interrupted): the camera's settings (additive columns, the
route, what the node's relay gets), the event (no snapshot while the stream is gone, switched off: forgotten), it becoming
a camera_down event after the camera's grace time (going on or ended) and the companions hearing of that once"""
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from test_camera_access import client, make_db, hub, GUARD, WATCHER, NOBODY      # noqa: F401  (app.main with its stubs first)
from test_camera_events import node_event, JPEG_A
from test_camera_face_groups import broker, pull, companion, rows, surveillance_job      # noqa: F401  (fixtures)
from app.utils.db import ChatDB, SCHEMA_VERSION
from app.utils.camera_broker import CameraBroker

DEFAULTS = {"feed_interrupted_enabled": True, "feed_interrupted_grace_seconds": 300, "feed_interrupted_black_threshold": 8,
                        # #273 the detection's settings: every visual detector on, the sound on (and its categories)
            "log_mode": "images", "motion_enabled": True, "person_enabled": True, "face_enabled": True, "animal_enabled": True,
            "fire_enabled": True, "audio_enabled": True, "glass_break_enabled": True, "alarm_enabled": True,
            "barking_enabled": True, "baby_cry_enabled": True, "smoke_threshold": 60, "recording_fps": 5, "detection_ms": 1000, "ignore_zones": [],
            "flip_upside_down": False}


def feed_event(uid, cam, started, ended=None, detail="stream lost", image=None, revision=1):
    return {**node_event(uid, cam, "feed_interrupted", started=started, ended=ended, image=image, revision=revision),
            "boxes": [], "detail": detail}


def listed(broker, now):
    return broker.list_events(now - 86400, now + 1)


# ---------------------------------------------------------------- the settings
def test_an_older_db_gets_the_camera_settings_columns_added_with_their_defaults(tmp_path):
    path = tmp_path / "chat.db"
    db = make_db(path)
    camera = db.save_cameras(db.get_user_id(GUARD), [{"uid": "host:10.0.0.5", "host": "10.0.0.5"}])[0]
    with db.get_connection() as conn:
        for column in DEFAULTS:
            conn.execute(f"ALTER TABLE cameras DROP COLUMN {column}")
    db = ChatDB(str(path))
    with db.get_connection() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 14
        assert set(DEFAULTS) <= {r["name"] for r in conn.execute("PRAGMA table_info(cameras)")}
    assert db.get_camera(camera)["settings"] == DEFAULTS
    ChatDB(str(path))                           # and once more: nothing to add


def test_settings_are_changed_one_by_one_and_the_relay_hears_of_them(broker):
    assert broker.db.get_camera(broker.cam)["settings"] == DEFAULTS
    broker.db.set_camera_streams(broker.cam, [{"kind": "main", "url": "rtsp://a/1"}], "ok")
    camera = broker.update_settings(broker.cam, feed_interrupted_grace_seconds=60, feed_interrupted_enabled=False)
    assert camera["settings"] == {**DEFAULTS, "feed_interrupted_grace_seconds": 60, "feed_interrupted_enabled": False}
    camera = broker.update_settings(broker.cam, feed_interrupted_black_threshold=0, feed_interrupted_initial_importance=0.5)
    assert camera["settings"] == {**DEFAULTS, "feed_interrupted_grace_seconds": 60, "feed_interrupted_enabled": False,
                                  "feed_interrupted_black_threshold": 0}          # there is no importance setting any more
    assert broker.db.relay_cameras()[0]["feed"] == {"enabled": False, "black_threshold": 0}
    assert broker.update_settings(999, feed_interrupted_enabled=True) is None
    assert broker.update_settings(broker.cam, nonsense=3)["settings"] == camera["settings"]       # only what the camera has


def test_the_settings_route_is_for_the_surveillance_users_and_validates(client):
    client.user["name"] = GUARD
    camera = next(c["id"] for c in client.scan().json()["cameras"] if c["streams"])        # the relay has cameras with streams only
    assert [c["settings"] for c in client.get("/cameras").json()["cameras"]] == [DEFAULTS] * 2
    done = client.patch(f"/cameras/{camera}/settings", json={"feed_interrupted_grace_seconds": 120, "feed_interrupted_enabled": False,
                                                           "feed_interrupted_black_threshold": 20})
    assert done.status_code == 200
    assert done.json()["camera"]["settings"] == {**DEFAULTS, "feed_interrupted_grace_seconds": 120, "feed_interrupted_enabled": False,
                                                 "feed_interrupted_black_threshold": 20}
    assert client.infrastructure.relayed[f"cam{camera}"]["feed"] == {"enabled": False, "black_threshold": 20}       # on to the node
    assert client.patch(f"/cameras/{camera}/settings", json={}).status_code == 200
    client.patch(f"/cameras/{camera}/settings", json={"feed_interrupted_escalated_importance": 0.5})
    assert "feed_interrupted_escalated_importance" not in client.get("/cameras").json()["cameras"][0]["settings"]
    assert client.patch("/cameras/999/settings", json={"feed_interrupted_enabled": True}).status_code == 404
    for bad in ({"feed_interrupted_black_threshold": 51}, {"feed_interrupted_grace_seconds": -1}):
        assert client.patch(f"/cameras/{camera}/settings", json=bad).status_code == 422
    changed = [c for c in client.get("/cameras").json()["cameras"] if c["id"] == camera][0]
    assert changed["settings"]["feed_interrupted_grace_seconds"] == 120
    for user in (NOBODY, WATCHER):               # watching the cameras is not enough
        client.user["name"] = user
        assert client.patch(f"/cameras/{camera}/settings", json={"feed_interrupted_enabled": True}).status_code == 403


# ---------------------------------------------------------------- the event and its importance
def test_a_lost_stream_is_an_event_without_a_snapshot_that_says_what_is_wrong(broker):
    now = time.time()
    assert pull(broker, feed_event("f1", broker.cam, now - 30)) == 1
    event = listed(broker, now)[0]
    assert event["kind"] == "feed_interrupted" and event["message"] == "feed interrupted: stream lost"
    assert not event["has_image"] and broker.event_image(event["id"]) is None and event["ended_at"] is None
    pull(broker, feed_event("f1", broker.cam, now - 30, detail="black screen", image=JPEG_A, revision=2))
    event = listed(broker, now)[0]
    assert event["message"] == "feed interrupted: black screen" and event["has_image"] and len(listed(broker, now)) == 1
    pull(broker, feed_event("f1", broker.cam, now - 30, ended=now - 5, detail="black screen", image=JPEG_A, revision=3))
    assert listed(broker, now)[0]["ended_at"] == now - 5


def test_an_interruption_is_feed_interrupted_until_the_grace_time_and_camera_down_after_it(broker):
    now = time.time()
    broker.update_settings(broker.cam, feed_interrupted_grace_seconds=300)
    pull(broker, feed_event("going", broker.cam, now - 299), feed_event("longer", broker.cam, now - 301, revision=2),
         feed_event("short", broker.cam, now - 200, ended=now - 100, revision=3),
         feed_event("long", broker.cam, now - 1000, ended=now - 600, revision=4))
    events = {round(e["started_at"] - now): e for e in listed(broker, now)}
    assert {start: (e["kind"], e["importance"]) for start, e in events.items()} == \
        {-299: ("feed_interrupted", 0.2), -301: ("camera_down", 0.9), -200: ("feed_interrupted", 0.2), -1000: ("camera_down", 0.9)}
    assert events[-301]["message"] == "camera down: stream lost" and events[-299]["message"] == "feed interrupted: stream lost"
    assert events[-299]["ended_at"] is None
    assert broker.check_feeds(now + 2) == 1                           # it goes on: then it is camera_down
    going = [e for e in listed(broker, now + 2) if round(e["started_at"] - now) == -299][0]
    assert going["kind"] == "camera_down" and going["importance"] == 0.9


def test_the_importance_goes_by_the_kind_alone():
    assert CameraBroker.importance({"kind": "feed_interrupted", "started_at": 0.0, "ended_at": 100.0}) == 0.2
    assert CameraBroker.importance({"kind": "camera_down", "started_at": 0.0, "ended_at": 400.0}) == 0.9


def test_a_camera_down_event_stays_one_when_the_node_sends_it_again(broker):
    now = time.time()
    pull(broker, feed_event("down", broker.cam, now - 1000, ended=now - 600))
    assert listed(broker, now)[0]["kind"] == "camera_down"
    pull(broker, feed_event("down", broker.cam, now - 1000, ended=now - 600, detail="black screen", image=JPEG_A, revision=2))
    event = listed(broker, now)[0]
    assert event["kind"] == "camera_down" and event["message"] == "camera down: black screen" and len(listed(broker, now)) == 1


def test_a_camera_with_the_feed_switched_off_has_no_such_events(broker):
    now = time.time()
    pull(broker, feed_event("early", broker.cam, now - 1000, image=JPEG_A))
    assert len(listed(broker, now)) == 1
    mia = companion(broker.db, GUARD)
    broker.update_settings(broker.cam, feed_interrupted_enabled=False)
    pull(broker, feed_event("early", broker.cam, now - 1000, ended=now - 10, image=JPEG_A, revision=2))      # the node ends it
    pull(broker, feed_event("later", broker.cam, now - 600, revision=3))
    assert listed(broker, now) == [] and rows(broker.db, mia) == [] and broker.check_feeds(now) == 0
    assert broker.images.exists() and sorted(p.name for p in broker.images.iterdir()) == []       # no snapshot kept either
    pull(broker, node_event("m", broker.cam, "motion", started=now - 5, ended=now - 3, revision=4))        # other events: as before
    assert [e["kind"] for e in listed(broker, now)] == ["motion"]
    broker.update_settings(broker.cam, feed_interrupted_enabled=True)
    pull(broker, feed_event("again", broker.cam, now - 20, revision=5))
    assert sorted(e["kind"] for e in listed(broker, now)) == ["feed_interrupted", "motion"]


# ---------------------------------------------------------------- the companions
def test_an_interruption_that_goes_on_past_the_grace_time_is_told_once_although_the_camera_never_comes_back(broker):
    mia = companion(broker.db, GUARD)
    off = companion(broker.db, GUARD, "off", "Off")
    now = time.time()
    pull(broker, feed_event("dead", broker.cam, now - 100))
    event_id = listed(broker, now)[0]["id"]
    assert rows(broker.db, mia) == [] and broker.check_feeds(now) == 0                 # 100 s of 300: nothing to tell yet
    assert broker.check_feeds(now + 199) == 0
    assert broker.check_feeds(now + 200) == 1
    assert listed(broker, now + 200)[0]["kind"] == "camera_down"
    assert [r["note"] for r in rows(broker.db, mia)] == [f"{event_id}: camera down: stream lost"] and rows(broker.db, off) == []
    assert broker.woken == [1]
    assert broker.check_feeds(now + 400) == 0 and broker.check_feeds(now + 4000) == 0            # no second row
    pull(broker, feed_event("dead", broker.cam, now - 100, detail="black screen", image=JPEG_A, revision=2))
    pull(broker, feed_event("dead", broker.cam, now - 100, ended=now + 500, detail="black screen", image=JPEG_A, revision=3))
    assert len(rows(broker.db, mia)) == 1 and broker.woken == [1]                                # nor when it ends
    assert (listed(broker, now + 600)[0]["kind"], listed(broker, now + 600)[0]["importance"]) == ("camera_down", 0.9)


def test_a_grace_time_that_is_over_when_the_event_arrives_tells_at_once_and_a_short_one_never(broker):
    mia = companion(broker.db, GUARD)
    now = time.time()
    pull(broker, feed_event("blip", broker.cam, now - 200, ended=now - 100))                  # 100 s: no news
    pull(broker, feed_event("long", broker.cam, now - 1000, ended=now - 600, revision=2))     # 400 s, ended
    pull(broker, feed_event("old", broker.cam, now - 20000, ended=now - 10000, revision=3))   # ended long ago
    assert [r["note"].split(":", 1)[1] for r in rows(broker.db, mia)] == [" camera down: stream lost"]
    assert {round(e["started_at"] - now): e["kind"] for e in listed(broker, now)} == \
        {-200: "feed_interrupted", -1000: "camera_down", -20000: "camera_down"}
    assert len(rows(broker.db, mia)) == 1
    broker.update_settings(broker.cam, feed_interrupted_grace_seconds=30)
    pull(broker, feed_event("blip", broker.cam, now - 200, ended=now - 100, revision=4))      # re-sent: 100 s is more than 30 now
    assert len(rows(broker.db, mia)) == 2
    assert broker.check_feeds(now + 10 ** 6) == 0


def test_the_companion_hears_that_the_camera_is_down_for_how_long_and_its_category(broker):
    mia = companion(broker.db, GUARD)
    now = time.time()
    pull(broker, feed_event("dead", broker.cam, now - 720))
    job = surveillance_job(broker, mia, 12)
    job.step()
    prompt = job.prompts[0]
    assert "SEEN: camera_down (camera down: stream lost)" in prompt and "CATEGORY: important" in prompt
    assert "IMPORTANCE" not in prompt
    assert "INTERRUPTED FOR: 12 min and still going on" in prompt and "PEOPLE" not in prompt
    assert job.outcome["message_id"] and job.tool_registry.attached == []                    # no snapshot to send
