"""Per-host Rückgrat hub configuration matching install.sh's 'hub' block."""

import re
import secrets
from typing import Any

from app.model.validation_issue import ValidationIssue

HHMM_PATTERN = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
NAMES_PATTERN = re.compile(r"^ *[A-Za-z0-9._~+-]+( *, *[A-Za-z0-9._~+-]+)* *,? *$")
SECRET_KEY_PATTERN = re.compile(r"^[A-Za-z0-9._~+/=-]{32,}$")


class HubConfig:
    """Represents host.hub with maintenance, tasks, file_share, and optional keys."""

    DEFAULT_PORT = 14223
    DEFAULT_SIGNUP_MODE = "invite"
    SIGNUP_MODES = ("invite", "open")

    DEFAULT_MAINTENANCE_START = "02:00"
    DEFAULT_MAINTENANCE_END = "05:00"
    DEFAULT_MAINTENANCE_BATCH = 50
    DEFAULT_MAINTENANCE_INTERVAL = 15
    DEFAULT_MAINTENANCE_SMALL_BATCH = 10

    DEFAULT_TASKS_MAX = 20
    DEFAULT_TASKS_MIN_INTERVAL = 15

    FILE_SHARE_KINDS = ("none", "webdav", "smb")
    DEFAULT_FILE_SHARE_KIND = "none"
    DEFAULT_FILE_SHARE_EXCLUDE = (
        ".venv,venv,__pycache__,node_modules,.mypy_cache,.pytest_cache,"
        ".ruff_cache,.tox,.nox,.gradle,.cache"
    )
    DEFAULT_SMB_PORT = 445
    DEFAULT_MEILISEARCH_PORT = 8600     # Meilisearch next to NOMAD, on the NOMAD host

    def __init__(
        self,
        port: int = DEFAULT_PORT,
        signup_mode: str = DEFAULT_SIGNUP_MODE,
        secret_key: str = "",
        fetch_allow: str = "",
        nomad_url: str = "",
        meilisearch_port: int = DEFAULT_MEILISEARCH_PORT,
        file_share_kind: str = DEFAULT_FILE_SHARE_KIND,
        file_share_exclude: str = DEFAULT_FILE_SHARE_EXCLUDE,
        smb_port: int = DEFAULT_SMB_PORT,
        maintenance_start: str = DEFAULT_MAINTENANCE_START,
        maintenance_end: str = DEFAULT_MAINTENANCE_END,
        maintenance_batch: int = DEFAULT_MAINTENANCE_BATCH,
        maintenance_interval: int = DEFAULT_MAINTENANCE_INTERVAL,
        maintenance_small_batch: int = DEFAULT_MAINTENANCE_SMALL_BATCH,
        tasks_max: int = DEFAULT_TASKS_MAX,
        tasks_min_interval: int = DEFAULT_TASKS_MIN_INTERVAL,
    ):
        self._port = int(port)
        self._signup_mode = signup_mode.strip() or self.DEFAULT_SIGNUP_MODE
        self._secret_key = secret_key.strip()
        self._fetch_allow = fetch_allow.strip()
        self._nomad_url = self.normalize_nomad_url(nomad_url)
        self._meilisearch_port = int(meilisearch_port)
        self._file_share_kind = file_share_kind.strip().lower() or self.DEFAULT_FILE_SHARE_KIND
        self._file_share_exclude = self.normalize_names_list(file_share_exclude)
        self._smb_port = int(smb_port)
        self._maintenance_start = maintenance_start.strip()
        self._maintenance_end = maintenance_end.strip()
        self._maintenance_batch = int(maintenance_batch)
        self._maintenance_interval = int(maintenance_interval)
        self._maintenance_small_batch = int(maintenance_small_batch)
        self._tasks_max = int(tasks_max)
        self._tasks_min_interval = int(tasks_min_interval)

    @staticmethod
    def generate_secret_key() -> str:
        """Generates a 43-character URL-safe secret key accepted by install.sh's SECRET_KEY_PATTERN."""
        return secrets.token_urlsafe(32)

    @staticmethod
    def normalize_nomad_url(raw: str) -> str:
        """Matches install.sh's nomad_base_url: http(s)://host[:port] without path, empty stays empty."""
        url = raw.replace(" ", "").strip()
        if not url:
            return ""
        if not re.match(r"^https?://", url):
            url = f"http://{url}"
        match = re.match(r"^(https?://[^/]+)", url)
        return match.group(1) if match else url

    @staticmethod
    def normalize_names_list(raw: str) -> str:
        """Matches install.sh's names_list: comma-separated without surrounding spaces."""
        parts = [p.strip() for p in raw.split(",") if p.strip()]
        return ",".join(parts)

    def get_port(self) -> int:
        return self._port

    def set_port(self, port: int) -> None:
        self._port = int(port)

    def get_signup_mode(self) -> str:
        return self._signup_mode

    def set_signup_mode(self, signup_mode: str) -> None:
        self._signup_mode = signup_mode.strip()

    def get_secret_key(self) -> str:
        return self._secret_key

    def set_secret_key(self, secret_key: str) -> None:
        self._secret_key = secret_key.strip()

    def get_fetch_allow(self) -> str:
        return self._fetch_allow

    def set_fetch_allow(self, fetch_allow: str) -> None:
        self._fetch_allow = fetch_allow.strip()

    def get_nomad_url(self) -> str:
        return self._nomad_url

    def set_nomad_url(self, nomad_url: str) -> None:
        self._nomad_url = self.normalize_nomad_url(nomad_url)

    def get_meilisearch_port(self) -> int:
        return self._meilisearch_port

    def set_meilisearch_port(self, meilisearch_port: int) -> None:
        self._meilisearch_port = int(meilisearch_port)

    def get_file_share_kind(self) -> str:
        return self._file_share_kind

    def set_file_share_kind(self, kind: str) -> None:
        self._file_share_kind = kind.strip().lower()

    def get_file_share_exclude(self) -> str:
        return self._file_share_exclude

    def set_file_share_exclude(self, exclude: str) -> None:
        self._file_share_exclude = self.normalize_names_list(exclude)

    def get_smb_port(self) -> int:
        return self._smb_port

    def set_smb_port(self, smb_port: int) -> None:
        self._smb_port = int(smb_port)

    def get_maintenance_start(self) -> str:
        return self._maintenance_start

    def set_maintenance_start(self, start: str) -> None:
        self._maintenance_start = start.strip()

    def get_maintenance_end(self) -> str:
        return self._maintenance_end

    def set_maintenance_end(self, end: str) -> None:
        self._maintenance_end = end.strip()

    def get_maintenance_batch(self) -> int:
        return self._maintenance_batch

    def set_maintenance_batch(self, batch: int) -> None:
        self._maintenance_batch = int(batch)

    def get_maintenance_interval(self) -> int:
        return self._maintenance_interval

    def set_maintenance_interval(self, interval: int) -> None:
        self._maintenance_interval = int(interval)

    def get_maintenance_small_batch(self) -> int:
        return self._maintenance_small_batch

    def set_maintenance_small_batch(self, small_batch: int) -> None:
        self._maintenance_small_batch = int(small_batch)

    def get_tasks_max(self) -> int:
        return self._tasks_max

    def set_tasks_max(self, tasks_max: int) -> None:
        self._tasks_max = int(tasks_max)

    def get_tasks_min_interval(self) -> int:
        return self._tasks_min_interval

    def set_tasks_min_interval(self, min_interval: int) -> None:
        self._tasks_min_interval = int(min_interval)

    def to_dict(self) -> dict[str, Any]:
        file_share: dict[str, Any] = {"kind": self._file_share_kind}
        if self._file_share_kind != "none" and self._file_share_exclude:
            file_share["exclude"] = self._file_share_exclude
        if self._file_share_kind == "smb":
            file_share["port"] = self._smb_port

        result: dict[str, Any] = {
            "port": self._port,
            "signup_mode": self._signup_mode,
            "maintenance": {
                "start": self._maintenance_start,
                "end": self._maintenance_end,
                "batch": self._maintenance_batch,
                "interval": self._maintenance_interval,
                "small_batch": self._maintenance_small_batch,
            },
            "tasks": {
                "max": self._tasks_max,
                "min_interval": self._tasks_min_interval,
            },
            "file_share": file_share,
        }
        if self._secret_key:
            result["secret_key"] = self._secret_key
        if self._fetch_allow:
            result["fetch_allow"] = self._fetch_allow
        if self._nomad_url:
            result["nomad_url"] = self._nomad_url
            # only a port other than the default, as install.sh writes it
            if self._meilisearch_port != self.DEFAULT_MEILISEARCH_PORT:
                result["meilisearch_port"] = self._meilisearch_port
        return result

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "HubConfig":
        if not isinstance(data, dict):
            return cls()
        maint = data.get("maintenance") if isinstance(data.get("maintenance"), dict) else {}
        tasks = data.get("tasks") if isinstance(data.get("tasks"), dict) else {}
        fshare = data.get("file_share") if isinstance(data.get("file_share"), dict) else {}

        kind = str(fshare.get("kind") or cls.DEFAULT_FILE_SHARE_KIND).lower()
        if kind not in cls.FILE_SHARE_KINDS:
            kind = cls.DEFAULT_FILE_SHARE_KIND

        exclude = str(fshare.get("exclude") or cls.DEFAULT_FILE_SHARE_EXCLUDE)
        return cls(
            port=int(data.get("port", cls.DEFAULT_PORT)),
            signup_mode=str(data.get("signup_mode") or cls.DEFAULT_SIGNUP_MODE),
            secret_key=str(data.get("secret_key") or ""),
            fetch_allow=str(data.get("fetch_allow") or ""),
            nomad_url=str(data.get("nomad_url") or ""),
            meilisearch_port=int(data.get("meilisearch_port", cls.DEFAULT_MEILISEARCH_PORT)),
            file_share_kind=kind,
            file_share_exclude=exclude,
            smb_port=int(fshare.get("port", cls.DEFAULT_SMB_PORT)),
            maintenance_start=str(maint.get("start") or cls.DEFAULT_MAINTENANCE_START),
            maintenance_end=str(maint.get("end") or cls.DEFAULT_MAINTENANCE_END),
            maintenance_batch=int(maint.get("batch", cls.DEFAULT_MAINTENANCE_BATCH)),
            maintenance_interval=int(maint.get("interval", cls.DEFAULT_MAINTENANCE_INTERVAL)),
            maintenance_small_batch=int(maint.get("small_batch", cls.DEFAULT_MAINTENANCE_SMALL_BATCH)),
            tasks_max=int(tasks.get("max", cls.DEFAULT_TASKS_MAX)),
            tasks_min_interval=int(tasks.get("min_interval", cls.DEFAULT_TASKS_MIN_INTERVAL)),
        )

    def validate(self, scope: str) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        hub_scope = f"{scope} / Hub"
        if not (1 <= self._port <= 65535):
            issues.append(ValidationIssue(ValidationIssue.ERROR, hub_scope, f"Hub port must be between 1 and 65535 (got {self._port})."))
        if self._signup_mode not in self.SIGNUP_MODES:
            issues.append(ValidationIssue(ValidationIssue.ERROR, hub_scope, f"signup_mode must be 'invite' or 'open' (got '{self._signup_mode}')."))
        if not HHMM_PATTERN.match(self._maintenance_start):
            issues.append(ValidationIssue(ValidationIssue.ERROR, hub_scope, f"Maintenance start must be HH:MM (got '{self._maintenance_start}')."))
        if not HHMM_PATTERN.match(self._maintenance_end):
            issues.append(ValidationIssue(ValidationIssue.ERROR, hub_scope, f"Maintenance end must be HH:MM (got '{self._maintenance_end}')."))
        if self._maintenance_batch < 0:
            issues.append(ValidationIssue(ValidationIssue.ERROR, hub_scope, f"Maintenance batch must be >= 0 (got {self._maintenance_batch})."))
        if self._maintenance_interval < 0:
            issues.append(ValidationIssue(ValidationIssue.ERROR, hub_scope, f"Maintenance interval must be >= 0 (got {self._maintenance_interval})."))
        if self._maintenance_small_batch < 0:
            issues.append(ValidationIssue(ValidationIssue.ERROR, hub_scope, f"Maintenance small_batch must be >= 0 (got {self._maintenance_small_batch})."))
        if self._tasks_max < 1:
            issues.append(ValidationIssue(ValidationIssue.ERROR, hub_scope, f"Tasks max must be >= 1 (got {self._tasks_max})."))
        if self._tasks_min_interval < 1:
            issues.append(ValidationIssue(ValidationIssue.ERROR, hub_scope, f"Tasks min_interval must be >= 1 (got {self._tasks_min_interval})."))
        if self._file_share_kind not in self.FILE_SHARE_KINDS:
            issues.append(ValidationIssue(ValidationIssue.ERROR, hub_scope, f"file_share.kind must be none, webdav, or smb (got '{self._file_share_kind}')."))
        elif self._file_share_kind != "none":
            if self._file_share_exclude and not NAMES_PATTERN.match(self._file_share_exclude):
                issues.append(ValidationIssue(
                    ValidationIssue.ERROR,
                    hub_scope,
                    "file_share.exclude must be comma-separated names (A-Z, a-z, 0-9, ., _, ~, +, -).",
                ))
            if self._file_share_kind == "smb" and not (1 <= self._smb_port <= 65535):
                issues.append(ValidationIssue(ValidationIssue.ERROR, hub_scope, f"SMB port must be between 1 and 65535 (got {self._smb_port})."))
        if self._nomad_url and not (1 <= self._meilisearch_port <= 65535):
            issues.append(ValidationIssue(ValidationIssue.ERROR, hub_scope, f"Meilisearch port must be between 1 and 65535 (got {self._meilisearch_port})."))
        if self._secret_key:
            if not SECRET_KEY_PATTERN.match(self._secret_key):
                issues.append(ValidationIssue(
                    ValidationIssue.ERROR,
                    hub_scope,
                    "Hub secret key must be at least 32 characters using A-Z, a-z, 0-9, ., _, ~, +, /, =, -.",
                ))
        else:
            issues.append(ValidationIssue(
                ValidationIssue.WARNING,
                hub_scope,
                "Hub secret key is empty; the hub will fall back to its public default key unless generated.",
            ))
        return issues
