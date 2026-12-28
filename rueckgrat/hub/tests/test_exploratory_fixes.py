"""Focused regression tests for exploratory test findings (0.62.1)."""
import importlib.abc
import importlib.machinery
import sys
from collections import Counter
from unittest import mock

import pytest
from fastapi.testclient import TestClient

from app.utils.db import ChatDB
from app.tools.image_gen_tool import ImageGenTool
from app.tools.notes_tool import NotesTool
from app.tools.task_tool import TaskTool
from app.tools.write_file_tool import WriteFileTool
from app.tools import prompts as tool_prompts
from app.tasks.tool_detection_task import ToolDetectionTask
from app.agent_jobs.prompts import WORKER_CLARIFY_PART

STUBBED = ("torch", "silero_vad", "TTS", "faster_whisper", "sentence_transformers")


class _Stub(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def find_spec(self, name, path, target=None):
        if name.split(".")[0] in STUBBED:
            return importlib.machinery.ModuleSpec(name, self, is_package=True)

    def create_module(self, spec):
        module = mock.MagicMock()
        module.__path__, module.__spec__, module.__name__ = [], spec, spec.name
        return module

    def exec_module(self, module):
        pass


def _import_main():
    if not any(isinstance(f, _Stub) for f in sys.meta_path):
        sys.meta_path.append(_Stub())
    try:
        import app.main as hub
        return hub
    except ImportError as e:
        pytest.skip(f"app.main does not import here: {e}")


def test_ws_bad_frames_return_error_and_keep_socket_open(tmp_path):
    hub = _import_main()
    db = ChatDB(str(tmp_path / "chat.db"))
    ann = db.create_user("ann", "x")
    db.create_contact(ann, "Ricard")
    hub.app.state.db = db
    hub.app.state.connections = Counter()
    hub.app.dependency_overrides[hub.get_current_user_ws] = lambda: "ann"
    client = TestClient(hub.app)
    try:
        with client.websocket_connect("/ws") as ws:
            ws.send_text("{not valid json")
            assert ws.receive_json() == {"error": "invalid json"}

            ws.send_text("[1, 2, 3]")
            assert ws.receive_json() == {"error": "invalid request"}

            ws.send_json({"chat": "nope"})
            assert ws.receive_json() == {"error": "invalid chat request"}

            ws.send_json({"chat": {"conversation_id": 1, "contact_id": 1, "content": "hi"}})
            assert ws.receive_json() == {"error": "invalid chat request"}

            ws.send_json({"something_unknown": True})
            assert ws.receive_json() == {"error": "unknown request"}
    finally:
        hub.app.dependency_overrides.clear()


def test_get_messages_accepts_no_body_query_param_and_legacy_json_body(tmp_path):
    hub = _import_main()
    db = ChatDB(str(tmp_path / "chat.db"))
    ann = db.create_user("ann", "x")
    bob = db.create_user("bob", "x")
    c1 = db.create_contact(ann, "Ricard")
    conv = db.create_conversation(ann, c1)
    for i in range(5):
        db.add_message(conv, "user", f"msg {i}", "ann")

    hub.app.state.db = db
    user = {"name": "ann"}
    hub.app.dependency_overrides[hub.get_current_user] = lambda: user["name"]
    client = TestClient(hub.app)
    try:
        r1 = client.get(f"/conversations/{conv}/messages")
        assert r1.status_code == 200, r1.text
        assert [m["content"] for m in r1.json()["messages"]] == [f"msg {i}" for i in range(5)]

        r2 = client.get(f"/conversations/{conv}/messages", params={"max_messages": 2})
        assert r2.status_code == 200, r2.text
        assert len(r2.json()["messages"]) == 2

        r3 = client.request("GET", f"/conversations/{conv}/messages", json={"max_messages": 1})
        assert r3.status_code == 200, r3.text
        assert len(r3.json()["messages"]) == 1

        user["name"] = "bob"
        assert client.get(f"/conversations/{conv}/messages").status_code == 404
    finally:
        hub.app.dependency_overrides.clear()


def test_multilingual_tool_detection_criteria():
    img_entry = ToolDetectionTask._tool_entry("generate_image", ImageGenTool)
    assert "zeichne" in img_entry and "dibuja" in img_entry and "dessine" in img_entry
    assert any("zeichne" in q for q in ImageGenTool.question)
    assert any("dibuja" in q for q in ImageGenTool.question)
    assert any("dessine" in q for q in ImageGenTool.question)

    task_entry = ToolDetectionTask._tool_entry("task", TaskTool)
    assert "7 Uhr aufstehe" in task_entry and "personal habit" in task_entry

    notes_entry = ToolDetectionTask._tool_entry("notes", NotesTool)
    assert "crea una nota" in notes_entry and "merk dir" in notes_entry

    write_entry = ToolDetectionTask._tool_entry("write_file", WriteFileTool)
    assert "crea una nota" in write_entry and "create a note" in write_entry

    assert "merk dir" in tool_prompts.REMEMBER_PROMPT
    assert "recuerda que" in tool_prompts.REMEMBER_PROMPT


def test_worker_clarify_prompt_requires_asking_before_guessing():
    assert "at most one quick read-only check" in WORKER_CLARIFY_PART
    assert "BEFORE creating files" in WORKER_CLARIFY_PART
    assert "poll" in WORKER_CLARIFY_PART and "ask_user" in WORKER_CLARIFY_PART
