from __future__ import annotations

import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from app.cluster import ClusterManager, ClusterRouter, StackRenderer
from app.cluster.analytics_page import AnalyticsPage
from app.cluster.cluster_page import ClusterPage
from app.cluster.dashboard_page import DashboardPage
from app.cluster.debug_page import DebugPage
from app.cluster.logs_page import LogsPage
from app.cluster.users_page import UsersPage
from app.utils.db import ChatDB
from app.utils.llm_telemetry import LlmTelemetry, get_llm_telemetry
from app.utils.usage_analytics import UsageAnalytics


def _ago(hours: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")


@pytest.fixture
def db(tmp_path):
    db = ChatDB(str(tmp_path / "analytics.db"))
    db.create_user("martin", "x")
    db.create_user("gabi", "x")
    db.create_user("guest", "x")
    db.set_user_admin("guest", False)
    return db


@pytest.fixture
def conversations(db):
    martin, gabi = db.get_user_id("martin"), db.get_user_id("gabi")
    cm = db.create_contact(martin, "aiko")
    cg = db.create_contact(gabi, "aiko")
    return {
        "martin": martin, "gabi": gabi,
        "c1": db.create_conversation(martin, cm),
        "c2": db.create_conversation(martin, cm),
        "c3": db.create_conversation(gabi, cg),
    }


def _rows(db):
    with db.get_connection() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM inference_usage ORDER BY id")]


# ---- schema ----

def test_inference_usage_table_created_with_indexes_and_reopen(db, tmp_path):
    with db.get_connection() as conn:
        columns = [r["name"] for r in conn.execute("PRAGMA table_info(inference_usage)")]
        indexes = {r["name"] for r in conn.execute("PRAGMA index_list(inference_usage)")}
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    assert columns == ["id", "created_at", "user_id", "conversation_id", "model", "llm", "stream", "prompt_tokens",
                       "completion_tokens", "total_tokens", "latency_ms", "tokens_per_sec", "gpu_util_pct"]
    for column in ("created_at", "conversation_id", "user_id", "model"):
        assert f"idx_inference_usage_{column}" in indexes
    ChatDB(str(tmp_path / "analytics.db"))      # reopening keeps the schema version and the table
    with db.get_connection() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == version


def test_existing_db_without_table_gets_it_on_init(db, tmp_path):
    with db.get_connection() as conn:
        conn.execute("DROP TABLE inference_usage")
        conn.commit()
    reopened = ChatDB(str(tmp_path / "analytics.db"))
    assert reopened.record_inference_usage(model="m", prompt_tokens=1, completion_tokens=1) is not None


# ---- listener wiring ----

def test_listener_records_inferences_with_user_gpu_and_background_calls(db, conversations):
    telemetry = LlmTelemetry()
    analytics = UsageAnalytics(db, gpu_sampler=lambda: 37.5)
    telemetry.add_listener(analytics.record_inference)
    c1 = conversations["c1"]

    telemetry.record_inference("model-a", 100, 50, 2.0, conversation_id=c1, llm="llm", stream=True)
    telemetry.record_inference("model-b", 10, 20, 1.0, conversation_id=-1, llm="instruct_llm", stream=False)
    telemetry.record_inference("model-a", 5, 5, 1.0, conversation_id=c1, gpu_util_pct=80.0)

    rows = _rows(db)
    assert len(rows) == 3
    first = rows[0]
    assert first["user_id"] == conversations["martin"] and first["conversation_id"] == c1
    assert first["model"] == "model-a" and first["llm"] == "llm" and first["stream"] == 1
    assert (first["prompt_tokens"], first["completion_tokens"], first["total_tokens"]) == (100, 50, 150)
    assert first["latency_ms"] == 2000.0 and first["tokens_per_sec"] == 25.0
    assert first["gpu_util_pct"] == 37.5 and first["created_at"].endswith("+00:00")
    background = rows[1]
    assert background["user_id"] is None and background["conversation_id"] is None and background["stream"] == 0
    assert rows[2]["gpu_util_pct"] == 80.0          # a GPU value in the record is kept
    assert analytics.get_counts() == {"recorded": 3, "failed": 0}


def test_user_id_from_deleted_or_unknown_conversation_is_null(db):
    assert db.record_inference_usage(model="m", prompt_tokens=1, completion_tokens=1, conversation_id=9999)
    row = _rows(db)[0]
    assert row["user_id"] is None and row["conversation_id"] == 9999


def test_start_registers_once_on_hub_telemetry_and_errors_are_isolated(db, conversations, monkeypatch):
    telemetry = get_llm_telemetry()
    before = len(telemetry._listeners)
    analytics = UsageAnalytics(db, gpu_sampler=lambda: None)
    analytics.start()
    analytics.start()
    assert analytics.is_listening() and len(telemetry._listeners) == before + 1
    try:
        telemetry.record_inference("model-a", 10, 10, 1.0, conversation_id=conversations["c3"])
        rows = _rows(db)
        assert len(rows) == 1 and rows[0]["user_id"] == conversations["gabi"] and rows[0]["gpu_util_pct"] is None

        def broken(**kwargs):
            raise RuntimeError("disk full")
        monkeypatch.setattr(db, "record_inference_usage", broken)
        assert telemetry.record_inference("model-a", 10, 10, 1.0) is not None
        analytics.record_inference({"model": "x"})
        assert analytics.get_counts() == {"recorded": 1, "failed": 2}
    finally:
        telemetry._listeners.remove(analytics.record_inference)


def test_gpu_sampler_error_still_records(db):
    def broken_gpu():
        raise RuntimeError("no cluster")
    analytics = UsageAnalytics(db, gpu_sampler=broken_gpu)
    analytics.record_inference({"model": "m", "prompt_tokens": 1, "completion_tokens": 2})
    assert _rows(db)[0]["gpu_util_pct"] is None and analytics.get_counts()["recorded"] == 1


# ---- aggregation ----

@pytest.fixture
def usage(db, conversations):
    c = conversations
    add = db.record_inference_usage
    # martin: c1 heavy on model-a, c2 light
    add(model="model-a", prompt_tokens=800, completion_tokens=200, latency_ms=2000, tokens_per_sec=100, gpu_util_pct=60,
        conversation_id=c["c1"], created_at=_ago(1))
    add(model="model-a", prompt_tokens=400, completion_tokens=100, latency_ms=1000, tokens_per_sec=100, gpu_util_pct=40,
        conversation_id=c["c1"], created_at=_ago(2))
    add(model="model-b", prompt_tokens=80, completion_tokens=20, latency_ms=500, tokens_per_sec=40, gpu_util_pct=20,
        conversation_id=c["c2"], created_at=_ago(3 * 24))
    # gabi: c3 on model-b
    add(model="model-b", prompt_tokens=200, completion_tokens=100, latency_ms=1500, tokens_per_sec=60, gpu_util_pct=30,
        conversation_id=c["c3"], created_at=_ago(10 * 24))
    # background call without conversation
    add(model="model-b", prompt_tokens=40, completion_tokens=10, latency_ms=400, tokens_per_sec=25,
        conversation_id=-1, created_at=_ago(40 * 24))
    return db


def test_time_window_filtering(usage):
    counts = {r: usage.get_usage_analytics(r)["summary"]["calls"] for r in ("24h", "7d", "30d", "all")}
    assert counts == {"24h": 2, "7d": 3, "30d": 4, "all": 5}
    assert usage.get_usage_analytics("all")["since"] is None
    assert usage.get_usage_analytics("24h")["since"] is not None
    with pytest.raises(ValueError):
        usage.get_usage_analytics("1y")
    assert UsageAnalytics(usage).get_analytics("7d")["summary"]["calls"] == 3


def test_summary_and_model_dominance(usage):
    data = usage.get_usage_analytics("all")
    s = data["summary"]
    assert s["calls"] == 5 and s["prompt_tokens"] == 1520 and s["completion_tokens"] == 430 and s["total_tokens"] == 1950
    assert s["avg_latency_ms"] == pytest.approx((2000 + 1000 + 500 + 1500 + 400) / 5, abs=0.1)
    assert s["avg_gpu_util_pct"] == pytest.approx((60 + 40 + 20 + 30) / 4, abs=0.1)
    models = data["models"]
    assert [m["model"] for m in models] == ["model-a", "model-b"]
    assert models[0]["total_tokens"] == 1500 and models[0]["calls"] == 2 and models[0]["token_share_pct"] == 76.9
    assert models[1]["total_tokens"] == 450 and models[1]["token_share_pct"] == 23.1
    assert sum(m["token_share_pct"] for m in models) == pytest.approx(100, abs=0.1)
    assert models[0]["avg_tokens_per_sec"] == 100.0


def test_per_user_totals_and_top_model(usage, conversations):
    users = usage.get_usage_analytics("all")["users"]
    assert [u["username"] for u in users] == ["martin", "gabi", None]
    martin = users[0]
    assert martin["user_id"] == conversations["martin"] and martin["calls"] == 3 and martin["total_tokens"] == 1600
    assert martin["top_model"] == "model-a" and martin["last_active"].endswith("+00:00")
    assert users[1]["total_tokens"] == 300 and users[1]["top_model"] == "model-b"
    system = users[2]
    assert system["user_id"] is None and system["calls"] == 1 and system["total_tokens"] == 50


def test_heaviest_conversations_ordering(usage, conversations):
    convs = usage.get_usage_analytics("all")["conversations"]
    assert [c["conversation_id"] for c in convs] == [conversations["c1"], conversations["c3"], conversations["c2"], None]
    heaviest = convs[0]
    assert heaviest["calls"] == 2 and heaviest["total_tokens"] == 1500 and heaviest["username"] == "martin"
    assert heaviest["top_model"] == "model-a" and heaviest["avg_gpu_util_pct"] == 50.0 and heaviest["avg_latency_ms"] == 1500.0
    assert "title" in heaviest
    assert convs[1]["username"] == "gabi"
    assert convs[3]["username"] is None and convs[3]["total_tokens"] == 50
    # within 24h only c1
    assert [c["conversation_id"] for c in usage.get_usage_analytics("24h")["conversations"]] == [conversations["c1"]]


def test_heaviest_conversations_limited_to_50(db, conversations):
    for i in range(55):
        db.record_inference_usage(model="m", prompt_tokens=i + 1, completion_tokens=1, conversation_id=conversations["c1"])
        with db.get_connection() as conn:   # distinct conversation ids that do not exist
            conn.execute("UPDATE inference_usage SET conversation_id = ? WHERE conversation_id = ?",
                         (1000 + i, conversations["c1"]))
            conn.commit()
    assert len(db.get_usage_analytics("all")["conversations"]) == 50


def test_empty_analytics(db):
    data = db.get_usage_analytics("7d")
    assert data["summary"]["calls"] == 0 and data["summary"]["avg_latency_ms"] is None
    assert data["models"] == [] and data["users"] == [] and data["conversations"] == []


# ---- admin API and page ----

@pytest.fixture
def client(db):
    app = FastAPI()
    users = {"Bearer admin-jwt": "martin", "Bearer guest-jwt": "guest"}

    def fake_user(request: Request) -> str:
        name = users.get(request.headers.get("authorization", ""))
        if name is None:
            raise HTTPException(status_code=401, detail="Unauthorized")
        return name

    app.state.db = db
    manager = ClusterManager(db, renderer=StackRenderer())
    app.state.cluster = manager
    app.state.usage_analytics = UsageAnalytics(db, manager.get_gpu_utilization_pct)
    app.include_router(ClusterRouter(lambda: manager, fake_user).get_router())
    return TestClient(app)


ADMIN = {"Authorization": "Bearer admin-jwt"}
GUEST = {"Authorization": "Bearer guest-jwt"}


def test_analytics_api_admin_only_and_ranges(client, usage):
    assert client.get("/api/cluster/analytics").status_code == 401
    res = client.get("/api/cluster/analytics", headers=GUEST)
    assert res.status_code == 403 and res.json()["detail"] == "Admin access required"
    res = client.get("/api/cluster/analytics", headers=ADMIN)
    assert res.status_code == 200 and res.json()["range"] == "7d" and res.json()["summary"]["calls"] == 3
    for r in ("24h", "7d", "30d", "all"):
        assert client.get(f"/api/cluster/analytics?range={r}", headers=ADMIN).json()["range"] == r
    assert client.get("/api/cluster/analytics?range=all", headers=ADMIN).json()["summary"]["calls"] == 5
    bad = client.get("/api/cluster/analytics?range=1y", headers=ADMIN)
    assert bad.status_code == 400
    assert client.get("/api/cluster/analytics?range=1y", headers=GUEST).status_code == 403


def test_analytics_api_without_state_analytics_uses_db(db, usage):
    app = FastAPI()
    app.state.db = db
    manager = ClusterManager(db, renderer=StackRenderer())
    app.include_router(ClusterRouter(lambda: manager, lambda: "martin").get_router())
    res = TestClient(app).get("/api/cluster/analytics?range=all")
    assert res.status_code == 200 and res.json()["summary"]["calls"] == 5


def test_analytics_page_in_nav_and_valid_js(client, tmp_path):
    html = client.get("/analytics").text
    assert "<title>" in html and "Usage Analytics" in html
    nav = re.search(r'<nav id="siteNav".*?</nav>', html, re.S).group(0)
    labels = re.findall(r">([A-Za-z]+)</a>", nav)
    assert labels == ["Dashboard", "Cluster", "Logs", "Users", "Analytics", "Debug"]
    assert 'href="/analytics" class="active"' in nav
    for marker in ('id="anRanges"', 'data-range="24h"', 'data-range="all"', "Model Dominance", "Per-User Usage",
                   "Heaviest Conversations", "No inferences recorded in this time range yet."):
        assert marker in html
    assert ">Save<" not in html
    assert 'href="/analytics"' in client.get("/dashboard").text
    gjs = shutil.which("gjs")
    assert gjs, "gjs is needed for the JS syntax check"
    scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
    assert scripts
    for i, script in enumerate(scripts):
        path = tmp_path / f"analytics_{i}.js"
        path.write_text(script)
        check = subprocess.run(
            [gjs, "-c", "new Function(new TextDecoder().decode(imports.gi.GLib.file_get_contents('"
                 + str(path) + "')[1]));"],
            capture_output=True, text=True, timeout=20,
        )
        assert check.returncode == 0 and "SyntaxError" not in check.stderr, check.stderr


@pytest.mark.parametrize("page_class", [
    DashboardPage, ClusterPage, LogsPage, UsersPage, AnalyticsPage, DebugPage,
])
def test_manager_pages_reveal_nav_after_load(page_class):
    # The shell keeps #siteNav, #logoutBtn and #appContent hidden until the page calls
    # showApp(); analytics once missed that and stayed a black screen after login.
    html = page_class().render()
    page_script = html[:html.rindex("window.onHubLogin = window.onHubLogin ||")]
    calls = [line.strip() for line in page_script.splitlines()
             if "showApp();" in line and not line.strip().startswith("function ")]
    assert calls, page_class.__name__ + " never calls showApp()"


def test_chat_task_and_stream_telemetry_attribute_user_and_conversation(tmp_path):
    from app.common import ChatRequest
    from app.tasks.chat_task import ChatTask
    from app.utils.db import ChatDB
    from app.utils.infrastructure import Infrastructure
    from app.utils.llm_telemetry import get_llm_telemetry

    db = ChatDB(str(tmp_path / "chat.db"))
    user_id = db.create_user("martin", "hash")
    contact_id = db.create_contact(user_id, "Ada")
    conversation_id = db.create_conversation(user_id, contact_id)
    db.add_message(conversation_id, "user", "hello", "martin")

    analytics = UsageAnalytics(db)
    telemetry = get_llm_telemetry()
    analytics.start()
    try:
        captured = {}
        class FakeInfra:
            def chat(self, **kwargs):
                captured.update(kwargs)
                return "stream-1"

        req = ChatRequest(contact_id=contact_id, conversation_id=conversation_id, role="user", content="hello", name="martin", temperature=0.7)
        task = ChatTask(req, db, FakeInfra(), callback=lambda _msg: None)
        task._user_id = user_id
        task.execute()
        assert captured["conversation_id"] == conversation_id
        assert captured["user_id"] == user_id

        # Verify Infrastructure stream telemetry forwards conversation_id and user_id into UsageAnalytics
        infra = object.__new__(Infrastructure)
        infra._stream_telemetry = {}
        infra._begin_stream_telemetry("s-42", "llm", conversation_id, user_id)
        infra._end_stream_telemetry("s-42", {"model": "qwen", "prompt_tokens": 120, "completion_tokens": 45})

        report = analytics.get_analytics("7d")
        by_user = {row["username"]: row for row in report["users"]}
        assert "martin" in by_user
        assert by_user["martin"]["calls"] == 1
        assert by_user["martin"]["total_tokens"] == 165
        assert report["conversations"][0]["conversation_id"] == conversation_id
        assert report["conversations"][0]["username"] == "martin"
    finally:
        with telemetry._lock:
            if analytics.record_inference in telemetry._listeners:
                telemetry._listeners.remove(analytics.record_inference)
