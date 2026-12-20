"""#273 the groups of the known people: the db (groups, a person's group, the additive columns), what an event keeps as
its faces' groups ask (images > text > none, a forgotten event stays forgotten, changes count for the next events
only), how much an event matters (importance 0.0 - 1.0), the companions hearing of the events (calendar rows,
SurveillanceJob) and the routes"""
import json
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from test_camera_access import client, make_db, hub, GUARD, WATCHER, NOBODY      # noqa: F401  (app.main with its stubs first)
from test_camera_events import EventsNode, node_event, JPEG_A, JPEG_B, ANN_FACE, STRANGER, clip_frames
from app.utils.db import SCHEMA_VERSION
from app.utils.camera_broker import CameraBroker, UNKNOWN_IMPORTANCE
from app.utils.image_store import ImageStore
from app.companion.surveillance_job import SurveillanceJob
from app.companion import prompts

BOB_FACE = [0.0, 0.0, 1.0] + [0.0] * 125


@pytest.fixture
def broker(tmp_path):
    db = make_db(tmp_path / "chat.db")
    (tmp_path / "images").mkdir()
    node = EventsNode()
    broker = CameraBroker(db, node, ImageStore(db, node, str(tmp_path / "images")))
    broker.node, broker.db, broker.images = node, db, tmp_path / "images"
    broker.guard = db.get_user_id(GUARD)
    broker.cam = db.save_cameras(broker.guard, [{"uid": "host:10.0.0.5", "host": "10.0.0.5"}])[0]
    broker.woken = []
    broker.set_wake(lambda: broker.woken.append(1))
    return broker


def pull(broker, *events):
    broker.node.events = list(events)
    return broker.pull()


def know(broker, embedding, name, group_id=None, uid=None):
    """a person the detection knows, named on an event of their own"""
    uid = uid or f"name-{name}"
    pull(broker, node_event(uid, broker.cam, "face", faces=[embedding], revision=len(broker.node.asked) + 100))
    event = next(e for e in broker.db.get_camera_events(0, 10 ** 10) if e["faces"] and not e["faces"][0]["name"])
    return broker.add_face(broker.guard, name, event["faces"][0]["id"], group_id)["id"]


def images(broker):
    return sorted(p.name for p in broker.images.iterdir())


# ---------------------------------------------------------------- db
def test_groups_are_made_changed_and_deleted_and_their_people_stay(broker):
    db = broker.db
    family = broker.create_group("family", "none")
    assert family["log_mode"] == "none" and family["importance"] == 0.1 and family["color"] == "#66BB6A" and family["people"] == 0
    friends = broker.create_group("friends", "text", "#42A5F5", 0.3)
    assert (friends["importance"], friends["color"]) == (0.3, "#42A5F5") and broker.create_group("family") is None
    assert [g["name"] for g in broker.list_groups()] == ["family", "friends"] and broker.group("friends")["id"] == friends["id"]
    ann = know(broker, ANN_FACE, "Ann", family["id"])
    assert [(f["name"], f["group_id"], f["group"]) for f in db.get_camera_faces()] == [("Ann", family["id"], "family")]
    assert broker.update_group(family["id"], name="kin", log_mode="text", color="#AB47BC", importance=0.2)["people"] == 1
    assert broker.update_group(family["id"], name="friends") is None and broker.update_group(999, name="x") is None
    assert broker.update_face(ann, group_id=friends["id"]) and db.get_camera_faces()[0]["group"] == "friends"     # moved
    assert broker.update_face(ann, name="Annie") and db.get_camera_faces()[0]["name"] == "Annie"
    assert not broker.update_face(ann, group_id=999) and not broker.update_face(999, name="x")
    assert broker.update_face(ann, group_id=0) and db.get_camera_faces()[0]["group_id"] is None                  # no group
    broker.update_face(ann, group_id=friends["id"])
    assert broker.delete_group(friends["id"]) and not broker.delete_group(friends["id"])
    assert db.get_camera_faces()[0]["group_id"] is None and db.get_camera_faces()[0]["name"] == "Annie"


def test_naming_a_known_person_again_with_a_group_moves_them(broker):
    friends = broker.create_group("friends", "text")
    know(broker, ANN_FACE, "Ann")
    assert broker.db.get_camera_faces()[0]["group_id"] is None
    pull(broker, node_event("again", broker.cam, "face", started=2000.0, faces=[STRANGER], revision=500))
    event = broker.db.get_camera_events(1500, 3000)[0]
    broker.add_face(broker.guard, "Ann", event["faces"][0]["id"], friends["id"])
    assert [(f["name"], f["group"], f["samples"]) for f in broker.db.get_camera_faces()] == [("Ann", "friends", 2)]


def test_an_older_db_gets_the_event_columns_added(tmp_path):
    path = tmp_path / "chat.db"
    db = make_db(path)
    with db.get_connection() as conn:
        for column in ("suppressed", "notified"):
            conn.execute(f"ALTER TABLE camera_events DROP COLUMN {column}")
    db = type(db)(str(path))
    with db.get_connection() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        columns = {r["name"] for r in conn.execute("PRAGMA table_info(camera_events)")}
        assert {"suppressed", "notified"} <= columns
        assert "group_id" in {r["name"] for r in conn.execute("PRAGMA table_info(camera_faces)")}


# ---------------------------------------------------------------- what an event keeps
def test_events_without_faces_and_with_unknown_or_ungrouped_ones_keep_everything(broker):
    broker.node.clips["m"] = clip_frames((995.0, JPEG_B))
    pull(broker, {**node_event("m", broker.cam, ended=1000.0, revision=1), "clip": 1, "clip_complete": True})
    know(broker, ANN_FACE, "Ann")                                       # known, no group
    pull(broker, node_event("ann", broker.cam, "face", started=3000.0, faces=[ANN_FACE], image=JPEG_B, revision=300))
    events = {e["faces"][0]["name"] if e["faces"] else "": e for e in broker.list_events(0, 10 ** 10)}
    assert events[""]["has_image"] and events[""]["frames"] == 1 and broker.node.clip_asks == ["m"]
    assert all(e["has_image"] for e in broker.list_events(0, 10 ** 10))


def test_a_text_group_keeps_what_was_seen_without_pictures(broker):
    friends = broker.create_group("friends", "text")
    know(broker, ANN_FACE, "Ann", friends["id"])
    before = images(broker)
    broker.node.clips["ann"] = clip_frames((2995.0, JPEG_B))
    pull(broker, {**node_event("ann", broker.cam, "face", started=3000.0, ended=3010.0, faces=[ANN_FACE], image=JPEG_B,
                              revision=300), "clip": 1, "clip_complete": True})
    event = broker.list_events(2500, 4000)[0]
    assert event["message"] == "Ann detected" and not event["has_image"] and event["frames"] == 0
    assert broker.node.clip_asks == [] and images(broker) == before       # no snapshot, no clip fetched


def test_a_none_group_forgets_the_event_for_good(broker):
    family = broker.create_group("family", "none")
    know(broker, ANN_FACE, "Ann", family["id"])
    before = images(broker)
    pull(broker, node_event("ann", broker.cam, "motion", started=3000.0, image=JPEG_B, revision=300))
    assert broker.list_events(2500, 4000)[0]["has_image"]                  # movement: everything, until Ann is known
    pull(broker, node_event("ann", broker.cam, "face", started=3000.0, faces=[ANN_FACE], image=JPEG_B, revision=301))
    assert broker.list_events(2500, 4000) == [] and images(broker) == before
    with broker.db.get_connection() as conn:
        row = conn.execute("SELECT * FROM camera_events WHERE uid = 'ann'").fetchone()
        assert row["suppressed"] == 1 and row["message"] == "" and row["image_key"] == ""
        assert conn.execute("SELECT COUNT(*) FROM camera_event_faces WHERE event_id = ?", (row["id"],)).fetchone()[0] == 0
    broker.node.boot = "boot-2"                                            # the node's re-send: still forgotten
    broker.node.clips["ann"] = clip_frames((2995.0, JPEG_A))
    assert pull(broker, {**node_event("ann", broker.cam, "face", started=3000.0, faces=[ANN_FACE], image=JPEG_B, revision=1),
                         "clip": 1, "clip_complete": True}) == 0
    assert broker.list_events(2500, 4000) == [] and broker.node.clip_asks == [] and images(broker) == before


def test_the_most_detailed_group_of_an_events_faces_wins(broker):
    family, friends = broker.create_group("family", "none"), broker.create_group("friends", "text")
    know(broker, ANN_FACE, "Ann", family["id"])
    know(broker, BOB_FACE, "Bob", friends["id"])
    pull(broker, node_event("stranger", broker.cam, "face", started=3000.0, faces=[ANN_FACE, STRANGER], image=JPEG_B, revision=300),
         node_event("bob", broker.cam, "face", started=5000.0, faces=[ANN_FACE, BOB_FACE], image=JPEG_B, revision=301))
    stranger, bob = broker.list_events(2500, 4000)[0], broker.list_events(4500, 6000)[0]
    assert stranger["has_image"] and sorted(f["name"] for f in stranger["faces"]) == ["", "Ann"]   # family next to a stranger
    assert not bob["has_image"] and bob["message"] == "Ann and Bob detected"                     # none and text: text


def test_a_changed_group_counts_for_the_next_events_only(broker):
    friends = broker.create_group("friends", "images")
    know(broker, ANN_FACE, "Ann", friends["id"])
    pull(broker, node_event("first", broker.cam, "face", started=3000.0, ended=3010.0, faces=[ANN_FACE], image=JPEG_B, revision=300))
    broker.update_group(friends["id"], log_mode="none")
    assert broker.list_events(2500, 4000)[0]["has_image"]                  # the past stays
    pull(broker, node_event("next", broker.cam, "face", started=5000.0, faces=[ANN_FACE], image=JPEG_A, revision=301))
    assert broker.list_events(4500, 6000) == []


# ---------------------------------------------------------------- importance
def face(group_id=None, importance=None, name=""):
    return {"name": name, "group_id": group_id, "importance": importance}


def test_importance_goes_by_kind_without_faces_and_by_the_most_important_face():
    assert CameraBroker.importance({"kind": "motion", "faces": []}) == 0.1
    assert CameraBroker.importance({"kind": "person", "faces": []}) == 0.5
    assert CameraBroker.importance({"kind": "face", "faces": [face()]}) == UNKNOWN_IMPORTANCE
    assert CameraBroker.importance({"kind": "face", "faces": [face(name="Ann")]}) == UNKNOWN_IMPORTANCE     # no group
    assert CameraBroker.importance({"kind": "face", "faces": [face(1, 0.1)]}) == 0.1
    assert CameraBroker.importance({"kind": "face", "faces": [face(1, 0.1), face(2, 0.4)]}) == 0.4
    assert CameraBroker.importance({"kind": "face", "faces": [face(1, 0.1), face()]}) == UNKNOWN_IMPORTANCE
    assert CameraBroker.log_mode({"faces": [{"log_mode": "none"}, {"log_mode": None}]}) == "images"
    assert CameraBroker.log_mode({"faces": [{"log_mode": "none"}, {"log_mode": "text"}]}) == "text"
    assert CameraBroker.log_mode({"faces": []}) == "images"


def test_listed_events_say_their_importance_and_their_faces_groups(broker):
    family = broker.create_group("family", "text")
    know(broker, ANN_FACE, "Ann", family["id"])
    pull(broker, node_event("m", broker.cam, started=3000.0, revision=300),
         node_event("ann", broker.cam, "face", started=5000.0, faces=[ANN_FACE], revision=301))
    motion, ann = broker.list_events(2500, 4000)[0], broker.list_events(4500, 6000)[0]
    assert motion["importance"] == 0.1 and ann["importance"] == 0.4
    assert {k: ann["faces"][0][k] for k in ("group_id", "group", "log_mode", "color")} == \
        {"group_id": family["id"], "group": "family", "log_mode": "text", "color": "#66BB6A"}


# ---------------------------------------------------------------- the companions hear of the events
def companion(db, user, surveillance="on", name="Mia"):
    user_id = db.get_user_id(user)
    contact_id = db.create_contact(user_id, name)
    db.set_contact_companion(user_id, contact_id, True)
    with db.get_connection() as conn:
        conn.execute("UPDATE contacts SET profile = json_set(COALESCE(profile, '{}'), '$.companion_settings', json(?)) WHERE id = ?",
                     (json.dumps({"surveillance_events": surveillance, "quiet_from": "22:00", "quiet_until": "08:00"}), contact_id))
        conn.commit()
    return contact_id


def rows(db, contact_id):
    with db.get_connection() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM companion_calendar WHERE contact_id = ? AND kind = 'surveillance' ORDER BY id",
                                              (contact_id,))]


def test_companions_hear_of_an_ended_event_once_and_once_more_when_its_faces_got_known(broker):
    broker.update_settings(broker.cam, audio_enabled=False)   # #301 without sound the companions hear at once, as before
    db = broker.db
    mia = companion(db, GUARD)
    off = companion(db, GUARD, "off", "Off")
    watcher = companion(db, WATCHER, name="Wat")                           # no surveillance tool: hears nothing
    now = time.time()
    pull(broker, node_event("u1", broker.cam, "face", started=now - 30, faces=[STRANGER], revision=1))
    assert rows(db, mia) == []                                             # still going on
    pull(broker, node_event("u1", broker.cam, "face", started=now - 30, ended=now - 5, faces=[STRANGER], revision=2))
    event = broker.list_events(now - 60, now)[0]
    assert [r["note"] for r in rows(db, mia)] == [f"{event['id']}: face detected"] and broker.woken == [1]
    assert rows(db, off) == [] and rows(db, watcher) == []
    pull(broker, {**node_event("u1", broker.cam, "face", started=now - 30, ended=now - 5, faces=[STRANGER], revision=3), "clip": 0})
    broker.node.boot = "boot-2"
    pull(broker, node_event("u1", broker.cam, "face", started=now - 30, ended=now - 5, faces=[STRANGER], revision=1))
    assert len(rows(db, mia)) == 1                                         # revisions and re-sends: no second row
    event = broker.list_events(now - 60, now)[0]                           # its faces as stored last
    broker.add_face(broker.guard, "Eve", event["faces"][0]["id"])
    assert [r["note"] for r in rows(db, mia)] == [f"{event['id']}: face detected", f"{event['id']}: Eve detected"]
    pull(broker, node_event("old", broker.cam, started=now - 7200, ended=now - 7100, revision=4))
    assert len(rows(db, mia)) == 2                                         # ended too long ago
    with db.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM companion_calendar WHERE kind = 'planning'").fetchone()[0] == 0
    assert {c["id"] for c in db.unseeded_companions()} >= {mia}            # its camera events don't seed its day


def test_a_forgotten_event_is_no_news_for_the_companions(broker):
    mia = companion(broker.db, GUARD)
    family = broker.create_group("family", "none")
    know(broker, ANN_FACE, "Ann", family["id"])
    now = time.time()
    pull(broker, node_event("ann", broker.cam, "face", started=now - 30, ended=now - 5, faces=[ANN_FACE], revision=300))
    assert rows(broker.db, mia) == []


class Registry:
    def __init__(self):
        self.attached = []

    def attach_held(self, db, user_id, conversation_id, message_id, attachments, push=True):
        self.attached.append((message_id, attachments))


def surveillance_job(broker, contact_id, hour, reply="Ann is at the door.", photos="allowed"):
    db = broker.db
    with db.get_connection() as conn:
        conn.execute("UPDATE contacts SET profile = json_set(profile, '$.companion_settings.photos', ?) WHERE id = ?", (photos, contact_id))
        conn.commit()
    event = broker.list_events(0, 10 ** 10)[-1]
    row = {"id": 1, "user_id": broker.guard, "contact_id": contact_id, "kind": "surveillance", "note": f"{event['id']}: x",
           "recurrence": "", "alarm": 0, "conversation_id": None}
    tz = ZoneInfo("UTC")
    job = SurveillanceJob(row, db, None, Registry(), tz, datetime(2026, 12, 12, hour, 0, tzinfo=tz))
    job.prompts = []
    job.persona_messages = lambda contact, conversation, user_name, task: job.prompts.append(task) or [{"role": "user", "content": task}]
    job.chat = lambda messages, temperature: reply
    return job


def test_the_companion_gets_who_their_group_and_the_importance_and_decides_itself(broker):
    friends = broker.create_group("friends", "images", importance=0.6)
    know(broker, ANN_FACE, "Ann", friends["id"])
    pull(broker, node_event("ann", broker.cam, "face", started=5000.0, ended=5010.0, faces=[ANN_FACE, STRANGER], image=JPEG_B, revision=300))
    mia = companion(broker.db, GUARD)
    job = surveillance_job(broker, mia, 12)
    job.step()
    assert "CAMERA: 10.0.0.5" in job.prompts[0] and "PEOPLE: Ann (group: friends), an unknown person" in job.prompts[0]
    assert "CATEGORY: important" in job.prompts[0] and "IMPORTANCE" not in job.prompts[0] and "SEEN: face" in job.prompts[0]
    message_id = job.outcome["message_id"]
    assert message_id and job.tool_registry.attached == [(message_id, [{"tool": "take_photo", "name": broker.db.get_camera_event(
        broker.list_events(0, 10 ** 10)[-1]["id"])["image_key"]}])]
    conversation = broker.db.get_conversations(broker.guard, mia)[0]["id"]
    assert broker.db.get_messages_by_conversation(conversation, 10)[-1]["content"] == "Ann is at the door."


def test_the_companion_may_stay_silent_keeps_its_quiet_hours_and_photos_setting(broker):
    pull(broker, node_event("m", broker.cam, "person", started=5000.0, ended=5010.0, image=JPEG_B, revision=300))
    mia = companion(broker.db, GUARD)
    quiet = surveillance_job(broker, mia, 23)
    quiet.step()
    assert quiet.prompts == [] and quiet.outcome == {"result": "quiet hours", "message_id": None}
    silent = surveillance_job(broker, mia, 12, reply=prompts.TASK_SILENT)
    silent.step()
    assert "CATEGORY: normal" in silent.prompts[0] and "IMPORTANCE" not in silent.prompts[0] and silent.outcome["message_id"] is None
    no_photo = surveillance_job(broker, mia, 12, photos="never")
    no_photo.step()
    assert no_photo.outcome["message_id"] and no_photo.tool_registry.attached == []


def test_an_attached_snapshot_outlives_the_pruned_event(broker):
    pull(broker, node_event("m", broker.cam, started=100.0, ended=110.0, revision=1))
    key = broker.db.get_camera_event(broker.list_events(0, 200)[0]["id"])["image_key"]
    conversation = broker.db.create_conversation(broker.guard, companion(broker.db, GUARD))
    broker.db.add_attachment(broker.db.add_message(conversation, "assistant", "look", "Mia"), key, f"images/{key}", "image/png", 1)
    assert broker.prune(now=110.0 + 30 * 86400) == 0 and images(broker) == [key]
    assert broker.db.release_images([key]) == []        # nor does a deleted conversation take it from an event


# ---------------------------------------------------------------- routes
def test_the_group_routes(client):
    client.user["name"] = GUARD
    made = client.post("/cameras/face-groups", json={"name": "family", "log_mode": "none", "color": "#AB47BC"})
    assert made.status_code == 200 and made.json()["group"]["importance"] == 0.1
    group_id = made.json()["group"]["id"]
    assert client.post("/cameras/face-groups", json={"name": "family"}).status_code == 409
    assert client.post("/cameras/face-groups", json={"name": "x", "color": "red"}).status_code == 422
    assert client.post("/cameras/face-groups", json={"name": "x", "importance": 1.5}).status_code == 422
    assert client.patch(f"/cameras/face-groups/{group_id}", json={"log_mode": "text"}).json()["group"]["log_mode"] == "text"
    assert [g["name"] for g in client.get("/cameras/face-groups").json()["groups"]] == ["family"]
    guard = client.db.get_user_id(GUARD)
    camera_id = client.db.save_cameras(guard, [{"uid": "host:10.0.0.5", "host": "10.0.0.5"}])[0]
    event_id, _ = client.db.save_camera_event(camera_id, guard, node_event("u1", camera_id, started=time.time() - 60), "", "", "", [
        {"box": [0, 0, 1, 1], "score": 0.9, "embedding": b"\0" * 512, "face_id": None}])
    event_face = client.db.get_camera_event(event_id)["faces"][0]["id"]
    named = client.post("/cameras/faces", json={"name": "Ann", "event_face_id": event_face, "group_name": "friends", "log_mode": "text"})
    assert named.status_code == 200 and client.get("/cameras/faces").json()["faces"][0]["group"] == "friends"
    face_id = named.json()["face"]["id"]
    assert client.get("/cameras/face-groups").json()["groups"][1]["importance"] == 0.4
    assert client.patch(f"/cameras/faces/{face_id}", json={"group_id": group_id}).status_code == 200
    assert client.get("/cameras/faces").json()["faces"][0]["group"] == "family"
    assert client.patch(f"/cameras/faces/{face_id}", json={"group_id": 999}).status_code == 404
    assert client.patch(f"/cameras/faces/{face_id}", json={"name": " "}).status_code == 400
    assert client.post("/cameras/faces", json={"name": "Ann", "event_face_id": event_face, "group_id": 999}).status_code == 404
    calls = [lambda: client.get("/cameras/face-groups"), lambda: client.post("/cameras/face-groups", json={"name": "y"}),
             lambda: client.patch(f"/cameras/face-groups/{group_id}", json={"name": "z"}),
             lambda: client.delete(f"/cameras/face-groups/{group_id}"), lambda: client.patch(f"/cameras/faces/{face_id}", json={"name": "B"})]
    for user in (NOBODY, WATCHER):
        client.user["name"] = user
        assert [c().status_code for c in calls] == [403] * len(calls)
    client.user["name"] = GUARD
    assert client.delete(f"/cameras/face-groups/{group_id}").status_code == 200
    assert client.delete(f"/cameras/face-groups/{group_id}").status_code == 404
    assert client.get("/cameras/faces").json()["faces"][0]["group_id"] is None



########### #301 the companions wait for the clip's transcript
import base64
import threading
import time

from test_camera_events import clip_wav, FakeStt      # noqa: E402



def guarded_camera(db):
    guard = db.create_user(GUARD, "x", surveillance_allowed=True, surveillance_manage_allowed=True)
    return db.save_cameras(guard, [{"uid": "host:10.0.0.5", "host": "10.0.0.5"}])[0]


def ended_event(broker, cam, uid="w1", kind="person", clip=True):
    now = time.time()
    if clip:
        broker.node.clips[uid] = clip_frames((now - 35, JPEG_B))
    broker.revision = getattr(broker, "revision", 1) + 1
    broker.node.events = [{**node_event(uid, cam, kind, started=now - 30, ended=now - 5, revision=broker.revision),
                           "clip": 1 if clip else 0, "clip_complete": clip}]
    broker.pull()
    return broker.list_events(0, 10 ** 10)[-1]


def test_companions_wait_for_the_transcript_and_hear_it_then(broker):
    db = broker.db
    cam = guarded_camera(db)
    mia = companion(db, GUARD)
    broker.node.stt_available = True
    broker._transcriber._thread = threading.current_thread()   # no thread: the test transcribes itself
    now = time.time()
    broker.node.clips["w2"] = clip_frames((now - 35, JPEG_B))
    broker.node.audio["w2"] = {"at": now - 35, "wav": base64.b64encode(clip_wav()).decode()}
    broker.node.events = [{**node_event("w2", cam, "person", started=now - 30, ended=now - 5, revision=1),
                           "clip": 1, "clip_complete": True}]
    broker.pull()
    event = broker.list_events(0, 10 ** 10)[-1]
    assert event["audio_at"] is not None and rows(db, mia) == []           # the companions wait
    stt = FakeStt(text="come here please")
    broker._transcriber._infrastructure = stt
    broker._transcriber.transcribe_next()
    assert [r["note"] for r in rows(db, mia)] == [f"{event['id']}: person detected"]
    assert broker.list_events(0, 10 ** 10)[-1]["transcript"] == "come here please"
    job = surveillance_job(broker, mia, 12)
    text = job.event_text(db.get_camera_event(event["id"]))
    assert "SAID: come here please" in text.splitlines()


def test_companions_are_told_at_once_without_sound_or_speech_to_text(broker):
    db = broker.db
    cam = guarded_camera(db)
    mia = companion(db, GUARD)
    broker.node.stt_available = True
    broker._transcriber._thread = threading.current_thread()   # no thread: the test transcribes itself
    ended_event(broker, cam, "mute")                                    # the clip has no sound
    assert len(rows(db, mia)) == 1
    broker.node.stt_available = False
    ended_event(broker, cam, "nostt", clip=False)                       # no speech to text node
    assert len(rows(db, mia)) == 2
    broker.node.stt_available = True
    broker._transcriber._thread = threading.current_thread()   # no thread: the test transcribes itself
    db.update_camera_settings(cam, audio_enabled=False)
    ended_event(broker, cam, "off", clip=False)                         # the camera's sound is off
    assert len(rows(db, mia)) == 3


def test_a_transcript_that_never_comes_holds_the_companions_five_minutes_at_most(broker):
    db = broker.db
    cam = guarded_camera(db)
    mia = companion(db, GUARD)
    broker.node.stt_available = True
    broker._transcriber._thread = threading.current_thread()   # no thread: the test transcribes itself
    event = ended_event(broker, cam, "lost", clip=False)                # its clip never comes
    assert rows(db, mia) == []
    assert broker.tell_waiting() == 0 and rows(db, mia) == []
    assert broker.tell_waiting(now=time.time() + 301) == 1
    assert [r["note"] for r in rows(db, mia)] == [f"{event['id']}: person detected"]
    assert broker.tell_waiting(now=time.time() + 400) == 0 and len(rows(db, mia)) == 1


def test_a_failed_transcription_tells_the_companions_anyway(broker):
    db = broker.db
    cam = guarded_camera(db)
    mia = companion(db, GUARD)
    broker.node.stt_available = True
    broker._transcriber._thread = threading.current_thread()   # no thread: the test transcribes itself
    now = time.time()
    broker.node.clips["f"] = clip_frames((now - 35, JPEG_B))
    broker.node.audio["f"] = {"at": now - 35, "wav": base64.b64encode(clip_wav()).decode()}
    broker.node.events = [{**node_event("f", cam, "person", started=now - 30, ended=now - 5, revision=1),
                           "clip": 1, "clip_complete": True}]
    broker.pull()
    assert rows(db, mia) == []

    class Broken(FakeStt):
        def stt(self, *args, **kwargs):
            raise RuntimeError("stt down")
    broker._transcriber._infrastructure = Broken()
    broker._transcriber.transcribe_next()
    assert len(rows(db, mia)) == 1
