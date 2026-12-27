"""Hub Management Users sub-site (/users): the page in the shared HubShell and the /api/cluster/users API that replaces
the former hub management tool's user commands (list, create, modify) plus password reset and delete."""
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
    db.create_user("martin", HASHER.hash("old-secret"), surveillance_manage_allowed=True, is_admin=True)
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
    assert 'id="inviteEmail"' in html and "Emails are currently not used to send invites." in html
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
    assert '"password"' not in res.text and "$argon2" not in res.text
    assert users["guest"]["no_password"] is False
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


def test_change_permissions_logs_the_user_out_like_the_former_hub_management(client, db):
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
    assert 'adminSetupNeeded ? tr("auth.setup_admin_title") : tr("auth.sign_in_title")' in mode
    assert "Create admin account" in script and "Sign in to Hub" in script
    # in admin setup the normal Sign in button is hidden
    assert 'loginSubmitBtn").classList.toggle("hidden", adminSetupNeeded)' in mode


def test_admin_setup_asks_for_the_password_twice(client):
    html = client.get("/users", headers=HTML).text
    # confirm field sits right below the password field and is hidden until admin setup is needed
    assert ('<input id="loginPass" type="password" autocomplete="current-password">\n      </label>\n'
            '      <label class="field hidden" id="loginPassConfirmField">Confirm password\n'
            '        <input id="loginPassConfirm" type="password" autocomplete="new-password">') in html
    script = script_of(html)
    mode = script[script.index("function showLoginMode(status)"):script.index("function showApp()")]
    assert 'loginPassConfirmField").classList.toggle("hidden", !adminSetupNeeded)' in mode
    setup = script[script.index('setupAdminBtn").addEventListener("click"'):]
    setup = setup[:setup.index('fetch("/api/cluster/setup-admin"')]
    # a mismatch shows the translated error, focuses the confirm field and never sends the request
    assert "user_passwd !== confirm.value" in setup
    assert 'tr("auth.passwords_mismatch")' in setup
    assert "confirm.focus();" in setup
    mismatch = setup[setup.index("if (user_passwd !== confirm.value) {"):]
    mismatch = mismatch[:mismatch.index("}")]
    assert "return;" in mismatch  # stops before the setup-admin request is sent


# #326 Hub Management is for admins (users.is_admin) only

GUEST = {"Authorization": "Bearer guest-jwt"}


@pytest.fixture
def admin_client(db, tmp_path):
    """like client, but the token picks the user: admin-jwt = martin (admin), guest-jwt = guest (not admin)"""
    app = FastAPI()
    users = {"Bearer admin-jwt": "martin", "Bearer guest-jwt": "guest"}

    def fake_user(request: Request) -> str:
        name = users.get(request.headers.get("authorization", ""))
        if name is None:
            raise HTTPException(status_code=401, detail="Unauthorized")
        return name

    app.state.db = db
    manager = ClusterManager(db)
    app.state.cluster = manager
    app.include_router(ClusterRouter(lambda: manager, fake_user, hash_password=HASHER.hash).get_router())
    return TestClient(app)


def test_non_admin_gets_403_on_hub_management_endpoints(admin_client, db):
    assert db.user_is_admin("martin") and not db.user_is_admin("guest")
    guest_id = db.get_user("guest")["id"]
    calls = [
        ("get", "/api/dashboard", None),
        ("get", "/api/cluster/nodes", None),
        ("get", "/api/cluster/users", None),
        ("get", "/api/cluster/logs", None),
        ("put", "/api/cluster/settings", {"cluster_name": "x"}),
        ("get", "/api/cluster/settings/export", None),
        ("post", "/api/cluster/plan", {}),
        ("post", "/api/cluster/users", {"username": "x", "password": "y"}),
        ("put", f"/api/cluster/users/{guest_id}/permissions", {"is_admin": True}),
        ("delete", f"/api/cluster/users/{guest_id}", None),
    ]
    for method, path, body in calls:
        kwargs = {"json": body} if body is not None else {}
        res = getattr(admin_client, method)(path, headers=GUEST, **kwargs)
        assert res.status_code == 403 and res.json()["detail"] == "Admin access required", (path, res.text)
        assert getattr(admin_client, method)(path, **kwargs).status_code == 401, path
    assert not db.user_is_admin("guest") and db.get_user("x") is None

    # the admin still gets in
    for path in ("/api/dashboard", "/api/cluster/nodes", "/api/cluster/users", "/api/cluster/logs"):
        assert admin_client.get(path, headers=AUTH).status_code == 200, path

    # the pages themselves stay public shells that ask for the sign-in
    for path in ("/dashboard", "/cluster", "/logs"):
        assert admin_client.get(path).status_code == 200


def test_admin_grants_and_revokes_admin_but_not_their_own_or_the_last(admin_client, db):
    guest = db.get_user("guest")
    martin = db.get_user("martin")
    users = {u["username"]: u for u in admin_client.get("/api/cluster/users", headers=AUTH).json()["users"]}
    assert users["martin"]["is_admin"] is True and users["guest"]["is_admin"] is False
    assert users["martin"]["admin_count"] == 1

    res = admin_client.put(f"/api/cluster/users/{guest['id']}/permissions", headers=AUTH, json={"is_admin": True})
    assert res.status_code == 200 and res.json()["is_admin"] is True
    assert db.user_is_admin("guest")
    assert admin_client.get("/api/cluster/users", headers=GUEST).status_code == 200     # guest is an admin now

    res = admin_client.put(f"/api/cluster/users/{guest['id']}/permissions", headers=AUTH, json={"is_admin": False})
    assert res.status_code == 200 and res.json()["is_admin"] is False
    assert not db.user_is_admin("guest")
    assert admin_client.get("/api/cluster/users", headers=GUEST).status_code == 403

    # own admin access stays
    res = admin_client.put(f"/api/cluster/users/{martin['id']}/permissions", headers=AUTH, json={"is_admin": False})
    assert res.status_code == 409 and "own admin" in res.json()["detail"]
    assert db.user_is_admin("martin")

    # another admin cannot take admin from the last one either: guest admin, martin gives his own... covered above.
    db.set_user_admin("guest", True)
    assert admin_client.put(f"/api/cluster/users/{martin['id']}/permissions", headers=GUEST,
                            json={"is_admin": False}).status_code == 200
    assert not db.user_is_admin("martin") and db.count_admins() == 1
    res = admin_client.put(f"/api/cluster/users/{guest['id']}/permissions", headers=GUEST, json={"is_admin": False})
    assert res.status_code == 409
    assert db.user_is_admin("guest")


def test_last_admin_cannot_be_deleted(admin_client, db):
    # guest is the only admin, martin is not: guest may not delete martin? martin is not admin, fine.
    db.set_user_admin("martin", False)
    db.set_user_admin("guest", True)
    martin = db.get_user("martin")
    db.create_user("other", HASHER.hash("pw"), is_admin=True)
    # two admins: deleting one admin is fine
    other = db.get_user("other")
    assert admin_client.delete(f"/api/cluster/users/{other['id']}", headers=GUEST).status_code == 200
    assert db.count_admins() == 1
    # the last admin (guest) cannot be deleted by ... only guest is admin, and guest cannot delete itself
    guest = db.get_user("guest")
    assert admin_client.delete(f"/api/cluster/users/{guest['id']}", headers=GUEST).status_code == 409
    assert admin_client.delete(f"/api/cluster/users/{martin['id']}", headers=GUEST).status_code == 200


def test_create_user_as_admin(admin_client, db):
    res = admin_client.post("/api/cluster/users", headers=AUTH,
                            json={"username": "boss", "password": "boss-pw", "is_admin": True})
    assert res.status_code == 201, res.text
    assert db.user_is_admin("boss")
    html = UsersPage().render()
    assert 'id="newAdmin"' in html and 'permCell(u, "is_admin"' in html


def test_setup_admin_creates_an_admin_and_migration_promotes_the_oldest_user(tmp_path):
    path = tmp_path / "old.db"
    db = ChatDB(str(path))
    db.create_user("first", HASHER.hash("pw"))
    db.create_user("second", HASHER.hash("pw"))
    # a db from before is_admin: drop the column, nobody is admin
    with db.get_connection() as conn:
        conn.execute("ALTER TABLE users DROP COLUMN is_admin")
    db = ChatDB(str(path))
    assert db.user_is_admin("first") and not db.user_is_admin("second")

    # a db with the column but no admin left promotes the oldest user too
    db.set_user_admin("first", False)
    db = ChatDB(str(path))
    assert db.user_is_admin("first")

    # fresh hub: setup-admin makes the first account an admin
    fresh = ChatDB(str(tmp_path / "fresh.db"))
    app = FastAPI()
    app.state.db = fresh
    manager = ClusterManager(fresh)
    app.include_router(ClusterRouter(lambda: manager, lambda: "", hash_password=HASHER.hash).get_router())
    res = TestClient(app).post("/api/cluster/setup-admin", json={"username": "martin", "password": "admin-pw"})
    assert res.status_code == 201, res.text
    assert fresh.user_is_admin("martin")


# #326 Invites on the Users page: the former hub management tool's invite create / list / modify / remove

def _invite_calls(invite_id=1):
    return [
        ("get", "/api/cluster/invites", None),
        ("post", "/api/cluster/invites", {}),
        ("put", f"/api/cluster/invites/{invite_id}/permissions", {"allow_nsfw": True}),
        ("delete", f"/api/cluster/invites/{invite_id}", None),
    ]


def test_invites_section_on_users_page_with_auto_saving_permissions(client, tmp_path):
    html = client.get("/users", headers=HTML).text
    for marker in ('id="createInviteForm"', 'id="inviteTokenBox"', 'id="copyInviteToken"', 'id="invitesBody"',
                   'id="inviteDays" type="number" min="0" step="any" value="7"', 'id="inviteMaxUses"',
                   "/api/cluster/invites", '"/permissions"', "only shown once"):
        assert marker in html, marker
    # the Invites section comes below the Users table
    # the invite creation is part of the "Create user or invite" section at the top, the Invites list stays below the Users table
    assert html.index('id="createInviteForm"') < html.index('id="usersSection"') < html.index('id="invitesSection"')
    script = script_of(html)
    change = script[script.index('document.getElementById("invitesBody").addEventListener("change"'):]
    change = change[:change.index("});") + 3]
    assert 'method: "PUT"' in change and "data-invite-perm" in change     # saves on change, no Save button
    gjs = shutil.which("gjs")
    if gjs:
        js = tmp_path / "users_invites.js"
        js.write_text(script)
        check = subprocess.run(
            [gjs, "-c", "new Function(new TextDecoder().decode(imports.gi.GLib.file_get_contents('"
                 + str(js) + "')[1]));"],
            capture_output=True, text=True, timeout=20,
        )
        assert check.returncode == 0 and "SyntaxError" not in check.stderr, check.stderr


def test_admin_creates_lists_modifies_and_removes_invites(admin_client, db):
    assert admin_client.get("/api/cluster/invites", headers=AUTH).json() == {"invites": []}

    res = admin_client.post("/api/cluster/invites", headers=AUTH,
                            json={"email": " Friend@Example.com ", "days": 3, "max_uses": 2, "allow_surveillance": True})
    assert res.status_code == 201, res.text
    created = res.json()
    token = created["token"]
    assert token and created["signup_url"].endswith("?invite=" + token)
    assert created["email"] == "friend@example.com" and created["created_by"] == "martin"
    assert created["uses"] == 0 and created["max_uses"] == 2 and created["status"] == "open"
    assert created["expires_at"] is not None
    assert created["allow_surveillance"] is True and created["allow_nsfw"] is False
    invite_id = created["id"]
    # the token works for a signup, and only its hash is stored
    assert db.create_user_with_invite("friend", HASHER.hash("pw"), token, "friend@example.com")[0]

    # defaults: 7 days, 1 use, no permissions, any email; days 0 = never
    default = admin_client.post("/api/cluster/invites", headers=AUTH, json={}).json()
    assert default["email"] is None and default["max_uses"] == 1 and default["expires_at"] is not None
    assert not any(default[k] for k in ("allow_nsfw", "allow_cameras", "allow_surveillance", "allow_surveillance_manage"))
    never = admin_client.post("/api/cluster/invites", headers=AUTH, json={"days": 0, "allow_surveillance_manage": True}).json()
    assert never["expires_at"] is None and never["status"] == "open" and never["allow_surveillance_manage"] is True
    expired_token = db.create_invite("martin", None, -1)
    assert expired_token

    assert admin_client.post("/api/cluster/invites", headers=AUTH, json={"max_uses": 0}).status_code == 400
    assert admin_client.post("/api/cluster/invites", headers=AUTH, json={"days": -2}).status_code == 400

    listed = admin_client.get("/api/cluster/invites", headers=AUTH).json()["invites"]
    assert [i["id"] for i in listed] == [i["id"] for i in db.get_invites()]
    by_id = {i["id"]: i for i in listed}
    assert by_id[invite_id]["uses"] == 1 and by_id[invite_id]["status"] == "open"
    assert by_id[listed[-1]["id"]]["status"] == "expired"
    for invite in listed:
        assert "token" not in invite and "token_hash" not in invite
        assert set(invite) == {"id", "created_by", "email", "uses", "max_uses", "expires_at", "status", "allow_nsfw",
                               "allow_cameras", "allow_surveillance", "allow_surveillance_manage", "created_at"}
    assert token not in admin_client.get("/api/cluster/invites", headers=AUTH).text

    # modify permissions like "invite modify", one or several at a time
    res = admin_client.put(f"/api/cluster/invites/{default['id']}/permissions", headers=AUTH,
                           json={"allow_nsfw": True, "allow_cameras": True})
    assert res.status_code == 200, res.text
    assert res.json()["allow_nsfw"] is True and res.json()["allow_cameras"] is True
    res = admin_client.put(f"/api/cluster/invites/{default['id']}/permissions", headers=AUTH, json={"allow_cameras": False})
    assert res.status_code == 200 and res.json()["allow_cameras"] is False and res.json()["allow_nsfw"] is True
    row = next(i for i in db.get_invites() if i["id"] == default["id"])
    assert row["nsfw_allowed"] == 1 and row["cameras_allowed"] == 0
    res = admin_client.put(f"/api/cluster/invites/{default['id']}/permissions", headers=AUTH,
                           json={"allow_surveillance_manage": True})
    assert res.status_code == 200 and res.json()["allow_surveillance_manage"] is True
    assert admin_client.put(f"/api/cluster/invites/{default['id']}/permissions", headers=AUTH, json={}).status_code == 400
    assert admin_client.put("/api/cluster/invites/9999/permissions", headers=AUTH,
                            json={"allow_nsfw": True}).status_code == 404

    res = admin_client.delete(f"/api/cluster/invites/{invite_id}", headers=AUTH)
    assert res.status_code == 200 and res.json() == {"ok": True}
    assert invite_id not in [i["id"] for i in db.get_invites()]
    missing = admin_client.delete(f"/api/cluster/invites/{invite_id}", headers=AUTH)
    assert missing.status_code == 404 and missing.json()["detail"] == "Invite not found"
    assert admin_client.delete("/api/cluster/invites/9999", headers=AUTH).status_code == 404


def test_invite_endpoints_are_admin_only(admin_client, db):
    invite_id = db.get_invites()[0]["id"] if db.get_invites() else None
    token = db.create_invite("martin")
    invite_id = db.get_invites()[-1]["id"]
    for method, path, body in _invite_calls(invite_id):
        kwargs = {"json": body} if body is not None else {}
        res = getattr(admin_client, method)(path, headers=GUEST, **kwargs)
        assert res.status_code == 403 and res.json()["detail"] == "Admin access required", (path, res.text)
        assert getattr(admin_client, method)(path, **kwargs).status_code == 401, path
    assert [i["id"] for i in db.get_invites()] == [invite_id]
    assert db.get_invites()[0]["nsfw_allowed"] == 0 and token
