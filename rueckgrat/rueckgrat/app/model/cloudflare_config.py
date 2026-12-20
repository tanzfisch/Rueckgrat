"""Top-level Cloudflare tunnel configuration matching install.sh's 'cloudflare' block."""

import re
from typing import Any

from app.model.host_config import HostConfig
from app.model.hub_config import HubConfig
from app.model.validation_issue import ValidationIssue

TOKEN_PATTERN = re.compile(r"^[^ ]+$")


class CloudflareConfig:
    """Represents top-level 'cloudflare' block."""

    def __init__(
        self,
        enabled: bool = False,
        addr: str = "",
        hub_addr: str = "",
        hub_port: int = HubConfig.DEFAULT_PORT,
        token: str = "",
    ):
        self._enabled = bool(enabled)
        self._addr = addr.strip()
        self._hub_addr = hub_addr.strip()
        self._hub_port = int(hub_port)
        self._token = token.strip()

    def is_enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)

    def get_addr(self) -> str:
        return self._addr

    def set_addr(self, addr: str) -> None:
        self._addr = addr.strip()

    def get_hub_addr(self) -> str:
        return self._hub_addr

    def set_hub_addr(self, hub_addr: str) -> None:
        self._hub_addr = hub_addr.strip()

    def get_hub_port(self) -> int:
        return self._hub_port

    def set_hub_port(self, hub_port: int) -> None:
        self._hub_port = int(hub_port)

    def get_token(self) -> str:
        return self._token

    def set_token(self, token: str) -> None:
        self._token = token.strip()

    def sync_from_hosts(self, hosts: list[HostConfig]) -> None:
        """Auto-fills hub_addr and hub_port from the first hub host when enabled."""
        for host in hosts:
            hub = host.get_hub()
            if hub is not None:
                self._hub_addr = host.get_addr()
                self._hub_port = hub.get_port()
                return

    def to_dict(self, hosts: list[HostConfig] | None = None) -> dict[str, Any]:
        if not self._enabled:
            return {"enabled": False}
        hub_addr = self._hub_addr
        hub_port = self._hub_port
        if hosts:
            for host in hosts:
                hub = host.get_hub()
                if hub is not None:
                    if not hub_addr:
                        hub_addr = host.get_addr()
                    if not hub_port:
                        hub_port = hub.get_port()
                    break
        return {
            "enabled": True,
            "addr": self._addr,
            "hub_addr": hub_addr,
            "hub_port": hub_port,
            "token": self._token,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "CloudflareConfig":
        if not isinstance(data, dict):
            return cls()
        raw_port = data.get("hub_port", HubConfig.DEFAULT_PORT)
        try:
            hub_port = int(raw_port)
        except (TypeError, ValueError):
            hub_port = HubConfig.DEFAULT_PORT
        return cls(
            enabled=bool(data.get("enabled", False)),
            addr=str(data.get("addr") or ""),
            hub_addr=str(data.get("hub_addr") or ""),
            hub_port=hub_port,
            token=str(data.get("token") or ""),
        )

    def validate(self, hosts: list[HostConfig]) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        if not self._enabled:
            return issues
        scope = "Cloudflare"
        hub_hosts = [h for h in hosts if h.has_hub()]
        if not hub_hosts:
            issues.append(ValidationIssue(ValidationIssue.ERROR, scope, "Cloudflare requires at least one host with Hub enabled."))
        if not self._addr:
            issues.append(ValidationIssue(ValidationIssue.ERROR, scope, "Cloudflare node IP address cannot be empty."))
        elif not HostConfig.is_valid_ipv4(self._addr):
            issues.append(ValidationIssue(ValidationIssue.ERROR, scope, f"Invalid Cloudflare node IPv4 address '{self._addr}'."))
        effective_hub_addr = self._hub_addr or (hub_hosts[0].get_addr() if hub_hosts else "")
        if not effective_hub_addr:
            issues.append(ValidationIssue(ValidationIssue.ERROR, scope, "Cloudflare hub address cannot be empty."))
        elif not HostConfig.is_valid_ipv4(effective_hub_addr):
            issues.append(ValidationIssue(ValidationIssue.ERROR, scope, f"Invalid Cloudflare hub IPv4 address '{effective_hub_addr}'."))
        if not (1 <= self._hub_port <= 65535):
            issues.append(ValidationIssue(ValidationIssue.ERROR, scope, f"Cloudflare hub port must be between 1 and 65535 (got {self._hub_port})."))
        if not self._token:
            issues.append(ValidationIssue(ValidationIssue.ERROR, scope, "Cloudflare tunnel token cannot be empty when enabled."))
        elif not TOKEN_PATTERN.match(self._token):
            issues.append(ValidationIssue(ValidationIssue.ERROR, scope, "Cloudflare tunnel token cannot contain spaces."))
        return issues
