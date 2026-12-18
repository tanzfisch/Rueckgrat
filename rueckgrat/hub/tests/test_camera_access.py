"""#273 who may use the cameras and the surveillance tool: the db (additive columns, setters, invites), the hub
management tool, and the routes' 403s through FastAPI's TestClient (no lifespan: db and broker set by hand). cameras,
events and known people are shared by all users who may use them"""
import importlib.abc
import importlib.machinery
import re
import sys
import time
from unittest import mock

import pytest

import test_cameras     # noqa: F401  (conftest first: app.common)
from app.utils.db import ChatDB, SCHEMA_VERSION
from app.utils.camera_broker import CameraBroker
from app.utils.image_store import ImageStore
from test_cameras import FOUND, FakeInfrastructure
from test_camera_events import EventsNode, node_event, JPEG_A, ANN_FACE

STUBBED = ("silero_vad", "torch", "ddgs", "tldextract", "pmtiles", "mapbox_vector_tile", "wsgidav", "a2wsgi", "tree_sitter",
           "tree_sitter_language_pack", "playwright", "fontTools", "markdown_it", "bs4", "sklearn", "soundfile", "docker", "caddy")


class Stub(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """the heavy modules app.main imports, which these tests never use, as mocks when they are not installed"""

    def find_spec(self, name, path, target=None):
        if name.split(".")[0] in STUBBED:
            return importlib.machinery.ModuleSpec(name, self, is_package=True)

    def create_module(self, spec):
        module = mock.MagicMock()
        module.__path__, module.__spec__, module.__name__ = [], spec, spec.name
        return module

    def exec_module(self, module):
        pass


stub = Stub()
sys.meta_path.append(stub)
try:
    import app.main as hub
finally:
    sys.meta_path.remove(stub)
import app.hub_management as management
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

NOBODY, WATCHER, GUARD = "nobody", "watcher", "guard"      # no camera permission, cameras_allowed, surveillance_allowed
COLUMNS = ("cameras_allowed", "surveillance_allowed")


def make_db(path):
    db = ChatDB(str(path))
    db.create_user(NOBODY, "x")
    db.create_user(WATCHER, "x", cameras_allowed=True)
    db.create_user(GUARD, "x", surveillance_allowed=True)
    return db


# ---------------------------------------------------------------- db
def test_an_older_db_gets_the_permission_columns_added_off(tmp_path):
    path = tmp_path / "chat.db"
    db = make_db(path)
    with db.get_connection() as conn:        # a db made before the columns
        for table in ("users", "invites"):
            for column in COLUMNS:
                conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
        assert not {r[1] for r in conn.execute("PRAGMA table_info(users)")} & set(COLUMNS)
    db = ChatDB(str(path))                     # opened again: no wipe, no new schema version
    with db.get_connection() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        for table in ("users", "invites"):
            columns = {r["name"]: r for r in conn.execute(f"PRAGMA table_info({table})")}
            assert all(columns[c]["notnull"] == 1 and columns[c]["dflt_value"] == "0" for c in COLUMNS)
    assert [(u["username"], u["cameras_allowed"], u["surveillance_allowed"]) for u in db.get_users_admin()] == \
        [(NOBODY, 0, 0), (WATCHER, 0, 0), (GUARD, 0, 0)]
    ChatDB(str(path))                          # and once more: nothing to add


def test_cameras_are_allowed_by_either_permission_and_surveillance_by_its_own(tmp_path):
    db = make_db(tmp_path / "chat.db")
    ids = {name: db.get_user_id(name) for name in (NOBODY, WATCHER, GUARD)}
    assert [db.user_cameras_allowed(ids[n]) for n in (NOBODY, WATCHER, GUARD)] == [False, True, True]
    assert [db.user_surveillance_allowed(ids[n]) for n in (NOBODY, WATCHER, GUARD)] == [False, False, True]
    assert not db.user_cameras_allowed(999) and not db.user_surveillance_allowed(999)
    assert db.set_user_cameras(NOBODY, True) and db.user_cameras_allowed(ids[NOBODY]) and not db.user_surveillance_allowed(ids[NOBODY])
    assert db.set_user_surveillance(NOBODY, True) and db.set_user_cameras(NOBODY, False) and db.user_cameras_allowed(ids[NOBODY])
    assert db.set_user_surveillance(NOBODY, False) and not db.user_cameras_allowed(ids[NOBODY])
    assert not db.set_user_cameras("nobody else", True) and not db.set_user_surveillance("nobody else", True)
    assert db.get_user(WATCHER)["cameras_allowed"] == 1 and db.get_user_by_id(ids[GUARD])["surveillance_allowed"] == 1


def test_an_invite_hands_its_camera_permissions_to_the_new_user(tmp_path):
    db = ChatDB(str(tmp_path / "chat.db"))
    plain = db.create_invite("t")
    watch = db.create_invite("t", cameras_allowed=True)
    guard = db.create_invite("t", surveillance_allowed=True)
    for name, token in (("p", plain), ("w", watch), ("g", guard)):
        assert db.create_user_with_invite(name, "x", token)[1] is None
    assert [(u["username"], u["cameras_allowed"], u["surveillance_allowed"]) for u in db.get_users_admin()] == \
        [("p", 0, 0), ("w", 1, 0), ("g", 0, 1)]
    invites = db.get_invites()
    assert [(i["cameras_allowed"], i["surveillance_allowed"]) for i in invites] == [(0, 0), (1, 0), (0, 1)]
    # an invite changed later only counts for signups from then on
    assert db.set_invite_cameras(invites[0]["id"], True) and db.set_invite_surveillance(invites[1]["id"], True)
    assert not db.set_invite_cameras(999, True) and not db.set_invite_surveillance(999, True)
    assert [(i["cameras_allowed"], i["surveillance_allowed"]) for i in db.get_invites()] == [(1, 0), (1, 1), (0, 1)]


# ---------------------------------------------------------------- hub management tool
@pytest.fixture
def cli(tmp_path, monkeypatch, capsys):
    path = tmp_path / "chat.db"
    ChatDB(str(path))
    monkeypatch.setattr(management, "DB_PATH", str(path))

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["hub_management", *args])
        management.main()
        return capsys.readouterr().out

    run.db = lambda: ChatDB(str(path))
    return run


def test_the_management_tool_creates_modifies_and_lists_the_permissions(cli):
    assert "cameras: -" in cli("user", "create", "ann", "--password", "pw")
    assert "cameras: cameras" in cli("user", "create", "bob", "--password", "pw", "--cameras")
    assert "cameras: surveillance" in cli("user", "create", "cy", "--password", "pw", "--surveillance")
    listing = cli("user", "list")
    assert "CAMERAS" in listing and re.search(r"bob\s+SFW\s+cameras\s", listing) and re.search(r"cy\s+SFW\s+surveillance\s", listing)
    assert "ann: cameras on, surveillance off" in cli("user", "modify", "ann", "--cameras", "on", "--surveillance", "off")
    assert "ann: NSFW on" in cli("user", "modify", "ann", "--nsfw", "on")
    assert "not found" in cli("user", "modify", "zed", "--surveillance", "on")
    db = cli.db()
    assert [(u["username"], u["nsfw_allowed"], u["cameras_allowed"], u["surveillance_allowed"]) for u in db.get_users_admin()] == \
        [("ann", 1, 1, 0), ("bob", 0, 1, 0), ("cy", 0, 0, 1)]
    cli("invite", "create", "--surveillance", "on")
    cli("invite", "create", "--cameras", "on")
    cli("invite", "create")
    assert [(i["cameras_allowed"], i["surveillance_allowed"]) for i in db.get_invites()] == [(0, 1), (1, 0), (0, 0)]
    assert "invite 3: cameras on, surveillance on" in cli("invite", "modify", "3", "--cameras", "on", "--surveillance", "on")
    assert "not found" in cli("invite", "modify", "99", "--cameras", "on")
    assert [(i["cameras_allowed"], i["surveillance_allowed"]) for i in db.get_invites()] == [(0, 1), (1, 0), (1, 1)]
    assert re.findall(r"(surveillance|cameras|-)\s+open", cli("invite", "list")) == ["surveillance", "cameras", "surveillance"]


def test_modify_needs_a_switch_and_asks_for_one_without_on_or_off(cli, monkeypatch):
    cli("user", "create", "ann")
    with pytest.raises(SystemExit):
        cli("user", "modify", "ann")
    monkeypatch.setattr("builtins.input", lambda prompt: "on")
    assert "ann: surveillance on" in cli("user", "modify", "ann", "--surveillance")
    assert cli.db().get_users_admin()[0]["surveillance_allowed"] == 1


# ---------------------------------------------------------------- shared cameras, events and known people
def two_surveillance_users(tmp_path):
    db = ChatDB(str(tmp_path / "chat.db"))
    db.create_user("ann", "x", surveillance_allowed=True)
    db.create_user("bob", "x", surveillance_allowed=True)
    (tmp_path / "images").mkdir()
    node = EventsNode()
    return db, node, CameraBroker(db, node, ImageStore(db, node, str(tmp_path / "images")))


def test_a_second_user_scanning_adds_no_camera_and_sees_all_of_them(tmp_path):
    db = ChatDB(str(tmp_path / "chat.db"))
    db.create_user("ann", "x", surveillance_allowed=True)
    db.create_user("bob", "x", surveillance_allowed=True)
    broker = CameraBroker(db, FakeInfrastructure())
    ann, bob = db.get_user_id("ann"), db.get_user_id("bob")
    first = broker.scan(ann)
    again = broker.scan(bob)
    assert [c["id"] for c in again] == [c["id"] for c in first] and len(db.get_cameras()) == len(FOUND)
    with db.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM cameras").fetchone()[0] == len(FOUND)
    assert broker.update(first[0]["id"], label="Door")["name"] == "Door"      # by whoever it is, seen by all
    assert [c["name"] for c in broker.scan(bob) if c["id"] == first[0]["id"]] == ["Door"]


def test_events_clips_and_known_people_are_shared(tmp_path):
    db, node, broker = two_surveillance_users(tmp_path)
    ann, bob = db.get_user_id("ann"), db.get_user_id("bob")
    a = db.save_cameras(ann, [{"uid": "host:10.0.0.5", "host": "10.0.0.5"}])[0]
    b = db.save_cameras(bob, [{"uid": "host:10.0.0.6", "host": "10.0.0.6"}])[0]
    node.clips = {"ub": [{"at": 1000.0, "image": __import__("base64").b64encode(JPEG_A).decode()}]}
    node.events = [node_event("ua", a, "face", faces=[ANN_FACE], revision=1),
                   {**node_event("ub", b, started=1100.0, ended=1101.0, revision=2), "clip": 1, "clip_complete": True}]
    assert broker.pull() == 2
    events = broker.list_events(0, 2000)
    assert [e["camera_id"] for e in events] == [a, b]      # every camera's events, whoever found the camera
    clip = broker.event_frames(events[1]["id"])
    assert len(clip) == 1 and broker.event_frame(events[1]["id"], clip[0]["id"]) == JPEG_A
    # ann's and bob's names for the same person are one person; #308 the same event face named again as the same person
    # stays one sample (before: two). a known person names the next events
    first = broker.add_face(ann, "Ann", events[0]["faces"][0]["id"])
    second = broker.add_face(bob, "Ann", events[0]["faces"][0]["id"])
    assert first["id"] == second["id"] and [(f["name"], f["samples"]) for f in broker.list_faces()] == [("Ann", 1)]
    node.events = [node_event("uc", b, "face", started=3000.0, faces=[ANN_FACE], revision=3)]
    broker.pull()
    assert broker.list_events(2500, 3500)[0]["message"] == "Ann detected"
    assert broker.delete_face(first["id"]) and broker.list_faces() == []


# ---------------------------------------------------------------- the routes
@pytest.fixture
def client(tmp_path):
    db = make_db(tmp_path / "chat.db")
    (tmp_path / "images").mkdir()
    node = EventsNode()
    infrastructure = FakeInfrastructure()
    broker = CameraBroker(db, infrastructure, ImageStore(db, infrastructure, str(tmp_path / "images")))
    hub.app.state.db, hub.app.state.cameras = db, broker
    db.set_user_surveillance_manage(GUARD, True)      # COD-95: the surveillance user of the route tests may change it
    user = {"name": GUARD}
    hub.app.dependency_overrides[hub.get_current_user] = lambda: user["name"]
    hub.app.dependency_overrides[hub.get_current_user_ws] = lambda: user["name"]
    client = TestClient(hub.app)
    client.user, client.db, client.broker, client.infrastructure = user, db, broker, infrastructure
    client.scan = lambda: client.post("/cameras/scan")
    yield client
    hub.app.dependency_overrides.clear()


def statuses(client, user, calls):
    client.user["name"] = user
    return [call().status_code for call in calls]


def test_the_viewing_routes_need_cameras_or_surveillance(client):
    client.broker.scan(client.db.get_user_id(GUARD))
    cam = client.db.get_cameras()[1]["id"]      # the one with streams
    client.broker.sync()
    calls = [lambda: client.get("/cameras"), lambda: client.get(f"/cameras/{cam}/snapshot"), lambda: client.get(f"/cameras/{cam}/stream")]
    assert statuses(client, NOBODY, calls) == [403, 403, 403]
    assert statuses(client, WATCHER, calls) == [200, 200, 200]
    assert statuses(client, GUARD, calls) == [200, 200, 200]
    client.user["name"] = NOBODY
    assert client.get("/cameras").json()["detail"] == "no access to the cameras"
    client.db.set_user_cameras(NOBODY, True)      # a change by the management tool counts at once
    assert client.get("/cameras").status_code == 200


def test_the_management_events_and_face_routes_need_surveillance(client):
    guard = client.db.get_user_id(GUARD)
    camera_id = client.db.save_cameras(guard, [{"uid": "host:10.0.0.5", "host": "10.0.0.5"}])[0]
    event_id, _ = client.db.save_camera_event(camera_id, guard, node_event("u1", camera_id, started=time.time() - 60), "", "", "", [
        {"box": [0, 0, 1, 1], "score": 0.9, "embedding": b"\0" * 512, "face_id": None}])
    face_id = client.db.get_camera_event(event_id)["faces"][0]["id"]
    calls = [lambda: client.post("/cameras/scan"),
             lambda: client.patch(f"/cameras/{camera_id}", json={"label": "x"}),
             lambda: client.post(f"/cameras/{camera_id}/resolve"),
             lambda: client.get("/cameras/events"),
             lambda: client.get(f"/cameras/events/{event_id}/image"),
             lambda: client.get(f"/cameras/events/{event_id}/frames"),
             lambda: client.get(f"/cameras/events/{event_id}/frames/1"),
             lambda: client.get(f"/cameras/events/{event_id}/audio"),      # #301
             lambda: client.get("/cameras/faces"),
             lambda: client.post("/cameras/faces", json={"name": "Ann", "event_face_id": face_id}),
             lambda: client.delete("/cameras/faces/1"),
             lambda: client.delete(f"/cameras/{camera_id}")]
    assert statuses(client, NOBODY, calls) == [403] * len(calls)
    assert statuses(client, WATCHER, calls) == [403] * len(calls)        # cameras only: no surveillance tool
    client.user["name"] = GUARD
    assert [c().status_code for c in calls] == [200, 200, 200, 200, 404, 200, 404, 404, 200, 200, 200, 200]


def test_users_who_may_use_the_tool_share_what_it_shows(client):
    guard, other = client.db.get_user_id(GUARD), client.db.create_user("other", "x", surveillance_allowed=True, surveillance_manage_allowed=True)
    camera_id = client.db.save_cameras(guard, [{"uid": "host:10.0.0.5", "host": "10.0.0.5"}])[0]
    event_id, _ = client.db.save_camera_event(camera_id, guard, node_event("u1", camera_id, started=time.time() - 60), "", "", "", [])
    for name in (GUARD, "other"):
        client.user["name"] = name
        assert [c["id"] for c in client.get("/cameras").json()["cameras"]] == [camera_id]
        assert [e["id"] for e in client.get("/cameras/events").json()["events"]] == [event_id]
    assert client.patch(f"/cameras/{camera_id}", json={"label": "Door"}).json()["camera"]["name"] == "Door"
    client.user["name"] = GUARD
    assert client.get("/cameras").json()["cameras"][0]["name"] == "Door"


def test_the_talk_websocket_needs_cameras_or_surveillance(client):
    client.broker.scan(client.db.get_user_id(GUARD))
    camera_id = client.db.get_cameras()[1]["id"]
    client.user["name"] = NOBODY
    with pytest.raises(WebSocketDisconnect) as refused:
        with client.websocket_connect(f"/ws/cameras/{camera_id}/talk"):
            pass
    assert refused.value.code == 1008
    for name in (WATCHER, GUARD):
        client.user["name"] = name
        with client.websocket_connect(f"/ws/cameras/{camera_id}/talk") as socket:
            socket.send_json({"type": "audio.stop"})


def test_login_and_refresh_tell_the_apps_what_the_user_may_use(client):
    answers = {name: hub.session_response(client.db.get_user(name)) for name in (NOBODY, WATCHER, GUARD)}
    assert [(a["cameras_allowed"], a["surveillance_allowed"]) for a in answers.values()] == [(False, False), (True, False), (True, True)]

# ---------------------------------------------------------------- COD-95: the management tier
VIEWER = "viewer"      # surveillance_allowed only: looks at the surveillance, changes nothing


def manager_db(path):
    db = make_db(path)
    db.create_user(VIEWER, "x", surveillance_allowed=True)
    db.set_user_surveillance_manage(GUARD, True)
    return db


def test_the_management_column_is_added_off_and_includes_the_lower_tiers(tmp_path):
    path = tmp_path / "chat.db"
    db = make_db(path)
    with db.get_connection() as conn:
        for table in ("users", "invites"):
            conn.execute(f"ALTER TABLE {table} DROP COLUMN surveillance_manage_allowed")
    db = ChatDB(str(path))
    with db.get_connection() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    ids = {u["username"]: u["id"] for u in db.get_users_admin()}
    assert not any(u["surveillance_manage_allowed"] for u in db.get_users_admin())      # off for everybody, surveillance users too
    assert db.set_user_surveillance_manage(NOBODY, True)
    assert db.user_surveillance_manage_allowed(ids[NOBODY]) and db.user_surveillance_allowed(ids[NOBODY]) and db.user_cameras_allowed(ids[NOBODY])
    assert not db.user_surveillance_manage_allowed(ids[GUARD]) and not db.user_surveillance_manage_allowed(999)
    assert db.set_user_surveillance_manage(NOBODY, False) and not db.user_surveillance_allowed(ids[NOBODY])


def test_an_invite_hands_its_management_permission_to_the_new_user(tmp_path):
    db = ChatDB(str(tmp_path / "chat.db"))
    token = db.create_invite("t", surveillance_manage_allowed=True)
    assert db.create_user_with_invite("m", "x", token)[1] is None
    db.create_user("n", "x", surveillance_manage_allowed=True)
    assert [(u["username"], u["surveillance_manage_allowed"]) for u in db.get_users_admin()] == [("m", 1), ("n", 1)]
    invite = db.get_invites()[0]
    assert invite["surveillance_manage_allowed"] == 1
    assert db.set_invite_surveillance_manage(invite["id"], False) and db.get_invites()[0]["surveillance_manage_allowed"] == 0


def test_the_management_tool_grants_and_lists_the_management_tier(cli):
    assert "cameras: manage" in cli("user", "create", "max", "--password", "pw", "--manage")
    cli("user", "create", "view", "--password", "pw", "--surveillance")
    listing = cli("user", "list")
    assert re.search(r"max\s+SFW\s+manage\s", listing) and re.search(r"view\s+SFW\s+surveillance\s", listing)
    assert "view: surveillance manage on" in cli("user", "modify", "view", "--manage", "on")
    cli("invite", "create", "--manage", "on")
    assert cli.db().get_invites()[0]["surveillance_manage_allowed"] == 1
    assert "invite 1: surveillance manage off" in cli("invite", "modify", "1", "--manage", "off")
    assert [(u["username"], u["surveillance_allowed"], u["surveillance_manage_allowed"]) for u in cli.db().get_users_admin()] == \
        [("max", 0, 1), ("view", 1, 1)]


def test_only_managers_change_the_surveillance_viewers_look_at_it(client):
    guard = client.db.get_user_id(GUARD)
    client.db.create_user(VIEWER, "x", surveillance_allowed=True)
    camera_id = client.db.save_cameras(guard, [{"uid": "host:10.0.0.5", "host": "10.0.0.5"}])[0]
    event_id, _ = client.db.save_camera_event(camera_id, guard, node_event("u1", camera_id, started=time.time() - 60), "", "", "", [
        {"box": [0, 0, 1, 1], "score": 0.9, "embedding": b"\0" * 512, "face_id": None}])
    face_id = client.db.get_camera_event(event_id)["faces"][0]["id"]
    changes = [lambda: client.post("/cameras/scan"),
               lambda: client.patch(f"/cameras/{camera_id}", json={"label": "x"}),
               lambda: client.patch(f"/cameras/{camera_id}/settings", json={"feed_interrupted_enabled": False}),
               lambda: client.post(f"/cameras/{camera_id}/resolve"),
               lambda: client.post("/cameras/faces", json={"name": "Ann", "event_face_id": face_id}),
               lambda: client.post("/cameras/face-groups", json={"name": "family"}),
               lambda: client.patch("/cameras/face-groups/1", json={"name": "family"}),
               lambda: client.delete("/cameras/face-groups/1"),
               lambda: client.patch("/cameras/faces/1", json={"name": "Ann"}),
               lambda: client.delete("/cameras/faces/1"),
               lambda: client.delete(f"/cameras/events/{event_id}"),
               lambda: client.delete(f"/cameras/{camera_id}")]
    reads = [lambda: client.get("/cameras"), lambda: client.get("/cameras/events"), lambda: client.get(f"/cameras/events/{event_id}/frames"),
             lambda: client.get("/cameras/faces"), lambda: client.get("/cameras/face-groups")]
    assert statuses(client, VIEWER, reads) == [200] * len(reads)
    client.user["name"] = VIEWER
    refused = [c().status_code for c in changes]
    assert refused == [403] * len(changes)
    assert client.delete(f"/cameras/{camera_id}").json()["detail"] == "no permission to change the surveillance"
    assert statuses(client, WATCHER, reads[1:]) == [403] * (len(reads) - 1)
    client.user["name"] = GUARD
    assert [c().status_code for c in changes[:-2]] == [200, 200, 200, 200, 200, 200, 200, 200, 200, 200]
    assert client.delete(f"/cameras/events/{event_id}").status_code == 200 and client.delete(f"/cameras/{camera_id}").status_code == 200


def test_login_tells_the_apps_who_may_change_the_surveillance(client):
    client.db.create_user(VIEWER, "x", surveillance_allowed=True)
    client.db.create_user("only manage", "x", surveillance_manage_allowed=True)
    answers = {name: hub.session_response(client.db.get_user(name)) for name in (VIEWER, GUARD, "only manage")}
    assert [(a["cameras_allowed"], a["surveillance_allowed"], a["surveillance_manage_allowed"]) for a in answers.values()] == \
        [(True, True, False), (True, True, True), (True, True, True)]
