from __future__ import annotations

import io
import json
import urllib.error

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from app.cluster import ClusterManager, ClusterRouter, StackRenderer
from app.cluster.cluster_page import ClusterPage
from app.utils.db import ChatDB

ADMIN = {"Authorization": "Bearer admin-jwt"}
NON_ADMIN = {"Authorization": "Bearer non-admin-jwt"}
PREFIX = "https://github.com/tanzfisch/Rueckgrat/archive/refs/heads/"


class FakeResponse(io.BytesIO):
    def __init__(self, payload, link: str = "") -> None:
        super().__init__(json.dumps(payload).encode("utf-8"))
        self.headers = {"Link": link} if link else {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class FakeGitHub:
    """Fake api.github.com branches endpoint: pages of branch names, records requested URLs and headers."""

    def __init__(self, pages: list[list[str]]) -> None:
        self.pages = pages
        self.calls: list[str] = []
        self.headers: list[dict] = []
        self.fail = False

    def urlopen(self, request, timeout=None):
        self.calls.append(request.full_url)
        self.headers.append({k.lower(): v for k, v in request.header_items()})
        if self.fail:
            raise urllib.error.URLError("offline")
        page = int(request.full_url.rsplit("page=", 1)[1])
        link = f'<https://api.github.com/x?page={page + 1}>; rel="next"' if page < len(self.pages) else ""
        return FakeResponse([{"name": n} for n in self.pages[page - 1]], link)


@pytest.fixture
def db(tmp_path):
    return ChatDB(str(tmp_path / "branches.db"))


@pytest.fixture
def manager(db):
    return ClusterManager(db, renderer=StackRenderer())


@pytest.fixture
def github(monkeypatch):
    g = FakeGitHub([["master", "develop"]])
    monkeypatch.setattr("app.cluster.cluster_manager.urllib.request.urlopen", g.urlopen)
    return g


def test_archive_url_encodes_each_segment_and_keeps_slashes():
    assert ClusterManager.source_branch_archive_url("feature/#335_git_collaboration") == PREFIX + "feature/%23335_git_collaboration.tar.gz"
    assert ClusterManager.source_branch_archive_url("feature/no_ticket_more_improvements") == PREFIX + "feature/no_ticket_more_improvements.tar.gz"
    assert ClusterManager.source_branch_archive_url("master") == StackRenderer.DEFAULT_SOURCE_URL
    assert ClusterManager.source_branch_archive_url("a b/c?d") == PREFIX + "a%20b/c%3Fd.tar.gz"


def test_lists_branches_with_source_urls(manager, github):
    github.pages = [["master", "feature/#335_git_collaboration", "develop"]]
    result = manager.list_github_branches()
    assert result["available"] is True
    assert [b["name"] for b in result["branches"]] == ["develop", "feature/#335_git_collaboration", "master"]
    assert result["branches"][1]["source_url"] == PREFIX + "feature/%23335_git_collaboration.tar.gz"
    assert github.calls == ["https://api.github.com/repos/tanzfisch/Rueckgrat/branches?per_page=100&page=1"]
    assert github.headers[0]["user-agent"] == "rueckgrat-hub"


def test_follows_pages(manager, github):
    github.pages = [[f"b{i:03d}" for i in range(100)], ["develop", "master"]]
    names = [b["name"] for b in manager.list_github_branches()["branches"]]
    assert len(names) == 102 and "master" in names 
    assert len(github.calls) == 2


def test_caches_for_a_few_minutes(manager, github, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("app.cluster.cluster_manager.time.monotonic", lambda: now[0])
    manager.list_github_branches()
    now[0] += ClusterManager.GITHUB_BRANCHES_CACHE_SECONDS - 1
    manager.list_github_branches()
    assert len(github.calls) == 1
    now[0] += 2
    manager.list_github_branches()
    assert len(github.calls) == 2


def test_unreachable_github_is_unavailable_and_not_cached(manager, github):
    github.fail = True
    assert manager.list_github_branches() == {"available": False, "branches": []}
    github.fail = False
    assert manager.list_github_branches()["available"] is True
    assert len(github.calls) == 2


def test_simulated_offline_does_not_call_github(manager, github):
    assert manager.list_github_branches(offline=True) == {"available": False, "branches": []}
    assert github.calls == []


def _client(manager, db):
    app = FastAPI()

    def fake_user(request: Request) -> str:
        auth = request.headers.get("authorization")
        if auth == "Bearer non-admin-jwt":
            return "guest"
        if auth != "Bearer admin-jwt":
            raise HTTPException(status_code=401, detail="Unauthorized")
        return "martin"

    app.state.db = db
    app.include_router(ClusterRouter(lambda: manager, fake_user).get_router())
    return TestClient(app)


def test_endpoint_admin_only(manager, db, github):
    with db.get_connection() as conn:
        conn.execute("DELETE FROM users")
        conn.execute("INSERT INTO users (username, password, is_admin) VALUES ('martin', 'x', 1)")
        conn.execute("INSERT INTO users (username, password, is_admin) VALUES ('guest', 'x', 0)")
        conn.commit()
    client = _client(manager, db)
    assert client.get("/api/cluster/source-branches").status_code == 401
    assert client.get("/api/cluster/source-branches", headers=NON_ADMIN).status_code == 403
    res = client.get("/api/cluster/source-branches", headers=ADMIN)
    assert res.status_code == 200
    assert res.json() == {
        "available": True,
        "branches": [
            {"name": "develop", "source_url": PREFIX + "develop.tar.gz"},
            {"name": "master", "source_url": PREFIX + "master.tar.gz"},
        ],
    }


def test_endpoint_respects_offline_simulation(manager, db, github, monkeypatch):
    with db.get_connection() as conn:
        conn.execute("DELETE FROM users")
        conn.execute("INSERT INTO users (username, password, is_admin) VALUES ('martin', 'x', 1)")
        conn.commit()
    monkeypatch.setattr(ClusterRouter, "_simulate_offline", staticmethod(lambda: True))
    res = _client(manager, db).get("/api/cluster/source-branches", headers=ADMIN)
    assert res.status_code == 200 and res.json() == {"available": False, "branches": []}
    assert github.calls == []


def test_cluster_page_has_default_branch_picker():
    html = ClusterPage().render()
    assert 'id="setSourceBranch"' in html and 'data-source-input="setSourceUrl"' in html
    assert "sourceBranchPickerHtml(\"src_\" + nid)" in html
    assert "/api/cluster/source-branches" in html
