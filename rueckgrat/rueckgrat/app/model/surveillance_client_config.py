"""Per-host surveillance client settings matching install.sh's 'surveillance' block."""

import re
from typing import Any

from app.model.validation_issue import ValidationIssue

HOST_NAME_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$")


class SurveillanceClientConfig:
    """Represents host.surveillance: {'hub_host': ..., 'hub_port': ...}."""

    DEFAULT_HUB_HOST = "rueckgrat.hub"
    DEFAULT_HUB_PORT = 443

    def __init__(self, hub_host: str = DEFAULT_HUB_HOST, hub_port: int = DEFAULT_HUB_PORT):
        self._hub_host = hub_host.strip()
        self._hub_port = int(hub_port)

    def get_hub_host(self) -> str:
        return self._hub_host

    def set_hub_host(self, hub_host: str) -> None:
        self._hub_host = hub_host.strip()

    def get_hub_port(self) -> int:
        return self._hub_port

    def set_hub_port(self, hub_port: int) -> None:
        self._hub_port = int(hub_port)

    def to_dict(self) -> dict[str, Any]:
        return {
            "hub_host": self._hub_host,
            "hub_port": self._hub_port,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "SurveillanceClientConfig":
        if not isinstance(data, dict):
            return cls()
        hub_host = str(data.get("hub_host") or cls.DEFAULT_HUB_HOST)
        raw_port = data.get("hub_port", cls.DEFAULT_HUB_PORT)
        try:
            hub_port = int(raw_port)
        except (TypeError, ValueError):
            hub_port = cls.DEFAULT_HUB_PORT
        return cls(hub_host=hub_host, hub_port=hub_port)

    def validate(self, scope: str) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        if not self._hub_host:
            issues.append(ValidationIssue(ValidationIssue.ERROR, scope, "Surveillance hub host cannot be empty."))
        elif not HOST_NAME_PATTERN.match(self._hub_host):
            issues.append(ValidationIssue(
                ValidationIssue.ERROR,
                scope,
                f"Invalid surveillance hub host '{self._hub_host}' (use letters, digits, '.', '_', '-').",
            ))
        if not (1 <= self._hub_port <= 65535):
            issues.append(ValidationIssue(
                ValidationIssue.ERROR,
                scope,
                f"Surveillance hub port must be between 1 and 65535 (got {self._hub_port}).",
            ))
        return issues
