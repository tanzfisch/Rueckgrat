"""Agent updates are offered and handed out only once the release binaries are downloadable, and a queued
update whose download keeps failing for a transient reason is shown as retrying until the Hub gives up."""
from __future__ import annotations

import json
import time

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from app.cluster import ClusterManager, ClusterRouter, StackRenderer
from app.cluster.update_checker import UpdateChecker
from app.utils.db import ChatDB

ADMIN = {"Authorization": "Bearer admin-jwt"}
URL = "https://github.com/tanzfisch/Rueckgrat/releases/download/v0.51.1/rueckgrat-agent-linux-x86_64"
FORBIDDEN = "Self-update failed: Failed to download agent update (HTTP 403)"
NOT_FOUND = "Self-update failed: Failed to download agent update (HTTP 404)"


class Probe:
    def __init__(self) -> None:
        self.ok = True
        self.calls = 0

    def __call__(self, url: str) -> bool:
        self.calls += 1
        return self.ok


@pytest.fixture
def db(tmp_path):
    return ChatDB(str(tmp_path / "binaries.db"))


@pytest.fixture
def manager(db):
    mgr = ClusterManager(db, renderer=StackRenderer())
    with db.get_connection() as conn:
        conn.execute("DELETE FROM cluster_nodes")
        for nid, host, mode, ver in (("hub-1", "hub-box", "hub", "0.51.1"), ("w-1", "worker-box", "worker", "0.50.2")):
            conn.execute(
                "INSERT INTO cluster_nodes (node_id, hostname, agent_url, cert_fingerprint, auth_token, mode, cluster_name, roles_json, agent_version) "
                "VALUES (?, ?, ?, ?, ?, ?, 'production', '[]', ?)",
                (nid, host, "https://10.0.0.1:8443", "11" * 32, "tok", mode, ver),
            )
        conn.commit()
    return mgr


@pytest.fixture
def probe(monkeypatch):
    p = Probe()
    monkeypatch.setattr(ClusterManager, "_probe_agent_binary", lambda self, url: p(url))
    monkeypatch.setattr(ClusterManager, "get_latest_agent_release_tag", lambda self: "v0.51.1")
    return p


@pytest.fixture
def client(manager):
    def fake_user(request: Request) -> str:
        if request.headers.get("authorization") != "Bearer admin-jwt":
            raise HTTPException(status_code=401, detail="Unauthorized")
        return "martin"

    with manager._db.get_connection() as conn:
        conn.execute("DELETE FROM users")
        conn.execute("INSERT INTO users (username, password, is_admin) VALUES ('martin', 'x', 1)")
        conn.commit()
    app = FastAPI()
    app.state.db = manager._db
    app.include_router(ClusterRouter(lambda: manager, fake_user).get_router())
    return TestClient(app)


def _set_pending(db, pending):
    with db.get_connection() as conn:
        conn.execute(
            "INSERT INTO cluster_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (ClusterManager.AGENT_UPDATE_PENDING_KEY, json.dumps(pending)),
        )
        conn.commit()


def _set_node(db, node_id, **fields):
    with db.get_connection() as conn:
        for key, value in fields.items():
            conn.execute(f"UPDATE cluster_nodes SET {key} = ? WHERE node_id = ?", (value, node_id))
        conn.commit()


def _checker(manager):
    checker = UpdateChecker(manager)
    checker._head = lambda url: {"etag": '"aaa"'}
    return checker


def test_release_not_offered_until_binary_downloadable(manager, probe):
    probe.ok = False
    agents = _checker(manager).refresh()["agents"]
    assert agents["status"] == "update_available"
    assert [n["node_id"] for n in agents["outdated_nodes"]] == ["w-1"]
    assert agents["binaries_downloadable"] is False
    probe.ok = True
    manager._agent_binary_probe_cache.clear()
    assert _checker(manager).refresh()["agents"]["binaries_downloadable"] is True


def test_probe_result_is_cached(manager, probe):
    probe.ok = False
    assert manager.is_agent_binary_downloadable(URL) is False
    assert manager.is_agent_binary_downloadable(URL) is False
    assert probe.calls == 1
    # after the short retry interval a failed probe is repeated
    manager._agent_binary_probe_cache[URL] = (time.monotonic() - ClusterManager.AGENT_BINARY_PROBE_RETRY_SECONDS - 1, False)
    probe.ok = True
    assert manager.is_agent_binary_downloadable(URL) is True
    assert probe.calls == 2


def test_queued_update_held_back_until_binary_downloadable(manager, db, probe, client):
    _set_pending(db, {"w-1": {"version": "0.51.1", "download_url": URL, "sha256": "ab" * 32}})
    probe.ok = False
    assert manager._take_pending_agent_update("w-1", "0.50.2") is None
    # still queued, and not marked as handed out
    assert manager._pending_agent_updates()["w-1"].get("delivered") is not True
    nodes = {n["node_id"]: n for n in client.get("/api/dashboard", headers=ADMIN).json()["nodes"]}
    assert nodes["w-1"]["agent_update_pending"] == "0.51.1"
    assert nodes["w-1"]["agent_update_waiting"] is True

    probe.ok = True
    manager._agent_binary_probe_cache.clear()
    directive = manager._take_pending_agent_update("w-1", "0.50.2")
    assert directive and directive["version"] == "0.51.1" and directive["download_url"] == URL
    nodes = {n["node_id"]: n for n in client.get("/api/dashboard", headers=ADMIN).json()["nodes"]}
    assert nodes["w-1"]["agent_update_waiting"] is False


def test_transient_failure_is_retrying_until_give_up(manager, db, probe, client):
    _set_pending(db, {"w-1": {"version": "0.51.1", "download_url": URL, "sha256": "ab" * 32, "delivered": True}})
    _set_node(db, "w-1", last_error=FORBIDDEN)
    # the heartbeat after the 403 hands the update out again
    assert manager._take_pending_agent_update("w-1", "0.50.2", FORBIDDEN) is not None
    assert manager.get_agent_update_retrying_node_ids() == {"w-1"}
    nodes = {n["node_id"]: n for n in client.get("/api/dashboard", headers=ADMIN).json()["nodes"]}
    assert nodes["w-1"]["agent_update_retrying"] is True
    assert nodes["w-1"]["agent_update_pending"] == "0.51.1"

    # transient failures for the whole retry window: the Hub gives up and the node shows as failed
    pending = manager._pending_agent_updates()
    pending["w-1"]["first_retry_failure_at"] = time.time() - ClusterManager.AGENT_UPDATE_RETRY_LIMIT_SECONDS - 1
    _set_pending(db, pending)
    assert manager._take_pending_agent_update("w-1", "0.50.2", FORBIDDEN) is None
    assert "w-1" not in manager._pending_agent_updates()
    nodes = {n["node_id"]: n for n in client.get("/api/dashboard", headers=ADMIN).json()["nodes"]}
    assert nodes["w-1"]["agent_update_pending"] == ""
    assert nodes["w-1"]["agent_update_retrying"] is False
    assert nodes["w-1"]["last_error"].startswith("Self-update failed:")


def test_non_retryable_failure_gives_up_immediately(manager, db, probe):
    _set_pending(db, {"w-1": {"version": "0.51.1", "download_url": URL, "sha256": "ab" * 32, "delivered": True}})
    assert manager._take_pending_agent_update("w-1", "0.50.2", NOT_FOUND) is None
    assert "w-1" not in manager._pending_agent_updates()
