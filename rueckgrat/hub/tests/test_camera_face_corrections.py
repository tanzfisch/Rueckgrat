"""#308 a face of an event named wrong can be named anew (another known person, a new one) or be nobody known again:
the features it gave the person before go from them, the event says its faces' names now. the db (event_face_id on the
features, namings from before #308), the broker and the routes"""
import time
from array import array


from app.utils.db import ChatDB
from test_camera_access import client, make_db, hub, GUARD, WATCHER, NOBODY      # noqa: F401  (app.main with its stubs first)
from test_camera_events import node_event, ANN_FACE, STRANGER
from test_camera_face_groups import broker, pull, know      # noqa: F401

BOB_FACE = [0.0, 0.0, 1.0] + [0.0] * 125


def samples(db):
    """{person's name: [(event_face_id, embedding floats)]} of the features the known people were named by"""
    with db.get_connection() as conn:
        rows = conn.execute("""SELECT f.name, e.event_face_id, e.embedding FROM camera_face_embeddings e
                              JOIN camera_faces f ON f.id = e.face_id ORDER BY e.id""").fetchall()
    out = {}
    for row in rows:
        out.setdefault(row["name"], []).append((row["event_face_id"], list(array("f", row["embedding"]))[:3]))
    return out


def face_ids(db, event_id):
    with db.get_connection() as conn:
        return [r["face_id"] for r in conn.execute("SELECT face_id FROM camera_event_faces WHERE event_id = ? ORDER BY id", (event_id,))]


def stored(broker, uid):
    return next(e for e in broker.db.get_camera_events(0, 10 ** 10) if _uid(broker.db, e["id"]) == uid)


def _uid(db, event_id):
    with db.get_connection() as conn:
        return conn.execute("SELECT uid FROM camera_events WHERE id = ?", (event_id,)).fetchone()[0]


def wrong_event(broker, uid="wrong", embedding=STRANGER, started=5000.0):
    """an event whose face was named Ann (wrong)"""
    pull(broker, node_event(uid, broker.cam, "face", started=started, ended=started + 10, faces=[embedding], revision=len(broker.node.asked) + 200))
    event = stored(broker, uid)
    broker.add_face(broker.guard, "Ann", event["faces"][0]["id"])
    return stored(broker, uid)


def test_the_features_know_the_event_face_they_came_from_and_an_old_db_gets_the_column(broker):
    ann = know(broker, ANN_FACE, "Ann")
    tagged = samples(broker.db)["Ann"]
    assert len(tagged) == 1 and tagged[0][0] is not None
    db = broker.db
    with db.get_connection() as conn:
        conn.execute("ALTER TABLE camera_face_embeddings DROP COLUMN event_face_id")
        conn.commit()
    ChatDB(db.db_path)                               # opened again: the additive columns
    with db.get_connection() as conn:
        assert "event_face_id" in {r["name"] for r in conn.execute("PRAGMA table_info(camera_face_embeddings)")}
    assert samples(db) == {"Ann": [(None, [1.0, 0.0, 0.0])]} and ann


def test_a_face_named_wrong_is_named_anew_as_another_known_person(broker):
    db = broker.db
    ann = know(broker, ANN_FACE, "Ann")
    bob = know(broker, BOB_FACE, "Bob")
    event = wrong_event(broker)
    event_face = event["faces"][0]["id"]
    assert event["message"] == "Ann detected" and samples(db)["Ann"][1] == (event_face, [0.0, 1.0, 0.0])
    named = broker.add_face(broker.guard, "Bob", event_face)
    assert named["id"] == bob and named["event_id"] == event["id"]
    assert face_ids(db, event["id"]) == [bob]
    after = db.get_camera_event(event["id"])
    assert after["faces"][0]["name"] == "Bob" and after["message"] == "Bob detected" and after["label"] == "Bob"
    assert samples(db) == {"Ann": [(samples(db)["Ann"][0][0], [1.0, 0.0, 0.0])],
                           "Bob": [(samples(db)["Bob"][0][0], [0.0, 0.0, 1.0]), (event_face, [0.0, 1.0, 0.0])]}
    assert ann


def test_a_face_named_wrong_is_named_anew_as_a_new_person_with_a_group(broker):
    db = broker.db
    know(broker, ANN_FACE, "Ann")
    friends = broker.create_group("friends", "text")
    event = wrong_event(broker)
    event_face = event["faces"][0]["id"]
    named = broker.add_face(broker.guard, "Cy", event_face, friends["id"])
    people = {f["name"]: f for f in db.get_camera_faces()}
    assert named["name"] == "Cy" and people["Cy"]["group"] == "friends" and people["Ann"]["samples"] == 1
    assert db.get_camera_event(event["id"])["message"] == "Cy detected"
    assert samples(db)["Cy"] == [(event_face, [0.0, 1.0, 0.0])]


def test_naming_a_face_again_as_the_same_person_keeps_one_sample(broker):
    db = broker.db
    know(broker, ANN_FACE, "Ann")
    event = wrong_event(broker)
    broker.add_face(broker.guard, "Ann", event["faces"][0]["id"])
    assert [f["samples"] for f in db.get_camera_faces()] == [2]


def test_a_face_named_wrong_is_nobody_known_again(broker):
    db = broker.db
    know(broker, ANN_FACE, "Ann")
    event = wrong_event(broker)
    event_face = event["faces"][0]["id"]
    assert broker.clear_face(event_face)
    assert face_ids(db, event["id"]) == [None]
    after = db.get_camera_event(event["id"])
    assert after["faces"][0]["name"] == "" and after["message"] == "face detected" and after["label"] == ""
    assert samples(db) == {"Ann": [(samples(db)["Ann"][0][0], [1.0, 0.0, 0.0])]}
    assert [f["name"] for f in db.get_camera_faces()] == ["Ann"]          # the person stays, only this face is unknown
    assert not broker.clear_face(99999)


def test_a_naming_from_before_308_is_found_by_its_features(broker):
    db = broker.db
    know(broker, ANN_FACE, "Ann")
    bob = know(broker, BOB_FACE, "Bob")
    event = wrong_event(broker)
    with db.get_connection() as conn:                # named before #308: the features don't know their event face
        conn.execute("UPDATE camera_face_embeddings SET event_face_id = NULL")
        conn.commit()
    event_face = event["faces"][0]["id"]
    broker.add_face(broker.guard, "Bob", event_face)
    assert samples(db) == {"Ann": [(None, [1.0, 0.0, 0.0])], "Bob": [(None, [0.0, 0.0, 1.0]), (event_face, [0.0, 1.0, 0.0])]}
    broker.add_face(broker.guard, "Ann", event_face)
    assert samples(db)["Bob"] == [(None, [0.0, 0.0, 1.0])] and len(samples(db)["Ann"]) == 2
    assert broker.clear_face(event_face)             # cleared: a naming from before #308 goes by its features
    assert samples(db)["Ann"] == [(None, [1.0, 0.0, 0.0])] and bob


def test_one_of_two_faces_corrected_leaves_the_other_and_the_message_names_both(broker):
    db = broker.db
    know(broker, ANN_FACE, "Ann")
    know(broker, BOB_FACE, "Bob")
    pull(broker, node_event("two", broker.cam, "face", started=7000.0, ended=7010.0, faces=[STRANGER, BOB_FACE], revision=len(broker.node.asked) + 200))
    event = stored(broker, "two")
    stranger = next(f for f in event["faces"] if f["name"] != "Bob")["id"]
    broker.add_face(broker.guard, "Ann", stranger)
    assert db.get_camera_event(event["id"])["message"] == "Ann and Bob detected"
    broker.add_face(broker.guard, "Cy", stranger)
    assert db.get_camera_event(event["id"])["message"] == "Bob and Cy detected"
    assert broker.clear_face(stranger)
    assert db.get_camera_event(event["id"])["message"] == "Bob detected"


def test_a_corrected_face_is_not_matched_as_the_wrong_person_again(broker):
    know(broker, ANN_FACE, "Ann")
    event = wrong_event(broker)
    broker.add_face(broker.guard, "Bob", event["faces"][0]["id"])
    pull(broker, node_event("later", broker.cam, "face", started=9000.0, ended=9010.0, faces=[STRANGER], revision=len(broker.node.asked) + 200))
    assert stored(broker, "later")["faces"][0]["name"] == "Bob"


# ---------------------------------------------------------------- routes
def test_the_correction_routes(client):
    client.user["name"] = GUARD
    guard = client.db.get_user_id(GUARD)
    camera_id = client.db.save_cameras(guard, [{"uid": "host:10.0.0.5", "host": "10.0.0.5"}])[0]
    event_id, _ = client.db.save_camera_event(camera_id, guard, node_event("u1", camera_id, "face", started=time.time() - 60),
                                              "", "face detected", "", [
        {"box": [0, 0, 1, 1], "score": 0.9, "embedding": b"\0" * 512, "face_id": None}])
    event_face = client.db.get_camera_event(event_id)["faces"][0]["id"]
    assert client.post("/cameras/faces", json={"name": "Ann", "event_face_id": event_face}).status_code == 200
    assert client.post("/cameras/faces", json={"name": "Bob", "event_face_id": event_face}).json()["face"]["name"] == "Bob"
    assert client.db.get_camera_event(event_id)["message"] == "Bob detected"
    assert samples(client.db) == {"Bob": [(event_face, [0.0, 0.0, 0.0])]}      # Ann's bad sample went
    assert client.delete(f"/cameras/event-faces/{event_face}").status_code == 200
    event = client.db.get_camera_event(event_id)
    assert event["faces"][0]["name"] == "" and event["message"] == "face detected"
    assert client.delete("/cameras/event-faces/99999").status_code == 404
    for user in (NOBODY, WATCHER):
        client.user["name"] = user
        assert client.delete(f"/cameras/event-faces/{event_face}").status_code == 403
