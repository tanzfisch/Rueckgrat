"""#245 Shared local Docker sandbox implementation used by both rueckgrat_node (remote/cluster sandboxes)
and rueckgrat_hub (local Docker fallback when no remote sandbox nodes are configured)."""
from __future__ import annotations

import functools
import io
import os
import posixpath
import re
import shlex
import tarfile
import tempfile
import threading
import time
import zipfile
from contextlib import ExitStack, contextmanager
from typing import BinaryIO, Dict, Iterable, Iterator, Optional, Tuple

from .logger import get_logger

logger = get_logger()

MOUNT_PATH = "/home"
SANDBOX_USER = "1000:1000"      # owns the files, the bash tool runs as it
SANDBOX_UID = 1000
STALE_DAYS = 30
LABEL = "rueckgrat.contact_files"
PROJECTS = "projects"
AGENT_FOLDER = ".rueckgrat"
PROJECT_FILE = f"{AGENT_FOLDER}/PROJECT.md"
TODO_FILE = f"{AGENT_FOLDER}/todo.md"
OLD_PROJECT_FILE = "PROJECT.md"
INDEX_FILE = f"{AGENT_FOLDER}/index.md"
INDEX_DB = f"{AGENT_FOLDER}/index.db"
CONVENTIONS_FILE = f"{AGENT_FOLDER}/conventions.md"
WORKDIR = "workdir"
DOCUMENTS = "data/documents"
IMAGES = "data/images"
TTS = "data/tts"
LAYOUT = (PROJECTS, WORKDIR, DOCUMENTS, IMAGES, TTS)
SHELL_STATE = ".cache/rueckgrat/shell"
APT_PACKAGES = ".cache/rueckgrat/apt-packages"
HASH_CHARS = 12
SANDBOX_IMAGE = "rueckgrat-sandbox:latest"
MAX_PROJECT_NAME = 40
MAX_PROJECT_TRIES = 99
READER_TIMEOUT = 30
BACKUP_TIMEOUT = 600
BACKUP_LATEST = "/backup/latest"
BACKUP_SAFETY = "/backup/safety"
BACKUP_MAX_MB = int(os.environ.get("HUB_SANDBOX_BACKUP_MAX_MB") or 0)
SNAPSHOT_SCRIPT = (
    f"rm -rf /backup/next && mkdir -p /backup/next && cp -a {MOUNT_PATH}/. /backup/next/ "
    f"&& rm -rf {BACKUP_LATEST} && mv /backup/next {BACKUP_LATEST}"
)
LIMIT_SCRIPT = (
    f"s=$(du -sm {MOUNT_PATH} | cut -f1); [ \"$s\" -le {{limit}} ] "
    f"|| {{{{ echo \"the files are $s MB, more than the backup limit of {{limit}} MB\" >&2; exit 4; }}}}; "
)
NO_SNAPSHOT = 3
RESTORE_SCRIPT = (
    f"[ -d {BACKUP_LATEST} ] || exit {NO_SNAPSHOT}; rm -rf {BACKUP_SAFETY} && mkdir -p {BACKUP_SAFETY} "
    f"&& cp -a {MOUNT_PATH}/. {BACKUP_SAFETY}/ && find {MOUNT_PATH} -mindepth 1 -delete "
    f"&& cp -a {BACKUP_LATEST}/. {MOUNT_PATH}/"
)
CHUNK = 64 * 1024
SPOOL_BYTES = 32 * 1024 * 1024
FIND_FORMAT = "%y\\t%s\\t%T@\\t%f\\0"
EXCLUDED = frozenset({".git", ".cache", ".local", ".npm", "__pycache__", "node_modules", ".venv", "venv"})
_NOT_A_FILE = (1 << 31) | (1 << 27) | (1 << 26) | (1 << 25) | (1 << 24) | (1 << 21) | (1 << 19)

RUNTIME = os.environ.get("HUB_SANDBOX_RUNTIME") or "runsc"
FALLBACK_RUNTIME = "runc"
GVISOR = "runsc"
GVISOR_SUID = "--allow-suid"
IDLE_MINUTES = float(os.environ.get("HUB_SANDBOX_IDLE_MINUTES") or 24 * 60)
MEMORY_GB = 2
CPUS = 2
PIDS = 256
CAPABILITIES = ["CHOWN", "DAC_OVERRIDE", "FOWNER", "FSETID", "SETUID", "SETGID", "KILL", "AUDIT_WRITE"]
REAP_SECONDS = 60
STOP_SECONDS = 5
SESSIONS = "/tmp/rueckgrat-sessions"
REPLAY_TIMEOUT = 900
PACKAGE = re.compile(r"^[a-z0-9][a-z0-9+.-]+(:[a-z0-9]+)?$")
RECORD_PACKAGES = "/usr/local/sbin/rueckgrat-packages"
ENVIRONMENT = {
    "HOME": MOUNT_PATH,
    "PATH": f"{MOUNT_PATH}/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
    "PIP_NO_CACHE_DIR": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    "GIT_AUTHOR_NAME": "Rueckgrat", "GIT_AUTHOR_EMAIL": "sandbox@rueckgrat.local",
    "GIT_COMMITTER_NAME": "Rueckgrat", "GIT_COMMITTER_EMAIL": "sandbox@rueckgrat.local",
    "MAKEFLAGS": f"-j{CPUS}", "CMAKE_BUILD_PARALLEL_LEVEL": str(CPUS),
    "DEBIAN_FRONTEND": "noninteractive",
}

_lock = threading.Lock()
_locks: Dict[str, threading.Lock] = {}
_used: Dict[str, float] = {}
_busy: Dict[str, int] = {}
_started = time.monotonic()


def docker_client():
    import docker   # only needed when talking to local docker daemon
    return docker.from_env()


def _text(data: Optional[bytes]) -> str:
    return (data or b"").decode("utf-8", errors="replace")


def _zip_info(name: str, member: tarfile.TarInfo) -> zipfile.ZipInfo:
    """a zip entry with the tar member's time and permissions (zip times start in 1980)"""
    info = zipfile.ZipInfo(name, time.localtime(max(member.mtime, 315532800))[:6])
    info.external_attr = (member.mode & 0xFFFF | (0o040000 if member.isdir() else 0o100000)) << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    return info


class _ChunkReader(io.RawIOBase):
    """the chunks docker's get_archive yields as a file to read, for tarfile's stream mode"""
    def __init__(self, chunks: Iterator[bytes]):
        self._chunks = iter(chunks)
        self._rest = b""

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        while not self._rest:
            self._rest = next(self._chunks, None)
            if self._rest is None:
                self._rest = b""
                return 0
        n = min(len(buffer), len(self._rest))
        buffer[:n], self._rest = self._rest[:n], self._rest[n:]
        return n

    def close(self) -> None:
        if not self.closed and hasattr(self._chunks, "close"):
            self._chunks.close()
        super().close()


class LocalSandboxVolume:
    """Local Docker named-volume operations for one contact's persistent sandbox files."""

    def __init__(self, user_id: int, contact_id: int):
        self.user_id = int(user_id)
        self.contact_id = int(contact_id)

    @property
    def name(self) -> str:
        return f"rueckgrat-files-contact-{self.contact_id}"

    @property
    def backup_name(self) -> str:
        return f"rueckgrat-backup-contact-{self.contact_id}"

    @staticmethod
    def clean_path(path: str) -> str:
        path = (path or "").replace("\\", "/").strip()
        if path.startswith("/") or ".." in path.split("/"):
            raise ValueError(f"invalid path {path!r}")
        path = posixpath.normpath(path) if path else ""
        return "" if path == "." else path

    @classmethod
    def _at(cls, path: str) -> str:
        path = cls.clean_path(path)
        if not path:
            raise ValueError("not the root of the files")
        return posixpath.join(MOUNT_PATH, path)

    @staticmethod
    def project_name(text: str) -> str:
        name = re.sub(r"[^a-z0-9]+", "_", str(text or "").strip().rstrip("/").rsplit("/", 1)[-1].lower()).strip("_")
        return name[:MAX_PROJECT_NAME].rstrip("_") or "project"

    def exists(self) -> bool:
        from docker.errors import NotFound
        try:
            docker_client().volumes.get(self.name)
            return True
        except NotFound:
            return False

    @classmethod
    def all(cls, user_id: int | None = None) -> list["LocalSandboxVolume"]:
        filters = {"label": [f"{LABEL}=1"] + ([f"user_id={int(user_id)}"] if user_id is not None else [])}
        return [
            cls(volume.attrs["Labels"]["user_id"], volume.attrs["Labels"]["contact_id"])
            for volume in docker_client().volumes.list(filters=filters)
        ]

    def mount(self, read_only: bool = False):
        from docker.types import Mount
        if not read_only and not self.exists():
            docker_client().volumes.create(
                self.name,
                labels={LABEL: "1", "user_id": str(self.user_id), "contact_id": str(self.contact_id)},
            )
        return Mount(target=MOUNT_PATH, source=self.name, type="volume", read_only=read_only)

    @contextmanager
    def _reader(self, command: list[str] | None = None, read_only: bool = True):
        container = docker_client().containers.create(
            SANDBOX_IMAGE,
            command,
            mounts=[self.mount(read_only=read_only)],
            user=SANDBOX_USER,
            network_disabled=True,
            mem_limit="128m",
            labels={LABEL: "reader"},
        )
        try:
            yield container
        finally:
            container.remove(force=True)

    def _run(self, command: list[str]) -> None:
        with self._reader(command, read_only=False) as container:
            container.start()
            status = container.wait(timeout=READER_TIMEOUT)
            if status.get("StatusCode"):
                error = container.logs(stdout=False, stderr=True).decode("utf-8", errors="replace").strip()
                raise OSError(error or f"{command[0]} failed")

    def _output(self, command: list[str], read_only: bool = True) -> bytes | None:
        if read_only and not self.exists():
            return None
        with self._reader(command, read_only=read_only) as container:
            container.start()
            status = container.wait(timeout=READER_TIMEOUT)
            output = container.logs(stdout=True, stderr=False)
        return None if status.get("StatusCode") else output

    def has_file(self, path: str) -> bool:
        path = self.clean_path(path)
        return bool(path) and self._output(["test", "-e", posixpath.join(MOUNT_PATH, path)]) is not None

    def entries(self, path: str = "") -> list[dict]:
        path = self.clean_path(path)
        if not self.exists():
            if path:
                raise FileNotFoundError(path)
            return []
        folder = posixpath.join(MOUNT_PATH, path) if path else MOUNT_PATH
        output = self._output(["find", folder, "-mindepth", "1", "-maxdepth", "1", "-printf", FIND_FORMAT])
        if output is None:
            raise FileNotFoundError(path)
        return sorted(self._parse_entries(output, path), key=lambda entry: (entry["type"] != "dir", entry["name"].lower()))

    def info(self, path: str) -> Optional[dict]:
        path = self.clean_path(path)
        if not path:
            return {"name": "", "path": "", "type": "dir", "size": 0, "modified": 0}
        output = self._output(["find", posixpath.join(MOUNT_PATH, path), "-maxdepth", "0", "-printf", FIND_FORMAT])
        entries = self._parse_entries(output or b"", posixpath.dirname(path))
        return entries[0] if entries else None

    @staticmethod
    def _parse_entries(output: bytes, folder: str) -> list[dict]:
        kinds = {"d": "dir", "f": "file", "l": "link"}
        entries = []
        for line in output.decode("utf-8", errors="replace").split("\0"):
            if line.count("\t") < 3:
                continue
            kind, size, modified, name = line.split("\t", 3)
            entries.append({
                "name": name,
                "path": posixpath.join(folder, name) if folder else name,
                "type": kinds.get(kind, "other"),
                "size": int(size) if kind != "d" else 0,
                "modified": int(float(modified)),
            })
        return entries

    def has_project(self) -> bool:
        output = self._output([
            "sh", "-c",
            f"find {MOUNT_PATH}/{PROJECTS} {MOUNT_PATH}/{WORKDIR} -mindepth 1 -not -name '.*' -print -quit 2>/dev/null; true",
        ])
        return bool((output or b"").strip())

    def projects(self) -> list[tuple[str, str]]:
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

    def reserve_project(self, name: str) -> str:
        name = self.project_name(name)
        if not self.exists():
            return name
        candidates = [name] + [f"{name}_{i}" for i in range(2, MAX_PROJECT_TRIES + 1)]
        script = (
            f'mkdir -p {MOUNT_PATH}/{PROJECTS} && cd {MOUNT_PATH}/{PROJECTS} && '
            'for n in "$@"; do mkdir -- "$n" 2>/dev/null && { printf %s "$n"; exit 0; }; done; exit 1'
        )
        output = self._output(["sh", "-c", script, "sh", *candidates], read_only=False)
        if not output:
            raise OSError(f"no free project folder for {name}")
        return output.decode("utf-8", errors="replace").strip()

    def read_file(self, path: str) -> tuple[str, int, Iterator[bytes]]:
        from docker.errors import NotFound
        path = self.clean_path(path)
        if not path or not self.exists():
            raise FileNotFoundError(path)
        stack = ExitStack()
        try:
            container = stack.enter_context(self._reader())
            stream, stat = container.get_archive(posixpath.join(MOUNT_PATH, path), chunk_size=CHUNK)
            if stat["mode"] & _NOT_A_FILE:
                raise FileNotFoundError(path)
        except NotFound:
            stack.close()
            raise FileNotFoundError(path)
        except BaseException:
            stack.close()
            raise

        def chunks():
            with stack, tarfile.open(fileobj=_ChunkReader(stream), mode="r|") as archive:
                member = archive.next()
                source = archive.extractfile(member) if member and member.isfile() else None
                while source and (data := source.read(CHUNK)):
                    yield data

        return posixpath.basename(path), int(stat["size"]), chunks()

    def upload(self, path: str, source: BinaryIO, size: int) -> str:
        path = self.clean_path(path)
        if not path:
            raise ValueError("no file name")
        now = time.time()
        with tempfile.SpooledTemporaryFile(max_size=SPOOL_BYTES) as archive:
            with tarfile.open(fileobj=archive, mode="w") as tar:
                parts = path.split("/")
                for depth in range(1, len(parts)):
                    folder = tarfile.TarInfo("/".join(parts[:depth]))
                    folder.type, folder.mode, folder.mtime = tarfile.DIRTYPE, 0o755, now
                    folder.uid = folder.gid = SANDBOX_UID
                    tar.addfile(folder)
                member = tarfile.TarInfo(path)
                member.size, member.mode, member.mtime = size, 0o644, now
                member.uid = member.gid = SANDBOX_UID
                tar.addfile(member, source)
            archive.seek(0)
            with self._reader(read_only=False) as container:
                if not container.put_archive(MOUNT_PATH, archive):
                    raise OSError(f"{path} could not be written")
        return path

    def make_folder(self, path: str) -> None:
        self._run(["mkdir", "--", self._at(path)])

    def delete(self, path: str) -> None:
        self._run(["rm", "-rf", "--", self._at(path)])

    def move(self, source: str, target: str) -> None:
        self._run(["sh", "-c", 'rm -rf -- "$2" && mv -T -- "$1" "$2"', "sh", self._at(source), self._at(target)])

    def copy(self, source: str, target: str, skip: Iterable[str] = ()) -> None:
        script = (
            'src=$1 dst=$2; shift 2; rm -rf -- "$dst" || exit 1; '
            'if [ -d "$src" ] && [ ! -L "$src" ]; then '
            'mkdir -- "$dst" && tar -C "$src" -cf - --no-wildcards "$@" . | tar -C "$dst" -xpf -; '
            'else cp -a -T -- "$src" "$dst"; fi'
        )
        self._run(["sh", "-c", script, "sh", self._at(source), self._at(target), *(f"--exclude={name}" for name in skip)])

    def _walk(self, path: str, exclude: bool) -> Iterator[tuple[list[str], tarfile.TarInfo, tarfile.TarFile]]:
        from docker.errors import NotFound
        if not self.exists():
            if path:
                raise FileNotFoundError(path)
            return
        with self._reader() as container:
            try:
                stream, _ = container.get_archive(
                    posixpath.join(MOUNT_PATH, path) if path else MOUNT_PATH,
                    chunk_size=CHUNK,
                )
            except NotFound:
                raise FileNotFoundError(path)
            with tarfile.open(fileobj=_ChunkReader(stream), mode="r|") as tar:
                for member in tar:
                    parts = [part for part in member.name.split("/")[1:] if part not in ("", ".")]
                    if ".." in parts or (exclude and EXCLUDED.intersection(parts)):
                        continue
                    if member.isdir() or member.isfile():
                        yield parts, member, tar

    def stream_archive(self, path: str = "") -> Iterator[bytes]:
        """Streams raw tar archive of path from a reader container. Empty iterator when no volume and path == ''."""
        from docker.errors import NotFound
        path = self.clean_path(path)
        if not self.exists():
            if path:
                raise FileNotFoundError(path)
            return iter(())
        stack = ExitStack()
        try:
            container = stack.enter_context(self._reader())
            stream, _ = container.get_archive(
                posixpath.join(MOUNT_PATH, path) if path else MOUNT_PATH,
                chunk_size=CHUNK,
            )
        except NotFound:
            stack.close()
            raise FileNotFoundError(path)
        except BaseException:
            stack.close()
            raise

        def chunks():
            with stack:
                for chunk in stream:
                    yield chunk

        return chunks()

    def write_zip(self, target: BinaryIO, path: str = "", exclude: bool = True) -> str:
        path = self.clean_path(path)
        top = posixpath.basename(path) or "files"
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            for parts, member, tar in self._walk(path, exclude):
                name = "/".join([top, *parts])
                if member.isdir():
                    archive.writestr(_zip_info(name + "/", member), b"")
                    continue
                with archive.open(_zip_info(name, member), "w") as out:
                    source = tar.extractfile(member)
                    while data := source.read(CHUNK):
                        out.write(data)
        return f"{top}.zip"

    def files(self, path: str = "", exclude: bool = True, max_bytes: int | None = None) -> Iterator[tuple[str, int, bytes | None]]:
        path = self.clean_path(path)
        for parts, member, tar in self._walk(path, exclude):
            if member.isfile():
                data = tar.extractfile(member).read() if max_bytes is None or member.size <= max_bytes else None
                yield "/".join([part for part in (path, *parts) if part]), member.size, data

    def stats(self, path: str = "") -> dict[str, tuple[int, int]]:
        path = self.clean_path(path)
        return {
            "/".join([part for part in (path, *parts) if part]): (member.size, int(member.mtime))
            for parts, member, _ in self._walk(path, True)
            if member.isfile()
        }

    def own(self, container) -> None:
        folders = " ".join(f"{MOUNT_PATH}/{folder}" for folder in LAYOUT)
        container.exec_run(["sh", "-c", f"mkdir -p {folders} && chown -R {SANDBOX_USER} {MOUNT_PATH}"], user="root")

    def snapshot(self) -> None:
        if self.exists():
            limit = int(os.environ.get("HUB_SANDBOX_BACKUP_MAX_MB") or BACKUP_MAX_MB or 0)
            self._backup((LIMIT_SCRIPT.format(limit=limit) if limit > 0 else "") + SNAPSHOT_SCRIPT)
            logger.info(f"files of contact {self.contact_id} kept in the backup")

    def restore(self) -> None:
        from docker.errors import NotFound
        try:
            docker_client().volumes.get(self.backup_name)
        except NotFound:
            raise FileNotFoundError("no backup of the files")
        self._backup(RESTORE_SCRIPT)
        logger.info(f"files of contact {self.contact_id} restored from the backup")

    def _backup(self, script: str) -> None:
        from docker.errors import NotFound
        from docker.types import Mount
        client = docker_client()
        try:
            client.volumes.get(self.backup_name)
        except NotFound:
            client.volumes.create(
                self.backup_name,
                labels={LABEL: "backup", "user_id": str(self.user_id), "contact_id": str(self.contact_id)},
            )
        container = client.containers.create(
            SANDBOX_IMAGE,
            ["sh", "-c", script],
            user="root",
            network_disabled=True,
            mounts=[self.mount(), Mount(target="/backup", source=self.backup_name, type="volume")],
            cap_drop=["ALL"],
            cap_add=["CHOWN", "DAC_OVERRIDE", "FOWNER", "FSETID"],
            labels={LABEL: "backup"},
        )
        try:
            container.start()
            code = container.wait(timeout=BACKUP_TIMEOUT).get("StatusCode")
            if code == NO_SNAPSHOT:
                raise FileNotFoundError("no backup of the files")
            if code:
                raise OSError(container.logs(stdout=False, stderr=True).decode("utf-8", errors="replace").strip() or "copy failed")
        finally:
            container.remove(force=True)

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
        """Runs a short-lived helper container mounted with this contact's volume (e.g. git_push)."""
        if read_only and not self.exists():
            raise FileNotFoundError("no sandbox files exist for this contact yet")
        kwargs = {
            "mounts": [self.mount(read_only=read_only)],
            "user": SANDBOX_USER,
            "network_disabled": network_disabled,
            "cap_drop": ["ALL"],
            "mem_limit": mem_limit,
            "labels": {LABEL: label},
        }
        if environment:
            kwargs["environment"] = dict(environment)
        container = docker_client().containers.create(SANDBOX_IMAGE, command, **kwargs)
        try:
            container.start()
            status = container.wait(timeout=timeout)
            code = int(status.get("StatusCode") or 0)
            stdout = container.logs(stdout=True, stderr=False).decode("utf-8", errors="replace")
            stderr = container.logs(stdout=False, stderr=True).decode("utf-8", errors="replace")
            return code, stdout, stderr
        finally:
            container.remove(force=True)

    def remove(self) -> None:
        try:
            from docker.errors import NotFound
            LocalSandboxContainer(self).remove()
            for name in (self.name, self.backup_name):
                try:
                    docker_client().volumes.get(name).remove(force=True)
                except NotFound:
                    pass
            logger.info(f"files of contact {self.contact_id} removed")
        except Exception as e:
            logger.error(f"files of contact {self.contact_id} not removed {repr(e)}")


def _image_id() -> str:
    return docker_client().images.get(SANDBOX_IMAGE).id


@functools.lru_cache(maxsize=1)
def runtime() -> str:
    requested = os.environ.get("HUB_SANDBOX_RUNTIME") or RUNTIME
    runtimes = docker_client().info().get("Runtimes") or {}
    if requested in runtimes:
        if requested == GVISOR and GVISOR_SUID not in (runtimes[requested] or {}).get("runtimeArgs", []):
            logger.warning(
                f"the docker runtime {GVISOR} has no {GVISOR_SUID}: sudo fails in the sandboxes. reinstall the agent (rueckgrat/agent/install.sh) "
                f"or: sudo runsc install -- {GVISOR_SUID} && sudo systemctl reload docker"
            )
        return requested
    logger.warning(
        f"the docker runtime {requested} (HUB_SANDBOX_RUNTIME) is not installed on the host: the sandboxes run "
        f"with {FALLBACK_RUNTIME}, root in them (sudo) reaches the host's kernel. install gVisor (rueckgrat/agent/install.sh on the sandbox host) "
        f"or set HUB_SANDBOX_RUNTIME={FALLBACK_RUNTIME}"
    )
    return FALLBACK_RUNTIME


def _outdated(container, image: Optional[str] = None) -> bool:
    return (
        container.attrs.get("Image") != (image or _image_id())
        or (container.attrs.get("HostConfig") or {}).get("Runtime") != runtime()
    )


def _containers(**filters) -> list:
    return docker_client().containers.list(all=True, filters={"label": f"{LABEL}=sandbox", **filters})


class LocalSandboxContainer:
    """Long-lived sandbox container for one contact on the local Docker daemon."""

    def __init__(self, volume: LocalSandboxVolume):
        self.volume = volume

    @property
    def name(self) -> str:
        return f"rueckgrat-sandbox-contact-{self.volume.contact_id}"

    def _lock(self) -> threading.Lock:
        with _lock:
            return _locks.setdefault(self.name, threading.Lock())

    def run(self, command: str, timeout: int) -> Tuple[int, str, str]:
        with _lock:
            _busy[self.name] = _busy.get(self.name, 0) + 1
        try:
            container = self.get()
            session = f"{SESSIONS}/{threading.get_ident()}-{time.monotonic_ns()}"
            try:
                result = container.exec_run(
                    self._command(command, timeout, session),
                    user=SANDBOX_USER,
                    workdir=MOUNT_PATH,
                    demux=True,
                )
            finally:
                container.exec_run(
                    ["sh", "-c", f'pkill -KILL -s "$(cat {session})" 2>/dev/null; rm -f {session}'],
                    user="root",
                )
            stdout, stderr = result.output or (None, None)
            return result.exit_code, _text(stdout), _text(stderr)
        finally:
            with _lock:
                _busy[self.name] -= 1
                _used[self.name] = time.monotonic()

    @staticmethod
    def _command(command: str, timeout: int, session: str) -> list:
        inner = f"mkdir -p {SESSIONS} && echo $$ > {session} && exec timeout {int(timeout)} bash -c {shlex.quote(command)}"
        return ["setsid", "--wait", "sh", "-c", inner]

    def get(self):
        from docker.errors import NotFound
        with self._lock():
            try:
                container = docker_client().containers.get(self.name)
            except NotFound:
                container = None
            if container is not None and _outdated(container):
                logger.info(f"sandbox of contact {self.volume.contact_id}: new image or runtime, made again")
                container.remove(force=True)
                container = None
            if container is None:
                return self._make()
            if container.status != "running":
                container.start()
            return container

    def _make(self):
        container = docker_client().containers.run(
            SANDBOX_IMAGE,
            ["sleep", "infinity"],
            name=self.name,
            hostname="sandbox",
            detach=True,
            init=True,
            user=SANDBOX_USER,
            environment=dict(ENVIRONMENT),
            mounts=[self.volume.mount()],
            runtime=runtime(),
            cap_drop=["ALL"],
            cap_add=CAPABILITIES,
            mem_limit=f"{MEMORY_GB}g",
            nano_cpus=CPUS * 1_000_000_000,
            pids_limit=PIDS,
            labels={LABEL: "sandbox", "user_id": str(self.volume.user_id), "contact_id": str(self.volume.contact_id)},
        )
        self.volume.own(container)
        logger.info(f"sandbox of contact {self.volume.contact_id} made ({runtime()})")
        self._replay(container)
        return container

    def _replay(self, container) -> None:
        record = container.exec_run(["cat", f"{MOUNT_PATH}/{APT_PACKAGES}"], user="root")
        packages = [] if record.exit_code else (record.output or b"").decode("utf-8", errors="replace").split()
        valid = [package for package in packages if PACKAGE.match(package)]
        if len(valid) < len(packages):
            logger.warning(
                f"sandbox of contact {self.volume.contact_id}: invalid package names skipped "
                f"{sorted(set(packages) - set(valid))}"
            )
        if not valid:
            return
        names = " ".join(valid)
        script = (
            f"apt-get update -qq && {{ apt-get install -y -qq {names} "
            f"|| for p in {names}; do apt-get install -y -qq $p; done; }}"
        )
        result = container.exec_run(["timeout", str(REPLAY_TIMEOUT), "sh", "-c", script], user="root", demux=True)
        stderr = _text((result.output or (None, None))[1]).strip()
        if result.exit_code:
            logger.warning(
                f"sandbox of contact {self.volume.contact_id}: packages {names} not all installed again "
                f"({result.exit_code}) {stderr[-500:]}"
            )
        else:
            logger.info(f"sandbox of contact {self.volume.contact_id}: packages installed again: {names}")

    def reset(self) -> None:
        self.remove()
        if self.volume.exists():
            self.volume.delete(APT_PACKAGES)

    def record(self) -> None:
        from docker.errors import NotFound
        with self._lock():
            try:
                container = docker_client().containers.get(self.name)
            except NotFound:
                return
            if container.status != "running":
                container.start()
            container.exec_run([RECORD_PACKAGES], user="root")

    def remove(self) -> None:
        from docker.errors import NotFound
        with self._lock():
            try:
                docker_client().containers.get(self.name).remove(force=True)
                logger.info(f"sandbox of contact {self.volume.contact_id} removed")
            except NotFound:
                pass

    def stop_processes(self) -> None:
        from docker.errors import NotFound
        try:
            container = docker_client().containers.get(self.name)
        except NotFound:
            return
        if container.status == "running":
            container.exec_run(["pkill", "-KILL", "-u", str(SANDBOX_USER.split(":")[0])], user="root")


class SandboxReaper:
    """stops the sandbox containers idle for IDLE_MINUTES (no command), and when it starts removes those of an older
    image or another runtime (made again on their next use). without docker it does nothing"""

    def __init__(self):
        self._stop = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._run, name="sandbox reaper", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def renew(self) -> None:
        image = _image_id()
        for container in _containers():
            if _outdated(container, image):
                container.remove(force=True)
                logger.info(f"sandbox {container.name}: older image or other runtime, removed")

    def reap(self) -> None:
        now = time.monotonic()
        idle_minutes = float(os.environ.get("HUB_SANDBOX_IDLE_MINUTES") or IDLE_MINUTES)
        for container in _containers(status="running"):
            with _lock:
                idle = not _busy.get(container.name) and now - _used.get(container.name, _started) >= idle_minutes * 60
            if idle:
                container.stop(timeout=STOP_SECONDS)
                logger.info(f"sandbox {container.name}: idle, stopped")

    def _run(self) -> None:
        try:
            self.renew()
        except Exception as e:
            logger.warning(f"sandboxes not renewed {e!r}")
        while not self._stop.wait(REAP_SECONDS):
            try:
                self.reap()
            except Exception as e:
                logger.debug(f"sandboxes not reaped {e!r}")
