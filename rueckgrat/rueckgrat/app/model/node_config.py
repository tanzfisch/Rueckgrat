"""Per-host Rückgrat node configuration matching install.sh's 'node' block."""

from typing import Any

from app.model.model_registry import ModelRegistry
from app.model.node_service_config import NodeServiceConfig
from app.model.validation_issue import ValidationIssue


class NodeConfig:
    """Represents host.node: {'port': 7346, 'services': [...]}."""

    DEFAULT_PORT = 7346

    def __init__(self, port: int = DEFAULT_PORT, services: list[NodeServiceConfig] | None = None):
        self._port = int(port)
        self._services: list[NodeServiceConfig] = list(services) if services is not None else []

    def get_port(self) -> int:
        return self._port

    def set_port(self, port: int) -> None:
        self._port = int(port)

    def get_services(self) -> list[NodeServiceConfig]:
        return list(self._services)

    def has_service(self, service_type: str) -> bool:
        return self.get_service(service_type) is not None

    def get_service(self, service_type: str) -> NodeServiceConfig | None:
        for svc in self._services:
            if svc.get_type() == service_type:
                return svc
        return None

    def set_service_enabled(
        self,
        service_type: str,
        enabled: bool,
        registry: ModelRegistry | None = None,
    ) -> NodeServiceConfig | None:
        existing = self.get_service(service_type)
        if enabled:
            if existing is not None:
                return existing
            created = NodeServiceConfig.create_default(service_type, registry)
            self._services.append(created)
            self._sort_services()
            return created
        if existing is not None:
            self._services = [s for s in self._services if s.get_type() != service_type]
        return None

    def _sort_services(self) -> None:
        order = {t: i for i, t in enumerate(NodeServiceConfig.ALL_TYPES)}
        self._services.sort(key=lambda s: order.get(s.get_type(), 999))

    def to_dict(self) -> dict[str, Any]:
        return {
            "port": self._port,
            "services": [s.to_dict() for s in self._services],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None, registry: ModelRegistry | None = None) -> "NodeConfig":
        if not isinstance(data, dict):
            return cls()
        raw_port = data.get("port", cls.DEFAULT_PORT)
        try:
            port = int(raw_port)
        except (TypeError, ValueError):
            port = cls.DEFAULT_PORT
        services: list[NodeServiceConfig] = []
        seen: set[str] = set()
        for raw_svc in data.get("services") or []:
            if isinstance(raw_svc, dict) and raw_svc.get("type"):
                svc = NodeServiceConfig.from_dict(raw_svc, registry)
                services.append(svc)
                seen.add(svc.get_type())
        # Legacy compatibility: install.sh parse_host_config also reads node.modules
        for raw_mod in data.get("modules") or []:
            if isinstance(raw_mod, dict) and raw_mod.get("type"):
                mod_type = str(raw_mod["type"])
                if mod_type not in seen:
                    services.append(NodeServiceConfig.from_dict(raw_mod, registry))
                    seen.add(mod_type)
        node = cls(port=port, services=services)
        node._sort_services()
        return node

    def validate(self, scope: str, registry: ModelRegistry | None = None) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        node_scope = f"{scope} / Node"
        if not (1 <= self._port <= 65535):
            issues.append(ValidationIssue(ValidationIssue.ERROR, node_scope, f"Node port must be between 1 and 65535 (got {self._port})."))
        if not self._services:
            issues.append(ValidationIssue(ValidationIssue.WARNING, node_scope, "Node is enabled but has no services selected."))
        seen_types: set[str] = set()
        used_ports: dict[int, str] = {self._port: "node"}
        for svc in self._services:
            svc_type = svc.get_type()
            if svc_type in seen_types:
                issues.append(ValidationIssue(ValidationIssue.ERROR, node_scope, f"Duplicate service '{svc_type}' on the same node."))
            seen_types.add(svc_type)
            issues.extend(svc.validate(scope, registry))
            if svc.is_llm():
                p = svc.get_port()
                if p in used_ports:
                    issues.append(ValidationIssue(
                        ValidationIssue.ERROR,
                        node_scope,
                        f"Port {p} is used by both '{used_ports[p]}' and '{svc_type}'.",
                    ))
                else:
                    used_ports[p] = svc_type
        return issues
