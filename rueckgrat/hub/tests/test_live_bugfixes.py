"""Focused tests for live-pass bugfixes: image failure handling, split_reply streaming,
setup timeout, price_finder/tts/convert detection, reply language, share_file, empty messages."""
import types
from unittest.mock import MagicMock
import pytest

from app.common import ChatRequest, ImageResponse
from app.tasks.chat_task import ChatTask
from app.tools.tool_registry import ToolRegistry
from app.tools.price_finder_tool import PriceFinderTool
from app.tools.text_to_speech_tool import TextToSpeechTool
from app.tools.conversion_tool import ConversionTool
from app.tools.image_gen_tool import ImageGenTool
from app.tools.take_photo_tool import TakePhotoTool
from app.tools.share_file_tool import ShareFileTool
from app.tools import prompts as tool_prompts
from app.tasks.tool_detection_task import ToolDetectionTask
from app.tasks.tool_execution_task import ToolExecutionTask
from app.tasks.meta_task import MetaTask


def _make_registry():
    reg = object.__new__(ToolRegistry)
    from app.tools.remember_tool import RememberTool
    reg._registered = {"remember": RememberTool, "take_photo": TakePhotoTool}
    reg.infrastructure = MagicMock()
    reg.infrastructure.available.return_value = True
    return reg


# --- Bug 1: Hub image failure does not attach placeholder ---
def test_image_gen_failure_does_not_attach_placeholder(monkeypatch):
    db = MagicMock()
    mq = MagicMock()
    monkeypatch.setattr("app.tools.image_tool.MessageQueue", lambda: mq)
    tool = ImageGenTool(db, MagicMock(), user_id=1, contact_id=2, conversation_id=3,
                        tool_call={"tool": "generate_image", "positive_prompt": "a lighthouse"})
    tool.message_id = 42
    fake_task = MagicMock()
    fake_task.output_file = "deadbeef.png"
    fake_task.get_result.return_value = {}
    tool.create_image_job = lambda: fake_task
    tool.add_sub_task = lambda _t: None
    tool.wait_for = lambda _ts: None

    tool.execute()

    db.add_attachment.assert_not_called()
    db.append_to_message.assert_called_once()
    assert "Image generation failed" in db.append_to_message.call_args[0][1]
    res = tool.get_result()
    assert "failed" in res["generate_image"]["text"].lower()
    assert "image" not in res["generate_image"]


def test_image_gen_success_attaches_only_after_generation(monkeypatch):
    db = MagicMock()
    mq = MagicMock()
    monkeypatch.setattr("app.tools.image_tool.MessageQueue", lambda: mq)
    tool = ImageGenTool(db, MagicMock(), user_id=1, contact_id=2, conversation_id=3,
                        tool_call={"tool": "generate_image", "positive_prompt": "a lighthouse"})
    tool.message_id = 42
    fake_task = MagicMock()
    fake_task.get_result.return_value = {"image": {"filename": "ok.png", "image_path": "images/ok.png"}}
    tool.create_image_job = lambda: fake_task
    tool.add_sub_task = lambda _t: None
    tool.wait_for = lambda _ts: None

    tool.execute()

    db.add_attachment.assert_called_once()
    assert db.add_attachment.call_args[0][1] == "ok.png"


def test_take_photo_failure_does_not_attach_placeholder(monkeypatch):
    db = MagicMock()
    mq = MagicMock()
    monkeypatch.setattr("app.tools.image_tool.MessageQueue", lambda: mq)
    monkeypatch.setattr("app.tools.take_photo_tool.MessageQueue", lambda: mq)
    tool = TakePhotoTool(db, MagicMock(), user_id=1, contact_id=2, conversation_id=3,
                         tool_call={"tool": "take_photo", "subject": "self"})
    tool.message_id = 43
    fake_task = MagicMock()
    fake_task.output_file = "photo.png"
    fake_task.get_result.return_value = {}
    tool.create_image_job = lambda: fake_task
    tool.add_sub_task = lambda _t: None
    tool.wait_for = lambda _ts: None

    tool.execute()

    db.add_attachment.assert_not_called()
    db.append_to_message.assert_called_once()
    assert "failed" in tool.get_result()["take_photo"]["text"].lower()


def test_image_response_carries_optional_error():
    r = ImageResponse(output="", error="HIP out of memory")
    assert r.output == ""
    assert r.error == "HIP out of memory"


# --- Bug 2a: split_reply multi-line streaming & MetaTask blank check ---
def test_split_reply_holds_back_multiline_tool_call_at_every_prefix():
    reg = _make_registry()
    payload = '{\n  "tool": "remember",\n  "text": "favourite tea is Earl Grey"\n}'
    for i in range(1, len(payload) + 1):
        visible, _ = reg.split_reply(payload[:i], final=False)
        assert visible == "", f"leaked {visible!r} at prefix {payload[:i]!r}"
    visible, calls = reg.split_reply(payload, final=True)
    assert visible == ""
    assert len(calls) == 1 and calls[0]["tool"] == "remember"


def test_split_reply_holds_back_fenced_multiline_tool_call():
    reg = _make_registry()
    bt = chr(96) * 3
    payload = f'Noted!\n{bt}json\n{{\n  "tool": "remember",\n  "text": "likes Earl Grey"\n}}\n{bt}'
    for i in range(len("Noted!"), len(payload) + 1):
        visible, _ = reg.split_reply(payload[:i], final=False)
        assert visible == "Noted!", f"leaked {visible!r} at prefix {payload[:i]!r}"


def test_meta_task_syncs_content_and_detects_blank_reply(monkeypatch):
    reg = _make_registry()
    db = MagicMock()
    mq = MagicMock()
    monkeypatch.setattr("app.tasks.meta_task.MessageQueue", lambda: mq)
    req = ChatRequest(contact_id=1, conversation_id=2, role="user", name="martin", content="remember tea", temperature=0.7)
    task = MetaTask(1, req, db, MagicMock(), reg, MagicMock())
    task.message_id = 99
    task.response = {}
    payload = '{\n  "tool": "remember",\n  "text": "favourite tea is Earl Grey"\n}'
    for ch in payload:
        task._on_incomming_message('{"delta": ' + __import__("json").dumps(ch) + '}')
    task._on_incomming_message('{"response": ' + __import__("json").dumps(payload) + '}')
    assert task.streamed == ""
    assert task._blank() is True
    db.append_to_message.assert_not_called()


# --- Bug 2b: ToolExecutionTask caps setup timeout and stops on timeout ---
def test_tool_execution_setup_timeout_and_early_stop(monkeypatch):
    assert ToolExecutionTask.SETUP_TIMEOUT == 120
    seen_timeouts = []
    infra = MagicMock()
    infra.long_reply_tokens.return_value = 2048

    def fake_chat(**kwargs):
        seen_timeouts.append(kwargs.get("timeout"))
        if kwargs.get("info") is not None:
            kwargs["info"]["error"] = "Read timed out (read timeout=120)"
        return None

    infra.chat.side_effect = fake_chat
    reg = MagicMock()
    reg.PROMPT_TOOLS = []
    reg.available.side_effect = lambda names, _ex=(): list(names)
    reg.bands.side_effect = lambda m, r: (m, r)
    reg.companions.return_value = []
    reg.rounds.return_value = [["websearch"], ["generate_image"]]
    reg.split_tools.return_value = (["websearch"], [], [])
    reg.notes.return_value = ""
    reg.get_tools_hydrated.return_value = ""
    monkeypatch.setattr("app.tasks.tool_execution_task.Trace.write", lambda *a, **kw: None)
    monkeypatch.setattr("app.tasks.tool_execution_task.SpawnAgentJobTool.working_line", lambda *a, **kw: "")
    req = ChatRequest(contact_id=1, conversation_id=2, role="user", name="martin", content="Hola dibuja un velero", temperature=0.7)
    task = ToolExecutionTask(1, req, "", None, infra, reg, ["websearch", "generate_image"])
    task.execute()
    assert seen_timeouts == [120]  # stopped after round 1 timed out instead of running round 2


# --- Bug 3 & 5c: price_finder, text_to_speech, convert thresholds and both_score ---
def test_price_finder_tts_convert_detection_tightened():
    assert PriceFinderTool.detection == "both"
    assert PriceFinderTool.thresholds == (0.75, 0.85)
    # classifier "none" (floor 0.0) overrides Laya false positive (0.93) on greeting/drawing
    assert ToolDetectionTask.both_score(0.93, 0.0, PriceFinderTool.thresholds) == 0.0
    assert TextToSpeechTool.thresholds == (0.65, 0.95)
    assert ConversionTool.detection == "both"
    assert ConversionTool.thresholds == (0.6, 0.7)
    assert ToolDetectionTask.both_score(0.80, 0.0, ConversionTool.thresholds) == 0.0


# --- Bug 4: Reply language and ChatTask prompt injection ---
def _run_chat_task(content, ui_language):
    captured = {}
    db = MagicMock()
    db.get_contact_by_id.return_value = {"identity": {"name": "Vertebra"}, "profile": {}}
    db.get_conversation.return_value = {"context": {}}
    db.get_message_count_by_conversation.return_value = 1
    db.get_messages_by_conversation.return_value = [{"role": "user", "content": content}]
    infra = MagicMock()
    infra.chat.side_effect = lambda **kw: captured.update(kw) or "s1"
    req = ChatRequest(contact_id=1, conversation_id=2, role="user", name="martin", content=content,
                      temperature=0.7, language=ui_language)
    ChatTask(req, db, infra, callback=lambda _m: None).execute()
    return captured["messages"][-1]["content"]


def test_chat_task_injects_reply_language():
    assert "Reply in Hindi." in _run_chat_task("नमस्ते! आप कैसे हैं?", "en")
    assert "Reply in German." in _run_chat_task("Hallo! Wie geht es dir heute?", "en")


def test_chat_task_reply_language_falls_back_to_ui_language():
    assert "Reply in German." in _run_chat_task("ok", "de")
    assert "Reply in German." in _run_chat_task("123 ???", "de-DE")
    assert "Reply in" not in _run_chat_task("123 ???", "auto")
    assert "Reply in" not in _run_chat_task("123 ???", "")


# --- Bug 5a: share_file on invented paths ---
def test_share_file_missing_paths_tells_model_not_to_claim_files(monkeypatch):
    mq = MagicMock()
    monkeypatch.setattr("app.tools.share_file_tool.MessageQueue", lambda: mq)
    tool = ShareFileTool(MagicMock(), MagicMock(), user_id=1, contact_id=2, conversation_id=3,
                         tool_call={"tool": "share_file", "path": "nonexistent_report.pdf"})
    tool.message_id = 50
    fake_vol = MagicMock()
    fake_vol.resolve.side_effect = FileNotFoundError("not found")
    tool.volume = lambda: fake_vol
    tool.execute()
    text = tool.get_result()["share_file"]["text"]
    assert "Do not claim you created" in text
    assert "Never invent file names or paths" in tool_prompts.SHARE_FILE_PROMPT
