"""start/stop of single stack containers from Hub Management, and the degraded state of a node whose
deployed stack has a stopped container"""
from __future__ import annotations

import json
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.cluster import ClusterManager, ClusterRouter, StackRenderer
from app.cluster.cluster_manager import ClusterError
from app.cluster.node_readiness import NodeReadiness
from app.utils.db import ChatDB


NODE = "n1"
TOKEN = "node-token"


def _containers(llama_state="running"):
    return [
        {"name": "rueckgrat_node", "service": "node", "state": "running"},
        {"name": "rueckgrat_llama", "service": "llama", "state": llama_state},
    ]


class _Connected:
    def node_connected(self, addresses):
        return True


class _Status:
    nodes: list = []


class _Infra(_Connected):
    def get_status(self):
        return _Status()

    def capabilities(self):
        return {}

    def expected(self):
        return []


class _Manager(ClusterManager):
    """the nodes as list_nodes() reports them, set by the test"""

    def __init__(self, db, nodes):
        super().__init__(db, renderer=StackRenderer())
        self._test_nodes = nodes

    def list_nodes(self):
        return [dict(n) for n in self._test_nodes]


class _Router(ClusterRouter):
    def _get_admin_user(self):
        return lambda: "martin"


@pytest.fixture
def manager(tmp_path):
    mgr = ClusterManager(ChatDB(str(tmp_path / "cluster.db")), renderer=StackRenderer())
    with mgr._db.get_connection() as conn:
        conn.execute(
            "INSERT INTO cluster_nodes (node_id, hostname, agent_url, cert_fingerprint, auth_token, mode, roles_json, "
            "desired_revision, applied_revision, containers_json) VALUES (?, 'devbox', 'https://192.168.2.39:8443', '', ?, "
            "'worker', '[\"llama\"]', 'rev-1', 'rev-1', ?)",
            (NODE, TOKEN, json.dumps(_containers())),
        )
        conn.commit()
    return mgr


def _heartbeat(mgr, containers):
    return mgr.record_heartbeat(NODE, TOKEN, {"applied_revision": "rev-1", "containers": containers})


def test_stop_is_handed_to_the_agent_until_the_container_reports_stopped(manager):
    manager.request_container_action(NODE, "llama", "stop")
    response = _heartbeat(manager, _containers("running"))
    assert response["container_commands"] == [{"service": "llama", "action": "stop"}]
    # still running: sent again (a lost response does not lose the command)
    assert _heartbeat(manager, _containers("running"))["container_commands"] == [{"service": "llama", "action": "stop"}]
    assert manager.list_nodes()[0]["container_commands"] == [{"service": "llama", "action": "stop"}]
    # stopped: done, no longer sent
    assert "container_commands" not in _heartbeat(manager, _containers("exited"))
    assert manager.list_nodes()[0]["container_commands"] == []


def test_start_is_done_once_the_container_runs(manager):
    _heartbeat(manager, _containers("exited"))
    manager.request_container_action(NODE, "llama", "start")
    assert _heartbeat(manager, _containers("exited"))["container_commands"] == [{"service": "llama", "action": "start"}]
    assert "container_commands" not in _heartbeat(manager, _containers("running"))


def test_newer_request_replaces_the_older_one_and_commands_expire(manager):
    manager.request_container_action(NODE, "llama", "stop")
    manager.request_container_action(NODE, "llama", "start")
    assert _heartbeat(manager, _containers("exited"))["container_commands"] == [{"service": "llama", "action": "start"}]
    with manager._db.get_connection() as conn:
        old = [{"service": "llama", "action": "start",
                "requested_at": time.time() - ClusterManager.CONTAINER_COMMAND_TTL_SECONDS - 1}]
        conn.execute("UPDATE cluster_nodes SET container_commands_json = ? WHERE node_id = ?", (json.dumps(old), NODE))
        conn.commit()
    assert "container_commands" not in _heartbeat(manager, _containers("exited"))


def test_unknown_node_container_or_action_is_rejected(manager):
    with pytest.raises(ClusterError) as exc:
        manager.request_container_action("nope", "llama", "stop")
    assert exc.value.get_status_code() == 404
    with pytest.raises(ClusterError) as exc:
        manager.request_container_action(NODE, "other", "stop")
    assert exc.value.get_status_code() == 404
    with pytest.raises(ClusterError) as exc:
        manager.request_container_action(NODE, "llama", "restart")
    assert exc.value.get_status_code() == 400


def test_container_action_endpoint(manager):
    app = FastAPI()
    app.include_router(_Router(lambda: manager, lambda: "martin").get_router())
    client = TestClient(app)
    res = client.post(f"/api/cluster/nodes/{NODE}/containers/llama/stop")
    assert res.status_code == 200, res.text
    assert res.json()["action"] == "stop"
    assert _heartbeat(manager, _containers())["container_commands"] == [{"service": "llama", "action": "stop"}]
    assert client.post(f"/api/cluster/nodes/{NODE}/containers/llama/restart").status_code == 400
    assert client.post("/api/cluster/nodes/unknown/containers/llama/stop").status_code == 404


def _deployed_node(llama_state):
    return {"node_id": NODE, "hostname": "devbox", "ip": "192.168.2.39", "mode": "worker", "roles": ["llama"],
            "online": True, "synced": True, "deploy_status": "Synced", "containers": _containers(llama_state)}


def test_deployed_node_with_a_stopped_container_is_degraded():
    readiness = NodeReadiness(_Connected())
    assert readiness.state_of(_deployed_node("running")) == "ready"
    node = _deployed_node("exited")
    assert readiness.state_of(node) == "degraded"
    node["runtime_state"] = "degraded"
    assert NodeReadiness.is_degraded(node)
    # a container that is starting again is not degraded
    assert readiness.state_of(_deployed_node("restarting")) == "ready"
    # while a deploy runs, containers come and go
    building = _deployed_node("exited")
    building["deploy_status"] = "Building"
    assert readiness.state_of(building) == "ready"
    # an offline node stays stopped
    offline = _deployed_node("exited")
    offline["online"] = False
    assert readiness.state_of(offline) == "stopped"


def test_dashboard_hub_status_is_degraded_when_a_node_is_degraded(tmp_path):
    db = ChatDB(str(tmp_path / "dash.db"))
    for llama_state, expected in (("running", "ok"), ("exited", "degraded")):
        mgr = _Manager(db, [_deployed_node(llama_state)])
        app = FastAPI()
        app.state.infrastructure = _Infra()
        app.include_router(_Router(lambda: mgr, lambda: "martin").get_router())
        data = TestClient(app).get("/api/dashboard").json()
        assert data["nodes"][0]["runtime_state"] == ("ready" if llama_state == "running" else "degraded")
        assert data["hub"]["status"] == expected
