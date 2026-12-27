"""#245 Unit & integration tests for remote/multi-node agent sandboxes (spread per contact)."""
from __future__ import annotations

import io
import json
import subprocess
import tarfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

from app.cluster.cluster_planner import ClusterPlanner
from app.cluster.stack_renderer import StackRenderer
from app.utils.db import ChatDB
from app.utils.infrastructure import Infrastructure, WebSocketClientNode
from app.utils.sandbox_container import SandboxContainer
from app.utils.sandbox_smb import SandboxSmb
from app.utils.sandbox_volume import SandboxVolume
from app.utils.storage_retention import SandboxStorage, StorageLimit


def _make_infra(nodes: list[WebSocketClientNode]) -> Infrastructure:
    infra = Infrastructure.__new__(Infrastructure)
    infra.nodes = list(nodes)
    infra.node_by_type = {"sandbox": nodes[0]} if nodes else {}
    infra._sandbox_nodes = list(nodes)
    return infra


@pytest.fixture(autouse=True)
def _reset_sandbox_router():
    SandboxVolume.reset_router()
    yield
    SandboxVolume.reset_router()


# ---------------------------------------------------------------- 1. Multi-node placement & persistence


def test_contacts_spread_across_multiple_sandbox_nodes_and_stay_pinned(tmp_path):
    db = ChatDB(str(tmp_path / "hub.db"))
    assert db.create_user("martin", "pass1234")
    uid = db.get_user_id("martin")
    c1 = db.create_contact(uid, "Alice")
    c2 = db.create_contact(uid, "Bob")
    c3 = db.create_contact(uid, "Carol")
    c4 = db.create_contact(uid, "Dave")

    n1 = WebSocketClientNode("192.168.2.10", 8001, tls=True, ca_cert="/tmp/ca.crt", node_id="node-a")
    n2 = WebSocketClientNode("192.168.2.11", 8001, tls=True, ca_cert="/tmp/ca.crt", node_id="node-b")
    n1.services = {"sandbox": True}
    n2.services = {"sandbox": True}

    SandboxVolume.configure(db, _make_infra([n1, n2]))

    assigned = [SandboxVolume(uid, cid)._remote_node().node_id for cid in (c1, c2, c3, c4)]
    assert assigned.count("node-a") == 2
    assert assigned.count("node-b") == 2

    # Persisted in DB and stays pinned across router reconfiguration (simulating hub restart)
    assert db.get_contact_sandbox_node(c1) == assigned[0]
    SandboxVolume.configure(db, _make_infra([n2, n1]))
    for cid, expected in zip((c1, c2, c3, c4), assigned):
        assert SandboxVolume(uid, cid)._remote_node().node_id == expected

    # Removing node-a from the sandbox pool cleanly reassigns contacts pinned to node-a
    SandboxVolume.configure(db, _make_infra([n2]))
    for cid in (c1, c2, c3, c4):
        assert SandboxVolume(uid, cid)._remote_node().node_id == "node-b"
        assert db.get_contact_sandbox_node(cid) == "node-b"


# ---------------------------------------------------------------- 2. Hub remote delegation (HTTPS + Bearer + StorageRetention)


class _InMemoryRemoteNodeServer:
    """Simulates a remote rueckgrat_node /sandbox/* HTTP server for testing Hub delegation."""

    def __init__(self, expected_token: str, expected_ca: str):
        self.expected_token = expected_token
        self.expected_ca = expected_ca
        self.files: dict[tuple[int, int], dict[str, bytes]] = {}
        self.calls: list[tuple[str, str]] = []

    def handle(self, method: str, url: str, *, headers=None, params=None, json=None, data=None, verify=None, **kwargs):
        assert verify == self.expected_ca, f"Expected Cluster CA cert {self.expected_ca}, got {verify}"
        assert (headers or {}).get("Authorization") == f"Bearer {self.expected_token}"
        path = url.split("/sandbox", 1)[1]
        self.calls.append((method, path))
        params = params or {}

        def _resp(status: int, body=None, raw: bytes | None = None, resp_headers: dict | None = None):
            r = requests.Response()
            r.status_code = status
            r.headers.update(resp_headers or {})
            if raw is not None:
                r._content = raw
            else:
                import json as _json
                r._content = _json.dumps(body if body is not None else {}).encode("utf-8")
            r.raw = io.BytesIO(r._content)
            return r

        if path == "/volumes" and method == "GET":
            uid_filter = int(params["user_id"]) if "user_id" in params else None
            vols = [
                {"user_id": u, "contact_id": c}
                for (u, c) in self.files
                if uid_filter is None or u == uid_filter
            ]
            return _resp(200, {"volumes": vols})

        parts = path.strip("/").split("/")
        # contacts/<cid>/<action>
        cid = int(parts[1])
        action = parts[2]
        uid = int(params.get("user_id", (json or {}).get("user_id", 0)))
        key = (uid, cid)

        if action == "exec":
            return _resp(200, {"exit_code": 0, "stdout": f"remote:{json['command']}", "stderr": ""})
        if action == "reset":
            return _resp(200, {"ok": True})
        if action == "exists":
            return _resp(200, {"exists": key in self.files})
        if action == "file" and method == "PUT":
            p = params["path"]
            raw = b"".join(data) if not isinstance(data, (bytes, bytearray)) else bytes(data)
            self.files.setdefault(key, {})[p] = raw
            return _resp(200, {"path": p})
        if action == "file" and method == "GET":
            p = params["path"]
            store = self.files.get(key) or {}
            if p not in store:
                return _resp(404, {"detail": p})
            raw = store[p]
            return _resp(200, raw=raw, resp_headers={"Content-Length": str(len(raw)), "X-Filename": p.rsplit("/", 1)[-1]})
        if action == "entries":
            store = self.files.get(key) or {}
            entries = [{"name": k.rsplit("/", 1)[-1], "path": k, "type": "file", "size": len(v), "modified": 1700000000} for k, v in store.items()]
            return _resp(200, {"entries": entries})
        if action == "stats":
            store = self.files.get(key) or {}
            return _resp(200, {"stats": {k: [len(v), 1700000000] for k, v in store.items()}})
        if action == "path" and method == "DELETE":
            (self.files.get(key) or {}).pop(params["path"], None)
            return _resp(200, {"ok": True})
        if action == "volume" and method == "DELETE":
            self.files.pop(key, None)
            return _resp(200, {"ok": True})
        if action == "zip":
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                for k, v in (self.files.get(key) or {}).items():
                    zf.writestr(f"files/{k}", v)
            return _resp(200, raw=buf.getvalue(), resp_headers={"X-Filename": "files.zip"})
        if action == "tar":
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w") as tf:
                for k, v in (self.files.get(key) or {}).items():
                    info = tarfile.TarInfo(f"home/{k}")
                    info.size = len(v)
                    tf.addfile(info, io.BytesIO(v))
            return _resp(200, raw=buf.getvalue())
        return _resp(404, {"detail": f"unhandled {method} {path}"})


def test_hub_sandbox_delegates_over_https_and_storage_retention(tmp_path, monkeypatch):
    db = ChatDB(str(tmp_path / "hub.db"))
    assert db.create_user("martin", "pass1234")
    uid = db.get_user_id("martin")
    cid = db.create_contact(uid, "RemoteContact")

    ca_file = tmp_path / "cluster-ca.crt"
    ca_file.write_text("FAKE-CA")
    monkeypatch.setenv("NODE_AUTH_TOKEN", "cluster-bearer-xyz")

    node = WebSocketClientNode("192.168.2.55", 8001, tls=True, ca_cert=str(ca_file), node_id="worker-1")
    node.services = {"sandbox": True}
    SandboxVolume.configure(db, _make_infra([node]))

    srv = _InMemoryRemoteNodeServer("cluster-bearer-xyz", str(ca_file))
    monkeypatch.setattr("app.utils.sandbox_volume.requests.request", srv.handle)

    vol = SandboxVolume(uid, cid)
    assert vol.is_remote() is True
    assert vol.is_remote_host() is True

    # Write, read, list, zip, files, exec, reset
    assert vol.write_file("notes/todo.txt", b"buy milk") == "notes/todo.txt"
    name, size, chunks = vol.read_file("notes/todo.txt")
    assert name == "todo.txt" and size == 8 and b"".join(chunks) == b"buy milk"
    assert vol.entries()[0]["path"] == "notes/todo.txt"

    zbuf = io.BytesIO()
    assert vol.write_zip(zbuf) == "files.zip"
    with zipfile.ZipFile(zbuf) as zf:
        assert "files/notes/todo.txt" in zf.namelist()

    listed = list(vol.files())
    assert listed == [("notes/todo.txt", 8, b"buy milk")]

    container = SandboxContainer(vol)
    assert container.run("uname -a", 15) == (0, "remote:uname -a", "")
    container.reset()

    # SandboxStorage measures & prunes via remote SandboxVolume.all() and stats()
    storage = SandboxStorage(db)
    measured = storage.measure()
    assert measured["items"] == 1
    assert measured["bytes"] == 8

    # SandboxSmb skips remote-host volumes and surfaces WebDAV note
    smb = SandboxSmb(state_dir=str(tmp_path / "smb"))
    smb.configure(db, lambda u, p: uid)
    user = db.get_user_by_id(uid)
    assert smb._shared(user, [{"id": cid, "name": "RemoteContact"}]) == []
    assert any("WebDAV" in note for note in smb._notes(user))

    # Delete file & remove volume
    vol.delete("notes/todo.txt")
    assert vol.stats() == {}
    vol.remove()
    assert vol.exists() is False


# ---------------------------------------------------------------- 3. StackRenderer & ClusterPlanner


def test_stack_renderer_remote_sandbox_node_and_hub_without_docker():
    renderer = StackRenderer()
    cluster_nodes = [
        {"node_id": "hub-1", "mode": "hub", "ip": "192.168.2.10", "roles": ["hub"], "settings": {}},
        {"node_id": "worker-1", "mode": "worker", "ip": "192.168.2.20", "roles": ["sandbox"], "settings": {}},
        {"node_id": "worker-2", "mode": "worker", "ip": "192.168.2.21", "roles": ["sandbox"], "settings": {}},
    ]

    # Worker sandbox node gets docker.sock, HOST_DOCKER_GID, INSTALL_SANDBOX=true, sandbox image, HUB_SANDBOX_* env
    w1 = renderer.render(
        revision="rev-2",
        roles=["sandbox"],
        gpu_backend="cpu",
        cluster_name="home",
        source_url="/home/martin/dev/Rueckgrat",
        cluster_nodes=cluster_nodes,
        current_node_id="worker-1",
        cluster_ca_cert_pem="CA",
        node_tls_cert_pem="CERT",
        node_tls_key_pem="KEY",
    )
    assert "INSTALL_SANDBOX: ${INSTALL_SANDBOX:-false}" in w1["compose_yml"]
    assert "/var/run/docker.sock:/var/run/docker.sock" in w1["compose_yml"]
    assert "${HOST_DOCKER_GID:-989}" in w1["compose_yml"]
    assert "image: rueckgrat-sandbox:latest" in w1["compose_yml"]
    assert "    scale: 0\n" in w1["compose_yml"]
    assert "INSTALL_SANDBOX=true" in w1["env_file"]
    assert "HUB_SANDBOX_RUNTIME=runsc" in w1["env_file"]

    # Hub node WITHOUT sandbox role omits docker.sock, sandbox image, and smb, and lists both sandbox nodes in infrastructure.json
    hub = renderer.render(
        revision="rev-2",
        roles=["hub"],
        gpu_backend="cpu",
        cluster_name="home",
        source_url="/home/martin/dev/Rueckgrat",
        cluster_nodes=cluster_nodes,
        current_node_id="hub-1",
        cluster_advanced={"file_share": "smb"},
        cluster_ca_cert_pem="CA",
    )
    assert "/var/run/docker.sock" not in hub["compose_yml"]
    assert "rueckgrat-sandbox:latest" not in hub["compose_yml"]
    assert "rueckgrat_smb" not in hub["compose_yml"]

    infra = json.loads(hub["extra_files"]["config/infrastructure.json"])
    sandbox_hosts = [
        h for h in infra["hosts"]
        if any(s.get("type") == "sandbox" for s in (h.get("node") or {}).get("services", []))
    ]
    assert {h["node_id"] for h in sandbox_hosts} == {"worker-1", "worker-2"}
    assert all(h["node"].get("tls") is True for h in sandbox_hosts)


def test_cluster_planner_multi_node_sandbox_role():
    planner = ClusterPlanner()
    nodes = [
        {"node_id": "hub-1", "mode": "hub", "roles": ["hub", "sandbox"], "hardware": {"ram_total_mb": 32768, "disk_free_gb": 100}},
        {"node_id": "worker-1", "mode": "worker", "roles": ["sandbox"], "hardware": {"ram_total_mb": 16384, "disk_free_gb": 100}},
    ]
    # Inferring active roles returns both sandbox nodes
    inferred = planner.infer_active_role_assignments(nodes)
    assert inferred["sandbox"] == ["hub-1", "worker-1"]

    # Suggesting sandbox automatically includes all nodes with spare headroom (ordered by RAM headroom)
    suggested = planner.suggest_role_assignments(nodes, ["sandbox"])
    assert suggested["sandbox"] == ["hub-1", "worker-1"]

    # Building node roles from multi-node assignment puts sandbox on both nodes
    built = planner.build_node_roles_from_role_assignments(nodes, {"sandbox": ["hub-1", "worker-1"]})
    assert "sandbox" in built["hub-1"]
    assert "sandbox" in built["worker-1"]


def test_headroom_based_placement_reserves_configured_services(tmp_path):
    """Placement reserves resources for configured services (even when idle) and picks the node with most headroom."""
    db = ChatDB(str(tmp_path / "hub.db"))
    assert db.create_user("martin", "pass1234")
    uid = db.get_user_id("martin")
    c1 = db.create_contact(uid, "Alice")
    c2 = db.create_contact(uid, "Bob")
    c3 = db.create_contact(uid, "Carol")

    # Node A has 12 GB RAM, configured for heavy llama + image_gen (~8 GB reserved -> ~4 GB left)
    # Node B has 16 GB RAM, configured only for sandbox (~16 GB left)
    planner = ClusterPlanner()
    estimates = {
        "hub": {"ram_gb": 1.0, "vram_gb": 0.0, "disk_gb": 2.0},
        "llama": {"ram_gb": 6.0, "vram_gb": 12.0, "disk_gb": 14.0},
        "image_gen": {"ram_gb": 4.0, "vram_gb": 8.0, "disk_gb": 12.0},
        "sandbox": {"ram_gb": 2.0, "vram_gb": 0.0, "disk_gb": 10.0},
    }
    cluster_nodes = [
        {"node_id": "heavy-ai", "mode": "worker", "roles": ["llama", "image_gen", "sandbox"], "hardware": {"ram_total_mb": 12288, "disk_free_gb": 80}},
        {"node_id": "spare-box", "mode": "worker", "roles": ["sandbox"], "hardware": {"ram_total_mb": 16384, "disk_free_gb": 120}},
    ]

    def headroom_provider(counts):
        return {
            n["node_id"]: planner.sandbox_node_headroom(n, assigned_contacts=counts.get(n["node_id"], 0), role_estimates=estimates)
            for n in cluster_nodes
        }

    n_heavy = WebSocketClientNode("192.168.2.30", 8001, tls=True, ca_cert="/tmp/ca.crt", node_id="heavy-ai")
    n_spare = WebSocketClientNode("192.168.2.31", 8001, tls=True, ca_cert="/tmp/ca.crt", node_id="spare-box")
    n_heavy.services = {"sandbox": True}
    n_spare.services = {"sandbox": True}

    SandboxVolume.configure(db, _make_infra([n_heavy, n_spare]), headroom_provider=headroom_provider)

    # First 3 contacts all go to spare-box (16 -> 14 -> 12 -> 10 GB left), skipping heavy-ai (only 2 GB left after reserving llama+image_gen)
    assert SandboxVolume(uid, c1)._remote_node().node_id == "spare-box"
    assert SandboxVolume(uid, c2)._remote_node().node_id == "spare-box"
    assert SandboxVolume(uid, c3)._remote_node().node_id == "spare-box"
    # Existing contacts stay pinned even if headroom later changes
    assert db.get_contact_sandbox_node(c1) == "spare-box"


def test_cluster_planner_auto_suggests_only_nodes_with_spare_headroom():
    """Auto-suggest picks all nodes with spare headroom after reserving configured services, excluding tiny/full nodes."""
    planner = ClusterPlanner()
    estimates = {
        "hub": {"ram_gb": 1.0, "vram_gb": 0.0, "disk_gb": 2.0},
        "llama": {"ram_gb": 10.0, "vram_gb": 12.0, "disk_gb": 14.0},
        "sandbox": {"ram_gb": 2.0, "vram_gb": 0.0, "disk_gb": 10.0},
    }
    nodes = [
        {"node_id": "hub-node", "mode": "hub", "roles": ["hub"], "hardware": {"ram_total_mb": 16384, "disk_free_gb": 100}},
        {"node_id": "gpu-box", "mode": "worker", "roles": [], "hardware": {"ram_total_mb": 11264, "disk_free_gb": 100, "gpus": [{"vram_total_mb": 16384}]}},
        {"node_id": "tiny-gw", "mode": "worker", "roles": [], "hardware": {"ram_total_mb": 1024, "disk_free_gb": 5}},
        {"node_id": "worker-roomy", "mode": "worker", "roles": [], "hardware": {"ram_total_mb": 32768, "disk_free_gb": 200}},
    ]
    suggested = planner.suggest_role_assignments(nodes, ["llama", "sandbox"], role_estimates=estimates)
    assert suggested["llama"] == "gpu-box"
    # gpu-box has 11 GB - 10 GB (llama) = 1 GB left (< 2 GB sandbox) and tiny-gw has 1 GB RAM / 5 GB disk -> both excluded!
    assert suggested["sandbox"] == ["worker-roomy", "hub-node"]


def test_cluster_locales_have_sandbox_keys_and_valid_js():
    loc_dir = Path(__file__).resolve().parents[1] / "app" / "cluster" / "locales"
    files = sorted(loc_dir.glob("*.json"))
    assert len(files) == 11
    required = {
        "catalog.feature.sandbox",
        "catalog.feature_desc.sandbox",
        "catalog.role.sandbox",
        "catalog.role_desc.sandbox",
    }
    for f in files:
        data = json.loads(f.read_text("utf-8"))
        missing = required - set(data.keys())
        assert not missing, f"{f.name} missing {missing}"
