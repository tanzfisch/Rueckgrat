"""Dashboard "Clients online": the hub keeps the apps connected on /ws, with what they said about themselves."""
from __future__ import annotations

import time

from collections import Counter

import pytest
from fastapi.testclient import TestClient

import app.main as hub
from app.cluster import ClusterManager
from app.cluster.online_clients import OnlineClients
from app.utils.db import ChatDB


def test_headers_describe_the_app_and_older_apps_are_unknown():
    assert OnlineClients.describe({"x-rueckgrat-app": "Chat", "x-rueckgrat-version": "0.57.0",
                                   "x-rueckgrat-platform": "linux"}) == {"app": "chat", "version": "0.57.0", "platform": "linux"}
    assert OnlineClients.describe({}) == {"app": "unknown", "version": "", "platform": "unknown"}
    assert OnlineClients.describe({"x-rueckgrat-app": "<b>x</b>", "x-rueckgrat-platform": "toaster"}) == {
        "app": "unknown", "version": "", "platform": "unknown"}


def test_registry_lists_by_app_then_user_and_forgets_disconnected():
    clients = OnlineClients()
    old = clients.connect("bob", {}, "10.0.0.9")
    surv = clients.connect("alice", {"x-rueckgrat-app": "surveillance", "x-rueckgrat-platform": "windows"}, "10.0.0.3")
    chat_b = clients.connect("bob", {"x-rueckgrat-app": "chat", "x-rueckgrat-version": "0.57.0"}, "10.0.0.2")
    chat_a = clients.connect("Alice", {"x-rueckgrat-app": "chat"}, "10.0.0.1")
    listed = clients.list()
    assert [(c["app"], c["username"]) for c in listed] == [
        ("chat", "Alice"), ("chat", "bob"), ("surveillance", "alice"), ("unknown", "bob")]
    assert listed[1]["version"] == "0.57.0" and listed[2]["platform"] == "windows" and listed[0]["ip"] == "10.0.0.1"
    assert listed[0]["connected_since"].endswith("+00:00")
    clients.disconnect(surv)
    clients.disconnect(old)
    assert [c["username"] for c in clients.list()] == ["Alice", "bob"]
    clients.seen(chat_a)
    clients.seen(chat_b)


def test_last_seen_moves_on_when_the_app_sends_something():
    clients = OnlineClients()
    client_id = clients.connect("alice", {}, "")
    clients._clients[client_id]["last_seen"] -= 60
    before = clients.list()[0]["last_seen"]
    time.sleep(0.01)
    clients.seen(client_id)
    assert clients.list()[0]["last_seen"] >= before
    assert clients.list()[0]["connected_since"] <= clients.list()[0]["last_seen"]


USERS = ("alice", "bob")


@pytest.fixture
def client(tmp_path):
    db = ChatDB(str(tmp_path / "chat.db"))
    for user in USERS:
        db.create_user(user, "x")
        with db.get_connection() as conn:
            conn.execute("UPDATE users SET password = ? WHERE username = ?", (hub.hash_password("pw"), user))
    hub.app.state.db, hub.app.state.task_queue, hub.app.state.infrastructure = db, __import__("queue").Queue(), None
    hub.app.state.online_clients = OnlineClients()
    hub.app.state.cluster = ClusterManager(db)
    hub.app.state.connections = Counter()
    yield TestClient(hub.app)
    hub.app.state.db = None


def _headers(client, user, **extra):
    answer = client.post("/login", json={"user_name": user, "user_passwd": "pw"})
    assert answer.status_code == 200
    return {"Authorization": f"Bearer {answer.json()['access_token']}", **extra}


def test_connected_apps_show_on_the_dashboard_until_they_disconnect(client):
    chat = _headers(client, "alice", **{"X-Rueckgrat-App": "chat", "X-Rueckgrat-Version": "0.57.0",
                                      "X-Rueckgrat-Platform": "android"})
    old = _headers(client, "bob")
    admin = _headers(client, "alice")
    assert client.get("/api/dashboard").status_code == 401
    with client.websocket_connect("/ws", headers=chat), client.websocket_connect("/ws", headers=old):
        answer = client.get("/api/dashboard", headers=admin)
        assert answer.status_code == 200
        clients = answer.json()["clients"]
        assert [(c["app"], c["username"], c["version"], c["platform"]) for c in clients] == [
            ("chat", "alice", "0.57.0", "android"), ("unknown", "bob", "", "unknown")]
        assert all(c["ip"] for c in clients)
    assert client.get("/api/dashboard", headers=admin).json()["clients"] == []


def test_a_signed_in_user_who_is_not_an_admin_cannot_see_the_clients(client):
    bob = _headers(client, "bob")
    assert client.get("/api/dashboard", headers=bob).status_code == 403
