"""Per-host GPU, CPU and RAM utilization over time (Analytics page mini graphs under the per-host bars)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from app.cluster import ClusterManager, ClusterRouter, StackRenderer
from app.cluster.analytics_page import AnalyticsPage
from app.cluster.web_i18n import SUPPORTED_LANGUAGES
from app.utils.db import ChatDB
from app.utils.usage_analytics import UsageAnalytics

LOCALES = Path(__file__).resolve().parents[1] / "app" / "cluster" / "locales"
NOW = datetime(2026, 12, 28, 12, 0, 30, tzinfo=timezone.utc)


def _at(minutes: float) -> str:
    return (NOW - timedelta(minutes=minutes)).isoformat(timespec="seconds")


DEVBOX = {"node_id": "gpu-1", "hostname": "devbox"}
GATEWAY = {"node_id": "gw-1", "hostname": "rueckgrat.gateway"}


def _sample(db, minutes, hosts):
    usage_id = db.record_inference_usage(model="m", prompt_tokens=1, completion_tokens=1, created_at=_at(minutes))
    db.record_inference_usage_hosts(usage_id, hosts)


@pytest.fixture
def db(tmp_path):
    db = ChatDB(str(tmp_path / "history.db"))
    db.create_user("martin", "x")
    db.create_user("guest", "x")
    db.set_user_admin("guest", False)
    # 5 and 5.05 minutes ago fall in the same 1-minute bucket; 30 min ago is inside 1 h; 90 min inside 6 h;
    # 1500 min (25 h) is outside every window
    _sample(db, 5.1, [dict(DEVBOX, gpu_util_pct=50, cpu_util_pct=10, ram_util_pct=30),
                    dict(GATEWAY, ram_util_pct=4)])
    _sample(db, 5.3, [dict(DEVBOX, gpu_util_pct=70, cpu_util_pct=20, ram_util_pct=32),
                      dict(GATEWAY, ram_util_pct=6)])
    _sample(db, 30, [dict(DEVBOX, gpu_util_pct=20, cpu_util_pct=5, ram_util_pct=30),
                     dict(GATEWAY, ram_util_pct=4)])
    _sample(db, 90, [dict(DEVBOX, gpu_util_pct=90, cpu_util_pct=40, ram_util_pct=50)])
    _sample(db, 1500, [dict(DEVBOX, gpu_util_pct=1, cpu_util_pct=1, ram_util_pct=1)])
    return db


def _values(series):
    return [v for v in series if v is not None]


def _host(history, node_id):
    return next(h for h in history["hosts"] if h["node_id"] == node_id)


def test_bucket_sizes_and_counts_per_window(db):
    expected = {1: (60, 60), 6: (300, 72), 12: (600, 72), 24: (900, 96)}
    for hours, (bucket, count) in expected.items():
        history = db.get_host_utilization_history(hours, now=NOW)
        assert history["hours"] == hours and history["bucket_seconds"] == bucket
        assert len(history["buckets"]) == count
        assert all(len(h[m]) == count for h in history["hosts"] for m in ("gpu", "cpu", "ram"))
        end = datetime.fromisoformat(history["end"])
        first = datetime.fromisoformat(history["buckets"][0])
        assert end == NOW and end - first == timedelta(seconds=bucket * count)
        assert end - first >= timedelta(hours=hours)


def test_hours_are_clamped_to_1_and_24(db):
    assert db.get_host_utilization_history(0.25, now=NOW)["hours"] == 1
    assert db.get_host_utilization_history(0, now=NOW)["bucket_seconds"] == 60
    assert db.get_host_utilization_history(-5, now=NOW)["hours"] == 1
    big = db.get_host_utilization_history(48, now=NOW)
    assert big["hours"] == 24 and big["bucket_seconds"] == 900 and len(big["buckets"]) == 96
    assert db.get_host_utilization_history("junk", now=NOW)["hours"] == 1
    assert db.get_host_utilization_history(None, now=NOW)["hours"] == 1
    assert ChatDB.host_history_bucket_seconds(3) == 300 and ChatDB.host_history_bucket_seconds(8) == 600


def test_bucket_averages_gaps_and_window_exclusion(db):
    one = db.get_host_utilization_history(1, now=NOW)
    devbox = _host(one, "gpu-1")
    assert devbox["hostname"] == "devbox"
    assert sorted(_values(devbox["gpu"])) == [20.0, 60.0]        # 50 and 70 averaged in one bucket
    assert sorted(_values(devbox["cpu"])) == [5.0, 15.0]
    assert devbox["gpu_samples"] == 3                              # the 90 min sample is outside 1 h
    assert devbox["gpu"].count(None) == len(devbox["gpu"]) - 2     # gaps stay None, never 0
    assert 0 not in devbox["gpu"] and 0.0 not in devbox["gpu"]

    day = db.get_host_utilization_history(24, now=NOW)
    devbox = _host(day, "gpu-1")
    assert sorted(_values(devbox["gpu"])) == [20.0, 60.0, 90.0]    # 25 h old sample excluded
    assert devbox["gpu_samples"] == 4


def test_multiple_hosts_and_host_without_gpu(db):
    history = db.get_host_utilization_history(6, now=NOW)
    assert [h["hostname"] for h in history["hosts"]] == ["devbox", "rueckgrat.gateway"]
    gateway = _host(history, "gw-1")
    assert gateway["has_gpu"] is False and gateway["gpu_samples"] == 0
    assert _values(gateway["gpu"]) == [] and _values(gateway["cpu"]) == []
    assert sorted(_values(gateway["ram"])) == [4.0, 5.0]
    assert _host(history, "gpu-1")["has_gpu"] is True


def test_empty_history(tmp_path):
    empty = ChatDB(str(tmp_path / "empty.db"))
    history = empty.get_host_utilization_history(24, now=NOW)
    assert history["hosts"] == [] and len(history["buckets"]) == 96


def test_latest_hostname_wins(db):
    _sample(db, 2, [{"node_id": "gpu-1", "hostname": "devbox-renamed", "cpu_util_pct": 1}])
    assert _host(db.get_host_utilization_history(1, now=NOW), "gpu-1")["hostname"] == "devbox-renamed"


ADMIN = {"Authorization": "Bearer admin-jwt"}
GUEST = {"Authorization": "Bearer guest-jwt"}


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
    app.state.usage_analytics = UsageAnalytics(db)
    app.include_router(ClusterRouter(lambda: manager, fake_user).get_router())
    return TestClient(app)


def test_history_api_admin_only_default_and_clamping(client):
    assert client.get("/api/cluster/analytics/hosts").status_code == 401
    assert client.get("/api/cluster/analytics/hosts", headers=GUEST).status_code == 403
    res = client.get("/api/cluster/analytics/hosts", headers=ADMIN)
    assert res.status_code == 200
    data = res.json()
    assert data["hours"] == 1 and data["bucket_seconds"] == 60 and len(data["buckets"]) == 60
    for hours, bucket in ((6, 300), (12, 600), (24, 900)):
        data = client.get(f"/api/cluster/analytics/hosts?hours={hours}", headers=ADMIN).json()
        assert data["hours"] == hours and data["bucket_seconds"] == bucket
    assert client.get("/api/cluster/analytics/hosts?hours=100", headers=ADMIN).json()["hours"] == 24
    assert client.get("/api/cluster/analytics/hosts?hours=0", headers=ADMIN).json()["hours"] == 1
    assert client.get("/api/cluster/analytics/hosts?hours=abc", headers=ADMIN).status_code == 422
    # the existing analytics response is unchanged
    assert "host_history" not in client.get("/api/cluster/analytics", headers=ADMIN).json()


def test_page_has_window_selector_and_inline_graphs(client, tmp_path):
    html = client.get("/analytics").text
    for marker in ('id="anHostRanges"', 'data-hours="1"', 'data-hours="6"', 'data-hours="12"', 'data-hours="24"',
                   "/api/cluster/analytics/hosts?hours=", "function anSpark(", "anMetricCell(", "<title>"):
        assert marker in html, marker
    assert 'id="anHostCharts"' not in html            # graphs sit under the bars, not in separate charts
    assert ">Save<" not in html
    head = html[html.index('id="analyticsHosts"'):html.index('id="anHosts"')]
    assert 'id="anHostRanges"' in head                # selector in the Per-Host Utilization header
    scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
    gjs = shutil.which("gjs")
    if gjs:
        for i, script in enumerate(scripts):
            path = tmp_path / f"history_{i}.js"
            path.write_text(script)
            check = subprocess.run(
                [gjs, "-c", "new Function(new TextDecoder().decode(imports.gi.GLib.file_get_contents('"
                     + str(path) + "')[1]));"],
                capture_output=True, text=True, timeout=20,
            )
            assert check.returncode == 0 and "SyntaxError" not in check.stderr, check.stderr


def test_new_strings_translated_in_all_locales():
    keys = ["analytics.host_window", "analytics.history_none", "analytics.history_tip", "analytics.history_tip_none", "analytics.util_now", "analytics.util_avg"]
    en = json.loads((LOCALES / "en.json").read_text(encoding="utf-8"))
    source = Path(AnalyticsPage.__module__.replace(".", "/") + ".py")
    page = (LOCALES.parent / "analytics_page.py").read_text(encoding="utf-8")
    for key in keys:
        assert key in page
    for code in SUPPORTED_LANGUAGES:
        cat = json.loads((LOCALES / f"{code}.json").read_text(encoding="utf-8"))
        for key in keys:
            assert cat.get(key, "").strip(), f"{code} lacks {key}"
            for placeholder in re.findall(r"\{\w+\}", en[key]):
                assert placeholder in cat[key], f"{code} {key} lacks {placeholder}"
        if code != "en":
            assert cat["analytics.host_window"] != en["analytics.host_window"]
    for lang in ("de", "fr", "hi"):
        rendered = AnalyticsPage().render(lang=lang)
        assert "{{i18n:" not in rendered
        assert json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))["analytics.host_window"] in rendered
