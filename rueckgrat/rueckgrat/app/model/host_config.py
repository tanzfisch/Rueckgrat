"""One target machine in the installation configuration, matching install.sh's hosts[] entries."""

import ipaddress
from typing import Any

from app.model.hub_config import HubConfig
from app.model.model_registry import ModelRegistry
from app.model.node_config import NodeConfig
from app.model.surveillance_client_config import SurveillanceClientConfig
from app.model.validation_issue import ValidationIssue


class HostConfig:
    """Represents one host entry in hosts[]: addr, models_dir, and optional node/hub/chat/surveillance."""

    DEFAULT_MODELS_DIR = "/var/lib/Rueckgrat/models"

    def __init__(
        self,
        addr: str = "",
        models_dir: str = DEFAULT_MODELS_DIR,
        node: NodeConfig | None = None,
        hub: HubConfig | None = None,
        chat_enabled: bool = False,
        surveillance: SurveillanceClientConfig | None = None,
    ):
        self._addr = addr.strip()
        self._models_dir = models_dir.strip() or self.DEFAULT_MODELS_DIR
        self._node = node
        self._hub = hub
        self._chat_enabled = bool(chat_enabled)
        self._surveillance = surveillance

    def get_addr(self) -> str:
        return self._addr

    def set_addr(self, addr: str) -> None:
        self._addr = addr.strip()

    def get_models_dir(self) -> str:
        return self._models_dir

    def set_models_dir(self, models_dir: str) -> None:
        self._models_dir = models_dir.strip()

    def has_node(self) -> bool:
        return self._node is not None

    def get_node(self) -> NodeConfig | None:
        return self._node

    def set_node_enabled(self, enabled: bool) -> NodeConfig | None:
        if enabled:
            if self._node is None:
                self._node = NodeConfig()
            return self._node
        self._node = None
        return None

    def has_hub(self) -> bool:
        return self._hub is not None

    def get_hub(self) -> HubConfig | None:
        return self._hub

    def set_hub_enabled(self, enabled: bool) -> HubConfig | None:
        if enabled:
            if self._hub is None:
                self._hub = HubConfig()
            return self._hub
        self._hub = None
        return None

    def is_chat_enabled(self) -> bool:
        return self._chat_enabled

    def set_chat_enabled(self, enabled: bool) -> None:
        self._chat_enabled = bool(enabled)

    def has_surveillance(self) -> bool:
        return self._surveillance is not None

    def get_surveillance(self) -> SurveillanceClientConfig | None:
        return self._surveillance

    def set_surveillance_enabled(self, enabled: bool) -> SurveillanceClientConfig | None:
        if enabled:
            if self._surveillance is None:
                self._surveillance = SurveillanceClientConfig()
            return self._surveillance
        self._surveillance = None
        return None

    def has_any_feature(self) -> bool:
        return self.has_node() or self.has_hub() or self._chat_enabled or self.has_surveillance()

    def summary_badges(self) -> list[str]:
        badges: list[str] = []
        if self._hub is not None:
            badges.append("Hub")
        if self._node is not None:
            badges.append(f"Node ({len(self._node.get_services())})")
        if self._chat_enabled:
            badges.append("Chat")
        if self._surveillance is not None:
            badges.append("Surveillance")
        return badges

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "addr": self._addr,
            "models_dir": self._models_dir,
        }
        if self._node is not None:
            result["node"] = self._node.to_dict()
        if self._hub is not None:
            result["hub"] = self._hub.to_dict()
        if self._chat_enabled:
            result["chat"] = {}
        if self._surveillance is not None:
            result["surveillance"] = self._surveillance.to_dict()
        return result

    @classmethod
    def from_dict(cls, data: dict[str, Any], registry: ModelRegistry | None = None) -> "HostConfig":
        if not isinstance(data, dict):
            return cls()
        addr = str(data.get("addr") or "")
        models_dir = str(data.get("models_dir") or cls.DEFAULT_MODELS_DIR)
        node = NodeConfig.from_dict(data["node"], registry) if isinstance(data.get("node"), dict) else None
        hub = HubConfig.from_dict(data["hub"]) if isinstance(data.get("hub"), dict) else None
        chat_enabled = isinstance(data.get("chat"), dict)
        surveillance = (
            SurveillanceClientConfig.from_dict(data["surveillance"])
            if isinstance(data.get("surveillance"), dict)
            else None
        )
        return cls(
            addr=addr,
            models_dir=models_dir,
            node=node,
            hub=hub,
            chat_enabled=chat_enabled,
            surveillance=surveillance,
        )

    @staticmethod
    def is_valid_ipv4(addr: str) -> bool:
        try:
            ipaddress.IPv4Address(addr)
            return True
        except ValueError:
            return False

    def validate(self, index: int, registry: ModelRegistry | None = None) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        scope = f"Host {self._addr}" if self._addr else f"Host #{index + 1}"
        if not self._addr:
            issues.append(ValidationIssue(ValidationIssue.ERROR, scope, "Host IP address cannot be empty."))
        elif not self.is_valid_ipv4(self._addr):
            issues.append(ValidationIssue(ValidationIssue.ERROR, scope, f"Invalid IPv4 address '{self._addr}'."))
        if not self._models_dir:
            issues.append(ValidationIssue(ValidationIssue.ERROR, scope, "Models directory cannot be empty."))
        if not self.has_any_feature():
            issues.append(ValidationIssue(ValidationIssue.WARNING, scope, "No features selected for this host."))
        if self._node is not None:
            issues.extend(self._node.validate(scope, registry))
        if self._hub is not None:
            issues.extend(self._hub.validate(scope))
        if self._node is not None and self._hub is not None and self._node.get_port() == self._hub.get_port():
            issues.append(ValidationIssue(
                ValidationIssue.ERROR,
                scope,
                f"Hub and Node cannot share the same port ({self._hub.get_port()}).",
            ))
        if self._surveillance is not None:
            issues.extend(self._surveillance.validate(f"{scope} / Surveillance"))
        return issues
