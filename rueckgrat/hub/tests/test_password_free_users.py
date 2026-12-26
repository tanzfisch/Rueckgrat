"""Admin-created users without a password (e.g. a guest): Hub Management creates them with the explicit "No password"
choice, they log in with the username only, an empty password never logs in any other user, they cannot be admins, and
the admin can give them a password later or take the password of another user away."""
from __future__ import annotations

import sqlite3

import pytest
from argon2 import PasswordHasher
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from app.cluster import ClusterManager, ClusterRouter
from app.cluster.hub_shell import HubShell
from app.cluster.users_page import UsersPage
from app.utils.db import ChatDB

HASHER = PasswordHasher()
ADMIN = {"Authorization": "Bearer admin-jwt"}
MEMBER = {"Authorization": "Bearer member-jwt"}


# ------------------------------------------------------------------ Hub Management users API
@pytest.fixture
def db(tmp_path):
    db = ChatDB(str(tmp_path / "users.db"))
    db.create_user("martin", HASHER.hash("admin-secret"), is_admin=True)
    db.create_user("nia", HASHER.hash("nia-secret"))
    return db


@pytest.fixture
def client(db):
    app = FastAPI()
    users = {"Bearer admin-jwt": "martin", "Bearer member-jwt": "nia"}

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


def test_admin_creates_a_user_without_a_password_regardless_of_signup_mode(client, db, monkeypatch):
    monkeypatch.setenv("SIGNUP_MODE", "invite")
    res = client.post("/api/cluster/users", headers=ADMIN,
                      json={"username": "guest", "no_password": True, "surveillance_allowed": True})
    assert res.status_code == 201, res.text
    guest = db.get_user("guest")
    assert guest["no_password"] == 1 and guest["password"] is None
    assert guest["surveillance_allowed"] == 1 and guest["is_admin"] == 0
    listed = {u["username"]: u for u in client.get("/api/cluster/users", headers=ADMIN).json()["users"]}
    assert listed["guest"]["no_password"] is True and listed["nia"]["no_password"] is False


def test_an_empty_password_without_the_explicit_choice_is_still_refused(client, db):
    assert client.post("/api/cluster/users", headers=ADMIN, json={"username": "empty", "password": ""}).status_code == 400
    assert client.post("/api/cluster/users", headers=ADMIN, json={"username": "empty"}).status_code == 400
    assert db.get_user("empty") is None


def test_non_admin_cannot_create_a_user_without_a_password(client, db):
    res = client.post("/api/cluster/users", headers=MEMBER, json={"username": "guest", "no_password": True})
    assert res.status_code == 403
    assert client.post("/api/cluster/users", json={"username": "guest", "no_password": True}).status_code == 401
    assert db.get_user("guest") is None


def test_a_user_without_a_password_cannot_be_an_admin(client, db):
    res = client.post("/api/cluster/users", headers=ADMIN, json={"username": "guest", "no_password": True, "is_admin": True})
    assert res.status_code == 400 and res.json()["detail"] == "A user without a password cannot be an admin"
    assert db.get_user("guest") is None

    guest_id = client.post("/api/cluster/users", headers=ADMIN, json={"username": "guest", "no_password": True}).json()["user_id"]
    res = client.put(f"/api/cluster/users/{guest_id}/permissions", headers=ADMIN, json={"is_admin": True})
    assert res.status_code == 409
    assert not db.get_user("guest")["is_admin"]

    # an admin cannot lose the password either
    martin_id = db.get_user("martin")["id"]
    res = client.post(f"/api/cluster/users/{martin_id}/password", headers=ADMIN, json={"no_password": True})
    assert res.status_code == 409
    assert db.get_user("martin")["no_password"] == 0


def test_admin_gives_a_password_later_and_takes_one_away(client, db):
    guest_id = client.post("/api/cluster/users", headers=ADMIN, json={"username": "guest", "no_password": True}).json()["user_id"]

    # an empty new password without the choice changes nothing
    assert client.post(f"/api/cluster/users/{guest_id}/password", headers=ADMIN, json={"password": ""}).status_code == 400
    assert db.get_user("guest")["no_password"] == 1

    assert client.post(f"/api/cluster/users/{guest_id}/password", headers=ADMIN, json={"password": "guest-pw"}).status_code == 200
    guest = db.get_user("guest")
    assert guest["no_password"] == 0 and HASHER.verify(guest["password"], "guest-pw")

    nia = db.get_user("nia")
    db.add_refresh_token(nia["id"], "stay-logged-in", 30)
    assert client.post(f"/api/cluster/users/{nia['id']}/password", headers=MEMBER, json={"no_password": True}).status_code == 403
    assert client.post(f"/api/cluster/users/{nia['id']}/password", headers=ADMIN, json={"no_password": True}).status_code == 200
    nia = db.get_user("nia")
    assert nia["no_password"] == 1 and nia["password"] is None
    assert nia["session_version"] > 0
    with db.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM refresh_tokens WHERE user_id = ?", (nia["id"],)).fetchone()[0] == 0


def test_users_page_offers_the_explicit_no_password_choice(client):
    html = UsersPage().render()
    assert 'id="newNoPassword"' in html and "{{i18n:" not in html
    assert "The user logs in with the username only. Anyone who knows it can log in" in html
    # one "Create user or invite" section with one shared permission list
    assert html.count('id="newNsfw"') == 1 and 'id="inviteNsfw"' not in html
    assert "data-no-password" in html
    # Hub Management sign-in: the password may be left empty (a user without a password signs in with the name only)
    assert '<input id="loginPass" type="password" autocomplete="current-password">' in html


def test_existing_db_gets_the_no_password_column(tmp_path):
    path = str(tmp_path / "old.db")
    db = ChatDB(path)
    db.create_user("martin", HASHER.hash("admin-secret"), is_admin=True)
    with db.get_connection() as conn:      # loads sqlite-vec, which the delete trigger needs
        conn.execute("ALTER TABLE users DROP COLUMN no_password")
        conn.commit()
    again = ChatDB(path)
    assert again.get_user("martin")["no_password"] == 0


# ------------------------------------------------------------------ hub login
@pytest.fixture
def hub(tmp_path, monkeypatch):
    import app.main as hub_main

    db = ChatDB(str(tmp_path / "hub.db"))
    db.create_user("martin", hub_main.hash_password("admin-secret"), is_admin=True)
    db.create_user("nia", hub_main.hash_password("nia-secret"))
    db.create_user("guest", None, no_password=True)
    # a normal account whose stored password is empty (never made by the hub): an empty password must not log it in
    db.create_user("blank", "")
    monkeypatch.setattr(hub_main.app.state, "db", db, raising=False)
    monkeypatch.setattr(hub_main.app.state, "cluster", ClusterManager(db), raising=False)
    hub_main.login_rate_limiter.reset()
    return hub_main, db, TestClient(hub_main.app)


def login(client, name, password, ip="203.0.113.5"):
    return client.post("/login", json={"user_name": name, "user_passwd": password}, headers={"Cf-Connecting-Ip": ip})


def test_user_without_a_password_logs_in_with_the_username_only(hub):
    hub_main, db, client = hub
    res = login(client, "guest", "")
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["user_name"] == "guest" and data["refresh_token"]
    assert client.get("/users/me/timezone", headers={"Authorization": f"Bearer {data['access_token']}"}).status_code == 200
    # stay logged in works like for any other user
    refreshed = client.post("/refresh", json={"refresh_token": data["refresh_token"]})
    assert refreshed.status_code == 200 and refreshed.json()["user_name"] == "guest"

    # any other password is refused for it
    assert login(client, "guest", "something").status_code == 401


def test_empty_password_never_logs_in_a_normal_user(hub):
    hub_main, db, client = hub
    assert login(client, "nia", "").status_code == 401
    assert login(client, "martin", "").status_code == 401
    assert login(client, "blank", "").status_code == 401
    assert login(client, "nobody", "").status_code == 401
    assert login(client, "nia", "nia-secret").status_code == 200


def test_failed_logins_of_a_user_without_a_password_are_rate_limited(hub):
    hub_main, db, client = hub
    for _ in range(5):
        assert login(client, "guest", "wrong", ip="203.0.113.9").status_code == 401
    assert login(client, "guest", "", ip="203.0.113.9").status_code == 429


def test_user_without_a_password_can_set_one_in_the_app(hub):
    hub_main, db, client = hub
    token = login(client, "guest", "").json()["access_token"]
    res = client.post("/users/me/password", json={"current_passwd": "", "new_passwd": "mine"},
                      headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200, res.text
    assert db.get_user("guest")["no_password"] == 0
    assert login(client, "guest", "").status_code == 401
    assert login(client, "guest", "mine").status_code == 200


def test_file_share_login_follows_the_same_rule(hub):
    hub_main, db, client = hub
    assert hub_main.verified_user_id("guest", "") == db.get_user("guest")["id"]
    assert hub_main.verified_user_id("guest", "x") is None
    assert hub_main.verified_user_id("nia", "") is None
    assert hub_main.verified_user_id("nia", "nia-secret") == db.get_user("nia")["id"]
