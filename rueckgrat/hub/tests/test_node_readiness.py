"""runtime readiness (Stopped / Initialising / Ready) of paired nodes on the Hub Manager Dashboard"""
from __future__ import annotations

import re
import shutil
import subprocess

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.cluster import ClusterManager, ClusterRouter, StackRenderer
from app.cluster.dashboard_page import DashboardPage
from app.cluster.node_readiness import NodeReadiness
from app.utils.db import ChatDB
from app.utils.infrastructure import Infrastructure, WebSocketClientNode


class FakeInfrastructure:
    """answers node_connected() per node address, like the hub's websocket supervisor"""

    def __init__(self, connected: dict[str, bool]):
        self._connected = connected

    def node_connected(self, addresses: set[str]):
        for addr in addresses:
            if addr in self._connected:
                return self._connected[addr]
        return None


def _node(**kw) -> dict:
    node = {"node_id": "n1", "hostname": "rueckgrat.image", "ip": "192.168.2.50", "mode": "worker",
            "roles": ["image_gen", "tts"], "online": True,
            "containers": [{"name": "rueckgrat_node", "service": "node", "state": "running"}]}
    node.update(kw)
    return node


def test_ready_when_hub_is_connected_to_the_node():
    readiness = NodeReadiness(FakeInfrastructure({"192.168.2.50": True}))
    assert readiness.state_of(_node()) == "ready"


def test_initialising_while_node_runs_but_hub_is_not_connected_yet():
    readiness = NodeReadiness(FakeInfrastructure({"192.168.2.50": False}))
    assert readiness.state_of(_node()) == "initialising"


def test_stopped_when_offline_or_node_container_not_running():
    readiness = NodeReadiness(FakeInfrastructure({"192.168.2.50": True}))
    assert readiness.state_of(_node(online=False)) == "stopped"
    assert readiness.state_of(_node(containers=[{"name": "rueckgrat_node", "state": "exited"}])) == "stopped"
    assert readiness.state_of(_node(containers=[{"name": "rueckgrat_llama_server", "state": "running"}])) == "stopped"


def test_initialising_while_node_container_starts_or_is_not_reported_yet():
    readiness = NodeReadiness(FakeInfrastructure({"192.168.2.50": False}))
    assert readiness.state_of(_node(containers=[{"name": "rueckgrat_node", "state": "restarting"}])) == "initialising"
    assert readiness.state_of(_node(containers=[])) == "initialising"


def test_gateway_without_node_container_is_ready_when_its_containers_run():
    readiness = NodeReadiness(FakeInfrastructure({}))
    gateway = _node(hostname="rueckgrat.gateway", roles=["cloudflare"],
                    containers=[{"name": "rueckgrat_cloudflared", "service": "cloudflared", "state": "running"}])
    assert readiness.state_of(gateway) == "ready"
    gateway["containers"][0]["state"] = "exited"
    assert readiness.state_of(gateway) == "stopped"
    gateway["online"] = False
    assert readiness.state_of(gateway) == "stopped"


def test_hub_host_node_is_matched_by_host_docker_internal():
    readiness = NodeReadiness(FakeInfrastructure({"host.docker.internal": False}))
    hub_node = _node(hostname="devbox", ip="192.168.2.39", mode="hub", roles=["hub", "llama"])
    assert readiness.state_of(hub_node) == "initialising"
    assert NodeReadiness(FakeInfrastructure({"host.docker.internal": True})).state_of(hub_node) == "ready"


def test_without_infrastructure_a_running_node_counts_as_ready():
    assert NodeReadiness(None).state_of(_node()) == "ready"


def _infrastructure(live: bool, connections: dict[str, bool]) -> Infrastructure:
    infra = Infrastructure.__new__(Infrastructure)
    infra._live = live
    infra.nodes = []
    for addr, connected in connections.items():
        node = WebSocketClientNode.__new__(WebSocketClientNode)
        node.addr = addr
        node.is_connected = lambda connected=connected: connected
        infra.nodes.append(node)
    return infra


def test_infrastructure_node_connected_matches_addresses():
    infra = _infrastructure(True, {"host.docker.internal": True, "192.168.2.50": False})
    assert infra.node_connected({"192.168.2.39", "DevBox", "host.docker.internal"}) is True
    assert infra.node_connected({"192.168.2.50"}) is False
    assert infra.node_connected({"192.168.2.99"}) is None
    assert _infrastructure(False, {"192.168.2.50": True}).node_connected({"192.168.2.50"}) is None


@pytest.fixture
def manager(tmp_path):
    return ClusterManager(ChatDB(str(tmp_path / "cluster.db")), renderer=StackRenderer())


def test_dashboard_and_cluster_nodes_api_include_runtime_state(manager):
    app = FastAPI()
    app.include_router(ClusterRouter(lambda: manager, lambda: "martin").get_router())
    client = TestClient(app)
    for path in ("/api/dashboard", "/api/cluster/nodes"):
        res = client.get(path)
        assert res.status_code == 200, (path, res.text)
        assert all("runtime_state" in n for n in res.json()["nodes"])


def test_dashboard_and_cluster_pages_render_runtime_badge(tmp_path):
    from app.cluster.cluster_page import ClusterPage
    gjs = shutil.which("gjs")
    for page in (DashboardPage(), ClusterPage()):
        html = page.render()
        assert "function renderNodeStackLine(n, withCancel)" in html
        assert "renderNodeStackLine(n, " in html.split("function renderNodeStackLine(n, withCancel)", 1)[1]
        for key in ("nodes.runtime_stopped", "nodes.runtime_initialising", "nodes.runtime_ready"):
            assert key in html
        if gjs:
            for i, script in enumerate(re.findall(r"<script>(.*?)</script>", html, re.S)):
                path = tmp_path / f"page_{i}.js"
                path.write_text(script)
                check = subprocess.run(
                    [gjs, "-c", "new Function(new TextDecoder().decode(imports.gi.GLib.file_get_contents('"
                         + str(path) + "')[1]));"],
                    capture_output=True, text=True, timeout=20,
                )
                assert check.returncode == 0 and "SyntaxError" not in check.stderr, check.stderr


def _stack_lines(tmp_path, page_html):
    """render the Stack line of a deployed node for each runtime state, via gjs"""
    import json
    gjs = shutil.which("gjs")
    if not gjs:
        pytest.skip("gjs not installed")
    scripts = "\n".join(re.findall(r"<script>(.*?)</script>", page_html, re.S))
    start = scripts.index("const SELF_UPDATE_ERROR_PREFIX")
    end = scripts.index("function infoHintHtml")
    end = scripts.index("\n}\n", end) + 3
    catalog_start = scripts.index("const RG_I18N = ") + len("const RG_I18N = ")
    catalog = scripts[catalog_start:scripts.index("\n", catalog_start)].rstrip(";")
    calls = r"""
const base = { node_id: "devbox", online: true, synced: true, deploy_status: "Synced", deploy: {} };
const out = {};
for (const state of ["initialising", "ready", "stopped"]) {
  out[state] = renderNodeStackLine({ ...base, runtime_state: state }, false);
}
out.offline = renderNodeStackLine({ ...base, online: false, runtime_state: "stopped" }, false);
out.building = renderNodeStackLine({ ...base, synced: false, deploy_status: "Building", runtime_state: "initialising" }, false);
print(JSON.stringify(out));
"""
    harness = (
        "const RG_I18N = " + catalog + ";\nconst RG_LANG = 'en';\n"
        "function tr(key, vars) { let s = RG_I18N[key] || key; if (vars) for (const k of Object.keys(vars))"
        " s = s.replaceAll('{' + k + '}', String(vars[k])); return s; }\n"
        "function escapeHtml(s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;')"
        ".replace(/>/g, '&gt;').replace(/\"/g, '&quot;'); }\n"
        + scripts[start:end] + "\n" + calls
    )
    path = tmp_path / "stack_lines.js"
    path.write_text(harness)
    run = subprocess.run([gjs, str(path)], capture_output=True, text=True, timeout=20)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def test_stack_dot_is_amber_while_deployed_node_is_initialising(tmp_path):
    from app.cluster.cluster_page import ClusterPage
    for page in (DashboardPage(), ClusterPage()):
        out = _stack_lines(tmp_path, page.render())
        init = out["initialising"]
        assert "Deployed" in init and "Initialising" in init
        assert "dot-warn" in init and "dot-ok" not in init
        assert "dot-warn" in out["stopped"] and "dot-ok" not in out["stopped"]
        assert "dot-ok" in out["ready"] and "dot-warn" not in out["ready"]
        assert "dot-off" in out["offline"] and "dot-warn" not in out["offline"]
        assert "dot-warn" in out["building"]
