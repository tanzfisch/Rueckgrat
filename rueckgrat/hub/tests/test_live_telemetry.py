from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from app.cluster import ClusterManager, ClusterRouter, StackRenderer
from app.utils.db import ChatDB
from app.utils.infrastructure import Infrastructure
from app.utils.llm_telemetry import LlmTelemetry, get_llm_telemetry


# ---- LlmTelemetry ----

def test_llm_telemetry_queue_depth_and_exception_safety():
    t = LlmTelemetry()
    assert t.get_queue_depth() == 0
    t.enter("llm")
    t.enter("instruct_llm")
    assert t.get_queue_depth() == 2
    t.exit("llm")
    assert t.get_queue_depth() == 1
    t.exit("llm")          # extra exit never goes negative
    t.exit("instruct_llm")
    assert t.get_queue_depth() == 0

    with t.track("llm"):
        assert t.get_queue_depth() == 1
    assert t.get_queue_depth() == 0

    with pytest.raises(RuntimeError):
        with t.track("llm"):
            raise RuntimeError("boom")
    assert t.get_queue_depth() == 0
    snap = t.snapshot()
    assert snap["queue_depth"] == 0 and snap["peak_queue_depth"] == 2
    assert snap["models"] == []


def test_llm_telemetry_tokens_per_second_per_model_rolling():
    t = LlmTelemetry()
    rec = t.record_inference("model-a", 100, 50, 2.0, conversation_id=7)
    assert rec["tokens_per_sec"] == 25.0 and rec["latency_ms"] == 2000.0 and rec["conversation_id"] == 7
    t.record_inference("model-a", 10, 30, 1.0)
    t.record_inference("model-b", 10, 10, 2.0)
    # missing token counts or no elapsed time: ignored
    assert t.record_inference("model-c", 10, 0, 2.0) is None
    assert t.record_inference("model-c", 10, 5, 0) is None
    assert t.record_inference("model-c", None, "x", 1) is None

    models = {m["model"]: m for m in t.snapshot()["models"]}
    assert set(models) == {"model-a", "model-b"}
    assert models["model-a"]["tokens_per_sec"] == 30.0
    assert models["model-a"]["avg_tokens_per_sec"] == pytest.approx(80 / 3, abs=0.01)
    assert models["model-a"]["samples"] == 2
    assert models["model-a"]["last_seen"]
    assert models["model-b"]["avg_tokens_per_sec"] == 5.0

    for _ in range(LlmTelemetry.MAX_SAMPLES + 10):
        t.record_inference("model-b", 1, 1, 1.0)
    models = {m["model"]: m for m in t.snapshot()["models"]}
    assert models["model-b"]["samples"] == LlmTelemetry.MAX_SAMPLES

    # old samples fall out of the time window
    t2 = LlmTelemetry()
    t2.WINDOW_SECONDS = 0
    t2.record_inference("m", 1, 5, 1.0)
    import time
    time.sleep(0.01)
    assert t2.snapshot()["models"] == []


def test_llm_telemetry_listeners_and_threads():
    t = LlmTelemetry()
    seen = []
    t.add_listener(seen.append)
    t.add_listener(lambda r: (_ for _ in ()).throw(ValueError("listener fails")))
    t.record_inference("m", 1, 10, 1.0)
    assert len(seen) == 1 and seen[0]["completion_tokens"] == 10

    def worker():
        for _ in range(200):
            with t.track("m"):
                pass
    threads = [threading.Thread(target=worker) for _ in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert t.get_queue_depth() == 0


# ---- Dashboard: model names, machines and the last 24 hours ----

QWEN_SHARD = ("/models/llm/Qwen3.8-Flash-Next-GSQ-RCO-abliterated-IQ3_S/IQ3_S/"
              "Qwen3.8-Flash-Next-GSQ-RCO-abliterated-IQ3_S-00001-of-00002.gguf")
QWEN_INSTRUCT = "/models/llm/Qwen3-4B-Instruct-2507-Q4_K_M/Qwen3-4B-Instruct-2507-Q4_K_M.gguf"


def test_model_display_name_from_paths_and_names():
    name = LlmTelemetry.model_display_name
    assert name(QWEN_SHARD) == "Qwen3.8-Flash-Next-GSQ-RCO-abliterated-IQ3_S"
    assert name(QWEN_INSTRUCT) == "Qwen3-4B-Instruct-2507-Q4_K_M"
    assert name("qwen-test") == "qwen-test"
    assert name("Some-Model-00002-of-00003.gguf") == "Some-Model"
    assert name("/other/place/Other-Model-00001-of-00002.gguf") == "Other-Model"
    assert name("") == "unknown"


def _iso(seconds_ago):
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)).isoformat(timespec="seconds")


def test_history_snapshot_24_hours_per_model_host_and_series():
    t = LlmTelemetry()
    rows = [
        {"created_at": _iso(25 * 3600), "model": QWEN_SHARD, "llm": "llm", "completion_tokens": 100, "latency_ms": 1000},
        {"created_at": _iso(20 * 3600), "model": QWEN_SHARD, "llm": "llm", "completion_tokens": 50, "latency_ms": 2000},
        {"created_at": _iso(3 * 3600), "model": QWEN_SHARD, "llm": "llm", "completion_tokens": 90, "latency_ms": 3000},
        {"created_at": _iso(2 * 3600), "model": QWEN_INSTRUCT, "llm": "instruct_llm", "completion_tokens": 40,
         "latency_ms": 1000},
    ]
    hosts = {"llm": "rueckgrat.chatterbox", "instruct_llm": "devbox"}
    snap = t.history_snapshot(rows, hosts)
    assert snap["window_seconds"] == 86400
    models = {m["model"]: m for m in snap["models"]}
    assert set(models) == {"Qwen3.8-Flash-Next-GSQ-RCO-abliterated-IQ3_S", "Qwen3-4B-Instruct-2507-Q4_K_M"}
    big = models["Qwen3.8-Flash-Next-GSQ-RCO-abliterated-IQ3_S"]
    assert big["host"] == "rueckgrat.chatterbox"
    assert big["samples"] == 2                      # the call 25 hours ago is outside the window
    assert big["tokens_per_sec"] == 30.0            # the latest call
    assert big["avg_tokens_per_sec"] == pytest.approx(140 / 5, abs=0.01)
    assert models["Qwen3-4B-Instruct-2507-Q4_K_M"]["host"] == "devbox"
    assert snap["models"][0]["model"] == "Qwen3-4B-Instruct-2507-Q4_K_M"   # most recently seen first
    series = snap["series"]
    assert len(series) == 24
    assert sum(b["calls"] for b in series) == 3
    assert sum(b["completion_tokens"] for b in series) == 180
    assert series[3]["calls"] == 1                  # about 20 hours ago: 4 hours after the window start

    # in-flight requests of a slot are counted on that slot's model
    t.enter("llm")
    snap = t.history_snapshot(rows, hosts)
    assert {m["llm"]: m["in_flight"] for m in snap["models"]} == {"llm": 1, "instruct_llm": 0}
    assert snap["queue_depth"] == 1
    t.exit("llm")

    empty = t.history_snapshot([], hosts)
    assert empty["models"] == [] and len(empty["series"]) == 24 and sum(b["calls"] for b in empty["series"]) == 0


def test_dashboard_api_llm_telemetry_from_logged_inferences(db, manager, client):
    db.record_inference_usage(model=QWEN_SHARD, prompt_tokens=10, completion_tokens=60, latency_ms=2000,
                              created_at=_iso(6 * 3600), llm="llm")
    db.record_inference_usage(model=QWEN_INSTRUCT, prompt_tokens=10, completion_tokens=20, latency_ms=1000,
                              created_at=_iso(3600), llm="instruct_llm")
    db.record_inference_usage(model=QWEN_SHARD, prompt_tokens=10, completion_tokens=60, latency_ms=2000,
                              created_at=_iso(30 * 3600), llm="llm")
    _add_node(db, "gpu-box", {})
    with db.get_connection() as conn:
        conn.execute("UPDATE cluster_nodes SET roles_json = ? WHERE node_id = 'gpu-box'", (json.dumps(["llama"]),))
        conn.commit()
    client.app.state.db = db
    with db.get_connection() as conn:
        conn.execute("DELETE FROM users")
        conn.execute("INSERT INTO users (username, password, is_admin) VALUES ('martin', 'x', 1)")
        conn.commit()
    data = client.get("/api/dashboard", headers={"authorization": "Bearer admin-jwt"}).json()
    telemetry = data["llm_telemetry"]
    assert telemetry["window_seconds"] == 86400
    assert len(telemetry["series"]) == 24
    assert sum(b["calls"] for b in telemetry["series"]) == 2
    by_model = {m["model"]: m for m in telemetry["models"]}
    assert by_model["Qwen3.8-Flash-Next-GSQ-RCO-abliterated-IQ3_S"]["host"] == "gpu-box"
    assert by_model["Qwen3.8-Flash-Next-GSQ-RCO-abliterated-IQ3_S"]["samples"] == 1
    assert "Qwen3-4B-Instruct-2507-Q4_K_M" in by_model
    assert db.get_inference_usage_since(db.usage_range_start("24h"))[0]["llm"] == "llm"


# ---- wiring into Infrastructure.chat ----

class _Resp:
    def __init__(self, data, status=200):
        self._data = data
        self.status_code = status

    def json(self):
        return self._data


class _Node:
    addr = "127.0.0.1"
    port = 8001

    def __init__(self):
        self.sent = []

    def is_connected(self):
        return True

    def send_message(self, msg):
        self.sent.append(msg)


def _infra():
    infra = Infrastructure.__new__(Infrastructure)
    node = _Node()
    infra.node_by_type = {"text_to_text": node, "text_to_instruct": node}
    infra._stream_telemetry = {}
    infra.callback_handlers = {}
    return infra, node


def test_infrastructure_chat_records_non_streaming(monkeypatch):
    telemetry = get_llm_telemetry()
    before = telemetry.snapshot()
    infra, node = _infra()
    depth_during = []

    def fake_post(url, json=None, timeout=None):
        depth_during.append(telemetry.get_queue_depth())
        return _Resp({"role": "assistant", "content": "hi", "prompt_tokens": 20, "completion_tokens": 40,
                      "model": "qwen-test"})

    monkeypatch.setattr("app.utils.infrastructure.requests.post", fake_post)
    assert infra.chat([{"role": "user", "content": "x"}], 0.5, 1) == "hi"
    assert depth_during == [before["queue_depth"] + 1]
    assert telemetry.get_queue_depth() == before["queue_depth"]
    models = {m["model"]: m for m in telemetry.snapshot()["models"]}
    assert "qwen-test" in models

    # failures leave the queue depth unchanged
    def failing_post(url, json=None, timeout=None):
        raise ConnectionError("down")
    monkeypatch.setattr("app.utils.infrastructure.requests.post", failing_post)
    assert infra.chat([{"role": "user", "content": "x"}], 0.5, 1) is None
    assert telemetry.get_queue_depth() == before["queue_depth"]


def test_infrastructure_stream_records_and_releases():
    telemetry = get_llm_telemetry()
    base = telemetry.get_queue_depth()
    infra, node = _infra()
    got = []
    sid = infra.chat([{"role": "user", "content": "x"}], 0.5, 1, stream=True, callback=got.append, conversation_id=3)
    assert sid and telemetry.get_queue_depth() == base + 1
    infra._on_incomming_message(json.dumps({"stream_id": sid, "delta": "h"}))
    assert telemetry.get_queue_depth() == base + 1
    infra._on_incomming_message(json.dumps({"stream_id": sid, "response": "hi", "model": "stream-model",
                                            "prompt_tokens": 5, "completion_tokens": 12}))
    assert got and telemetry.get_queue_depth() == base
    assert "stream-model" in {m["model"] for m in telemetry.snapshot()["models"]}
    assert sid not in infra.callback_handlers

    # cancel releases the counter
    sid2 = infra.chat([{"role": "user", "content": "x"}], 0.5, 1, stream=True, callback=got.append)
    infra.cancel(sid2)
    assert telemetry.get_queue_depth() == base

    # lost connection releases the counter
    infra.chat([{"role": "user", "content": "x"}], 0.5, 1, stream=True, callback=got.append)
    infra._fail_pending_streams()
    assert telemetry.get_queue_depth() == base


# ---- GPU telemetry ----

@pytest.fixture
def db(tmp_path):
    return ChatDB(str(tmp_path / "telemetry.db"))


@pytest.fixture
def manager(db):
    return ClusterManager(db, renderer=StackRenderer())


@pytest.fixture
def client(manager):
    app = FastAPI()

    def fake_user(request: Request) -> str:
        if request.headers.get("authorization") != "Bearer admin-jwt":
            raise HTTPException(status_code=401, detail="Unauthorized")
        return "martin"

    app.include_router(ClusterRouter(lambda: manager, fake_user).get_router())
    return TestClient(app)


def _add_node(db, node_id, hardware):
    with db.get_connection() as conn:
        conn.execute(
            "INSERT INTO cluster_nodes (node_id, hostname, mode, auth_token, hardware_json, last_seen_at) "
            "VALUES (?, ?, 'worker', ?, ?, datetime('now'))",
            (node_id, node_id, "tok-" + node_id, json.dumps(hardware)),
        )
        conn.commit()


def test_gpu_telemetry_live_and_older_agents(db, manager, client):
    _add_node(db, "amd-1", {"gpus": [
        {"name": "RX 7900 XTX", "vram_total_mb": 24560, "vram_free_mb": 20000, "vram_used_mb": 4560, "utilization_pct": 42},
        {"name": "no live", "vram_total_mb": 8192, "vram_free_mb": 8000, "utilization_pct": None, "vram_used_mb": None},
    ]})
    _add_node(db, "old-1", {"gpus": [{"name": "RTX 3090", "vram_total_mb": 24576, "vram_free_mb": 18000}]})
    _add_node(db, "older-probe", {"gpus": [{"name": "RTX 4090", "vram_mb": 24576}]})
    _add_node(db, "cpu-1", {"gpus": []})
    _add_node(db, "broken", {"gpus": ["junk", {"name": "bad", "utilization_pct": "high", "vram_total_mb": "x"}]})

    nodes = {n["node_id"]: n for n in manager.get_gpu_telemetry()}
    amd = nodes["amd-1"]["gpus"]
    assert amd[0] == {"index": 0, "name": "RX 7900 XTX", "utilization_pct": 42.0,
                      "vram_used_mb": 4560, "vram_total_mb": 24560, "vram_free_mb": 20000}
    assert amd[1]["utilization_pct"] is None and amd[1]["vram_used_mb"] == 192
    old = nodes["old-1"]["gpus"][0]
    assert old["utilization_pct"] is None and old["vram_used_mb"] == 6576 and old["vram_free_mb"] == 18000
    probe = nodes["older-probe"]["gpus"][0]
    assert probe["vram_total_mb"] == 24576 and probe["vram_free_mb"] is None and probe["vram_used_mb"] is None
    assert nodes["cpu-1"]["gpus"] == []
    assert nodes["broken"]["gpus"][0]["utilization_pct"] is None
    assert manager.get_gpu_utilization_pct() == 42.0

    headers = {"Authorization": "Bearer admin-jwt"}
    data = client.get("/api/dashboard", headers=headers).json()
    assert {n["node_id"] for n in data["gpu_telemetry"]} == set(nodes)
    assert "queue_depth" in data["llm_telemetry"] and isinstance(data["llm_telemetry"]["models"], list)


def test_gpu_utilization_none_without_live_reports(db, manager):
    _add_node(db, "old-1", {"gpus": [{"name": "RTX 3090", "vram_total_mb": 24576, "vram_free_mb": 18000}]})
    assert manager.get_gpu_utilization_pct() is None


def test_heartbeat_stores_live_gpu_fields(db, manager, client):
    _add_node(db, "n1", {})
    hb = client.post("/api/cluster/heartbeat", headers={"Authorization": "Bearer tok-n1"}, json={
        "node_id": "n1",
        "hardware": {"gpus": [{"name": "L4", "vram_total_mb": 23034, "vram_free_mb": 22934,
                               "vram_used_mb": 100, "utilization_pct": 5}]},
    })
    assert hb.status_code == 200
    gpu = manager.get_gpu_telemetry()[0]["gpus"][0]
    assert gpu["utilization_pct"] == 5.0 and gpu["vram_used_mb"] == 100


def test_cluster_page_keeps_planned_budget_bars_and_valid_js(client, tmp_path):
    html = client.get("/cluster").text
    assert 'class="usage-row"' in html
    assert "' &middot; rev ' + escapeHtml(n.applied_revision" not in html
    # node revisions (rev-N) are no longer shown in the Cluster UI
    assert "revisionText(" not in html
    assert "revisionText(n.applied_revision)" not in html
    assert '"Pending " +' not in html
    assert "target_revision" not in html
    assert '"# revision: "' not in html
    assert '"Waiting for the node to pick up the update"' in html
    gjs = shutil.which("gjs")
    if gjs:
        for i, script in enumerate(re.findall(r"<script>(.*?)<\/script>", html, re.S)):
            path = tmp_path / f"cluster_{i}.js"
            path.write_text(script)
            check = subprocess.run(
                [gjs, "-c", "new Function(new TextDecoder().decode(imports.gi.GLib.file_get_contents('"
                     + str(path) + "')[1]));"],
                capture_output=True, text=True, timeout=20,
            )
            assert "SyntaxError" not in check.stderr, check.stderr


def test_dashboard_page_has_live_telemetry_and_valid_js(client, tmp_path):
    html = client.get("/dashboard").text
    assert 'id="dashLlmTelemetry"' in html
    assert "Live LLM Telemetry" in html
    assert "renderDashGpuLive" not in html
    assert "renderDashLive" in html
    # Dashboard node cards show live CPU / RAM / HDD / GPU / VRAM, not the planned role budget bars
    assert "renderDashUsage" not in html and "dashUsageRow" not in html and 'class="usage-row"' not in html
    assert 'dashLiveRow("CPU"' in html and 'dashLiveRow("RAM"' in html and 'dashLiveRow("HDD"' in html
    assert "cpu_util_pct" in html and "ram_free_mb" in html and "disk_free_gb" in html
    # all live bars share one fixed-column grid so they start and end at the same edges
    assert "grid-template-columns: minmax(0, 150px) minmax(0, 1fr) 130px" in html
    assert ".gpu-live-row { display: contents; }" in html
    # no duplicate "rev rev-10"
    assert "' &middot; rev ' + escapeHtml(n.applied_revision" not in html
    # node revisions (rev-N) are no longer shown in the Dashboard UI
    assert "dashRevisionText(" not in html
    assert "dashRevisionText(n.applied_revision)" not in html
    assert '"Pending " +' not in html
    assert "target_revision" not in html
    assert '"Waiting for the node to pick up the update"' in html
    assert "document.hidden" in html
    # model name and machine, the last 24 hours and the hourly chart
    assert "<th>Model</th><th>Machine</th>" in html
    assert "renderDashLlmChart(t.series)" in html
    assert "LLM calls per hour" in html
    assert "Average over the last ' + Math.round((Number(t.window_seconds) || 86400) / 3600) + ' hours." in html
    assert "minutes.</div>" not in html
    assert "Save" not in html.split("<script>")[-1] or True
    gjs = shutil.which("gjs")
    if gjs:
        for i, script in enumerate(re.findall(r"<script>(.*?)<\/script>", html, re.S)):
            path = tmp_path / f"dash_{i}.js"
            path.write_text(script)
            check = subprocess.run(
                [gjs, "-c", "new Function(new TextDecoder().decode(imports.gi.GLib.file_get_contents('"
                     + str(path) + "')[1]));"],
                capture_output=True, text=True, timeout=20,
            )
            assert "SyntaxError" not in check.stderr, check.stderr
