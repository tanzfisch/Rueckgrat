"""#327 Tests for Internal Cluster CA, Hub<->Node HTTPS/WSS, and Agent<->Hub HTTPS upgrade."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import socket
import ssl
import subprocess
import threading
import time
from pathlib import Path

import pytest
import requests
import uvicorn
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import JSONResponse

from app.cluster.cluster_ca import ClusterCa
from app.cluster.cluster_manager import ClusterManager
from app.utils.db import ChatDB
from app.utils.infrastructure import Infrastructure, WebSocketClientNode


def _make_db(tmp_path: Path) -> ChatDB:
    return ChatDB(str(tmp_path / "hub.db"))


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _load_node_auth_class():
    node_auth_path = Path(__file__).resolve().parents[2] / "node" / "app" / "utils" / "node_auth.py"
    spec = importlib.util.spec_from_file_location("test_node_auth_mod", node_auth_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.NodeAuth


def _openssl_verify(ca_path: Path, cert_path: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["openssl", "verify", "-CAfile", str(ca_path), str(cert_path)],
        capture_output=True,
        text=True,
        check=False,
    )


def _openssl_cert_text(cert_path: Path) -> str:
    proc = subprocess.run(
        ["openssl", "x509", "-in", str(cert_path), "-noout", "-text"],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout


def test_cluster_ca_creation_persistence_and_san_signing(tmp_path):
    db = _make_db(tmp_path)
    mgr = ClusterManager(db)
    ca = mgr.get_cluster_ca()

    ca_cert_1, ca_key_1, fp_1 = ca.ensure_ca()
    assert "BEGIN CERTIFICATE" in ca_cert_1
    assert "BEGIN EC PRIVATE KEY" in ca_key_1 or "BEGIN PRIVATE KEY" in ca_key_1
    assert len(fp_1) == 64

    # Repeated calls return the persisted CA unchanged
    ca_cert_2, ca_key_2, fp_2 = ca.ensure_ca()
    assert ca_cert_1 == ca_cert_2
    assert ca_key_1 == ca_key_2
    assert fp_1 == fp_2

    sans = ClusterCa.collect_node_sans(ip="192.168.2.50", hostname="worker-gpu", is_hub_node=True)
    cert_pem, key_pem = ca.ensure_node_cert("node-1", sans, common_name="worker-gpu")
    assert "BEGIN CERTIFICATE" in cert_pem
    assert "PRIVATE KEY" in key_pem

    ca_file = tmp_path / "ca.crt"
    leaf_file = tmp_path / "leaf.crt"
    ca_file.write_text(ca_cert_1, encoding="utf-8")
    leaf_file.write_text(cert_pem, encoding="utf-8")

    verify = _openssl_verify(ca_file, leaf_file)
    assert verify.returncode == 0, verify.stderr

    text = _openssl_cert_text(leaf_file)
    for expected in (
        "IP Address:127.0.0.1",
        "IP Address:192.168.2.50",
        "DNS:localhost",
        "DNS:node",
        "DNS:rueckgrat_node",
        "DNS:host.docker.internal",
        "DNS:worker-gpu",
    ):
        assert expected in text


def test_cluster_ca_resigns_node_cert_on_ip_change(tmp_path):
    db = _make_db(tmp_path)
    mgr = ClusterManager(db)
    ca = mgr.get_cluster_ca()

    sans_v1 = ClusterCa.collect_node_sans(ip="192.168.2.50", hostname="worker-1")
    cert_v1, key_v1 = ca.ensure_node_cert("node-ip-test", sans_v1, common_name="worker-1")

    # Same SANs -> reused without re-signing
    cert_same, key_same = ca.ensure_node_cert("node-ip-test", sans_v1, common_name="worker-1")
    assert cert_same == cert_v1
    assert key_same == key_v1

    # Node moves to a new LAN IP -> automatically re-signed with the new IP SAN
    sans_v2 = ClusterCa.collect_node_sans(ip="192.168.2.99", hostname="worker-1")
    cert_v2, key_v2 = ca.ensure_node_cert("node-ip-test", sans_v2, common_name="worker-1")
    assert cert_v2 != cert_v1
    assert key_v2 != key_v1

    ca_file = tmp_path / "ca.crt"
    leaf_file = tmp_path / "leaf_v2.crt"
    ca_file.write_text(ca.get_ca_cert_pem(), encoding="utf-8")
    leaf_file.write_text(cert_v2, encoding="utf-8")
    assert _openssl_verify(ca_file, leaf_file).returncode == 0
    assert "IP Address:192.168.2.99" in _openssl_cert_text(leaf_file)


def test_stack_renderer_and_cluster_manager_emit_tls_certs_and_https_config(tmp_path):
    db = _make_db(tmp_path)
    mgr = ClusterManager(db)
    with db.get_connection() as conn:
        conn.execute(
            "INSERT INTO cluster_nodes (node_id, hostname, agent_url, auth_token, mode, roles_json, desired_revision) "
            """VALUES ('hub-1', 'devbox', 'https://192.168.2.39:8443', 'tok-hub', 'hub', '["hub"]', 'rev-1')"""
        )
        conn.execute(
            "INSERT INTO cluster_nodes (node_id, hostname, agent_url, auth_token, mode, roles_json, desired_revision) "
            """VALUES ('worker-1', 'chatterbox', 'https://192.168.2.177:8443', 'tok-w1', 'worker', '["tts"]', 'rev-1')"""
        )
        conn.commit()
        hub_row = conn.execute("SELECT * FROM cluster_nodes WHERE node_id = 'hub-1'").fetchone()
        worker_row = conn.execute("SELECT * FROM cluster_nodes WHERE node_id = 'worker-1'").fetchone()

    settings = mgr.get_settings()

    hub_stack = mgr._render_stack_for_row(hub_row, settings, include_secrets=True)
    assert "config/cluster-ca.crt" in hub_stack["extra_files"]
    assert "BEGIN CERTIFICATE" in hub_stack["extra_files"]["config/cluster-ca.crt"]
    assert "CLUSTER_CA_CERT=/hub/config/cluster-ca.crt" in hub_stack["env_file"]
    assert "CLUSTER_CA_CERT: ${CLUSTER_CA_CERT:-/hub/config/cluster-ca.crt}" in hub_stack["compose_yml"]
    infra = json.loads(hub_stack["extra_files"]["config/infrastructure.json"])
    worker_hosts = [h for h in infra["hosts"] if "node" in h]
    assert len(worker_hosts) == 1
    assert worker_hosts[0]["node"]["tls"] is True

    worker_stack = mgr._render_stack_for_row(worker_row, settings, include_secrets=True)
    assert "config/node-tls.crt" in worker_stack["extra_files"]
    assert "config/node-tls.key.pem" in worker_stack["extra_files"]
    assert "PRIVATE KEY" in worker_stack["extra_files"]["config/node-tls.key.pem"]
    assert "NODE_TLS_CERT=/node/config/node-tls.crt" in worker_stack["env_file"]
    assert "NODE_TLS_KEY=/node/config/node-tls.key.pem" in worker_stack["env_file"]
    assert "NODE_TLS_CERT: ${NODE_TLS_CERT:-}" in worker_stack["compose_yml"]
    assert "NODE_TLS_KEY: ${NODE_TLS_KEY:-}" in worker_stack["compose_yml"]

    # Preview redacts the node TLS private key
    worker_preview = mgr._render_stack_for_row(worker_row, settings, include_secrets=False)
    assert worker_preview["extra_files"]["config/node-tls.key.pem"] == "# redacted in preview\n"


def test_https_wss_node_with_node_auth_and_ca_verification_and_wrong_ca_rejection(tmp_path, monkeypatch):
    # Create two independent Cluster CAs: ca1 signs the node cert, ca2 is an untrusted CA
    (tmp_path / "ca1").mkdir()
    (tmp_path / "ca2").mkdir()
    ca1 = ClusterManager(_make_db(tmp_path / "ca1")).get_cluster_ca()
    ca2 = ClusterManager(_make_db(tmp_path / "ca2")).get_cluster_ca()

    ca1_cert, _, _ = ca1.ensure_ca()
    ca2_cert, _, _ = ca2.ensure_ca()
    leaf_cert, leaf_key = ca1.ensure_node_cert("node-live", ClusterCa.collect_node_sans(ip="127.0.0.1"))

    ca1_path = tmp_path / "ca1.crt"
    ca2_path = tmp_path / "ca2.crt"
    leaf_cert_path = tmp_path / "node.crt"
    leaf_key_path = tmp_path / "node.key"
    ca1_path.write_text(ca1_cert, encoding="utf-8")
    ca2_path.write_text(ca2_cert, encoding="utf-8")
    leaf_cert_path.write_text(leaf_cert, encoding="utf-8")
    leaf_key_path.write_text(leaf_key, encoding="utf-8")

    token = "super-secret-node-token-327"
    NodeAuth = _load_node_auth_class()
    node_auth = NodeAuth(token=token)

    node_app = FastAPI()

    @node_app.middleware("http")
    async def auth_middleware(request: Request, call_next):
        if not node_auth.allows_http_path(request.url.path):
            if not node_auth.is_authorized(request.headers.get("authorization")):
                return JSONResponse(status_code=401, content={"detail": "Unauthorized"})
        return await call_next(request)

    @node_app.get("/health")
    def health():
        return {"ok": True}

    @node_app.get("/capabilities")
    def capabilities():
        return {"services": {"text_to_speech": True}}

    @node_app.get("/models/registered")
    def models_registered():
        return {"models": [{"name": "demo-model"}]}

    @node_app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        if not node_auth.is_authorized(ws.headers.get("authorization")):
            await ws.close(code=1008)
            return
        await ws.accept()
        raw = await ws.receive_text()
        await ws.send_text(json.dumps({"echo": json.loads(raw)}))
        await ws.close()

    port = _free_port()
    config = uvicorn.Config(
        node_app,
        host="127.0.0.1",
        port=port,
        ssl_certfile=str(leaf_cert_path),
        ssl_keyfile=str(leaf_key_path),
        log_level="error",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    try:
        # Wait for HTTPS server to accept connections
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            try:
                r = requests.get(f"https://127.0.0.1:{port}/health", verify=str(ca1_path), timeout=1.0)
                if r.status_code == 200:
                    break
            except Exception:
                time.sleep(0.05)
        else:
            pytest.fail("Test HTTPS node did not start in time")

        monkeypatch.setenv("NODE_AUTH_TOKEN", token)

        # 1. Trusted CA + valid Bearer token succeeds on HTTPS via WebSocketClientNode & Infrastructure
        ws_node = WebSocketClientNode("127.0.0.1", port, tls=True, ca_cert=str(ca1_path))
        assert ws_node.http_base == f"https://127.0.0.1:{port}"
        assert ws_node.uri == f"wss://127.0.0.1:{port}/ws"
        ws_node.fetch_services()
        assert ws_node.services == {"text_to_speech": True}

        infra = Infrastructure.__new__(Infrastructure)
        infra.nodes = [ws_node]
        infra.node_by_type = {"text_to_speech": ws_node}
        assert infra.get_registered_models() == [{"name": "demo-model"}]

        # 2. Missing/wrong Bearer token is rejected with 401
        r_unauth = requests.get(f"https://127.0.0.1:{port}/capabilities", verify=str(ca1_path), timeout=3.0)
        assert r_unauth.status_code == 401

        # 3. Trusted CA + valid Bearer token succeeds on WSS
        async def _check_wss():
            received = []
            ws_node.register_incomming_message(lambda msg: received.append(msg))
            await ws_node.connect(token=token, timeout=5)
            assert ws_node.is_connected()
            ws_node.send_message(json.dumps({"ping": 1}))
            for _ in range(40):
                if received:
                    break
                await asyncio.sleep(0.05)
            assert received == [{"echo": {"ping": 1}}]
            await ws_node.close()

        asyncio.run(_check_wss())

        # 4. Wrong CA is rejected on BOTH HTTPS and WSS
        with pytest.raises(requests.exceptions.SSLError):
            requests.get(
                f"https://127.0.0.1:{port}/capabilities",
                headers={"Authorization": f"Bearer {token}"},
                verify=str(ca2_path),
                timeout=3.0,
            )

        async def _check_wrong_ca_wss():
            import websockets
            bad_ctx = ssl.create_default_context(cafile=str(ca2_path))
            with pytest.raises(ssl.SSLCertVerificationError):
                await websockets.connect(
                    f"wss://127.0.0.1:{port}/ws",
                    ssl=bad_ctx,
                    additional_headers=[("Authorization", f"Bearer {token}")],
                )

        asyncio.run(_check_wrong_ca_wss())
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)


def test_agent_hub_https_and_smooth_upgrade(tmp_path, monkeypatch):
    monkeypatch.delenv("RUECKGRAT_HUB_URL", raising=False)
    db = _make_db(tmp_path)
    mgr = ClusterManager(db)

    with db.get_connection() as conn:
        conn.execute(
            "INSERT INTO cluster_nodes (node_id, hostname, agent_url, auth_token, mode, roles_json) "
            """VALUES ('hub-1', 'devbox', 'https://192.168.2.39:8443', 'tok-hub', 'hub', '["hub"]')"""
        )
        conn.execute(
            "INSERT INTO cluster_nodes (node_id, hostname, agent_url, auth_token, mode, roles_json) "
            "VALUES ('worker-1', 'chatterbox', 'https://192.168.2.177:8443', 'tok-w1', 'worker', '[]')"
        )
        conn.commit()

    # With Caddy enabled (default), Hub URL is pinned HTTPS on port 443
    assert mgr.resolve_hub_url() == "https://192.168.2.39"
    fp = mgr.resolve_hub_cert_fingerprint()
    assert len(fp) == 64

    # Existing paired worker sending heartbeat gets hub_endpoint to upgrade smoothly
    hb = mgr.record_heartbeat(
        "worker-1",
        "tok-w1",
        {"hostname": "chatterbox", "agent_version": "0.58.0", "applied_revision": ""},
        client_ip="192.168.2.177",
    )
    assert hb is not None and hb["ok"] is True
    assert hb["hub_endpoint"] == {
        "hub_url": "https://192.168.2.39",
        "hub_cert_fingerprint": fp,
    }

    # With Caddy disabled, resolve_hub_url falls back to HTTP on HUB_PORT and omits hub_endpoint
    mgr.update_settings(advanced={"caddy_enabled": "false"})
    assert mgr.resolve_hub_url() == "http://192.168.2.39:14223"
    hb_no_caddy = mgr.record_heartbeat(
        "worker-1",
        "tok-w1",
        {"hostname": "chatterbox", "agent_version": "0.58.0", "applied_revision": ""},
        client_ip="192.168.2.177",
    )
    assert hb_no_caddy is not None
    assert "hub_endpoint" not in hb_no_caddy
