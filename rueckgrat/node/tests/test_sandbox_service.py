"""#245 Unit tests for rueckgrat_node /sandbox/* endpoints behind NodeAuth."""
from __future__ import annotations

import io
import tarfile
import zipfile

from fastapi.testclient import TestClient

import app.main as node_main
from app.utils.sandbox_service import SandboxService


class _FakeVolume:
    _store: dict[tuple[int, int], dict[str, bytes]] = {}
    _backups: dict[tuple[int, int], dict[str, bytes]] = {}
    _helper_calls: list[dict] = []

    def __init__(self, user_id: int, contact_id: int):
        self.user_id = int(user_id)
        self.contact_id = int(contact_id)

    @property
    def _files(self) -> dict[str, bytes]:
        return self._store.setdefault((self.user_id, self.contact_id), {})

    def exists(self) -> bool:
        return (self.user_id, self.contact_id) in self._store

    @classmethod
    def all(cls, user_id: int | None = None):
        return [
            cls(uid, cid)
            for (uid, cid) in cls._store
            if user_id is None or uid == int(user_id)
        ]

    def entries(self, path: str = "") -> list[dict]:
        prefix = f"{path.strip('/')}/" if path.strip("/") else ""
        if prefix and not any(k.startswith(prefix) for k in self._files):
            raise FileNotFoundError(path)
        out = []
        for k, v in sorted(self._files.items()):
            if k.startswith(prefix):
                rel = k[len(prefix):]
                if "/" not in rel:
                    out.append({"name": rel, "path": k, "type": "file", "size": len(v), "modified": 1700000000})
        return out

    def info(self, path: str):
        p = path.strip("/")
        if not p:
            return {"name": "", "path": "", "type": "dir", "size": 0, "modified": 0}
        if p in self._files:
            return {"name": p.rsplit("/", 1)[-1], "path": p, "type": "file", "size": len(self._files[p]), "modified": 1700000000}
        return None

    def has_file(self, path: str) -> bool:
        return path.strip("/") in self._files

    def has_project(self) -> bool:
        return any(k.startswith("projects/") for k in self._files)

    def projects(self) -> list[tuple[str, str]]:
        return [("demo", "Demo Project")] if self.has_project() else []

    def reserve_project(self, name: str) -> str:
        return f"{name}_1"

    def read_file(self, path: str):
        p = path.strip("/")
        if p not in self._files:
            raise FileNotFoundError(p)
        data = self._files[p]
        return p.rsplit("/", 1)[-1], len(data), iter([data])

    def upload(self, path: str, source, size: int) -> str:
        p = path.strip("/")
        self._files[p] = source.read(size)
        return p

    def make_folder(self, path: str) -> None:
        self._files[f"{path.strip('/')}/.keep"] = b""

    def delete(self, path: str) -> None:
        p = path.strip("/")
        self._files.pop(p, None)
        for k in [k for k in self._files if k.startswith(p + "/")]:
            self._files.pop(k, None)

    def move(self, source: str, target: str) -> None:
        s, t = source.strip("/"), target.strip("/")
        self._files[t] = self._files.pop(s)

    def copy(self, source: str, target: str, skip=()) -> None:
        s, t = source.strip("/"), target.strip("/")
        self._files[t] = self._files[s]

    def write_zip(self, target, path: str = "", exclude: bool = True) -> str:
        with zipfile.ZipFile(target, "w") as zf:
            for k, v in self._files.items():
                zf.writestr(f"files/{k}", v)
        return "files.zip"

    def stream_archive(self, path: str = ""):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            for k, v in self._files.items():
                info = tarfile.TarInfo(f"home/{k}")
                info.size = len(v)
                tf.addfile(info, io.BytesIO(v))
        return iter([buf.getvalue()])

    def stats(self, path: str = "") -> dict[str, tuple[int, int]]:
        return {k: (len(v), 1700000000) for k, v in self._files.items()}

    def snapshot(self) -> None:
        self._backups[(self.user_id, self.contact_id)] = dict(self._files)

    def restore(self) -> None:
        key = (self.user_id, self.contact_id)
        if key not in self._backups:
            raise FileNotFoundError("no backup of the files")
        self._store[key] = dict(self._backups[key])

    def run_helper(self, command, **kwargs):
        self._helper_calls.append({"command": command, **kwargs})
        return 0, "https://github.com/tanzfisch/Rueckgrat.git\nfeature/test\n", ""

    def remove(self) -> None:
        self._store.pop((self.user_id, self.contact_id), None)
        self._backups.pop((self.user_id, self.contact_id), None)


class _FakeContainer:
    events: list[tuple[str, int, str]] = []

    def __init__(self, volume: _FakeVolume):
        self.volume = volume

    def run(self, command: str, timeout: int):
        self.events.append(("run", self.volume.contact_id, command))
        return 0, f"ran:{command}", ""

    def reset(self) -> None:
        self.events.append(("reset", self.volume.contact_id, ""))

    def record(self) -> None:
        self.events.append(("record", self.volume.contact_id, ""))

    def stop_processes(self) -> None:
        self.events.append(("stop_processes", self.volume.contact_id, ""))

    def remove(self) -> None:
        self.events.append(("remove", self.volume.contact_id, ""))


class _FakeSandboxService(SandboxService):
    def __init__(self):
        pass

    def preload(self):
        pass

    def stop(self):
        pass

    def ready(self) -> bool:
        return True

    @staticmethod
    def volume(user_id: int, contact_id: int):
        return _FakeVolume(user_id, contact_id)

    @staticmethod
    def container(user_id: int, contact_id: int):
        return _FakeContainer(_FakeVolume(user_id, contact_id))


def test_sandbox_endpoints_require_node_auth(monkeypatch):
    _FakeVolume._store.clear()
    _FakeVolume._backups.clear()
    _FakeContainer.events.clear()
    monkeypatch.setenv("NODE_AUTH_TOKEN", "sandbox-secret-token")
    monkeypatch.setattr("app.utils.sandbox_service.LocalSandboxVolume", _FakeVolume)
    monkeypatch.setattr(node_main.app.state, "sandbox", _FakeSandboxService(), raising=False)

    client = TestClient(node_main.app)
    assert client.get("/sandbox/volumes").status_code == 401
    assert client.post("/sandbox/contacts/7/exec", json={"user_id": 1, "command": "echo hi", "timeout": 10}).status_code == 401

    headers = {"Authorization": "Bearer sandbox-secret-token"}
    r = client.post("/sandbox/contacts/7/exec", json={"user_id": 1, "command": "echo hi", "timeout": 10}, headers=headers)
    assert r.status_code == 200
    assert r.json() == {"exit_code": 0, "stdout": "ran:echo hi", "stderr": ""}


def test_sandbox_endpoints_full_lifecycle(monkeypatch):
    _FakeVolume._store.clear()
    _FakeVolume._backups.clear()
    _FakeVolume._helper_calls.clear()
    _FakeContainer.events.clear()
    monkeypatch.setenv("NODE_AUTH_TOKEN", "tok-123")
    monkeypatch.setattr("app.utils.sandbox_service.LocalSandboxVolume", _FakeVolume)
    monkeypatch.setattr(node_main.app.state, "sandbox", _FakeSandboxService(), raising=False)

    client = TestClient(node_main.app)
    headers = {"Authorization": "Bearer tok-123"}

    # Upload & read
    put = client.put("/sandbox/contacts/42/file", params={"user_id": 3, "path": "projects/app/hello.txt"}, content=b"hello world", headers=headers)
    assert put.status_code == 200
    assert put.json()["path"] == "projects/app/hello.txt"

    get = client.get("/sandbox/contacts/42/file", params={"user_id": 3, "path": "projects/app/hello.txt"}, headers=headers)
    assert get.status_code == 200
    assert get.content == b"hello world"
    assert get.headers["X-Filename"] == "hello.txt"

    # Volumes, stats, entries, info, projects
    vols = client.get("/sandbox/volumes", headers=headers)
    assert vols.status_code == 200
    assert vols.json() == {"volumes": [{"user_id": 3, "contact_id": 42}]}

    stats = client.get("/sandbox/contacts/42/stats", params={"user_id": 3}, headers=headers)
    assert stats.status_code == 200
    assert stats.json()["stats"]["projects/app/hello.txt"][0] == 11

    entries = client.get("/sandbox/contacts/42/entries", params={"user_id": 3, "path": "projects/app"}, headers=headers)
    assert entries.status_code == 200
    assert entries.json()["entries"][0]["name"] == "hello.txt"

    # Snapshot, delete, restore
    assert client.post("/sandbox/contacts/42/snapshot", json={"user_id": 3}, headers=headers).status_code == 200
    assert client.delete("/sandbox/contacts/42/path", params={"user_id": 3, "path": "projects/app/hello.txt"}, headers=headers).status_code == 200
    assert client.get("/sandbox/contacts/42/has_file", params={"user_id": 3, "path": "projects/app/hello.txt"}, headers=headers).json()["exists"] is False
    assert client.post("/sandbox/contacts/42/restore", json={"user_id": 3}, headers=headers).status_code == 200
    assert client.get("/sandbox/contacts/42/has_file", params={"user_id": 3, "path": "projects/app/hello.txt"}, headers=headers).json()["exists"] is True

    # Zip & tar streams
    z = client.get("/sandbox/contacts/42/zip", params={"user_id": 3}, headers=headers)
    assert z.status_code == 200
    with zipfile.ZipFile(io.BytesIO(z.content)) as zf:
        assert "files/projects/app/hello.txt" in zf.namelist()

    t = client.get("/sandbox/contacts/42/tar", params={"user_id": 3}, headers=headers)
    assert t.status_code == 200
    with tarfile.open(fileobj=io.BytesIO(t.content), mode="r:") as tf:
        assert "home/projects/app/hello.txt" in tf.getnames()

    # Helper & container lifecycle
    h = client.post("/sandbox/contacts/42/helper", json={"user_id": 3, "command": ["git", "status"]}, headers=headers)
    assert h.status_code == 200 and h.json()["exit_code"] == 0
    assert client.post("/sandbox/contacts/42/reset", json={"user_id": 3}, headers=headers).status_code == 200
    assert client.delete("/sandbox/contacts/42/volume", params={"user_id": 3}, headers=headers).status_code == 200
    assert client.get("/sandbox/contacts/42/exists", params={"user_id": 3}, headers=headers).json()["exists"] is False


def test_sandbox_returns_503_when_disabled(monkeypatch):
    monkeypatch.delenv("NODE_AUTH_TOKEN", raising=False)
    monkeypatch.setattr(node_main.app.state, "sandbox", None, raising=False)
    client = TestClient(node_main.app)
    assert client.get("/sandbox/volumes").status_code == 503
