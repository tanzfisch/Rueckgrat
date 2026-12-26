"""#245 the persistent sandbox files of one contact (SandboxVolume):
delegates transparently to the contact's pinned sandbox node over Cluster CA HTTPS + NODE_AUTH_TOKEN when one or more
sandbox nodes are configured in Infrastructure, and falls back to the shared LocalSandboxVolume (local Docker) for
non-cluster/dev setups and unit tests."""
from __future__ import annotations

import hashlib
import io
import posixpath
import re
import tarfile
import threading
from typing import BinaryIO, Iterable, Iterator, Optional

import requests

from app.common import get_logger
from app.common.sandbox_docker import (
    AGENT_FOLDER,
    APT_PACKAGES,
    BACKUP_LATEST,
    BACKUP_MAX_MB,
    BACKUP_SAFETY,
    BACKUP_TIMEOUT,
    CHUNK,
    CONVENTIONS_FILE,
    DOCUMENTS,
    EXCLUDED,
    FIND_FORMAT,
    HASH_CHARS,
    IMAGES,
    INDEX_DB,
    INDEX_FILE,
    LABEL,
    LAYOUT,
    LIMIT_SCRIPT,
    MAX_PROJECT_NAME,
    MAX_PROJECT_TRIES,
    MOUNT_PATH,
    NO_SNAPSHOT,
    OLD_PROJECT_FILE,
    PROJECT_FILE,
    PROJECTS,
    READER_TIMEOUT,
    RESTORE_SCRIPT,
    SANDBOX_IMAGE,
    SANDBOX_UID,
    SANDBOX_USER,
    SHELL_STATE,
    SNAPSHOT_SCRIPT,
    SPOOL_BYTES,
    STALE_DAYS,
    TODO_FILE,
    TTS,
    WORKDIR,
    LocalSandboxVolume,
    _ChunkReader,
    _NOT_A_FILE,
    _zip_info,
    docker_client,
)
from app.utils.text_files import sanitize_relative_path

logger = get_logger()

BUILT = re.compile(
    rf"(?:^|/)(?:build|cmake-build-[^/]*|CMakeFiles|dist|target|{re.escape(AGENT_FOLDER)})/|\.(?:o|obj|a|so|pyc|class|exe)$"
)

_HTTP_TIMEOUT = 60
_BACKUP_HTTP_TIMEOUT = BACKUP_TIMEOUT + 30


class SandboxRouter:
    """Routes per-contact sandbox operations to pinned sandbox nodes (spread per contact across multiple nodes
    using resource-headroom-aware placement that reserves resources for configured services)."""

    def __init__(self) -> None:
        self._db = None
        self._infrastructure = None
        self._headroom_provider = None
        self._lock = threading.Lock()

    def configure(self, db, infrastructure, headroom_provider=None) -> None:
        with self._lock:
            self._db = db
            self._infrastructure = infrastructure
            self._headroom_provider = headroom_provider

    def reset(self) -> None:
        with self._lock:
            self._db = None
            self._infrastructure = None
            self._headroom_provider = None

    def nodes(self) -> list:
        infra = self._infrastructure
        if infra is None:
            return []
        return infra.sandbox_nodes()

    def is_enabled(self) -> bool:
        return bool(self.nodes())

    def has_remote_hosts(self) -> bool:
        infra = self._infrastructure
        return bool(infra and infra.has_remote_sandbox_nodes())

    def resolve_node(self, contact_id: int, explicit_node_id: Optional[str] = None):
        """Returns the WebSocketClientNode handling contact_id, or None for local Docker fallback."""
        infra = self._infrastructure
        if infra is None:
            return None
        pool = infra.sandbox_nodes()
        if not pool:
            return None

        if explicit_node_id:
            node = infra.sandbox_node(explicit_node_id)
            if node is not None:
                return node

        with self._lock:
            db = self._db
            pinned_id = db.get_contact_sandbox_node(contact_id) if db is not None else None
            if pinned_id:
                pinned = infra.sandbox_node(pinned_id)
                if pinned is not None:
                    return pinned
                logger.warning(
                    f"sandbox node {pinned_id!r} for contact {contact_id} is no longer in the sandbox pool; reassigning"
                )

            counts = db.count_contacts_by_sandbox_node() if db is not None else {}
            headroom_map: dict = {}
            if self._headroom_provider is not None:
                try:
                    headroom_map = self._headroom_provider(counts) or {}
                except Exception as e:
                    logger.debug(f"sandbox headroom lookup failed, falling back to contact count: {e!r}")

            def _placement_key(node):
                ready_rank = 0 if node.has("sandbox") else 1
                cnt = counts.get(node.node_id, 0)
                hr = headroom_map.get(node.node_id)
                if isinstance(hr, dict) and "ram_headroom_gb" in hr:
                    return (
                        ready_rank,
                        0 if hr.get("has_headroom", True) else 1,
                        -float(hr.get("ram_headroom_gb", 0.0)),
                        -float(hr.get("disk_headroom_gb", 0.0)),
                        cnt,
                        node.node_id,
                    )
                return (ready_rank, 0, 0.0, 0.0, cnt, node.node_id)

            chosen = min(pool, key=_placement_key)
            if db is not None:
                db.set_contact_sandbox_node(contact_id, chosen.node_id)
            logger.info(f"contact {contact_id} assigned to sandbox node {chosen.node_id} ({chosen.addr}:{chosen.port})")
            return chosen

    @staticmethod
    def request(node, method: str, path: str, *, timeout: int = _HTTP_TIMEOUT, stream: bool = False, **kwargs) -> requests.Response:
        from app.utils.infrastructure import Infrastructure
        url = f"{Infrastructure._node_http_base(node)}/sandbox{path}"
        req_kw = Infrastructure._node_request_kw(node)
        extra_headers = kwargs.pop("headers", None)
        if extra_headers:
            headers = dict(req_kw.get("headers") or {})
            headers.update(extra_headers)
            req_kw["headers"] = headers
        req_kw.update(kwargs)
        return requests.request(method, url, timeout=timeout, stream=stream, **req_kw)

    @staticmethod
    def raise_for_status(response: requests.Response, default_path: str = "") -> None:
        if response.status_code < 400:
            return
        detail = ""
        try:
            body = response.json()
            if isinstance(body, dict) and body.get("detail"):
                detail = str(body["detail"])
        except Exception:
            detail = (response.text or "").strip()[:300]
        if response.status_code == 404:
            raise FileNotFoundError(detail or default_path or "not found")
        if response.status_code == 400:
            raise ValueError(detail or f"invalid request for {default_path}")
        raise OSError(detail or f"sandbox node error {response.status_code}")


_router = SandboxRouter()


class SandboxVolume(LocalSandboxVolume):
    """Per-contact persistent sandbox volume, transparently routing to remote sandbox nodes when configured."""

    def __init__(self, user_id: int, contact_id: int, *, node_id: Optional[str] = None):
        super().__init__(user_id, contact_id)
        self._node_id = str(node_id).strip() if node_id else None

    @classmethod
    def configure(cls, db, infrastructure, headroom_provider=None) -> None:
        _router.configure(db, infrastructure, headroom_provider=headroom_provider)

    @classmethod
    def reset_router(cls) -> None:
        _router.reset()

    @classmethod
    def router(cls) -> SandboxRouter:
        return _router

    @classmethod
    def of_conversation(cls, db, user_id: int, conversation_id: int) -> "SandboxVolume":
        conversation = db.get_conversation(conversation_id)
        if not conversation:
            raise ValueError(f"conversation {conversation_id} not found")
        return cls(user_id, conversation["contact_id"])

    def _remote_node(self):
        return _router.resolve_node(self.contact_id, explicit_node_id=self._node_id)

    def is_remote(self) -> bool:
        return self._remote_node() is not None

    def is_remote_host(self) -> bool:
        node = self._remote_node()
        if node is None:
            return False
        local_addrs = {"host.docker.internal", "127.0.0.1", "localhost", "::1"}
        return str(node.addr).strip().lower() not in local_addrs

    @staticmethod
    def workdir(conversation_id: int) -> str:
        return f"{MOUNT_PATH}/{WORKDIR}/{int(conversation_id)}"

    @staticmethod
    def shell_state(conversation_id: int) -> str:
        return f"{MOUNT_PATH}/{SHELL_STATE}/{int(conversation_id)}"

    @staticmethod
    def document_path(name: str, data: bytes) -> str:
        return SandboxVolume._hashed_path(DOCUMENTS, name, data)

    @staticmethod
    def tts_path(name: str, data: bytes) -> str:
        return SandboxVolume._hashed_path(TTS, name, data)

    @staticmethod
    def _hashed_path(folder: str, name: str, data: bytes) -> str:
        return f"{folder}/{hashlib.sha256(data).hexdigest()[:HASH_CHARS]}/{name}"

    def current_dir(self, conversation_id: int) -> str:
        default = self.clean_path(self.workdir(conversation_id).removeprefix(MOUNT_PATH + "/"))
        try:
            _, _, chunks = self.read_file(f"{self.shell_state(conversation_id)}/cwd".removeprefix(MOUNT_PATH + "/"))
            cwd = b"".join(chunks).decode("utf-8", errors="replace").strip()
        except FileNotFoundError:
            return default
        if cwd == MOUNT_PATH:
            return ""
        try:
            return self.clean_path(cwd.removeprefix(MOUNT_PATH + "/")) if cwd.startswith(MOUNT_PATH + "/") else default
        except ValueError:
            return default

    @staticmethod
    def full_path(path: str) -> Optional[str]:
        path = (path or "").replace("\\", "/").strip()
        if path == MOUNT_PATH or path.startswith(MOUNT_PATH + "/"):
            joined = path.removeprefix(MOUNT_PATH).lstrip("/")
        elif path.startswith("/") or path.startswith("~"):
            if not (path == "~" or path.startswith("~/")):
                raise ValueError(f"{path} is outside your files")
            joined = path[1:].lstrip("/")
        else:
            return None
        return SandboxVolume._inside(path, joined)

    @staticmethod
    def _inside(path: str, joined: str) -> str:
        joined = posixpath.normpath(joined) if joined else ""
        if joined.startswith("..") or joined.startswith("/"):
            raise ValueError(f"{path} is outside your files")
        return SandboxVolume.clean_path("" if joined == "." else joined)

    @staticmethod
    def file_path(path: str) -> Optional[str]:
        full = SandboxVolume.full_path(path)
        if full is None:
            return None
        if not full or sanitize_relative_path(full) != full:
            raise ValueError(f"{path} is not a valid path for a file (no hidden files or folders, at most 8 folders deep)")
        return full

    def resolve(self, path: str, conversation_id: int | None = None) -> str:
        full = self.full_path(path)
        if full is not None:
            return full
        path = (path or "").replace("\\", "/").strip()
        base = self.current_dir(conversation_id) if conversation_id is not None else ""
        return self._inside(path, posixpath.join(base, path))

    def read_paths(self, paths: list[str], conversation_id: int, max_bytes: int) -> Iterator[tuple[str, bytes]]:
        for path in paths:
            try:
                real = self.resolve(path, conversation_id)
                files = sorted(self.files(real, max_bytes=max_bytes))
            except FileNotFoundError:
                raise ValueError(f"{path} is not in your files")
            except ValueError:
                raise ValueError(f"{path} is not a path in your files")
            if not files:
                raise ValueError(f"{path} has no files")
            for name, _, data in files:
                if data is None:
                    raise ValueError(f"{name} is larger than {max_bytes // (1024 * 1024)} MB")
                yield name, data

    def open_file(self, path: str) -> BinaryIO:
        _, _, chunks = self.read_file(path)
        return io.BufferedReader(_ChunkReader(chunks), CHUNK)

    def write_file(self, path: str, data: bytes) -> str:
        return self.upload(path, io.BytesIO(data), len(data))

    # ---------------------------------------------------------------- routed volume operations

    def exists(self) -> bool:
        node = self._remote_node()
        if node is None:
            return super().exists()
        resp = _router.request(node, "GET", f"/contacts/{self.contact_id}/exists", params={"user_id": self.user_id})
        _router.raise_for_status(resp)
        return bool(resp.json().get("exists"))

    @classmethod
    def all(cls, user_id: int | None = None) -> list["SandboxVolume"]:
        nodes = _router.nodes()
        if not nodes:
            return [cls(v.user_id, v.contact_id) for v in LocalSandboxVolume.all(user_id)]
        seen: set[int] = set()
        result: list[SandboxVolume] = []
        params = {"user_id": int(user_id)} if user_id is not None else {}
        for node in nodes:
            try:
                resp = _router.request(node, "GET", "/volumes", params=params)
                _router.raise_for_status(resp)
                for item in resp.json().get("volumes") or []:
                    cid = int(item["contact_id"])
                    if cid in seen:
                        continue
                    seen.add(cid)
                    result.append(cls(int(item["user_id"]), cid, node_id=node.node_id))
            except Exception as e:
                logger.debug(f"sandbox volumes not listed on {node.node_id}: {e!r}")
        return result

    def has_file(self, path: str) -> bool:
        node = self._remote_node()
        if node is None:
            return super().has_file(path)
        path = self.clean_path(path)
        if not path:
            return False
        resp = _router.request(
            node, "GET", f"/contacts/{self.contact_id}/has_file", params={"user_id": self.user_id, "path": path}
        )
        _router.raise_for_status(resp, path)
        return bool(resp.json().get("exists"))

    def entries(self, path: str = "") -> list[dict]:
        node = self._remote_node()
        if node is None:
            return super().entries(path)
        path = self.clean_path(path)
        resp = _router.request(
            node, "GET", f"/contacts/{self.contact_id}/entries", params={"user_id": self.user_id, "path": path}
        )
        _router.raise_for_status(resp, path)
        return list(resp.json().get("entries") or [])

    def info(self, path: str) -> Optional[dict]:
        node = self._remote_node()
        if node is None:
            return super().info(path)
        path = self.clean_path(path)
        resp = _router.request(
            node, "GET", f"/contacts/{self.contact_id}/info", params={"user_id": self.user_id, "path": path}
        )
        _router.raise_for_status(resp, path)
        return resp.json().get("info")

    def has_project(self) -> bool:
        node = self._remote_node()
        if node is None:
            return super().has_project()
        resp = _router.request(node, "GET", f"/contacts/{self.contact_id}/has_project", params={"user_id": self.user_id})
        _router.raise_for_status(resp)
        return bool(resp.json().get("has_project"))

    def projects(self) -> list[tuple[str, str]]:
        node = self._remote_node()
        if node is None:
            # use module-level MOUNT_PATH so tests monkeypatching sandbox_volume.MOUNT_PATH keep working
            script = (
                f'for d in {MOUNT_PATH}/{PROJECTS}/*/; do [ -d "$d" ] || continue; f="${{d}}{PROJECT_FILE}"; '
                f'[ -f "$f" ] || f="${{d}}{OLD_PROJECT_FILE}"; '
                f'printf "%s\\t%s\\0" "$(basename "$d")" "$(head -n 1 "$f" 2>/dev/null | cut -c1-200)"; done'
            )
            output = self._output(["sh", "-c", script]) or b""
            projects = [
                tuple(line.split("\t", 1))
                for line in output.decode("utf-8", errors="replace").split("\0")
                if "\t" in line
            ]
            return sorted(((name, first.strip().lstrip("#").strip()) for name, first in projects), key=lambda p: p[0].lower())
        resp = _router.request(node, "GET", f"/contacts/{self.contact_id}/projects", params={"user_id": self.user_id})
        _router.raise_for_status(resp)
        return [(str(item[0]), str(item[1])) for item in (resp.json().get("projects") or [])]

    def reserve_project(self, name: str) -> str:
        node = self._remote_node()
        if node is None:
            return super().reserve_project(name)
        resp = _router.request(
            node, "POST", f"/contacts/{self.contact_id}/reserve_project", json={"user_id": self.user_id, "name": name}
        )
        _router.raise_for_status(resp, name)
        return str(resp.json().get("name") or "")

    def read_file(self, path: str) -> tuple[str, int, Iterator[bytes]]:
        node = self._remote_node()
        if node is None:
            return super().read_file(path)
        path = self.clean_path(path)
        if not path:
            raise FileNotFoundError(path)
        resp = _router.request(
            node, "GET", f"/contacts/{self.contact_id}/file", params={"user_id": self.user_id, "path": path}, stream=True
        )
        if resp.status_code >= 400:
            try:
                _router.raise_for_status(resp, path)
            finally:
                resp.close()
        filename = resp.headers.get("X-Filename") or posixpath.basename(path)
        size = int(resp.headers.get("Content-Length") or 0)

        def chunks() -> Iterator[bytes]:
            try:
                for chunk in resp.iter_content(chunk_size=CHUNK):
                    if chunk:
                        yield chunk
            finally:
                resp.close()

        return filename, size, chunks()

    def upload(self, path: str, source: BinaryIO, size: int) -> str:
        node = self._remote_node()
        if node is None:
            return super().upload(path, source, size)
        path = self.clean_path(path)
        if not path:
            raise ValueError("no file name")

        def body_chunks() -> Iterator[bytes]:
            remaining = int(size)
            while remaining > 0:
                chunk = source.read(min(CHUNK, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

        data = b"" if int(size) == 0 else body_chunks()
        resp = _router.request(
            node,
            "PUT",
            f"/contacts/{self.contact_id}/file",
            params={"user_id": self.user_id, "path": path},
            data=data,
            headers={"Content-Type": "application/octet-stream"},
            timeout=max(_HTTP_TIMEOUT, 300),
        )
        _router.raise_for_status(resp, path)
        return str(resp.json().get("path") or path)

    def make_folder(self, path: str) -> None:
        node = self._remote_node()
        if node is None:
            return super().make_folder(path)
        path = self.clean_path(path)
        resp = _router.request(
            node, "POST", f"/contacts/{self.contact_id}/mkdir", json={"user_id": self.user_id, "path": path}
        )
        _router.raise_for_status(resp, path)

    def delete(self, path: str) -> None:
        node = self._remote_node()
        if node is None:
            return super().delete(path)
        path = self.clean_path(path)
        resp = _router.request(
            node, "DELETE", f"/contacts/{self.contact_id}/path", params={"user_id": self.user_id, "path": path}
        )
        _router.raise_for_status(resp, path)

    def move(self, source: str, target: str) -> None:
        node = self._remote_node()
        if node is None:
            return super().move(source, target)
        resp = _router.request(
            node,
            "POST",
            f"/contacts/{self.contact_id}/move",
            json={"user_id": self.user_id, "source": self.clean_path(source), "target": self.clean_path(target)},
        )
        _router.raise_for_status(resp, source)

    def copy(self, source: str, target: str, skip: Iterable[str] = ()) -> None:
        node = self._remote_node()
        if node is None:
            return super().copy(source, target, skip=skip)
        resp = _router.request(
            node,
            "POST",
            f"/contacts/{self.contact_id}/copy",
            json={
                "user_id": self.user_id,
                "source": self.clean_path(source),
                "target": self.clean_path(target),
                "skip": list(skip),
            },
        )
        _router.raise_for_status(resp, source)

    def write_zip(self, target: BinaryIO, path: str = "", exclude: bool = True) -> str:
        node = self._remote_node()
        if node is None:
            return super().write_zip(target, path=path, exclude=exclude)
        path = self.clean_path(path)
        top = posixpath.basename(path) or "files"
        resp = _router.request(
            node,
            "GET",
            f"/contacts/{self.contact_id}/zip",
            params={"user_id": self.user_id, "path": path, "exclude": "true" if exclude else "false"},
            stream=True,
            timeout=max(_HTTP_TIMEOUT, 300),
        )
        try:
            _router.raise_for_status(resp, path)
            for chunk in resp.iter_content(chunk_size=CHUNK):
                if chunk:
                    target.write(chunk)
            return resp.headers.get("X-Filename") or f"{top}.zip"
        finally:
            resp.close()

    def files(self, path: str = "", exclude: bool = True, max_bytes: int | None = None) -> Iterator[tuple[str, int, bytes | None]]:
        node = self._remote_node()
        if node is None:
            yield from super().files(path=path, exclude=exclude, max_bytes=max_bytes)
            return
        path = self.clean_path(path)
        resp = _router.request(
            node,
            "GET",
            f"/contacts/{self.contact_id}/tar",
            params={"user_id": self.user_id, "path": path},
            stream=True,
            timeout=max(_HTTP_TIMEOUT, 300),
        )
        if resp.status_code >= 400:
            try:
                _router.raise_for_status(resp, path)
            finally:
                resp.close()
        try:
            raw_chunks = (chunk for chunk in resp.iter_content(chunk_size=CHUNK) if chunk)
            first = next(raw_chunks, None)
            if first is None:
                return

            def chained():
                yield first
                yield from raw_chunks

            with tarfile.open(fileobj=_ChunkReader(chained()), mode="r|") as tar:
                for member in tar:
                    parts = [part for part in member.name.split("/")[1:] if part not in ("", ".")]
                    if ".." in parts or (exclude and EXCLUDED.intersection(parts)):
                        continue
                    if member.isfile():
                        data = tar.extractfile(member).read() if max_bytes is None or member.size <= max_bytes else None
                        yield "/".join([part for part in (path, *parts) if part]), member.size, data
        finally:
            resp.close()

    def stats(self, path: str = "") -> dict[str, tuple[int, int]]:
        node = self._remote_node()
        if node is None:
            return super().stats(path)
        path = self.clean_path(path)
        resp = _router.request(
            node, "GET", f"/contacts/{self.contact_id}/stats", params={"user_id": self.user_id, "path": path}
        )
        _router.raise_for_status(resp, path)
        raw = resp.json().get("stats") or {}
        return {str(k): (int(v[0]), int(v[1])) for k, v in raw.items()}

    def snapshot(self) -> None:
        node = self._remote_node()
        if node is None:
            return super().snapshot()
        resp = _router.request(
            node,
            "POST",
            f"/contacts/{self.contact_id}/snapshot",
            json={"user_id": self.user_id},
            timeout=_BACKUP_HTTP_TIMEOUT,
        )
        _router.raise_for_status(resp)

    def restore(self) -> None:
        node = self._remote_node()
        if node is None:
            return super().restore()
        resp = _router.request(
            node,
            "POST",
            f"/contacts/{self.contact_id}/restore",
            json={"user_id": self.user_id},
            timeout=_BACKUP_HTTP_TIMEOUT,
        )
        _router.raise_for_status(resp)

    def run_helper(
        self,
        command: list[str],
        *,
        read_only: bool = True,
        network_disabled: bool = True,
        mem_limit: str = "128m",
        timeout: int = READER_TIMEOUT,
        environment: Optional[dict[str, str]] = None,
        label: str = "helper",
    ) -> tuple[int, str, str]:
        node = self._remote_node()
        if node is None:
            return super().run_helper(
                command,
                read_only=read_only,
                network_disabled=network_disabled,
                mem_limit=mem_limit,
                timeout=timeout,
                environment=environment,
                label=label,
            )
        resp = _router.request(
            node,
            "POST",
            f"/contacts/{self.contact_id}/helper",
            json={
                "user_id": self.user_id,
                "command": command,
                "read_only": read_only,
                "network_disabled": network_disabled,
                "mem_limit": mem_limit,
                "timeout": int(timeout),
                "environment": environment,
                "label": label,
            },
            timeout=int(timeout) + 30,
        )
        _router.raise_for_status(resp)
        data = resp.json()
        return int(data["exit_code"]), str(data.get("stdout") or ""), str(data.get("stderr") or "")

    def remove(self) -> None:
        node = self._remote_node()
        if node is None:
            return super().remove()
        try:
            resp = _router.request(
                node, "DELETE", f"/contacts/{self.contact_id}/volume", params={"user_id": self.user_id}
            )
            _router.raise_for_status(resp)
            logger.info(f"files of contact {self.contact_id} removed on sandbox node {node.node_id}")
        except Exception as e:
            logger.error(f"files of contact {self.contact_id} not removed on {node.node_id}: {repr(e)}")
