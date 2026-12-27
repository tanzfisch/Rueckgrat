"""#264 agent job clarifying questions (poll tool + ask_user) and pause/resume lifecycle.
run from rueckgrat/hub (pytest.ini). no network, no docker, no model calls."""
import json
import threading
import time

# sandbox_volume and a tool first: importing the agent jobs first hits a circular import of the tools package
from app.utils import sandbox_volume  # noqa: F401 (import order)
from app.tools.share_file_tool import ShareFileTool  # noqa: F401 (import order)
from app.tools.poll_tool import PollTool
from app.tools.spawn_agent_job_tool import SpawnAgentJobTool
from app.tools.tool_registry import ToolRegistry
from app.agent_jobs import prompts
from app.agent_jobs.controller import Controller
from app.agent_jobs.job_monitor import RunningJob
from app.agent_jobs.protocol import Protocol
from app.agent_jobs.worker import Worker, JOB_TOOLS, ASK_USER, FINISH
from app.utils.db import ChatDB

import pytest


@pytest.fixture
def env(tmp_path):
    db = ChatDB(str(tmp_path / "chat.db"))
    user_id = db.create_user("martin")
    contact_id = db.create_contact(user_id, "aiko")
    conv_id = db.create_conversation(user_id, contact_id)
    other_conv_id = db.create_conversation(user_id, contact_id)
    class _InlineQueue:
        def run(self, task):
            task.execute()
            return True

    registry = ToolRegistry(db=db, infrastructure=None, task_queue=_InlineQueue())
    return db, registry, user_id, contact_id, conv_id, other_conv_id


def _wait_until(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def _make_spawn_tool(db, registry, user_id, contact_id, conv_id, job_id, controller):
    SpawnAgentJobTool.tool_registry = registry
    tool = SpawnAgentJobTool(db, None, user_id, contact_id, conv_id, {"tool": "spawn_job", "prompt": controller.prompt})
    tool.job_id = job_id
    tool.cancelled = False
    tool.controller = controller
    db.add_job(job_id, controller.prompt, conv_id)
    db.set_job(job_id, "running")
    return tool


# ---------------------------------------------------------------- prompt & tool wiring

def test_poll_is_exposed_in_job_tools_and_clarify_prompt_is_scoped():
    assert "poll" in JOB_TOOLS

    plain = Worker("worker", "do x")
    plain.tools = ["read_file", "poll"]
    assert ASK_USER not in plain._callable_tools()
    assert FINISH in plain._callable_tools()
    assert "CLARIFYING AMBIGUITIES" not in plain._prompt()
    assert "ASK_USER:" not in plain._prompt()

    clarifying = Worker("worker", "do x")
    clarifying.set_folder("projects/demo")
    clarifying.set_clarify_handlers(lambda q, p=None: None)
    clarifying.tools = ["read_file", "poll"]
    assert ASK_USER in clarifying._callable_tools()
    prompt_text = clarifying._prompt()
    assert "CLARIFYING AMBIGUITIES" in prompt_text
    assert "ASK_USER:" in prompt_text
    assert "poll" in prompt_text


# ---------------------------------------------------------------- clear task runs straight through

def test_clear_task_runs_straight_through_without_asking(monkeypatch):
    asked = []
    worker = Worker("worker", "rename foo to bar in main.py")
    worker.set_folder("projects/demo")
    worker.set_clarify_handlers(lambda q, p=None: asked.append((q, p)))
    worker.tools, worker._first = ["read_file", "edit_file", "poll"], "x"

    replies = iter([
        json.dumps({"note": "read first", "calls": [{"tool": "read_file", "path": "main.py"}]}),
        json.dumps({"note": "all clear, finish", "calls": [{"tool": "finish", "summary": "renamed foo to bar"}]}),
    ])
    monkeypatch.setattr(worker, "_ask", lambda: next(replies))
    monkeypatch.setattr(worker, "_run", lambda call: ("ok", True))

    result = worker.run()
    assert asked == []
    assert not worker.is_waiting_for_user()
    assert result["summary"] == "renamed foo to bar"


# ---------------------------------------------------------------- ambiguous task -> PollTool pause & resume

def test_ambiguous_task_uses_poll_tool_pauses_and_resumes_on_poll_answer(env, monkeypatch):
    db, registry, user_id, contact_id, conv_id, other_conv_id = env
    job_id = "job-poll-1"
    protocol = Protocol()
    running_job = RunningJob(job_id, "job", "build cli", user_id, protocol, 600, contact_id=contact_id, conversation_id=conv_id, cancel=lambda: True)
    protocol.set_listener(lambda kind, payload: running_job.observe(payload) if kind == "line" else None)

    tool_context = {
        "tool_registry": registry, "db": db, "user_id": user_id,
        "contact_id": contact_id, "conversation_id": conv_id, "user_name": "Martin",
    }

    # Build tool first so its _on_ask_user / _on_user_replied callbacks can be passed to Controller
    placeholder = Controller("build a small cli tool", job_id=job_id, tool_context=tool_context, protocol=protocol)
    spawn = _make_spawn_tool(db, registry, user_id, contact_id, conv_id, job_id, placeholder)
    controller = Controller(
        "build a small cli tool", job_id=job_id, tool_context=tool_context, protocol=protocol,
        on_ask_user=spawn._on_ask_user, on_user_replied=spawn._on_user_replied,
    )
    spawn.controller = controller
    monkeypatch.setattr(controller, "choose_folder", lambda: "")
    monkeypatch.setattr(controller, "_prepare", lambda: None)

    seen_turns = []

    def fake_spawn(role, prompt, check="", agent_class=Worker, time_limit=None, step=None, task=None, attempt=1):
        worker = Worker(role, prompt, "w-poll-1", 30, tool_context=tool_context)
        controller.workers.append(worker)
        worker.protocol, worker.plan_step, worker.plan_task, worker.attempt = protocol, step, task, attempt
        worker.set_clarify_handlers(controller._on_ask_user, controller._on_user_replied)
        worker.tools, worker._first = ["poll"], "x"

        turn_index = {"n": 0}

        def fake_ask():
            turn_index["n"] += 1
            if turn_index["n"] == 1:
                return json.dumps({
                    "note": "language is ambiguous, ask with a poll",
                    "calls": [
                        {"tool": "poll", "question": "Which language should I use?", "options": ["Python", "C++"], "mode": "single"},
                        {"tool": "finish", "summary": "should not run before user answers"},
                    ],
                })
            # Second turn: verify the poll answer is in worker's turn history
            seen_turns.append(list(worker.turns))
            last_result = worker.turns[-1]["calls"][-1]["text"]
            assert "User answered: Chosen: Python" in last_result
            return json.dumps({"note": "got Python, finishing", "calls": [{"tool": "finish", "summary": "built CLI in Python"}]})

        monkeypatch.setattr(worker, "_ask", fake_ask)
        worker.start()
        return worker

    monkeypatch.setattr(controller, "spawn", fake_spawn)

    with SpawnAgentJobTool.running_lock:
        SpawnAgentJobTool.running[job_id] = spawn

    done = threading.Event()
    result_holder = {}

    def run_controller():
        try:
            result_holder["result"] = controller.run()
        finally:
            with SpawnAgentJobTool.running_lock:
                SpawnAgentJobTool.running.pop(job_id, None)
            done.set()

    thread = threading.Thread(target=run_controller, daemon=True)
    thread.start()
    try:
        assert _wait_until(lambda: controller.is_waiting_for_user()), "controller never entered waiting_for_user"
        assert running_job.payload()["waiting_for_user"] is True
        assert running_job.payload()["state"] == "running"
        assert running_job.payload()["cancellable"] is True

        # Persisted waiting state in DB
        job_row = db.conversation_jobs(conv_id, 1)[0]
        assert job_row["status"] == "running"
        assert job_row["result"]["waiting_for_user"] is True
        assert job_row["result"]["question"] == "Which language should I use?"
        poll_msg_id = job_row["result"]["message_id"]
        assert isinstance(poll_msg_id, int) and poll_msg_id > 0

        # Poll was stored under the assistant message using the real PollTool + show_held
        msgs = db.get_messages_by_conversation(conv_id, 10)
        assert any(m["id"] == poll_msg_id and m["content"] == prompts.CLARIFY_POLL_MESSAGE for m in msgs)

        # Unrelated conversation does NOT wake the job
        assert SpawnAgentJobTool.resume_waiting(user_id, other_conv_id, "Chosen: C++") is False
        assert controller.is_waiting_for_user()

        # Mismatched poll message_id does NOT wake the job
        assert SpawnAgentJobTool.resume_waiting(
            user_id, conv_id, "Chosen: C++", poll_answer={"message_id": poll_msg_id + 999, "chosen": ["C++"]}
        ) is False
        assert controller.is_waiting_for_user()

        # Real DB poll answer locks the poll and resumes the waiting job
        chosen = db.answer_poll(poll_msg_id, conv_id, ["Python"])
        assert chosen == ["Python"]
        assert SpawnAgentJobTool.resume_waiting(
            user_id, conv_id, "Chosen: Python", poll_answer={"message_id": poll_msg_id, "chosen": chosen}
        ) is True

        assert done.wait(3.0), "controller did not finish after poll answer"
        assert result_holder["result"]["summary"] == "built CLI in Python"
        assert len(seen_turns) == 1
        assert running_job.payload()["waiting_for_user"] is False

        # Protocol recorded both waiting_for_user and resumed
        actions = [line["action"] for line in protocol.lines()]
        assert "waiting_for_user" in actions
        assert "resumed" in actions
    finally:
        controller.stop()
        thread.join(timeout=2.0)


# ---------------------------------------------------------------- open-ended ask_user pause & resume

def test_open_ended_ask_user_pauses_and_resumes_on_chat_reply(env, monkeypatch):
    db, registry, user_id, contact_id, conv_id, other_conv_id = env
    job_id = "job-ask-1"
    protocol = Protocol()
    tool_context = {
        "tool_registry": registry, "db": db, "user_id": user_id,
        "contact_id": contact_id, "conversation_id": conv_id, "user_name": "Martin",
    }

    placeholder = Controller("export the data", job_id=job_id, tool_context=tool_context, protocol=protocol)
    spawn = _make_spawn_tool(db, registry, user_id, contact_id, conv_id, job_id, placeholder)
    controller = Controller(
        "export the data", job_id=job_id, tool_context=tool_context, protocol=protocol,
        on_ask_user=spawn._on_ask_user, on_user_replied=spawn._on_user_replied,
    )
    spawn.controller = controller
    monkeypatch.setattr(controller, "choose_folder", lambda: "")
    monkeypatch.setattr(controller, "_prepare", lambda: None)

    def fake_spawn(role, prompt, check="", agent_class=Worker, time_limit=None, step=None, task=None, attempt=1):
        worker = Worker(role, prompt, "w-ask-1", 30, tool_context=tool_context)
        controller.workers.append(worker)
        worker.protocol, worker.plan_step, worker.plan_task, worker.attempt = protocol, step, task, attempt
        worker.set_clarify_handlers(controller._on_ask_user, controller._on_user_replied)
        worker.tools, worker._first = ["poll"], "x"

        turn_index = {"n": 0}

        def fake_ask():
            turn_index["n"] += 1
            if turn_index["n"] == 1:
                return json.dumps({
                    "note": "need filename from user",
                    "calls": [{"tool": "ask_user", "question": "Which output filename should I use?"}],
                })
            assert "User answered: report_2026.md" in worker.turns[-1]["calls"][-1]["text"]
            return json.dumps({"note": "got filename", "calls": [{"tool": "finish", "summary": "exported to report_2026.md"}]})

        monkeypatch.setattr(worker, "_ask", fake_ask)
        worker.start()
        return worker

    monkeypatch.setattr(controller, "spawn", fake_spawn)

    with SpawnAgentJobTool.running_lock:
        SpawnAgentJobTool.running[job_id] = spawn

    done = threading.Event()
    result_holder = {}

    def run_controller():
        try:
            result_holder["result"] = controller.run()
        finally:
            with SpawnAgentJobTool.running_lock:
                SpawnAgentJobTool.running.pop(job_id, None)
            done.set()

    thread = threading.Thread(target=run_controller, daemon=True)
    thread.start()
    try:
        assert _wait_until(lambda: controller.is_waiting_for_user()), "controller never paused on ask_user"

        msgs = db.get_messages_by_conversation(conv_id, 10)
        assert any(m["role"] == "assistant" and m["content"] == "Which output filename should I use?" for m in msgs)

        # Unrelated conversation does not wake
        assert SpawnAgentJobTool.resume_waiting(user_id, other_conv_id, "wrong.md") is False
        assert controller.is_waiting_for_user()

        # Matching conversation reply wakes it
        assert SpawnAgentJobTool.resume_waiting(user_id, conv_id, "report_2026.md") is True
        assert done.wait(3.0), "controller did not finish after chat reply"
        assert result_holder["result"]["summary"] == "exported to report_2026.md"

        # Waiting state was cleared in DB on resume
        job_row = db.conversation_jobs(conv_id, 1)[0]
        assert job_row["result"] == {}
    finally:
        controller.stop()
        thread.join(timeout=2.0)


# ---------------------------------------------------------------- edge cases

def test_invalid_poll_and_empty_ask_user_do_not_pause(env, monkeypatch):
    db, registry, user_id, contact_id, conv_id, _ = env
    asked = []
    tool_context = {
        "tool_registry": registry, "db": db, "user_id": user_id,
        "contact_id": contact_id, "conversation_id": conv_id, "user_name": "Martin",
    }
    worker = Worker("worker", "do something", tool_context=tool_context)
    worker.set_clarify_handlers(lambda q, p=None: asked.append((q, p)))
    worker.tools, worker._first = ["poll"], "x"

    replies = iter([
        json.dumps({"note": "bad poll", "calls": [{"tool": "poll", "question": "Pick one", "options": ["Only one"]}]}),
        json.dumps({"note": "empty ask", "calls": [{"tool": "ask_user", "question": "   "}]}),
        json.dumps({"note": "give up asking", "calls": [{"tool": "finish", "summary": "recovered"}]}),
    ])
    monkeypatch.setattr(worker, "_ask", lambda: next(replies))

    result = worker.run()
    assert asked == []
    assert result["summary"] == "recovered"
    assert worker.turns[0]["calls"][0]["ok"] is False
    assert worker.turns[1]["calls"][0]["ok"] is False
    assert prompts.WORKER_ASK_EMPTY_PART in worker.turns[1]["calls"][0]["text"]


def test_cancelling_a_waiting_job_wakes_and_cleans_up(monkeypatch):
    asked = []
    worker = Worker("worker", "ambiguous", time_limit=30)
    worker.set_clarify_handlers(lambda q, p=None: asked.append((q, p)) or 42)
    worker.tools, worker._first = ["poll"], "x"
    monkeypatch.setattr(worker, "_ask", lambda: json.dumps({"note": "ask", "calls": [{"tool": "ask_user", "question": "Which mode?"}]}))

    worker.start()
    assert _wait_until(lambda: worker.is_waiting_for_user()), "worker did not pause"
    assert len(asked) == 1

    worker.stop()
    assert worker.join(2.0), "waiting worker did not exit on stop()"
    assert not worker.is_waiting_for_user()


def test_waiting_worker_respects_time_limit(monkeypatch):
    worker = Worker("worker", "ambiguous", time_limit=0.15)
    worker.set_clarify_handlers(lambda q, p=None: 42)
    worker.tools, worker._first = ["poll"], "x"
    monkeypatch.setattr(worker, "_ask", lambda: json.dumps({"note": "ask", "calls": [{"tool": "ask_user", "question": "Which mode?"}]}))

    worker.run()
    assert worker.timed_out is True
    assert not worker.is_waiting_for_user()


def test_plain_text_reply_can_also_answer_a_waiting_poll(env, monkeypatch):
    db, registry, user_id, contact_id, conv_id, _ = env
    tool_context = {
        "tool_registry": registry, "db": db, "user_id": user_id,
        "contact_id": contact_id, "conversation_id": conv_id, "user_name": "Martin",
    }
    worker = Worker("worker", "build app", tool_context=tool_context, time_limit=30)
    worker.set_clarify_handlers(lambda q, p=None: 77)
    worker.tools, worker._first = ["poll"], "x"

    turn_index = {"n": 0}

    def fake_ask():
        turn_index["n"] += 1
        if turn_index["n"] == 1:
            return json.dumps({"note": "poll", "calls": [{"tool": "poll", "question": "Framework?", "options": ["FastAPI", "Flask"]}]})
        assert "User answered: Use Go instead" in worker.turns[-1]["calls"][-1]["text"]
        return json.dumps({"note": "ok", "calls": [{"tool": "finish", "summary": "using Go"}]})

    monkeypatch.setattr(worker, "_ask", fake_ask)
    worker.start()
    assert _wait_until(lambda: worker.is_waiting_for_user())
    # User types a custom text reply (poll_message_id=None) instead of tapping an option
    assert worker.deliver_user_answer("Use Go instead", poll_message_id=None) is True
    assert worker.join(2.0)
    assert worker.result["summary"] == "using Go"

