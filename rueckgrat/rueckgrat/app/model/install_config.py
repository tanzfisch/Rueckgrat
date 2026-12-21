"""Top-level Rückgrat installation configuration compatible with install.sh -c."""

import getpass
import json
import re
import shlex
from pathlib import Path
from typing import Any

from app.model.cloudflare_config import CloudflareConfig
from app.model.default_user_config import DefaultUserConfig
from app.model.host_config import HostConfig
from app.model.model_registry import ModelRegistry
from app.model.node_service_config import NodeServiceConfig
from app.model.validation_issue import ValidationIssue

HF_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")


class InstallConfig:
    """Owns the complete installation configuration written/read by install.sh."""

    def __init__(
        self,
        hosts: list[HostConfig] | None = None,
        cloudflare: CloudflareConfig | None = None,
        users: list[DefaultUserConfig] | None = None,
        hf_token: str = "",
        chat_apk: bool = False,
        sudo_user: str = "",
    ):
        self._hosts: list[HostConfig] = list(hosts) if hosts is not None else []
        self._cloudflare: CloudflareConfig = cloudflare if cloudflare is not None else CloudflareConfig()
        self._users: list[DefaultUserConfig] = list(users) if users is not None else []
        self._hf_token: str = hf_token.strip()
        self._chat_apk: bool = bool(chat_apk)
        # the user for ssh login and sudo, like install.sh -u; empty = the user the application was started with
        self._sudo_user: str = sudo_user.strip()

    @classmethod
    def create_starter(cls, registry: ModelRegistry | None = None) -> "InstallConfig":
        """Creates a new, empty configuration: no hosts, hosts are added or discovered by the user."""
        return cls()

    @staticmethod
    def default_sudo_user() -> str:
        return getpass.getuser()

    def get_sudo_user(self) -> str:
        """The chosen user for ssh login and sudo, the user the application was started with if none was chosen."""
        return self._sudo_user or self.default_sudo_user()

    def set_sudo_user(self, user: str) -> None:
        user = user.strip()
        self._sudo_user = "" if user == self.default_sudo_user() else user

    def get_hosts(self) -> list[HostConfig]:
        return list(self._hosts)

    def add_host(self, host: HostConfig) -> None:
        self._hosts.append(host)

    def remove_host(self, index: int) -> None:
        if 0 <= index < len(self._hosts):
            del self._hosts[index]

    def get_cloudflare(self) -> CloudflareConfig:
        return self._cloudflare

    def get_users(self) -> list[DefaultUserConfig]:
        return list(self._users)

    def add_user(self, user: DefaultUserConfig) -> None:
        self._users.append(user)

    def remove_user(self, index: int) -> None:
        if 0 <= index < len(self._users):
            del self._users[index]

    def get_hf_token(self) -> str:
        return self._hf_token

    def set_hf_token(self, token: str) -> None:
        self._hf_token = token.strip()

    def is_chat_apk_enabled(self) -> bool:
        return self._chat_apk

    def set_chat_apk_enabled(self, enabled: bool) -> None:
        self._chat_apk = bool(enabled)

    def has_llm_service(self) -> bool:
        for host in self._hosts:
            node = host.get_node()
            if node is not None and node.has_service(NodeServiceConfig.TEXT_TO_TEXT):
                return True
        return False

    def first_hub_host(self) -> HostConfig | None:
        for host in self._hosts:
            if host.has_hub():
                return host
        return None

    def to_dict(self, mask_secrets: bool = False) -> dict[str, Any]:
        hosts_data = [h.to_dict() for h in self._hosts]
        cf_data = self._cloudflare.to_dict(self._hosts)
        if mask_secrets:
            for host_dict in hosts_data:
                hub_dict = host_dict.get("hub")
                if isinstance(hub_dict, dict) and hub_dict.get("secret_key"):
                    hub_dict["secret_key"] = "********"
            if cf_data.get("token"):
                cf_data["token"] = "********"

        result: dict[str, Any] = {
            "hosts": hosts_data,
            "cloudflare": cf_data,
            "users": [u.to_dict() for u in self._users],
        }
        if self._hf_token:
            result["hf_token"] = "********" if mask_secrets else self._hf_token
        result["chat_apk"] = self._chat_apk
        result["sudo_user"] = self.get_sudo_user()
        return result

    def to_json(self, mask_secrets: bool = False) -> str:
        return json.dumps(self.to_dict(mask_secrets=mask_secrets), indent=2) + "\n"

    @classmethod
    def from_dict(cls, data: dict[str, Any], registry: ModelRegistry | None = None) -> "InstallConfig":
        if not isinstance(data, dict):
            raise ValueError("Configuration root must be a JSON object.")
        raw_hosts = data.get("hosts")
        if raw_hosts is None:
            raw_hosts = []
        if not isinstance(raw_hosts, list):
            raise ValueError("'hosts' must be a JSON array.")
        hosts = [HostConfig.from_dict(h, registry) for h in raw_hosts if isinstance(h, dict)]
        cloudflare = CloudflareConfig.from_dict(data.get("cloudflare"))
        raw_users = data.get("users") or []
        users = [DefaultUserConfig.from_dict(u) for u in raw_users if isinstance(u, dict)]

        # Match install.sh's config_hf_token fallback for older configs
        hf_token = str(data.get("hf_token") or "")
        if not hf_token:
            for raw_host in raw_hosts:
                if isinstance(raw_host, dict):
                    node_data = raw_host.get("node")
                    if isinstance(node_data, dict) and node_data.get("hf_token"):
                        hf_token = str(node_data["hf_token"])
                        break
        if not hf_token and isinstance(data.get("node"), dict) and data["node"].get("hf_token"):
            hf_token = str(data["node"]["hf_token"])

        chat_apk = bool(data.get("chat_apk", False))
        return cls(
            hosts=hosts,
            cloudflare=cloudflare,
            users=users,
            hf_token=hf_token,
            chat_apk=chat_apk,
            sudo_user=str(data.get("sudo_user") or ""),
        )

    @classmethod
    def from_json(cls, text: str, registry: ModelRegistry | None = None) -> "InstallConfig":
        data = json.loads(text)
        return cls.from_dict(data, registry)

    @classmethod
    def load_file(cls, path: Path | str, registry: ModelRegistry | None = None) -> "InstallConfig":
        content = Path(path).read_text(encoding="utf-8")
        return cls.from_json(content, registry)

    def save_file(self, path: Path | str) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.to_json(mask_secrets=False), encoding="utf-8")

    def validate(self, registry: ModelRegistry | None = None) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        if not self._hosts:
            issues.append(ValidationIssue(ValidationIssue.ERROR, "Hosts", "Add at least one host."))
        seen_addrs: set[str] = set()
        hub_count = 0
        for idx, host in enumerate(self._hosts):
            issues.extend(host.validate(idx, registry))
            addr = host.get_addr()
            if addr:
                if addr in seen_addrs:
                    issues.append(ValidationIssue(ValidationIssue.ERROR, f"Host {addr}", f"Duplicate host address '{addr}'."))
                seen_addrs.add(addr)
            if host.has_hub():
                hub_count += 1

        if self._hosts and not self.has_llm_service():
            issues.append(ValidationIssue(
                ValidationIssue.WARNING,
                "LLM",
                "No host runs text_to_text (llama-server): Rückgrat needs an LLM to answer.",
            ))
        if self._hosts and hub_count == 0:
            issues.append(ValidationIssue(ValidationIssue.WARNING, "Hub", "No host has the Hub enabled."))
        elif hub_count > 1:
            issues.append(ValidationIssue(
                ValidationIssue.WARNING,
                "Hub",
                "More than one host has the Hub enabled; install.sh expects a single hub for Cloudflare and default users.",
            ))

        issues.extend(self._cloudflare.validate(self._hosts))

        seen_users: set[str] = set()
        for idx, user in enumerate(self._users):
            issues.extend(user.validate(idx))
            uname = user.get_name()
            if uname:
                if uname in seen_users:
                    issues.append(ValidationIssue(ValidationIssue.ERROR, "Default users", f"Duplicate default user '{uname}'."))
                seen_users.add(uname)

        if self._hf_token and not HF_TOKEN_PATTERN.match(self._hf_token):
            issues.append(ValidationIssue(
                ValidationIssue.ERROR,
                "Hugging Face",
                "Hugging Face token may only contain A-Z, a-z, 0-9, _, and -.",
            ))

        return issues

    def has_errors(self, registry: ModelRegistry | None = None) -> bool:
        return any(i.is_error() for i in self.validate(registry))

    @staticmethod
    def install_command(file_path: Path | str | None) -> str:
        target = str(file_path) if file_path else "infrastructure.json"
        return f"./install.sh -c {shlex.quote(target)}"
