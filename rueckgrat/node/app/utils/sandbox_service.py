"""#245 Node-side sandbox service and HTTP endpoints, reusing the shared Docker sandbox engine."""
from __future__ import annotations

import asyncio
import io
import tempfile
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.common import get_logger
from app.common.sandbox_docker import (
    CHUNK,
    SANDBOX_IMAGE,
    SPOOL_BYTES,
    LocalSandboxContainer,
    LocalSandboxVolume,
    SandboxReaper,
    docker_client,
)

logger = get_logger()


class SandboxService:
    """Manages local Docker sandboxes on a sandbox-role node and runs SandboxReaper."""

    def __init__(self) -> None:
        self._reaper = SandboxReaper()
        self._started = False

    def preload(self) -> None:
        if not self._started:
            self._reaper.start()
            self._started = True

    def stop(self) -> None:
        if self._started:
            self._reaper.stop()
            self._started = False

    def ready(self) -> bool:
        try:
            client = docker_client()
            client.ping()
            client.images.get(SANDBOX_IMAGE)
            return True
        except Exception as e:
            logger.debug(f"sandbox not ready: {e!r}")
            return False

    @staticmethod
    def volume(user_id: int, contact_id: int) -> LocalSandboxVolume:
        return LocalSandboxVolume(user_id, contact_id)

    @staticmethod
    def container(user_id: int, contact_id: int) -> LocalSandboxContainer:
        return LocalSandboxContainer(LocalSandboxVolume(user_id, contact_id))


class _ContactBody(BaseModel):
    user_id: int = 0


class _ExecBody(BaseModel):
    user_id: int = 0
    command: str
    timeout: int = 60


class _ReserveProjectBody(BaseModel):
    user_id: int = 0
    name: str


class _PathBody(BaseModel):
    user_id: int = 0
    path: str


class _MoveBody(BaseModel):
    user_id: int = 0
    source: str
    target: str


class _CopyBody(BaseModel):
    user_id: int = 0
    source: str
    target: str
    skip: list[str] = []


class _HelperBody(BaseModel):
    user_id: int = 0
    command: list[str]
    read_only: bool = True
    network_disabled: bool = True
    mem_limit: str = "128m"
    timeout: int = 30
    environment: Optional[dict[str, str]] = None
    label: str = "helper"


def create_sandbox_router() -> APIRouter:
    router = APIRouter(prefix="/sandbox", tags=["sandbox"])

    def _service(request: Request) -> SandboxService:
        svc = getattr(request.app.state, "sandbox", None)
        if svc is None:
            raise HTTPException(status_code=503, detail="sandbox service is not enabled on this node")
        return svc

    @router.get("/volumes")
    def list_volumes(request: Request, user_id: Optional[int] = None) -> dict[str, Any]:
        _service(request)
        vols = LocalSandboxVolume.all(user_id)
        return {"volumes": [{"user_id": v.user_id, "contact_id": v.contact_id} for v in vols]}

    @router.get("/contacts/{contact_id}/exists")
    def volume_exists(contact_id: int, request: Request, user_id: int = 0) -> dict[str, bool]:
        svc = _service(request)
        return {"exists": svc.volume(user_id, contact_id).exists()}

    @router.post("/contacts/{contact_id}/exec")
    def exec_command(contact_id: int, body: _ExecBody, request: Request) -> dict[str, Any]:
        svc = _service(request)
        code, stdout, stderr = svc.container(body.user_id, contact_id).run(body.command, body.timeout)
        return {"exit_code": code, "stdout": stdout, "stderr": stderr}

    @router.post("/contacts/{contact_id}/reset")
    def reset_container(contact_id: int, body: _ContactBody, request: Request) -> dict[str, bool]:
        svc = _service(request)
        svc.container(body.user_id, contact_id).reset()
        return {"ok": True}

    @router.post("/contacts/{contact_id}/record")
    def record_packages(contact_id: int, body: _ContactBody, request: Request) -> dict[str, bool]:
        svc = _service(request)
        svc.container(body.user_id, contact_id).record()
        return {"ok": True}

    @router.post("/contacts/{contact_id}/stop_processes")
    def stop_processes(contact_id: int, body: _ContactBody, request: Request) -> dict[str, bool]:
        svc = _service(request)
        svc.container(body.user_id, contact_id).stop_processes()
        return {"ok": True}

    @router.delete("/contacts/{contact_id}/container")
    def remove_container(contact_id: int, request: Request, user_id: int = 0) -> dict[str, bool]:
        svc = _service(request)
        svc.container(user_id, contact_id).remove()
        return {"ok": True}

    @router.delete("/contacts/{contact_id}/volume")
    def remove_volume(contact_id: int, request: Request, user_id: int = 0) -> dict[str, bool]:
        svc = _service(request)
        svc.volume(user_id, contact_id).remove()
        return {"ok": True}

    @router.get("/contacts/{contact_id}/entries")
    def list_entries(contact_id: int, request: Request, user_id: int = 0, path: str = "") -> dict[str, Any]:
        svc = _service(request)
        try:
            return {"entries": svc.volume(user_id, contact_id).entries(path)}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/contacts/{contact_id}/info")
    def entry_info(contact_id: int, request: Request, user_id: int = 0, path: str = "") -> dict[str, Any]:
        svc = _service(request)
        try:
            return {"info": svc.volume(user_id, contact_id).info(path)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/contacts/{contact_id}/has_file")
    def has_file(contact_id: int, request: Request, user_id: int = 0, path: str = "") -> dict[str, bool]:
        svc = _service(request)
        try:
            return {"exists": svc.volume(user_id, contact_id).has_file(path)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/contacts/{contact_id}/has_project")
    def has_project(contact_id: int, request: Request, user_id: int = 0) -> dict[str, bool]:
        svc = _service(request)
        return {"has_project": svc.volume(user_id, contact_id).has_project()}

    @router.get("/contacts/{contact_id}/projects")
    def list_projects(contact_id: int, request: Request, user_id: int = 0) -> dict[str, Any]:
        svc = _service(request)
        return {"projects": [[name, title] for name, title in svc.volume(user_id, contact_id).projects()]}

    @router.post("/contacts/{contact_id}/reserve_project")
    def reserve_project(contact_id: int, body: _ReserveProjectBody, request: Request) -> dict[str, str]:
        svc = _service(request)
        try:
            return {"name": svc.volume(body.user_id, contact_id).reserve_project(body.name)}
        except OSError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @router.get("/contacts/{contact_id}/file")
    def read_file(contact_id: int, request: Request, user_id: int = 0, path: str = ""):
        svc = _service(request)
        try:
            name, size, chunks = svc.volume(user_id, contact_id).read_file(path)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return StreamingResponse(
            chunks,
            media_type="application/octet-stream",
            headers={"Content-Length": str(size), "X-Filename": name},
        )

    @router.put("/contacts/{contact_id}/file")
    async def upload_file(contact_id: int, request: Request, user_id: int = 0, path: str = "") -> dict[str, str]:
        svc = _service(request)
        vol = svc.volume(user_id, contact_id)
        with tempfile.SpooledTemporaryFile(max_size=SPOOL_BYTES) as spool:
            size = 0
            async for chunk in request.stream():
                if chunk:
                    spool.write(chunk)
                    size += len(chunk)
            spool.seek(0)
            try:
                saved = await asyncio.to_thread(vol.upload, path, spool, size)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            except OSError as exc:
                raise HTTPException(status_code=500, detail=str(exc)) from exc
        return {"path": saved}

    @router.post("/contacts/{contact_id}/mkdir")
    def make_folder(contact_id: int, body: _PathBody, request: Request) -> dict[str, bool]:
        svc = _service(request)
        try:
            svc.volume(body.user_id, contact_id).make_folder(body.path)
            return {"ok": True}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @router.delete("/contacts/{contact_id}/path")
    def delete_path(contact_id: int, request: Request, user_id: int = 0, path: str = "") -> dict[str, bool]:
        svc = _service(request)
        try:
            svc.volume(user_id, contact_id).delete(path)
            return {"ok": True}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @router.post("/contacts/{contact_id}/move")
    def move_path(contact_id: int, body: _MoveBody, request: Request) -> dict[str, bool]:
        svc = _service(request)
        try:
            svc.volume(body.user_id, contact_id).move(body.source, body.target)
            return {"ok": True}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @router.post("/contacts/{contact_id}/copy")
    def copy_path(contact_id: int, body: _CopyBody, request: Request) -> dict[str, bool]:
        svc = _service(request)
        try:
            svc.volume(body.user_id, contact_id).copy(body.source, body.target, skip=body.skip)
            return {"ok": True}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @router.get("/contacts/{contact_id}/zip")
    def download_zip(contact_id: int, request: Request, user_id: int = 0, path: str = "", exclude: bool = True):
        svc = _service(request)
        spool = tempfile.SpooledTemporaryFile(max_size=SPOOL_BYTES)
        try:
            filename = svc.volume(user_id, contact_id).write_zip(spool, path=path, exclude=exclude)
        except FileNotFoundError as exc:
            spool.close()
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            spool.close()
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except BaseException:
            spool.close()
            raise
        spool.seek(0)

        def chunks():
            try:
                while data := spool.read(CHUNK):
                    yield data
            finally:
                spool.close()

        return StreamingResponse(chunks(), media_type="application/zip", headers={"X-Filename": filename})

    @router.get("/contacts/{contact_id}/tar")
    def download_tar(contact_id: int, request: Request, user_id: int = 0, path: str = ""):
        svc = _service(request)
        try:
            stream = svc.volume(user_id, contact_id).stream_archive(path)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return StreamingResponse(stream, media_type="application/x-tar")

    @router.get("/contacts/{contact_id}/stats")
    def volume_stats(contact_id: int, request: Request, user_id: int = 0, path: str = "") -> dict[str, Any]:
        svc = _service(request)
        try:
            stats = svc.volume(user_id, contact_id).stats(path)
            return {"stats": {k: [v[0], v[1]] for k, v in stats.items()}}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/contacts/{contact_id}/snapshot")
    def snapshot_volume(contact_id: int, body: _ContactBody, request: Request) -> dict[str, bool]:
        svc = _service(request)
        try:
            svc.volume(body.user_id, contact_id).snapshot()
            return {"ok": True}
        except OSError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @router.post("/contacts/{contact_id}/restore")
    def restore_volume(contact_id: int, body: _ContactBody, request: Request) -> dict[str, bool]:
        svc = _service(request)
        try:
            svc.volume(body.user_id, contact_id).restore()
            return {"ok": True}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @router.post("/contacts/{contact_id}/helper")
    def run_helper(contact_id: int, body: _HelperBody, request: Request) -> dict[str, Any]:
        svc = _service(request)
        try:
            code, stdout, stderr = svc.volume(body.user_id, contact_id).run_helper(
                body.command,
                read_only=body.read_only,
                network_disabled=body.network_disabled,
                mem_limit=body.mem_limit,
                timeout=body.timeout,
                environment=body.environment,
                label=body.label,
            )
            return {"exit_code": code, "stdout": stdout, "stderr": stderr}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    return router
