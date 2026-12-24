"""#326 Hub Management is LAN-only by default: the allow_internet_hub_manager setting and the internet-request check."""
from __future__ import annotations

import re
import shutil
import subprocess

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

from app.cluster import ClusterManager, ClusterRouter
from app.cluster.hub_manager_access import HubManagerAccess
from app.cluster.users_page import UsersPage
from app.utils.db import ChatDB

ADMIN = {"Authorization": "Bearer admin-jwt"}
HTML = {"Accept": "text/html,application/xhtml+xml"}
DENIED = "Hub Management is restricted to the local network."
PAGES = ("/", "/dashboard", "/cluster", "/logs", "/users", "/analytics", "/protocols", "/debug")
APIS = ("/api/dashboard", "/api/cluster/nodes", "/api/cluster/users", "/api/cluster/setup-status",
        "/api/cluster/analytics", "/api/cluster/settings/export")


@pytest.fixture
def db(tmp_path):
    return ChatDB(str(tmp_path / "hub_access.db"))


@pytest.fixture
def manager(db):
    return ClusterManager(db)


@pytest.fixture
def client(db, manager):
    app = FastAPI()

    def fake_user(request: Request) -> str:
        if request.headers.get("authorization") != "Bearer admin-jwt":
            raise HTTPException(status_code=401, detail="Unauthorized")
        return "martin"

    # no app.state.db: the lightweight admin dependency then only checks the bearer token
    app.state.cluster = manager
    app.include_router(ClusterRouter(lambda: manager, fake_user).get_router())

    # main.py's GET /users: the page for browsers, the apps' JSON user list otherwise
    @app.get("/users")
    def get_users(request: Request):
        if "text/html" in request.headers.get("accept", "").lower():
            HubManagerAccess(app.state.cluster).enforce(request)
            return HTMLResponse(content=UsersPage().render())
        return {"users": db.get_users()}

    @app.post("/login")
    def login():
        return {"ok": True}

    return TestClient(app)


def from_peer(client_app, peer: str) -> TestClient:
    return TestClient(client_app.app, client=(peer, 50000))


def get(client, path, headers=None):
    h = dict(ADMIN)
    if path == "/users":
        h.update(HTML)
    h.update(headers or {})
    return client.get(path, headers=h, follow_redirects=False)


def assert_allowed(response, path):
    assert response.status_code != 403 or response.json().get("detail") != DENIED, (path, response.status_code, response.text[:200])
    # reached the route itself: pages 200/302, APIs may answer e.g. 503 without a user db in this lightweight app
    assert response.status_code < 500 or response.status_code == 503, (path, response.status_code, response.text[:200])
    if path in PAGES:
        assert response.status_code in (200, 302), (path, response.status_code, response.text[:200])


def assert_blocked(response, path):
    assert response.status_code == 403, (path, response.status_code, response.text[:200])
    assert response.json()["detail"] == DENIED


def test_default_is_no_internet_access(manager):
    assert manager.get_settings()["allow_internet_hub_manager"] is False
    assert manager.get_allow_internet_hub_manager() is False
    assert manager.export_settings()["cluster"]["allow_internet_hub_manager"] is False


@pytest.mark.parametrize("peer", ["192.168.2.39", "10.0.0.5", "172.18.0.3", "127.0.0.1", "::1",
                                  "::ffff:192.168.2.39", "testclient"])
def test_lan_peers_are_allowed(client, peer):
    lan = from_peer(client, peer)
    for path in ("/dashboard", "/cluster", "/analytics", "/api/dashboard", "/api/cluster/nodes"):
        assert_allowed(get(lan, path), path)
    for path in PAGES + APIS + ("/hub-logo.png", "/hub-favicon.png"):
        assert_allowed(get(lan, path), path)


def test_lan_forwarded_headers_are_allowed(client):
    lan = from_peer(client, "172.18.0.2")
    headers = {"X-Forwarded-For": "192.168.2.39", "X-Real-IP": "192.168.2.39"}
    for path in PAGES + APIS:
        assert_allowed(get(lan, path, headers), path)


@pytest.mark.parametrize("headers", [
    {"CF-Connecting-IP": "203.0.113.42"},
    {"CF-Ray": "8a1b2c3d4e5f6a7b-AKL"},
    {"CF-Visitor": '{"scheme":"https"}'},
    {"CF-IPCountry": "NZ"},
    # cloudflared on rueckgrat.gateway reaching the hub from a private LAN address
    {"CF-Connecting-IP": "198.51.100.7", "CF-Ray": "8a1b2c3d4e5f6a7b-AKL", "X-Forwarded-For": "192.168.2.177"},
])
def test_cloudflare_requests_are_blocked_by_default(client, headers):
    tunnel = from_peer(client, "192.168.2.177")
    for path in PAGES + APIS + ("/hub-logo.png",):
        assert_blocked(get(tunnel, path, headers), path)


@pytest.mark.parametrize("peer, headers", [
    ("172.18.0.2", {"X-Forwarded-For": "203.0.113.42, 172.18.0.2"}),
    ("172.18.0.2", {"X-Forwarded-For": "192.168.2.5, 8.8.8.8"}),
    ("172.18.0.2", {"X-Real-IP": "203.0.113.42"}),
    ("172.18.0.2", {"X-Forwarded-For": "[2001:4860:4860::8888]:443"}),
    ("203.0.113.42", {}),
    ("2001:4860:4860::8888", {}),
    ("::ffff:203.0.113.42", {}),
])
def test_public_addresses_are_blocked_by_default(client, peer, headers):
    remote = from_peer(client, peer)
    for path in PAGES + APIS:
        assert_blocked(get(remote, path, headers), path)


def test_blocked_pages_still_need_no_sign_in_to_be_refused(client):
    tunnel = from_peer(client, "192.168.2.177")
    res = tunnel.get("/api/dashboard", headers={"CF-Ray": "abc"})
    assert_blocked(res, "/api/dashboard")


def test_turning_the_setting_on_and_off_again(client, manager):
    tunnel = from_peer(client, "192.168.2.177")
    cf = {"CF-Connecting-IP": "203.0.113.42", "CF-Ray": "8a1b2c3d4e5f6a7b-AKL"}
    public = {"X-Forwarded-For": "203.0.113.42, 172.18.0.2"}
    for path in PAGES + APIS:
        assert_blocked(get(tunnel, path, cf), path)

    res = client.put("/api/cluster/settings", headers=ADMIN, json={"allow_internet_hub_manager": True, "defer_deploy": True})
    assert res.status_code == 200
    assert res.json()["allow_internet_hub_manager"] is True
    assert manager.export_settings()["cluster"]["allow_internet_hub_manager"] is True
    for path in PAGES + APIS:
        assert_allowed(get(tunnel, path, cf), path)
        assert_allowed(get(tunnel, path, public), path)
    # the admin check still applies
    assert tunnel.get("/api/dashboard", headers=cf).status_code == 401

    res = client.put("/api/cluster/settings", headers=ADMIN, json={"allow_internet_hub_manager": False, "defer_deploy": True})
    assert res.status_code == 200
    assert res.json()["allow_internet_hub_manager"] is False
    for path in PAGES + APIS:
        assert_blocked(get(tunnel, path, cf), path)


def test_setting_survives_export_and_import(manager, db):
    manager.update_settings(allow_internet_hub_manager=True)
    document = manager.export_settings()
    manager.update_settings(allow_internet_hub_manager=False)
    manager.import_settings(document)
    assert manager.get_allow_internet_hub_manager() is True
    # older exports without the key leave the setting as it is
    del document["cluster"]["allow_internet_hub_manager"]
    manager.import_settings(document)
    assert manager.get_allow_internet_hub_manager() is True


def test_toggling_does_not_mark_nodes_for_deploy(manager, db):
    with db.get_connection() as conn:
        conn.execute(
            "INSERT INTO cluster_nodes (node_id, hostname, agent_url, cert_fingerprint, auth_token, mode, roles_json) "
            "VALUES ('hub-1', 'hub-box', 'https://192.168.2.39:8443', ?, 'tok', 'hub', '[\"hub\"]')", ("11" * 32,))
        conn.commit()
    before = manager.list_nodes()
    manager.update_settings(allow_internet_hub_manager=True, defer_deploy=True)
    after = manager.list_nodes()
    assert [n["desired_revision"] for n in before] == [n["desired_revision"] for n in after]
    assert [n.get("pending_deploy") for n in before] == [n.get("pending_deploy") for n in after]


def test_user_app_traffic_and_agent_calls_are_not_blocked(client):
    tunnel = from_peer(client, "192.168.2.177")
    cf = {"CF-Connecting-IP": "203.0.113.42", "CF-Ray": "8a1b2c3d4e5f6a7b-AKL"}
    assert tunnel.post("/login", headers=cf).status_code == 200
    # the apps' JSON user list on /users (no Accept: text/html)
    assert tunnel.get("/users", headers=cf).status_code == 200
    # agent heartbeat: reaches its own bearer check instead of the Hub Management block
    res = tunnel.post("/api/cluster/heartbeat", headers=cf, json={"node_id": "w-1"})
    assert res.status_code == 401
    res = tunnel.get("/api/cluster/local-source/unknown-token", headers=cf)
    assert res.status_code == 404
    # LAN agents
    lan = from_peer(client, "192.168.2.158")
    assert lan.post("/api/cluster/heartbeat", json={"node_id": "w-1"}).status_code == 401


def test_internet_detection_addresses():
    class Req:
        def __init__(self, headers, host):
            from starlette.datastructures import Headers
            self.headers = Headers(headers=headers)
            self.client = None if host is None else type("C", (), {"host": host})()

    local = ["192.168.2.39", "10.0.0.5", "172.18.0.3", "127.0.0.1", "::1", "::ffff:192.168.2.39", "testclient",
             "localhost", "fe80::1", "fd12::1", "[::1]:5000", "192.168.2.39:51234"]
    for host in local:
        assert not HubManagerAccess.is_internet_request(Req({}, host)), host
    for host in ["8.8.8.8", "203.0.113.42", "2001:4860:4860::8888", "::ffff:8.8.8.8"]:
        assert HubManagerAccess.is_internet_request(Req({}, host)), host
    assert not HubManagerAccess.is_internet_request(Req({}, None))


def test_cluster_page_has_autosaving_internet_toggle(client, tmp_path):
    html = client.get("/cluster").text
    assert 'id="advAllowInternetHubManager" type="checkbox"' in html
    assert "Allow Hub Management from the internet" in html
    assert "Off by default (LAN only). Turn on only if you intentionally want to reach Hub Management through your tunnel or public hostname." in html
    assert 'advAllowInternetHubManager").addEventListener("change"' in html
    scripts = re.findall(r"<script>(.*?)<\/script>", html, re.S)
    assert scripts
    gjs = shutil.which("gjs")
    if gjs:
        for i, script in enumerate(scripts):
            path = tmp_path / f"cluster_{i}.js"
            path.write_text(script)
            check = subprocess.run(
                [gjs, "-c", "new Function(new TextDecoder().decode(imports.gi.GLib.file_get_contents('"
                     + str(path) + "')[1]));"],
                capture_output=True, text=True, timeout=20,
            )
            assert check.returncode == 0 and "SyntaxError" not in check.stderr, check.stderr


def test_cluster_advanced_cleanup(client, manager):
    """#330: no Source SHA-256 field, generic local source placeholder, split Advanced sections, tidy Hub & Access."""
    html = client.get("/cluster").text
    assert "Source SHA-256 (optional)" not in html
    assert 'id="setSourceSha"' not in html
    assert "setSourceSha" not in html
    assert "/home/martin" not in html
    assert 'id="setLocalSourceDir" placeholder="/path/to/Rueckgrat"' in html

    assert "Sandbox, Jobs, Indexing &amp; Cameras" not in html
    for title in ("Hub &amp; Access", "HTTPS / Caddy", "Maintenance &amp; Tasks", "File Sharing", "Jobs", "Sandbox", "Project Indexing", "Cameras"):
        assert f"<summary>{title}</summary>" in html, title
    assert "Max indexed file size (KB)" in html
    assert "Index max KB" not in html

    # the internet-access switch sits on its own row below the Hub & Access inputs
    assert 'class="adv-grid adv-grid-access"' in html
    assert html.index('id="advHfToken"') < html.index('<div class="adv-check">') < html.index('id="advAllowInternetHubManager"')
    assert "Hub Management access" not in html

    # a stored token shows as asterisks; the input itself stays empty so a blank save keeps the token
    assert "Token set (leave blank to keep)" not in html
    assert html.count('"****************"') == 2

    # old saved settings / API clients may still send default_source_sha256; it stays accepted
    manager.update_settings(default_source_sha256="a" * 64, bump_affected=False)
    assert manager.get_settings()["default_source_sha256"] == "a" * 64
    manager.update_settings(default_source_url="https://example.com/src.tar.gz", bump_affected=False)
    assert manager.get_settings()["default_source_sha256"] == "a" * 64
