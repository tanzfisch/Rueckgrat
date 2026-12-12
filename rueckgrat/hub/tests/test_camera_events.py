"""#273 the camera detection's events at the hub: the db (events, known faces), the CameraBroker fetching them from a
fake camera relay node into the db and the image store"""
import base64

import pytest

from app.utils.db import ChatDB
from app.utils.camera_broker import CameraBroker
from app.utils.image_store import ImageStore
from test_cameras import FakeResponse

JPEG_A = b"\xff\xd8\xff\xe0" + b"a" * 32 + b"\xff\xd9"
JPEG_B = b"\xff\xd8\xff\xe0" + b"b" * 32 + b"\xff\xd9"
ANN_FACE = [1.0] + [0.0] * 127
STRANGER = [0.0, 1.0] + [0.0] * 126


@pytest.fixture
def db(tmp_path):
    db = ChatDB(str(tmp_path / "chat.db"))
    db.create_user("ann", "x")
    db.create_user("bob", "x")
    return db


def camera(db, user, host="10.0.0.5"):
    user_id = db.get_user_id(user)
    camera_id = db.save_cameras(user_id, [{"uid": f"host:{host}", "host": host, "found_by": ["port_probe"]}])[0]
    return user_id, camera_id


def node_event(uid, camera_id, kind="motion", started=1000.0, ended=None, image=JPEG_A, faces=(), revision=1):
    return {"uid": uid, "camera": f"cam{camera_id}", "kind": kind, "started_at": started, "ended_at": ended,
            "revision": revision, "boxes": [{"kind": kind, "box": [0.1, 0.1, 0.5, 0.5]}],
            "faces": [{"box": [0.2, 0.2, 0.3, 0.3], "score": 0.9, "embedding": list(f)} for f in faces],
            "image": base64.b64encode(image).decode() if image else ""}


class EventsNode:
    """the camera relay node's GET /cameras/events: a boot and the events changed after since"""

    def __init__(self):
        self.boot, self.events, self.asked = "boot-1", [], []
        self.clips, self.clip_asks = {}, []     # GET /cameras/events/{uid}/clip

    def available(self, name):
        return True

    def cameras(self, method, route, timeout=30, **kwargs):
        if route.endswith("/clip"):
            uid = route.split("/")[3]
            self.clip_asks.append(uid)
            return FakeResponse(200, {"frames": self.clips[uid]}) if uid in self.clips else FakeResponse(404)
        since = int(route.partition("since=")[2] or 0)
        self.asked.append(since)
        events = [e for e in self.events if e["revision"] > since]
        return FakeResponse(200, {"boot": self.boot, "revision": max([e["revision"] for e in self.events] or [0]),
                                  "events": events, "detection": True})


@pytest.fixture
def broker(db, tmp_path):
    node = EventsNode()
    broker = CameraBroker(db, node, ImageStore(db, node, str(tmp_path / "images")))
    (tmp_path / "images").mkdir()
    broker.node = node
    return broker


# ---------------------------------------------------------------- db
def test_events_are_upserted_by_uid_and_listed_by_range(db):
    ann, cam = camera(db, "ann")
    first, _ = db.save_camera_event(cam, ann, node_event("u1", cam), "", "movement detected", "a.jpg", [])
    again, old = db.save_camera_event(cam, ann, node_event("u1", cam, "person", ended=1010.0), "", "person detected", "b.jpg", [])
    assert again == first and old == "a.jpg"
    db.save_camera_event(cam, ann, node_event("u2", cam, started=5000.0), "", "movement detected", "", [])
    listed = db.get_camera_events(900, 1005)
    assert [e["id"] for e in listed] == [first] and listed[0]["kind"] == "person" and listed[0]["has_image"]
    assert listed[0]["ended_at"] == 1010.0 and listed[0]["boxes"][0]["box"] == [0.1, 0.1, 0.5, 0.5]
    assert len(db.get_camera_events(0, 10000)) == 2 and db.get_camera_events(1011, 4999) == []
    assert "image_key" not in listed[0] and db.get_camera_event(first)["image_key"] == "b.jpg"


def test_an_open_event_counts_from_its_start(db):
    ann, cam = camera(db, "ann")
    db.save_camera_event(cam, ann, node_event("u1", cam, started=1000.0), "", "movement detected", "", [])
    assert len(db.get_camera_events(999, 1001)) == 1 and db.get_camera_events(1001, 2000) == []


def test_events_are_shared_by_the_users_and_filtered_by_camera(db):
    ann, a = camera(db, "ann")
    ann, b = camera(db, "ann", "10.0.0.6")
    bob, c = camera(db, "bob", "10.0.0.7")
    ea, _ = db.save_camera_event(a, ann, node_event("ua", a), "", "", "", [])
    db.save_camera_event(b, ann, node_event("ub", b), "", "", "", [])
    eb, _ = db.save_camera_event(c, bob, node_event("uc", c), "", "", "", [])
    assert [e["camera_id"] for e in db.get_camera_events(0, 2000, camera_id=a)] == [a]
    assert len(db.get_camera_events(0, 2000)) == 3 and db.get_camera_event(eb)["camera_id"] == c      # bob's camera too
    assert db.camera_user(c) == bob and db.camera_user(999) is None
    db.delete_camera(a)
    assert db.get_camera_event(ea) is None     # the camera's events go with it


def test_prune_deletes_old_events_and_names_the_unused_images(db):
    ann, cam = camera(db, "ann")
    db.save_camera_event(cam, ann, node_event("old", cam, started=100.0, ended=110.0), "", "", "shared.jpg", [])
    db.save_camera_event(cam, ann, node_event("old2", cam, started=120.0, ended=130.0), "", "", "gone.jpg", [])
    db.save_camera_event(cam, ann, node_event("new", cam, started=1000.0), "", "", "shared.jpg", [])
    assert db.prune_camera_events(500.0) == ["gone.jpg"]
    assert [e["started_at"] for e in db.get_camera_events(0, 2000)] == [1000.0]


# ---------------------------------------------------------------- broker
def test_pull_stores_the_events_with_their_snapshots(broker, db, tmp_path):
    ann, cam = camera(db, "ann")
    broker.node.events = [node_event("u1", cam, revision=1)]
    assert broker.pull() == 1
    event = broker.list_events(0, 2000)[0]
    assert event["message"] == "movement detected" and broker.event_image(event["id"]) == JPEG_A
    # the event goes on: a person, another snapshot. the first one is not needed any more
    broker.node.events = [node_event("u1", cam, "person", ended=1012.0, image=JPEG_B, revision=2)]
    assert broker.pull() == 1 and broker.node.asked[-1] == 1
    event = broker.list_events(0, 2000)[0]
    assert event["kind"] == "person" and event["message"] == "person detected" and broker.event_image(event["id"]) == JPEG_B
    assert [p.name for p in (tmp_path / "images").iterdir()] == [db.get_camera_event(event["id"])["image_key"]]


def test_a_restarted_node_is_asked_for_everything(broker, db):
    ann, cam = camera(db, "ann")
    broker.node.events = [node_event("u1", cam, revision=5)]
    broker.pull()
    broker.node.boot, broker.node.events = "boot-2", [node_event("u2", cam, started=1100.0, revision=1)]
    assert broker.pull() == 1 and broker.node.asked[-2:] == [5, 0]
    assert len(broker.list_events(0, 2000)) == 2


def test_an_event_of_an_unknown_camera_is_dropped(broker, db):
    broker.node.events = [node_event("u1", 999)]
    assert broker.pull() == 0


def test_a_named_face_names_the_persons_next_events(broker, db):
    ann, cam = camera(db, "ann")
    broker.node.events = [node_event("u1", cam, "face", faces=[ANN_FACE], revision=1)]
    broker.pull()
    event = broker.list_events(0, 2000)[0]
    assert event["message"] == "face detected" and event["faces"][0]["name"] == ""
    assert broker.add_face(ann, "Ann", 99999) is None
    face = broker.add_face(db.get_user_id("bob"), "Ann", event["faces"][0]["id"])      # bob names it, ann sees the person too
    assert face["name"] == "Ann" and broker.list_events(0, 2000)[0]["message"] == "Ann detected"
    assert [(f["name"], f["samples"]) for f in broker.list_faces()] == [("Ann", 1)]
    # the next events: Ann's face again (a little different) and a stranger next to her
    near = [0.95, 0.05] + [0.0] * 126
    broker.node.events = [node_event("u2", cam, "face", started=2000.0, faces=[near, STRANGER], revision=2)]
    broker.pull()
    latest = broker.list_events(1500, 3000)[0]
    assert latest["label"] == "Ann" and latest["message"] == "Ann detected"
    assert sorted(f["name"] for f in latest["faces"]) == ["", "Ann"]
    assert broker.delete_face(face["id"]) and broker.list_faces() == [] and not broker.delete_face(face["id"])
    assert broker.list_events(1500, 3000)[0]["faces"][0]["name"] == ""


def test_prune_removes_the_snapshots(broker, db, tmp_path):
    ann, cam = camera(db, "ann")
    broker.node.events = [node_event("u1", cam, started=100.0, ended=110.0, revision=1)]
    broker.pull()
    assert len(list((tmp_path / "images").iterdir())) == 1
    assert broker.prune(now=110.0 + 30 * 86400) == 1 and list((tmp_path / "images").iterdir()) == []


def test_messages_name_the_known_people():
    assert CameraBroker.message("person", []) == "person detected"
    assert CameraBroker.message("face", ["Ann"]) == "Ann detected"
    assert CameraBroker.message("face", ["Ann", "Bob", "Cy"]) == "Ann, Bob and Cy detected"
    assert CameraBroker.camera_id("cam12") == 12 and CameraBroker.camera_id("other") is None



# ---------------------------------------------------------------- clips: 1 fps from 5 s before to 5 s after
JPEG_C = b"\xff\xd8\xff\xe0" + b"c" * 32 + b"\xff\xd9"


def clip_frames(*frames):
    return [{"at": at, "image": base64.b64encode(image).decode()} for at, image in frames]


def test_a_complete_clip_is_fetched_once_into_the_image_store(broker, db, tmp_path):
    ann, cam = camera(db, "ann")
    broker.node.clips["u1"] = clip_frames((995.0, JPEG_A), (996.0, JPEG_B), (1000.0, JPEG_C))
    broker.node.events = [{**node_event("u1", cam, ended=1000.0, revision=1), "clip": 3, "clip_complete": False}]
    broker.pull()                                              # still recording its post roll: not asked for
    event = broker.list_events(0, 2000)[0]
    assert event["frames"] == 0 and broker.node.clip_asks == [] and broker.event_frames(event["id"]) == []
    broker.node.events = [{**node_event("u1", cam, ended=1000.0, revision=2), "clip": 3, "clip_complete": True}]
    broker.pull()
    assert broker.node.clip_asks == ["u1"] and broker.list_events(0, 2000)[0]["frames"] == 3
    frames = broker.event_frames(event["id"])
    assert [f["at"] for f in frames] == [995.0, 996.0, 1000.0] and set(frames[0]) == {"id", "at"}
    assert [broker.event_frame(event["id"], f["id"]) for f in frames] == [JPEG_A, JPEG_B, JPEG_C]
    assert broker.event_image(event["id"]) == JPEG_A                       # the snapshot as before
    assert len(list((tmp_path / "images").iterdir())) == 3                      # the snapshot is the first frame's file
    assert broker.event_frames(99999) is None and broker.event_frame(99999, frames[0]["id"]) is None
    assert broker.event_frame(event["id"], 99999) is None
    broker.node.boot = "boot-2"                               # the node asked for everything again: no second fetch
    broker.pull()
    assert broker.node.clip_asks == ["u1"] and len(broker.event_frames(event["id"])) == 3


def test_a_clip_the_node_no_longer_has_leaves_the_event_without_one(broker, db):
    ann, cam = camera(db, "ann")
    broker.node.events = [{**node_event("gone", cam, ended=1000.0, revision=1), "clip": 4, "clip_complete": True}]
    assert broker.pull() == 1
    event = broker.list_events(0, 2000)[0]
    assert broker.node.clip_asks == ["gone"] and event["frames"] == 0 and broker.event_image(event["id"]) == JPEG_A


def test_prune_removes_the_clip_frames_but_keeps_images_newer_events_use(broker, db, tmp_path):
    ann, cam = camera(db, "ann")
    broker.node.clips["old"] = clip_frames((95.0, JPEG_A), (96.0, JPEG_B), (110.0, JPEG_C))
    broker.node.events = [{**node_event("old", cam, started=100.0, ended=110.0, revision=1), "clip": 3, "clip_complete": True},
                          node_event("new", cam, started=100.0 + 30 * 86400, image=JPEG_B, revision=2)]
    broker.pull()
    old = broker.list_events(0, 200)[0]
    assert old["frames"] == 3 and len(list((tmp_path / "images").iterdir())) == 3
    assert broker.prune(now=110.0 + 20 * 86400) == 2           # JPEG_A and JPEG_C, JPEG_B is the new one's snapshot
    names = [p.name for p in (tmp_path / "images").iterdir()]
    assert names == [db.get_camera_event(broker.list_events(0, 10 ** 10)[0]["id"])["image_key"]]
    assert broker.event_frames(old["id"]) is None and broker.list_events(0, 200) == []
    with db.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM camera_event_frames").fetchone()[0] == 0
