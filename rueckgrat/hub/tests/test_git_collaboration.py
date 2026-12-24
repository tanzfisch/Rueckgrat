"""#335 unit tests for server-side per-user GitHub token storage, API non-leakage, and GitPushTool"""
import base64
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.utils.db import ChatDB, SCHEMA_VERSION
from app.utils.sandbox_container import ENVIRONMENT, SandboxContainer
from app.utils.sandbox_volume import MOUNT_PATH, SANDBOX_IMAGE, SANDBOX_USER, SandboxVolume
from app.tools.git_push_tool import GitPushTool
from app.tools.tool_registry import ToolRegistry
from app.agent_jobs.worker import JOB_TOOLS


def _make_db(tmp_path: Path) -> ChatDB:
    return ChatDB(str(tmp_path / "hub.db"))


def _create_user(db: ChatDB, username: str = "martin") -> int:
    assert db.create_user(username, "secret-pass")
    user_id = db.get_user_id(username)
    assert user_id is not None
    return user_id


# ---------------------------------------------------------------- DB storage & additive migration


def test_db_github_token_roundtrip_and_clear(tmp_path):
    db = _make_db(tmp_path)
    user_id = _create_user(db)

    assert db.has_user_github_token(user_id) is False
    assert db.get_user_github_token(user_id) is None

    assert db.set_user_github_token(user_id, "  ghp_example_token_12345  ") is True
    assert db.has_user_github_token(user_id) is True
    assert db.get_user_github_token(user_id) == "ghp_example_token_12345"

    assert db.set_user_github_token(user_id, "github_pat_updated_999") is True
    assert db.get_user_github_token(user_id) == "github_pat_updated_999"

    assert db.set_user_github_token(user_id, None) is True
    assert db.has_user_github_token(user_id) is False
    assert db.get_user_github_token(user_id) is None


def test_db_additive_migration_adds_github_token_column(tmp_path):
    db_path = tmp_path / "legacy.db"
    db = ChatDB(str(db_path))
    # Simulate an older SCHEMA_VERSION=13 database without user_settings.github_token
    with sqlite3.connect(db_path) as conn:
        conn.execute("DROP TABLE user_settings")
        conn.execute(
            """CREATE TABLE user_settings (
                user_id INTEGER PRIMARY KEY,
                profile TEXT,
                timezone TEXT,
                profile_image_key TEXT,
                device_timezone TEXT DEFAULT NULL,
                tts_voice TEXT DEFAULT NULL,
                location TEXT DEFAULT NULL,
                device_location TEXT DEFAULT NULL
            )"""
        )
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()

    migrated = ChatDB(str(db_path))
    user_id = _create_user(migrated, "alice")
    assert migrated.set_user_github_token(user_id, "ghp_migrated_tok") is True
    assert migrated.get_user_github_token(user_id) == "ghp_migrated_tok"


def test_sandbox_container_environment_never_contains_github_token():
    for key in ENVIRONMENT:
        assert "TOKEN" not in key.upper()
        assert "GITHUB" not in key.upper()


# ---------------------------------------------------------------- Hub API endpoints & non-leakage


def test_github_token_api_endpoints_never_leak_raw_token(tmp_path, monkeypatch):
    from app import main as hub_main

    db = _make_db(tmp_path)
    user_id = _create_user(db, "martin")
    monkeypatch.setattr(hub_main.app.state, "db", db, raising=False)
    hub_main.app.dependency_overrides[hub_main.get_current_user] = lambda: "martin"
    try:
        client = TestClient(hub_main.app)

        r = client.get("/users/me/github_token")
        assert r.status_code == 200
        assert r.json() == {"has_github_token": False}

        # Reject empty or control-character tokens
        assert client.put("/users/me/github_token", json={"token": "   "}).status_code == 400
        assert client.put("/users/me/github_token", json={"token": "ghp_bad\nheader"}).status_code == 400

        secret = "ghp_super_secret_agent_token_xyz"
        r = client.put("/users/me/github_token", json={"token": secret})
        assert r.status_code == 200
        assert r.json() == {"status": "ok", "has_github_token": True}
        assert secret not in r.text
        assert db.get_user_github_token(user_id) == secret

        r = client.get("/users/me/github_token")
        assert r.status_code == 200
        assert r.json() == {"has_github_token": True}
        assert secret not in r.text

        # GET /users/me must never leak github_token either
        me = client.get("/users/me")
        assert me.status_code == 200
        assert secret not in me.text

        r = client.delete("/users/me/github_token")
        assert r.status_code == 200
        assert r.json() == {"status": "ok", "has_github_token": False}
        assert db.get_user_github_token(user_id) is None
    finally:
        hub_main.app.dependency_overrides.pop(hub_main.get_current_user, None)


# ---------------------------------------------------------------- GitPushTool validation


def test_git_push_registered_in_registry_and_worker():
    reg = ToolRegistry(db=None, infrastructure=None, task_queue=None)
    assert "git_push" in reg.tools
    assert reg.tools["git_push"] is GitPushTool
    assert "git_push" in JOB_TOOLS


@pytest.mark.parametrize(
    "bad_branch",
    [
        "",
        "   ",
        "master",
        "develop",
        "MASTER",
        "Develop",
        "refs/heads/master",
        "refs/heads/develop",
        "REFS/HEADS/MASTER",
        "feature/ok:master",
        "HEAD:develop",
        "HEAD:refs/heads/master",
        ":feature/delete-me",
        "+feature/force",
        "local:+feature/force",
        "feature/*",
        "--force",
        "HEAD",
        "feature/..bad",
        "refs/tags/v1.0",
    ],
)
def test_validate_branch_rejects_protected_force_and_unsafe(bad_branch):
    with pytest.raises(ValueError):
        GitPushTool.parse_and_validate_refspec(bad_branch)


@pytest.mark.parametrize(
    "good_branch,expected",
    [
        ("feature/335", ("refs/heads/feature/335", "refs/heads/feature/335")),
        ("feature/#335_git_collaboration", ("refs/heads/feature/#335_git_collaboration", "refs/heads/feature/#335_git_collaboration")),
        ("refs/heads/fix/login", ("refs/heads/fix/login", "refs/heads/fix/login")),
        ("HEAD:feature/collab", ("HEAD", "refs/heads/feature/collab")),
        ("local_branch:feature/remote_branch", ("refs/heads/local_branch", "refs/heads/feature/remote_branch")),
    ],
)
def test_validate_branch_accepts_feature_branches(good_branch, expected):
    assert GitPushTool.parse_and_validate_refspec(good_branch) == expected


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "http://github.com/tanzfisch/Rueckgrat.git",
        "git@github.com:tanzfisch/Rueckgrat.git",
        "ssh://git@github.com/tanzfisch/Rueckgrat.git",
        "https://evil.example.com/tanzfisch/Rueckgrat.git",
        "https://user:pass@github.com/tanzfisch/Rueckgrat.git",
        "https://github.com:8443/tanzfisch/Rueckgrat.git",
        "https://github.com/onlyowner",
        "https://github.com/a/b/extra",
        "https://github.com/a/b.git?foo=1",
    ],
)
def test_validate_github_remote_url_rejects_non_https_github(bad_url):
    with pytest.raises(ValueError):
        GitPushTool.validate_github_remote_url(bad_url)


@pytest.mark.parametrize(
    "good_url",
    [
        "https://github.com/tanzfisch/Rueckgrat.git",
        "https://github.com/tanzfisch/Rueckgrat",
        "https://GITHUB.COM/tanzfisch/Rueckgrat.git",
    ],
)
def test_validate_github_remote_url_accepts_https_github(good_url):
    assert GitPushTool.validate_github_remote_url(good_url) == good_url


def test_validate_remote_rejects_urls_and_flags():
    assert GitPushTool.validate_remote(None) == "origin"
    assert GitPushTool.validate_remote("upstream") == "upstream"
    for bad in ("--upload-pack=sh", "https://github.com/a/b.git", "origin/main", "a b"):
        with pytest.raises(ValueError):
            GitPushTool.validate_remote(bad)


def test_scrub_secret_redacts_raw_encoded_and_basic():
    token = "ghp_SecretToken+123/abc"
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    text = f"err: {token} and basic {basic} and url ghp_SecretToken%2B123%2Fabc"
    scrubbed = GitPushTool.scrub_secret(text, token)
    assert token not in scrubbed
    assert basic not in scrubbed
    assert "ghp_SecretToken%2B123%2Fabc" not in scrubbed
    assert scrubbed.count("[REDACTED]") == 3


# ---------------------------------------------------------------- GitPushTool execution (mocked Docker)


class _FakeContainer:
    def __init__(self, code: int, stdout: bytes, stderr: bytes = b""):
        self._code = code
        self._stdout = stdout
        self._stderr = stderr
        self.started = False
        self.removed = False

    def start(self):
        self.started = True

    def wait(self, timeout=None):
        return {"StatusCode": self._code}

    def logs(self, stdout=True, stderr=False):
        if stdout and not stderr:
            return self._stdout
        if stderr and not stdout:
            return self._stderr
        return self._stdout + self._stderr

    def remove(self, force=True):
        self.removed = True


class _FakeDocker:
    def __init__(self, containers: list[_FakeContainer]):
        self._queue = list(containers)
        self.calls = []
        self.containers = self

    def create(self, image, command, **kwargs):
        self.calls.append({"image": image, "command": command, "kwargs": kwargs})
        return self._queue.pop(0)


def test_git_push_missing_token_returns_clear_error(tmp_path):
    db = _make_db(tmp_path)
    user_id = _create_user(db)
    tool = GitPushTool(db, None, user_id, contact_id=7, conversation_id=3, tool_call={"tool": "git_push", "project": "demo"})
    tool.execute()
    res = tool.get_result()["git_push"]
    assert "error" in res
    assert "GitHub token" in res["error"]
    assert "Chat Settings" in res["error"]


def test_git_push_rejects_protected_current_branch_before_push(tmp_path, monkeypatch):
    db = _make_db(tmp_path)
    user_id = _create_user(db)
    db.set_user_github_token(user_id, "ghp_tok_secret")

    inspect_c = _FakeContainer(0, b"https://github.com/tanzfisch/Rueckgrat.git\ndevelop\n")
    fake_docker = _FakeDocker([inspect_c])
    monkeypatch.setattr("app.tools.git_push_tool.docker_client", lambda: fake_docker)
    monkeypatch.setattr(SandboxVolume, "exists", lambda self: True)
    monkeypatch.setattr(SandboxVolume, "mount", lambda self, read_only=False: ("mount", read_only))

    tool = GitPushTool(db, None, user_id, contact_id=7, conversation_id=3, tool_call={"tool": "git_push", "project": "demo"})
    tool.execute()
    res = tool.get_result()["git_push"]

    assert "error" in res
    assert "protected branch 'develop'" in res["error"]
    # Only the read-only inspect container ran (with no token); push container was NEVER created
    assert len(fake_docker.calls) == 1
    assert fake_docker.calls[0]["kwargs"].get("network_disabled") is True
    assert "environment" not in fake_docker.calls[0]["kwargs"]
    assert inspect_c.removed is True


def test_git_push_executes_short_lived_container_and_scrubs_output(tmp_path, monkeypatch):
    db = _make_db(tmp_path)
    user_id = _create_user(db)
    token = "ghp_my_live_agent_token_987"
    db.set_user_github_token(user_id, token)

    inspect_c = _FakeContainer(0, b"https://github.com/tanzfisch/Rueckgrat.git\nfeature/#335_git_collaboration\n")
    push_c = _FakeContainer(
        0,
        b"",
        f"To https://github.com/tanzfisch/Rueckgrat.git\n * [new branch] feature/#335_git_collaboration (debug {token})\n".encode(),
    )
    fake_docker = _FakeDocker([inspect_c, push_c])
    monkeypatch.setattr("app.tools.git_push_tool.docker_client", lambda: fake_docker)
    monkeypatch.setattr(SandboxVolume, "exists", lambda self: True)
    monkeypatch.setattr(SandboxVolume, "mount", lambda self, read_only=False: ("mount", read_only))

    tool = GitPushTool(db, None, user_id, contact_id=7, conversation_id=3, tool_call={"tool": "git_push", "project": "demo"})
    tool.execute()
    res = tool.get_result()["git_push"]

    assert "text" in res and "error" not in res
    assert token not in res["text"]
    assert "[REDACTED]" in res["text"]
    assert len(fake_docker.calls) == 2

    push_call = fake_docker.calls[1]
    assert push_call["image"] == SANDBOX_IMAGE
    assert push_call["command"] == [
        "git", "-C", f"{MOUNT_PATH}/projects/demo", "push", "--", "origin",
        "refs/heads/feature/#335_git_collaboration:refs/heads/feature/#335_git_collaboration",
    ]
    assert push_call["kwargs"]["user"] == SANDBOX_USER
    assert push_call["kwargs"]["cap_drop"] == ["ALL"]
    env = push_call["kwargs"]["environment"]
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GIT_CONFIG_COUNT"] == "1"
    assert env["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraHeader"
    assert env["GIT_CONFIG_VALUE_0"].startswith("AUTHORIZATION: basic ")
    assert inspect_c.removed is True and push_c.removed is True
