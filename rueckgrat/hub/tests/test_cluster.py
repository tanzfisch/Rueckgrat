from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from app.cluster import AgentClientError, ClusterManager, ClusterRouter, StackRenderer
from app.utils.db import ChatDB


class FakeAgentClient:
    """In-memory stand-in for AgentClient during unit and router tests."""

    def __init__(self) -> None:
        self.probes: dict[str, dict] = {}
        self.pair_calls: list[tuple[str, str, dict]] = []
        self.reject_pair: str | None = None

    def probe(self, agent_url: str) -> dict:
        key = agent_url.rstrip("/")
        if key not in self.probes:
            raise AgentClientError(f"Unreachable host: {agent_url}")
        return dict(self.probes[key])

    def pair(self, agent_url: str, expected_fingerprint: str, payload: dict) -> dict:
        self.pair_calls.append((agent_url, expected_fingerprint, dict(payload)))
        if self.reject_pair:
            raise AgentClientError(self.reject_pair)
        return {"ok": True}


@pytest.fixture
def db(tmp_path):
    return ChatDB(str(tmp_path / "cluster.db"))


@pytest.fixture
def fake_agent():
    agent = FakeAgentClient()
    agent.probes["https://192.168.2.177:8443"] = {
        "node_id": "worker-gpu-1",
        "hostname": "gpu-box",
        "agent_version": "0.1.0",
        "mode": "unpaired",
        "cert_fingerprint": "aa" * 32,
        "agent_url": "https://192.168.2.177:8443",
        "hardware": {
            "cpu_cores": 16,
            "memory_total_mb": 65536,
            "disk_free_mb": 512000,
            "gpus": [{"name": "NVIDIA GeForce RTX 4090", "vram_mb": 24576}],
        },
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


def test_stack_renderer_local_build_nvidia_and_cameras():
    renderer = StackRenderer()
    stack = renderer.render(
        revision="rev-3",
        roles=["tts", "stt", "cameras", "llama"],
        gpu_backend="nvidia",
        cluster_name="production",
        source_url="/home/martin/dev/Rueckgrat",
        hub_url="http://192.168.2.39:8000",
    )

    assert stack["revision"] == "rev-3"
    assert stack["source_url"] == "/home/martin/dev/Rueckgrat"
    assert "ghcr.io/tanzfisch/rueckgrat-" not in stack["compose_yml"]
    assert "context: ${RUECKGRAT_SRC_DIR}/rueckgrat/node" in stack["compose_yml"]
    assert "network_mode: host" in stack["compose_yml"]
    assert "runtime: nvidia" in stack["compose_yml"]
    assert "llama-server:" in stack["compose_yml"]
    assert "gpus: all" in stack["compose_yml"]
    assert "TORCH_BACKEND=cuda" in stack["env_file"]
    assert "LLAMA_SERVER_BACKEND=cuda" in stack["env_file"]
    assert "INSTALL_TTS=true" in stack["env_file"]
    assert "INSTALL_STT=true" in stack["env_file"]
    assert "INSTALL_CAMERAS=true" in stack["env_file"]
    assert "INSTALL_LLAMA=true" in stack["env_file"]
    assert "INSTALL_IMAGE_GEN=false" in stack["env_file"]
    assert "config/infrastructure.json" in stack["extra_files"]
    assert "192.168.2.39" in stack["extra_files"]["config/infrastructure.json"]


def test_stack_renderer_amd_and_validation():
    renderer = StackRenderer()
    stack = renderer.render(
        revision="rev-1",
        roles=["image_gen", "instruct_llama"],
        gpu_backend="amd",
        cluster_name="staging",
        source_url="https://example.invalid/src.tar.gz",
    )
    assert "/dev/kfd" in stack["compose_yml"]
    assert "/dev/dri" in stack["compose_yml"]
    assert "instruct-server:" in stack["compose_yml"]
    assert "TORCH_BACKEND=rocm" in stack["env_file"]
    assert "INSTALL_IMAGE_GEN=true" in stack["env_file"]
    assert "INSTALL_INSTRUCT_LLAMA=true" in stack["env_file"]

    with pytest.raises(ValueError):
        renderer.validate_roles(["not_a_role"])
    with pytest.raises(ValueError):
        renderer.validate_gpu_backend("tpu")


def test_cluster_manager_persistence_token_and_safe_serialization(db, fake_agent):
    mgr1 = ClusterManager(db, agent_client=fake_agent)
    node = mgr1.pair_node("https://192.168.2.177:8443", "123456", hub_url="http://192.168.2.39:8000")

    assert node["node_id"] == "worker-gpu-1"
    assert node["hostname"] == "gpu-box"
    assert node["gpu_backend"] == "nvidia"
    assert "auth_token" not in node

    # Verify token was sent to worker /api/pair and persisted in DB
    assert len(fake_agent.pair_calls) == 1
    _url, pinned_fp, pair_payload = fake_agent.pair_calls[0]
    assert pinned_fp == "aa" * 32
    assert pair_payload["pairing_code"] == "123456"
    token = pair_payload["auth_token"]
    assert len(token) == 64

    # Re-open manager against same DB to confirm persistence
    mgr2 = ClusterManager(db, agent_client=fake_agent)
    assert mgr2.authenticate_node("worker-gpu-1", token) is True
    assert mgr2.authenticate_node("worker-gpu-1", "wrong-token") is False
    listed = mgr2.list_nodes()
    assert len(listed) == 1
    assert "auth_token" not in listed[0]

    updated1 = mgr2.update_node_roles("worker-gpu-1", ["tts", "embedding"])
    updated2 = mgr2.update_node_roles("worker-gpu-1", ["tts", "embedding", "stt"])
    assert updated1["desired_revision"] == "rev-1"
    assert updated2["desired_revision"] == "rev-2"


def test_heartbeat_auth_desired_stack_and_agent_update(client, manager, fake_agent, monkeypatch):
    # the configured update URL is a placeholder host; the binary download check is covered separately
    monkeypatch.setattr(ClusterManager, "_probe_agent_binary", lambda self, url: True)
    manager.pair_node("https://192.168.2.177:8443", "654321", hub_url="http://192.168.2.39:8000")
    token = fake_agent.pair_calls[0][2]["auth_token"]

    # Missing / bad bearer token -> 401
    assert client.post("/api/cluster/heartbeat", json={"node_id": "worker-gpu-1"}).status_code == 401
    assert client.post(
        "/api/cluster/heartbeat",
        headers={"Authorization": "Bearer invalid"},
        json={"node_id": "worker-gpu-1"},
    ).status_code == 401

    # Valid heartbeat before any desired_revision -> no desired_stack
    hb1 = client.post(
        "/api/cluster/heartbeat",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "node_id": "worker-gpu-1",
            "agent_version": "0.1.0",
            "applied_revision": "",
            "hardware": {"cpu_cores": 16, "memory_total_mb": 65536},
            "containers": [{"name": "rueckgrat_node", "state": "running"}],
            "discovered_peers": [
                {
                    "node_id": "unpaired-2",
                    "hostname": "livingroom",
                    "ip": "192.168.2.239",
                    "port": 8443,
                    "mode": "unpaired",
                    "cert_fingerprint": "bb" * 32,
                }
            ],
        },
    )
    assert hb1.status_code == 200
    body1 = hb1.json()
    assert body1 == {"ok": True}

    # Assign roles -> desired_revision becomes rev-1 -> next heartbeat returns desired_stack
    manager.update_node_roles("worker-gpu-1", ["stt", "tts"], gpu_backend="nvidia")
    hb2 = client.post(
        "/api/cluster/heartbeat",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "node_id": "worker-gpu-1",
            "agent_version": "0.1.0",
            "applied_revision": "",
        },
    )
    assert hb2.status_code == 200
    body2 = hb2.json()
    assert body2["desired_stack"]["revision"] == "rev-1"
    assert "INSTALL_STT=true" in body2["desired_stack"]["env_file"]
    assert "agent_update" not in body2

    # Once applied_revision matches desired_revision -> desired_stack is omitted
    hb3 = client.post(
        "/api/cluster/heartbeat",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "node_id": "worker-gpu-1",
            "agent_version": "0.1.0",
            "applied_revision": "rev-1",
        },
    )
    assert hb3.status_code == 200
    assert "desired_stack" not in hb3.json()

    # Configure agent_update -> returned when version differs, omitted when version matches
    manager.update_settings(
        agent_update_version="0.2.0",
        agent_update_url="https://example.invalid/rueckgrat-agent",
        agent_update_sha256="cc" * 32,
    )
    hb4 = client.post(
        "/api/cluster/heartbeat",
        headers={"Authorization": f"Bearer {token}"},
        json={"node_id": "worker-gpu-1", "agent_version": "0.1.0", "applied_revision": "rev-1"},
    )
    assert hb4.json()["agent_update"] == {
        "version": "0.2.0",
        "download_url": "https://example.invalid/rueckgrat-agent",
        "sha256": "cc" * 32,
    }

    hb5 = client.post(
        "/api/cluster/heartbeat",
        headers={"Authorization": f"Bearer {token}"},
        json={"node_id": "worker-gpu-1", "agent_version": "0.2.0", "applied_revision": "rev-1"},
    )
    assert "agent_update" not in hb5.json()


def test_admin_endpoints_and_cluster_ui(client, fake_agent):
    headers = {"Authorization": "Bearer admin-jwt"}

    # Unauthenticated admin call rejected
    assert client.get("/api/cluster/nodes").status_code == 401

    # Probe host
    probe = client.post(
        "/api/cluster/nodes/probe",
        headers=headers,
        json={"agent_url": "https://192.168.2.177:8443"},
    )
    assert probe.status_code == 200
    assert probe.json()["node_id"] == "worker-gpu-1"

    # Pair host
    paired = client.post(
        "/api/cluster/nodes/pair",
        headers=headers,
        json={"agent_url": "https://192.168.2.177:8443", "pairing_code": "111222"},
    )
    assert paired.status_code == 200
    assert paired.json()["node_id"] == "worker-gpu-1"
    assert "auth_token" not in paired.json()

    # Update settings
    upd = client.put(
        "/api/cluster/settings",
        headers=headers,
        json={
            "cluster_name": "homelab",
            "default_source_url": "/home/martin/dev/Rueckgrat",
        },
    )
    assert upd.status_code == 200
    assert upd.json()["cluster_name"] == "homelab"
    assert upd.json()["default_source_url"] == "/home/martin/dev/Rueckgrat"

    # Update roles & preview compose
    roles = client.put(
        "/api/cluster/nodes/worker-gpu-1/roles",
        headers=headers,
        json={"roles": ["cameras", "tts"], "gpu_backend": "nvidia"},
    )
    assert roles.status_code == 200
    assert roles.json()["desired_revision"] == "rev-1"

    compose = client.get("/api/cluster/nodes/worker-gpu-1/compose", headers=headers)
    assert compose.status_code == 200
    assert compose.json()["source_url"] == "/home/martin/dev/Rueckgrat"
    assert "network_mode: host" in compose.json()["compose_yml"]

    # List nodes
    listing = client.get("/api/cluster/nodes", headers=headers)
    assert listing.status_code == 200
    assert len(listing.json()["nodes"]) == 1
    assert "auth_token" not in listing.json()["nodes"][0]

    # Cluster HTML UI renders
    ui = client.get("/cluster")
    assert ui.status_code == 200
    assert "text/html" in ui.headers["content-type"]
    assert "Cluster Settings" in ui.text
    assert "/api/cluster/nodes" in ui.text

    # Delete node
    deleted = client.delete("/api/cluster/nodes/worker-gpu-1", headers=headers)
    assert deleted.status_code == 200
    assert client.delete("/api/cluster/nodes/worker-gpu-1", headers=headers).status_code == 404


def test_heartbeat_fills_ip_and_autodetects_amd_on_first_report(db, manager, monkeypatch):
    monkeypatch.setenv("RUECKGRAT_HUB_NODE_ID", "hub-node-1")
    monkeypatch.setenv("RUECKGRAT_HUB_AGENT_TOKEN", "hub-token")
    monkeypatch.delenv("RUECKGRAT_HUB_AGENT_URL", raising=False)
    hub_mgr = ClusterManager(db, agent_client=manager._agent_client)

    def node():
        return next(n for n in hub_mgr.list_nodes() if n["node_id"] == "hub-node-1")

    assert node()["gpu_backend"] == "cpu"
    assert node()["ip"] == ""

    # First heartbeat without GPUs: stays cpu, but learns the agent IP from the client
    assert hub_mgr.record_heartbeat("hub-node-1", "hub-token", {"hardware": {"cpu_cores": 16}}, client_ip="192.168.2.39")
    assert node()["gpu_backend"] == "cpu"
    assert node()["ip"] == "192.168.2.39"
    assert node()["agent_url"] == "https://192.168.2.39:8443"

    # First heartbeat reporting an AMD GPU: auto-switch cpu -> amd
    amd_hw = {"cpu_cores": 16, "gpus": [{"name": "Advanced Micro Devices [AMD/ATI] Navi 31 [Radeon RX 7900 XTX]", "vram_total_mb": 24560}]}
    hub_mgr.record_heartbeat("hub-node-1", "hub-token", {"hardware": amd_hw}, client_ip="10.0.0.5")
    assert node()["gpu_backend"] == "amd"
    assert node()["ip"] == "192.168.2.39"

    # A later manual choice of cpu is not overridden by subsequent heartbeats
    hub_mgr.update_node_roles("hub-node-1", ["hub"], gpu_backend="cpu")
    hub_mgr.record_heartbeat("hub-node-1", "hub-token", {"hardware": amd_hw})
    assert node()["gpu_backend"] == "cpu"


# --- ClusterPlanner / feature-first setup -------------------------------------------------

def _planner_node(node_id, *, mode="worker", roles=None, vram_mb=0, ram_mb=32768, cpu=8, disk_free_gb=500, gpu_name="GPU"):
    gpus = [{"name": gpu_name, "vram_total_mb": vram_mb}] if vram_mb else []
    return {
        "node_id": node_id,
        "hostname": node_id,
        "mode": mode,
        "roles": list(roles or []),
        "hardware": {"cpu_cores": cpu, "ram_total_mb": ram_mb, "disk_free_gb": disk_free_gb, "gpus": gpus},
    }


ALL_FEATURES = ["chat", "voice", "image_gen", "cameras"]


def test_planner_features_and_placeholder_estimates():
    from app.cluster.cluster_planner import ClusterPlanner

    planner = ClusterPlanner()
    features = {f["id"]: f for f in planner.get_features()}
    assert list(features) == ALL_FEATURES + ["sandbox"]
    assert features["chat"]["roles"] == ["llama", "embedding", "decision", "instruct_llama"]
    assert features["voice"]["roles"] == ["stt", "tts"]
    assert features["image_gen"]["roles"] == ["image_gen"]
    assert features["cameras"]["roles"] == ["cameras"]
    estimates = planner.get_role_estimates()
    assert set(estimates) == set(StackRenderer.VALID_ROLES)
    assert estimates["llama"]["models"] == ["cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-Q6_K_L"]


def test_planner_suggest_dual_gpu_cluster():
    from app.cluster.cluster_planner import ClusterPlanner

    planner = ClusterPlanner()
    nodes = [
        _planner_node("hub-amd", mode="hub", roles=["hub"], vram_mb=24 * 1024, ram_mb=128 * 1024, gpu_name="AMD Radeon RX 7900 XTX"),
        _planner_node("worker-nv", vram_mb=10 * 1024, gpu_name="NVIDIA GeForce RTX 3080"),
        _planner_node("cpu-box", ram_mb=16 * 1024),
    ]
    assert planner.suggest_feature_assignments(nodes, ALL_FEATURES) == {
        "chat": "hub-amd",
        "voice": "worker-nv",
        "image_gen": "worker-nv",
        "cameras": "worker-nv",
    }
    # Second GPU below 8 GB: image generation falls back to the highest-VRAM node
    nodes[1]["hardware"]["gpus"][0]["vram_total_mb"] = 6 * 1024
    suggestion = planner.suggest_feature_assignments(list(reversed(nodes)), ["chat", "image_gen", "voice"])
    assert suggestion == {"chat": "hub-amd", "voice": "worker-nv", "image_gen": "hub-amd"}


def test_planner_suggest_single_gpu_and_cpu_only_clusters():
    from app.cluster.cluster_planner import ClusterPlanner

    planner = ClusterPlanner()
    single = [
        _planner_node("cpu-big", mode="hub", ram_mb=128 * 1024),
        _planner_node("gpu-small", vram_mb=8 * 1024, ram_mb=16 * 1024),
    ]
    assert planner.suggest_feature_assignments(single, ALL_FEATURES) == {f: "gpu-small" for f in ALL_FEATURES}

    cpu_only = [
        _planner_node("cpu-small", ram_mb=8 * 1024),
        _planner_node("cpu-big", mode="hub", ram_mb=64 * 1024),
    ]
    assert planner.suggest_feature_assignments(cpu_only, ["chat", "cameras"]) == {"chat": "cpu-big", "cameras": "cpu-big"}
    assert planner.suggest_feature_assignments([], ALL_FEATURES) == {}
    assert planner.suggest_feature_assignments(cpu_only, []) == {}


def test_planner_estimate_node_usage_fits_and_over_capacity():
    from app.cluster.cluster_planner import ClusterPlanner

    planner = ClusterPlanner()
    big = _planner_node("big", vram_mb=24 * 1024, ram_mb=64 * 1024, disk_free_gb=500)
    est = planner.estimate_node_usage(big, ["hub", "llama", "embedding"])
    estimates = planner.get_role_estimates()
    for key, field in (("ram_used_gb", "ram_gb"), ("vram_used_gb", "vram_gb"), ("disk_used_gb", "disk_gb")):
        expected = sum(estimates[role][field] for role in ("hub", "llama", "embedding"))
        assert est[key] == round(expected, 2)
    assert est["ram_total_gb"] == 64.0
    assert est["vram_total_gb"] == 24.0
    assert est["disk_free_gb"] == 500.0
    assert est["fits"] is True
    assert est["issues"] == []

    # VRAM exceeded on a 10 GB GPU
    small_gpu = _planner_node("small", vram_mb=10 * 1024, ram_mb=32 * 1024)
    est = planner.estimate_node_usage(small_gpu, ["llama", "instruct_llama"])
    estimates = planner.get_role_estimates()
    assert est["vram_used_gb"] == round(estimates["llama"]["vram_gb"] + estimates["instruct_llama"]["vram_gb"], 2)
    assert est["fits"] is False
    assert any(issue.startswith("VRAM") for issue in est["issues"])

    # GPU roles on a node without a GPU
    cpu = _planner_node("cpu")
    est = planner.estimate_node_usage(cpu, ["stt"])
    assert est["fits"] is False
    assert any("no GPU" in issue for issue in est["issues"])

    # RAM and disk exceeded
    tiny = _planner_node("tiny", vram_mb=24 * 1024, ram_mb=3 * 1024, disk_free_gb=5)
    est = planner.estimate_node_usage(tiny, ["llama"])
    assert est["fits"] is False
    assert any(issue.startswith("RAM") for issue in est["issues"])
    assert any(issue.startswith("HDD") for issue in est["issues"])

    # Hub only on a CPU node fits
    assert planner.estimate_node_usage(cpu, ["hub"])["fits"] is True


def test_planner_build_roles_infer_and_plan():
    from app.cluster.cluster_planner import ClusterPlanner

    planner = ClusterPlanner()
    nodes = [
        _planner_node("hub-amd", mode="hub", roles=["hub", "llama", "instruct_llama"], vram_mb=24 * 1024),
        _planner_node("worker-nv", roles=["tts", "cameras"], vram_mb=10 * 1024),
    ]
    assert planner.infer_active_feature_assignments(nodes) == {
        "chat": "hub-amd",
        "voice": "worker-nv",
        "cameras": "worker-nv",
    }
    roles = planner.build_node_roles(nodes, {"chat": "hub-amd", "voice": "worker-nv", "image_gen": "worker-nv"})
    assert roles == {
        "hub-amd": ["hub", "embedding", "decision", "llama", "instruct_llama"],
        "worker-nv": ["image_gen", "tts", "stt"],
    }
    with pytest.raises(ValueError):
        planner.build_node_roles(nodes, {"nope": "hub-amd"})
    with pytest.raises(ValueError):
        planner.build_node_roles(nodes, {"chat": "missing-node"})

    plan = planner.plan(nodes)
    assert plan["feature_assignments"]["chat"] == "hub-amd"
    assert set(plan["node_estimates"]) == {"hub-amd", "worker-nv"}

    plan = planner.plan(nodes, selected_features=ALL_FEATURES, feature_assignments={"voice": "hub-amd"})
    assert plan["feature_assignments"]["voice"] == "hub-amd"
    assert plan["feature_assignments"]["chat"] == "hub-amd"
    assert "fits_all" in plan


def _insert_planner_nodes(db):
    rows = [
        ("hub-amd", "devbox", "hub", ["hub"], {"cpu_cores": 16, "ram_total_mb": 128 * 1024, "disk_free_gb": 900,
                                               "gpus": [{"name": "AMD Radeon RX 7900 XTX", "vram_total_mb": 24 * 1024}]}),
        ("worker-nv", "chatterbox", "worker", [], {"cpu_cores": 8, "ram_total_mb": 32 * 1024, "disk_free_gb": 400,
                                                  "gpus": [{"name": "NVIDIA GeForce RTX 3080", "vram_total_mb": 10 * 1024}]}),
    ]
    with db.get_connection() as conn:
        for node_id, hostname, mode, roles, hw in rows:
            conn.execute(
                """
                INSERT OR REPLACE INTO cluster_nodes
                    (node_id, hostname, agent_url, auth_token, mode, roles_json, gpu_backend, source_url, hardware_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (node_id, hostname, f"https://{hostname}:8443", "tok-" + node_id, mode, json.dumps(roles),
                 "amd" if mode == "hub" else "nvidia", "/srv/src" if mode == "hub" else "", json.dumps(hw)),
            )
        conn.commit()


def test_cluster_plan_api_and_apply(client, db):

    _insert_planner_nodes(db)
    headers = {"Authorization": "Bearer admin-jwt"}

    assert client.post("/api/cluster/plan", json={"features": ALL_FEATURES}).status_code == 401
    assert client.post("/api/cluster/plan/apply", json={"feature_assignments": {}}).status_code == 401

    listed = client.get("/api/cluster/nodes", headers=headers).json()
    assert [f["id"] for f in listed["features"]] == ALL_FEATURES + ["sandbox"]
    assert listed["estimates_are_placeholder"] is False
    assert listed["estimates_source"] == "registry.json"
    assert "llama" in listed["role_estimates"]
    assert listed["active_feature_assignments"] == {}

    plan = client.post("/api/cluster/plan", headers=headers, json={"features": ALL_FEATURES})
    assert plan.status_code == 200
    body = plan.json()
    assert body["feature_assignments"] == {
        "chat": "hub-amd",
        "voice": "worker-nv",
        "image_gen": "worker-nv",
        "cameras": "worker-nv",
    }
    assert body["node_roles"]["hub-amd"] == ["hub", "embedding", "decision", "llama", "instruct_llama"]
    assert body["node_roles"]["worker-nv"] == ["image_gen", "tts", "stt", "cameras"]
    # registry.json estimates: image_gen + tts + stt + cameras need 14 GB VRAM on the 10 GB GPU,
    # and the default 24B Q6_K_L llama + instruct llama need more than the 24 GB GPU of hub-amd
    estimates = listed["role_estimates"]
    worker_vram = sum(estimates[role]["vram_gb"] for role in ("image_gen", "tts", "stt", "cameras"))
    assert body["fits_all"] is False
    assert body["node_estimates"]["hub-amd"]["fits"] is False
    assert body["node_estimates"]["worker-nv"]["fits"] is False
    assert body["node_estimates"]["worker-nv"]["vram_used_gb"] == round(worker_vram, 2)

    override = client.post(
        "/api/cluster/plan",
        headers=headers,
        json={"features": ["chat"], "feature_assignments": {"chat": "worker-nv"}},
    ).json()
    assert override["feature_assignments"] == {"chat": "worker-nv"}

    assert client.post("/api/cluster/plan", headers=headers, json={"features": ["bogus"]}).status_code == 400
    assert client.post(
        "/api/cluster/plan/apply", headers=headers, json={"feature_assignments": {"chat": "ghost"}}
    ).status_code == 400

    applied = client.post(
        "/api/cluster/plan/apply", headers=headers, json={"feature_assignments": body["feature_assignments"]}
    )
    assert applied.status_code == 200
    result = applied.json()
    assert {n["node_id"] for n in result["updated_nodes"]} == {"hub-amd", "worker-nv"}
    nodes = {n["node_id"]: n for n in result["nodes"]}
    assert nodes["hub-amd"]["roles"] == ["hub", "embedding", "decision", "llama", "instruct_llama"]
    assert nodes["worker-nv"]["roles"] == ["image_gen", "tts", "stt", "cameras"]
    assert nodes["hub-amd"]["gpu_backend"] == "amd"
    assert nodes["hub-amd"]["source_url"] == "/srv/src"
    assert nodes["worker-nv"]["gpu_backend"] == "nvidia"
    assert nodes["hub-amd"]["desired_revision"] == "rev-1"

    # Re-applying the same plan changes nothing
    again = client.post(
        "/api/cluster/plan/apply", headers=headers, json={"feature_assignments": body["feature_assignments"]}
    ).json()
    assert again["updated_nodes"] == []

    listed = client.get("/api/cluster/nodes", headers=headers).json()
    assert listed["active_feature_assignments"] == body["feature_assignments"]

    ui = client.get("/cluster").text
    assert "Cluster Setup" in ui
    assert "Auto-suggest" in ui
    assert "Apply &amp; Deploy" in ui


def test_planner_loads_registry_estimates():
    from app.cluster.cluster_planner import ClusterPlanner

    registry_path = Path(__file__).resolve().parents[2] / "node" / "data" / "registry.json"
    registry = json.loads(registry_path.read_text(encoding="utf-8"))

    planner = ClusterPlanner(registry_path)
    assert planner.get_estimates_source() == "registry.json"
    estimates = planner.get_role_estimates()
    assert set(estimates) == set(StackRenderer.VALID_ROLES)

    assert estimates["hub"] == {"ram_gb": 1.0, "vram_gb": 0.0, "disk_gb": 2.0, "models": [], "file_size_bytes": 0}
    for role, entry in estimates.items():
        assert entry["models"] == list(ClusterPlanner.ROLE_DEFAULT_MODELS[role])
        if role in ("hub", "sandbox"):
            continue
        resources = [registry[model]["resources"] for model in entry["models"]]
        assert entry["file_size_bytes"] == sum(r["file_size_bytes"] for r in resources)
        for field in ("disk_gb", "vram_gb", "ram_gb"):
            assert entry[field] == round(sum(r[field] for r in resources), 2)
    assert estimates["stt"]["models"] == ["faster-whisper-medium", "faster-whisper-small"]
    assert estimates["cameras"]["models"] == ["camera-detection", "camera-faces", "camera-audio", "camera-fire"]


def test_cpu_only_models_and_services_estimate_no_vram(tmp_path):
    """camera detection, faces, audio and fire, the embeddings and the SDXL config files run on the CPU."""
    from app.cluster.cluster_planner import ClusterPlanner

    registry_path = Path(__file__).resolve().parents[2] / "node" / "data" / "registry.json"
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    cpu_models = [name for name in registry if name.startswith("camera-")] + ["bge-small-en-v1.5", "sdxl-base-config"]
    assert len(cpu_models) == 26
    for name in cpu_models:
        assert registry[name]["resources"]["vram_gb"] == 0.0, name

    planner = ClusterPlanner(registry_path)
    estimates = planner.get_role_estimates()
    assert estimates["cameras"]["vram_gb"] == 0.0
    assert estimates["embedding"]["vram_gb"] == 0.0
    for choice in planner.get_model_choices()["camera_detection"]:
        assert choice["vram_gb"] == 0.0, choice["id"]

    fallback = ClusterPlanner(tmp_path / "missing" / "registry.json").get_role_estimates()
    assert fallback["cameras"]["vram_gb"] == 0.0
    assert fallback["embedding"]["vram_gb"] == 0.0

    # Default lookup finds the repo's registry.json as well
    assert ClusterPlanner().get_estimates_source() == "registry.json"


def test_planner_falls_back_to_placeholder_estimates(tmp_path):
    from app.cluster.cluster_planner import ClusterPlanner

    planner = ClusterPlanner(tmp_path / "missing" / "registry.json")
    assert planner.get_estimates_source() == "placeholder"
    estimates = planner.get_role_estimates()
    assert set(estimates) == set(StackRenderer.VALID_ROLES)
    assert estimates["llama"]["ram_gb"] == 4.0
    assert estimates["llama"]["vram_gb"] == 12.0
    assert estimates["llama"]["disk_gb"] == 14.0

    broken = tmp_path / "registry.json"
    broken.write_text("{not json", encoding="utf-8")
    assert ClusterPlanner(broken).get_estimates_source() == "placeholder"


def test_stack_renderer_mounts_registry_into_hub():
    rendered = StackRenderer().render(
        revision="r1", roles=["hub"], gpu_backend="cpu", cluster_name="c", source_url=""
    )
    assert "${RUECKGRAT_SRC_DIR}/rueckgrat/node/data/registry.json:/app/data/registry.json:ro" in rendered["compose_yml"]


# --- Cluster Setup tree / per-service placement -------------------------------------------

CHAT_ROLES = ["llama", "embedding", "decision", "instruct_llama"]


def _dual_gpu_nodes():
    return [
        _planner_node("devbox", mode="hub", roles=["hub"], vram_mb=24 * 1024, ram_mb=128 * 1024, gpu_name="AMD Radeon RX 7900 XTX"),
        _planner_node("chatterbox", vram_mb=10 * 1024, ram_mb=32 * 1024, gpu_name="NVIDIA GeForce RTX 3080"),
    ]


def test_planner_features_expose_service_tree():
    from app.cluster.cluster_planner import ClusterPlanner

    features = {f["id"]: f for f in ClusterPlanner().get_features()}
    chat = {s["id"]: s["label"] for s in features["chat"]["services"]}
    assert chat == {
        "llama": "Primary LLM",
        "embedding": "Embeddings",
        "decision": "Decision routing",
        "instruct_llama": "Instruct model",
    }
    assert [s["id"] for s in features["voice"]["services"]] == ["tts", "stt"]
    assert [s["label"] for s in features["voice"]["services"]] == ["TTS (Text-to-Speech)", "STT (Speech-to-Text)"]
    assert [s["label"] for s in features["image_gen"]["services"]] == ["Image generation"]
    assert [s["label"] for s in features["cameras"]["services"]] == ["Camera detection & alerts"]
    for feature in features.values():
        assert sorted(s["id"] for s in feature["services"]) == sorted(feature["roles"])
        assert all(s["description"] for s in feature["services"])


def test_planner_role_bin_packing_splits_chat_across_gpus():
    from app.cluster.cluster_planner import ClusterPlanner

    planner = ClusterPlanner()
    nodes = _dual_gpu_nodes()
    suggestion = planner.suggest_role_assignments(nodes, CHAT_ROLES)
    assert suggestion["llama"] == "devbox"
    assert suggestion["instruct_llama"] == "chatterbox"
    assert suggestion["decision"] == "chatterbox"
    assert suggestion["embedding"] == "chatterbox"

    plan = planner.plan(nodes, selected_roles=CHAT_ROLES)
    assert plan["role_assignments"] == suggestion
    assert plan["node_roles"]["devbox"] == ["hub", "llama"]
    assert plan["node_roles"]["chatterbox"] == ["embedding", "decision", "instruct_llama"]
    assert plan["fits_all"] is True
    assert plan["node_estimates"]["devbox"]["fits"] is True
    assert plan["node_estimates"]["chatterbox"]["fits"] is True
    assert plan["feature_assignments"] == {"chat": "devbox"}

    # Reversed node order gives the same placement
    assert planner.suggest_role_assignments(list(reversed(nodes)), CHAT_ROLES) == suggestion
    assert planner.suggest_role_assignments(nodes, []) == {}
    assert planner.suggest_role_assignments([], CHAT_ROLES) == {}
    with pytest.raises(ValueError):
        planner.suggest_role_assignments(nodes, ["hub"])
    with pytest.raises(ValueError):
        planner.suggest_role_assignments(nodes, ["bogus"])


def test_planner_role_bin_packing_fallback_and_overrides():
    from app.cluster.cluster_planner import ClusterPlanner

    planner = ClusterPlanner()
    nodes = _dual_gpu_nodes()

    # Everything selected: the heavy roles overflow, but a least-bad suggestion is still returned
    plan = planner.plan(nodes, selected_roles=planner.get_service_roles())
    assert set(plan["role_assignments"]) == set(planner.get_service_roles())
    assert plan["role_assignments"]["llama"] == "devbox"
    assigned_nodes = {nid for val in plan["role_assignments"].values() for nid in (val if isinstance(val, list) else [val])}
    assert assigned_nodes <= {"devbox", "chatterbox"}

    # Manual override wins over the suggestion
    plan = planner.plan(nodes, selected_roles=CHAT_ROLES, role_assignments={"instruct_llama": "devbox"})
    assert plan["role_assignments"]["instruct_llama"] == "devbox"
    assert plan["role_assignments"]["llama"] == "devbox"
    # Overrides alone select those roles
    plan = planner.plan(nodes, role_assignments={"tts": "chatterbox"})
    assert plan["role_assignments"] == {"tts": "chatterbox"}
    assert plan["node_roles"]["chatterbox"] == ["tts"]
    with pytest.raises(ValueError):
        planner.plan(nodes, selected_roles=["nope"])
    with pytest.raises(ValueError):
        planner.plan(nodes, selected_roles=["tts"], role_assignments={"tts": "ghost"})

    # CPU-only cluster places services on the machine with most RAM
    cpu_only = [_planner_node("cpu-small", ram_mb=8 * 1024), _planner_node("cpu-big", mode="hub", ram_mb=64 * 1024)]
    assert set(planner.suggest_role_assignments(cpu_only, ["embedding", "decision"]).values()) == {"cpu-big"}


def test_planner_build_and_infer_role_assignments():
    from app.cluster.cluster_planner import ClusterPlanner

    planner = ClusterPlanner()
    nodes = [
        _planner_node("devbox", mode="hub", roles=["hub", "llama"], vram_mb=24 * 1024),
        _planner_node("chatterbox", roles=["instruct_llama", "tts", "stt"], vram_mb=10 * 1024),
    ]
    assert planner.infer_active_role_assignments(nodes) == {
        "llama": "devbox",
        "instruct_llama": "chatterbox",
        "tts": "chatterbox",
        "stt": "chatterbox",
    }
    roles = planner.build_node_roles_from_role_assignments(
        nodes, {"llama": "devbox", "embedding": "chatterbox", "tts": "chatterbox", "decision": ""}
    )
    assert roles == {"devbox": ["hub", "llama"], "chatterbox": ["tts", "embedding"]}
    with pytest.raises(ValueError):
        planner.build_node_roles_from_role_assignments(nodes, {"hub": "devbox"})
    with pytest.raises(ValueError):
        planner.build_node_roles_from_role_assignments(nodes, {"llama": "ghost"})

    plan = planner.plan(nodes)
    assert plan["role_assignments"] == planner.infer_active_role_assignments(nodes)
    assert plan["node_roles"]["chatterbox"] == ["tts", "stt", "instruct_llama"]


def test_cluster_plan_api_roles_and_role_apply(client, db):
    _insert_planner_nodes(db)
    headers = {"Authorization": "Bearer admin-jwt"}

    listed = client.get("/api/cluster/nodes", headers=headers).json()
    assert listed["active_role_assignments"] == {}
    assert [s["id"] for s in listed["features"][0]["services"]] == CHAT_ROLES

    assert client.post("/api/cluster/plan", json={"roles": CHAT_ROLES}).status_code == 401
    plan = client.post("/api/cluster/plan", headers=headers, json={"roles": CHAT_ROLES})
    assert plan.status_code == 200
    body = plan.json()
    assert body["role_assignments"] == {
        "llama": "hub-amd",
        "embedding": "worker-nv",
        "decision": "worker-nv",
        "instruct_llama": "worker-nv",
    }
    assert body["node_roles"]["hub-amd"] == ["hub", "llama"]
    assert body["node_roles"]["worker-nv"] == ["embedding", "decision", "instruct_llama"]
    assert body["fits_all"] is True

    override = client.post(
        "/api/cluster/plan",
        headers=headers,
        json={"roles": ["tts", "stt"], "role_assignments": {"tts": "hub-amd"}},
    ).json()
    assert override["role_assignments"]["tts"] == "hub-amd"
    assert client.post("/api/cluster/plan", headers=headers, json={"roles": ["hub"]}).status_code == 400

    applied = client.post(
        "/api/cluster/plan/apply", headers=headers, json={"role_assignments": body["role_assignments"]}
    )
    assert applied.status_code == 200
    result = applied.json()
    assert {n["node_id"] for n in result["updated_nodes"]} == {"hub-amd", "worker-nv"}
    nodes = {n["node_id"]: n for n in result["nodes"]}
    assert nodes["hub-amd"]["roles"] == ["hub", "llama"]
    assert nodes["worker-nv"]["roles"] == ["embedding", "decision", "instruct_llama"]

    listed = client.get("/api/cluster/nodes", headers=headers).json()
    assert listed["active_role_assignments"] == body["role_assignments"]

    # Move the instruct model and drop embeddings via per-service assignments
    moved = client.post(
        "/api/cluster/plan/apply",
        headers=headers,
        json={"role_assignments": {"llama": "hub-amd", "instruct_llama": "hub-amd", "decision": "worker-nv"}},
    ).json()
    nodes = {n["node_id"]: n for n in moved["nodes"]}
    assert nodes["hub-amd"]["roles"] == ["hub", "llama", "instruct_llama"]
    assert nodes["worker-nv"]["roles"] == ["decision"]

    assert client.post(
        "/api/cluster/plan/apply", headers=headers, json={"role_assignments": {"llama": "ghost"}}
    ).status_code == 400
    assert client.post(
        "/api/cluster/plan/apply", headers=headers, json={"role_assignments": {"bogus": "hub-amd"}}
    ).status_code == 400

    # Legacy feature-level apply still works
    legacy = client.post(
        "/api/cluster/plan/apply", headers=headers, json={"feature_assignments": {"voice": "worker-nv"}}
    )
    assert legacy.status_code == 200
    nodes = {n["node_id"]: n for n in legacy.json()["nodes"]}
    assert nodes["hub-amd"]["roles"] == ["hub"]
    assert nodes["worker-nv"]["roles"] == ["tts", "stt"]

    ui = client.get("/cluster").text
    assert "tree-branch" in ui
    assert "tree-toggle" in ui
    assert "role_assignments" in ui


def test_cluster_ui_service_descriptions_in_tree_and_no_node_role_checklist(client):
    ui = client.get("/cluster").text
    # Per-node Advanced no longer repeats the role checklist or its Save & Deploy button.
    assert "roles-grid" not in ui
    assert 'name="role_' not in ui
    assert "saveNodeRoles" not in ui
    assert "Save &amp; Deploy" not in ui
    # Service descriptions are in the Cluster Setup tree rows, behind the info icon next to each service.
    assert 'class="service-desc"' not in ui
    assert "infoHintHtml(serviceDescription(sv))" in ui
    assert "function serviceDescription(sv)" in ui
    assert "Text-to-speech voice synthesis" in ui
    # Remaining Advanced controls, including a way to save GPU / source overrides.
    assert "saveNodeOverrides" in ui
    assert "Save overrides" not in ui
    assert "Preview Compose" in ui
    assert "Remove node" in ui


def test_heartbeat_deploy_progress_persistence_and_status(client, manager, fake_agent, db):
    manager.pair_node("https://192.168.2.177:8443", "654321", hub_url="http://192.168.2.39:8000")
    token = fake_agent.pair_calls[0][2]["auth_token"]
    auth = {"Authorization": f"Bearer {token}"}

    # Fresh node without any deploy report: idle defaults, synced
    node = manager.get_node("worker-gpu-1")
    assert node["deploy"] == {}

    manager.update_node_roles("worker-gpu-1", ["tts"], gpu_backend="cpu")
    # Desired rev-1 not applied yet, agent idle -> Pending
    hb = client.post("/api/cluster/heartbeat", headers=auth, json={"node_id": "worker-gpu-1", "applied_revision": ""})
    assert hb.status_code == 200
    node = manager.get_node("worker-gpu-1")
    assert node["deploy"] == {}
    assert node["deploy_status"] == "Pending"

    # Agent reports live build progress
    deploy = {
        "state": "building",
        "target_revision": "rev-1",
        "message": "Building and starting containers...",
        "started_at": 1797900000,
        "log_tail": [f"# step {i}" for i in range(40)],
        "error": "",
    }
    hb = client.post(
        "/api/cluster/heartbeat",
        headers=auth,
        json={"node_id": "worker-gpu-1", "applied_revision": "", "deploy": deploy},
    )
    assert hb.status_code == 200
    assert "desired_stack" in hb.json()
    node = manager.get_node("worker-gpu-1")
    assert node["deploy"]["state"] == "building"
    assert node["deploy"]["message"] == "Building and starting containers..."
    assert node["deploy"]["started_at"] == 1797900000
    assert len(node["deploy"]["log_tail"]) == 25
    assert node["deploy"]["log_tail"][-1] == "# step 39"
    assert node["deploy_status"] == "Building"
    listed = client.get("/api/cluster/nodes", headers={"Authorization": "Bearer admin-jwt"}).json()["nodes"]
    assert listed[0]["deploy"]["state"] == "building"
    assert listed[0]["deploy_status"] == "Building"

    # Older agent heartbeat without deploy keeps the stored progress
    client.post("/api/cluster/heartbeat", headers=auth, json={"node_id": "worker-gpu-1", "applied_revision": ""})
    assert manager.get_node("worker-gpu-1")["deploy"]["state"] == "building"

    # Failure is reported
    failed = dict(deploy, state="failed", message="Deployment failed", error="docker compose up -d --build failed (exit 1)")
    client.post(
        "/api/cluster/heartbeat",
        headers=auth,
        json={"node_id": "worker-gpu-1", "applied_revision": "", "deploy": failed},
    )
    node = manager.get_node("worker-gpu-1")
    assert node["deploy_status"] == "Failed"
    assert "exit 1" in node["deploy"]["error"]

    # Applied -> Synced, even if the last report says done
    done = dict(deploy, state="done", message="Deployment finished")
    client.post(
        "/api/cluster/heartbeat",
        headers=auth,
        json={"node_id": "worker-gpu-1", "applied_revision": "rev-1", "deploy": done},
    )
    node = manager.get_node("worker-gpu-1")
    assert node["synced"] is True
    assert node["deploy_status"] == "Synced"

    # Unknown state is normalized to idle
    client.post(
        "/api/cluster/heartbeat",
        headers=auth,
        json={"node_id": "worker-gpu-1", "applied_revision": "rev-1", "deploy": {"state": "weird"}},
    )
    assert manager.get_node("worker-gpu-1")["deploy"]["state"] == "idle"

    # Progress survives a manager restart, and the column is added to a pre-existing table
    assert ClusterManager(db, renderer=StackRenderer(), agent_client=fake_agent).get_node("worker-gpu-1")["deploy"]["state"] == "idle"


def test_deploy_json_column_migrates_existing_cluster_nodes(db, fake_agent):
    # Simulate a cluster_nodes table created before deploy progress existed
    ClusterManager(db, renderer=StackRenderer(), agent_client=fake_agent)
    with db.get_connection() as conn:
        conn.execute("ALTER TABLE cluster_nodes DROP COLUMN deploy_json")
        conn.execute("INSERT INTO cluster_nodes (node_id, auth_token) VALUES ('old-node', 'tok')")
        conn.commit()

    mgr = ClusterManager(db, renderer=StackRenderer(), agent_client=fake_agent)
    node = mgr.get_node("old-node")
    assert node["deploy"] == {}
    assert node["deploy_status"] == "Synced"
    assert mgr.record_heartbeat("old-node", "tok", {"deploy": {"state": "downloading"}}) is not None
    assert mgr.get_node("old-node")["deploy_status"] == "Downloading"


def test_heartbeat_model_download_progress_fields(client, manager, fake_agent):
    manager.pair_node("https://192.168.2.177:8443", "654321", hub_url="http://192.168.2.39:8000")
    token = fake_agent.pair_calls[0][2]["auth_token"]
    auth = {"Authorization": f"Bearer {token}"}

    def beat(deploy):
        res = client.post(
            "/api/cluster/heartbeat",
            headers=auth,
            json={"node_id": "worker-gpu-1", "applied_revision": "", "deploy": deploy},
        )
        assert res.status_code == 200
        return manager.get_node("worker-gpu-1")["deploy"]

    base = {"state": "downloading_models", "target_revision": "rev-1", "started_at": 1797900000}

    # Newer agent reports determinate progress across all model files
    stored = beat(dict(base, message="Downloading qwen (1/8): 9.0 / 24.5 GB (37%)",
                       progress_bytes=9 * 1024**3, progress_total_bytes=24 * 1024**3 + 512 * 1024**2,
                       progress_pct=36.7, progress_speed_bps=18.4 * 1024**2))
    assert stored["progress_total_bytes"] == 24 * 1024**3 + 512 * 1024**2
    assert stored["progress_bytes"] == 9 * 1024**3
    assert stored["progress_pct"] == 36.7
    assert stored["progress_speed_bps"] == 18.4 * 1024**2
    listed = client.get("/api/cluster/nodes", headers={"Authorization": "Bearer admin-jwt"}).json()["nodes"]
    assert listed[0]["deploy"]["progress_pct"] == 36.7

    # Bytes above the total are clamped
    stored = beat(dict(base, progress_bytes=5000, progress_total_bytes=1000))
    assert stored["progress_bytes"] == 1000
    assert stored["progress_pct"] == 100.0

    # Older agent (no progress fields), unknown total, or garbage: no progress fields stored
    for deploy in (
        dict(base, message="Downloading qwen (1/8): 9.0 GB"),
        dict(base, progress_bytes=10, progress_total_bytes=0, progress_pct=-1),
        dict(base, progress_bytes="x", progress_total_bytes="y"),
        dict(base, state="building", progress_bytes=0, progress_total_bytes=0, progress_pct=-1),
    ):
        stored = beat(deploy)
        assert "progress_pct" not in stored
        assert "progress_total_bytes" not in stored


def test_cluster_ui_renders_determinate_download_progress_bar(client):
    for path, renderer in (("/cluster", "renderNodeStackLine(n, true)"), ("/dashboard", "renderNodeStackLine(n, false)")):
        html = client.get(path).text
        assert "function deployBarHtml(d, finished)" in html
        assert "deployBarHtml(d, failed || canceled)" in html
        assert '<div class="deploy-bar determinate"><span style="width:' in html
        assert ".deploy-bar.determinate > span" in html
        assert renderer in html


def test_cluster_ui_renders_deploy_progress_strip(client):
    ui = client.get("/cluster")
    assert ui.status_code == 200
    assert "function renderNodeStackLine(n, withCancel)" in ui.text
    assert "renderNodeStackLine(n, true)" in ui.text
    assert "deploy_status" in ui.text


def test_hub_manager_node_cards_split_agent_and_stack_and_deploy_logs_moved_to_logs(client):
    cluster = client.get("/cluster").text
    dashboard = client.get("/dashboard").text
    # shared copy helper with a fallback for plain http on the LAN
    assert "async function copyToClipboard(text)" in cluster
    assert 'document.execCommand("copy")' in cluster
    assert 'button[data-copy-log]' in cluster
    for html in (cluster, dashboard):
        # separate Agent and Stack lines, each with its own status dot
        assert "renderNodeAgentLine(n)" in html
        assert "renderNodeStackLine(n, " in html
        assert "function nodeStatusLineHtml(labelKey, dot, bodyHtml, extraHtml)" in html
        # the inline deploy log and its Copy button left the cards; failures link to the Deploy source in Logs
        assert 'data-deploy-log="' not in html
        assert "Deploy log" not in html
        assert "deployLogIsOpen" not in html
        assert "trackDeployLogToggles(" not in html
        assert 'nodeLogHref(nodeId, service)' in html
        assert 'nodeViewLogHtml(n.node_id, "deploy")' in html
        assert 'nodeViewLogHtml(n.node_id, "agent-update")' in html
        # the Pending / Ready chips in the card corner are gone, runtime state moved to the Stack line
        assert "runtimeBadge(n)" not in html
        assert "deployBadge(n)" not in html
        assert "fmtNodeContainers(n.containers)" in html
        assert "hasSelectionInside(" in html
    assert 'data-copy-log="compose_' in cluster
    assert 'id="logCopy"' in client.get("/logs").text
    assert "dbg-text-wrap" in client.get("/protocols").text


def test_planner_model_choices_and_dynamic_role_estimates():
    from app.cluster.cluster_planner import ClusterPlanner

    registry_path = Path(__file__).resolve().parents[2] / "node" / "data" / "registry.json"
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    planner = ClusterPlanner(registry_path)

    choices = planner.get_model_choices()
    assert set(choices) == {"llama", "instruct_llama", "tts", "image_sfw", "image_nsfw", "camera_detection"}
    llm_ids = {m["id"] for m in choices["llama"]}
    assert "cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-Q6_K_L" in llm_ids
    assert "cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-Q4_K_L" in llm_ids
    assert "Qwen3-4B-Instruct-2507-Q4_K_M" not in llm_ids
    assert not {"laya-F16", "laya-Q8_0"} & llm_ids
    instruct_ids = {m["id"] for m in choices["instruct_llama"]}
    assert instruct_ids == {
        name for name, entry in registry.items()
        if isinstance(entry, dict) and entry.get("type") == "instruct_llm"
    }
    assert {"Qwen3-4B-Instruct-2507-Q4_K_M", "meta-llama-3.1-8b-instruct-abliterated.Q6_K"} <= instruct_ids
    assert not {"laya-F16", "laya-Q8_0"} & instruct_ids
    assert all(m["type"] == "instruct_llm" for m in choices["instruct_llama"])
    tts_ids = {m["id"] for m in choices["tts"]}
    assert {"chatterbox", "chatterbox_multilingual"}.issubset(tts_ids)
    img_ids = {m["id"] for m in choices["image_sfw"]}
    assert {"DreamShaperXL_Turbo_V2-SFW", "lustifyNSFWCheckpoint_zenithV9"}.issubset(img_ids)

    # Check llama tuning block and comment labels are exposed
    dolphin = next(m for m in choices["llama"] if m["id"] == "cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-Q6_K_L")
    assert dolphin["llama"]["max_context"] == 16384
    lustify = next(m for m in choices["image_nsfw"] if m["id"] == "lustifyNSFWCheckpoint_zenithV9")
    assert "NSFW" in lustify["comment"]
    assert lustify["needs_sdxl_config"] is True

    # Dynamic estimates: smaller LLM + SFW & NSFW image models
    est = planner.role_estimates_for({
        "llama": "cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-Q4_K_L",
        "tts": "chatterbox_multilingual",
        "image_sfw": "DreamShaperXL_Turbo_V2-SFW",
        "image_nsfw": "lustifyNSFWCheckpoint_zenithV9",
    })
    q4_res = registry["cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-Q4_K_L"]["resources"]
    assert est["llama"]["vram_gb"] == round(q4_res["vram_gb"], 2)
    assert est["llama"]["disk_gb"] == round(q4_res["disk_gb"], 2)

    sfw_res = registry["DreamShaperXL_Turbo_V2-SFW"]["resources"]
    nsfw_res = registry["lustifyNSFWCheckpoint_zenithV9"]["resources"]
    sdxl_res = registry["sdxl-base-config"]["resources"]
    assert est["image_gen"]["vram_gb"] == round(max(sfw_res["vram_gb"], nsfw_res["vram_gb"]), 2)
    assert est["image_gen"]["ram_gb"] == round(max(sfw_res["ram_gb"], nsfw_res["ram_gb"]), 2)
    assert est["image_gen"]["disk_gb"] == round(sfw_res["disk_gb"] + nsfw_res["disk_gb"] + sdxl_res["disk_gb"], 2)

    # Same SFW & NSFW model does not double-count disk
    same_img = planner.role_estimates_for({
        "image_sfw": "DreamShaperXL_Turbo_V2-SFW",
        "image_nsfw": "DreamShaperXL_Turbo_V2-SFW",
    })
    assert same_img["image_gen"]["disk_gb"] == round(sfw_res["disk_gb"], 2)


def test_stack_renderer_model_paths_tuning_and_full_infrastructure_json():
    renderer = StackRenderer()
    llama_path = renderer.resolve_model_file("cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-Q6_K_L")
    instruct_path = renderer.resolve_model_file("Qwen3-4B-Instruct-2507-Q4_K_M")
    assert llama_path.startswith("/models/llm/") and llama_path.endswith(".gguf")
    assert instruct_path.startswith("/models/llm/") and instruct_path.endswith(".gguf")

    cluster_nodes = [
        {
            "node_id": "hub-1",
            "mode": "hub",
            "ip": "192.168.2.39",
            "hostname": "hubbox",
            "roles": ["hub", "llama", "embedding"],
            "settings": {
                "host_models_dir": "/data/models",
                "node_port": 7346,
                "llama_server_port": 8080,
                "llama": {"max_context": 24576, "n_parallel": 3, "flash_attn": "auto"},
            },
        },
        {
            "node_id": "worker-1",
            "mode": "worker",
            "ip": "192.168.2.239",
            "hostname": "gpuworker",
            "roles": ["image_gen", "tts", "stt", "decision", "instruct_llama", "cameras"],
            "settings": {
                "node_port": 7400,
                "stt_workers": 6,
                "instruct_server_port": 8091,
            },
        },
    ]

    rendered = renderer.render(
        revision="rev-9",
        roles=["hub", "llama", "embedding"],
        gpu_backend="amd",
        cluster_name="prod",
        source_url="/srv/src",
        hub_url="http://192.168.2.39:8000",
        models={
            "llama": "cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-Q6_K_L",
            "instruct_llama": "Qwen3-4B-Instruct-2507-Q4_K_M",
            "tts": "chatterbox_multilingual",
            "image_sfw": "DreamShaperXL_Turbo_V2-SFW",
            "image_nsfw": "lustifyNSFWCheckpoint_zenithV9",
        },
        node_settings=cluster_nodes[0]["settings"],
        cluster_advanced={
            "signup_mode": "invite",
            "hf_token": "hf_test_secret",
            "camera_detection": "false",
            "go2rtc_api_port": 1990,
            "file_share": "webdav",
            "nomad_url": "http://192.168.2.10:8080",
        },
        cluster_nodes=cluster_nodes,
        current_node_id="hub-1",
    )

    env = rendered["env_file"]
    assert f"LLAMA_SERVER_MODEL={llama_path}" in env
    assert f"INSTRUCT_SERVER_MODEL={instruct_path}" in env
    assert "LLAMA_SERVER_MAX_CONTEXT=24576" in env
    assert "LLAMA_SERVER_N_PARALLEL=3" in env
    assert "LLAMA_SERVER_FLASH_ATTN=auto" in env
    assert "LLAMA_SERVER_GPU_LAYERS=-1" in env  # from registry llama block
    assert "HOST_MODELS_DIR=/data/models" in env
    assert "NODE_PORT=7346" in env
    assert "TTS_MODEL=chatterbox_multilingual" in env
    assert "IMAGE_MODEL_SFW=DreamShaperXL_Turbo_V2-SFW" in env
    assert "IMAGE_MODEL_NSFW=lustifyNSFWCheckpoint_zenithV9" in env
    assert "HF_TOKEN=hf_test_secret" in env
    assert "SIGNUP_MODE=invite" in env
    assert "HUB_FILE_SHARE=webdav" in env
    assert "NOMAD_URL=http://192.168.2.10:8080" in env
    assert "CAMERA_DETECTION=false" in env
    assert "GO2RTC_API_PORT=1990" in env

    infra = json.loads(rendered["extra_files"]["config/infrastructure.json"])
    assert len(infra["hosts"]) == 2
    hub_host = infra["hosts"][0]
    worker_host = infra["hosts"][1]
    assert hub_host["addr"] == "host.docker.internal"
    assert hub_host["hub"]["signup_mode"] == "invite"
    assert hub_host["node"]["port"] == 7346
    hub_svc_types = [s["type"] for s in hub_host["node"]["services"]]
    assert hub_svc_types == ["text_to_text", "text_to_embedding"]
    assert hub_host["node"]["services"][0]["max_context"] == 24576

    assert worker_host["addr"] == "192.168.2.239"
    assert worker_host["node"]["port"] == 7400
    worker_svcs = {s["type"]: s for s in worker_host["node"]["services"]}
    assert set(worker_svcs) == {
        "text_to_instruct",
        "text_to_image",
        "text_to_speech",
        "speech_to_text",
        "text_to_decision",
        "camera_relay",
    }
    assert worker_svcs["text_to_instruct"]["port"] == 8091
    assert worker_svcs["text_to_speech"]["model"] == "chatterbox_multilingual"
    assert worker_svcs["speech_to_text"]["workers"] == 6


def test_node_settings_persistence_and_column_migration(client, db, fake_agent):
    _insert_planner_nodes(db)
    headers = {"Authorization": "Bearer admin-jwt"}

    resp = client.put(
        "/api/cluster/nodes/hub-amd/roles",
        headers=headers,
        json={
            "roles": ["hub", "llama"],
            "gpu_backend": "amd",
            "source_url": "/srv/src",
            "settings": {
                "host_models_dir": "/mnt/models",
                "node_port": 7350,
                "llama_server_port": 8085,
                "stt_workers": 5,
                "llama": {"max_context": 20480, "temp": 0.6, "flash_attn": "on", "extra_args": "--mlock"},
            },
        },
    )
    assert resp.status_code == 200
    node = resp.json()
    assert node["settings"]["host_models_dir"] == "/mnt/models"
    assert node["settings"]["node_port"] == 7350
    assert node["settings"]["llama"]["max_context"] == 20480
    assert node["settings"]["llama"]["extra_args"] == "--mlock"

    compose = client.get("/api/cluster/nodes/hub-amd/compose", headers=headers).json()
    assert "HOST_MODELS_DIR=/mnt/models" in compose["env_file"]
    assert "NODE_PORT=7350" in compose["env_file"]
    assert "LLAMA_SERVER_PORT=8085" in compose["env_file"]
    assert "LLAMA_SERVER_MAX_CONTEXT=20480" in compose["env_file"]
    assert "LLAMA_SERVER_EXTRA_ARGS=--mlock" in compose["env_file"]

    # Migration on a pre-existing table without settings_json
    with db.get_connection() as conn:
        conn.execute("DROP TABLE IF EXISTS cluster_nodes")
        conn.execute("""
            CREATE TABLE cluster_nodes (
                node_id TEXT PRIMARY KEY,
                hostname TEXT NOT NULL DEFAULT '',
                agent_url TEXT NOT NULL DEFAULT '',
                cert_fingerprint TEXT NOT NULL DEFAULT '',
                auth_token TEXT NOT NULL,
                mode TEXT NOT NULL DEFAULT 'worker',
                cluster_name TEXT NOT NULL DEFAULT '',
                roles_json TEXT NOT NULL DEFAULT '[]',
                gpu_backend TEXT NOT NULL DEFAULT 'cpu',
                source_url TEXT NOT NULL DEFAULT '',
                source_sha256 TEXT NOT NULL DEFAULT '',
                desired_revision TEXT NOT NULL DEFAULT '',
                applied_revision TEXT NOT NULL DEFAULT '',
                hardware_json TEXT NOT NULL DEFAULT '{}',
                containers_json TEXT NOT NULL DEFAULT '[]',
                last_seen_at TEXT DEFAULT NULL,
                last_error TEXT NOT NULL DEFAULT '',
                agent_version TEXT NOT NULL DEFAULT '',
                deploy_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.commit()
    migrated = ClusterManager(db=db, agent_client=fake_agent)
    with db.get_connection() as conn:
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(cluster_nodes)")}
    assert "settings_json" in cols
    assert migrated.list_nodes() == []


def test_cluster_models_and_advanced_settings_api(client, db):
    _insert_planner_nodes(db)
    headers = {"Authorization": "Bearer admin-jwt"}

    listed = client.get("/api/cluster/nodes", headers=headers).json()
    assert "model_choices" in listed
    assert "models" in listed
    assert listed["settings"]["advanced"]["signup_mode"] == "invite"
    assert listed["settings"]["advanced"]["hf_token_set"] is False
    assert "hf_token" not in listed["settings"]["advanced"]

    # Apply roles + model selection
    applied = client.post(
        "/api/cluster/plan/apply",
        headers=headers,
        json={
            "role_assignments": {"llama": "hub-amd", "image_gen": "worker-nv"},
            "models": {
                "llama": "cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-Q4_K_L",
                "image_sfw": "DreamShaperXL_Turbo_V2-SFW",
                "image_nsfw": "lustifySDXLNSFW_ggwpV7",
            },
        },
    )
    assert applied.status_code == 200
    assert applied.json()["settings"]["models"]["llama"] == "cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-Q4_K_L"
    assert applied.json()["settings"]["models"]["image_nsfw"] == "lustifySDXLNSFW_ggwpV7"

    # Changing only image_nsfw bumps both image_gen node and hub
    before_revs = {n["node_id"]: n["desired_revision"] for n in applied.json()["nodes"]}
    applied2 = client.post(
        "/api/cluster/plan/apply",
        headers=headers,
        json={
            "role_assignments": {"llama": "hub-amd", "image_gen": "worker-nv"},
            "models": {"image_nsfw": "lustifyNSFWCheckpoint_zenithV9"},
        },
    )
    assert applied2.status_code == 200
    after_revs = {n["node_id"]: n["desired_revision"] for n in applied2.json()["nodes"]}
    assert after_revs["hub-amd"] != before_revs["hub-amd"]
    assert after_revs["worker-nv"] != before_revs["worker-nv"]

    # Cluster-level Advanced settings + masked HF token
    upd = client.put(
        "/api/cluster/settings",
        headers=headers,
        json={
            "advanced": {
                "signup_mode": "invite",
                "maintenance_batch": 80,
                "hf_token": "hf_super_secret_123",
                "camera_detection": "false",
            }
        },
    )
    assert upd.status_code == 200
    adv = upd.json()["advanced"]
    assert adv["signup_mode"] == "invite"
    assert adv["maintenance_batch"] == 80
    assert adv["camera_detection"] == "false"
    assert adv["hf_token_set"] is True
    assert "hf_super_secret_123" not in json.dumps(upd.json())

    # Preview compose masks HF_TOKEN
    preview = client.get("/api/cluster/nodes/worker-nv/compose", headers=headers).json()
    assert "hf_super_secret_123" not in preview["env_file"]
    assert "HF_TOKEN=***" in preview["env_file"]

    # Heartbeat delivers real HF_TOKEN in desired_stack
    with db.get_connection() as conn:
        token = conn.execute("SELECT auth_token FROM cluster_nodes WHERE node_id = 'worker-nv'").fetchone()["auth_token"]
    hb = client.post(
        "/api/cluster/heartbeat",
        headers={"Authorization": f"Bearer {token}"},
        json={"node_id": "worker-nv", "applied_revision": "rev-0"},
    )
    assert hb.status_code == 200
    assert "HF_TOKEN=hf_super_secret_123" in hb.json()["desired_stack"]["env_file"]

    # Clear HF token
    cleared = client.put("/api/cluster/settings", headers=headers, json={"advanced": {"clear_hf_token": True}})
    assert cleared.json()["advanced"]["hf_token_set"] is False


def test_cluster_ui_renders_model_pickers_and_advanced_sections(client):
    html = client.get("/cluster").text
    for needle in (
        "renderServiceModels",
        "effectiveRoleEstimates",
        "model_select",
        "image_sfw",
        "image_nsfw",
        'tr("cluster.node_runtime_paths")',
        "Primary LLM Advanced",
        "Instruct Model Advanced",
        "Speech-to-Text Advanced",
        "Hub &amp; Access",
        "Maintenance &amp; Tasks",
        "File Sharing",
        "<summary>Jobs</summary>",
        "<summary>Sandbox</summary>",
        "<summary>Project Indexing</summary>",
        "<summary>Cameras</summary>",
        "advHfToken",
    ):
        if needle == "model_select":
            assert "model-select" in html
        else:
            assert needle in html


def test_image_tasks_respect_env_model_defaults(monkeypatch):
    from app.tasks.generate_image_task import GenerateImageTask

    class DummyDB:
        def add_generated_image_pending(self, *args, **kwargs):
            return 1

    monkeypatch.setenv("IMAGE_MODEL_SFW", "DreamShaperXL_Turbo_v2")
    task = GenerateImageTask(1, "a red barn", DummyDB(), None, seed=42)
    assert task.build_request(0).model == "DreamShaperXL_Turbo_v2"

    monkeypatch.delenv("IMAGE_MODEL_SFW", raising=False)
    task2 = GenerateImageTask(1, "a red barn", DummyDB(), None, seed=42)
    assert task2.build_request(0).model == "DreamShaperXL_Turbo_V2-SFW"


def test_planner_instruct_choices_fall_back_to_llms_without_instruct_entries(tmp_path):
    from app.cluster.cluster_planner import ClusterPlanner

    registry_path = tmp_path / "registry.json"
    registry_path.write_text(json.dumps({
        "chat-a": {"type": "llm", "resources": {"disk_gb": 1.0, "vram_gb": 1.0, "ram_gb": 1.0}},
        "laya-F16": {"type": "decision"},
    }), encoding="utf-8")
    choices = ClusterPlanner(registry_path).get_model_choices()
    assert [m["id"] for m in choices["llama"]] == ["chat-a"]
    assert [m["id"] for m in choices["instruct_llama"]] == ["chat-a"]

    registry_path.write_text(json.dumps({
        "chat-a": {"type": "llm"},
        "small-instruct": {"type": "instruct_llm"},
        "laya-Q8_0": {"type": "decision"},
    }), encoding="utf-8")
    choices = ClusterPlanner(registry_path).get_model_choices()
    assert [m["id"] for m in choices["llama"]] == ["chat-a"]
    assert [m["id"] for m in choices["instruct_llama"]] == ["small-instruct"]


def _root_location(client):
    root = client.get("/", follow_redirects=False)
    assert root.status_code == 302
    return root.headers["location"]


def _set_node(db, node_id, **columns):
    with db.get_connection() as conn:
        for name, value in columns.items():
            conn.execute(f"UPDATE cluster_nodes SET {name} = ? WHERE node_id = ?", (value, node_id))
        conn.commit()


def test_root_redirects_to_cluster_while_cluster_is_empty(client, manager):
    # #330 nothing paired or deployed yet: "/" opens Cluster
    assert manager.list_nodes() == []
    assert _root_location(client) == "/cluster"


def test_root_redirects_to_cluster_until_bootstrap_hub_is_deployed(client, db, manager, monkeypatch):
    monkeypatch.setenv("RUECKGRAT_HUB_NODE_ID", "hub-node-1")
    monkeypatch.setenv("RUECKGRAT_HUB_AGENT_TOKEN", "hub-token")
    hub_mgr = ClusterManager(db, agent_client=manager._agent_client)
    app = FastAPI()
    app.include_router(ClusterRouter(lambda: hub_mgr, lambda request: "martin").get_router())
    hub_client = TestClient(app)
    # freshly installed hub: only the bootstrap hub stack, Cluster Setup never deployed it
    assert _root_location(hub_client) == "/cluster"

    _set_node(db, "hub-node-1", desired_revision="rev-1")
    assert _root_location(hub_client) == "/cluster"

    _set_node(db, "hub-node-1", applied_revision="rev-1")
    assert hub_mgr.get_node("hub-node-1")["deploy_status"] == "Synced"
    assert _root_location(hub_client) == "/dashboard"


def test_root_redirects_to_cluster_while_nodes_are_not_in_sync(client, db, manager, fake_agent):
    manager.pair_node("https://192.168.2.177:8443", "654321", hub_url="http://192.168.2.39:8000")
    token = fake_agent.pair_calls[0][2]["auth_token"]
    # freshly paired node, never deployed
    assert _root_location(client) == "/cluster"

    manager.update_node_roles("worker-gpu-1", ["stt", "tts"], gpu_backend="nvidia")
    assert manager.get_node("worker-gpu-1")["deploy_status"] == "Pending"
    assert _root_location(client) == "/cluster"

    # deploying
    client.post("/api/cluster/heartbeat", headers={"Authorization": f"Bearer {token}"},
                json={"node_id": "worker-gpu-1", "applied_revision": "", "deploy": {"state": "building", "target_revision": "rev-1"}})
    assert manager.get_node("worker-gpu-1")["deploy_status"] == "Building"
    assert _root_location(client) == "/cluster"

    # failed
    client.post("/api/cluster/heartbeat", headers={"Authorization": f"Bearer {token}"},
                json={"node_id": "worker-gpu-1", "applied_revision": "", "deploy": {"state": "failed", "target_revision": "rev-1"}})
    assert manager.get_node("worker-gpu-1")["deploy_status"] == "Failed"
    assert _root_location(client) == "/cluster"

    # applied: installed and in sync -> Dashboard
    client.post("/api/cluster/heartbeat", headers={"Authorization": f"Bearer {token}"},
                json={"node_id": "worker-gpu-1", "applied_revision": "rev-1", "deploy": {"state": "done", "target_revision": "rev-1"}})
    assert manager.get_node("worker-gpu-1")["deploy_status"] == "Synced"
    assert manager.is_cluster_installed()
    assert _root_location(client) == "/dashboard"

    # settings saved without a deploy (pending_deploy) -> Cluster again until Apply & Deploy
    manager._mark_pending_deploy()
    assert _root_location(client) == "/cluster"
    manager.deploy_undeployed_nodes()
    assert _root_location(client) == "/cluster"
    _set_node(db, "worker-gpu-1", applied_revision=manager.get_node("worker-gpu-1")["desired_revision"])
    assert _root_location(client) == "/dashboard"


def test_root_redirects_to_cluster_when_one_of_several_nodes_is_out_of_sync(client, db, manager, fake_agent):
    manager.pair_node("https://192.168.2.177:8443", "654321", hub_url="http://192.168.2.39:8000")
    _set_node(db, "worker-gpu-1", desired_revision="rev-2", applied_revision="rev-2")
    assert _root_location(client) == "/dashboard"

    with db.get_connection() as conn:
        conn.execute(
            "INSERT INTO cluster_nodes (node_id, hostname, agent_url, auth_token, mode, roles_json) "
            "VALUES ('worker-2', 'second', 'https://192.168.2.239:8443', 'tok', 'worker', '[\"tts\"]')"
        )
        conn.commit()
    # the second node is paired but never deployed
    assert _root_location(client) == "/cluster"
    _set_node(db, "worker-2", desired_revision="rev-1", applied_revision="rev-1", canceled_revision=0)
    assert _root_location(client) == "/dashboard"

    # canceled deploy on one node
    _set_node(db, "worker-2", desired_revision="rev-2", canceled_revision=2)
    assert manager.get_node("worker-2")["deploy_status"] == "Canceled"
    assert _root_location(client) == "/cluster"


def test_dashboard_ui_uses_shared_hub_management_shell(client):
    ui = client.get("/dashboard")
    assert ui.status_code == 200
    assert "text/html" in ui.headers["content-type"]
    html = ui.text
    assert 'href="/dashboard"' in html
    assert 'href="/cluster"' in html
    assert 'id="headerCluster"' in html
    assert 'id="loginBox"' in html
    assert 'id="logoutBtn"' in html
    assert 'id="dashSummary"' in html
    assert 'id="capStrip"' in html
    assert 'id="dashNodeGrid"' in html
    assert 'id="dashLlmLive"' in html
    assert 'id="dashServiceTable"' not in html
    assert "Active Services &amp; Models" not in html
    assert "renderDashServices" not in html
    assert 'id="dashActivityGrid"' in html
    assert "/api/dashboard" in html
    assert "rg_cluster_jwt" in html

    cluster = client.get("/cluster").text
    assert "Cluster Settings" in cluster
    assert 'href="/dashboard"' in cluster
    assert 'href="/cluster"' in cluster


def test_dashboard_api_requires_auth_and_returns_overview(client, db, fake_agent):
    headers = {"Authorization": "Bearer admin-jwt"}
    assert client.get("/api/dashboard").status_code == 401

    # Lightweight test app without app.state.infrastructure / app.state.db still answers
    empty = client.get("/api/dashboard", headers=headers)
    assert empty.status_code == 200
    data = empty.json()
    assert data["hub"]["available"] is False
    assert data["stats"]["available"] is False
    assert data["cluster"]["nodes_total"] == 0
    assert data["nodes"] == []

    paired = client.post(
        "/api/cluster/nodes/pair",
        headers=headers,
        json={"agent_url": "https://192.168.2.177:8443", "pairing_code": "111222"},
    )
    assert paired.status_code == 200
    roles = client.put(
        "/api/cluster/nodes/worker-gpu-1/roles",
        headers=headers,
        json={"roles": ["tts", "llama"], "gpu_backend": "nvidia"},
    )
    assert roles.status_code == 200
    client.put("/api/cluster/settings", headers=headers, json={"cluster_name": "homelab"})

    res = client.get("/api/dashboard", headers=headers)
    assert res.status_code == 200
    data = res.json()
    for key in ("hub", "cluster", "nodes", "models", "role_estimates", "services", "stats"):
        assert key in data
    assert data["cluster"]["name"] == "homelab"
    assert data["cluster"]["nodes_total"] == 1
    assert set(data["cluster"]["deploy"]) == {"synced", "deploying", "pending", "failed", "canceled"}
    assert "containers_running" in data["cluster"] and "containers_total" in data["cluster"]
    assert data["nodes"][0]["node_id"] == "worker-gpu-1"
    assert "auth_token" not in data["nodes"][0]
    for slot in ("llama", "instruct_llama", "tts", "image_sfw", "image_nsfw"):
        assert slot in data["models"]
    services = {s["role"]: s for s in data["services"]}
    assert services["tts"]["node_id"] == "worker-gpu-1"
    assert services["llama"]["models"][0]["slot"] == "llama"
    assert services["tts"]["models"][0]["id"] == data["models"]["tts"]
    for key in ("users", "active_users", "running_agent_jobs", "cameras", "cameras_online", "memory"):
        assert key in data["stats"]


def test_dashboard_api_reads_hub_state_and_db_stats(manager, db):
    app = FastAPI()
    db.create_user("martin", "hash", is_admin=True)

    def fake_user(request: Request) -> str:
        if request.headers.get("authorization") != "Bearer admin-jwt":
            raise HTTPException(status_code=401, detail="Unauthorized")
        return "martin"

    class FakeNode:
        def __init__(self, ok):
            self.ok = ok

    class FakeStatus:
        nodes = [FakeNode(True), FakeNode(False)]

    class FakeInfrastructure:
        def get_status(self):
            return FakeStatus()

        def capabilities(self):
            return {"llm": True, "tts": False, "internet": True}

        def expected(self):
            return ["llm", "tts", "internet"]

    app.state.infrastructure = FakeInfrastructure()
    app.state.db = db
    app.include_router(ClusterRouter(lambda: manager, fake_user, hub_version="9.9.9").get_router())
    full = TestClient(app)

    data = full.get("/api/dashboard", headers={"Authorization": "Bearer admin-jwt"}).json()
    assert data["hub"]["available"] is True
    assert data["hub"]["status"] == "degraded"
    assert data["hub"]["version"] == "9.9.9"
    assert data["hub"]["capabilities"]["llm"] is True
    assert "tts" in data["hub"]["expected"]
    assert data["stats"]["available"] is True
    assert data["stats"]["users"] == db.hub_stats()["users"]
    assert data["stats"]["cameras"] == len(db.get_cameras())


def _dashboard_app(manager, db, cameras=None):
    app = FastAPI()
    db.create_user("martin", "hash", is_admin=True)

    def fake_user(request: Request) -> str:
        if request.headers.get("authorization") != "Bearer admin-jwt":
            raise HTTPException(status_code=401, detail="Unauthorized")
        return "martin"

    app.state.db = db
    if cameras is not None:
        app.state.cameras = cameras
    app.include_router(ClusterRouter(lambda: manager, fake_user, hub_version="9.9.9").get_router())
    return TestClient(app)


def _dashboard_stats(client):
    return client.get("/api/dashboard", headers={"Authorization": "Bearer admin-jwt"}).json()["stats"]


def test_dashboard_active_users_count_the_last_24_hours(manager, db):
    from datetime import timedelta
    now = datetime.now(timezone.utc)
    ids = {}
    for name in ("recent_message", "day_old_login", "old_message", "idle"):
        db.create_user(name, "hash")
        ids[name] = db.get_user_id(name)
    contact = db.create_contact(ids["recent_message"], "aiko")
    recent = db.create_conversation(ids["recent_message"], contact)
    contact = db.create_contact(ids["old_message"], "aiko")
    old = db.create_conversation(ids["old_message"], contact)
    recent_message = db.add_message(recent, "user", "hi", "recent_message")
    old_message = db.add_message(old, "user", "hi", "old_message")
    db.add_refresh_token(ids["day_old_login"], "token-day-old", 30)
    stamp = lambda t: t.strftime("%Y-%m-%d %H:%M:%S")
    with db.get_connection() as conn:
        conn.execute("UPDATE messages SET timestamp = ? WHERE id = ?", (stamp(now - timedelta(hours=2)), recent_message))
        conn.execute("UPDATE messages SET timestamp = ? WHERE id = ?", (stamp(now - timedelta(hours=30)), old_message))
        # logged in 20 hours ago: outside 10 minutes, inside 24 hours
        conn.execute("UPDATE refresh_tokens SET created_at = ? WHERE user_id = ?",
                     ((now - timedelta(hours=20)).isoformat(timespec="seconds"), ids["day_old_login"]))
        conn.commit()

    assert db.hub_stats()["active_users"] == 2
    assert db.hub_stats(active_minutes=10)["active_users"] == 0
    stats = _dashboard_stats(_dashboard_app(manager, db))
    assert stats["active_users"] == 2
    assert "active_last_10min" not in stats


def test_dashboard_cameras_count_online_of_total(manager, db):
    user = db.create_user("ann", "hash")
    cams = db.save_cameras(user, [{"uid": f"host:10.0.0.{i}", "host": f"10.0.0.{i}"} for i in range(1, 6)])
    ok, interrupted, down, needs_login, disabled = cams
    for camera in (ok, interrupted, down, disabled):
        db.set_camera_streams(camera, [{"kind": "main", "url": "rtsp://x"}], "ok")
    db.set_camera_streams(needs_login, [], "needs login")
    db.update_camera(disabled, enabled=False)
    db.save_camera_event(interrupted, user, {"uid": "f1", "kind": "feed_interrupted", "started_at": 1.0, "ended_at": None}, "", "", "", [])
    db.save_camera_event(down, user, {"uid": "f2", "kind": "camera_down", "started_at": 1.0, "ended_at": None}, "", "", "", [])
    # an interruption that ended does not count against the camera
    db.save_camera_event(ok, user, {"uid": "f3", "kind": "feed_interrupted", "started_at": 1.0, "ended_at": 2.0}, "", "", "", [])

    assert db.cameras_online() == 1
    stats = _dashboard_stats(_dashboard_app(manager, db))
    assert (stats["cameras_online"], stats["cameras"]) == (1, 5)

    class RelayDown:
        def available(self):
            return False

    stats = _dashboard_stats(_dashboard_app(manager, db, RelayDown()))
    assert (stats["cameras_online"], stats["cameras"]) == (0, 5)


def test_dashboard_activity_section_is_renamed_and_shows_the_new_windows(client):
    html = client.get("/dashboard").text
    assert "<h2>Activity</h2>" in html
    assert "Hub Activity" not in html
    assert 'activityItem(escapeHtml(tr("dash.active_users")), stats.active_users || 0, escapeHtml(tr("dash.last_24h")))' in html
    assert "last 10 min" not in html
    assert 'activityItem(escapeHtml(tr("dash.cameras")), (stats.cameras_online || 0)' in html and 'escapeHtml(tr("dash.online_lower"))) +' in html


def test_stack_renderer_hub_renders_caddy_and_caddyfile_without_agent_port_collision():
    renderer = StackRenderer()
    stack = renderer.render(
        revision="rev-10",
        roles=["hub"],
        gpu_backend="cpu",
        cluster_name="home",
        source_url="https://example.com/src.tar.gz",
        hub_url="http://192.168.2.39:8000",
        cluster_advanced={
            "caddy_host": "hub.local",
            "caddy_extra_hosts": "192.168.2.99, chat.lan",
            "caddy_https_port": 443,
            "caddy_http_port": 80,
        },
        cluster_nodes=[
            {"node_id": "hub-1", "mode": "hub", "roles": ["hub"], "ip": "192.168.2.39", "hostname": "debian-hub"},
        ],
    )
    assert "  caddy:\n" in stack["compose_yml"]
    assert "image: caddy:latest" in stack["compose_yml"]
    assert '"${CADDY_HTTPS_PORT:-443}:443"' in stack["compose_yml"]
    assert '"${CADDY_HTTP_PORT:-80}:80"' in stack["compose_yml"]
    assert '"${HUB_PORT:-14223}:${HUB_PORT:-14223}"' in stack["compose_yml"]
    assert "8443" not in stack["compose_yml"]
    assert "caddy_data:" in stack["compose_yml"]
    assert "caddy_config:" in stack["compose_yml"]
    assert "CADDY_HTTPS_PORT=443" in stack["env_file"]
    assert "HUB_HOST=hub.local" in stack["env_file"]

    caddyfile = stack["extra_files"]["caddy/Caddyfile"]
    assert "hub.local" in caddyfile
    assert "localhost" in caddyfile
    assert "127.0.0.1" in caddyfile
    assert "192.168.2.39" in caddyfile
    assert "192.168.2.99" in caddyfile
    assert "chat.lan" in caddyfile
    assert "reverse_proxy /ws* http://hub:{$HUB_PORT}" in caddyfile
    assert "tls /etc/caddy/certs/rueckgrat-caddy.cert /etc/caddy/certs/rueckgrat-caddy.key" in caddyfile

    hosts = renderer.collect_caddy_hosts(
        cluster_advanced={"caddy_host": "hub.local", "caddy_extra_hosts": "192.168.2.99"},
        hub_url="http://192.168.2.39:8000",
    )
    san = renderer.caddy_cert_san(hosts)
    assert "DNS:hub.local" in san
    assert "DNS:localhost" in san
    assert "IP:127.0.0.1" in san
    assert "IP:192.168.2.39" in san
    assert "IP:192.168.2.99" in san

    # Worker-only node must not include caddy
    worker_stack = renderer.render(
        revision="rev-11",
        roles=["tts"],
        gpu_backend="cpu",
        cluster_name="home",
        source_url="https://example.com/src.tar.gz",
    )
    assert "  caddy:\n" not in worker_stack["compose_yml"]
    assert "caddy/Caddyfile" not in worker_stack["extra_files"]


def test_stack_renderer_disabling_caddy_omits_service_and_files():
    renderer = StackRenderer()
    stack = renderer.render(
        revision="rev-12",
        roles=["hub"],
        gpu_backend="cpu",
        cluster_name="home",
        source_url="https://example.com/src.tar.gz",
        cluster_advanced={"caddy_enabled": "false"},
    )
    assert "  caddy:\n" not in stack["compose_yml"]
    assert "caddy_data:" not in stack["compose_yml"]
    assert "caddy/Caddyfile" not in stack["extra_files"]


def test_caddy_cert_generation_and_cloudflare_tunnel_secret_masking(client, db):
    headers = {"Authorization": "Bearer admin-jwt"}
    with db.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO cluster_nodes (
                node_id, hostname, agent_url, cert_fingerprint, auth_token,
                mode, cluster_name, roles_json, gpu_backend, desired_revision, applied_revision
            ) VALUES ('hub-node', 'debian-hub', 'https://192.168.2.39:8443', 'fp-hub', 'hub-secret-tok',
                      'hub', 'production', '["hub"]', 'cpu', 'rev-1', 'rev-1')
            """
        )
        conn.commit()

    # Port 8443 is reserved for rueckgrat-agent and must be rejected
    bad_port = client.put("/api/cluster/settings", headers=headers, json={"advanced": {"caddy_https_port": 8443}})
    assert bad_port.status_code == 400
    assert "8443" in bad_port.json()["detail"]

    # Enable Cloudflare tunnel with a secret token
    upd = client.put(
        "/api/cluster/settings",
        headers=headers,
        json={
            "advanced": {
                "caddy_host": "rueckgrat.hub",
                "caddy_extra_hosts": "hub.lan",
                "cloudflare_enabled": "true",
                "cloudflare_hostname": "hub.example.com",
                "cloudflare_hub_addr": "host-gateway",
                "cloudflare_tunnel_token": "cf-super-secret-token",
            }
        },
    )
    assert upd.status_code == 200
    adv = upd.json()["advanced"]
    assert adv["cloudflare_enabled"] == "true"
    assert adv["cloudflare_hostname"] == "hub.example.com"
    assert adv["cloudflare_tunnel_token_set"] is True
    assert "cf-super-secret-token" not in upd.text

    # Compose preview masks the Cloudflare token and redacts the Caddy private key
    preview = client.get("/api/cluster/nodes/hub-node/compose", headers=headers)
    assert preview.status_code == 200
    pdata = preview.json()
    assert "  caddy:\n" in pdata["compose_yml"]
    assert "  cloudflared:\n" in pdata["compose_yml"]
    assert "CLOUDFLARE_TUNNEL_TOKEN=***" in pdata["env_file"]
    assert "cf-super-secret-token" not in pdata["env_file"]
    assert "BEGIN CERTIFICATE" in pdata["extra_files"]["caddy/certs/rueckgrat-caddy.cert"]
    assert pdata["extra_files"]["caddy/certs/rueckgrat-caddy.key"].startswith("# redacted")
    assert "PRIVATE KEY" not in pdata["extra_files"]["caddy/certs/rueckgrat-caddy.key"]

    fp_first = client.get("/api/cluster/nodes", headers=headers).json()["settings"]["advanced"]["caddy_cert_fingerprint"]
    assert len(fp_first.split(":")) == 32

    # Heartbeat receives the real Cloudflare token and real Caddy private key, and reuses the same cert
    hb = client.post(
        "/api/cluster/heartbeat",
        headers={"Authorization": "Bearer hub-secret-tok"},
        json={"node_id": "hub-node", "applied_revision": "rev-1"},
    )
    assert hb.status_code == 200
    desired = hb.json()["desired_stack"]
    assert "CLOUDFLARE_TUNNEL_TOKEN=cf-super-secret-token" in desired["env_file"]
    assert "BEGIN CERTIFICATE" in desired["extra_files"]["caddy/certs/rueckgrat-caddy.cert"]
    assert "PRIVATE KEY" in desired["extra_files"]["caddy/certs/rueckgrat-caddy.key"]

    fp_second = client.get("/api/cluster/nodes", headers=headers).json()["settings"]["advanced"]["caddy_cert_fingerprint"]
    assert fp_second == fp_first

    # Adding a new SAN host regenerates the certificate
    client.put("/api/cluster/settings", headers=headers, json={"advanced": {"caddy_extra_hosts": "hub.lan, 192.168.2.200"}})
    preview2 = client.get("/api/cluster/nodes/hub-node/compose", headers=headers)
    assert preview2.status_code == 200
    assert "192.168.2.200" in preview2.json()["extra_files"]["caddy/Caddyfile"]
    fp_third = client.get("/api/cluster/nodes", headers=headers).json()["settings"]["advanced"]["caddy_cert_fingerprint"]
    assert fp_third != fp_first

    # Clearing the Cloudflare tunnel token works
    cleared = client.put("/api/cluster/settings", headers=headers, json={"advanced": {"clear_cloudflare_tunnel_token": True}})
    assert cleared.status_code == 200
    assert cleared.json()["advanced"]["cloudflare_tunnel_token_set"] is False


def test_dashboard_and_cluster_ui_expose_caddy_https_and_tunnel_settings(client, db):
    headers = {"Authorization": "Bearer admin-jwt"}
    with db.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO cluster_nodes (
                node_id, hostname, agent_url, cert_fingerprint, auth_token,
                mode, cluster_name, roles_json, gpu_backend, desired_revision, applied_revision
            ) VALUES ('hub-node', 'debian-hub', 'https://192.168.2.39:8443', 'fp-hub', 'hub-tok',
                      'hub', 'production', '["hub"]', 'cpu', 'rev-1', 'rev-1')
            """
        )
        conn.commit()

    client.put(
        "/api/cluster/settings",
        headers=headers,
        json={
            "advanced": {
                "cloudflare_enabled": "true",
                "cloudflare_hostname": "chat.example.com",
            }
        },
    )

    dash = client.get("/api/dashboard", headers=headers)
    assert dash.status_code == 200
    access = dash.json()["access"]
    assert access["caddy_enabled"] is True
    assert access["chat_url"] == "https://rueckgrat.hub"
    assert access["lan_url"] == "https://192.168.2.39"
    assert access["cloudflare_url"] == "https://chat.example.com"
    assert len(access["cert_fingerprint"].split(":")) == 32

    cluster_html = client.get("/cluster").text
    assert "HTTPS / Caddy" in cluster_html
    assert "HTTPS / Caddy &amp; Cloudflare Tunnel" not in cluster_html
    assert 'id="setupCloudflare"' in cluster_html
    assert cluster_html.index('id="setupNomad"') < cluster_html.index('id="setupCloudflare"')
    assert 'id="setupCloudflare"' in cluster_html.split('<div id="tabNodes"')[1]
    assert cluster_html.count('id="advCfEnabled"') == 1 and cluster_html.count('id="advCfToken"') == 1
    assert 'id="advCaddyEnabled"' in cluster_html
    assert 'id="advCfToken"' in cluster_html

    dash_html = client.get("/dashboard").text
    assert "Chat App / HTTPS" in dash_html


def test_stack_renderer_model_downloads_and_models_dir_validation():
    renderer = StackRenderer()
    stack = renderer.render(
        revision="rev-dl-1",
        roles=["llama", "instruct_llama", "tts", "image_gen"],
        gpu_backend="nvidia",
        cluster_name="home",
        source_url="https://example.com/src.tar.gz",
        models={
            "llama": "cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-Q6_K_L",
            "instruct_llama": "Qwen3-4B-Instruct-2507-Q4_K_M",
            "tts": "chatterbox_multilingual",
            "image_sfw": "DreamShaperXL_Turbo_V2-SFW",
            "image_nsfw": "lustifyNSFWCheckpoint_zenithV9",
        },
        node_settings={"host_models_dir": "/mnt/fast-ssd/models/"},
        cluster_advanced={"hf_token": "hf_live_secret_xyz"},
    )
    assert stack["models_dir"] == "/mnt/fast-ssd/models"
    assert "HOST_MODELS_DIR=/mnt/fast-ssd/models" in stack["env_file"]
    assert stack["hf_token"] == "hf_live_secret_xyz"

    downloads = stack["model_downloads"]
    model_ids = {item["model_id"] for item in downloads}
    assert "cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-Q6_K_L" in model_ids
    assert "Qwen3-4B-Instruct-2507-Q4_K_M" in model_ids
    assert "chatterbox_multilingual" in model_ids
    assert "DreamShaperXL_Turbo_V2-SFW" in model_ids
    assert "lustifyNSFWCheckpoint_zenithV9" in model_ids
    assert "sdxl-base-config" in model_ids
    assert "faceid-plusv2-sdxl" in model_ids
    assert all(item["use_hf_auth"] is True for item in downloads)
    assert all(not item["rel_path"].startswith("/") and ".." not in item["rel_path"] for item in downloads)

    # Hub-only node needs no model downloads
    hub_only = renderer.render(
        revision="rev-dl-hub",
        roles=["hub"],
        gpu_backend="cpu",
        cluster_name="home",
        source_url="https://example.com/src.tar.gz",
    )
    assert hub_only["models_dir"] == "/var/lib/Rueckgrat/models"
    assert hub_only["model_downloads"] == []

    # Invalid host_models_dir values are rejected
    for bad in ("relative/path", "/mnt/../etc", "/", "/tmp/bad\npath"):
        try:
            StackRenderer.validate_models_dir(bad)
            assert False, f"Expected ValueError for {bad!r}"
        except ValueError:
            pass

    # Gated model detection
    assert renderer.model_requires_hf_token("DeepSeek-V4.1-Flash-1017-abliterated-Mix-128G") is True
    assert renderer.model_requires_hf_token("Qwen3-4B-Instruct-2507-Q4_K_M") is False


def test_models_dir_validation_hf_token_redaction_and_downloading_models_status(client, db):
    headers = {"Authorization": "Bearer admin-jwt"}
    with db.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO cluster_nodes (
                node_id, hostname, agent_url, cert_fingerprint, auth_token, mode,
                cluster_name, roles_json, gpu_backend, desired_revision, applied_revision
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "worker-dl-1",
                "worker-dl",
                "https://192.168.2.77:8443",
                "aa" * 32,
                "tok-dl-1",
                "worker",
                "home",
                json.dumps(["llama"]),
                "nvidia",
                "rev-2",
                "rev-1",
            ),
        )
        conn.commit()

    # Store an HF token via settings API
    upd_set = client.put(
        "/api/cluster/settings",
        headers=headers,
        json={"advanced": {"hf_token": "hf_super_secret_999"}},
    )
    assert upd_set.status_code == 200
    assert upd_set.json()["advanced"]["hf_token_set"] is True

    # Invalid host_models_dir returns 400
    bad_ns = client.put(
        "/api/cluster/nodes/worker-dl-1/roles",
        headers=headers,
        json={"roles": ["llama"], "settings": {"host_models_dir": "../bad"}},
    )
    assert bad_ns.status_code == 400

    # Valid custom host_models_dir succeeds
    good_ns = client.put(
        "/api/cluster/nodes/worker-dl-1/roles",
        headers=headers,
        json={"roles": ["llama"], "settings": {"host_models_dir": "/data/rg-models"}},
    )
    assert good_ns.status_code == 200

    # Compose preview redacts hf_token, includes models_dir & model_downloads
    preview = client.get("/api/cluster/nodes/worker-dl-1/compose", headers=headers)
    assert preview.status_code == 200
    pdata = preview.json()
    assert pdata["models_dir"] == "/data/rg-models"
    assert pdata["hf_token"] == "***"
    assert "hf_super_secret_999" not in pdata["env_file"]
    assert len(pdata["model_downloads"]) >= 1

    # Heartbeat gets real hf_token in desired_stack and reports downloading_models state
    hb = client.post(
        "/api/cluster/heartbeat",
        headers={"Authorization": "Bearer tok-dl-1"},
        json={
            "node_id": "worker-dl-1",
            "hostname": "worker-dl",
            "applied_revision": "rev-1",
            "deploy": {
                "state": "downloading_models",
                "target_revision": "rev-3",
                "message": "Downloading llama (1/1): 512.0 MB",
                "started_at": 1700000000,
                "log_tail": ["Downloading llama..."],
            },
        },
    )
    assert hb.status_code == 200
    desired = hb.json()["desired_stack"]
    assert desired["models_dir"] == "/data/rg-models"
    assert desired["hf_token"] == "hf_super_secret_999"
    assert len(desired["model_downloads"]) >= 1

    # Cluster nodes API and dashboard API reflect "Downloading models"
    listed = client.get("/api/cluster/nodes", headers=headers).json()
    node = next(n for n in listed["nodes"] if n["node_id"] == "worker-dl-1")
    assert node["deploy_status"] == "Downloading models"
    assert node["settings"]["host_models_dir"] == "/data/rg-models"

    dash = client.get("/api/dashboard", headers=headers).json()
    assert dash["cluster"]["deploy"]["deploying"] >= 1

    # Cluster & dashboard HTML render cleanly with HF token notice and models dir UI
    cluster_html = client.get("/cluster").text
    assert "hfTokenNotice" in cluster_html
    assert "Models directory on disk (HOST_MODELS_DIR)" in cluster_html


def test_cancel_node_deploy_lifecycle_and_heartbeat_suppression(client, manager, fake_agent):
    headers = {"Authorization": "Bearer admin-jwt"}

    # Pair a worker node and assign a role (desired_revision -> rev-1)
    pair_res = client.post(
        "/api/cluster/nodes/pair",
        json={"agent_url": "https://192.168.2.177:8443", "pairing_code": "123456"},
        headers=headers,
    )
    assert pair_res.status_code == 200
    token = fake_agent.pair_calls[0][2]["auth_token"]

    role_res = client.put(
        "/api/cluster/nodes/worker-gpu-1/roles",
        json={"roles": ["llama"]},
        headers=headers,
    )
    assert role_res.status_code == 200
    assert role_res.json()["desired_revision"] == "rev-1"

    # Agent starts building rev-1 and reports active deploy progress
    hb1 = client.post(
        "/api/cluster/heartbeat",
        json={
            "node_id": "worker-gpu-1",
            "applied_revision": "",
            "deploy": {
                "state": "building",
                "target_revision": "rev-1",
                "message": "Building and starting containers...",
                "started_at": 1700000000,
                "log_tail": ["Step 1/5"],
            },
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert hb1.status_code == 200
    assert "desired_stack" in hb1.json()

    # Unauthorized cancel must be rejected
    assert client.post("/api/cluster/nodes/worker-gpu-1/cancel").status_code == 401
    # Unknown node returns 404
    assert client.post("/api/cluster/nodes/missing-node/cancel", headers=headers).status_code == 404

    # Cancel the active deploy
    cancel_res = client.post("/api/cluster/nodes/worker-gpu-1/cancel", headers=headers)
    assert cancel_res.status_code == 200
    canceled_node = cancel_res.json()
    assert canceled_node["canceled_revision"] == 1
    assert canceled_node["deploy_status"] == "Canceling…"
    assert canceled_node["deploy"]["state"] == "canceling"

    # Heartbeat sent before agent sees cancel_revision: Hub keeps Canceling…, sends cancel_revision=1, omits desired_stack
    hb2 = client.post(
        "/api/cluster/heartbeat",
        json={
            "node_id": "worker-gpu-1",
            "applied_revision": "",
            "deploy": {
                "state": "building",
                "target_revision": "rev-1",
                "message": "Still building...",
                "started_at": 1700000000,
                "log_tail": ["Step 1/5", "Step 2/5"],
            },
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert hb2.status_code == 200
    hb2_json = hb2.json()
    assert hb2_json["cancel_revision"] == 1
    assert "desired_stack" not in hb2_json
    assert manager.get_node("worker-gpu-1")["deploy_status"] == "Canceling…"

    # Agent kills process and reports canceled
    hb3 = client.post(
        "/api/cluster/heartbeat",
        json={
            "node_id": "worker-gpu-1",
            "applied_revision": "",
            "deploy": {
                "state": "canceled",
                "target_revision": "rev-1",
                "message": "Canceled by user",
                "started_at": 1700000000,
                "log_tail": ["Step 1/5", "Step 2/5"],
                "error": "",
            },
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert hb3.status_code == 200
    assert hb3.json()["cancel_revision"] == 1
    assert "desired_stack" not in hb3.json()
    node_after = manager.get_node("worker-gpu-1")
    assert node_after["deploy_status"] == "Canceled"

    # Dashboard counts the canceled node cleanly
    dash = client.get("/api/dashboard", headers=headers).json()
    assert dash["cluster"]["deploy"]["canceled"] == 1
    assert dash["cluster"]["deploy"]["deploying"] == 0

    # Triggering a newer revision (rev-2) clears Pending block and sends desired_stack again
    redeploy = client.put(
        "/api/cluster/nodes/worker-gpu-1/roles",
        json={"roles": ["llama", "tts"]},
        headers=headers,
    )
    assert redeploy.status_code == 200
    assert redeploy.json()["desired_revision"] == "rev-2"
    assert redeploy.json()["deploy_status"] == "Pending"

    hb4 = client.post(
        "/api/cluster/heartbeat",
        json={
            "node_id": "worker-gpu-1",
            "applied_revision": "",
            "deploy": {"state": "canceled", "target_revision": "rev-1", "message": "Canceled by user"},
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert hb4.status_code == 200
    assert hb4.json()["desired_stack"]["revision"] == "rev-2"


def test_cancel_pending_node_and_ui_renders_cancel_controls(client, manager, fake_agent):
    headers = {"Authorization": "Bearer admin-jwt"}
    client.post(
        "/api/cluster/nodes/pair",
        json={"agent_url": "https://192.168.2.177:8443", "pairing_code": "123456"},
        headers=headers,
    )
    token = fake_agent.pair_calls[0][2]["auth_token"]
    client.put("/api/cluster/nodes/worker-gpu-1/roles", json={"roles": ["tts"]}, headers=headers)

    # Cancel while still Pending (deploy state idle) transitions straight to Canceled
    res = client.post("/api/cluster/nodes/worker-gpu-1/cancel", headers=headers)
    assert res.status_code == 200
    assert res.json()["deploy_status"] == "Canceled"
    assert res.json()["canceled_revision"] == 1

    # Heartbeat with idle state keeps Canceled and omits desired_stack
    hb = client.post(
        "/api/cluster/heartbeat",
        json={"node_id": "worker-gpu-1", "applied_revision": "", "deploy": {"state": "idle"}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert hb.status_code == 200
    assert "desired_stack" not in hb.json()
    assert manager.get_node("worker-gpu-1")["deploy_status"] == "Canceled"

    # UI pages include cancel controls and canceled/canceling states
    cluster_html = client.get("/cluster").text
    assert "cancelNodeDeploy" in cluster_html
    assert "/cancel" in cluster_html
    assert "deploy-cancel-btn" in cluster_html

    dash_html = client.get("/dashboard").text
    assert "Canceled" in dash_html
    assert "Canceling" in dash_html


def _hub_env(client, headers, node_id="hub-amd"):
    return client.get(f"/api/cluster/nodes/{node_id}/compose", headers=headers).json()["env_file"]


def test_nomad_custom_host_renders_hub_env_like_the_installer(client, db):
    _insert_planner_nodes(db)
    headers = {"Authorization": "Bearer admin-jwt"}
    assert "NOMAD_URL=\n" in _hub_env(client, headers)

    res = client.post(
        "/api/cluster/plan/apply",
        headers=headers,
        json={"role_assignments": {}, "nomad": {"enabled": True, "source": "custom", "url": "192.168.2.158",
                                                "meilisearch_port": ""}},
    )
    assert res.status_code == 200, res.text
    nomad = res.json()["settings"]["nomad"]
    assert nomad["enabled"] is True
    assert "source" not in nomad and "node_id" not in nomad
    assert nomad["url"] == "http://192.168.2.158:8080"
    env = _hub_env(client, headers)
    # the hub reads NOMAD_URL / NOMAD_MEILISEARCH_PORT (HubSettings.ENV), passed through the hub's compose file
    assert "NOMAD_URL=http://192.168.2.158:8080\n" in env
    assert "NOMAD_MEILISEARCH_PORT=\n" in env
    compose = client.get("/api/cluster/nodes/hub-amd/compose", headers=headers).json()
    assert "NOMAD_URL: ${NOMAD_URL:-}" in compose["compose_yml"]
    assert "NOMAD_MEILISEARCH_PORT: ${NOMAD_MEILISEARCH_PORT:-}" in compose["compose_yml"]

    res = client.put(
        "/api/cluster/settings",
        headers=headers,
        json={"advanced": {"nomad_url": "https://nomad.lan:8443/home", "nomad_meilisearch_port": "8601"}},
    )
    assert res.status_code == 200, res.text
    env = _hub_env(client, headers)
    assert "NOMAD_URL=https://nomad.lan:8443\n" in env
    assert "NOMAD_MEILISEARCH_PORT=8601\n" in env

    bad = client.put("/api/cluster/settings", headers=headers, json={"advanced": {"nomad_meilisearch_port": "70000"}})
    assert bad.status_code == 400

    off = client.post(
        "/api/cluster/plan/apply",
        headers=headers,
        json={"role_assignments": {}, "nomad": {"enabled": False, "url": "https://nomad.lan:8443"}},
    )
    assert off.status_code == 200, off.text
    assert off.json()["settings"]["nomad"]["enabled"] is False
    env = _hub_env(client, headers)
    assert "NOMAD_URL=\n" in env
    assert "NOMAD_MEILISEARCH_PORT=\n" in env


def test_nomad_enabled_without_url_is_rejected(client, db):
    _insert_planner_nodes(db)
    headers = {"Authorization": "Bearer admin-jwt"}
    for nomad in ({"enabled": True, "url": ""}, {"enabled": True}):
        empty = client.post("/api/cluster/plan/apply", headers=headers, json={"role_assignments": {}, "nomad": nomad})
        assert empty.status_code == 400
        assert "NOMAD host or URL" in empty.json()["detail"]
    bad = client.post(
        "/api/cluster/plan/apply",
        headers=headers,
        json={"role_assignments": {}, "nomad": {"enabled": True, "url": "http://"}},
    )
    assert bad.status_code == 400
    assert "NOMAD_URL=\n" in _hub_env(client, headers)


def test_nomad_legacy_paired_node_setting_becomes_its_url(client, db, manager):
    _insert_planner_nodes(db)
    headers = {"Authorization": "Bearer admin-jwt"}
    # settings saved by the earlier "Paired node" option
    with db.get_connection() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO cluster_settings (key, value) VALUES ('advanced_json', ?)",
            (json.dumps({"nomad_enabled": "true", "nomad_source": "node", "nomad_node_id": "worker-nv"}),),
        )
        conn.commit()
    nomad = client.get("/api/cluster/nodes", headers=headers).json()["settings"]["nomad"]
    assert nomad["enabled"] is True
    assert nomad["url"] == "http://chatterbox:8080"
    assert "NOMAD_URL=http://chatterbox:8080\n" in _hub_env(client, headers)
    doc = client.get("/api/cluster/settings/export", headers=headers).json()
    assert doc["cluster"]["advanced"]["nomad_url"] == "http://chatterbox:8080"
    assert "nomad_source" not in doc["cluster"]["advanced"]
    assert "nomad_node_id" not in doc["cluster"]["advanced"]

    # saving a URL from Cluster Setup replaces the old paired-node choice
    res = client.post(
        "/api/cluster/plan/apply",
        headers=headers,
        json={"role_assignments": {}, "nomad": {"enabled": True, "url": "192.168.2.158"}},
    )
    assert res.status_code == 200, res.text
    assert res.json()["settings"]["nomad"]["url"] == "http://192.168.2.158:8080"
    raw = json.loads(manager._raw_settings_map()["advanced_json"])
    assert "nomad_source" not in raw and "nomad_node_id" not in raw


def test_nomad_has_no_secret_and_previews_keep_other_secrets_masked(client, db):
    _insert_planner_nodes(db)
    headers = {"Authorization": "Bearer admin-jwt"}
    client.put(
        "/api/cluster/settings",
        headers=headers,
        json={"advanced": {"hf_token": "hf_secret_value", "nomad_url": "192.168.2.158"}},
    )
    settings = client.get("/api/cluster/nodes", headers=headers).json()["settings"]
    assert settings["advanced"]["hf_token_set"] is True
    assert "hf_token" not in settings["advanced"]
    assert settings["nomad"]["url"] == "http://192.168.2.158:8080"
    preview = client.get("/api/cluster/nodes/hub-amd/compose", headers=headers).json()
    assert "hf_secret_value" not in json.dumps(preview)
    assert "NOMAD_URL=http://192.168.2.158:8080\n" in preview["env_file"]
    dash = client.get("/api/dashboard", headers=headers).json()
    assert "hf_secret_value" not in json.dumps(dash)
    assert dash["nomad"]["enabled"] is True
    assert dash["nomad"]["url"] == "http://192.168.2.158:8080"
    assert dash["nomad"]["meilisearch_port"] == 8600
    assert dash["nomad"]["library"] is None


def test_nomad_setup_and_dashboard_ui_render(client, db):
    headers = {"Authorization": "Bearer admin-jwt"}
    cluster_html = client.get("/cluster").text
    assert "NOMAD (Offline Knowledge)" in cluster_html
    for element_id in ("nomadEnabled", "nomadUrl", "nomadMeiliPort", "nomadResolved"):
        assert f'id="{element_id}"' in cluster_html
    for removed in ("nomadSource", "nomadNode", "Paired node</option>", "NOMAD runs on"):
        assert removed not in cluster_html
    assert "NOMAD host / URL" in cluster_html
    assert "nomad: readNomadSetup()" in cluster_html
    # the Advanced tab no longer duplicates the NOMAD fields; Cluster Setup's NOMAD section is the only place
    assert 'id="advNomadUrl"' not in cluster_html and 'id="advNomadMeiliPort"' not in cluster_html
    assert "advNomadUrl" not in cluster_html and "advNomadMeiliPort" not in cluster_html
    assert "Meilisearch port on the NOMAD host" not in cluster_html
    dash_html = client.get("/dashboard").text
    # the Dashboard Capabilities section shows only the status lights, without the extra NOMAD line
    assert 'id="dashNomad"' not in dash_html
    assert "renderDashNomad" not in dash_html
    assert 'id="capStrip"' in dash_html
    assert 'library: "dash.cap_library",' in dash_html
    assert 'offline_map: "dash.cap_map",' in dash_html
    assert 'library: "Library",' not in dash_html
    assert 'offline_map: "Offline map",' not in dash_html
    assert client.get("/api/dashboard").status_code == 401
    assert client.get("/api/dashboard", headers=headers).json()["nomad"]["enabled"] is False


def _settings_transfer_setup(client, db):
    _insert_planner_nodes(db)
    headers = {"Authorization": "Bearer admin-jwt"}
    assert client.put(
        "/api/cluster/settings",
        headers=headers,
        json={
            "cluster_name": "backup-cluster",
            "hub_url": "https://192.168.2.39:8000",
            "models": {"llama": "Qwen3-4B-Instruct-2507-Q4_K_M"},
            "advanced": {
                "hf_token": "hf_secret_value",
                "cloudflare_tunnel_token": "cf_secret_value",
                "cloudflare_enabled": "true",
                "cloudflare_hostname": "hub.example.com",
                "file_share": "smb",
                "nomad_enabled": "true",
                "nomad_url": "http://192.168.2.158:8080",
                "nomad_meilisearch_port": "8601",
            },
        },
    ).status_code == 200
    assert client.put(
        "/api/cluster/nodes/hub-amd/roles",
        headers=headers,
        json={
            "roles": ["hub", "llama"],
            "gpu_backend": "amd",
            "source_url": "/srv/src",
            "settings": {
                "host_models_dir": "/mnt/models",
                "node_port": 7350,
                "llama": {"max_context": 20480, "temp": 0.6, "flash_attn": "on"},
            },
        },
    ).status_code == 200
    assert client.put(
        "/api/cluster/nodes/worker-nv/roles",
        headers=headers,
        json={"roles": ["tts"], "settings": {"host_models_dir": "/data/tts-models"}},
    ).status_code == 200
    return headers


def _revisions(manager):
    return {n["node_id"]: (n["desired_revision"], n["applied_revision"]) for n in manager.list_nodes()}


def test_cluster_settings_export_import_round_trip(client, db, manager):
    headers = _settings_transfer_setup(client, db)
    exported = client.get("/api/cluster/settings/export", headers=headers)
    assert exported.status_code == 200
    assert 'filename="rueckgrat-cluster-settings.json"' in exported.headers["content-disposition"]
    doc = exported.json()
    assert doc["schema_version"] == 1
    assert doc["cluster"]["cluster_name"] == "backup-cluster"
    assert doc["cluster"]["models"]["llama"] == "Qwen3-4B-Instruct-2507-Q4_K_M"
    assert doc["cluster"]["advanced"]["file_share"] == "smb"
    assert doc["cluster"]["advanced"]["nomad_url"] == "http://192.168.2.158:8080"
    nodes = {n["node_id"]: n for n in doc["nodes"]}
    assert nodes["hub-amd"]["settings"]["host_models_dir"] == "/mnt/models"

    # change everything, then restore from the export
    client.put("/api/cluster/settings", headers=headers, json={
        "cluster_name": "changed",
        "models": {"llama": "cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-Q6_K_L"},
        "advanced": {"file_share": "none", "nomad_enabled": "false", "cloudflare_enabled": "false"},
    })
    client.put("/api/cluster/nodes/hub-amd/roles", headers=headers, json={
        "roles": ["hub"], "gpu_backend": "cpu", "source_url": "", "settings": {},
    })
    client.put("/api/cluster/nodes/worker-nv/roles", headers=headers, json={"roles": [], "settings": {}})
    before = _revisions(manager)

    imported = client.post("/api/cluster/settings/import", headers=headers, json=doc)
    assert imported.status_code == 200, imported.text
    summary = imported.json()
    assert summary["ok"] is True and summary["cluster_updated"] is True
    assert sorted(n["node_id"] for n in summary["matched_nodes"]) == ["hub-amd", "worker-nv"]
    assert summary["unmatched_nodes"] == []
    assert summary["deployed"] is False

    again = client.get("/api/cluster/settings/export", headers=headers).json()
    assert again["cluster"] == doc["cluster"]
    assert again["nodes"] == doc["nodes"]
    restored = {n["node_id"]: n for n in again["nodes"]}
    assert restored["hub-amd"]["roles"] == ["hub", "llama"]
    assert restored["hub-amd"]["gpu_backend"] == "amd"
    assert restored["hub-amd"]["settings"]["llama"]["max_context"] == 20480
    assert restored["worker-nv"]["settings"]["host_models_dir"] == "/data/tts-models"
    settings = manager.get_settings()
    assert settings["nomad"]["enabled"] is True and settings["nomad"]["url"] == "http://192.168.2.158:8080"
    # import does not deploy: revisions are untouched
    assert _revisions(manager) == before


def test_cluster_settings_export_secret_handling(client, db, manager):
    headers = _settings_transfer_setup(client, db)
    assert client.get("/api/cluster/settings/export").status_code == 401
    assert client.post("/api/cluster/settings/import", json={}).status_code == 401

    plain = client.get("/api/cluster/settings/export", headers=headers).text
    doc = json.loads(plain)
    assert doc["secrets_included"] is False
    assert doc["cluster"]["secrets"] == {"hf_token": None, "cloudflare_tunnel_token": None}
    for forbidden in ("hf_secret_value", "cf_secret_value", "tok-hub-amd", "tok-worker-nv", "PRIVATE KEY", "auth_token"):
        assert forbidden not in plain

    with_secrets = client.get("/api/cluster/settings/export?include_secrets=true", headers=headers)
    doc_secrets = with_secrets.json()
    assert doc_secrets["secrets_included"] is True
    assert doc_secrets["cluster"]["secrets"] == {
        "hf_token": "hf_secret_value",
        "cloudflare_tunnel_token": "cf_secret_value",
    }
    for forbidden in ("tok-hub-amd", "tok-worker-nv", "PRIVATE KEY"):
        assert forbidden not in with_secrets.text

    # importing the redacted export keeps the stored secrets
    res = client.post("/api/cluster/settings/import", headers=headers, json=doc).json()
    assert sorted(res["secrets_preserved"]) == ["cloudflare_tunnel_token", "hf_token"]
    for masked in ("***", ""):
        doc_masked = json.loads(plain)
        doc_masked["cluster"]["secrets"] = {"hf_token": masked, "cloudflare_tunnel_token": masked}
        client.post("/api/cluster/settings/import", headers=headers, json=doc_masked)
    raw = manager._raw_settings_map()
    assert raw["hf_token"] == "hf_secret_value"
    assert raw["cloudflare_tunnel_token"] == "cf_secret_value"

    # a real secret in the file replaces the stored one
    doc_secrets["cluster"]["secrets"]["hf_token"] = "hf_new_value"
    res = client.post("/api/cluster/settings/import", headers=headers, json=doc_secrets).json()
    assert res["secrets_updated"] == ["hf_token", "cloudflare_tunnel_token"]
    assert manager._raw_settings_map()["hf_token"] == "hf_new_value"


def test_cluster_settings_import_node_matching_fallbacks(client, db, manager):
    headers = _settings_transfer_setup(client, db)
    doc = client.get("/api/cluster/settings/export", headers=headers).json()
    by_id = {n["node_id"]: n for n in doc["nodes"]}
    # hub node: unknown id, matched by hostname (case-insensitive)
    hub = dict(by_id["hub-amd"], node_id="old-hub-id", hostname="DEVBOX", roles=["hub", "embedding"])
    # worker: unknown id and hostname, matched by name
    worker = dict(by_id["worker-nv"], node_id="old-worker-id", hostname="", name="ChatterBox", roles=["stt"])
    missing = {"node_id": "gone", "hostname": "retired-box", "roles": ["tts"]}
    doc["nodes"] = [hub, worker, missing]

    res = client.post("/api/cluster/settings/import", headers=headers, json=doc)
    assert res.status_code == 200, res.text
    summary = res.json()
    assert sorted(n["node_id"] for n in summary["matched_nodes"]) == ["hub-amd", "worker-nv"]
    assert summary["unmatched_nodes"] == [{"node_id": "gone", "hostname": "retired-box"}]
    nodes = {n["node_id"]: n for n in manager.list_nodes()}
    assert nodes["hub-amd"]["roles"] == ["hub", "embedding"]
    assert nodes["worker-nv"]["roles"] == ["stt"]


def test_cluster_settings_import_validation_rejects_without_changes(client, db, manager):
    headers = _settings_transfer_setup(client, db)
    doc = client.get("/api/cluster/settings/export?include_secrets=true", headers=headers).json()
    before = client.get("/api/cluster/settings/export?include_secrets=true", headers=headers).json()

    for bad_version in (None, 2, "1", True):
        bad = json.loads(json.dumps(doc))
        if bad_version is None:
            bad.pop("schema_version")
        else:
            bad["schema_version"] = bad_version
        bad["cluster"]["cluster_name"] = "should-not-apply"
        assert client.post("/api/cluster/settings/import", headers=headers, json=bad).status_code == 400

    bad_dir = json.loads(json.dumps(doc))
    bad_dir["cluster"]["cluster_name"] = "should-not-apply"
    bad_dir["nodes"][1]["settings"]["host_models_dir"] = "relative/../models"
    resp = client.post("/api/cluster/settings/import", headers=headers, json=bad_dir)
    assert resp.status_code == 400
    assert "host_models_dir" in resp.json()["detail"] or "absolute" in resp.json()["detail"]

    bad_role = json.loads(json.dumps(doc))
    bad_role["nodes"][0]["roles"] = ["warp_drive"]
    assert client.post("/api/cluster/settings/import", headers=headers, json=bad_role).status_code == 400

    bad_nomad = json.loads(json.dumps(doc))
    bad_nomad["cluster"]["advanced"]["nomad_url"] = "http://"
    assert client.post("/api/cluster/settings/import", headers=headers, json=bad_nomad).status_code == 400

    not_json = client.post(
        "/api/cluster/settings/import",
        headers={**headers, "Content-Type": "application/json"},
        content=b"not json",
    )
    assert not_json.status_code == 400

    after = client.get("/api/cluster/settings/export?include_secrets=true", headers=headers).json()
    before.pop("exported_at")
    after.pop("exported_at")
    assert after == before


def test_cluster_ui_renders_backup_and_restore_controls(client):
    html = client.get("/cluster").text
    for element_id in ("backupSection", "exportSettingsBtn", "exportIncludeSecrets", "importSettingsBtn",
                       "importSettingsFile", "backupMsg"):
        assert f'id="{element_id}"' in html
    assert "Backup &amp; Restore" in html
    assert "/api/cluster/settings/export" in html
    assert "/api/cluster/settings/import" in html


def _compose_env(client, headers, node_id):
    resp = client.get(f"/api/cluster/nodes/{node_id}/compose", headers=headers)
    assert resp.status_code == 200
    return resp.json()


def _infra_service(stack, addr_part, svc_type):
    infra = json.loads(stack["extra_files"]["config/infrastructure.json"])
    for host in infra["hosts"]:
        for svc in (host.get("node") or {}).get("services") or []:
            if svc["type"] == svc_type:
                return host, svc
    raise AssertionError(f"{svc_type} missing from infrastructure.json")


def test_cluster_setup_service_advanced_save_deploy_and_move(client, db, manager):
    _insert_planner_nodes(db)
    headers = {"Authorization": "Bearer admin-jwt"}
    services = {
        "llama": {"llama_server_port": 8090, "max_context": 20000, "n_parallel": 3, "extra_args": "--mlock"},
        "instruct_llama": {"instruct_server_port": 8092, "temp": 0.2, "flash_attn": "off"},
        "stt": {"stt_workers": 7},
    }
    applied = client.post("/api/cluster/plan/apply", headers=headers, json={
        "role_assignments": {"llama": "hub-amd", "instruct_llama": "worker-nv", "stt": "worker-nv"},
        "service_settings": services,
    })
    assert applied.status_code == 200, applied.text
    assert applied.json()["settings"]["service_settings"] == services
    updated = {n["node_id"] for n in applied.json()["updated_nodes"]}
    assert updated == {"hub-amd", "worker-nv"}

    hub = _compose_env(client, headers, "hub-amd")
    assert "LLAMA_SERVER_PORT=8090" in hub["env_file"]
    assert "LLAMA_SERVER_MAX_CONTEXT=20000" in hub["env_file"]
    assert "LLAMA_SERVER_N_PARALLEL=3" in hub["env_file"]
    assert "LLAMA_SERVER_EXTRA_ARGS=--mlock" in hub["env_file"]
    worker = _compose_env(client, headers, "worker-nv")
    assert "INSTRUCT_SERVER_PORT=8092" in worker["env_file"]
    assert "INSTRUCT_SERVER_TEMP=0.2" in worker["env_file"]
    assert "INSTRUCT_SERVER_FLASH_ATTN=off" in worker["env_file"]
    assert "STT_WORKERS=7" in worker["env_file"]
    _, llama_svc = _infra_service(hub, "", "text_to_text")
    assert llama_svc["port"] == 8090 and llama_svc["max_context"] == 20000
    _, inst_svc = _infra_service(hub, "", "text_to_instruct")
    assert inst_svc["port"] == 8092
    _, stt_svc = _infra_service(hub, "", "speech_to_text")
    assert stt_svc["workers"] == 7

    # Changing only service Advanced settings (same roles/models) still deploys
    before = _revisions(manager)
    changed = dict(services, llama=dict(services["llama"], llama_server_port=8095))
    again = client.post("/api/cluster/plan/apply", headers=headers, json={
        "role_assignments": {"llama": "hub-amd", "instruct_llama": "worker-nv", "stt": "worker-nv"},
        "service_settings": changed,
    })
    assert again.status_code == 200
    assert {n["node_id"] for n in again.json()["updated_nodes"]} == {"hub-amd", "worker-nv"}
    assert _revisions(manager) != before
    assert "LLAMA_SERVER_PORT=8095" in _compose_env(client, headers, "hub-amd")["env_file"]

    # unchanged apply does not redeploy
    before = _revisions(manager)
    same = client.post("/api/cluster/plan/apply", headers=headers, json={
        "role_assignments": {"llama": "hub-amd", "instruct_llama": "worker-nv", "stt": "worker-nv"},
        "service_settings": changed,
    })
    assert same.json()["updated_nodes"] == []
    assert _revisions(manager) == before

    # Moving Primary LLM to the other node carries its port and tuning along
    moved = client.post("/api/cluster/plan/apply", headers=headers, json={
        "role_assignments": {"llama": "worker-nv", "instruct_llama": "worker-nv", "stt": "worker-nv"},
        "service_settings": changed,
    })
    assert moved.status_code == 200
    worker = _compose_env(client, headers, "worker-nv")
    assert "INSTALL_LLAMA=true" in worker["env_file"]
    assert "LLAMA_SERVER_PORT=8095" in worker["env_file"]
    assert "LLAMA_SERVER_MAX_CONTEXT=20000" in worker["env_file"]
    assert "LLAMA_SERVER_EXTRA_ARGS=--mlock" in worker["env_file"]
    host, llama_svc = _infra_service(worker, "", "text_to_text")
    assert llama_svc["port"] == 8095 and llama_svc["max_context"] == 20000

    # invalid port rejected
    bad = client.post("/api/cluster/plan/apply", headers=headers, json={
        "role_assignments": {"llama": "worker-nv"},
        "service_settings": {"llama": {"llama_server_port": 70000}},
    })
    assert bad.status_code == 400


def test_legacy_node_service_settings_fall_back_and_survive_node_save(client, db, manager):
    _insert_planner_nodes(db)
    headers = {"Authorization": "Bearer admin-jwt"}
    client.put("/api/cluster/nodes/hub-amd/roles", headers=headers, json={
        "roles": ["hub", "llama"],
        "settings": {"llama_server_port": 8085, "llama": {"max_context": 20480}},
    })
    assert manager.get_settings()["service_settings"]["llama"] == {"llama_server_port": 8085, "max_context": 20480}
    # saving the per-node form (which no longer has these fields) keeps the legacy values
    client.put("/api/cluster/nodes/hub-amd/roles", headers=headers, json={
        "roles": ["hub", "llama"], "settings": {"host_models_dir": "/mnt/models"},
    })
    node = manager.get_node("hub-amd")
    assert node["settings"]["llama_server_port"] == 8085
    assert node["settings"]["host_models_dir"] == "/mnt/models"
    env = _compose_env(client, headers, "hub-amd")["env_file"]
    assert "LLAMA_SERVER_PORT=8085" in env and "LLAMA_SERVER_MAX_CONTEXT=20480" in env

    # once saved from Cluster Setup, the cluster value wins and clearing returns to defaults
    client.post("/api/cluster/plan/apply", headers=headers, json={
        "role_assignments": {"llama": "hub-amd"}, "service_settings": {"llama": {}},
    })
    env = _compose_env(client, headers, "hub-amd")["env_file"]
    assert "LLAMA_SERVER_PORT=8080" in env
    assert "LLAMA_SERVER_MAX_CONTEXT=20480" not in env


def test_service_settings_export_import_round_trip_and_legacy_import(client, db, manager):
    headers = _settings_transfer_setup(client, db)
    services = {
        "llama": {"llama_server_port": 8090, "gpu_layers": 40},
        "instruct_llama": {"instruct_server_port": 8093},
        "stt": {"stt_workers": 6},
    }
    manager.update_settings(service_settings=services, bump_affected=False)
    doc = client.get("/api/cluster/settings/export", headers=headers).json()
    assert doc["cluster"]["service_settings"] == services
    assert "service_settings" not in doc["cluster"]["advanced"]

    cleared = {"llama": {}, "instruct_llama": {}, "stt": {}}
    manager.update_settings(service_settings=cleared, bump_affected=False)
    assert manager.get_settings()["service_settings"] == cleared
    imported = client.post("/api/cluster/settings/import", headers=headers, json=doc)
    assert imported.status_code == 200, imported.text
    assert manager.get_settings()["service_settings"] == services

    # older export: service values only on the nodes
    legacy = json.loads(json.dumps(doc))
    legacy["cluster"].pop("service_settings")
    for node in legacy["nodes"]:
        node["settings"] = {}
    legacy["nodes"][0]["settings"] = {"llama_server_port": 8086, "llama": {"n_parallel": 4}}
    legacy["nodes"][1]["settings"] = {"stt_workers": 3}
    manager.update_settings(service_settings={"llama": {}, "instruct_llama": {}, "stt": {}}, bump_affected=False)
    imported = client.post("/api/cluster/settings/import", headers=headers, json=legacy)
    assert imported.status_code == 200, imported.text
    assert manager.get_settings()["service_settings"] == {
        "llama": {"llama_server_port": 8086, "n_parallel": 4},
        "stt": {"stt_workers": 3},
    }


def test_cluster_ui_service_advanced_in_setup_and_js_syntax(client, tmp_path):
    import re
    import shutil
    import subprocess

    html = client.get("/cluster").text
    for needle in (
        "renderServiceAdvancedToggle",
        "renderServiceAdvancedPanel",
        "service_settings: readServiceAdvanced()",
        "Primary LLM Advanced",
        "Instruct Model Advanced",
        "Speech-to-Text Advanced",
        "LLM server port",
        "Instruct server port",
        "STT workers",
        "updateServiceTuningDefaults",
        "Reset to defaults",
        'class="secondary service-adv-reset"',
        "resetServiceAdvanced",
        "serviceAdvancedDefaults",
    ):
        assert needle in html
    # Advanced fields carry the editable default as their value, not as placeholder hint text
    assert 'data-ss="' in html
    assert "placeholder=" not in html.split("function renderServiceAdvancedPanel(service) {")[1].split("function readServiceAdvanced() {")[0]
    assert "default (" not in html.split("function renderServiceAdvancedPanel(service) {")[1].split("function readServiceAdvanced() {")[0]
    assert "data-service-adv-reset" in html
    # per-node paths/ports are editable values too; blank Source override still means the cluster default
    assert "ns.host_models_dir || \"/var/lib/Rueckgrat/models\"" in html
    assert "ns.node_port ?? 8001" in html
    for gone in ("Primary LLM Tuning (llama.cpp)", "Instruct LLM Tuning (llama.cpp)", 'data-ns="llama_server_port"',
                 'data-ns="instruct_server_port"', 'data-ns="stt_workers"', 'data-ns="llama.max_context"'):
        assert gone not in html
    assert 'data-ns="host_models_dir"' in html and 'data-ns="node_port"' in html
    gjs = shutil.which("gjs")
    if gjs:
        for i, script in enumerate(re.findall(r"<script>(.*?)<\/script>", html, re.S)):
            path = tmp_path / f"cluster_{i}.js"
            path.write_text(script)
            # parse only (the page script needs a browser DOM to run)
            check = subprocess.run(
                [gjs, "-c", "new Function(new TextDecoder().decode(imports.gi.GLib.file_get_contents('"
                     + str(path) + "')[1]));"],
                capture_output=True, text=True, timeout=20,
            )
            assert "SyntaxError" not in check.stderr, check.stderr


@pytest.mark.parametrize(
    ("cuda_version", "expected"),
    [
        ("13.0", "cu128"),
        ("12.9", "cu128"),
        ("12.8", "cu128"),
        ("12.7", "cu126"),
        ("12.6", "cu126"),
        ("12.5", "cu124"),
        ("12.4", "cu124"),
        ("12.3", "cu121"),
        ("12.2", "cu121"),
        ("12.1", "cu121"),
        ("11.8", "cu118"),
        ("", "cu128"),
        (None, "cu128"),
        ("unknown", "cu128"),
    ],
)
def test_stack_renderer_torch_cuda_index_mapping(cuda_version, expected):
    assert StackRenderer().torch_cuda_index(cuda_version) == expected


@pytest.mark.parametrize(
    ("cuda_version", "expected"),
    [("12.6", "cu126"), ("12.2", "cu121"), (None, "cu128")],
)
def test_stack_renderer_renders_torch_cuda_index(cuda_version, expected):
    kwargs = {} if cuda_version is None else {"cuda_version": cuda_version}
    stack = StackRenderer().render(
        revision="rev-1",
        roles=["decision"],
        gpu_backend="nvidia",
        cluster_name="production",
        source_url="https://example.invalid/src.tar.gz",
        **kwargs,
    )
    assert f"TORCH_CUDA_INDEX={expected}\n" in stack["env_file"]
    assert "TORCH_CUDA_INDEX:-" + expected + "}" in stack["compose_yml"]


def test_cluster_manager_passes_node_cuda_version_to_stack(client, manager, fake_agent):
    manager.pair_node("https://192.168.2.177:8443", "654321", hub_url="http://192.168.2.39:8000")
    token = fake_agent.pair_calls[0][2]["auth_token"]
    manager.update_node_roles("worker-gpu-1", ["decision"], gpu_backend="nvidia")

    def heartbeat(hardware):
        payload = {"node_id": "worker-gpu-1", "agent_version": "0.1.0", "applied_revision": ""}
        if hardware is not None:
            payload["hardware"] = hardware
        hb = client.post("/api/cluster/heartbeat", headers={"Authorization": f"Bearer {token}"}, json=payload)
        assert hb.status_code == 200
        return hb.json()["desired_stack"]

    stack = heartbeat({"gpus": [{"name": "NVIDIA GeForce RTX 3080"}], "cuda_version": "12.6"})
    assert "TORCH_CUDA_INDEX=cu126\n" in stack["env_file"]

    # Older agents do not report cuda_version -> default cu128
    stack = heartbeat({"gpus": [{"name": "NVIDIA GeForce RTX 3080"}]})
    assert "TORCH_CUDA_INDEX=cu128\n" in stack["env_file"]
    assert manager.render_node_compose("worker-gpu-1")["env_file"].count("TORCH_CUDA_INDEX=cu128\n") == 1


def _revisions(manager):
    return {n["node_id"]: n["desired_revision"] for n in manager.list_nodes()}


CF_TEST_TOKEN = "eyJhIjoiYWJjMTIzIiwidCI6IjQ1NiIsInMiOiJkZWYifQ=="


@pytest.mark.parametrize(
    "pasted",
    [
        CF_TEST_TOKEN,
        f"cloudflared.exe service install {CF_TEST_TOKEN}",
        f"sudo cloudflared service install {CF_TEST_TOKEN}",
        f"docker run cloudflare/cloudflared:latest tunnel --no-autoupdate run --token {CF_TEST_TOKEN}",
        f'  "{CF_TEST_TOKEN}"\n',
        f"\ncloudflared.exe service install '{CF_TEST_TOKEN}'  \n",
        f"sudo cloudflared service install {CF_TEST_TOKEN}\r\n",
    ],
)
def test_extract_cloudflare_tunnel_token_from_pasted_command(pasted):
    assert StackRenderer.extract_cloudflare_tunnel_token(pasted) == CF_TEST_TOKEN


@pytest.mark.parametrize("raw, expected", [("", ""), ("   ", ""), (None, ""), ("  my-test-token ", "my-test-token")])
def test_extract_cloudflare_tunnel_token_fallback(raw, expected):
    assert StackRenderer.extract_cloudflare_tunnel_token(raw) == expected


def test_pasted_cloudflare_install_command_is_saved_and_rendered_as_token(client, db, manager):
    headers = {"Authorization": "Bearer admin-jwt"}
    upd = client.put(
        "/api/cluster/settings",
        headers=headers,
        json={"advanced": {"cloudflare_enabled": "true",
                           "cloudflare_tunnel_token": f"cloudflared.exe service install {CF_TEST_TOKEN}"}},
    )
    assert upd.status_code == 200
    with db.get_connection() as conn:
        stored = conn.execute(
            "SELECT value FROM cluster_settings WHERE key = 'cloudflare_tunnel_token'"
        ).fetchone()[0]
    assert stored == CF_TEST_TOKEN

    # a value saved earlier with the install command still in it is cleaned when the stack is rendered
    with db.get_connection() as conn:
        conn.execute(
            "UPDATE cluster_settings SET value = ? WHERE key = 'cloudflare_tunnel_token'",
            (f"sudo cloudflared service install {CF_TEST_TOKEN}",),
        )
        conn.commit()
    rendered = StackRenderer().render(
        revision="rev-1",
        roles=["hub"],
        gpu_backend="cpu",
        cluster_name="home",
        source_url="",
        cluster_advanced={"cloudflare_enabled": "true",
                          "cloudflare_tunnel_token": f"sudo cloudflared service install {CF_TEST_TOKEN}"},
    )
    assert f"CLOUDFLARE_TUNNEL_TOKEN={CF_TEST_TOKEN}\n" in rendered["env_file"]


def test_cloudflare_default_node_runs_cloudflared_on_hub(client, db, manager):
    _insert_planner_nodes(db)
    headers = {"Authorization": "Bearer admin-jwt"}
    upd = client.put(
        "/api/cluster/settings",
        headers=headers,
        json={"advanced": {"cloudflare_enabled": "true", "cloudflare_tunnel_token": "cf-tok",
                           "cloudflare_hub_addr": "10.0.0.9"}},
    )
    assert upd.status_code == 200
    assert upd.json()["advanced"]["cloudflare_node_id"] == ""
    assert "cloudflare_hub_addr" not in upd.json()["advanced"]

    hub = manager.render_node_compose("hub-amd")
    assert "  cloudflared:\n" in hub["compose_yml"]
    assert "    depends_on:\n      - caddy\n" in hub["compose_yml"].split("  cloudflared:\n")[1]
    assert "CLOUDFLARE_HUB_ADDR=host-gateway" in hub["env_file"]
    worker = manager.render_node_compose("worker-nv")
    assert "cloudflared" not in worker["compose_yml"]

    # the hub node's own id means the hub node as well
    assert client.put("/api/cluster/settings", headers=headers,
                      json={"advanced": {"cloudflare_node_id": "hub-amd"}}).status_code == 200
    assert "  cloudflared:\n" in manager.render_node_compose("hub-amd")["compose_yml"]
    assert "cloudflared" not in manager.render_node_compose("worker-nv")["compose_yml"]

    html = client.get("/cluster").text
    assert 'id="advCfNodeId"' in html and "Run on node" in html
    assert "advCfHubAddr" not in html


def test_cloudflare_on_worker_without_roles(client, db, manager):
    _insert_planner_nodes(db)
    headers = {"Authorization": "Bearer admin-jwt"}
    assert client.put(
        "/api/cluster/settings",
        headers=headers,
        json={"advanced": {"cloudflare_enabled": "true", "cloudflare_tunnel_token": "cf-tok"}},
    ).status_code == 200
    before = _revisions(manager)

    moved = client.put("/api/cluster/settings", headers=headers,
                       json={"advanced": {"cloudflare_node_id": "worker-nv"}})
    assert moved.status_code == 200
    assert moved.json()["advanced"]["cloudflare_node_id"] == "worker-nv"
    after = _revisions(manager)
    # both the hub (drops cloudflared) and the role-less worker (starts it) get a new revision
    assert after["hub-amd"] != before["hub-amd"]
    assert after["worker-nv"] != before["worker-nv"]

    hub = manager.render_node_compose("hub-amd")
    assert "cloudflared" not in hub["compose_yml"]
    assert "  caddy:\n" in hub["compose_yml"]
    worker = manager.render_node_compose("worker-nv")
    assert "services:\n  cloudflared:\n" in worker["compose_yml"]
    assert "depends_on" not in worker["compose_yml"]
    assert "CLOUDFLARE_HUB_ADDR=devbox" in worker["env_file"]
    assert "CLOUDFLARE_TUNNEL_TOKEN=***" in worker["env_file"]

    # a changed tunnel token redeploys the role-less cloudflared node
    before = _revisions(manager)
    assert client.put("/api/cluster/settings", headers=headers,
                      json={"advanced": {"cloudflare_tunnel_token": "cf-tok-2"}}).status_code == 200
    assert _revisions(manager)["worker-nv"] != before["worker-nv"]

    # a node that is no longer paired falls back to the hub node
    assert client.put("/api/cluster/settings", headers=headers,
                      json={"advanced": {"cloudflare_node_id": "missing-node"}}).status_code == 200
    assert "  cloudflared:\n" in manager.render_node_compose("hub-amd")["compose_yml"]
    assert "cloudflared" not in manager.render_node_compose("worker-nv")["compose_yml"]


def test_cloudflare_node_removed_falls_back_to_hub(client, db, manager):
    _insert_planner_nodes(db)
    headers = {"Authorization": "Bearer admin-jwt"}
    assert client.put(
        "/api/cluster/settings",
        headers=headers,
        json={"advanced": {"cloudflare_enabled": "true", "cloudflare_node_id": "worker-nv"}},
    ).status_code == 200
    before = _revisions(manager)
    assert client.delete("/api/cluster/nodes/worker-nv", headers=headers).status_code == 200
    assert _revisions(manager)["hub-amd"] != before["hub-amd"]
    assert "  cloudflared:\n" in manager.render_node_compose("hub-amd")["compose_yml"]


def test_settings_backup_restore_preserves_cloudflare_node(client, db, manager):
    _settings_transfer_setup(client, db)
    headers = {"Authorization": "Bearer admin-jwt"}
    assert client.put("/api/cluster/settings", headers=headers,
                      json={"advanced": {"cloudflare_node_id": "worker-nv"}}).status_code == 200
    doc = client.get("/api/cluster/settings/export", headers=headers).json()
    assert doc["cluster"]["advanced"]["cloudflare_node_id"] == "worker-nv"

    assert client.put("/api/cluster/settings", headers=headers,
                      json={"advanced": {"cloudflare_node_id": ""}}).status_code == 200
    assert manager.get_settings()["advanced"]["cloudflare_node_id"] == ""
    restored = client.post("/api/cluster/settings/import", headers=headers, json=doc)
    assert restored.status_code == 200
    assert manager.get_settings()["advanced"]["cloudflare_node_id"] == "worker-nv"
    assert "  cloudflared:\n" in manager.render_node_compose("worker-nv")["compose_yml"]
    assert "cloudflared" not in manager.render_node_compose("hub-amd")["compose_yml"]

    # an old backup with the manual hub address restores and ignores that address
    old = json.loads(json.dumps(doc))
    old["cluster"]["advanced"].pop("cloudflare_node_id")
    old["cluster"]["advanced"]["cloudflare_hub_addr"] = "192.168.2.177"
    assert client.post("/api/cluster/settings/import", headers=headers, json=old).status_code == 200
    # the old manual address is never written; the derived address is used instead
    envs = manager.render_node_compose("hub-amd")["env_file"] + manager.render_node_compose("worker-nv")["env_file"]
    assert "192.168.2.177" not in envs
    assert "CLOUDFLARE_HUB_ADDR=" in envs


def _insert_node_row(db, node_id, hostname, agent_url, mode="worker", roles=None, online=False):
    with db.get_connection() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO cluster_nodes
                (node_id, hostname, agent_url, auth_token, mode, roles_json, gpu_backend, last_seen_at)
            VALUES (?, ?, ?, ?, ?, ?, 'cpu', ?)
            """,
            (node_id, hostname, agent_url, "tok-" + node_id, mode, json.dumps(roles or []),
             datetime.now(timezone.utc).isoformat() if online else "2020-01-01T00:00:00+00:00"),
        )
        conn.commit()


def _roles_by_id(manager):
    return {n["node_id"]: n["roles"] for n in manager.list_nodes()}


def test_import_prefers_online_node_over_offline_duplicate(client, db, manager):
    headers = {"Authorization": "Bearer admin-jwt"}
    _insert_node_row(db, "hub-new", "devbox", "https://192.168.2.39:8443", mode="hub", roles=["hub"], online=True)
    _insert_node_row(db, "dev-old", "devbox", "https://192.168.2.39:8443", roles=["tts"], online=False)
    _insert_node_row(db, "chat-new", "chatterbox", "https://192.168.2.177:8443", online=True)
    _insert_node_row(db, "chat-old", "chatterbox", "https://192.168.2.177:8443", online=False)
    doc = {
        "schema_version": 1,
        "cluster": {},
        "nodes": [
            # exported id belongs to the offline duplicate
            {"node_id": "dev-old", "hostname": "devbox", "roles": ["hub", "llama"]},
            # exported id is new; online and offline share the hostname
            {"node_id": "chat-exported", "hostname": "ChatterBox", "roles": ["tts", "stt"]},
        ],
    }
    res = client.post("/api/cluster/settings/import", headers=headers, json=doc)
    assert res.status_code == 200, res.text
    assert sorted(n["node_id"] for n in res.json()["matched_nodes"]) == ["chat-new", "hub-new"]
    roles = _roles_by_id(manager)
    assert roles["hub-new"] == ["hub", "llama"]
    assert roles["chat-new"] == ["tts", "stt"]
    assert roles["dev-old"] == ["tts"]
    assert roles["chat-old"] == []
    listed = client.get("/api/cluster/nodes", headers=headers).json()
    assert listed["active_role_assignments"]["llama"] == "hub-new"


def test_import_matches_online_node_by_ip_and_falls_back_to_offline(manager, db):
    _insert_node_row(db, "live", "renamed", "https://10.0.0.5:8443", online=True)
    _insert_node_row(db, "stale", "old-name", "https://10.0.0.5:8443", online=False)
    _insert_node_row(db, "gone", "gone-host", "https://10.0.0.9:8443", online=False)
    nodes = manager.list_nodes()
    assert manager._match_import_node({"node_id": "stale", "hostname": "other", "ip": "10.0.0.5"}, nodes, set())["node_id"] == "live"
    # no online candidate: the offline node still matches
    assert manager._match_import_node({"node_id": "x", "hostname": "gone-host"}, nodes, set())["node_id"] == "gone"
    exported = {n["node_id"]: n for n in manager.export_settings()["nodes"]}
    assert exported["live"]["ip"] == "10.0.0.5"


def test_export_import_enabled_roles_survive_unmatched_nodes(client, db, manager):
    headers = {"Authorization": "Bearer admin-jwt"}
    _settings_transfer_setup(client, db)
    doc = client.get("/api/cluster/settings/export", headers=headers).json()
    assert doc["cluster"]["enabled_roles"] == ["tts", "llama"]

    # reinstalled cluster: the exported worker is not paired any more, a differently named worker is
    with db.get_connection() as conn:
        conn.execute("DELETE FROM cluster_nodes WHERE node_id = 'worker-nv'")
        conn.commit()
    client.put("/api/cluster/nodes/hub-amd/roles", headers=headers, json={"roles": ["hub"]})
    _insert_node_row(db, "worker-new", "other-box", "https://10.0.0.7:8443", online=True)

    res = client.post("/api/cluster/settings/import", headers=headers, json=doc).json()
    assert [n["hostname"] for n in res["unmatched_nodes"]] == ["chatterbox"]
    listed = client.get("/api/cluster/nodes", headers=headers).json()
    assert listed["enabled_roles"] == ["tts", "llama"]
    assert listed["active_role_assignments"]["llama"] == "hub-amd"
    assert listed["active_role_assignments"]["tts"] == ""

    # legacy export without enabled_roles: derived from the exported nodes' roles
    legacy = json.loads(json.dumps(doc))
    legacy["cluster"].pop("enabled_roles")
    client.put("/api/cluster/nodes/hub-amd/roles", headers=headers, json={"roles": ["hub"]})
    assert client.post("/api/cluster/settings/import", headers=headers, json=legacy).status_code == 200
    listed = client.get("/api/cluster/nodes", headers=headers).json()
    assert listed["enabled_roles"] == ["tts", "llama"]
    assert listed["active_role_assignments"]["tts"] == ""

    bad = json.loads(json.dumps(doc))
    bad["cluster"]["enabled_roles"] = ["bogus"]
    assert client.post("/api/cluster/settings/import", headers=headers, json=bad).status_code == 400

    # Auto-suggest places the ticked but unassigned service; Apply & Deploy stores exactly the applied selection
    plan = client.post("/api/cluster/plan", headers=headers, json={"roles": ["llama", "tts"]}).json()
    assert set(plan["role_assignments"]) == {"llama", "tts"}
    applied = client.post("/api/cluster/plan/apply", headers=headers,
                          json={"role_assignments": {"llama": "hub-amd", "tts": "worker-new"}})
    assert applied.status_code == 200, applied.text
    listed = client.get("/api/cluster/nodes", headers=headers).json()
    assert listed["active_role_assignments"]["tts"] == "worker-new"

    # unticking tts and applying removes it from the stored selection
    assert client.post("/api/cluster/plan/apply", headers=headers,
                       json={"role_assignments": {"llama": "hub-amd"}}).status_code == 200
    listed = client.get("/api/cluster/nodes", headers=headers).json()
    assert listed["enabled_roles"] == ["llama"]
    assert "tts" not in listed["active_role_assignments"]
    assert client.get("/api/cluster/settings/export", headers=headers).json()["cluster"]["enabled_roles"] == ["llama"]


def test_agent_sandboxes_settings_export_import_round_trip(client, db, manager):
    headers = _settings_transfer_setup(client, db)
    applied = client.post("/api/cluster/plan/apply", headers=headers, json={
        "role_assignments": {"llama": "hub-amd", "tts": "worker-nv", "sandbox": ["hub-amd", "worker-nv"]},
    })
    assert applied.status_code == 200, applied.text
    doc = client.get("/api/cluster/settings/export", headers=headers).json()
    assert "sandbox" in doc["cluster"]["enabled_roles"]
    assert {n["node_id"] for n in doc["nodes"] if "sandbox" in n["roles"]} == {"hub-amd", "worker-nv"}

    # turn sandboxes off, then restore from the export
    assert client.post("/api/cluster/plan/apply", headers=headers,
                       json={"role_assignments": {"llama": "hub-amd", "tts": "worker-nv"}}).status_code == 200
    assert client.post("/api/cluster/settings/import", headers=headers, json=doc).status_code == 200
    listed = client.get("/api/cluster/nodes", headers=headers).json()
    assert "sandbox" in listed["enabled_roles"]
    assert sorted(listed["active_role_assignments"]["sandbox"]) == ["hub-amd", "worker-nv"]
    again = client.get("/api/cluster/settings/export", headers=headers).json()
    assert again["cluster"] == doc["cluster"]
    assert again["nodes"] == doc["nodes"]


def test_agent_sandboxes_autosaved_selection_is_exported_and_imported(client, db, manager):
    headers = _settings_transfer_setup(client, db)
    # Agent Sandboxes ticked on both nodes in Cluster Setup, auto-saved but not applied yet
    saved = client.put("/api/cluster/settings", headers=headers, json={
        "defer_deploy": True,
        "setup_role_assignments": {"llama": "hub-amd", "tts": "worker-nv", "sandbox": ["hub-amd", "worker-nv"]},
    })
    assert saved.status_code == 200, saved.text
    assert manager.get_setup_draft() is not None
    doc = client.get("/api/cluster/settings/export", headers=headers).json()
    assert "sandbox" in doc["cluster"]["enabled_roles"]
    nodes = {n["node_id"]: n for n in doc["nodes"]}
    assert nodes["hub-amd"]["roles"] == ["hub", "llama", "sandbox"]
    assert nodes["worker-nv"]["roles"] == ["tts", "sandbox"]
    # exporting does not apply the draft
    assert manager.get_setup_draft() is not None

    client.put("/api/cluster/settings", headers=headers,
               json={"defer_deploy": True, "setup_role_assignments": {"llama": "hub-amd"}})
    assert client.post("/api/cluster/settings/import", headers=headers, json=doc).status_code == 200
    listed = client.get("/api/cluster/nodes", headers=headers).json()
    assert manager.get_setup_draft() is None
    assert "sandbox" in listed["enabled_roles"]
    assert sorted(listed["active_role_assignments"]["sandbox"]) == ["hub-amd", "worker-nv"]
    assert listed["active_role_assignments"]["llama"] == "hub-amd"
    assert listed["active_role_assignments"]["tts"] == "worker-nv"

    # a draft that unticks Agent Sandboxes is exported without them, even while the nodes still run them
    assert client.post("/api/cluster/plan/apply", headers=headers, json={
        "role_assignments": {"llama": "hub-amd", "sandbox": ["worker-nv"]}, "enabled_roles": ["llama", "sandbox"],
    }).status_code == 200
    client.put("/api/cluster/settings", headers=headers,
               json={"defer_deploy": True, "setup_role_assignments": {"llama": "hub-amd"}})
    doc = client.get("/api/cluster/settings/export", headers=headers).json()
    assert "sandbox" not in doc["cluster"]["enabled_roles"]
    assert all("sandbox" not in n["roles"] for n in doc["nodes"])


def test_agent_sandboxes_disabled_or_absent_in_export(client, db, manager):
    headers = _settings_transfer_setup(client, db)
    doc = client.get("/api/cluster/settings/export", headers=headers).json()
    assert "sandbox" not in doc["cluster"]["enabled_roles"]
    assert all("sandbox" not in n["roles"] for n in doc["nodes"])

    # enabled but not assigned to a node: stays ticked without nodes after the round trip
    assert client.post("/api/cluster/plan/apply", headers=headers,
                       json={"role_assignments": {"llama": "hub-amd", "sandbox": []}}).status_code == 200
    doc = client.get("/api/cluster/settings/export", headers=headers).json()
    assert "sandbox" in doc["cluster"]["enabled_roles"]
    assert client.post("/api/cluster/plan/apply", headers=headers,
                       json={"role_assignments": {"llama": "hub-amd"}}).status_code == 200
    assert client.post("/api/cluster/settings/import", headers=headers, json=doc).status_code == 200
    listed = client.get("/api/cluster/nodes", headers=headers).json()
    assert listed["active_role_assignments"].get("sandbox") == []

    # older export without enabled_roles and without sandboxes: imports and leaves sandboxes off
    legacy = json.loads(json.dumps(doc))
    legacy["cluster"].pop("enabled_roles")
    assert client.post("/api/cluster/settings/import", headers=headers, json=legacy).status_code == 200
    listed = client.get("/api/cluster/nodes", headers=headers).json()
    assert "sandbox" not in listed["enabled_roles"]
    assert "sandbox" not in listed["active_role_assignments"]


def _fake_github(monkeypatch, calls, tag="v0.52.0"):
    import email.message
    import io
    import urllib.error
    import urllib.request

    digests = {"x86_64": "ab" * 32, "aarch64": "cd" * 32}

    class _Resp(io.BytesIO):
        def __init__(self, body, url):
            super().__init__(body)
            self._url = url
            self.headers = email.message.Message()

        def geturl(self):
            return self._url

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(request, timeout=None):
        url = request.full_url
        calls.append(url)
        assert "github.com/tanzfisch/Rueckgrat/releases/" in url
        name = url.rsplit("/", 1)[1]
        arch = "aarch64" if "aarch64" in name else "x86_64"
        return _Resp((digests[arch] + "  " + name.replace(".sha256", "") + "\n").encode(), "https://release-assets.githubusercontent.com/x")

    def fake_open(self, request, timeout=None):
        url = request.full_url
        calls.append("HEAD " + url)
        hdrs = email.message.Message()
        if "/latest/" in url:
            name = url.rsplit("/", 1)[1]
            hdrs["Location"] = "https://github.com/tanzfisch/Rueckgrat/releases/download/" + tag + "/" + name
            raise urllib.error.HTTPError(url, 302, "Found", hdrs, None)
        return _Resp(b"", url)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", fake_open)
    return digests


def _hb(client, token, version="0.1.0"):
    return client.post(
        "/api/cluster/heartbeat",
        headers={"Authorization": "Bearer " + token},
        json={"node_id": "worker-gpu-1", "agent_version": version, "applied_revision": ""},
    ).json()


def test_agent_update_resolves_github_release_per_arch(client, manager, fake_agent, monkeypatch):
    calls = []
    digests = _fake_github(monkeypatch, calls)
    manager.pair_node("https://192.168.2.177:8443", "654321", hub_url="http://192.168.2.39:8000")
    token = fake_agent.pair_calls[0][2]["auth_token"]
    headers = {"Authorization": "Bearer admin-jwt"}

    assert client.post("/api/cluster/agents/update", json={}).status_code == 401

    # no arch reported by the agent -> x86_64
    res = client.post("/api/cluster/agents/update", headers=headers, json={})
    assert res.status_code == 200, res.text
    queued = res.json()["nodes"]
    assert len(queued) == 1 and queued[0]["arch"] == "x86_64"
    assert queued[0]["version"] == "0.52.0"
    assert queued[0]["download_url"] == "https://github.com/tanzfisch/Rueckgrat/releases/download/v0.52.0/rueckgrat-agent-linux-x86_64"
    assert queued[0]["sha256"] == digests["x86_64"]

    body = _hb(client, token)
    assert body["agent_update"] == {
        "version": "0.52.0",
        "download_url": "https://github.com/tanzfisch/Rueckgrat/releases/download/v0.52.0/rueckgrat-agent-linux-x86_64",
        "sha256": digests["x86_64"],
    }
    # stays queued while the node still runs the old version and reports no failed attempt
    # (see test_agent_update_is_retried_after_transient_download_failure for failures)
    assert "agent_update" not in _hb(client, token)

    # aarch64 node, specific tag
    with manager._db.get_connection() as conn:
        conn.execute("UPDATE cluster_nodes SET hardware_json = ? WHERE node_id = ?", (json.dumps({"arch": "arm64"}), "worker-gpu-1"))
        conn.commit()
    res = client.post("/api/cluster/agents/update", headers=headers, json={"node_id": "worker-gpu-1", "tag": "v0.51.0"})
    assert res.status_code == 200, res.text
    node = res.json()["nodes"][0]
    assert node["arch"] == "aarch64" and node["version"] == "0.51.0"
    assert node["download_url"].endswith("/releases/download/v0.51.0/rueckgrat-agent-linux-aarch64")
    assert _hb(client, token)["agent_update"]["sha256"] == digests["aarch64"]
    assert not any("/latest/" in c for c in calls if "v0.51.0" in c)

    assert client.post("/api/cluster/agents/update", headers=headers, json={"node_id": "missing"}).status_code == 404


def test_agent_update_batch_fetches_sha_once_per_arch_and_override(client, manager, fake_agent, monkeypatch):
    # the override URL is a placeholder host; the binary download check is covered separately
    monkeypatch.setattr(ClusterManager, "_probe_agent_binary", lambda self, url: True)
    calls = []
    _fake_github(monkeypatch, calls)
    manager.pair_node("https://192.168.2.177:8443", "654321", hub_url="http://192.168.2.39:8000")
    token = fake_agent.pair_calls[0][2]["auth_token"]
    headers = {"Authorization": "Bearer admin-jwt"}
    with manager._db.get_connection() as conn:
        for nid in ("worker-2", "worker-3"):
            conn.execute(
                "INSERT INTO cluster_nodes (node_id, hostname, auth_token, mode, hardware_json) VALUES (?, ?, 'x', 'worker', '{}')",
                (nid, nid),
            )
        conn.commit()
    manager._agent_release_cache.clear()
    res = client.post("/api/cluster/agents/update", headers=headers, json={})
    assert res.status_code == 200, res.text
    assert len(res.json()["nodes"]) == 3
    sha_fetches = [c for c in calls if c.endswith(".sha256") and not c.startswith("HEAD")]
    assert len(sha_fetches) == 1

    # explicit override still works and does not touch GitHub
    before = len(calls)
    res = client.post(
        "/api/cluster/agents/update",
        headers=headers,
        json={"node_id": "worker-gpu-1", "version": "dev-1", "url": "http://192.168.2.39/dev-agent", "sha256": "EE" * 32},
    )
    assert res.status_code == 200, res.text
    assert len(calls) == before
    assert _hb(client, token)["agent_update"] == {
        "version": "dev-1",
        "download_url": "http://192.168.2.39/dev-agent",
        "sha256": "ee" * 32,
    }
    assert client.post(
        "/api/cluster/agents/update", headers=headers, json={"url": "http://x/agent"}
    ).status_code == 400


def test_parse_sha256_file_and_arch_normalization():
    from app.cluster import ClusterManager as CM
    assert CM.parse_sha256_file("9a62bb" + "0" * 58 + "  rueckgrat-agent-linux-x86_64\n") == "9a62bb" + "0" * 58
    assert CM.normalize_agent_arch("amd64") == "x86_64"
    assert CM.normalize_agent_arch("arm64") == "aarch64"
    assert CM.normalize_agent_arch("") == ""


def test_hub_url_derived_from_hub_node_lan_ip(client, manager, fake_agent, monkeypatch):
    monkeypatch.delenv("RUECKGRAT_HUB_URL", raising=False)
    # no hub node known -> falls back to the hub_url passed by the caller (request base url)
    manager.pair_node("https://192.168.2.177:8443", "654321", hub_url="http://fallback:14223")
    assert fake_agent.pair_calls[0][2]["hub_url"] == "http://fallback:14223"

    with manager._db.get_connection() as conn:
        conn.execute(
            "INSERT INTO cluster_nodes (node_id, hostname, agent_url, auth_token, mode, roles_json) "
            "VALUES ('hub-1', 'hub', 'https://192.168.2.39:8443', 'x', 'hub', '[\"hub\"]')"
        )
        conn.execute("DELETE FROM cluster_nodes WHERE node_id = 'worker-gpu-1'")
        conn.commit()
    fake_agent.probes["https://192.168.2.177:8443"]["mode"] = "unpaired"
    manager.pair_node("https://192.168.2.177:8443", "654321", hub_url="http://fallback:14223")
    assert fake_agent.pair_calls[-1][2]["hub_url"] == "https://192.168.2.39"
    assert len(fake_agent.pair_calls[-1][2]["hub_cert_fingerprint"]) == 64
    assert manager.resolve_hub_url() == "https://192.168.2.39"


def test_cluster_page_without_manual_agent_and_hub_url_fields():
    from app.cluster.cluster_page import ClusterPage
    html = ClusterPage().render("home")
    for gone in ("setHubUrl", "setAgentVer", "setAgentUrl", "setAgentSha"):
        assert gone not in html
    assert "Update all agents" in html
    assert 'id="setClusterName"' in html


def _simulate_agents_applied(db):
    with db.get_connection() as conn:
        conn.execute("UPDATE cluster_nodes SET applied_revision = desired_revision")
        conn.commit()


def _set_revisions(db, node_id, desired, applied):
    with db.get_connection() as conn:
        conn.execute(
            "UPDATE cluster_nodes SET desired_revision = ?, applied_revision = ? WHERE node_id = ?",
            (desired, applied, node_id),
        )
        conn.commit()


def _reinstalled_cluster_with_import(client, db):
    """Deploy a setup, export it, then mimic a reinstall: fresh revisions and imported settings."""
    _insert_planner_nodes(db)
    headers = {"Authorization": "Bearer admin-jwt"}
    assignments = {"llama": "hub-amd", "tts": "worker-nv"}
    res = client.post("/api/cluster/plan/apply", headers=headers, json={"role_assignments": assignments})
    assert res.status_code == 200, res.text
    doc = client.get("/api/cluster/settings/export", headers=headers).json()
    with db.get_connection() as conn:
        conn.execute("UPDATE cluster_nodes SET roles_json = '[\"hub\"]' WHERE node_id = 'hub-amd'")
        conn.execute("UPDATE cluster_nodes SET roles_json = '[]' WHERE node_id = 'worker-nv'")
        conn.commit()
    _set_revisions(db, "hub-amd", "bootstrap-1", "bootstrap-1")
    _set_revisions(db, "worker-nv", "", "")
    imported = client.post("/api/cluster/settings/import", headers=headers, json=doc)
    assert imported.status_code == 200, imported.text
    nodes = {n["node_id"]: n for n in manager_nodes(client, headers)}
    assert nodes["hub-amd"]["roles"] == ["hub", "llama"]
    assert nodes["worker-nv"]["roles"] == ["tts"]
    # import itself does not deploy
    assert nodes["hub-amd"]["desired_revision"] == "bootstrap-1"
    assert nodes["worker-nv"]["desired_revision"] == ""
    return headers, assignments


def manager_nodes(client, headers):
    return client.get("/api/cluster/nodes", headers=headers).json()["nodes"]


def test_apply_after_reinstall_and_import_deploys_unchanged_form(client, db):
    headers, assignments = _reinstalled_cluster_with_import(client, db)

    applied = client.post("/api/cluster/plan/apply", headers=headers, json={"role_assignments": assignments})
    assert applied.status_code == 200, applied.text
    assert {n["node_id"] for n in applied.json()["updated_nodes"]} == {"hub-amd", "worker-nv"}
    nodes = {n["node_id"]: n for n in applied.json()["nodes"]}
    assert nodes["hub-amd"]["desired_revision"] == "rev-1"
    assert nodes["worker-nv"]["desired_revision"] == "rev-1"

    # queued but not yet applied: a second click does not queue again
    again = client.post("/api/cluster/plan/apply", headers=headers, json={"role_assignments": assignments})
    assert again.json()["updated_nodes"] == []

    # once the agents report the deployed revision, Apply & Deploy says nothing is needed
    _simulate_agents_applied(db)
    synced = client.post("/api/cluster/plan/apply", headers=headers, json={"role_assignments": assignments})
    assert synced.json()["updated_nodes"] == []
    nodes = {n["node_id"]: n for n in synced.json()["nodes"]}
    assert nodes["hub-amd"]["desired_revision"] == "rev-1"
    assert nodes["worker-nv"]["desired_revision"] == "rev-1"


def test_apply_deploys_reinstalled_nodes_that_were_never_deployed(client, db):
    _insert_planner_nodes(db)
    headers = {"Authorization": "Bearer admin-jwt"}
    assignments = {"llama": "hub-amd", "tts": "worker-nv"}
    # roles already stored (e.g. imported by an older Hub without the pending flag), never deployed
    with db.get_connection() as conn:
        conn.execute("UPDATE cluster_nodes SET roles_json = '[\"hub\", \"llama\"]' WHERE node_id = 'hub-amd'")
        conn.execute("UPDATE cluster_nodes SET roles_json = '[\"tts\"]' WHERE node_id = 'worker-nv'")
        conn.commit()
    _set_revisions(db, "hub-amd", "bootstrap-1", "bootstrap-1")
    _set_revisions(db, "worker-nv", "", "")

    applied = client.post("/api/cluster/plan/apply", headers=headers, json={"role_assignments": assignments})
    assert {n["node_id"] for n in applied.json()["updated_nodes"]} == {"hub-amd", "worker-nv"}
    again = client.post("/api/cluster/plan/apply", headers=headers, json={"role_assignments": assignments})
    assert again.json()["updated_nodes"] == []


def test_apply_after_autosaved_cluster_setting_deploys_affected_nodes(client, db):
    _insert_planner_nodes(db)
    headers = {"Authorization": "Bearer admin-jwt"}
    assignments = {"llama": "hub-amd", "tts": "worker-nv"}
    client.post("/api/cluster/plan/apply", headers=headers, json={"role_assignments": assignments})
    _simulate_agents_applied(db)
    before = {n["node_id"]: n["desired_revision"] for n in manager_nodes(client, headers)}

    # auto-save stores the setting without deploying
    saved = client.put("/api/cluster/settings", headers=headers, json={
        "advanced": {"camera_detection": "false"}, "defer_deploy": True,
    })
    assert saved.status_code == 200, saved.text
    assert {n["node_id"]: n["desired_revision"] for n in manager_nodes(client, headers)} == before

    applied = client.post("/api/cluster/plan/apply", headers=headers, json={"role_assignments": assignments})
    updated = {n["node_id"] for n in applied.json()["updated_nodes"]}
    assert "worker-nv" in updated

    _simulate_agents_applied(db)
    same = client.post("/api/cluster/plan/apply", headers=headers, json={"role_assignments": assignments})
    assert same.json()["updated_nodes"] == []


def test_cluster_page_settings_save_on_change_without_save_buttons(client):
    ui = client.get("/cluster").text
    assert "saveClusterNameBtn" not in ui
    assert "Save settings" not in ui
    assert "defer_deploy: true" in ui
    assert "Apply &amp; Deploy" in ui



def _insert_log_node(db, node_id, hostname, *, online=True, mode="worker"):
    seen = datetime.now(timezone.utc).isoformat(timespec="seconds") if online else "2020-01-01T00:00:00+00:00"
    with db.get_connection() as conn:
        conn.execute(
            "INSERT INTO cluster_nodes (node_id, hostname, agent_url, cert_fingerprint, auth_token, mode, last_seen_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (node_id, hostname, "https://" + node_id + ":8443", "ab" * 32, "tok-" + node_id, mode, seen),
        )
        conn.commit()


def _log_entry(ts, service, line, level=""):
    return {"ts": ts, "service": service, "level": level, "line": line}


def test_cluster_logs_merge_filter_and_unreachable_nodes(client, db, fake_agent):
    _insert_log_node(db, "hub-1", "hub-box", mode="hub")
    _insert_log_node(db, "worker-1", "gpu-box")
    _insert_log_node(db, "old-1", "old-box")
    _insert_log_node(db, "off-1", "off-box", online=False)

    calls = []

    def fetch_node_logs(agent_url, auth_token, cert_fingerprint, tail=200, since="", service="", include_agent=True):
        calls.append((agent_url, auth_token, since, service, include_agent, tail))
        if "old-1" in agent_url:
            return 404, {}
        if "hub-1" in agent_url:
            return 200, {
                "entries": [
                    _log_entry("2026-12-22T19:00:02.000000Z", "hub", "INFO:     hub started", "info"),
                    _log_entry("2026-12-22T19:00:06.000000Z", "caddy", '{"level":"warn"}', "warn"),
                    _log_entry("2026-12-22T19:00:08.000000Z", "agent", "Heartbeat failed", "error"),
                ],
                "services": ["caddy", "hub", "agent"],
            }
        return 200, {
            "entries": [
                _log_entry("2026-12-22T19:00:04.000000Z", "llama", "E srv load failed", "error"),
                _log_entry("2026-12-22T19:00:01.000000Z", "node", "camera frame", "debug"),
            ],
            "services": ["llama", "node", "agent"],
        }

    fake_agent.fetch_node_logs = fetch_node_logs
    admin = {"Authorization": "Bearer admin-jwt"}

    assert client.get("/api/cluster/logs").status_code == 401

    res = client.get("/api/cluster/logs", headers=admin)
    assert res.status_code == 200
    data = res.json()
    assert [e["line"] for e in data["entries"]] == [
        "camera frame", "INFO:     hub started", "E srv load failed", '{"level":"warn"}', "Heartbeat failed",
    ]
    assert [e["node"] for e in data["entries"]] == ["gpu-box", "hub-box", "gpu-box", "hub-box", "hub-box"]
    assert data["warnings"] == [{"node_id": "old-1", "node": "old-box", "message": "Agent needs update for logs"}]
    assert {n["node_id"] for n in data["nodes"]} == {"hub-1", "worker-1", "old-1", "off-1"}
    # the Hub's own Deploy source services are always offered
    assert data["services"] == ["agent", "agent-update", "caddy", "deploy", "hub", "llama", "node"]
    # offline nodes are not queried unless selected; default since is 1h
    assert all("off-1" not in c[0] for c in calls)
    assert all(c[1] == "tok-" + c[0].split("//")[1].split(":")[0] and c[2] == "1h" for c in calls)
    assert "tok-" not in res.text

    def lines(query):
        r = client.get("/api/cluster/logs?" + query, headers=admin)
        assert r.status_code == 200, r.text
        return [e["line"] for e in r.json()["entries"]]

    assert lines("node_id=worker-1") == ["camera frame", "E srv load failed"]
    assert lines("node_id=off-1") == ["camera frame", "E srv load failed"]  # an offline node is queried when selected explicitly
    assert lines("service=hub") == ["INFO:     hub started"]
    assert lines("level=error") == ["E srv load failed", "Heartbeat failed"]
    assert lines("level=warn%2B") == ["E srv load failed", '{"level":"warn"}', "Heartbeat failed"]
    assert lines("level=info%2B") == ["INFO:     hub started", "E srv load failed", '{"level":"warn"}', "Heartbeat failed"]
    assert lines("level=debug") == [
        "camera frame", "INFO:     hub started", "E srv load failed", '{"level":"warn"}', "Heartbeat failed",
    ]
    assert lines("q=FAILED") == ["E srv load failed", "Heartbeat failed"]
    assert lines("include_agent=false&service=agent") == []
    assert lines("since=15m") and calls[-1][2] == "15m"

    assert client.get("/api/cluster/logs?since=yesterday", headers=admin).status_code == 400
    assert client.get("/api/cluster/logs?service=hub%3Bid", headers=admin).status_code == 400
    assert client.get("/api/cluster/logs?level=loud", headers=admin).status_code == 400


def test_cluster_logs_offline_node_error_is_reported(client, db, fake_agent):
    _insert_log_node(db, "hub-1", "hub-box", mode="hub")

    def fetch_node_logs(*args, **kwargs):
        raise AgentClientError("Failed to connect to agent")

    fake_agent.fetch_node_logs = fetch_node_logs
    res = client.get("/api/cluster/logs", headers={"Authorization": "Bearer admin-jwt"})
    assert res.status_code == 200
    assert res.json()["entries"] == []
    assert res.json()["warnings"] == [{"node_id": "hub-1", "node": "hub-box", "message": "Could not reach the agent"}]


def test_logs_ui_route_nav_and_js_syntax(client, tmp_path):
    import re
    import shutil
    import subprocess

    res = client.get("/logs")
    assert res.status_code == 200
    html = res.text
    for needle in ('href="/logs"', 'id="logNode"', 'id="logService"', 'id="logLevel"', 'id="logSince"',
                   'id="logSearch"', 'id="logIncludeAgent"', 'id="logLive"', "/api/cluster/logs?", "Warn+",
                   'id="hubLogLevel"', "Hub &amp; Nodes Log Level", "/api/cluster/log-level", "Filter displayed lines"):
        assert needle in html
    assert 'href="/logs" class="active"' in html
    assert 'href="/logs"' in client.get("/dashboard").text
    gjs = shutil.which("gjs")
    if gjs:
        for i, script in enumerate(re.findall(r"<script>(.*?)<\/script>", html, re.S)):
            path = tmp_path / f"logs_{i}.js"
            path.write_text(script)
            check = subprocess.run(
                [gjs, "-c", "new Function(new TextDecoder().decode(imports.gi.GLib.file_get_contents('"
                     + str(path) + "')[1]));"],
                capture_output=True, text=True, timeout=20,
            )
            assert "SyntaxError" not in check.stderr, check.stderr


# #326 live log level of the hub and its nodes on the Logs page (the former hub management's "log-level")

@pytest.fixture
def log_level_settings(tmp_path, monkeypatch):
    from app.utils import hub_settings
    path = tmp_path / "hub_settings.json"
    monkeypatch.setattr(hub_settings, "SETTINGS_PATH", path)
    return hub_settings.HubSettings(path)


@pytest.fixture
def log_level_client(db):
    """a client whose token picks the user: admin-jwt = martin (admin), guest-jwt = guest (not admin)"""
    db.create_user("martin", "hash", is_admin=True)
    db.create_user("guest", "hash")
    app = FastAPI()
    users = {"Bearer admin-jwt": "martin", "Bearer guest-jwt": "guest"}

    def fake_user(request: Request) -> str:
        name = users.get(request.headers.get("authorization", ""))
        if name is None:
            raise HTTPException(status_code=401, detail="Unauthorized")
        return name

    app.state.db = db
    manager = ClusterManager(db)
    app.include_router(ClusterRouter(lambda: manager, fake_user).get_router())
    return TestClient(app)


def test_admin_reads_and_sets_the_log_level_of_hub_and_nodes(log_level_client, log_level_settings):
    from app.utils.infrastructure import LOG_LEVEL
    admin = {"Authorization": "Bearer admin-jwt"}

    res = log_level_client.get("/api/cluster/log-level", headers=admin)
    assert res.status_code == 200
    assert res.json() == {"level": "debug", "stored": False, "default": "debug",
                          "choices": ["debug", "info", "warning", "error", "critical"]}

    res = log_level_client.put("/api/cluster/log-level", json={"level": "Warning"}, headers=admin)
    assert res.status_code == 200, res.text
    assert res.json()["level"] == "warning" and res.json()["stored"] is True
    # the same hub setting the former hub management's "log-level warning" writes, in upper case
    assert log_level_settings.stored(LOG_LEVEL) == "WARNING"
    assert log_level_client.get("/api/cluster/log-level", headers=admin).json()["level"] == "warning"

    # and a level set by hub management shows up here
    log_level_settings.set(LOG_LEVEL, "ERROR")
    assert log_level_client.get("/api/cluster/log-level", headers=admin).json()["level"] == "error"


def test_invalid_log_level_is_rejected(log_level_client, log_level_settings):
    from app.utils.infrastructure import LOG_LEVEL
    admin = {"Authorization": "Bearer admin-jwt"}
    for level in ("loud", "", "trace"):
        res = log_level_client.put("/api/cluster/log-level", json={"level": level}, headers=admin)
        assert res.status_code == 400, (level, res.text)
    assert log_level_settings.stored(LOG_LEVEL) is None


def test_log_level_endpoints_are_admin_only(log_level_client, log_level_settings):
    from app.utils.infrastructure import LOG_LEVEL
    guest = {"Authorization": "Bearer guest-jwt"}
    res = log_level_client.get("/api/cluster/log-level", headers=guest)
    assert res.status_code == 403 and res.json()["detail"] == "Admin access required"
    res = log_level_client.put("/api/cluster/log-level", json={"level": "debug"}, headers=guest)
    assert res.status_code == 403 and res.json()["detail"] == "Admin access required"
    assert log_level_client.get("/api/cluster/log-level").status_code == 401
    assert log_level_client.put("/api/cluster/log-level", json={"level": "debug"}).status_code == 401
    assert log_level_settings.stored(LOG_LEVEL) is None


# #326 Debug Tools: offline simulation, maintenance status/run and protocols (the former hub management's debug commands)

@pytest.fixture
def debug_settings(tmp_path, monkeypatch):
    from app.utils import hub_settings
    path = tmp_path / "hub_settings.json"
    monkeypatch.setattr(hub_settings, "SETTINGS_PATH", path)
    return hub_settings.HubSettings(path)


@pytest.fixture
def debug_client(db):
    """a client whose token picks the user: admin-jwt = martin (admin), guest-jwt = guest (not admin)"""
    db.create_user("martin", "hash", is_admin=True)
    db.create_user("guest", "hash")
    app = FastAPI()
    users = {"Bearer admin-jwt": "martin", "Bearer guest-jwt": "guest"}

    def fake_user(request: Request) -> str:
        name = users.get(request.headers.get("authorization", ""))
        if name is None:
            raise HTTPException(status_code=401, detail="Unauthorized")
        return name

    app.state.db = db
    manager = ClusterManager(db)
    app.include_router(ClusterRouter(lambda: manager, fake_user).get_router())
    return TestClient(app)


DEBUG_ADMIN = {"Authorization": "Bearer admin-jwt"}


class FakeMaintenanceSweeper:
    """stands in for the hub's MaintenanceSweeper: records the sweeps instead of running the llm"""

    def __init__(self, gate=None):
        self.calls: list[tuple] = []
        self.gate = gate

    def sweep(self, user_id, limit, task_names=None, until=None):
        self.calls.append((user_id, limit, task_names))
        if self.gate is not None:
            self.gate.wait(10)
        return True


def test_admin_toggles_simulated_offline(debug_client, debug_settings):
    from app.utils.infrastructure import SIMULATE_OFFLINE
    assert debug_client.get("/api/cluster/debug/offline-simulate", headers=DEBUG_ADMIN).json() == {"enabled": False}
    assert debug_client.get("/api/dashboard", headers=DEBUG_ADMIN).json()["simulate_offline"] is False

    res = debug_client.put("/api/cluster/debug/offline-simulate", json={"enabled": True}, headers=DEBUG_ADMIN)
    assert res.status_code == 200 and res.json() == {"enabled": True}
    # the same hub setting the former hub management's "offline simulate on" writes
    assert debug_settings.stored(SIMULATE_OFFLINE) == "1"
    assert debug_client.get("/api/dashboard", headers=DEBUG_ADMIN).json()["simulate_offline"] is True

    res = debug_client.put("/api/cluster/debug/offline-simulate", json={"enabled": False}, headers=DEBUG_ADMIN)
    assert res.status_code == 200 and res.json() == {"enabled": False}
    assert debug_settings.stored(SIMULATE_OFFLINE) == ""
    assert debug_client.get("/api/cluster/debug/offline-simulate", headers=DEBUG_ADMIN).json() == {"enabled": False}


def test_maintenance_status_and_manual_run(debug_client, db):
    from app.maintenance import sweeper as sweeper_settings
    res = debug_client.get("/api/cluster/debug/maintenance", headers=DEBUG_ADMIN)
    assert res.status_code == 200, res.text
    data = res.json()
    assert [j["name"] for j in data["jobs"]] == ["summaries", "retention"]
    assert "summarized" in data["jobs"][0]["status"] and "kinds" in data["jobs"][1]["status"]
    assert data["window"]["batch"] == sweeper_settings.BATCH
    assert data["users"] == ["guest", "martin"]
    assert data["run"]["running"] is False and data["run"]["started_at"] is None

    fake = FakeMaintenanceSweeper()
    debug_client.app.state.maintenance = fake
    res = debug_client.post("/api/cluster/debug/maintenance/run",
                            json={"job": "summaries", "all": False, "user": "guest"}, headers=DEBUG_ADMIN)
    assert res.status_code == 202, res.text
    for _ in range(100):
        run = debug_client.get("/api/cluster/debug/maintenance", headers=DEBUG_ADMIN).json()["run"]
        if not run["running"] and run["finished_at"]:
            break
        import time
        time.sleep(0.05)
    assert fake.calls == [(db.get_user_id("guest"), sweeper_settings.BATCH, ["summaries"])]
    assert run["running"] is False and run["completed"] is True and run["error"] is None
    assert run["request"] == {"job": "summaries", "all": False, "user": "guest"}
    assert "summaries" in run["after"]

    res = debug_client.post("/api/cluster/debug/maintenance/run", json={"all": True}, headers=DEBUG_ADMIN)
    assert res.status_code == 202
    for _ in range(100):
        if not debug_client.get("/api/cluster/debug/maintenance", headers=DEBUG_ADMIN).json()["run"]["running"]:
            break
        time.sleep(0.05)
    assert fake.calls[-1] == (None, None, None)


def test_maintenance_run_rejects_bad_requests_and_a_second_run(debug_client):
    import threading
    import time
    fake = FakeMaintenanceSweeper()
    debug_client.app.state.maintenance = fake
    assert debug_client.post("/api/cluster/debug/maintenance/run", json={"job": "nope"}, headers=DEBUG_ADMIN).status_code == 400
    assert debug_client.post("/api/cluster/debug/maintenance/run", json={"user": "nobody"}, headers=DEBUG_ADMIN).status_code == 404
    assert fake.calls == []

    gate = threading.Event()
    slow = FakeMaintenanceSweeper(gate)
    debug_client.app.state.maintenance = slow
    assert debug_client.post("/api/cluster/debug/maintenance/run", json={}, headers=DEBUG_ADMIN).status_code == 202
    assert debug_client.get("/api/cluster/debug/maintenance", headers=DEBUG_ADMIN).json()["run"]["running"] is True
    assert debug_client.post("/api/cluster/debug/maintenance/run", json={}, headers=DEBUG_ADMIN).status_code == 409
    gate.set()
    for _ in range(100):
        if not debug_client.get("/api/cluster/debug/maintenance", headers=DEBUG_ADMIN).json()["run"]["running"]:
            break
        time.sleep(0.05)
    assert len(slow.calls) == 1


def test_protocols_list_show_and_tool_stats(debug_client, db):
    user_id = db.get_user_id("martin")
    first = db.create_protocol("job-1", "job", user_id, "first job")
    db.add_protocol_line(first, 0, {"at": "2026-12-23 08:00:00", "agent": "controller", "agent_id": "c", "step": 1,
                                    "task": None, "action": "plan", "ok": True, "data": {"out": {"plan": "o1"}}},
                         {"o1": {"kind": "plan", "text": "a plan"}})
    db.add_protocol_tool_call(first, {"call": 1, "at": "2026-12-23 08:00:01", "agent_id": "w1", "step": 1, "task": "t1",
                                      "tool": "web_search", "args": "{}", "ok": False, "error": "timeout", "duration_ms": 1200})
    db.finish_protocol(first, "done")
    second = db.create_protocol("pass-1", "companion", user_id, "a pass")

    res = debug_client.get("/api/cluster/debug/protocols", headers=DEBUG_ADMIN)
    assert res.status_code == 200, res.text
    rows = res.json()["protocols"]
    assert [r["id"] for r in rows] == [second, first]
    assert rows[1]["finished_at"] and rows[0]["finished_at"] is None
    assert rows[1]["tool_calls"] == 1 and rows[1]["failed_calls"] == 1
    assert len(debug_client.get("/api/cluster/debug/protocols?limit=1", headers=DEBUG_ADMIN).json()["protocols"]) == 1
    assert debug_client.get("/api/cluster/debug/protocols?limit=0", headers=DEBUG_ADMIN).status_code == 400

    res = debug_client.get(f"/api/cluster/debug/protocols/{first}", headers=DEBUG_ADMIN)
    assert res.status_code == 200
    protocol = res.json()
    assert protocol["id"] == first and len(protocol["lines"]) == 1
    assert protocol["tool_calls"][0]["tool"] == "web_search"
    assert protocol["outputs"]["o1"]["text"] == "a plan"
    assert debug_client.get("/api/cluster/debug/protocols/99999", headers=DEBUG_ADMIN).status_code == 404

    # "tools" is not taken as a protocol id
    res = debug_client.get("/api/cluster/debug/protocols/tools", headers=DEBUG_ADMIN)
    assert res.status_code == 200, res.text
    tools = res.json()["tools"]
    assert tools[0]["tool"] == "web_search" and tools[0]["calls"] == 1 and tools[0]["failed"] == 1
    assert tools[0]["last_error"] == "timeout"


def test_debug_endpoints_are_admin_only(debug_client, debug_settings):
    from app.utils.infrastructure import SIMULATE_OFFLINE
    guest = {"Authorization": "Bearer guest-jwt"}
    calls = [
        ("get", "/api/cluster/debug/offline-simulate", None),
        ("put", "/api/cluster/debug/offline-simulate", {"enabled": True}),
        ("get", "/api/cluster/debug/maintenance", None),
        ("post", "/api/cluster/debug/maintenance/run", {}),
        ("get", "/api/cluster/debug/protocols", None),
        ("get", "/api/cluster/debug/protocols/tools", None),
        ("get", "/api/cluster/debug/protocols/1", None),
    ]
    for method, url, body in calls:
        kwargs = {"json": body} if body is not None else {}
        res = getattr(debug_client, method)(url, headers=guest, **kwargs)
        assert res.status_code == 403 and res.json()["detail"] == "Admin access required", (url, res.text)
        res = getattr(debug_client, method)(url, **kwargs)
        assert res.status_code == 401, (url, res.text)
    assert debug_settings.stored(SIMULATE_OFFLINE) is None


def test_debug_ui_route_nav_and_js_syntax(client, tmp_path):
    import re
    import shutil
    import subprocess

    res = client.get("/debug")
    assert res.status_code == 200
    html = res.text
    for needle in ('href="/debug"', 'id="offlineToggle"', "/api/cluster/debug/offline-simulate", 'id="maintJobs"',
                   'id="maintRun"', "/api/cluster/debug/maintenance"):
        assert needle in html
    # the protocols moved to their own Protocols sub-site
    for needle in ('id="protoTable"', 'id="protoToolsTable"', "/api/cluster/debug/protocols", 'id="debugProtocols"'):
        assert needle not in html
    assert 'href="/debug" class="active"' in html
    for page in ("/dashboard", "/logs", "/cluster"):
        assert 'href="/debug"' in client.get(page).text
    assert 'id="dashSimulatedOffline"' in client.get("/dashboard").text
    gjs = shutil.which("gjs")
    if gjs:
        for page in ("/debug", "/dashboard"):
            for i, script in enumerate(re.findall(r"<script>(.*?)<\/script>", client.get(page).text, re.S)):
                path = tmp_path / f"debug_{page.strip('/')}_{i}.js"
                path.write_text(script)
                check = subprocess.run(
                    [gjs, "-c", "new Function(new TextDecoder().decode(imports.gi.GLib.file_get_contents('"
                         + str(path) + "')[1]));"],
                    capture_output=True, text=True, timeout=20,
                )
                assert "SyntaxError" not in check.stderr, check.stderr


def test_protocols_ui_route_nav_order_and_js_syntax(client, tmp_path):
    import re
    import shutil
    import subprocess

    res = client.get("/protocols")
    assert res.status_code == 200
    html = res.text
    for needle in ('href="/protocols"', 'id="debugProtocols"', 'id="protoTable"', 'id="protoToolsTable"',
                   "/api/cluster/debug/protocols", "Recent Protocols", "Tool Stats"):
        assert needle in html
    assert 'href="/protocols" class="active"' in html
    assert 'id="offlineToggle"' not in html and 'id="maintJobs"' not in html
    # Protocols is its own top-level nav item between Logs and Debug
    nav = re.search(r'<nav id="siteNav".*?</nav>', html, re.S).group(0)
    hrefs = re.findall(r'href="([^"]+)"', nav)
    assert hrefs.index("/logs") + 1 == hrefs.index("/protocols") == hrefs.index("/debug") - 1, hrefs
    for page in ("/dashboard", "/logs", "/cluster", "/debug"):
        assert 'href="/protocols"' in client.get(page).text
    gjs = shutil.which("gjs")
    if gjs:
        for page in ("/protocols", "/debug"):
            for i, script in enumerate(re.findall(r"<script>(.*?)<\/script>", client.get(page).text, re.S)):
                path = tmp_path / f"protocols_{page.strip('/')}_{i}.js"
                path.write_text(script)
                check = subprocess.run(
                    [gjs, "-c", "new Function(new TextDecoder().decode(imports.gi.GLib.file_get_contents('"
                         + str(path) + "')[1]));"],
                    capture_output=True, text=True, timeout=20,
                )
                assert "SyntaxError" not in check.stderr, check.stderr



def test_stack_renderer_torch_rocm_index_for_rdna4_and_older():
    renderer = StackRenderer()
    assert renderer.torch_rocm_index("gfx1200") == "rocm6.4"
    assert renderer.torch_rocm_index("gfx1201") == "rocm6.4"
    assert renderer.torch_rocm_index("gfx1100") == "rocm6.3"
    assert renderer.torch_rocm_index("gfx1030") == "rocm6.3"
    # Fallback by GPU name when an older agent does not report amd_gfx yet
    assert renderer.torch_rocm_index("", [{"name": "Advanced Micro Devices, Inc. [AMD/ATI] Navi 44 [RX 9060 XT] (rev c0)"}]) == "rocm6.4"
    assert renderer.torch_rocm_index("", [{"name": "Advanced Micro Devices, Inc. [AMD/ATI] Navi 31 [Radeon RX 7900 XT/7900 XTX]"}]) == "rocm6.3"

    stack = renderer.render(
        revision="rev-1",
        roles=["image_gen"],
        gpu_backend="amd",
        cluster_name="home",
        source_url="https://example.com/src.tar.gz",
        amd_gfx="gfx1200",
    )
    assert "TORCH_ROCM_INDEX: ${TORCH_ROCM_INDEX:-rocm6.4}" in stack["compose_yml"]
    assert "TORCH_ROCM_INDEX=rocm6.4" in stack["env_file"]


def test_stack_renderer_hub_includes_docker_socket_group_add():
    renderer = StackRenderer()
    stack = renderer.render(
        revision="rev-1",
        roles=["hub"],
        gpu_backend="cpu",
        cluster_name="home",
        source_url="https://example.com/src.tar.gz",
    )
    assert "/var/run/docker.sock:/var/run/docker.sock" in stack["compose_yml"]
    assert 'group_add:\n      - "${HOST_DOCKER_GID:-989}"' in stack["compose_yml"]


def test_stack_renderer_caddyfile_sets_default_sni_for_ip_tls():
    renderer = StackRenderer()
    stack = renderer.render(
        revision="rev-1",
        roles=["hub"],
        gpu_backend="cpu",
        cluster_name="home",
        source_url="https://example.com/src.tar.gz",
        cluster_nodes=[{"node_id": "n1", "mode": "hub", "roles": ["hub"], "ip": "192.168.2.39", "hostname": "devbox"}],
    )
    caddyfile = stack["extra_files"]["caddy/Caddyfile"]
    assert "default_sni rueckgrat.hub" in caddyfile
    assert "192.168.2.39" in caddyfile


def test_stack_renderer_llama_and_instruct_healthchecks_use_configured_port():
    renderer = StackRenderer()
    stack = renderer.render(
        revision="rev-1",
        roles=["llama", "instruct_llama"],
        gpu_backend="nvidia",
        cluster_name="home",
        source_url="https://example.com/src.tar.gz",
    )
    compose = stack["compose_yml"]
    assert 'test: ["CMD", "curl", "-f", "http://localhost:${LLAMA_SERVER_PORT:-8080}/health"]' in compose
    assert 'test: ["CMD", "curl", "-f", "http://localhost:${INSTRUCT_SERVER_PORT:-8081}/health"]' in compose


def test_discover_and_reconnect_existing_worker_peers(client, manager, fake_agent):
    headers = {"Authorization": "Bearer admin-jwt"}

    # Report a mix of unpaired, existing worker, and other hub LAN peers
    manager._ingest_discovered_peers([
        {
            "node_id": "unpaired-1",
            "hostname": "fresh-box",
            "ip": "192.168.2.150",
            "port": 8443,
            "mode": "unpaired",
            "cert_fingerprint": "11" * 32,
            "hardware": {"cpu_cores": 8},
        },
        {
            "node_id": "existing-worker-1",
            "hostname": "rueckgrat.image",
            "ip": "192.168.2.239",
            "port": 8443,
            "mode": "worker",
            "cluster_id": "ac4e90c5ad006fe2",
            "cluster_name": "home",
            "cert_fingerprint": "22" * 32,
            "hardware": {"cpu_cores": 8},
        },
        {
            "node_id": "other-hub-1",
            "hostname": "other-hub",
            "ip": "192.168.2.40",
            "port": 8443,
            "mode": "hub",
            "cluster_id": "deadbeef12345678",
            "cluster_name": "lab",
            "cert_fingerprint": "33" * 32,
            "hardware": {"cpu_cores": 12},
        },
    ])

    # Default listing keeps discovered_peers unpaired-only and omits existing_peers
    default_res = client.get("/api/cluster/nodes", headers=headers)
    assert default_res.status_code == 200
    default_data = default_res.json()
    assert [p["node_id"] for p in default_data["discovered_peers"]] == ["unpaired-1"]
    assert "existing_peers" not in default_data

    # include_existing=true exposes configured worker peers with cluster metadata, excluding hubs
    existing_res = client.get("/api/cluster/nodes?include_existing=true", headers=headers)
    assert existing_res.status_code == 200
    existing_data = existing_res.json()
    assert [p["node_id"] for p in existing_data["discovered_peers"]] == ["unpaired-1"]
    assert len(existing_data["existing_peers"]) == 1
    peer = existing_data["existing_peers"][0]
    assert peer["node_id"] == "existing-worker-1"
    assert peer["mode"] == "worker"
    assert peer["cluster_id"] == "ac4e90c5ad006fe2"
    assert peer["cluster_name"] == "home"
    assert peer["agent_url"] == "https://192.168.2.239:8443"

    # Unpaired peer still requires a pairing code
    missing_code = client.post(
        "/api/cluster/nodes/pair",
        headers=headers,
        json={"agent_url": "https://192.168.2.177:8443", "pairing_code": ""},
    )
    assert missing_code.status_code == 400

    # Hub peer is still rejected with 409
    fake_agent.probes["https://192.168.2.40:8443"] = {
        "node_id": "other-hub-1",
        "hostname": "other-hub",
        "agent_version": "0.51.6",
        "mode": "hub",
        "cert_fingerprint": "33" * 32,
        "agent_url": "https://192.168.2.40:8443",
        "hardware": {},
    }
    hub_reject = client.post(
        "/api/cluster/nodes/pair",
        headers=headers,
        json={"agent_url": "https://192.168.2.40:8443", "pairing_code": ""},
    )
    assert hub_reject.status_code == 409

    # Existing worker peer: if the remote agent refuses (409), Hub surfaces 409 + message
    fake_agent.probes["https://192.168.2.239:8443"] = {
        "node_id": "existing-worker-1",
        "hostname": "rueckgrat.image",
        "agent_version": "0.51.7",
        "mode": "worker",
        "cluster_id": "ac4e90c5ad006fe2",
        "cluster_name": "home",
        "cert_fingerprint": "22" * 32,
        "agent_url": "https://192.168.2.239:8443",
        "hardware": {"cpu_cores": 8},
    }
    fake_agent.reject_pair = "Agent pairing rejected (409): Node is already paired with an active Hub"
    refused = client.post(
        "/api/cluster/nodes/pair",
        headers=headers,
        json={"agent_url": "https://192.168.2.239:8443", "pairing_code": ""},
    )
    assert refused.status_code == 409
    assert "active Hub" in refused.json()["detail"]

    # When the worker accepts (orphaned), reconnect succeeds with empty pairing_code
    fake_agent.reject_pair = None
    reconnected = client.post(
        "/api/cluster/nodes/pair",
        headers=headers,
        json={"agent_url": "https://192.168.2.239:8443", "pairing_code": ""},
    )
    assert reconnected.status_code == 200
    assert reconnected.json()["node_id"] == "existing-worker-1"
    assert fake_agent.pair_calls[-1][2]["pairing_code"] == ""

    # Once paired, it disappears from existing_peers
    after_res = client.get("/api/cluster/nodes?include_existing=true", headers=headers)
    assert after_res.status_code == 200
    assert after_res.json()["existing_peers"] == []

    # Cluster UI renders Search for existing nodes, clickable peer URL link, and Reconnect
    ui = client.get("/cluster")
    assert ui.status_code == 200
    assert "Search for existing nodes" in ui.text
    assert 'class="peer-url"' in ui.text
    assert "Reconnect" in ui.text


def test_cluster_setup_selection_autosaves_across_reload(client, db, manager):
    headers = {"Authorization": "Bearer admin-jwt"}
    _insert_node_row(db, "hub-amd", "devbox", "https://192.168.2.39:8443", mode="hub", roles=["hub", "llama"], online=True)
    _insert_node_row(db, "worker-tts", "chatterbox", "https://192.168.2.177:8443", roles=["tts"], online=True)
    listed = client.get("/api/cluster/nodes", headers=headers).json()
    assert listed["active_role_assignments"] == {"llama": "hub-amd", "tts": "worker-tts"}

    # Cluster Setup changed but not applied: tts unticked, embedding ticked without a node, llama moved
    saved = client.put("/api/cluster/settings", headers=headers,
                       json={"defer_deploy": True,
                             "setup_role_assignments": {"embedding": "", "llama": "worker-tts"}})
    assert saved.status_code == 200, saved.text

    # leaving the page and coming back (a fresh load) still shows the auto-saved selection
    listed = client.get("/api/cluster/nodes", headers=headers).json()
    assert listed["active_role_assignments"] == {"embedding": "", "llama": "worker-tts"}
    # nothing was deployed or reassigned by the auto-save
    assert _roles_by_id(manager) == {"hub-amd": ["hub", "llama"], "worker-tts": ["tts"]}

    bad = client.put("/api/cluster/settings", headers=headers,
                     json={"defer_deploy": True, "setup_role_assignments": {"bogus": ""}})
    assert bad.status_code == 400

    # Apply & Deploy makes the applied selection the shown one again
    applied = client.post("/api/cluster/plan/apply", headers=headers,
                          json={"role_assignments": {"embedding": "hub-amd", "llama": "worker-tts"}})
    assert applied.status_code == 200, applied.text
    assert manager.get_setup_draft() is None
    listed = client.get("/api/cluster/nodes", headers=headers).json()
    assert listed["active_role_assignments"].get("embedding") == "hub-amd"
    assert listed["active_role_assignments"].get("llama") == "worker-tts"
    assert "tts" not in listed["active_role_assignments"]


def _hb_err(client, token, version="0.51.10", last_error=""):
    return client.post(
        "/api/cluster/heartbeat",
        headers={"Authorization": "Bearer " + token},
        json={"node_id": "worker-gpu-1", "agent_version": version, "applied_revision": "", "last_error": last_error},
    ).json()


def _node_row(manager):
    return next(n for n in manager.list_nodes() if n["node_id"] == "worker-gpu-1")


ERR_403 = "Self-update failed: Failed to download agent update (HTTP 403)"


def test_agent_update_is_retried_after_transient_download_failure(client, manager, fake_agent, monkeypatch):
    _fake_github(monkeypatch, [])
    manager.pair_node("https://192.168.2.177:8443", "654321", hub_url="http://192.168.2.39:8000")
    token = fake_agent.pair_calls[0][2]["auth_token"]
    headers = {"Authorization": "Bearer admin-jwt"}
    _hb_err(client, token)

    assert client.post("/api/cluster/agents/update", headers=headers, json={}).status_code == 200
    assert _hb_err(client, token)["agent_update"]["version"] == "0.52.0"
    # GitHub's asset storage intermittently answers 403: the queued update is handed out again
    for _ in range(3):
        body = _hb_err(client, token, last_error=ERR_403)
        assert body["agent_update"]["version"] == "0.52.0"
        assert manager.get_pending_agent_update_versions() == {"worker-gpu-1": "0.52.0"}
    assert _node_row(manager)["last_error"] == ERR_403
    assert _node_row(manager)["last_error_at"]
    # network errors are retried too
    assert "agent_update" in _hb_err(client, token, last_error="Self-update failed: Failed to download agent update (Connection)")
    # once the node runs the target version the queued update is gone
    assert "agent_update" not in _hb_err(client, token, version="0.52.0")
    assert manager.get_pending_agent_update_versions() == {}


def test_agent_update_stops_retrying_permanent_failure(client, manager, fake_agent, monkeypatch):
    _fake_github(monkeypatch, [])
    manager.pair_node("https://192.168.2.177:8443", "654321", hub_url="http://192.168.2.39:8000")
    token = fake_agent.pair_calls[0][2]["auth_token"]
    headers = {"Authorization": "Bearer admin-jwt"}
    _hb_err(client, token)
    assert client.post("/api/cluster/agents/update", headers=headers, json={}).status_code == 200
    assert "agent_update" in _hb_err(client, token)
    body = _hb_err(client, token, last_error="Self-update failed: Failed to download agent update (HTTP 404)")
    assert "agent_update" not in body
    assert manager.get_pending_agent_update_versions() == {}
    assert _node_row(manager)["last_error"].endswith("(HTTP 404)")


def test_requeued_agent_update_clears_previous_self_update_error(client, manager, fake_agent, monkeypatch):
    _fake_github(monkeypatch, [])
    manager.pair_node("https://192.168.2.177:8443", "654321", hub_url="http://192.168.2.39:8000")
    token = fake_agent.pair_calls[0][2]["auth_token"]
    headers = {"Authorization": "Bearer admin-jwt"}
    _hb_err(client, token, last_error=ERR_403)
    row = _node_row(manager)
    assert row["last_error"] == ERR_403 and row["last_error_at"]
    first_at = row["last_error_at"]
    _hb_err(client, token, last_error=ERR_403)
    assert _node_row(manager)["last_error_at"] == first_at

    # queueing clears the old failure right away
    assert client.post("/api/cluster/agents/update", headers=headers, json={}).status_code == 200
    assert _node_row(manager)["last_error"] == ""
    assert _node_row(manager)["last_error_at"] == ""
    # the heartbeat that picks up the new update still reports the old failure: it stays hidden
    body = _hb_err(client, token, last_error=ERR_403)
    assert body["agent_update"]["version"] == "0.52.0"
    assert _node_row(manager)["last_error"] == ""
    # the next heartbeat reports the outcome of the new attempt
    assert "agent_update" in _hb_err(client, token, last_error=ERR_403)
    assert _node_row(manager)["last_error"] == ERR_403
    assert _node_row(manager)["last_error_at"]
    # a later success clears the error
    _hb_err(client, token, version="0.52.0")
    assert _node_row(manager)["last_error"] == ""
    assert _node_row(manager)["last_error_at"] == ""


def test_bootstrap_source_becomes_cluster_default_source(tmp_path, fake_agent, monkeypatch):
    branch = "https://github.com/tanzfisch/Rueckgrat/archive/refs/heads/feature/ai_tools.tar.gz"
    monkeypatch.setenv("RUECKGRAT_DEFAULT_SOURCE_URL", branch)
    monkeypatch.delenv("RUECKGRAT_LOCAL_SOURCE_DIR", raising=False)
    mgr = ClusterManager(ChatDB(str(tmp_path / "branch.db")), agent_client=fake_agent)
    assert mgr.get_settings()["default_source_url"] == branch
    assert mgr.get_settings()["local_source_dir"] == ""

    monkeypatch.setenv("RUECKGRAT_DEFAULT_SOURCE_URL", "")
    monkeypatch.setenv("RUECKGRAT_LOCAL_SOURCE_DIR", "/home/martin/dev/Rueckgrat")
    mgr = ClusterManager(ChatDB(str(tmp_path / "local.db")), agent_client=fake_agent)
    assert mgr.get_settings()["default_source_url"] == StackRenderer.DEFAULT_SOURCE_URL
    assert mgr.get_settings()["local_source_dir"] == "/home/martin/dev/Rueckgrat"

    monkeypatch.delenv("RUECKGRAT_DEFAULT_SOURCE_URL")
    monkeypatch.delenv("RUECKGRAT_LOCAL_SOURCE_DIR")
    mgr = ClusterManager(ChatDB(str(tmp_path / "plain.db")), agent_client=fake_agent)
    assert mgr.get_settings()["default_source_url"] == StackRenderer.DEFAULT_SOURCE_URL
    assert mgr.get_settings()["local_source_dir"] == ""
