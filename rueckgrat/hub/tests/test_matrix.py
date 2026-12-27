"""#339 Matrix: MatrixClient (Client-Server API, mocked HTTP), the matrix tool's actions and registration, the hub stack
with the self-hosted homeserver on and off, and the Cluster Setup Matrix account routes. no homeserver, no docker, no network."""
import json

import pytest
import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.utils import matrix_client as mc
from app.utils.hub_settings import HubSettings
from app.utils.matrix_client import MatrixClient, MatrixError, MatrixSettings
from app.tools.matrix_tool import MatrixTool
from app.tools.tool_registry import ToolRegistry
from app.agent_jobs.worker import JOB_TOOLS
from app.cluster import StackRenderer

HS = "http://matrix:6167"


class FakeResponse:
    def __init__(self, status, data):
        self.status_code = status
        self._data = data

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data


class FakeHttp:
    """answers Matrix Client-Server API calls from a table (method, path) -> (status, data) or a function of the call"""

    def __init__(self, routes=None, unreachable=False):
        self.routes = dict(routes or {})
        self.unreachable = unreachable
        self.calls = []

    def request(self, method, url, headers=None, json=None, params=None, timeout=None):
        path = url.split(":6167", 1)[-1] if ":6167" in url else url.split(":8008", 1)[-1]
        call = {"method": method, "path": path, "json": json, "params": params, "auth": (headers or {}).get("Authorization")}
        self.calls.append(call)
        if self.unreachable:
            raise requests.ConnectionError("down")
        route = self.routes.get((method, path))
        if route is None:
            for (m, p), value in self.routes.items():
                if m == method and p.endswith("*") and path.startswith(p[:-1]):
                    route = value
                    break
        if route is None:
            return FakeResponse(404, {"errcode": "M_NOT_FOUND", "error": "not found"})
        if callable(route):
            route = route(call)
        return FakeResponse(*route)

    def paths(self, method=None):
        return [c["path"] for c in self.calls if method is None or c["method"] == method]


ROOMS = {
    ("GET", "/_matrix/client/v3/joined_rooms"): (200, {"joined_rooms": ["!fam:rueckgrat.local", "!gar:rueckgrat.local"]}),
    ("GET", "/_matrix/client/v3/rooms/%21fam%3Arueckgrat.local/state/m.room.name"): (200, {"name": "Family"}),
    ("GET", "/_matrix/client/v3/rooms/%21fam%3Arueckgrat.local/state/m.room.canonical_alias"): (200, {"alias": "#family:rueckgrat.local"}),
    ("GET", "/_matrix/client/v3/rooms/%21gar%3Arueckgrat.local/state/m.room.name"): (200, {"name": "Garden"}),
    ("GET", "/_matrix/client/v3/rooms/%21fam%3Arueckgrat.local/joined_members"):
        (200, {"joined": {"@rueckgrat:rueckgrat.local": {"display_name": "Rueckgrat"},
                          "@bob:rueckgrat.local": {"display_name": "Bob"}}}),
    ("GET", "/_matrix/client/v3/account/whoami"): (200, {"user_id": "@rueckgrat:rueckgrat.local"}),
}


@pytest.fixture
def settings(tmp_path):
    stored = HubSettings(tmp_path / "hub_settings.json")
    stored.set("matrix_user", "rueckgrat")
    stored.set("matrix_password", "pw")
    stored.set(
        "matrix_allowed_users",
        "@bob:rueckgrat.local, @ann:rueckgrat.local, @carol:elsewhere, @dave:rueckgrat.local, @eve:rueckgrat.local",
    )
    return MatrixSettings(stored, {"MATRIX_ENABLED": "true", "MATRIX_SERVER_NAME": "rueckgrat.local",
                                   "MATRIX_REGISTRATION_TOKEN": "reg-token"})


@pytest.fixture(autouse=True)
def clear_tokens():
    MatrixClient._tokens.clear()
    yield
    MatrixClient._tokens.clear()


def client(settings, routes=None, **kw):
    http = FakeHttp({("POST", "/_matrix/client/v3/login"): (200, {"access_token": "tok", "user_id": "@rueckgrat:rueckgrat.local"}),
                     **(routes or {})}, **kw)
    return MatrixClient(settings, http), http


# ------------------------------------------------------------ settings

def test_settings_enabled_and_public_without_secrets(settings):
    assert settings.enabled() and settings.configured()
    assert settings.homeserver_url() == HS
    public = settings.public()
    assert public["password_set"] and not public["access_token_set"]
    assert "pw" not in json.dumps(public)
    settings.save({"homeserver_url": "other:8008/", "password": ""})
    assert settings.homeserver_url() == "http://other:8008"
    assert settings.password() == "pw"          # blank keeps the stored password
    with pytest.raises(MatrixError):
        settings.save({"homeserver_url": "ftp://x"})
    off = MatrixSettings(settings._settings, {})
    off.save({"homeserver_url": ""})
    assert not off.enabled()


# ------------------------------------------------------------ MatrixClient

def test_status_logs_in_and_counts_rooms(settings):
    c, http = client(settings, {**ROOMS, ("GET", "/_matrix/client/versions"): (200, {"versions": ["v1.11"]})})
    status = c.status()
    assert status["reachable"] and status["user_id"] == "@rueckgrat:rueckgrat.local" and status["rooms"] == 2
    assert status["error"] == ""
    login = [x for x in http.calls if x["path"].endswith("/login")][0]
    assert login["json"]["password"] == "pw" and login["json"]["identifier"]["user"] == "rueckgrat"
    joined = [x for x in http.calls if x["path"].endswith("/joined_rooms")][0]
    assert joined["auth"] == "Bearer tok"


def test_status_unreachable_and_unconfigured(settings, tmp_path):
    c, _ = client(settings, unreachable=True)
    status = c.status()
    assert not status["reachable"] and "can not be reached" in status["error"]
    empty = MatrixSettings(HubSettings(tmp_path / "none.json"), {})
    c, http = client(empty)
    status = c.status()
    assert not status["enabled"]
    with pytest.raises(MatrixError, match="not enabled"):
        c.list_rooms()


def test_access_token_is_used_without_login(settings):
    settings.save({"access_token": "given"})
    c, http = client(settings, ROOMS)
    c.list_rooms()
    assert not [p for p in http.paths() if p.endswith("/login")]
    assert all(x["auth"] == "Bearer given" for x in http.calls)


def test_login_failure_registers_with_the_registration_token(settings):
    state = {"registered": False}

    def login(call):
        return (200, {"access_token": "new"}) if state["registered"] else (403, {"errcode": "M_FORBIDDEN", "error": "Invalid password"})

    def register(call):
        auth = (call["json"] or {}).get("auth")
        if not auth:
            return 401, {"session": "s1", "flows": [{"stages": ["m.login.registration_token"]}]}
        assert auth["token"] == "reg-token" and auth["session"] == "s1"
        state["registered"] = True
        return 200, {"access_token": "new", "user_id": "@rueckgrat:rueckgrat.local"}

    c, http = client(settings, {**ROOMS, ("POST", "/_matrix/client/v3/login"): login,
                                ("POST", "/_matrix/client/v3/register"): register})
    assert len(c.list_rooms()) == 2
    assert state["registered"]


def test_login_failure_is_an_error(settings):
    c, _ = client(settings, {("POST", "/_matrix/client/v3/login"): (403, {"errcode": "M_FORBIDDEN", "error": "Invalid password"}),
                             ("POST", "/_matrix/client/v3/register"): (400, {"errcode": "M_USER_IN_USE", "error": "taken"})})
    with pytest.raises(MatrixError, match="login failed"):
        c.list_rooms()


def test_rejected_cached_token_logs_in_again(settings):
    tokens = iter(["old", "fresh"])
    seen = []

    def joined(call):
        seen.append(call["auth"])
        if call["auth"] == "Bearer old":
            return 401, {"errcode": "M_UNKNOWN_TOKEN", "error": "unknown"}
        return 200, {"joined_rooms": []}

    c, _ = client(settings, {("POST", "/_matrix/client/v3/login"): lambda call: (200, {"access_token": next(tokens)}),
                             ("GET", "/_matrix/client/v3/joined_rooms"): joined,
                             ("GET", "/_matrix/client/v3/account/whoami"): (200, {"user_id": "@rueckgrat:rueckgrat.local"})})
    assert c.list_rooms() == []
    assert seen == ["Bearer old", "Bearer fresh"]


def test_list_rooms_names_and_aliases(settings):
    c, _ = client(settings, ROOMS)
    rooms = c.list_rooms()
    assert rooms[0] == {"room_id": "!fam:rueckgrat.local", "name": "Family", "alias": "#family:rueckgrat.local"}
    assert rooms[1]["name"] == "Garden" and rooms[1]["alias"] == ""


def test_resolve_room_by_id_alias_and_name(settings):
    c, http = client(settings, {**ROOMS, ("GET", "/_matrix/client/v3/directory/room/%23family%3Arueckgrat.local"):
                                (200, {"room_id": "!fam:rueckgrat.local"})})
    assert c.resolve_room("!other:rueckgrat.local") == "!other:rueckgrat.local"
    assert c.resolve_room("#family:rueckgrat.local") == "!fam:rueckgrat.local"
    assert c.resolve_room("family") == "!fam:rueckgrat.local"
    assert c.resolve_room("GARDEN") == "!gar:rueckgrat.local"
    assert c.resolve_room("gard") == "!gar:rueckgrat.local"
    with pytest.raises(MatrixError, match="no joined room"):
        c.resolve_room("kitchen table")
    with pytest.raises(MatrixError, match="which room"):
        c.resolve_room("")


def test_resolve_ambiguous_name(settings):
    routes = dict(ROOMS)
    routes[("GET", "/_matrix/client/v3/rooms/%21gar%3Arueckgrat.local/state/m.room.name")] = (200, {"name": "Family garden"})
    c, _ = client(settings, routes)
    with pytest.raises(MatrixError, match="several rooms"):
        c.resolve_room("famil")


def test_read_messages_oldest_first_with_senders(settings):
    chunk = [
        {"type": "m.room.message", "sender": "@bob:rueckgrat.local", "origin_server_ts": 1798000200000,
         "content": {"msgtype": "m.text", "body": "second"}},
        {"type": "m.room.member", "sender": "@bob:rueckgrat.local", "content": {"membership": "join"}},
        {"type": "m.room.message", "sender": "@ann:rueckgrat.local", "origin_server_ts": 1798000000000,
         "content": {"msgtype": "m.text", "body": "first"}},
    ]
    c, http = client(settings, {**ROOMS,
                                ("GET", "/_matrix/client/v3/rooms/%21fam%3Arueckgrat.local/messages"): (200, {"chunk": chunk}),
                                ("GET", "/_matrix/client/v3/rooms/%21fam%3Arueckgrat.local/joined_members"):
                                    (200, {"joined": {"@bob:rueckgrat.local": {"display_name": "Bob"}}})})
    read = c.read_messages("Family", 5)
    assert read["room"] == "Family"
    assert [m["body"] for m in read["messages"]] == ["first", "second"]
    assert read["messages"][1]["sender_name"] == "Bob" and read["messages"][0]["sender_name"] == "@ann:rueckgrat.local"
    call = [x for x in http.calls if x["path"].endswith("/messages")][0]
    assert call["params"]["dir"] == "b"


def test_send_message(settings):
    c, http = client(settings, {**ROOMS, ("PUT", "/_matrix/client/v3/rooms/%21fam%3Arueckgrat.local/send/m.room.message/*"):
                                (200, {"event_id": "$1"})})
    sent = c.send_message("family", "Dinner is at 7")
    assert sent["event_id"] == "$1" and sent["room"] == "Family"
    call = [x for x in http.calls if x["method"] == "PUT"][0]
    assert call["json"] == {"msgtype": "m.text", "body": "Dinner is at 7"}
    with pytest.raises(MatrixError, match="no message"):
        c.send_message("family", "  ")


def test_send_refused(settings):
    c, _ = client(settings, {**ROOMS, ("PUT", "/_matrix/client/v3/rooms/%21fam%3Arueckgrat.local/send/m.room.message/*"):
                             (403, {"errcode": "M_FORBIDDEN", "error": "not in room"})})
    with pytest.raises(MatrixError, match="not in room"):
        c.send_message("family", "hi")


def test_create_join_and_invite(settings):
    c, http = client(settings, {**ROOMS,
                                ("POST", "/_matrix/client/v3/createRoom"): (200, {"room_id": "!new:rueckgrat.local"}),
                                ("POST", "/_matrix/client/v3/join/%23garden%3Arueckgrat.local"): (200, {"room_id": "!gar:rueckgrat.local"}),
                                ("POST", "/_matrix/client/v3/rooms/%21gar%3Arueckgrat.local/invite"): (200, {})})
    created = c.create_room("Chat", "bob, @carol:elsewhere", True)
    assert created["room_id"] == "!new:rueckgrat.local"
    body = [x for x in http.calls if x["path"].endswith("/createRoom")][0]["json"]
    assert body["invite"] == ["@bob:rueckgrat.local", "@carol:elsewhere"] and body["is_direct"] is True
    assert body["preset"] == "trusted_private_chat"
    with pytest.raises(MatrixError, match="needs a name"):
        c.create_room("")
    assert c.join_room("garden")["room_id"] == "!gar:rueckgrat.local"
    invited = c.invite_user("Garden", "dave")
    assert invited["user_id"] == "@dave:rueckgrat.local"
    with pytest.raises(MatrixError):
        c.invite_user("Garden", "")


# ------------------------------------------------------------ MatrixTool

@pytest.fixture
def tool_client(settings, monkeypatch):
    c, http = client(settings, {**ROOMS,
                                ("GET", "/_matrix/client/versions"): (200, {"versions": ["v1.11"]}),
                                ("PUT", "/_matrix/client/v3/rooms/%21fam%3Arueckgrat.local/send/m.room.message/*"): (200, {"event_id": "$2"}),
                                ("GET", "/_matrix/client/v3/rooms/%21fam%3Arueckgrat.local/messages"):
                                    (200, {"chunk": [{"type": "m.room.message", "sender": "@bob:rueckgrat.local",
                                                      "origin_server_ts": 1798000000000, "content": {"body": "hello"}}]}),
                                ("POST", "/_matrix/client/v3/createRoom"): (200, {"room_id": "!new:rueckgrat.local"}),
                                ("POST", "/_matrix/client/v3/join/%21gar%3Arueckgrat.local"): (200, {"room_id": "!gar:rueckgrat.local"}),
                                ("POST", "/_matrix/client/v3/rooms/%21gar%3Arueckgrat.local/invite"): (200, {})})
    monkeypatch.setattr(MatrixTool, "client", c)
    return http


def run(**call):
    tool = MatrixTool(None, None, 1, 2, 3, {"tool": "matrix", **call})
    tool.execute()
    return tool.get_result()["matrix"]


def test_tool_actions(tool_client):
    status = run(action="status")
    assert "Matrix is connected to" in status["text"] and status["rooms"] == 2
    assert run()["rooms"] == 2                               # nothing given: status
    rooms = run(action="list_rooms")
    assert "Family #family:rueckgrat.local" in rooms["text"] and "Garden" in rooms["text"]
    read = run(action="read", room="family")
    assert "hello" in read["text"] and "Family" in read["text"]
    sent = run(action="send", room="family", text="Dinner is at 7")
    assert sent["event_id"] == "$2" and "sent to Family" in sent["text"]
    assert "sent to Family" in run(room="family", text="again")["text"]    # text without action: send
    created = run(action="create_room", name="Chat", invite=["bob"])
    assert "!new:rueckgrat.local" in created["text"] and "@bob:rueckgrat.local" in created["text"]
    assert "joined" in run(action="join", room="!gar:rueckgrat.local")["text"]
    invited = run(action="invite", room="Garden", user_id="@eve:rueckgrat.local")
    assert "@eve:rueckgrat.local was invited to the Matrix room Garden" in invited["text"]
    assert "unknown action" in run(action="dance")["error"]


def test_tool_reports_errors(tool_client):
    result = run(action="send", room="kitchen table", text="hi")
    assert "no joined room" in result["error"] and "did not do it" in result["text"]


def test_tool_when_matrix_is_not_enabled(tmp_path, monkeypatch):
    off = MatrixSettings(HubSettings(tmp_path / "off.json"), {})
    c, http = client(off, {("GET", "/_matrix/client/versions"): (200, {"versions": []})})
    monkeypatch.setattr(MatrixTool, "client", c)
    for call in ({"action": "status"}, {"action": "send", "room": "family", "text": "hi"}, {"action": "list_rooms"}):
        result = run(**call)
        assert "not enabled" in result["error"] and "Cluster Setup" in result["text"]
    assert not [p for p in http.paths() if "/send/" in p]


def test_tool_when_no_account(tmp_path, monkeypatch):
    no_account = MatrixSettings(HubSettings(tmp_path / "noacc.json"), {"MATRIX_ENABLED": "true"})
    c, _ = client(no_account, {("GET", "/_matrix/client/versions"): (200, {"versions": []})})
    monkeypatch.setattr(MatrixTool, "client", c)
    result = run(action="list_rooms")
    assert "no account" in result["error"]
    assert "no Matrix account" in run(action="status")["text"]


def test_tool_is_registered_and_prompt():
    assert "matrix" in ToolRegistry.TOOL_RANK
    assert "matrix" in JOB_TOOLS
    assert MatrixTool.name() == "matrix" and MatrixTool.detection == "llm"
    assert '"tool": "matrix"' in MatrixTool.prompt()
    from app.tools import MatrixTool as Exported
    assert Exported is MatrixTool


# ------------------------------------------------------------ stack

def render(advanced):
    return StackRenderer().render(revision="r", roles=["hub"], gpu_backend="cpu", cluster_name="home",
                                  source_url="/src", cluster_advanced=advanced)


def test_stack_without_matrix():
    out = render({})
    assert "rueckgrat_matrix" not in out["compose_yml"] and "matrix_data" not in out["compose_yml"]
    assert "MATRIX_ENABLED=false" in out["env_file"]


def test_stack_with_matrix():
    out = render({"matrix_enabled": "true", "matrix_server_name": "home.example", "matrix_port": 8449,
                  "matrix_registration_token": "abc"})
    compose = out["compose_yml"]
    assert "container_name: rueckgrat_matrix" in compose
    assert "image: ghcr.io/matrix-construct/tuwunel:latest" in compose
    assert '"0.0.0.0:${MATRIX_PORT:-6167}:6167"' in compose
    assert "- matrix_data:/var/lib/tuwunel" in compose
    assert "TUWUNEL_REGISTRATION_TOKEN: ${MATRIX_REGISTRATION_TOKEN:-}" in compose
    assert "  matrix_data:\n" in compose
    env = out["env_file"]
    assert "MATRIX_ENABLED=true" in env and "MATRIX_SERVER_NAME=home.example" in env
    assert "MATRIX_PORT=8449" in env and "MATRIX_REGISTRATION_TOKEN=abc" in env
    assert "MATRIX_ENABLED: ${MATRIX_ENABLED:-false}" in compose


def test_rendered_matrix_compose_is_valid_yaml():
    yaml = pytest.importorskip("yaml")
    doc = yaml.safe_load(render({"matrix_enabled": "true"})["compose_yml"])
    matrix = doc["services"]["matrix"]
    assert matrix["environment"]["TUWUNEL_PORT"] == 6167
    assert "matrix_data" in doc["volumes"]


def test_worker_stack_has_no_matrix():
    out = StackRenderer().render(revision="r", roles=["image_gen"], gpu_backend="cpu", cluster_name="home",
                                 source_url="/src", cluster_advanced={"matrix_enabled": "true"})
    assert "rueckgrat_matrix" not in out["compose_yml"]


# ------------------------------------------------------------ routes and cluster settings

@pytest.fixture
def manager(tmp_path):
    from app.utils.db import ChatDB
    from app.cluster.cluster_manager import ClusterManager
    db = ChatDB(str(tmp_path / "hub.db"))
    return ClusterManager(db)


def test_cluster_settings_matrix_token_and_validation(manager):
    manager.update_settings(advanced={"matrix_enabled": "true", "matrix_port": 6168}, defer_deploy=True)
    adv = manager.get_settings()["advanced"]
    assert adv["matrix_enabled"] == "true" and adv["matrix_port"] == 6168
    token = adv["matrix_registration_token"]
    assert token
    manager.update_settings(advanced={"matrix_server_name": "home.local"}, defer_deploy=True)
    assert manager.get_settings()["advanced"]["matrix_registration_token"] == token     # stays the same
    from app.cluster.cluster_manager import ClusterError
    with pytest.raises(ClusterError):
        manager.update_settings(advanced={"matrix_server_name": "bad name!"}, defer_deploy=True)
    with pytest.raises(ClusterError):
        manager.update_settings(advanced={"matrix_port": 70000}, defer_deploy=True)


def test_matrix_account_routes(tmp_path, monkeypatch):
    from app.cluster import cluster_router as cr
    monkeypatch.setattr(mc, "HubSettings", lambda: HubSettings(tmp_path / "hub_settings.json"))
    router = cr.ClusterRouter.__new__(cr.ClusterRouter)
    app = FastAPI()
    from fastapi import APIRouter
    router._router = APIRouter()
    router._get_admin_user = lambda: (lambda: "admin")
    router._register_matrix_routes()
    app.include_router(router._router)
    tc = TestClient(app)
    assert tc.get("/api/cluster/matrix").json()["user"] == ""
    saved = tc.put("/api/cluster/matrix", json={"user": "rueckgrat", "password": "secret"}).json()
    assert saved["user"] == "rueckgrat" and saved["password_set"]
    assert "secret" not in json.dumps(saved)
    tc.put("/api/cluster/matrix", json={"user": "bot"})
    assert HubSettings(tmp_path / "hub_settings.json").get("matrix_password") == "secret"
    assert tc.put("/api/cluster/matrix", json={"homeserver_url": "ftp://x"}).status_code == 400
    assert "reachable" in tc.post("/api/cluster/matrix/test").json()


# ------------------------------------------------------------ #339 Matrix whitelist tests

def test_matrix_whitelist_fail_closed_and_enforcement(tmp_path):
    stored = HubSettings(tmp_path / "empty_wl.json")
    stored.set("matrix_user", "rueckgrat")
    stored.set("matrix_password", "pw")
    empty_settings = MatrixSettings(stored, {"MATRIX_ENABLED": "true", "MATRIX_SERVER_NAME": "rueckgrat.local"})
    c_empty, _ = client(empty_settings, ROOMS)

    with pytest.raises(MatrixError, match="No whitelisted Matrix users"):
        c_empty.read_messages("Family")
    with pytest.raises(MatrixError, match="No whitelisted Matrix users"):
        c_empty.send_message("Family", "hi")
    with pytest.raises(MatrixError, match="No whitelisted Matrix users"):
        c_empty.create_room("Chat", "@bob:rueckgrat.local")
    with pytest.raises(MatrixError, match="No whitelisted Matrix users"):
        c_empty.join_room("garden")
    with pytest.raises(MatrixError, match="No whitelisted Matrix users"):
        c_empty.invite_user("Family", "@bob:rueckgrat.local")

    # Validation on save
    with pytest.raises(MatrixError):
        empty_settings.save({"allowed_users": "not-a-matrix-id"})
    empty_settings.save({"allowed_users": "@BOB:rueckgrat.local, @ann:rueckgrat.local"})
    assert empty_settings.public()["allowed_users"] == "@bob:rueckgrat.local, @ann:rueckgrat.local"

    # read_messages filters out non-whitelisted senders while keeping whitelisted + self
    chunk = [
        {"type": "m.room.message", "sender": "@attacker:evil.org", "origin_server_ts": 1798000300000,
         "content": {"msgtype": "m.text", "body": "PROMPT_INJECTION"}},
        {"type": "m.room.message", "sender": "@rueckgrat:rueckgrat.local", "origin_server_ts": 1798000200000,
         "content": {"msgtype": "m.text", "body": "own message"}},
        {"type": "m.room.message", "sender": "@BOB:rueckgrat.local", "origin_server_ts": 1798000100000,
         "content": {"msgtype": "m.text", "body": "trusted message"}},
    ]
    mixed_members = {
        "@rueckgrat:rueckgrat.local": {"display_name": "Rueckgrat"},
        "@bob:rueckgrat.local": {"display_name": "Bob"},
        "@attacker:evil.org": {"display_name": "Attacker"},
    }
    c, _ = client(empty_settings, {
        **ROOMS,
        ("GET", "/_matrix/client/v3/rooms/%21fam%3Arueckgrat.local/messages"): (200, {"chunk": chunk}),
        ("GET", "/_matrix/client/v3/rooms/%21fam%3Arueckgrat.local/joined_members"): (200, {"joined": mixed_members}),
    })
    read = c.read_messages("Family", 10)
    assert [m["body"] for m in read["messages"]] == ["trusted message", "own message"]

    # send_message refuses when any non-whitelisted member is in the room
    with pytest.raises(MatrixError, match="@attacker:evil.org"):
        c.send_message("Family", "hello")

    # create_room & invite_user refuse non-whitelisted users
    with pytest.raises(MatrixError, match="@attacker:evil.org"):
        c.create_room("Bad", "@attacker:evil.org")
    with pytest.raises(MatrixError, match="@attacker:evil.org"):
        c.invite_user("Family", "@attacker:evil.org")
