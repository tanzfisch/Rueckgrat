"""#245 the sandbox container of one contact (SandboxContainer):
delegates transparently to the contact's pinned sandbox node over Cluster CA HTTPS + NODE_AUTH_TOKEN when sandbox nodes
are configured in Infrastructure, and falls back to the shared LocalSandboxContainer (local Docker) otherwise."""
from __future__ import annotations

from typing import Tuple

from app.common import get_logger
from app.common.sandbox_docker import (
    APT_PACKAGES,
    CAPABILITIES,
    CPUS,
    ENVIRONMENT,
    FALLBACK_RUNTIME,
    GVISOR,
    GVISOR_SUID,
    IDLE_MINUTES,
    LABEL,
    MEMORY_GB,
    MOUNT_PATH,
    PACKAGE,
    PIDS,
    REAP_SECONDS,
    RECORD_PACKAGES,
    REPLAY_TIMEOUT,
    RUNTIME,
    SANDBOX_IMAGE,
    SANDBOX_USER,
    SESSIONS,
    STOP_SECONDS,
    LocalSandboxContainer,
    SandboxReaper,
    _containers,
    _image_id,
    _outdated,
    _text,
    docker_client,
    runtime,
)
from app.utils.sandbox_volume import SandboxVolume

logger = get_logger()


class SandboxContainer(LocalSandboxContainer):
    """Per-contact sandbox container, transparently routing to remote sandbox nodes when configured."""

    def __init__(self, volume: SandboxVolume):
        super().__init__(volume)

    def _remote_node(self):
        return self.volume._remote_node() if isinstance(self.volume, SandboxVolume) else None

    def run(self, command: str, timeout: int) -> Tuple[int, str, str]:
        node = self._remote_node()
        if node is None:
            return super().run(command, timeout)
        router = SandboxVolume.router()
        resp = router.request(
            node,
            "POST",
            f"/contacts/{self.volume.contact_id}/exec",
            json={"user_id": self.volume.user_id, "command": command, "timeout": int(timeout)},
            timeout=int(timeout) + 30,
        )
        router.raise_for_status(resp)
        data = resp.json()
        return int(data["exit_code"]), str(data.get("stdout") or ""), str(data.get("stderr") or "")

    def reset(self) -> None:
        node = self._remote_node()
        if node is None:
            return super().reset()
        router = SandboxVolume.router()
        resp = router.request(
            node,
            "POST",
            f"/contacts/{self.volume.contact_id}/reset",
            json={"user_id": self.volume.user_id},
        )
        router.raise_for_status(resp)

    def record(self) -> None:
        node = self._remote_node()
        if node is None:
            return super().record()
        router = SandboxVolume.router()
        resp = router.request(
            node,
            "POST",
            f"/contacts/{self.volume.contact_id}/record",
            json={"user_id": self.volume.user_id},
        )
        router.raise_for_status(resp)

    def remove(self) -> None:
        node = self._remote_node()
        if node is None:
            return super().remove()
        router = SandboxVolume.router()
        resp = router.request(
            node,
            "DELETE",
            f"/contacts/{self.volume.contact_id}/container",
            params={"user_id": self.volume.user_id},
        )
        router.raise_for_status(resp)

    def stop_processes(self) -> None:
        node = self._remote_node()
        if node is None:
            return super().stop_processes()
        router = SandboxVolume.router()
        resp = router.request(
            node,
            "POST",
            f"/contacts/{self.volume.contact_id}/stop_processes",
            json={"user_id": self.volume.user_id},
        )
        router.raise_for_status(resp)
