
"""Node cards split Agent and Stack status, deploy logs live in the Logs page's Deploy source,
and the Dashboard Updates card follows the versions the nodes report now."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import time

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from app.cluster import ClusterManager, ClusterRouter, StackRenderer
from app.cluster.dashboard_page import DashboardPage
from app.cluster.update_checker import UpdateChecker
from app.utils.db import ChatDB

ADMIN = {"Authorization": "Bearer admin-jwt"}
ERR_403 = "Self-update failed: Failed to download agent update (HTTP 403)"


class FakeAgentClient:
    def __init__(self) -> None:
        self.pair_calls: list = []
        self.probes: dict = {}

    def probe(self, agent_url: str) -> dict:
        return dict(self.probes[agent_url.rstrip("/")])

    def pair(self, agent_url: str, expected_fingerprint: str, payload: dict) -> dict:
        self.pair_calls.append((agent_url, expected_fingerprint, dict(payload)))
        return {"ok": True}

    def fetch_node_logs(self, *args, **kwargs):
        return 200, {"entries": [], "services": []}


class Remote:
    def latest(self):
        return "v0.53.0"


@pytest.fixture
def db(tmp_path):
    return ChatDB(str(tmp_path / "node_cards.db"))


@pytest.fixture
def fake_agent():
    agent = FakeAgentClient()
    agent.probes["https://192.168.2.177:8443"] = {
        "node_id": "worker-gpu-1", "hostname": "gpu-box", "agent_version": "0.51.10", "mode": "unpaired",
        "cert_fingerprint": "aa" * 32, "agent_url": "https://192.168.2.177:8443", "hardware": {},
    }
    return agent


@pytest.fixture
def manager(db, fake_agent):
    return ClusterManager(db, renderer=StackRenderer(), agent_client=fake_agent)


@pytest.fixture
def client(manager):
    app = FastAPI()

    def fake_user(request: Request) -> str:
        if request.headers.get("authorization") != "Bearer admin-jwt":
            raise HTTPException(status_code=401, detail="Unauthorized")
        return "martin"

    app.include_router(ClusterRouter(lambda: manager, fake_user).get_router())
    return TestClient(app)


def _pair(manager, fake_agent):
    manager.pair_node("https://192.168.2.177:8443", "654321", hub_url="http://192.168.2.39:8000")
    return fake_agent.pair_calls[0][2]["auth_token"]


def _heartbeat(client, token, **payload):
    body = {"node_id": "worker-gpu-1", "agent_version": "0.51.10", "applied_revision": "", **payload}
    res = client.post("/api/cluster/heartbeat", headers={"Authorization": "Bearer " + token}, json=body)
    assert res.status_code == 200, res.text
    return res.json()


def _logs(client, query=""):
    res = client.get("/api/cluster/logs" + query, headers=ADMIN)
    assert res.status_code == 200, res.text
    return res.json()


def test_deploy_runs_are_kept_per_run_and_listed_in_the_deploy_source(client, manager, fake_agent):
    token = _pair(manager, fake_agent)
    start = int(time.time()) - 60
    _heartbeat(client, token, deploy={"state": "building", "target_revision": "rev-1", "message": "Building...",
                                      "started_at": start, "log_tail": ["#1 build", "#2 build"]})
    _heartbeat(client, token, deploy={"state": "done", "target_revision": "rev-1", "message": "Stack is running",
                                      "started_at": start, "log_tail": ["#1 build", "#2 build", "Started"]})
    # a later run is a new entry, the failed run keeps its error
    _heartbeat(client, token, deploy={"state": "failed", "target_revision": "rev-2", "message": "",
                                      "started_at": start + 30, "log_tail": ["extracting"],
                                      "error": "Failed to extract source archive"})
    data = _logs(client, "?service=deploy&since=7d")
    lines = [e["line"] for e in data["entries"]]
    assert lines == [
        "Deploy done (rev-1): Stack is running",
        "#1 build",
        "#2 build",
        "Started",
        "Deploy failed (rev-2)",
        "extracting",
        "Failed to extract source archive",
    ]
    assert all(e["service"] == "deploy" and e["node"] == "gpu-box" and e["ts"] for e in data["entries"])
    assert data["entries"][4]["level"] == "error" and data["entries"][-1]["level"] == "error"
    assert "deploy" in data["services"] and "agent-update" in data["services"]
    assert data["warnings"] == []
    assert _logs(client, "?service=deploy&node_id=other")["entries"] == []
    assert "Failed to extract source archive" in [e["line"] for e in _logs(client, "?service=deploy&level=error")["entries"]]


def test_agent_self_update_failures_are_recorded_once_in_logs(client, manager, fake_agent):
    token = _pair(manager, fake_agent)
    _heartbeat(client, token, last_error=ERR_403)
    _heartbeat(client, token, last_error=ERR_403)
    entries = _logs(client, "?service=agent-update&since=7d")["entries"]
    assert [e["line"] for e in entries] == [ERR_403]
    assert entries[0]["level"] == "error" and entries[0]["node_id"] == "worker-gpu-1"
    # clearing the error does not remove the history
    _heartbeat(client, token)
    assert len(_logs(client, "?service=agent-update&since=7d")["entries"]) == 1


def test_removed_node_loses_its_deploy_logs(client, manager, fake_agent):
    token = _pair(manager, fake_agent)
    _heartbeat(client, token, deploy={"state": "done", "started_at": int(time.time()), "log_tail": ["ok"]})
    assert _logs(client, "?service=deploy")["entries"]
    assert manager.remove_node("worker-gpu-1")
    assert _logs(client, "?service=deploy")["entries"] == []


def test_logs_page_reads_node_and_service_from_the_url(client):
    html = client.get("/logs").text
    assert "function applyLogQueryFromUrl()" in html
    assert "applyLogQueryFromUrl(); loadLogs();" in html
    assert 'tr("logs.service_deploy")' in html


def _card_functions(tmp_path, page_html, calls):
    gjs = shutil.which("gjs")
    if not gjs:
        pytest.skip("gjs not installed")
    scripts = "\n".join(re.findall(r"<script>(.*?)<\/script>", page_html, re.S))
    start = scripts.index("const SELF_UPDATE_ERROR_PREFIX")
    end = scripts.index("function renderNodeOtherError")
    end = scripts.index("\n}\n", end) + 3
    catalog_start = scripts.index("const RG_I18N = ") + len("const RG_I18N = ")
    catalog = scripts[catalog_start:scripts.index("\n", catalog_start)].rstrip(";")
    harness = (
        "const RG_I18N = " + catalog + ";\nconst RG_LANG = 'en';\n"
        "function tr(key, vars) { let s = RG_I18N[key] || key; if (vars) for (const k of Object.keys(vars))"
        " s = s.replaceAll('{' + k + '}', String(vars[k])); return s; }\n"
        "function escapeHtml(s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;')"
        ".replace(/>/g, '&gt;').replace(/\"/g, '&quot;'); }\n"
        + scripts[start:end] + "\n" + calls
    )
    path = tmp_path / "cards.js"
    path.write_text(harness)
    run = subprocess.run([gjs, str(path)], capture_output=True, text=True, timeout=20)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


CARD_CALLS = r"""
const n = {
  node_id: "devbox", hostname: "devbox", online: true, agent_version: "0.51.10",
  last_error: "Self-update failed: Failed to download agent update (HTTP 403)",
  last_error_at: "2026-12-24T19:41:00+00:00", deploy_status: "Building",
  deploy: { state: "building", message: "Building and starting containers...", started_at: 0 },
  containers: [{ name: "rueckgrat_caddy", state: "running" }, { name: "llama", state: "exited" }],
};
const queued = { ...n, last_error: "", agent_update_pending: "0.53.0" };
const stackFailed = { ...n, last_error: "", deploy_status: "Failed", deploy: { state: "failed", error: "gzip: stdin has more than one entry" } };
const other = { ...n, last_error: "Disk full" };
print(JSON.stringify({
  agent: renderNodeAgentLine(n),
  stack: renderNodeStackLine(n, false),
  queued: renderNodeAgentLine(queued),
  stackFailed: renderNodeStackLine(stackFailed, true),
  containers: fmtNodeContainers(n.containers),
  otherSelf: renderNodeOtherError(n),
  other: renderNodeOtherError(other),
}));
"""


@pytest.mark.parametrize("path", ["/dashboard", "/cluster"])
def test_node_card_agent_failed_while_stack_builds(client, tmp_path, path):
    out = _card_functions(tmp_path, client.get(path).text, CARD_CALLS)
    agent = out["agent"]
    assert ">Agent<" in agent and "v0.51.10" in agent and "dot-err" in agent
    assert "Update failed: Failed to download agent update (HTTP 403)" in agent
    assert "(at " in agent
    assert 'href="/logs?node_id=devbox&service=agent-update&since=7d"' in agent
    stack = out["stack"]
    assert ">Stack<" in stack and ">Building<" in stack and "dot-warn" in stack
    assert "Update failed" not in stack and "deploy-bar" in stack
    assert "update to v0.53.0 queued" in out["queued"] and "dot-warn" in out["queued"]
    failed = out["stackFailed"]
    assert "Deploy failed" in failed and "gzip: stdin has more than one entry" in failed
    assert 'href="/logs?node_id=devbox&service=deploy&since=7d"' in failed and "View log" in failed
    assert ">1 / 2 containers<" in out["containers"]
    assert 'title="rueckgrat_caddy: running · llama: exited"' in out["containers"]
    # a self-update error belongs to the Agent line; other errors keep their own line
    assert out["otherSelf"] == ""
    assert "Last error: Disk full" in out["other"]


def _updates_checker(manager, monkeypatch, remote):
    checker = UpdateChecker(manager, lambda: False)
    monkeypatch.setattr(manager, "get_latest_agent_release_tag", remote.latest)
    monkeypatch.setattr(ClusterManager, "_latest_release_tag", lambda self, arch: remote.latest())
    return checker


def test_cached_outdated_agents_follow_versions_nodes_report_now(manager, db, monkeypatch):
    remote = Remote()
    checker = _updates_checker(manager, monkeypatch, remote)
    with db.get_connection() as conn:
        for nid in ("hub-1", "w-1"):
            conn.execute("INSERT INTO cluster_nodes (node_id, hostname, auth_token, mode, agent_version) VALUES (?, ?, 'tok', 'worker', '0.52.0')", (nid, nid))
        conn.commit()
    first = checker.refresh()["agents"]
    assert first["status"] == "update_available" and len(first["outdated_nodes"]) == 2
    # the nodes update before the next GitHub check: the cached verdict is recomputed
    with db.get_connection() as conn:
        conn.execute("UPDATE cluster_nodes SET agent_version = '0.53.0'")
        conn.commit()
    cached = checker.get_cached()["agents"]
    assert cached["outdated_nodes"] == []
    assert cached["status"] == "up_to_date"


def test_agent_update_is_not_queued_for_nodes_already_on_the_target(client, manager, db, monkeypatch):
    monkeypatch.setattr(ClusterManager, "_latest_release_tag", lambda self, arch: "v0.53.0")
    monkeypatch.setattr(ClusterManager, "resolve_agent_release", lambda self, arch, tag="latest", cache=None: {
        "version": "0.53.0", "download_url": "https://example.invalid/agent", "sha256": "ab" * 32})
    with db.get_connection() as conn:
        conn.execute("INSERT INTO cluster_nodes (node_id, hostname, auth_token, mode, agent_version) VALUES ('a', 'a-box', 'tok', 'worker', '0.53.0')")
        conn.execute("INSERT INTO cluster_nodes (node_id, hostname, auth_token, mode, agent_version) VALUES ('b', 'b-box', 'tok', 'worker', 'v0.52.0')")
        conn.execute("INSERT INTO cluster_nodes (node_id, hostname, auth_token, mode, agent_version) VALUES ('c', 'c-box', 'tok', 'worker', '0.54.0')")
        conn.commit()
    res = client.post("/api/cluster/agents/update", headers=ADMIN, json={})
    assert res.status_code == 200, res.text
    assert [n["node_id"] for n in res.json()["nodes"]] == ["b"]

