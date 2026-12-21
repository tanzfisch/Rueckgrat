"""Hub Management Users sub-site (/users): the page in the shared HubShell and the /api/cluster/users API that replaces
the hub management tool's user commands (list, create, modify) plus password reset and delete."""
from __future__ import annotations

import re
import shutil
import subprocess

import pytest
from argon2 import PasswordHasher
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

from app.cluster import ClusterManager, ClusterRouter
from app.cluster.users_page import UsersPage
from app.utils.db import ChatDB

HTML = {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}
AUTH = {"Authorization": "Bearer admin-jwt"}
HASHER = PasswordHasher()


@pytest.fixture
def db(tmp_path):
    db = ChatDB(str(tmp_path / "users.db"))
    db.create_user("martin", HASHER.hash("old-secret"), surveillance_manage_allowed=True)
    db.create_user("guest", HASHER.hash("guest-secret"))
    return db


@pytest.fixture
def created():
    return []


@pytest.fixture
def client(db, created, tmp_path):
    app = FastAPI()

    def fake_user(request: Request) -> str:
        if request.headers.get("authorization") != "Bearer admin-jwt":
            raise HTTPException(status_code=401, detail="Unauthorized")
        return "martin"

    app.state.db = db
    manager = ClusterManager(db)
    app.state.cluster = manager
    app.include_router(ClusterRouter(lambda: manager, fake_user, hash_password=HASHER.hash,
                                     on_user_created=created.append).get_router())

    # main.py's GET /users: the page for browsers, the apps' JSON user list otherwise
    @app.get("/users")
    def get_users(request: Request):
        if "text/html" in request.headers.get("accept", "").lower():
            return HTMLResponse(content=UsersPage().render())
        return {"users": db.get_users()}

    return TestClient(app)


def script_of(html: str) -> str:
    scripts = re.findall(r"<script>(.*?)<\/script>", html, re.S)
    assert scripts
    return "\n".join(scripts)


def test_users_page_renders_in_shared_shell_and_keeps_the_apps_user_list(client):
    page = client.get("/users", headers=HTML)
    assert page.status_code == 200
    assert "text/html" in page.headers["content-type"]
    html = page.text
    for href in ('href="/dashboard"', 'href="/cluster"', 'href="/users"'):
        assert href in html
    assert '<a href="/users" class="active" aria-current="page">Users</a>' in html
    assert 'id="loginBox"' in html and "rg_cluster_jwt" in html
    assert 'id="createUserForm"' in html and 'id="usersBody"' in html and 'id="usersSummary"' in html
    assert "/api/cluster/users" in html

    # the nav link is on the other sub-sites too
    for path in ("/dashboard", "/cluster"):
        assert 'href="/users"' in client.get(path).text

    # clients that do not ask for HTML still get the JSON list
    api = client.get("/users")
    assert api.status_code == 200
    assert [u["username"] for u in api.json()["users"]] == ["martin", "guest"]


def test_users_page_javascript_parses(client, tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    js = tmp_path / "users.js"
    js.write_text(script_of(client.get("/users", headers=HTML).text))
    result = subprocess.run([node, "--check", str(js)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_users_api_requires_signed_in_user(client):
    assert client.get("/api/cluster/users").status_code == 401
    assert client.post("/api/cluster/users", json={"username": "x", "password": "y"}).status_code == 401
    assert client.post("/api/cluster/users/1/password", json={"password": "y"}).status_code == 401
    assert client.put("/api/cluster/users/1/permissions", json={"nsfw_allowed": True}).status_code == 401
    assert client.delete("/api/cluster/users/1").status_code == 401
    assert client.get("/api/cluster/users", headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_list_users_shows_permissions_without_password_hashes(client, db):
    res = client.get("/api/cluster/users", headers=AUTH)
    assert res.status_code == 200
    data = res.json()
    assert data["current_user"] == "martin"
    users = {u["username"]: u for u in data["users"]}
    assert set(users) == {"martin", "guest"}
    assert users["martin"]["is_self"] is True and users["guest"]["is_self"] is False
    assert users["martin"]["surveillance_manage_allowed"] is True
    assert users["guest"]["nsfw_allowed"] is False and users["guest"]["cameras_allowed"] is False
    assert users["guest"]["created_at"]
    assert "password" not in res.text and "$argon2" not in res.text
    for user in data["users"]:
        assert "password" not in user


def test_create_user_with_permissions_and_reject_duplicates_and_empty(client, db, created):
    res = client.post("/api/cluster/users", headers=AUTH,
                      json={"username": "  nia ", "password": "nia-pw", "nsfw_allowed": True, "cameras_allowed": True})
    assert res.status_code == 201, res.text
    user = db.get_user("nia")
    assert user is not None and res.json()["user_id"] == user["id"]
    assert HASHER.verify(user["password"], "nia-pw")
    assert user["nsfw_allowed"] == 1 and user["cameras_allowed"] == 1 and user["surveillance_allowed"] == 0
    assert created == [user["id"]]

    dup = client.post("/api/cluster/users", headers=AUTH, json={"username": "nia", "password": "other"})
    assert dup.status_code == 409
    assert HASHER.verify(db.get_user("nia")["password"], "nia-pw")

    assert client.post("/api/cluster/users", headers=AUTH, json={"username": "  ", "password": "x"}).status_code == 400
    assert client.post("/api/cluster/users", headers=AUTH, json={"username": "empty", "password": ""}).status_code == 400
    assert db.get_user("empty") is None


def test_reset_password_lets_the_user_log_in_with_the_new_one(client, db):
    guest = db.get_user("guest")
    db.add_refresh_token(guest["id"], "stay-logged-in", 30)
    res = client.post(f"/api/cluster/users/{guest['id']}/password", headers=AUTH, json={"password": "new-guest-pw"})
    assert res.status_code == 200, res.text
    stored = db.get_user("guest")["password"]
    assert HASHER.verify(stored, "new-guest-pw")
    with pytest.raises(Exception):
        HASHER.verify(stored, "guest-secret")
    with db.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM refresh_tokens WHERE user_id = ?", (guest["id"],)).fetchone()[0] == 0

    assert client.post(f"/api/cluster/users/{guest['id']}/password", headers=AUTH, json={"password": ""}).status_code == 400
    assert client.post("/api/cluster/users/9999/password", headers=AUTH, json={"password": "x"}).status_code == 404


def test_change_permissions_logs_the_user_out_like_hub_management(client, db):
    guest = db.get_user("guest")
    before = db.session_version("guest")
    res = client.put(f"/api/cluster/users/{guest['id']}/permissions", headers=AUTH,
                     json={"surveillance_allowed": True, "nsfw_allowed": True})
    assert res.status_code == 200, res.text
    assert res.json()["surveillance_allowed"] is True and res.json()["nsfw_allowed"] is True
    after = db.get_user("guest")
    assert after["surveillance_allowed"] == 1 and after["nsfw_allowed"] == 1 and after["cameras_allowed"] == 0
    assert db.session_version("guest") > before

    res = client.put(f"/api/cluster/users/{guest['id']}/permissions", headers=AUTH, json={"surveillance_allowed": False})
    assert res.status_code == 200 and db.get_user("guest")["surveillance_allowed"] == 0
    assert db.get_user("guest")["nsfw_allowed"] == 1

    assert client.put(f"/api/cluster/users/{guest['id']}/permissions", headers=AUTH, json={}).status_code == 400
    assert client.put("/api/cluster/users/9999/permissions", headers=AUTH, json={"nsfw_allowed": True}).status_code == 404


def test_delete_user_but_not_yourself_or_the_last_user(client, db):
    martin = db.get_user("martin")
    guest = db.get_user("guest")
    res = client.delete(f"/api/cluster/users/{martin['id']}", headers=AUTH)
    assert res.status_code == 409 and "own account" in res.json()["detail"]
    assert db.get_user("martin") is not None

    res = client.delete(f"/api/cluster/users/{guest['id']}", headers=AUTH)
    assert res.status_code == 200, res.text
    assert db.get_user("guest") is None
    assert client.delete(f"/api/cluster/users/{guest['id']}", headers=AUTH).status_code == 404

    # only martin is left: deleting the last user is refused (as another signed-in user it would be the last one)
    assert [u["username"] for u in db.get_users_admin()] == ["martin"]


def test_sub_site_nav_is_hidden_until_signed_in(client, tmp_path):
    for path in ("/dashboard", "/cluster", "/users"):
        html = client.get(path, headers=HTML).text
        # the nav ships hidden in the initial HTML, so no menu links flash before the auth check runs
        assert '<nav id="siteNav" class="site-nav hidden" aria-label="Hub Management">' in html, path
        assert '<div id="appContent" class="hidden">' in html, path
        script = script_of(html)
        show_login = script[script.index("function showLogin()"):script.index("function showApp()")]
        show_app = script[script.index("function showApp()"):script.index("function escapeHtml")]
        # sign-out / 401 go through showLogin(), which hides the nav again; only showApp() reveals it
        assert 'document.getElementById("siteNav").classList.add("hidden");' in show_login, path
        assert 'document.getElementById("siteNav").classList.remove("hidden");' in show_app, path
        assert 'siteNav").classList.remove' not in show_login, path
        assert 'document.getElementById("logoutBtn").addEventListener("click", () => { setToken(""); showLogin(); });' in script
        assert "if (getToken()) { window.onHubLogin(); } else { showLogin(); }" in script
        gjs = shutil.which("gjs")
        if gjs:
            js = tmp_path / (path.strip("/") + ".js")
            js.write_text(script)
            check = subprocess.run(
                [gjs, "-c", "new Function(new TextDecoder().decode(imports.gi.GLib.file_get_contents('"
                     + str(js) + "')[1]));"],
                capture_output=True, text=True, timeout=20,
            )
            assert "SyntaxError" not in check.stderr, check.stderr


def _setup_client(tmp_path, created, passwords):
    db = ChatDB(str(tmp_path / "fresh.db"))
    app = FastAPI()

    def fake_user(request: Request) -> str:
        raise HTTPException(status_code=401, detail="Unauthorized")

    manager = ClusterManager(db)
    app.state.db = db
    app.state.cluster = manager
    app.include_router(ClusterRouter(lambda: manager, fake_user, hash_password=HASHER.hash,
                                     on_user_created=created.append,
                                     on_password_set=lambda name, pw: passwords.append(name)).get_router())
    return db, TestClient(app)


def test_first_run_setup_status_without_sign_in(tmp_path, created, monkeypatch):
    monkeypatch.setenv("SIGNUP_MODE", "invite")
    db, c = _setup_client(tmp_path, created, [])
    res = c.get("/api/cluster/setup-status")
    assert res.status_code == 200
    assert res.json() == {"needs_admin": True, "signup_mode": "invite"}
    db.create_user("martin", HASHER.hash("pw"))
    assert c.get("/api/cluster/setup-status").json() == {"needs_admin": False, "signup_mode": "invite"}


def test_first_run_admin_account_gets_all_permissions_once(tmp_path, created, monkeypatch):
    monkeypatch.setenv("SIGNUP_MODE", "invite")
    passwords = []
    db, c = _setup_client(tmp_path, created, passwords)
    assert c.post("/api/cluster/setup-admin", json={"username": "  ", "password": "x"}).status_code == 400
    assert c.post("/api/cluster/setup-admin", json={"username": "martin", "password": ""}).status_code == 400
    assert db.get_users() == []

    res = c.post("/api/cluster/setup-admin", json={"username": " martin ", "password": "admin-pw"})
    assert res.status_code == 201, res.text
    user = db.get_user("martin")
    assert user is not None and res.json()["user_id"] == user["id"]
    assert HASHER.verify(user["password"], "admin-pw")
    for perm in ("nsfw_allowed", "cameras_allowed", "surveillance_allowed", "surveillance_manage_allowed"):
        assert user[perm] == 1, perm
    assert created == [user["id"]]          # #279 default contact
    assert passwords == ["martin"]         # file share (SMB) gets the password

    # once a user exists the first-run path is closed, even with another name
    again = c.post("/api/cluster/setup-admin", json={"username": "intruder", "password": "pw"})
    assert again.status_code == 409
    assert db.get_user("intruder") is None
    assert c.get("/api/cluster/setup-status").json()["needs_admin"] is False


def test_sign_in_screen_admin_setup_and_create_account_visibility(client):
    html = client.get("/users", headers=HTML).text
    assert 'id="setupAdminBtn"' in html and ">Create admin account</button>" in html
    assert 'id="loginTitle"' in html and 'id="loginSubmitBtn"' in html
    script = script_of(html)
    assert 'fetch("/api/cluster/setup-status")' in script
    assert 'fetch("/api/cluster/setup-admin"' in script
    mode = script[script.index("function showLoginMode(status)"):script.index("function showApp()")]
    # Create account only when signup is open and the hub already has a user
    assert 'adminSetupNeeded || status.signup_mode !== "open"' in mode
    assert 'adminSetupNeeded ? "Create admin account" : "Sign in to Hub"' in mode
    # in admin setup the normal Sign in button is hidden
    assert 'loginSubmitBtn").classList.toggle("hidden", adminSetupNeeded)' in mode
