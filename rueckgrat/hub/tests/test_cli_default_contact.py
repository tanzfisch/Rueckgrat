"""#279 a user created with hub management (user create, also the installer's default users) gets the same default
contact as a user who signs up in the app"""
import json
import sys
from pathlib import Path

import pytest

import app.hub_management as management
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
    monkeypatch.setattr(management, "DB_PATH", str(db_path))
    monkeypatch.setattr(DefaultContact, "CHARACTERS_DIR", CHARACTERS)
    monkeypatch.setattr(Voices, "PREDEFINED_VOICES_DIR", CHARACTERS / "voices")
    monkeypatch.setattr(ChatDB, "VOICES_DIR", tmp_path / "voices")
    monkeypatch.setattr(Infrastructure, "connect_nodes", no_nodes)
    # no infrastructure config and no image generation in the tests
    monkeypatch.setattr(Infrastructure, "__init__", lambda self: None)
    monkeypatch.setattr(Infrastructure, "available", lambda self, name: False)
    return ChatDB(db_path)


def cli(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["hub_management", *args])
    management.main()


def contacts_of(db, name):
    return [dict(row) for row in db.get_contacts(db.get_user_id(name))]


def test_a_user_created_on_the_command_line_gets_the_default_contact(hub, monkeypatch, capsys):
    cli(monkeypatch, "user", "create", "cli_user", "--password", "secret")
    assert "created user cli_user" in capsys.readouterr().out

    contacts = contacts_of(hub, "cli_user")
    character = json.loads((CHARACTERS / DefaultContact.DEFAULT_CHARACTER).read_text())
    assert [c["name"] for c in contacts] == [character["identity"]["name"]]


def test_the_default_contact_gets_the_users_copy_of_its_voice(hub, monkeypatch):
    cli(monkeypatch, "user", "create", "cli_user")
    contact = hub.get_contact_by_id(contacts_of(hub, "cli_user")[0]["id"])
    voice = contact["profile"]["tts_parameters"]["voice_id"]
    character = json.loads((CHARACTERS / DefaultContact.DEFAULT_CHARACTER).read_text())
    predefined = character["profile"]["tts_parameters"]["voice_id"]
    assert voice and voice != predefined
    assert hub.find_predefined_voice(hub.get_user_id("cli_user"), predefined) == voice


def test_the_profile_image_is_made_before_the_command_returns(hub, monkeypatch):
    made = []
    monkeypatch.setattr(AssistantImageTask, "execute", lambda self: made.append(self.contact_id))
    cli(monkeypatch, "user", "create", "cli_user")
    assert made == [contacts_of(hub, "cli_user")[0]["id"]]


def test_an_existing_user_gets_no_second_default_contact(hub, monkeypatch, capsys):
    cli(monkeypatch, "user", "create", "cli_user")
    cli(monkeypatch, "user", "create", "cli_user")
    assert "user already exists" in capsys.readouterr().out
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


def test_the_default_contact_is_a_companion_when_its_character_says_so(hub, monkeypatch):
    """#297 the character's companion switch (profile.companion_settings.companion) starts the companion"""
    cli(monkeypatch, "user", "create", "cli_user")
    character = json.loads((CHARACTERS / DefaultContact.DEFAULT_CHARACTER).read_text())
    wanted = character["profile"].get("companion_settings", {}).get("companion") is True
    assert hub.is_companion(contacts_of(hub, "cli_user")[0]["id"]) == wanted and wanted
