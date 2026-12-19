"""#273 the camera detection's next stages at the hub: a camera's detection settings (log mode, detectors, sound, ignore
zones: the db, the route, what the node's relay gets), what an event of the new kinds says (animals, people at once,
fire and smoke, sounds), how much it matters and when the companions hear of it, and deleting an event"""
import time

import pytest

from test_camera_access import client, make_db, hub, GUARD, WATCHER, NOBODY      # noqa: F401  (app.main with its stubs first)
from test_camera_events import node_event, JPEG_A, JPEG_B
from test_camera_face_groups import broker, pull, companion, rows, surveillance_job, know, images      # noqa: F401  (fixtures)
from test_camera_feed import DEFAULTS
from app.utils.camera_broker import CameraBroker, KIND_IMPORTANCE

ZONE = {"name": "Fireplace", "box": [0.1, 0.2, 0.4, 0.6], "scope": "fire", "mask_snapshot": False}
DOG = {"kind": "animal", "label": "dog", "box": [0.6, 0.6, 0.8, 0.9], "score": 0.8}
PERSON = {"kind": "person", "label": "person", "box": [0.1, 0.1, 0.3, 0.6], "score": 0.9}


def event_of(uid, cam, kind, started=None, ended=None, boxes=(), person_count=0, detail="", image=JPEG_A, revision=1):
    started = time.time() - 30 if started is None else started
    return {**node_event(uid, cam, kind, started=started, ended=ended, image=image, revision=revision),
            "boxes": [dict(b) for b in boxes], "person_count": person_count, "detail": detail}


# ---------------------------------------------------------------- the settings
def test_detection_settings_are_kept_and_the_relay_gets_them_as_the_nodes(broker):
    broker.db.set_camera_streams(broker.cam, [{"kind": "main", "url": "rtsp://a/1"}], "ok")
    camera = broker.update_settings(broker.cam, log_mode="text", fire_enabled=False, audio_enabled=True,
                                    barking_enabled=False, ignore_zones=[ZONE])
    assert camera["settings"] == {**DEFAULTS, "log_mode": "text", "fire_enabled": False, "audio_enabled": True,
                                  "barking_enabled": False, "ignore_zones": [ZONE]}
    detection = CameraBroker.detection(broker.db.relay_cameras()[0]["settings"])
    assert detection["detectors"] == {"motion": True, "person": True, "face": True, "animal": True, "fire": False}
    assert detection["audio"] == {"enabled": True, "glass_break": True, "alarm": True, "barking": False, "baby_cry": True}
    assert detection["zones"] == [ZONE]


def test_the_settings_route_takes_the_detection_settings_and_validates_the_zones(client):
    client.user["name"] = GUARD
    camera = next(c["id"] for c in client.scan().json()["cameras"] if c["streams"])
    done = client.patch(f"/cameras/{camera}/settings", json={"person_enabled": False, "log_mode": "none",
                                                           "ignore_zones": [ZONE, {"box": [0, 0, 0.5, 0.5], "mask_snapshot": True}]})
    assert done.status_code == 200
    settings = done.json()["camera"]["settings"]
    assert settings["person_enabled"] is False and settings["log_mode"] == "none"
    assert settings["ignore_zones"][1] == {"name": "", "box": [0, 0, 0.5, 0.5], "scope": "all", "mask_snapshot": True}
    relayed = client.infrastructure.relayed[f"cam{camera}"]["detection"]
    assert relayed["detectors"]["person"] is False and relayed["zones"][0]["scope"] == "fire"        # on to the node
    for bad in ({"ignore_zones": [{"box": [0, 0, 1.5, 1]}]}, {"ignore_zones": [{"box": [0, 0, 1]}]},
                {"ignore_zones": [{"box": [0, 0, 1, 1], "scope": "toaster"}]}, {"log_mode": "video"}):
        assert client.patch(f"/cameras/{camera}/settings", json=bad).status_code == 422
    assert client.patch(f"/cameras/{camera}/settings", json={"ignore_zones": []}).json()["camera"]["settings"]["ignore_zones"] == []


def test_a_movement_alone_is_no_event_on_a_camera_with_motion_off(broker):
    broker.update_settings(broker.cam, motion_enabled=False)
    assert pull(broker, event_of("m1", broker.cam, "motion")) == 0
    assert pull(broker, event_of("m1", broker.cam, "person", boxes=[PERSON], person_count=1, revision=2)) == 1
    assert [e["kind"] for e in broker.list_events(0, 10 ** 10)] == ["person"]


def test_the_cameras_log_mode_caps_what_its_events_keep(broker):
    broker.update_settings(broker.cam, log_mode="text")
    pull(broker, event_of("t1", broker.cam, "fire", ended=time.time(), boxes=[{"kind": "fire", "label": "fire", "box": [0, 0, 1, 1]}]))
    event = broker.list_events(0, 10 ** 10)[0]
    assert event["message"] == "fire detected" and not event["has_image"] and images(broker) == []
    broker.update_settings(broker.cam, log_mode="none")
    pull(broker, event_of("t2", broker.cam, "motion", ended=time.time(), revision=2))
    assert [e["kind"] for e in broker.list_events(0, 10 ** 10)] == ["fire"]          # silent: forgotten


# ---------------------------------------------------------------- what the new kinds say, how much they matter
@pytest.mark.parametrize("kind, names, detail, boxes, count, expected", [
    ("animal", [], "", [DOG, {**DOG, "label": "cat"}], 0, "dog and cat detected"),
    ("animal", [], "", [], 0, "animal detected"),
    ("person", [], "", [PERSON] * 3, 3, "3 people detected"),
    ("person", [], "", [PERSON, DOG], 1, "person detected with dog"),
    ("face", ["Martin"], "", [PERSON] * 3, 3, "Martin and 2 others detected"),
    ("face", ["Ann", "Martin"], "", [PERSON] * 2, 2, "Ann and Martin detected"),
    ("fire", [], "", [{"kind": "fire", "label": "fire"}, {"kind": "fire", "label": "smoke"}], 0, "fire and smoke detected"),
    ("fire", [], "", [{"kind": "fire", "label": "smoke"}], 0, "smoke detected"),
    ("glass_break", [], "shatter", [], 0, "breaking glass heard (shatter)"),
    ("baby_cry", [], "", [], 0, "baby crying heard"),
    ("motion", [], "", [], 0, "movement detected"),
])
def test_messages_of_the_new_kinds(kind, names, detail, boxes, count, expected):
    assert CameraBroker.message(kind, names, detail, boxes, count) == expected


def test_fire_breaking_glass_and_alarms_matter_most_several_people_more_than_one():
    assert CameraBroker.importance({"kind": "fire", "faces": []}) == KIND_IMPORTANCE["fire"] >= 0.9
    assert CameraBroker.importance({"kind": "glass_break", "faces": []}) >= 0.9
    assert CameraBroker.importance({"kind": "alarm", "faces": []}) >= 0.9
    assert 0.6 < CameraBroker.importance({"kind": "baby_cry", "faces": []}) < 0.9
    assert CameraBroker.importance({"kind": "animal", "faces": []}) < CameraBroker.importance({"kind": "person", "faces": []})
    assert CameraBroker.importance({"kind": "person", "faces": [], "person_count": 3}) > \
        CameraBroker.importance({"kind": "person", "faces": [], "person_count": 1})


def test_people_at_once_are_stored_and_said(broker):
    pull(broker, event_of("p1", broker.cam, "person", ended=time.time(), boxes=[PERSON] * 3, person_count=3))
    pull(broker, event_of("p1", broker.cam, "person", ended=time.time(), boxes=[PERSON], person_count=1, revision=2))
    event = broker.list_events(0, 10 ** 10)[0]
    assert event["person_count"] == 3 and event["importance"] >= 0.6       # the most at once stays


def test_the_companions_hear_of_a_fire_at_once_while_it_goes_on(broker):
    broker.update_settings(broker.cam, audio_enabled=False)   # #301 without sound the companions hear at once, as before
    mia = companion(broker.db, GUARD)
    pull(broker, event_of("f1", broker.cam, "fire", boxes=[{"kind": "fire", "label": "fire", "box": [0, 0, 1, 1]}]))
    assert len(rows(broker.db, mia)) == 1 and rows(broker.db, mia)[0]["note"].endswith("fire detected")
    pull(broker, event_of("f1", broker.cam, "fire", ended=time.time(), revision=2))
    assert len(rows(broker.db, mia)) == 1                                # its end is no news again
    pull(broker, event_of("b1", broker.cam, "barking", detail="bark", revision=3))
    assert len(rows(broker.db, mia)) == 1                                # barking: once it ended
    pull(broker, event_of("b1", broker.cam, "barking", ended=time.time(), detail="bark", revision=4))
    assert len(rows(broker.db, mia)) == 1                                # #316 barking is not important by the default rules


def test_the_companion_reads_what_happened_where_in_one_line(broker):
    broker.update(broker.cam, label="Driveway")
    mia = companion(broker.db, GUARD)
    pull(broker, event_of("p2", broker.cam, "person", ended=time.time(), boxes=[PERSON, PERSON, PERSON, DOG], person_count=3))
    job = surveillance_job(broker, mia, 12)
    text = job.event_text(broker.db.get_camera_event(broker.list_events(0, 10 ** 10)[-1]["id"]))
    assert "SUMMARY: 3 people detected with dog on Driveway" in text
    assert "PEOPLE AT ONCE: 3" in text and "ANIMALS: dog" in text


def test_a_sound_is_heard_not_seen(broker):
    broker.update(broker.cam, label="Living room")
    mia = companion(broker.db, GUARD)
    pull(broker, event_of("g1", broker.cam, "glass_break", detail="shatter"))
    job = surveillance_job(broker, mia, 12)
    text = job.event_text(broker.db.get_camera_event(broker.list_events(0, 10 ** 10)[-1]["id"]))
    assert "SUMMARY: Breaking glass heard (shatter) on Living room" in text and "HEARD: glass_break" in text


# ---------------------------------------------------------------- deleting an event
def test_a_deleted_event_goes_with_its_pictures_and_never_comes_back(broker):
    broker.node.clips = {"d1": [{"at": 1000.0, "image": __import__("base64").b64encode(JPEG_B).decode()}]}
    pull(broker, {**event_of("d1", broker.cam, "person", started=1000.0, ended=1001.0, boxes=[PERSON], person_count=1),
                  "clip": 1, "clip_complete": True})
    event = broker.list_events(0, 10 ** 10)[0]
    assert event["has_image"] and event["frames"] == 1 and len(images(broker)) == 2
    assert broker.delete_event(event["id"])
    assert broker.list_events(0, 10 ** 10) == [] and images(broker) == [] and broker.event_frames(event["id"]) == []
    assert not broker.delete_event(event["id"]) and not broker.delete_event(999)
    broker.node.boot = "boot-2"                                         # a node restart sends it again
    pull(broker, event_of("d1", broker.cam, "person", started=1000.0, ended=1001.0, revision=1))
    assert broker.list_events(0, 10 ** 10) == []


def test_deleting_keeps_a_picture_another_event_still_shows(broker):
    pull(broker, event_of("s1", broker.cam, "motion", ended=time.time()), event_of("s2", broker.cam, "motion", ended=time.time(), revision=2))
    first, second = broker.list_events(0, 10 ** 10)
    assert broker.delete_event(first["id"]) and len(images(broker)) == 1      # the same JPEG: the same key
    assert broker.event_image(second["id"]) == JPEG_A


def test_the_delete_route_is_for_the_surveillance_users(client):
    guard = client.db.get_user_id(GUARD)
    camera_id = client.db.save_cameras(guard, [{"uid": "host:10.0.0.5", "host": "10.0.0.5"}])[0]
    event_id, _ = client.db.save_camera_event(camera_id, guard, node_event("u1", camera_id, started=time.time() - 60), "", "", "", [])
    for user in (NOBODY, WATCHER):
        client.user["name"] = user
        assert client.delete(f"/cameras/events/{event_id}").status_code == 403
    client.user["name"] = GUARD
    assert client.delete(f"/cameras/events/{event_id}").status_code == 200
    assert client.get("/cameras/events").json()["events"] == []
    assert client.delete(f"/cameras/events/{event_id}").status_code == 404


# ---------------------------------------------------------------- the smoke threshold
def test_the_smoke_threshold_is_kept_and_the_relay_gets_it(broker):
    broker.db.set_camera_streams(broker.cam, [{"kind": "main", "url": "rtsp://a/1"}], "ok")
    assert broker.db.get_camera(broker.cam)["settings"]["smoke_threshold"] == 60          # on by default
    assert CameraBroker.detection(broker.db.relay_cameras()[0]["settings"])["smoke_threshold"] == 60
    camera = broker.update_settings(broker.cam, smoke_threshold=75)
    assert camera["settings"] == {**DEFAULTS, "smoke_threshold": 75}
    assert CameraBroker.detection(broker.db.relay_cameras()[0]["settings"])["smoke_threshold"] == 75


def test_the_settings_route_takes_the_smoke_threshold_as_a_percentage(client):
    client.user["name"] = GUARD
    camera = next(c["id"] for c in client.scan().json()["cameras"] if c["streams"])
    done = client.patch(f"/cameras/{camera}/settings", json={"smoke_threshold": 80})
    assert done.status_code == 200 and done.json()["camera"]["settings"]["smoke_threshold"] == 80
    assert client.infrastructure.relayed[f"cam{camera}"]["detection"]["smoke_threshold"] == 80
    for bad in (101, -1, "much"):
        assert client.patch(f"/cameras/{camera}/settings", json={"smoke_threshold": bad}).status_code == 422
    assert client.patch(f"/cameras/{camera}/settings", json={"log_mode": "text"}).json()["camera"]["settings"]["smoke_threshold"] == 80


def test_the_recording_fps_and_detection_interval_are_kept_and_the_relay_gets_them(broker):
    """#302 per camera: clips keep 5 frames a second and people and fire are looked for every second by default"""
    broker.db.set_camera_streams(broker.cam, [{"kind": "main", "url": "rtsp://a/1"}], "ok")
    settings = broker.db.get_camera(broker.cam)["settings"]
    assert settings["recording_fps"] == 5 and settings["detection_ms"] == 1000
    detection = CameraBroker.detection(broker.db.relay_cameras()[0]["settings"])
    assert detection["recording_fps"] == 5 and detection["detection_ms"] == 1000
    camera = broker.update_settings(broker.cam, recording_fps=10, detection_ms=2500)
    assert camera["settings"] == {**DEFAULTS, "recording_fps": 10, "detection_ms": 2500}
    detection = CameraBroker.detection(broker.db.relay_cameras()[0]["settings"])
    assert detection["recording_fps"] == 10 and detection["detection_ms"] == 2500
