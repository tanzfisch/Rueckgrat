from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from app.cluster import AgentClientError, ClusterManager, ClusterRouter, StackRenderer
from app.utils.db import ChatDB


class FakeAgentClient:
    """In-memory stand-in for AgentClient supporting probe, pair, and fetch_source_tarball."""

    def __init__(self) -> None:
        self.probes: dict[str, dict] = {}
        self.tarball_calls: list[tuple[str, str, str, str]] = []
        self.tarball_bytes: bytes = b"\x1f\x8b\x08\x00fake-gzip-tarball-payload"
        self.tarball_error: str | None = None

    def probe(self, agent_url: str) -> dict:
        key = agent_url.rstrip("/")
        if key not in self.probes:
            raise AgentClientError(f"Unreachable host: {agent_url}")
        return dict(self.probes[key])

    def pair(self, agent_url: str, expected_fingerprint: str, payload: dict) -> dict:
        return {"ok": True}

    def fetch_source_tarball(
        self,
        agent_url: str,
        auth_token: str,
        cert_fingerprint: str,
        path: str,
    ) -> bytes:
        self.tarball_calls.append((agent_url, auth_token, cert_fingerprint, path))
        if self.tarball_error:
            raise AgentClientError(self.tarball_error)
        return self.tarball_bytes


@pytest.fixture
def db(tmp_path):
    return ChatDB(str(tmp_path / "cluster_local_src.db"))


@pytest.fixture
def fake_agent():
    agent = FakeAgentClient()
    agent.probes["https://192.168.2.39:8443"] = {
        "node_id": "hub-node-1",
        "hostname": "hub-box",
        "agent_version": "0.51.1",
        "mode": "unpaired",
        "cert_fingerprint": "11" * 32,
        "agent_url": "https://192.168.2.39:8443",
        "hardware": {"cpu_cores": 8, "memory_total_mb": 32768, "disk_free_mb": 200000, "gpus": []},
    }
    agent.probes["https://192.168.2.177:8443"] = {
        "node_id": "dev-worker-1",
        "hostname": "dev-box",
        "agent_version": "0.51.1",
        "mode": "unpaired",
        "cert_fingerprint": "22" * 32,
        "agent_url": "https://192.168.2.177:8443",
        "hardware": {"cpu_cores": 16, "memory_total_mb": 65536, "disk_free_mb": 500000, "gpus": []},
    }
    return agent


@pytest.fixture
def manager(db, fake_agent):
    mgr = ClusterManager(db, renderer=StackRenderer(), agent_client=fake_agent)
    # Seed a hub node and a worker node directly with known tokens & URLs
    with db.get_connection() as conn:
        conn.execute("DELETE FROM cluster_nodes")
        conn.execute(
            "INSERT INTO cluster_nodes "
            "(node_id, hostname, agent_url, cert_fingerprint, auth_token, mode, cluster_name, roles_json, gpu_backend, desired_revision, applied_revision) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("hub-node-1", "hub-box", "https://192.168.2.39:8443", "11" * 32, "hub-agent-tok", "hub", "production", '["hub"]', "cpu", "rev-1", "rev-1"),
        )
        conn.execute(
            "INSERT INTO cluster_nodes "
            "(node_id, hostname, agent_url, cert_fingerprint, auth_token, mode, cluster_name, roles_json, gpu_backend, desired_revision, applied_revision) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("dev-worker-1", "dev-box", "https://192.168.2.177:8443", "22" * 32, "worker-agent-tok", "worker", "production", '["llama"]', "cpu", "rev-1", "rev-1"),
        )
        conn.commit()
    mgr.update_settings(hub_url="https://192.168.2.39", bump_affected=False)
    return mgr


@pytest.fixture
def client(manager):
    app = FastAPI()

    def fake_user(request: Request) -> str:
        auth = request.headers.get("authorization")
        if auth == "Bearer non-admin-jwt":
            raise HTTPException(status_code=403, detail="Forbidden")
        if auth != "Bearer admin-jwt":
            raise HTTPException(status_code=401, detail="Unauthorized")
        return "martin"

    app.include_router(ClusterRouter(lambda: manager, fake_user).get_router())
    return TestClient(app)


ADMIN = {"Authorization": "Bearer admin-jwt"}
NON_ADMIN = {"Authorization": "Bearer non-admin-jwt"}


def test_local_source_settings_auth_and_save_clear(client):
    # Unauthenticated -> 401
    assert client.put("/api/cluster/settings", json={"local_source_dir": "/tmp/rg"}).status_code == 401
    # Non-admin -> 403
    assert client.put("/api/cluster/settings", headers=NON_ADMIN, json={"local_source_dir": "/tmp/rg"}).status_code == 403

    # Admin saves local source node & dir
    res = client.put(
        "/api/cluster/settings",
        headers=ADMIN,
        json={
            "local_source_node_id": "dev-worker-1",
            "local_source_dir": "/home/martin/dev/Rueckgrat",
            "defer_deploy": True,
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["local_source_node_id"] == "dev-worker-1"
    assert data["local_source_dir"] == "/home/martin/dev/Rueckgrat"

    # Admin clears local_source_dir
    res2 = client.put(
        "/api/cluster/settings",
        headers=ADMIN,
        json={"local_source_dir": "", "defer_deploy": True},
    )
    assert res2.status_code == 200
    assert res2.json()["local_source_dir"] == ""


def test_deploy_from_worker_local_dir_distributes_to_all_nodes(client, manager, fake_agent):
    # Configure worker node as the local source host
    res = client.put(
        "/api/cluster/settings",
        headers=ADMIN,
        json={
            "local_source_node_id": "dev-worker-1",
            "local_source_dir": "/home/martin/dev/Rueckgrat",
            "defer_deploy": True,
        },
    )
    assert res.status_code == 200

    # Apply & Deploy with unchanged roles
    apply_res = client.post(
        "/api/cluster/plan/apply",
        headers=ADMIN,
        json={"role_assignments": {"llama": "dev-worker-1"}},
    )
    assert apply_res.status_code == 200
    body = apply_res.json()
    assert body["local_source"]["node_id"] == "dev-worker-1"
    assert body["local_source"]["path"] == "/home/martin/dev/Rueckgrat"

    # Agent client fetched from the worker node (not hub)
    assert len(fake_agent.tarball_calls) == 1
    assert fake_agent.tarball_calls[0] == (
        "https://192.168.2.177:8443",
        "worker-agent-tok",
        "22" * 32,
        "/home/martin/dev/Rueckgrat",
    )

    # Both hub and worker nodes were bumped
    updated_ids = {n["node_id"] for n in body["updated_nodes"]}
    assert updated_ids == {"hub-node-1", "dev-worker-1"}

    expected_sha = hashlib.sha256(fake_agent.tarball_bytes).hexdigest()

    # Heartbeat from both hub and worker receives the Hub-served local tarball URL + SHA-256
    tokens = set()
    for node_id, tok in (("hub-node-1", "hub-agent-tok"), ("dev-worker-1", "worker-agent-tok")):
        hb = client.post(
            "/api/cluster/heartbeat",
            headers={"Authorization": f"Bearer {tok}"},
            json={"node_id": node_id, "applied_revision": "rev-1"},
        )
        assert hb.status_code == 200
        stack = hb.json()["desired_stack"]
        assert stack["source_url"].startswith(f"{manager.resolve_hub_url(manager.get_settings())}/api/cluster/local-source/")
        assert stack["source_sha256"] == expected_sha
        tokens.add(stack["source_url"].rsplit("/", 1)[-1])

    assert len(tokens) == 1
    served_token = next(iter(tokens))

    # Downloading with the valid token works without admin JWT
    dl = client.get(f"/api/cluster/local-source/{served_token}")
    assert dl.status_code == 200
    assert dl.headers["content-type"] == "application/gzip"
    assert dl.content == fake_agent.tarball_bytes

    # Unknown token returns 404
    assert client.get("/api/cluster/local-source/not-a-real-token").status_code == 404

    # Expired token returns 404 and removes temp file
    with manager._lock:
        _exp, archive_path, sha = manager._local_source_archives[served_token]
        manager._local_source_archives[served_token] = (time.monotonic() - 1.0, archive_path, sha)
    assert client.get(f"/api/cluster/local-source/{served_token}").status_code == 404
    assert not archive_path.exists()


def test_deploy_defaults_to_hub_node_and_falls_back_when_cleared(client, manager, fake_agent):
    # Empty local_source_node_id defaults to hub node
    client.put(
        "/api/cluster/settings",
        headers=ADMIN,
        json={"local_source_node_id": "", "local_source_dir": "/srv/Rueckgrat", "defer_deploy": True},
    )
    apply_res = client.post(
        "/api/cluster/plan/apply",
        headers=ADMIN,
        json={"role_assignments": {"llama": "dev-worker-1"}},
    )
    assert apply_res.status_code == 200
    assert fake_agent.tarball_calls[-1][0] == "https://192.168.2.39:8443"

    # Clearing local_source_dir falls back to default_source_url
    client.put(
        "/api/cluster/settings",
        headers=ADMIN,
        json={"local_source_dir": "", "defer_deploy": True},
    )
    apply_res2 = client.post(
        "/api/cluster/plan/apply",
        headers=ADMIN,
        json={"role_assignments": {"llama": "dev-worker-1"}},
    )
    assert apply_res2.status_code == 200
    assert "local_source" not in apply_res2.json()

    hb = client.post(
        "/api/cluster/heartbeat",
        headers={"Authorization": "Bearer worker-agent-tok"},
        json={"node_id": "dev-worker-1", "applied_revision": "rev-1"},
    )
    assert hb.status_code == 200
    assert hb.json()["desired_stack"]["source_url"] == StackRenderer.DEFAULT_SOURCE_URL


def test_deploy_fails_cleanly_when_agent_packing_fails(client, manager, fake_agent):
    fake_agent.tarball_error = "Agent failed to pack local source (400): not a Rueckgrat checkout"
    client.put(
        "/api/cluster/settings",
        headers=ADMIN,
        json={"local_source_node_id": "dev-worker-1", "local_source_dir": "/tmp/not-rg", "defer_deploy": True},
    )
    before_revs = {n["node_id"]: n["desired_revision"] for n in manager.list_nodes()}
    res = client.post(
        "/api/cluster/plan/apply",
        headers=ADMIN,
        json={"role_assignments": {"llama": "dev-worker-1"}},
    )
    assert res.status_code == 502
    assert "not a Rueckgrat checkout" in res.json()["detail"]
    # No node revisions were bumped on failure
    after_revs = {n["node_id"]: n["desired_revision"] for n in manager.list_nodes()}
    assert after_revs == before_revs


def test_cluster_page_has_local_source_controls_and_valid_js(client, tmp_path):
    res = client.get("/cluster")
    assert res.status_code == 200
    html = res.text
    assert 'id="setLocalSourceNodeId"' in html
    assert 'id="setLocalSourceDir"' in html
    assert 'id="clearLocalSourceBtn"' in html
    assert 'id="localSourceBadge"' in html

    scripts = re.findall(r"<script[^>]*>(.*?)<\/script>", html, flags=re.S)
    assert scripts, "Expected inline script in /cluster page"
    gjs = shutil.which("gjs")
    if gjs:
        js_file = tmp_path / "cluster_page.js"
        js_file.write_text("\n;\n".join(scripts), encoding="utf-8")
        proc = subprocess.run(
            [gjs, "-c", f"new Function({repr(js_file.read_text(encoding='utf-8'))});"],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, f"gjs syntax check failed:\n{proc.stderr}"
