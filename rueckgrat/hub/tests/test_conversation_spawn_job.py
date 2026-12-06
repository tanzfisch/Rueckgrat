"""a conversation that already has a job folder always offers spawn_job and gets a short working line in the
chat and the tool setup. run from rueckgrat/hub (pytest.ini). no network, no docker, no model calls.
"""
from types import SimpleNamespace

import pytest

from app.utils.sandbox_volume import SandboxVolume  # noqa: F401 (import order)
from app.tools.share_file_tool import ShareFileTool  # noqa: F401
from app.tools.spawn_agent_job_tool import SpawnAgentJobTool
from app.tools import prompts as tool_prompts
from app.tasks.meta_task import MetaTask
from app.utils.db import ChatDB


@pytest.fixture
def db(tmp_path):
    db = ChatDB(str(tmp_path / "chat.db"))
    user_id = db.create_user("martin")
    contact_id = db.create_contact(user_id, "aiko")
    return db, db.create_conversation(user_id, contact_id)


class _Registry:
    REPLY_TOOLS = ()
    CHAT_EXCLUDED_TOOLS = ()


def _meta(db, conversation_id, registry=None):
    request = SimpleNamespace(conversation_id=conversation_id, contact_id=2, name="Martin")
    return MetaTask(1, request, db, None, registry or _Registry(), None)


def test_conversation_folder_is_the_last_jobs_folder(db):
    db, conversation_id = db
    assert db.conversation_folder(conversation_id) == ""
    db.add_job("a", "first", conversation_id)
    db.set_job("a", "done", {"summary": "ok"}, folder="projects/colour_page")
    db.add_job("b", "second", conversation_id)
    db.set_job("b", "done", {"summary": "ok"}, folder="projects/snake_game")
    assert db.conversation_folder(conversation_id) == "projects/snake_game"
    db.add_job("c", "third", conversation_id)
    assert db.conversation_folder(conversation_id) == "projects/snake_game"  # c has no folder yet


def test_offer_spawn_job_when_the_conversation_has_a_folder(db):
    db, conversation_id = db
    db.add_job("a", "make a page", conversation_id)
    db.set_job("a", "done", {"summary": "ok"}, folder="projects/colour_page")
    out = _meta(db, conversation_id)._offer_spawn_job({"tool_names": ["websearch"], "recommended": []})
    assert out["recommended"] == ["spawn_job"]
    assert out["tool_names"] == ["websearch"]
    assert "bash" not in out["recommended"] and "write_file" not in out["recommended"]


def test_offer_spawn_job_does_nothing_without_a_folder(db):
    db, conversation_id = db
    out = _meta(db, conversation_id)._offer_spawn_job({"tool_names": [], "recommended": []})
    assert out["recommended"] == [] and out["tool_names"] == []


def test_offer_spawn_job_leaves_a_detected_one_as_it_is(db):
    db, conversation_id = db
    db.add_job("a", "make a page", conversation_id)
    db.set_job("a", "running", folder="projects/colour_page")
    out = _meta(db, conversation_id)._offer_spawn_job({"tool_names": ["spawn_job"], "recommended": []})
    assert out["tool_names"] == ["spawn_job"] and out["recommended"] == []
    out = _meta(db, conversation_id)._offer_spawn_job({"tool_names": [], "recommended": ["spawn_job"]})
    assert out["recommended"] == ["spawn_job"]


def test_setup_task_offers_spawn_job(db, monkeypatch):
    db, conversation_id = db
    db.add_job("a", "make a page", conversation_id)
    db.set_job("a", "done", {"summary": "ok"}, folder="projects/colour_page")
    seen = {}

    class Setup:
        def __init__(self, **kwargs):
            seen.update(kwargs)

    monkeypatch.setattr("app.tasks.meta_task.ToolExecutionTask", Setup)
    monkeypatch.setattr(db, "get_conversation", lambda conversation_id: {})
    _meta(db, conversation_id)._setup_task({"tool_names": [], "recommended": []})
    assert seen["recommended_tools"] == ["spawn_job"]
    assert "bash" not in (seen["tool_names"] or []) and "write_file" not in (seen["recommended_tools"] or [])


def test_working_line_names_the_folder_without_the_jobs_list(db):
    db, conversation_id = db
    assert SpawnAgentJobTool.working_line(db, conversation_id) == ""
    db.add_job("a", "make a page", conversation_id)
    db.set_job("a", "done", {"summary": "ok"}, folder="projects/colour_page")
    line = SpawnAgentJobTool.working_line(db, conversation_id)
    assert line == tool_prompts.SPAWN_JOB_WORKING_PART.format(folder="projects/colour_page")
    assert "spawn_job" in line and "projects/colour_page" in line
    assert "continue_job" not in line and "abc123" not in line
    assert SpawnAgentJobTool.working_line(None, conversation_id) == ""
