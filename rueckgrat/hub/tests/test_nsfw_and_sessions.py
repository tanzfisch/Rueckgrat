"""the hub enforces the user's NSFW access (a contact is NSFW only when the user may have it AND the contact says NSFW,
a missing or empty value is SFW) and logs a user out when their access changes (session version in the access token,
refresh tokens revoked, open websockets closed)"""
import asyncio
import json
import time

import pytest

from test_camera_access import hub      # noqa: F401  (conftest first: app.common, the heavy modules stubbed)
from app.utils.db import ChatDB
from app.utils.contact_model import Contact, Profile
from app.utils.prompt_compiler import PromptCompiler
from app.utils.contact_image_prompt_compiler import ContactImagePromptCompiler, ImageType
from app.utils import prompts
from app.tasks.contact_generator_task import ContactGeneratorTask
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

SFW_USER, NSFW_USER = "sfw_user", "nsfw_user"


def contact(sfw=None, name="Eve") -> Contact:
    profile = {} if sfw is None else {"sfw": sfw}
    return Contact.model_validate({"identity": {"name": name}, "profile": profile})


@pytest.fixture
def db(tmp_path):
    db = ChatDB(str(tmp_path / "chat.db"))
    db.create_user(SFW_USER, "x")
    db.create_user(NSFW_USER, "x", nsfw_allowed=True)
    return db


def stored_sfw(db, user, sfw):
    """a contact of the user as the db has it stored (raw), whatever the app sent"""
    user_id = db.get_user_id(user)
    contact_id = db.create_contact(user_id, f"c-{user}-{sfw}")
    profile = {} if sfw is None else {"sfw": sfw}
    with db.get_connection() as conn:
        conn.execute("UPDATE contacts SET profile = ? WHERE id = ?", (json.dumps(profile), contact_id))
    return user_id, contact_id


# ---------------------------------------------------------------- the rule
@pytest.mark.parametrize("value,nsfw", [("NSFW", True), ("nsfw", True), (" NsFw ", True), ("SFW", False), ("sfw", False),
                                         ("", False), (None, False), ("anything", False), (5, False)])
def test_only_nsfw_is_nsfw(value, nsfw):
    assert Profile.is_nsfw({"sfw": value}) is nsfw
    assert Profile.is_nsfw({}) is False and Profile.is_nsfw(None) is False


def test_the_persona_prompt_is_unrestricted_only_for_nsfw():
    def style(profile):
        return PromptCompiler({"identity": {"name": "Eve"}, "profile": profile})._build_style()
    assert prompts.PERSONA_UNRESTRICTED_PART in style({"sfw": "NSFW"})
    for profile in ({"sfw": "SFW"}, {"sfw": ""}, {}, {"sfw": "whatever"}):
        assert prompts.PERSONA_SFW_PART in style(profile) and prompts.PERSONA_UNRESTRICTED_PART not in style(profile)


def test_the_image_prompt_dresses_everybody_but_nsfw_contacts():
    def clothes(profile):
        compiler = ContactImagePromptCompiler({"identity": {}, "profile": profile}, {}, None, ImageType.UpperBody)
        return compiler._clothing(profile, ["appearance", "upper_body"])
    assert clothes({"sfw": "NSFW"}) == "naked"
    for sfw in ("SFW", "", None):
        assert clothes({"sfw": sfw}) == ""      # nothing stored, nothing added


# ---------------------------------------------------------------- the db is the one place the access applies
@pytest.mark.parametrize("sfw", ["NSFW", "nsfw", "", None, "SFW"])
def test_a_user_without_nsfw_access_only_gets_sfw_contacts(db, sfw):
    user_id, contact_id = stored_sfw(db, SFW_USER, sfw)         # e.g. imported test_mood_swing.json, or stored before the access was taken away
    assert db.get_contact_by_id(contact_id)["profile"]["sfw"] == "SFW"
    assert [c["profile"]["sfw"] for c in db.get_contacts(user_id)] == ["SFW"]


def test_a_user_with_nsfw_access_keeps_their_contacts_and_a_missing_value_stays_sfw(db):
    _, nsfw_id = stored_sfw(db, NSFW_USER, "NSFW")
    _, none_id = stored_sfw(db, NSFW_USER, None)
    assert Profile.is_nsfw(db.get_contact_by_id(nsfw_id)["profile"])
    assert not Profile.is_nsfw(db.get_contact_by_id(none_id)["profile"])


def test_taking_the_access_away_covers_the_contacts_stored_before(db):
    _, contact_id = stored_sfw(db, NSFW_USER, "NSFW")
    assert Profile.is_nsfw(db.get_contact_by_id(contact_id)["profile"])
    db.set_user_nsfw(NSFW_USER, False)
    assert not Profile.is_nsfw(db.get_contact_by_id(contact_id)["profile"])
    db.set_user_nsfw(NSFW_USER, True)       # and the stored value was never touched
    assert Profile.is_nsfw(db.get_contact_by_id(contact_id)["profile"])


def test_update_contact_stores_sfw_for_a_user_without_the_access(db):
    for user, stored in ((SFW_USER, "SFW"), (NSFW_USER, "NSFW")):
        user_id = db.get_user_id(user)
        contact_id = db.create_contact(user_id, user)
        assert db.update_contact(user_id, contact_id, contact("NSFW"))
        with db.get_connection() as conn:
            assert json.loads(conn.execute("SELECT profile FROM contacts WHERE id = ?", (contact_id,)).fetchone()[0])["sfw"] == stored
    sfw_id = db.create_contact(db.get_user_id(SFW_USER), "unset")
    db.update_contact(db.get_user_id(SFW_USER), sfw_id, contact(None, "Unset"))      # a missing value is stored as SFW too
    with db.get_connection() as conn:
        assert json.loads(conn.execute("SELECT profile FROM contacts WHERE id = ?", (sfw_id,)).fetchone()[0])["sfw"] == "SFW"


# ---------------------------------------------------------------- the contact generator
class Llm:
    def __init__(self):
        self.messages = None

    def chat(self, messages, **kwargs):
        self.messages = messages
        return json.dumps({"role": "friend", "personality": "kind"})


def generated(db, user, sfw):
    llm = Llm()
    task = ContactGeneratorTask({"profile": {"name": "Eve", **({} if sfw is None else {"sfw": sfw})}}, db.get_user_id(user), db, llm)
    result = task._generate_contact(task.user_input)
    return result["profile"]["sfw"], llm.messages[0]["content"]


def test_the_generator_writes_an_unrestricted_character_only_for_a_user_with_the_access(db):
    for sfw in ("NSFW", "", None, "SFW"):
        value, query = generated(db, SFW_USER, sfw)
        assert value == "SFW" and prompts_part("SFW") in query and prompts_part("UNRESTRICTED") not in query
    assert generated(db, NSFW_USER, "NSFW")[0] == "NSFW"
    for sfw in ("", None, "SFW"):
        value, query = generated(db, NSFW_USER, sfw)
        assert value == "SFW" and prompts_part("UNRESTRICTED") not in query


def prompts_part(kind):
    from app.tasks import prompts as task_prompts
    return getattr(task_prompts, f"CONTACT_GENERATOR_{kind}_PART")


# ---------------------------------------------------------------- the routes
class Queue:
    def add(self, job):
        pass


@pytest.fixture
def client(db):
    hub.app.state.db, hub.app.state.task_queue, hub.app.state.infrastructure = db, Queue(), None
    client = TestClient(hub.app)
    client.db = db
    yield client
    hub.app.state.db = None


def log_in(client, user):
    """the session answer of POST /login (the users have the password 'pw')"""
    answer = client.post("/login", json={"user_name": user, "user_passwd": "pw"})
    assert answer.status_code == 200
    return answer.json()


def headers(session):
    return {"Authorization": f"Bearer {session['access_token']}"}


@pytest.fixture
def users(db):
    for user in (SFW_USER, NSFW_USER):
        with db.get_connection() as conn:
            conn.execute("UPDATE users SET password = ? WHERE username = ?", (hub.hash_password("pw"), user))
    return db


def test_a_user_without_the_access_cannot_patch_in_an_nsfw_contact(client, users):
    session = log_in(client, SFW_USER)
    contact_id = client.post("/contacts", headers=headers(session)).json()["contact_id"]
    for sfw in ("NSFW", "", None):
        body = {"identity": {"name": "Eve"}, "profile": {} if sfw is None else {"sfw": sfw}}
        assert client.patch(f"/contacts/{contact_id}", headers=headers(session), json={"contact_data": body}).status_code == 200
        assert client.get(f"/contact/{contact_id}", headers=headers(session)).json()["contact"]["profile"]["sfw"] == "SFW"
        assert [c["profile"]["sfw"] for c in client.get("/contacts", headers=headers(session)).json()["contacts"]] == ["SFW"]


def test_a_user_with_the_access_can_patch_in_an_nsfw_contact(client, users):
    session = log_in(client, NSFW_USER)
    contact_id = client.post("/contacts", headers=headers(session)).json()["contact_id"]
    body = {"identity": {"name": "Eve"}, "profile": {"sfw": "NSFW"}}
    assert client.patch(f"/contacts/{contact_id}", headers=headers(session), json={"contact_data": body}).status_code == 200
    assert client.get(f"/contact/{contact_id}", headers=headers(session)).json()["contact"]["profile"]["sfw"] == "NSFW"


# ---------------------------------------------------------------- the forced logout
def test_a_change_of_access_bumps_the_session_version_and_revokes_the_refresh_tokens(users):
    db = users
    user_id = db.get_user_id(SFW_USER)
    db.add_refresh_token(user_id, "token", 30)
    assert db.session_version(SFW_USER) == 0 and db.session_version("nobody") is None
    assert db.set_user_nsfw(SFW_USER, False) and db.session_version(SFW_USER) == 0      # no change, nobody is logged out
    assert db.rotate_refresh_token("token", "token2", 30) == (user_id, "ok")
    for setter, version in ((db.set_user_nsfw, 1), (db.set_user_cameras, 2), (db.set_user_surveillance, 3), (db.set_user_surveillance_manage, 4)):
        assert setter(SFW_USER, True) and db.session_version(SFW_USER) == version
    assert db.rotate_refresh_token("token2", "token3", 30) == (None, "unknown")         # revoked by the first change
    assert db.set_user_cameras(SFW_USER, False) and db.session_version(SFW_USER) == 5   # off is a change too
    assert not db.set_user_nsfw("nobody", True)
    assert db.session_version(NSFW_USER) == 0                                           # nobody else is affected
    invite = db.create_invite("me")
    assert db.set_invite_nsfw(1, True) and db.session_version(SFW_USER) == 5


def test_an_old_access_token_and_the_refresh_token_stop_working_when_the_access_changes(client, users):
    session = log_in(client, SFW_USER)
    other = log_in(client, NSFW_USER)
    assert client.get("/contacts", headers=headers(session)).status_code == 200
    users.set_user_surveillance(SFW_USER, True)
    assert client.get("/contacts", headers=headers(session)).status_code == 401
    assert client.post("/refresh", json={"refresh_token": session["refresh_token"]}).status_code == 401
    assert client.get("/contacts", headers=headers(other)).status_code == 200            # other users keep theirs
    fresh = log_in(client, SFW_USER)                                                      # a new login has the new access
    assert fresh["surveillance_allowed"] and client.get("/contacts", headers=headers(fresh)).status_code == 200


def test_a_token_from_before_the_session_version_still_works(client, users):
    token = hub.jwt.encode({"sub": SFW_USER, "exp": time.time() + 600}, hub.SECRET_KEY, algorithm=hub.ALGORITHM)
    assert client.get("/contacts", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    users.set_user_cameras(SFW_USER, True)
    assert client.get("/contacts", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_an_open_websocket_is_closed_when_the_access_changes(client, users, monkeypatch):
    monkeypatch.setattr(hub, "SESSION_WATCH_SECONDS", 0.05)
    mine, other = log_in(client, SFW_USER), log_in(client, NSFW_USER)
    with client.websocket_connect("/ws/tts", headers=headers(mine)) as socket, \
            client.websocket_connect("/ws/tts", headers=headers(other)) as other_socket:
        users.set_user_nsfw(SFW_USER, True)
        with pytest.raises(WebSocketDisconnect) as closed:
            while True:
                socket.receive_json()
        assert closed.value.code == 4001
        other_socket.send_json({"stop": "x"})       # the other user's websocket is still open
    with pytest.raises(WebSocketDisconnect):        # and the old token cannot open a new one
        with client.websocket_connect("/ws/tts", headers=headers(mine)):
            pass

