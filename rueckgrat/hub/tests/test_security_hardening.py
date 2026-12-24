"""#331 Security hardening tests: JWT secret generation, rate limiting, constant-time login,
security headers, password-change token invalidation, Node Bearer auth, and llama-server protection."""
from __future__ import annotations

import os
import stat
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from wsgidav.dav_error import DAVError

from app.cluster import ClusterManager, ClusterRouter
from app.cluster.hub_manager_access import HubManagerAccess
from app.cluster.hub_shell import HubShell
from app.cluster.stack_renderer import StackRenderer
from app.utils.db import ChatDB
from app.utils.infrastructure import Infrastructure, WebSocketClientNode
from app.utils.login_rate_limiter import LoginRateLimiter
from app.utils.sandbox_dav import SandboxDav, _Users


# ------------------------------------------------------------------ Finding 1: HUB_SECRET_KEY
def test_load_or_create_secret_key_persists_with_0600_and_never_uses_default(tmp_path, monkeypatch):
    import app.main as hub_main

    monkeypatch.delenv("HUB_SECRET_KEY", raising=False)
    db_file = tmp_path / "chat.db"
    first = hub_main._load_or_create_secret_key(str(db_file))
    assert len(first) == 64
    assert first != "change_this_later"

    key_file = tmp_path / ".secret_key"
    assert key_file.is_file()
    mode = stat.S_IMODE(os.stat(key_file).st_mode)
    assert mode == 0o600

    # Subsequent calls load the same persisted secret
    second = hub_main._load_or_create_secret_key(str(db_file))
    assert second == first

    # Hardcoded default in env is ignored and replaced by persisted secret
    monkeypatch.setenv("HUB_SECRET_KEY", "change_this_later")
    assert hub_main._load_or_create_secret_key(str(db_file)) == first

    # Explicit strong env secret takes precedence
    monkeypatch.setenv("HUB_SECRET_KEY", "a" * 64)
    assert hub_main._load_or_create_secret_key(str(db_file)) == "a" * 64


def test_cluster_manager_persists_secrets_and_renders_into_stack(tmp_path, monkeypatch):
    monkeypatch.delenv("HUB_SECRET_KEY", raising=False)
    monkeypatch.delenv("NODE_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("LLAMA_API_KEY", raising=False)

    db = ChatDB(str(tmp_path / "cluster.db"))
    cm = ClusterManager(db)
    settings = cm.get_settings()
    # Internal secrets must never leak into public settings API
    adv_public = settings.get("advanced") or {}
    assert "hub_secret_key" not in adv_public
    assert "node_auth_token" not in adv_public
    assert "llama_api_key" not in adv_public

    internal = cm._get_internal_advanced(settings, include_secrets=True)
    assert len(internal["hub_secret_key"]) == 64
    assert len(internal["node_auth_token"]) == 64
    assert len(internal["llama_api_key"]) == 64

    # Re-instantiating ClusterManager preserves the generated secrets
    cm2 = ClusterManager(db)
    internal2 = cm2._get_internal_advanced(cm2.get_settings(), include_secrets=True)
    assert internal2["hub_secret_key"] == internal["hub_secret_key"]
    assert internal2["node_auth_token"] == internal["node_auth_token"]
    assert internal2["llama_api_key"] == internal["llama_api_key"]

    # Preview redacts secrets
    redacted = cm._get_internal_advanced(settings, include_secrets=False)
    assert redacted["hub_secret_key"] == "***"
    assert redacted["node_auth_token"] == "***"
    assert redacted["llama_api_key"] == "***"


# ------------------------------------------------------------------ Finding 3: Node & llama-server auth
def test_stack_renderer_hardens_node_and_llama_server():
    renderer = StackRenderer()
    adv = {
        "hub_secret_key": "h" * 64,
        "node_auth_token": "n" * 64,
        "llama_api_key": "l" * 64,
    }

    # Bridge mode (no cameras)
    rendered = renderer.render(
        revision="rev-1",
        roles=["hub", "llama", "instruct_llama"],
        gpu_backend="cpu",
        cluster_name="test",
        source_url="https://example.invalid/src.tar.gz",
        cluster_advanced=adv,
    )
    compose = rendered["compose_yml"]
    env = rendered["env_file"]

    assert f"HUB_SECRET_KEY={'h' * 64}" in env
    assert f"NODE_AUTH_TOKEN={'n' * 64}" in env
    assert f"LLAMA_API_KEY={'l' * 64}" in env
    assert "HUB_SECRET_KEY: ${HUB_SECRET_KEY:-}" in compose
    assert "NODE_AUTH_TOKEN: ${NODE_AUTH_TOKEN:-}" in compose
    assert "LLAMA_API_KEY: ${LLAMA_API_KEY:-}" in compose
    assert "LLAMA_ARG_API_KEY: ${LLAMA_API_KEY:-}" in compose
    assert "127.0.0.1:${LLAMA_SERVER_PORT:-8080}:${LLAMA_SERVER_PORT:-8080}" in compose
    assert "127.0.0.1:${INSTRUCT_SERVER_PORT:-8081}:${INSTRUCT_SERVER_PORT:-8081}" in compose
    assert "LLAMA_SERVER_HOST: llama-server" in compose
    assert "INSTRUCT_SERVER_HOST: instruct-server" in compose

    # Host network mode (with cameras): node reaches loopback-bound llama-server via 127.0.0.1
    rendered_cam = renderer.render(
        revision="rev-2",
        roles=["cameras", "llama", "instruct_llama"],
        gpu_backend="cpu",
        cluster_name="test",
        source_url="https://example.invalid/src.tar.gz",
        cluster_advanced=adv,
    )
    assert "LLAMA_SERVER_HOST: 127.0.0.1" in rendered_cam["compose_yml"]
    assert "INSTRUCT_SERVER_HOST: 127.0.0.1" in rendered_cam["compose_yml"]


def test_infrastructure_sends_node_bearer_token(monkeypatch):
    monkeypatch.setenv("NODE_AUTH_TOKEN", "cluster-node-secret")
    assert Infrastructure._node_headers() == {"Authorization": "Bearer cluster-node-secret"}
    assert Infrastructure._node_headers({"Content-Type": "audio/wav"}) == {
        "Content-Type": "audio/wav",
        "Authorization": "Bearer cluster-node-secret",
    }
    assert WebSocketClientNode._auth_headers() == {"Authorization": "Bearer cluster-node-secret"}

    monkeypatch.delenv("NODE_AUTH_TOKEN", raising=False)
    assert Infrastructure._node_headers() == {}
    assert WebSocketClientNode._auth_headers() == {}


# ------------------------------------------------------------------ Finding 4: Rate limiting
def test_login_rate_limiter_per_user_and_per_ip():
    now = [1000.0]
    limiter = LoginRateLimiter(
        max_user_attempts=3,
        max_ip_attempts=5,
        window_seconds=300.0,
        clock=lambda: now[0],
    )

    assert limiter.check("203.0.113.10", "alice") == 0
    for _ in range(3):
        limiter.record_failure("203.0.113.10", "alice")

    # Alice is now blocked from any IP
    wait = limiter.check("203.0.113.99", "alice")
    assert wait >= 30

    # Advancing clock past backoff unblocks
    now[0] += 31.0
    assert limiter.check("203.0.113.99", "alice") == 0

    # Successful login resets username bucket
    limiter.record_success("203.0.113.10", "alice")
    limiter.record_failure("203.0.113.10", "alice")
    assert limiter.check("203.0.113.10", "alice") == 0

    # Per-IP limit triggers across different usernames
    limiter.record_failure("203.0.113.10", "bob")
    assert limiter.check("203.0.113.10", "charlie") >= 30


def test_webdav_rate_limiting():
    now = [100.0]
    limiter = LoginRateLimiter(max_user_attempts=2, max_ip_attempts=10, clock=lambda: now[0])
    dav = SandboxDav()
    dav.set_rate_limiter(limiter)
    dav._verify = lambda u, p: 1 if (u == "alice" and p == "good") else None
    dc = _Users(None, {"rueckgrat_dav": dav})
    environ = {"HTTP_CF_CONNECTING_IP": "198.51.100.5"}

    assert dc.basic_auth_user("Rueckgrat", "alice", "bad", environ) is False
    assert dc.basic_auth_user("Rueckgrat", "alice", "bad", environ) is False

    with pytest.raises(DAVError) as exc_info:
        dc.basic_auth_user("Rueckgrat", "alice", "good", environ)
    assert exc_info.value.value == 429
    assert any(h[0].lower() == "retry-after" for h in (exc_info.value.add_headers or []))

    # After backoff passes, valid login succeeds and resets user bucket
    now[0] += 35.0
    assert dc.basic_auth_user("Rueckgrat", "alice", "good", environ) is True


# ------------------------------------------------------------------ Findings 4, 5, 6, 7 on Hub app
def test_login_constant_time_rate_limit_and_password_change_invalidation(tmp_path, monkeypatch):
    import app.main as hub_main

    db = ChatDB(str(tmp_path / "hub_sec.db"))
    uid = db.create_user("alice", hub_main.hash_password("old-secret"))
    assert uid is not None

    monkeypatch.setattr(hub_main.app.state, "db", db, raising=False)
    monkeypatch.setattr(hub_main.app.state, "cluster", ClusterManager(db), raising=False)
    hub_main.login_rate_limiter.reset()

    client = TestClient(hub_main.app)

    # Finding 5: unknown username still invokes verify_password against dummy hash and returns 401
    verify_calls = []
    real_verify = hub_main.verify_password

    def spy_verify(password: str, hashed: str) -> bool:
        verify_calls.append(hashed)
        return real_verify(password, hashed)

    monkeypatch.setattr(hub_main, "verify_password", spy_verify)
    res_unknown = client.post(
        "/login",
        json={"user_name": "nonexistent_user", "user_passwd": "whatever"},
        headers={"Cf-Connecting-Ip": "198.51.100.20"},
    )
    assert res_unknown.status_code == 401
    assert hub_main._DUMMY_PASSWORD_HASH in verify_calls

    # Finding 4: repeated bad logins hit 429 with Retry-After
    for _ in range(5):
        r = client.post(
            "/login",
            json={"user_name": "alice", "user_passwd": "wrong"},
            headers={"Cf-Connecting-Ip": "198.51.100.21"},
        )
        assert r.status_code == 401

    r_limited = client.post(
        "/login",
        json={"user_name": "alice", "user_passwd": "old-secret"},
        headers={"Cf-Connecting-Ip": "198.51.100.21"},
    )
    assert r_limited.status_code == 429
    assert int(r_limited.headers["retry-after"]) >= 1

    # Reset limiter, log in cleanly, then change password -> old JWT rejected immediately (Finding 7)
    hub_main.login_rate_limiter.reset()
    login_ok = client.post(
        "/login",
        json={"user_name": "alice", "user_passwd": "old-secret"},
        headers={"Cf-Connecting-Ip": "198.51.100.22"},
    )
    assert login_ok.status_code == 200
    old_token = login_ok.json()["access_token"]

    # Old token works before password change
    assert client.get("/users/me/timezone", headers={"Authorization": f"Bearer {old_token}"}).status_code == 200

    # Change password
    chpw = client.post(
        "/users/me/password",
        json={"current_passwd": "old-secret", "new_passwd": "new-secret"},
        headers={"Authorization": f"Bearer {old_token}"},
    )
    assert chpw.status_code == 200
    new_token = chpw.json()["access_token"]
    assert new_token != old_token

    # Old token is IMMEDIATELY invalidated (401)
    assert client.get("/users/me/timezone", headers={"Authorization": f"Bearer {old_token}"}).status_code == 401
    # New token works
    assert client.get("/users/me/timezone", headers={"Authorization": f"Bearer {new_token}"}).status_code == 200


# ------------------------------------------------------------------ Finding 6: Security headers
def test_hub_management_security_headers(tmp_path):
    db = ChatDB(str(tmp_path / "hdr.db"))
    manager = ClusterManager(db)
    app = FastAPI()

    @app.middleware("http")
    async def _sec(request: Request, call_next):
        resp = await call_next(request)
        if HubManagerAccess.is_hub_manager_path(request.url.path, request.headers.get("accept", "")):
            for k, v in HubShell.SECURITY_HEADERS.items():
                resp.headers.setdefault(k, v)
        return resp

    app.state.db = db
    app.state.cluster = manager
    app.include_router(ClusterRouter(lambda: manager, lambda request: "martin").get_router())
    client = TestClient(app)

    for path in ("/dashboard", "/cluster", "/logs", "/analytics", "/protocols", "/debug"):
        res = client.get(path)
        assert res.status_code == 200, path
        assert res.headers.get("x-content-type-options") == "nosniff"
        assert res.headers.get("x-frame-options") == "DENY"
        assert res.headers.get("referrer-policy") == "no-referrer"
        csp = res.headers.get("content-security-policy", "")
        assert "default-src 'self'" in csp
        assert "frame-ancestors 'none'" in csp

    api_res = client.get("/api/cluster/setup-status")
    assert api_res.status_code == 200
    assert api_res.headers.get("x-content-type-options") == "nosniff"
    assert api_res.headers.get("x-frame-options") == "DENY"
    assert api_res.headers.get("referrer-policy") == "no-referrer"
