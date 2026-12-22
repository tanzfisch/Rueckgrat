"""#279 a user created outside the app (the installer's default users, the Hub Management Users page) gets the same
default contact as a user who signs up in the app. the installer's default users are made in a separate process, so
their profile image is made there and waited for (DefaultContact without the hub's task queue)"""
import asyncio
import json
from pathlib import Path

import pytest

from argon2 import PasswordHasher
from app.tasks.assistant_image_task import AssistantImageTask
from app.utils.db import ChatDB
from app.utils.infrastructure import Infrastructure
from app.utils.default_contact import DefaultContact
from app.utils.voices import Voices

async def no_nodes(self, connect: bool = True):
    pass


# the repo's characters folder (characters/ next to rueckgrat/)
CHARACTERS = next(p / "characters" for p in Path(__file__).resolve().parents if (p / "characters" / "assistant.json").exists())


@pytest.fixture
def hub(tmp_path, monkeypatch):
    db_path = tmp_path / "chat.db"
    ChatDB(db_path)     # the schema, as the hub creates it
    monkeypatch.setattr(DefaultContact, "CHARACTERS_DIR", CHARACTERS)
    monkeypatch.setattr(Voices, "PREDEFINED_VOICES_DIR", CHARACTERS / "voices")
    monkeypatch.setattr(ChatDB, "VOICES_DIR", tmp_path / "voices")
    monkeypatch.setattr(Infrastructure, "connect_nodes", no_nodes)
    # no infrastructure config and no image generation in the tests
    monkeypatch.setattr(Infrastructure, "__init__", lambda self: None)
    monkeypatch.setattr(Infrastructure, "available", lambda self, name: False)
    return ChatDB(db_path)


def seed_user(db, name, password=""):
    """what install.sh's seed_default_users does in the hub container for each default user"""
    user_id = db.create_user(name, PasswordHasher().hash(password), nsfw_allowed=True, cameras_allowed=True,
                             surveillance_allowed=True)
    if user_id is None:
        return False
    infrastructure = Infrastructure()
    asyncio.run(infrastructure.connect_nodes(connect=False))
    DefaultContact(db, infrastructure).add_to(user_id)
    return True


def contacts_of(db, name):
    return [dict(row) for row in db.get_contacts(db.get_user_id(name))]


def test_a_default_user_of_the_installer_gets_the_default_contact(hub):
    assert seed_user(hub, "cli_user", "secret")

    contacts = contacts_of(hub, "cli_user")
    character = json.loads((CHARACTERS / DefaultContact.DEFAULT_CHARACTER).read_text())
    assert [c["name"] for c in contacts] == [character["identity"]["name"]]


def test_the_default_contact_gets_the_users_copy_of_its_voice(hub):
    seed_user(hub, "cli_user")
    contact = hub.get_contact_by_id(contacts_of(hub, "cli_user")[0]["id"])
    voice = contact["profile"]["tts_parameters"]["voice_id"]
    character = json.loads((CHARACTERS / DefaultContact.DEFAULT_CHARACTER).read_text())
    predefined = character["profile"]["tts_parameters"]["voice_id"]
    assert voice and voice != predefined
    assert hub.find_predefined_voice(hub.get_user_id("cli_user"), predefined) == voice


def test_the_profile_image_is_made_before_the_installer_goes_on(hub, monkeypatch):
    made = []
    monkeypatch.setattr(AssistantImageTask, "execute", lambda self: made.append(self.contact_id))
    seed_user(hub, "cli_user")
    assert made == [contacts_of(hub, "cli_user")[0]["id"]]


def test_an_existing_user_gets_no_second_default_contact(hub):
    assert seed_user(hub, "cli_user")
    assert not seed_user(hub, "cli_user")
    assert len(contacts_of(hub, "cli_user")) == 1


def test_signup_still_queues_the_profile_image_on_the_hubs_queue(hub):
    queued = []

    class Queue:
        def add(self, job):
            queued.append(job)

    user_id = hub.create_user("app_user", "x")
    DefaultContact(hub, Infrastructure(), Queue()).add_to(user_id)
    contacts = contacts_of(hub, "app_user")
    assert len(contacts) == 1
    assert len(queued) == 1 and isinstance(queued[0], AssistantImageTask)


def test_the_default_contact_is_a_companion_when_its_character_says_so(hub):
    """#297 the character's companion switch (profile.companion_settings.companion) starts the companion"""
    seed_user(hub, "cli_user")
    character = json.loads((CHARACTERS / DefaultContact.DEFAULT_CHARACTER).read_text())
    wanted = character["profile"].get("companion_settings", {}).get("companion") is True
    assert hub.is_companion(contacts_of(hub, "cli_user")[0]["id"]) == wanted and wanted
