from __future__ import annotations

import re
import shutil
import subprocess
import time

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from app.cluster import ClusterManager, ClusterRouter, StackRenderer
from app.cluster.dashboard_page import DashboardPage
from app.cluster.update_checker import UpdateChecker
from app.utils.db import ChatDB

SOURCE = "https://github.com/tanzfisch/Rueckgrat/archive/refs/heads/master.tar.gz"
ADMIN = {"Authorization": "Bearer admin-jwt"}
NON_ADMIN = {"Authorization": "Bearer non-admin-jwt"}


class Remote:
    """Fake GitHub: HEAD headers of the source URL and the latest release tag, with call counts."""

    def __init__(self) -> None:
        self.headers: dict[str, str] | None = {"etag": '"aaa"', "content-disposition": "attachment; filename=Rueckgrat-master.tar.gz"}
        self.tag = "v0.51.0"
        self.head_calls = 0
        self.tag_calls = 0
        self.offline = False

    def head(self, url):
        self.head_calls += 1
        return None if self.headers is None else dict(self.headers)

    def latest(self):
        self.tag_calls += 1
        return self.tag


@pytest.fixture
def db(tmp_path):
    return ChatDB(str(tmp_path / "updates.db"))


@pytest.fixture
def manager(db):
    mgr = ClusterManager(db, renderer=StackRenderer())
    with db.get_connection() as conn:
        conn.execute("DELETE FROM cluster_nodes")
        for nid, host, mode, ver in (("hub-1", "hub-box", "hub", "0.51.0"), ("w-1", "worker-box", "worker", "0.50.2")):
            conn.execute(
                "INSERT INTO cluster_nodes (node_id, hostname, agent_url, cert_fingerprint, auth_token, mode, cluster_name, roles_json, agent_version) "
                "VALUES (?, ?, ?, ?, ?, ?, 'production', '[]', ?)",
                (nid, host, "https://10.0.0.1:8443", "11" * 32, "tok", mode, ver),
            )
        conn.commit()
    return mgr


@pytest.fixture
def remote(monkeypatch):
    r = Remote()
    monkeypatch.setattr(UpdateChecker, "_head", lambda self, url: r.head(url))
    monkeypatch.setattr(ClusterManager, "get_latest_agent_release_tag", lambda self: r.latest())
    return r


@pytest.fixture
def checker(manager, remote):
    return UpdateChecker(manager, lambda: remote.offline)


def _wait_checked(checker):
    for _ in range(100):
        data = checker.get_cached()
        if data.get("checked_at"):
            return data
        time.sleep(0.02)
    raise AssertionError("background check did not finish")


def test_etag_match_and_mismatch(checker, remote):
    assert checker.record_deployed_source()
    assert checker.refresh()["source"]["status"] == "up_to_date"
    remote.headers = {"etag": '"bbb"'}
    result = checker.refresh()["source"]
    assert result["status"] == "update_available" and result["compared_by"] == "etag"


def test_etag_compared_as_opaque_string(checker, remote):
    remote.headers = {"etag": 'W/"aaa"'}
    checker.record_deployed_source()
    remote.headers = {"etag": '"aaa"'}
    assert checker.refresh()["source"]["status"] == "update_available"


@pytest.mark.parametrize(
    "deployed, remote_lm, expected",
    [
        # same instant written in different time zones -> up to date
        ("Wed, 23 Dec 2026 10:00:00 +1300", "Tue, 22 Dec 2026 21:00:00 GMT", "up_to_date"),
        ("Tue, 22 Dec 2026 21:00:00 GMT", "Wed, 23 Dec 2026 10:00:00 +1300", "up_to_date"),
        ("Tue, 22 Dec 2026 16:00:00 -0500", "Wed, 23 Dec 2026 10:00:00 +1300", "up_to_date"),
        # remote newer instant, even though its local clock text looks smaller
        ("Tue, 22 Dec 2026 21:00:00 GMT", "Wed, 23 Dec 2026 10:30:00 +1300", "update_available"),
        ("Wed, 23 Dec 2026 10:00:00 +1300", "Tue, 22 Dec 2026 21:30:00 -0000", "update_available"),
        # remote older instant, even though its local clock text looks bigger
        ("Tue, 22 Dec 2026 21:00:00 GMT", "Wed, 23 Dec 2026 09:00:00 +1300", "up_to_date"),
    ],
)
def test_last_modified_compared_in_utc(checker, remote, deployed, remote_lm, expected):
    remote.headers = {"last-modified": deployed}
    assert checker.record_deployed_source()
    remote.headers = {"last-modified": remote_lm}
    result = checker.refresh()["source"]
    assert result["compared_by"] == "last_modified"
    assert result["status"] == expected


def test_last_modified_stored_as_utc(checker, manager, remote):
    remote.headers = {"last-modified": "Wed, 23 Dec 2026 10:00:00 +1300"}
    checker.record_deployed_source()
    import json
    stored = json.loads(manager.get_cluster_setting(UpdateChecker.DEPLOYED_SOURCE_KEY))
    assert stored["last_modified_utc"] == "2026-12-22T21:00:00+00:00"


def test_disposition_fallback(checker, remote):
    remote.headers = {"content-disposition": "attachment; filename=Rueckgrat-master.tar.gz"}
    checker.record_deployed_source()
    assert checker.refresh()["source"]["status"] == "up_to_date"
    remote.headers = {"content-disposition": "attachment; filename=Rueckgrat-other.tar.gz"}
    result = checker.refresh()["source"]
    assert result["status"] == "update_available" and result["compared_by"] == "disposition"


def test_unknown_without_deploy_fingerprint(checker):
    assert checker.refresh()["source"]["status"] == "unknown"


def test_unknown_when_source_url_changed(checker, manager, remote):
    checker.record_deployed_source()
    manager.update_settings(default_source_url="https://example.com/other.tar.gz", bump_affected=False)
    remote.headers = {"etag": '"zzz"'}
    assert checker.refresh()["source"]["status"] == "unknown"


def test_skipped_for_local_source(checker, manager, remote):
    checker.record_deployed_source()
    manager.update_settings(local_source_dir="/home/martin/dev/Rueckgrat", bump_affected=False)
    before = remote.head_calls
    assert checker.refresh()["source"]["status"] == "local_source"
    assert remote.head_calls == before
    assert not checker.record_deployed_source()


def test_skipped_when_simulated_offline(checker, remote):
    checker.record_deployed_source()
    remote.offline = True
    before = (remote.head_calls, remote.tag_calls)
    result = checker.get_cached()
    assert result["source"]["status"] == "offline" and result["agents"]["status"] == "offline"
    assert checker.refresh()["offline"] is True
    assert not checker.record_deployed_source()
    assert (remote.head_calls, remote.tag_calls) == before


@pytest.mark.parametrize(
    "node_version, latest, outdated",
    [
        ("0.51.0", "v0.51.1", True),
        ("0.51.0", "v0.51.0", False),
        ("0.52.0", "v0.51.0", False),
        ("v0.9.0", "v0.10.0", True),
        ("", "v0.51.0", False),
        ("dev", "v0.51.0", False),
    ],
)
def test_agent_semver(checker, db, remote, node_version, latest, outdated):
    with db.get_connection() as conn:
        conn.execute("UPDATE cluster_nodes SET agent_version = ?", (node_version,))
        conn.commit()
    remote.tag = latest
    agents = checker.refresh()["agents"]
    assert bool(agents["outdated_nodes"]) is outdated
    assert agents["latest_agent_version"] == latest.lstrip("v")


def test_agent_outdated_nodes_listed(checker, remote):
    remote.tag = "v0.51.0"
    agents = checker.refresh()["agents"]
    assert agents["status"] == "update_available"
    assert [n["hostname"] for n in agents["outdated_nodes"]] == ["worker-box"]


def test_cache_one_hour_and_dashboard_non_blocking(checker, remote, monkeypatch):
    checker.record_deployed_source()
    first = _wait_checked(checker)
    assert first["source"]["status"] == "up_to_date"
    calls = remote.head_calls
    for _ in range(5):
        assert checker.get_cached()["checked_at"] == first["checked_at"]
    assert remote.head_calls == calls
    # older than an hour: the cached result comes back at once, a background refresh follows
    checker._cached_at -= UpdateChecker.CACHE_SECONDS + 1
    remote.headers = {"etag": '"new"'}
    checker.get_cached()
    refreshed = _wait_checked(checker)
    for _ in range(50):
        if refreshed["source"]["status"] == "update_available":
            break
        time.sleep(0.02)
        refreshed = checker.get_cached()
    assert refreshed["source"]["status"] == "update_available"


@pytest.fixture
def client(manager):
    app = FastAPI()

    def fake_user(request: Request) -> str:
        auth = request.headers.get("authorization")
        if auth == "Bearer non-admin-jwt":
            return "guest"
        if auth != "Bearer admin-jwt":
            raise HTTPException(status_code=401, detail="Unauthorized")
        return "martin"

    app.state.db = manager._db
    app.include_router(ClusterRouter(lambda: manager, fake_user).get_router())
    return TestClient(app)


def _make_users(db):
    with db.get_connection() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)")}
        assert "is_admin" in cols
        conn.execute("DELETE FROM users")
        conn.execute("INSERT INTO users (username, password, is_admin) VALUES ('martin', 'x', 1)")
        conn.execute("INSERT INTO users (username, password, is_admin) VALUES ('guest', 'x', 0)")
        conn.commit()


def test_api_admin_only(client, db, remote):
    _make_users(db)
    assert client.post("/api/cluster/updates/check").status_code == 401
    assert client.post("/api/cluster/updates/check", headers=NON_ADMIN).status_code == 403
    assert client.get("/api/dashboard").status_code == 401
    res = client.post("/api/cluster/updates/check", headers=ADMIN)
    assert res.status_code == 200


def test_api_forced_check_and_dashboard_updates(client, db, manager, remote):
    _make_users(db)
    manager_checker = UpdateChecker(manager)
    manager_checker.record_deployed_source()
    remote.headers = {"etag": '"changed"'}
    res = client.post("/api/cluster/updates/check", headers=ADMIN).json()
    assert res["source"]["status"] == "update_available"
    assert res["agents"]["latest_agent_version"] == "0.51.0"
    dash = client.get("/api/dashboard", headers=ADMIN).json()
    assert dash["updates"]["source"]["status"] == "update_available"
    assert [n["hostname"] for n in dash["updates"]["agents"]["outdated_nodes"]] == ["worker-box"]


def test_apply_records_fingerprint(client, db, manager, remote):
    _make_users(db)
    assert manager.get_cluster_setting(UpdateChecker.DEPLOYED_SOURCE_KEY) == ""
    res = client.post("/api/cluster/plan/apply", headers=ADMIN, json={})
    assert res.status_code == 200, res.text
    assert manager.get_cluster_setting(UpdateChecker.DEPLOYED_SOURCE_KEY) != ""
    assert UpdateChecker(manager).refresh()["source"]["status"] == "up_to_date"


def test_dashboard_js_syntax(tmp_path):
    html = DashboardPage().render(cluster_name="production")
    assert 'id="dashCheckUpdates"' in html and 'id="dashUpdates"' in html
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
            assert check.returncode == 0, check.stderr
            assert "SyntaxError" not in check.stderr, check.stderr


def _set_pending_agent_update(db, pending):
    import json
    with db.get_connection() as conn:
        conn.execute(
            "INSERT INTO cluster_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (ClusterManager.AGENT_UPDATE_PENDING_KEY, json.dumps(pending)),
        )
        conn.commit()


def test_dashboard_nodes_expose_queued_agent_update(client, db, manager, remote):
    _make_users(db)
    dash = client.get("/api/dashboard", headers=ADMIN).json()
    assert {n["node_id"]: n["agent_update_pending"] for n in dash["nodes"]} == {"hub-1": "", "w-1": ""}
    _set_pending_agent_update(db, {
        "w-1": {"version": "0.51.1", "download_url": "https://example.invalid/agent", "sha256": "ab" * 32},
        "hub-1": {"version": "0.51.0", "download_url": "https://example.invalid/agent", "sha256": "ab" * 32},
    })
    dash = client.get("/api/dashboard", headers=ADMIN).json()
    # w-1 has an update queued; hub-1 already runs the queued version, so nothing is pending there
    assert {n["node_id"]: n["agent_update_pending"] for n in dash["nodes"]} == {"hub-1": "", "w-1": "0.51.1"}
    # reading the dashboard does not consume the queued update
    assert set(manager._pending_agent_updates()) == {"w-1", "hub-1"}


def test_dashboard_always_shows_agent_status(tmp_path):
    html = DashboardPage().render(cluster_name="production")
    assert 'id="dashAgentStatus"' in html
    scripts = re.findall(r"<script>(.*?)<\/script>", html, re.S)
    source = "\n".join(scripts)
    start = source.index("function dashAgentVersion(")
    end = source.index("function renderDashSourceStatus(")
    funcs = source[start:end]
    gjs = shutil.which("gjs")
    if not gjs:
        pytest.skip("gjs not installed")
    harness = r'''
let dashAgentUpdating = false;
const elements = { dashAgentStatus: { innerHTML: "" } };
const document = { getElementById: id => elements[id] || null };
function escapeHtml(s) { return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;"); }
''' + funcs + r'''
function show(nodes, ag) { renderDashAgentStatus({ nodes: nodes }, ag); return elements.dashAgentStatus.innerHTML; }
const two = [{ node_id: "hub-1", hostname: "hub-box", agent_version: "0.51.1" }, { node_id: "w-1", hostname: "worker-box", agent_version: "0.51.1" }];
const old = [{ node_id: "hub-1", hostname: "hub-box", agent_version: "0.51.1" }, { node_id: "w-1", hostname: "worker-box", agent_version: "0.50.2" }];
const queued = [{ node_id: "hub-1", hostname: "hub-box", agent_version: "0.51.1" }, { node_id: "w-1", hostname: "worker-box", agent_version: "0.50.2", agent_update_pending: "0.51.1" }];
const mixed = [{ node_id: "hub-1", hostname: "hub-box", agent_version: "0.52.0" }, { node_id: "w-1", hostname: "worker-box", agent_version: "0.51.1" }];
const out = {
  up_to_date: show(two, { status: "up_to_date", latest_agent_version: "0.51.1", outdated_nodes: [] }),
  mixed: show(mixed, { status: "up_to_date", latest_agent_version: "0.51.1", outdated_nodes: [] }),
  outdated: show(old, { status: "update_available", latest_agent_version: "0.51.1", outdated_nodes: [{ node_id: "w-1", hostname: "worker-box", agent_version: "0.50.2" }] }),
  queued: show(queued, { status: "update_available", latest_agent_version: "0.51.1", outdated_nodes: [{ node_id: "w-1", hostname: "worker-box", agent_version: "0.50.2" }] }),
  checking: show(old, { status: "checking", latest_agent_version: "", outdated_nodes: [] }),
  error: show(two, { status: "error", latest_agent_version: "", outdated_nodes: [] }),
  offline: show(two, { status: "offline", latest_agent_version: "", outdated_nodes: [] }),
  none: show([], { status: "up_to_date", latest_agent_version: "0.51.1", outdated_nodes: [] }),
  unchecked_none: show([], {}),
};
print(JSON.stringify(out));
'''
    path = tmp_path / "agent_status.js"
    path.write_text(harness)
    run = subprocess.run([gjs, str(path)], capture_output=True, text=True, timeout=20)
    assert run.returncode == 0, run.stderr
    import json
    out = json.loads(run.stdout)
    assert "dot-ok" in out["up_to_date"] and "All 2 agents are up to date (latest release v0.51.1)" in out["up_to_date"]
    assert "2 agents up to date (latest release v0.51.1): hub-box v0.52.0, worker-box v0.51.1" in out["mixed"]
    assert "dot-warn" in out["outdated"] and "1 node runs a rueckgrat-agent older than the latest GitHub release v0.51.1: worker-box (0.50.2)" in out["outdated"]
    assert "update queued for worker-box (to v0.51.1)" in out["queued"]
    assert "hub-box v0.51.1, worker-box v0.50.2" in out["checking"] and "latest release not checked yet" in out["checking"]
    assert "2 agents running v0.51.1" in out["error"] and "latest release check failed" in out["error"]
    assert "update checks paused while offline" in out["offline"]
    assert "No paired agents yet" in out["none"] and "No paired agents yet" in out["unchecked_none"]


def test_source_http_404_reports_error_detail(manager, monkeypatch):
    import urllib.error
    import urllib.request

    def fake_urlopen(req, timeout=5.0):
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", hdrs=None, fp=None)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    checker = UpdateChecker(manager)
    src = checker._check_source()
    assert src["status"] == "error"
    assert "HTTP 404" in src["error"]
    assert src["source_url"] == SOURCE


def _make_gjs_harness(funcs: str, body: str) -> str:
    return r"""
let dashUpdatesOverride = null;
let dashUpdatesChecking = false;
let dashDeployRunning = false;
let dashAgentUpdating = false;
function makeEl() {
  const classes = new Set();
  return {
    innerHTML: "",
    textContent: "",
    className: "",
    disabled: false,
    classes: classes,
    classList: {
      add(c) { classes.add(c); },
      remove(c) { classes.delete(c); },
      toggle(c, v) { if (v) classes.add(c); else classes.delete(c); },
      contains(c) { return classes.has(c); },
    },
  };
}
const elements = {
  dashUpdates: makeEl(),
  dashUpdatesDot: makeEl(),
  dashUpdatesTitleText: makeEl(),
  dashUpdatesChecked: makeEl(),
  dashCheckUpdates: makeEl(),
  dashSourceStatus: makeEl(),
  dashDeployBtn: makeEl(),
  dashAgentStatus: makeEl(),
  dashUpdateAgentsBtn: makeEl(),
  dashUpdateActionMsg: makeEl(),
};
const document = { getElementById: id => elements[id] || null };
function escapeHtml(s) { return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;"); }
""" + funcs + "\n" + body


def test_dashboard_surfaces_source_update_error(tmp_path):
    html = DashboardPage().render(cluster_name="production")
    scripts = re.findall(r"<script>(.*?)<\/script>", html, re.S)
    source = "\n".join(scripts)
    start = source.index("function dashAgentVersion(")
    end = source.index("async function checkDashUpdates(")
    funcs = source[start:end]
    gjs = shutil.which("gjs")
    if not gjs:
        pytest.skip("gjs not installed")
    harness = _make_gjs_harness(funcs, r"""
renderDashUpdates({
  nodes: [{ node_id: "hub-1", hostname: "hub-box", agent_version: "0.51.1" }],
  updates: {
    offline: false,
    checking: false,
    checked_at: "2026-12-23T01:00:00+00:00",
    source: { status: "error", source_url: "https://github.com/tanzfisch/Rueckgrat/archive/refs/heads/deleted.tar.gz", error: "HTTP 404 Not Found" },
    agents: { status: "up_to_date", latest_agent_version: "0.51.1", outdated_nodes: [] }
  }
});
print(JSON.stringify({
  html: elements.dashSourceStatus.innerHTML,
  hasError: elements.dashUpdates.classList.contains("has-error"),
  hasUpdates: elements.dashUpdates.classList.contains("has-updates"),
  deployHidden: elements.dashDeployBtn.classList.contains("hidden"),
  dotClass: elements.dashUpdatesDot.className,
}));
""")
    path = tmp_path / "source_err.js"
    path.write_text(harness)
    run = subprocess.run([gjs, str(path)], capture_output=True, text=True, timeout=20)
    assert run.returncode == 0, run.stderr
    import json
    out = json.loads(run.stdout)
    assert out["hasError"] is True
    assert out["hasUpdates"] is False
    assert out["deployHidden"] is True
    assert "dot-err" in out["dotClass"]
    assert "HTTP 404 Not Found" in out["html"]
    assert "deleted.tar.gz" in out["html"]
    assert "dot-err" in out["html"]


def test_dashboard_unified_updates_card_states(tmp_path):
    html = DashboardPage().render(cluster_name="production")
    for elem_id in ("dashUpdates", "dashSourceStatus", "dashDeployBtn", "dashAgentStatus", "dashUpdateAgentsBtn", "dashUpdateActionMsg"):
        assert f'id="{elem_id}"' in html
    scripts = re.findall(r"<script>(.*?)<\/script>", html, re.S)
    source = "\n".join(scripts)
    start = source.index("function dashAgentVersion(")
    end = source.index("async function checkDashUpdates(")
    funcs = source[start:end]
    gjs = shutil.which("gjs")
    if not gjs:
        pytest.skip("gjs not installed")
    harness = _make_gjs_harness(funcs, r"""
function snap(data) {
  renderDashUpdates(data);
  return {
    title: elements.dashUpdatesTitleText.textContent,
    dot: elements.dashUpdatesDot.className,
    hasUpdates: elements.dashUpdates.classList.contains("has-updates"),
    hasError: elements.dashUpdates.classList.contains("has-error"),
    checked: elements.dashUpdatesChecked.textContent,
    checkDisabled: elements.dashCheckUpdates.disabled,
    srcHtml: elements.dashSourceStatus.innerHTML,
    deployHidden: elements.dashDeployBtn.classList.contains("hidden"),
    deploySecondary: elements.dashDeployBtn.classList.contains("secondary"),
    deployDisabled: elements.dashDeployBtn.disabled,
    deployText: elements.dashDeployBtn.textContent,
    agHtml: elements.dashAgentStatus.innerHTML,
    agHidden: elements.dashUpdateAgentsBtn.classList.contains("hidden"),
    agSecondary: elements.dashUpdateAgentsBtn.classList.contains("secondary"),
    agDisabled: elements.dashUpdateAgentsBtn.disabled,
    agText: elements.dashUpdateAgentsBtn.textContent,
  };
}
const nodesOk = [{ node_id: "hub-1", hostname: "hub-box", agent_version: "0.51.3" }];
const nodesOld = [
  { node_id: "hub-1", hostname: "hub-box", agent_version: "0.51.3" },
  { node_id: "w-1", hostname: "worker-box", agent_version: "0.51.2" },
];
const nodesQueued = [
  { node_id: "hub-1", hostname: "hub-box", agent_version: "0.51.3" },
  { node_id: "w-1", hostname: "worker-box", agent_version: "0.51.2", agent_update_pending: "0.51.3" },
];
const out = {
  source_update: snap({
    nodes: nodesOk,
    cluster: { deploy: { synced: 1, deploying: 0, pending: 0 } },
    updates: {
      offline: false, checking: false, checked_at: "2026-12-23T01:00:00+00:00",
      source: { status: "update_available", source_url: "https://example.invalid/main.tar.gz" },
      agents: { status: "up_to_date", latest_agent_version: "0.51.3", outdated_nodes: [] },
    },
  }),
  agent_update: snap({
    nodes: nodesOld,
    cluster: { deploy: { synced: 2, deploying: 0, pending: 0 } },
    updates: {
      offline: false, checking: false, checked_at: "2026-12-23T01:00:00+00:00",
      source: { status: "up_to_date", deployed_at: "2026-12-23T00:00:00+00:00" },
      agents: { status: "update_available", latest_agent_version: "0.51.3", outdated_nodes: [{ node_id: "w-1", hostname: "worker-box", agent_version: "0.51.2" }] },
    },
  }),
  agent_queued: snap({
    nodes: nodesQueued,
    cluster: { deploy: { synced: 2, deploying: 0, pending: 0 } },
    updates: {
      offline: false, checking: false, checked_at: "2026-12-23T01:00:00+00:00",
      source: { status: "up_to_date" },
      agents: { status: "update_available", latest_agent_version: "0.51.3", outdated_nodes: [{ node_id: "w-1", hostname: "worker-box", agent_version: "0.51.2" }] },
    },
  }),
  all_up_to_date: snap({
    nodes: nodesOk,
    cluster: { deploy: { synced: 1, deploying: 0, pending: 0 } },
    updates: {
      offline: false, checking: false, checked_at: "2026-12-23T01:00:00+00:00",
      source: { status: "up_to_date" },
      agents: { status: "up_to_date", latest_agent_version: "0.51.3", outdated_nodes: [] },
    },
  }),
  deploying: snap({
    nodes: nodesOk,
    cluster: { deploy: { synced: 0, deploying: 1, pending: 0 } },
    updates: {
      offline: false, checking: false, checked_at: "2026-12-23T01:00:00+00:00",
      source: { status: "update_available" },
      agents: { status: "up_to_date", latest_agent_version: "0.51.3", outdated_nodes: [] },
    },
  }),
  offline: snap({
    nodes: nodesOld,
    cluster: { deploy: { synced: 2, deploying: 0, pending: 0 } },
    updates: {
      offline: true, checking: false, checked_at: null,
      source: { status: "offline" },
      agents: { status: "offline", latest_agent_version: "", outdated_nodes: [] },
    },
  }),
  local_source: snap({
    nodes: nodesOk,
    cluster: { deploy: { synced: 1, deploying: 0, pending: 0 } },
    updates: {
      offline: false, checking: false, checked_at: "2026-12-23T01:00:00+00:00",
      source: { status: "local_source" },
      agents: { status: "up_to_date", latest_agent_version: "0.51.3", outdated_nodes: [] },
    },
  }),
  agent_self_update_failed: snap({
    nodes: [
      { node_id: "hub-1", hostname: "hub-box", agent_version: "0.51.1", last_error: "Self-update failed: Failed to download agent update (HTTP 502)" },
    ],
    cluster: { deploy: { synced: 1, deploying: 0, pending: 0 } },
    updates: {
      offline: false, checking: false, checked_at: "2026-12-23T01:00:00+00:00",
      source: { status: "up_to_date" },
      agents: { status: "update_available", latest_agent_version: "0.51.3", outdated_nodes: [{ node_id: "hub-1", hostname: "hub-box", agent_version: "0.51.1" }] },
    },
  }),
};
print(JSON.stringify(out));
""")
    path = tmp_path / "unified_updates.js"
    path.write_text(harness)
    run = subprocess.run([gjs, str(path)], capture_output=True, text=True, timeout=20)
    assert run.returncode == 0, run.stderr
    import json
    out = json.loads(run.stdout)

    su = out["source_update"]
    assert su["hasUpdates"] is True and su["title"] == "Updates available" and "dot-warn" in su["dot"]
    assert su["deployHidden"] is False and su["deploySecondary"] is False and su["deployDisabled"] is False
    assert su["deployText"] == "Apply & Deploy"
    assert su["agHidden"] is True

    au = out["agent_update"]
    assert au["hasUpdates"] is True and au["title"] == "Updates available"
    assert au["deployHidden"] is False and au["deploySecondary"] is True and au["deployText"] == "Redeploy"
    assert au["agHidden"] is False and au["agSecondary"] is False and au["agDisabled"] is False
    assert au["agText"] == "Update all agents"

    aq = out["agent_queued"]
    assert aq["agHidden"] is False and aq["agSecondary"] is True and aq["agDisabled"] is True
    assert aq["agText"] == "Update queued"

    ok = out["all_up_to_date"]
    assert ok["hasUpdates"] is False and ok["hasError"] is False and ok["title"] == "Updates" and "dot-ok" in ok["dot"]
    assert ok["deployHidden"] is False and ok["deploySecondary"] is True and ok["deployText"] == "Redeploy"
    assert ok["agHidden"] is True

    dep = out["deploying"]
    assert dep["deployHidden"] is False and dep["deployDisabled"] is True and "Deploying" in dep["deployText"]

    off = out["offline"]
    assert off["checkDisabled"] is True and "offline" in off["checked"].lower() and off["agHidden"] is True

    loc = out["local_source"]
    assert "Local directory source active" in loc["srcHtml"] and loc["deployHidden"] is False and loc["deployText"] == "Redeploy"

    af = out["agent_self_update_failed"]
    assert af["hasError"] is True and "dot-err" in af["agHtml"]
    assert "hub-box: Self-update failed: Failed to download agent update (HTTP 502)" in af["agHtml"]


def test_api_updates_deploy_bumps_nodes_and_records_fingerprint(client, db, manager, remote):
    _make_users(db)
    manager.update_node_roles("w-1", ["stt"])
    before_revs = {n["node_id"]: n["desired_revision"] for n in manager.list_nodes()}
    before_roles = {n["node_id"]: list(n.get("roles") or []) for n in manager.list_nodes()}

    assert client.post("/api/cluster/updates/deploy", headers=NON_ADMIN).status_code == 403

    res = client.post("/api/cluster/updates/deploy", headers=ADMIN)
    assert res.status_code == 200, res.text
    body = res.json()
    assert {n["node_id"] for n in body["updated_nodes"]} == {"hub-1", "w-1"}
    after_revs = {n["node_id"]: n["desired_revision"] for n in manager.list_nodes()}
    after_roles = {n["node_id"]: list(n.get("roles") or []) for n in manager.list_nodes()}
    assert after_revs["hub-1"] != before_revs["hub-1"]
    assert after_revs["w-1"] != before_revs["w-1"]
    assert after_roles == before_roles
    assert manager.get_cluster_setting(UpdateChecker.DEPLOYED_SOURCE_KEY) != ""
    assert UpdateChecker(manager).refresh()["source"]["status"] == "up_to_date"
