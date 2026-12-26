"""Dashboard "Clients online": the hub keeps each open /ws connection with the identifying string the app sent."""
from __future__ import annotations

import time

from collections import Counter

import pytest
from fastapi.testclient import TestClient

import app.main as hub
from app.cluster import ClusterManager
from app.cluster.online_clients import OnlineClients
from app.utils.db import ChatDB

CHAT = "Chat 0.58.0 | Linux (Debian 13) | devbox"
SURV = "Surveillance 0.58.0 | Linux (Debian 13) | devbox"


def test_the_ident_string_is_stored_verbatim_and_older_apps_are_unknown():
    assert OnlineClients.ident({"x-rueckgrat-client": CHAT}) == CHAT
    assert OnlineClients.ident({"x-rueckgrat-client": "  " + SURV + " "}) == SURV
    # nothing is interpreted: whatever the app wrote is kept
    assert OnlineClients.ident({"x-rueckgrat-client": "<b>toaster</b>"}) == "<b>toaster</b>"
    assert OnlineClients.ident({}) == "unknown"
    assert OnlineClients.ident({"x-rueckgrat-app": "chat"}) == "unknown"
    assert len(OnlineClients.ident({"x-rueckgrat-client": "x" * 500})) == OnlineClients.MAX_LENGTH


def test_two_connections_from_one_ip_are_two_entries_in_connection_order():
    clients = OnlineClients()
    chat = clients.connect("martin", {"x-rueckgrat-client": CHAT}, "192.168.2.39")
    surv = clients.connect("martin", {"x-rueckgrat-client": SURV}, "192.168.2.39")
    old = clients.connect("martin", {}, "192.168.2.177")
    listed = clients.list()
    assert [(c["client"], c["ip"]) for c in listed] == [
        (CHAT, "192.168.2.39"), (SURV, "192.168.2.39"), ("unknown", "192.168.2.177")]
    assert listed[0]["connected_since"].endswith("+00:00")
    clients.disconnect(surv)
    assert [c["client"] for c in clients.list()] == [CHAT, "unknown"]
    clients.seen(chat)
    clients.seen(old)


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
    chat = _headers(client, "alice", **{"X-Rueckgrat-Client": CHAT})
    surv = _headers(client, "alice", **{"X-Rueckgrat-Client": SURV})
    old = _headers(client, "bob")
    admin = _headers(client, "alice")
    assert client.get("/api/dashboard").status_code == 401
    with client.websocket_connect("/ws", headers=chat), client.websocket_connect("/ws", headers=surv), \
            client.websocket_connect("/ws", headers=old):
        answer = client.get("/api/dashboard", headers=admin)
        assert answer.status_code == 200
        clients = answer.json()["clients"]
        assert [(c["client"], c["username"]) for c in clients] == [(CHAT, "alice"), (SURV, "alice"), ("unknown", "bob")]
        assert all(c["ip"] for c in clients)
    assert client.get("/api/dashboard", headers=admin).json()["clients"] == []


def test_a_signed_in_user_who_is_not_an_admin_cannot_see_the_clients(client):
    bob = _headers(client, "bob")
    assert client.get("/api/dashboard", headers=bob).status_code == 403
