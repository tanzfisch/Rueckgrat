from __future__ import annotations

import hashlib
import hmac
import logging
import json
import os
import re
import secrets
import ssl
import subprocess
import tempfile
import threading
import urllib.error
import urllib.request
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlparse

from .agent_client import AgentClient, AgentClientError
from .cluster_ca import ClusterCa, ClusterCaError
from app.utils.storage_retention import STORAGE_SETTING_KEYS, StoragePolicy
from .stack_renderer import StackRenderer


class ClusterError(RuntimeError):
    """Domain error for cluster management operations."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self._status_code = status_code

    def get_status_code(self) -> int:
        return self._status_code


class ClusterManager:
    """Manages paired cluster nodes, heartbeats, desired stack revisions, and discovered LAN peers."""

    ONLINE_THRESHOLD_SECONDS = 60
    PEER_TTL_SECONDS = 60
    DEPLOY_STATES = (
        "idle",
        "queued",
        "downloading",
        "downloading_models",
        "extracting",
        "building",
        "starting",
        "canceling",
        "canceled",
        "done",
        "failed",
    )
    DEPLOY_ACTIVE_STATES = ("queued", "downloading", "downloading_models", "extracting", "building", "starting")
    DEPLOY_LOG_TAIL_LINES = 25
    DEPLOY_LOG_TAIL_CHARS = 4096
    DEPLOY_ERROR_CHARS = 4000
    # Deploy runs and agent self-update failures kept per node for the Deploy source of the Logs page.
    DEPLOY_LOG_RUNS_PER_NODE = 20
    DEPLOY_LOG_SERVICE = "deploy"
    AGENT_UPDATE_LOG_SERVICE = "agent-update"

    LLAMA_TUNING_INT_KEYS = ("max_context", "gpu_layers", "n_parallel")
    LLAMA_TUNING_FLOAT_KEYS = ("temp",)
    LLAMA_TUNING_STR_KEYS = ("flash_attn", "extra_args")
    NODE_INT_KEYS = ("node_port", "llama_server_port", "instruct_server_port", "stt_workers")
    NODE_STR_KEYS = ("host_models_dir",)
    # Service-level settings live in cluster settings (advanced_json["service_settings"]) so they follow the
    # service when it moves to another node. Older installs kept them per node; those are the fallback.
    SERVICE_SETTINGS_KEY = "service_settings"
    # JSON list of non-hub services ticked in Cluster Setup, kept in cluster_settings
    ENABLED_ROLES_KEY = "enabled_roles_json"
    # JSON object role -> node id of the Cluster Setup selection auto-saved on change but not applied yet
    SETUP_DRAFT_KEY = "setup_draft_json"
    SERVICE_LEGACY_NODE_KEYS = {
        "llama": "llama_server_port",
        "instruct_llama": "instruct_server_port",
        "stt": "stt_workers",
    }
    SERVICE_ROLES = {"llama": "llama", "instruct_llama": "instruct_llama", "stt": "stt"}
    LEGACY_NODE_SERVICE_KEYS = ("llama_server_port", "instruct_server_port", "stt_workers", "llama", "instruct_llama")
    MODEL_SLOT_ROLES = {
        "llama": ("llama", "hub"),
        "instruct_llama": ("instruct_llama", "hub"),
        "tts": ("tts", "hub"),
        "image_sfw": ("image_gen", "hub"),
        "image_nsfw": ("image_gen", "hub"),
        "camera_detection": ("cameras", "hub"),
    }
    NODE_ADVANCED_KEYS = ("hf_token", "camera_detection", "go2rtc_api_port")

    SETTINGS_SCHEMA_VERSION = 1
    SECRET_KEYS = ("hf_token", "cloudflare_tunnel_token")
    CLUSTER_TEXT_KEYS = (
        "cluster_name",
        "default_source_url",
        "default_source_sha256",
        "local_source_node_id",
        "local_source_dir",
        "hub_url",
        "hub_cert_fingerprint",
    )
    LOCAL_SOURCE_TTL_SECONDS = 900.0
    ALLOW_INTERNET_HUB_MANAGER_KEY = "allow_internet_hub_manager"   # #326 default off: Hub Management is LAN-only
    AGENT_UPDATE_KEYS = {"version": "agent_update_version", "download_url": "agent_update_url", "sha256": "agent_update_sha256"}

    def __init__(
        self,
        db,
        renderer: StackRenderer | None = None,
        agent_client: AgentClient | None = None,
    ) -> None:
        self._db = db
        self._renderer = renderer or StackRenderer()
        self._agent_client = agent_client or AgentClient()
        self._ca = ClusterCa(self._db)
        self._lock = threading.Lock()
        self._agent_release_cache: dict[tuple[str, str], dict] = {}
        self._discovered_peers: dict[str, tuple[float, dict]] = {}
        # token -> (expires_at_monotonic, archive_path, sha256_hex)
        self._local_source_archives: dict[str, tuple[float, Path, str]] = {}
        self._active_local_source_token: str = ""
        self._active_local_source_fallback_hub_url: str = ""
        # #337 GitHub branches for the source branch pickers: (fetched_at_monotonic, branch names)
        self._github_branches_cache: tuple[float, list[str]] | None = None
        self._github_branches_lock = threading.Lock()
        # agent binary download probes: url -> (checked_at_monotonic, downloadable)
        self._agent_binary_probe_cache: dict[str, tuple[float, bool]] = {}
        self._agent_binary_probe_lock = threading.Lock()
        self._init_tables()
        self._ensure_default_settings()
        self._migrate_legacy_storage_settings()
        self._bootstrap_local_hub_node()
        if ClusterCa.DEFAULT_CA_PATH.parent.is_dir():
            self._ca.sync_ca_file()

    def get_cluster_ca(self) -> ClusterCa:
        return self._ca

    def _init_tables(self) -> None:
        with self._db.get_connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS cluster_nodes (
                    node_id TEXT PRIMARY KEY,
                    hostname TEXT NOT NULL DEFAULT '',
                    agent_url TEXT NOT NULL DEFAULT '',
                    cert_fingerprint TEXT NOT NULL DEFAULT '',
                    auth_token TEXT NOT NULL,
                    mode TEXT NOT NULL DEFAULT 'worker',
                    cluster_name TEXT NOT NULL DEFAULT '',
                    roles_json TEXT NOT NULL DEFAULT '[]',
                    gpu_backend TEXT NOT NULL DEFAULT 'cpu',
                    source_url TEXT NOT NULL DEFAULT '',
                    source_sha256 TEXT NOT NULL DEFAULT '',
                    desired_revision TEXT NOT NULL DEFAULT '',
                    applied_revision TEXT NOT NULL DEFAULT '',
                    canceled_revision INTEGER NOT NULL DEFAULT 0,
                    hardware_json TEXT NOT NULL DEFAULT '{}',
                    containers_json TEXT NOT NULL DEFAULT '[]',
                    last_seen_at TEXT DEFAULT NULL,
                    last_error TEXT NOT NULL DEFAULT '',
                    agent_version TEXT NOT NULL DEFAULT '',
                    deploy_json TEXT NOT NULL DEFAULT '{}',
                    settings_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
            """)
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(cluster_nodes)")}
            if "deploy_json" not in columns:
                conn.execute("ALTER TABLE cluster_nodes ADD COLUMN deploy_json TEXT NOT NULL DEFAULT '{}'")
            if "settings_json" not in columns:
                conn.execute("ALTER TABLE cluster_nodes ADD COLUMN settings_json TEXT NOT NULL DEFAULT '{}'")
            if "canceled_revision" not in columns:
                conn.execute("ALTER TABLE cluster_nodes ADD COLUMN canceled_revision INTEGER NOT NULL DEFAULT 0")
            if "pending_deploy" not in columns:
                conn.execute("ALTER TABLE cluster_nodes ADD COLUMN pending_deploy INTEGER NOT NULL DEFAULT 0")
            if "last_error_at" not in columns:
                conn.execute("ALTER TABLE cluster_nodes ADD COLUMN last_error_at TEXT NOT NULL DEFAULT ''")
            if "container_commands_json" not in columns:
                conn.execute(
                    "ALTER TABLE cluster_nodes ADD COLUMN container_commands_json TEXT NOT NULL DEFAULT '[]'"
                )
            conn.execute("""
                CREATE TABLE IF NOT EXISTS cluster_node_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    node_id TEXT NOT NULL,
                    service TEXT NOT NULL,
                    run_key TEXT NOT NULL,
                    started_at TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT '',
                    state TEXT NOT NULL DEFAULT '',
                    target TEXT NOT NULL DEFAULT '',
                    message TEXT NOT NULL DEFAULT '',
                    log_text TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '',
                    UNIQUE (node_id, service, run_key)
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS cluster_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
            """)
            conn.commit()

    @staticmethod
    def _initial_secret(env_var: str, *, forbidden: str = "") -> str:
        val = os.environ.get(env_var, "").strip()
        if val and val != forbidden:
            return val
        return secrets.token_hex(32)

    def _ensure_cluster_secret(self, key: str, env_var: str, *, forbidden: str = "") -> str:
        raw_map = self._raw_settings_map()
        existing = (raw_map.get(key) or "").strip()
        if existing and existing != forbidden:
            return existing
        value = self._initial_secret(env_var, forbidden=forbidden)
        with self._db.get_connection() as conn:
            conn.execute(
                "INSERT INTO cluster_settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            conn.commit()
        return value

    def _migrate_legacy_storage_settings(self) -> None:
        raw_adv = self._parse_json_dict(self._raw_settings_map().get("advanced_json"))
        migrated, changed = StoragePolicy.migrate_legacy_camera_days(raw_adv)
        if not changed:
            return
        with self._db.get_connection() as conn:
            conn.execute(
                "INSERT INTO cluster_settings (key, value) VALUES ('advanced_json', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (json.dumps(migrated),),
            )
            conn.commit()

    def _ensure_default_settings(self) -> None:
        defaults = {
            "cluster_id": os.environ.get("RUECKGRAT_CLUSTER_ID", "").strip() or secrets.token_hex(8),
            "cluster_name": os.environ.get("RUECKGRAT_CLUSTER_NAME", "").strip() or "production",
            # Set by the agent's bootstrap stack to the source chosen there (Advanced -> Source).
            "default_source_url": os.environ.get("RUECKGRAT_DEFAULT_SOURCE_URL", "").strip()
            or StackRenderer.DEFAULT_SOURCE_URL,
            "default_source_sha256": "",
            "local_source_node_id": "",
            "local_source_dir": os.environ.get("RUECKGRAT_LOCAL_SOURCE_DIR", "").strip(),
            "hub_url": os.environ.get("RUECKGRAT_HUB_URL", "").strip(),
            "hub_cert_fingerprint": os.environ.get("RUECKGRAT_HUB_CERT_FINGERPRINT", "").strip(),
            "agent_update_version": "",
            "agent_update_url": "",
            "agent_update_sha256": "",
            "models_json": json.dumps(self._renderer._resolve_models(None)),
            "advanced_json": "{}",
            "hf_token": "",
            "cloudflare_tunnel_token": "",
            "hub_secret_key": self._initial_secret("HUB_SECRET_KEY", forbidden="change_this_later"),
            "node_auth_token": self._initial_secret("NODE_AUTH_TOKEN"),
            "llama_api_key": self._initial_secret("LLAMA_API_KEY"),
            "caddy_cert_pem": "",
            "caddy_key_pem": "",
            "caddy_cert_sans": "",
            "caddy_cert_fingerprint": "",
        }
        with self._db.get_connection() as conn:
            for key, value in defaults.items():
                conn.execute(
                    "INSERT OR IGNORE INTO cluster_settings (key, value) VALUES (?, ?)",
                    (key, value),
                )
            conn.commit()

    def _bootstrap_local_hub_node(self) -> None:
        node_id = os.environ.get("RUECKGRAT_HUB_NODE_ID", "").strip()
        auth_token = os.environ.get("RUECKGRAT_HUB_AGENT_TOKEN", "").strip()
        if not node_id or not auth_token:
            return
        settings = self.get_settings()
        with self._db.get_connection() as conn:
            existing = conn.execute(
                "SELECT node_id FROM cluster_nodes WHERE node_id = ?",
                (node_id,),
            ).fetchone()
            if existing is None:
                conn.execute(
                    """
                    INSERT INTO cluster_nodes (
                        node_id, hostname, agent_url, cert_fingerprint, auth_token,
                        mode, cluster_name, roles_json, gpu_backend,
                        desired_revision, applied_revision
                    ) VALUES (?, ?, ?, ?, ?, 'hub', ?, ?, 'cpu', 'bootstrap-1', 'bootstrap-1')
                    """,
                    (
                        node_id,
                        os.environ.get("RUECKGRAT_HUB_HOSTNAME", "").strip(),
                        os.environ.get("RUECKGRAT_HUB_AGENT_URL", "").strip(),
                        os.environ.get("RUECKGRAT_HUB_CERT_FINGERPRINT", "").strip(),
                        auth_token,
                        settings["cluster_name"],
                        json.dumps(["hub"]),
                    ),
                )
                conn.commit()

    def get_cluster_setting(self, key: str) -> str:
        """One stored cluster setting, "" when it was never stored."""
        return self._raw_settings_map().get(key, "")

    def store_cluster_setting(self, key: str, value: str) -> None:
        """Stores one internal cluster setting (e.g. the deployed source fingerprint of the update check)."""
        with self._db.get_connection() as conn:
            conn.execute(
                "INSERT INTO cluster_settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            conn.commit()

    def _raw_settings_map(self) -> dict[str, str]:
        with self._db.get_connection() as conn:
            rows = conn.execute("SELECT key, value FROM cluster_settings").fetchall()
        return {row["key"]: row["value"] for row in rows}

    def _merged_advanced(
        self,
        raw_advanced: dict,
        *,
        hf_token_set: bool,
        cloudflare_tunnel_token_set: bool = False,
        caddy_cert_fingerprint: str = "",
    ) -> dict:
        migrated_raw, _ = StoragePolicy.migrate_legacy_camera_days(raw_advanced)
        merged = dict(StackRenderer.CLUSTER_ADVANCED_DEFAULTS)
        if "storage_camera_days" not in migrated_raw:
            merged["storage_camera_days"] = StoragePolicy.env_camera_days_fallback()
        for key, default_val in StackRenderer.CLUSTER_ADVANCED_DEFAULTS.items():
            if key not in migrated_raw:
                continue
            val = migrated_raw[key]
            if val is None or (isinstance(val, str) and val.strip() == ""):
                continue
            if isinstance(default_val, int):
                try:
                    merged[key] = int(val)
                except (TypeError, ValueError):
                    pass
            else:
                merged[key] = str(val).strip()
        merged["hf_token_set"] = hf_token_set
        merged["cloudflare_tunnel_token_set"] = cloudflare_tunnel_token_set
        merged["caddy_cert_fingerprint"] = caddy_cert_fingerprint
        return merged

    def get_allow_internet_hub_manager(self) -> bool:
        """#326 whether Hub Management may be opened from the internet; False (LAN only) unless switched on."""
        return self.get_cluster_setting(self.ALLOW_INTERNET_HUB_MANAGER_KEY).strip().lower() == "true"

    @staticmethod
    def _parse_bool_setting(value, name: str) -> bool:
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in ("true", "1", "yes", "on"):
            return True
        if text in ("false", "0", "no", "off", ""):
            return False
        raise ClusterError(f"{name} must be true or false", status_code=400)

    def get_settings(self) -> dict:
        data = self._raw_settings_map()
        raw_models = self._parse_json_dict(data.get("models_json"))
        raw_advanced = self._parse_json_dict(data.get("advanced_json"))
        hf_token_set = bool((data.get("hf_token") or "").strip())
        cf_token_set = bool((data.get("cloudflare_tunnel_token") or "").strip())
        caddy_fp = (data.get("caddy_cert_fingerprint") or "").strip()
        result = {
            "cluster_id": data.get("cluster_id", ""),
            "cluster_name": data.get("cluster_name", "production"),
            "default_source_url": data.get("default_source_url", StackRenderer.DEFAULT_SOURCE_URL),
            "default_source_sha256": data.get("default_source_sha256", ""),
            "local_source_node_id": data.get("local_source_node_id", ""),
            "local_source_dir": data.get("local_source_dir", ""),
            "allow_internet_hub_manager": self.get_allow_internet_hub_manager(),
            "hub_url": data.get("hub_url", ""),
            "hub_cert_fingerprint": data.get("hub_cert_fingerprint", ""),
            "agent_update": {
                "version": data.get("agent_update_version", ""),
                "download_url": data.get("agent_update_url", ""),
                "sha256": data.get("agent_update_sha256", ""),
            },
            "models": self._renderer._resolve_models(raw_models),
            "advanced": self._merged_advanced(
                raw_advanced,
                hf_token_set=hf_token_set,
                cloudflare_tunnel_token_set=cf_token_set,
                caddy_cert_fingerprint=caddy_fp,
            ),
        }
        result["nomad"] = self._renderer.resolve_nomad(self._with_legacy_nomad_node(result["advanced"], raw_advanced))
        result["service_settings"] = self._effective_service_settings(raw_advanced)
        # Services switched on in Cluster Setup; None until Cluster Setup was applied or settings were imported
        result["enabled_roles"] = self._stored_enabled_roles(data)
        return result

    def _stored_enabled_roles(self, data: dict[str, str] | None = None) -> list[str] | None:
        raw = (self._raw_settings_map() if data is None else data).get(self.ENABLED_ROLES_KEY)
        if raw is None:
            return None
        return [r for r in self._parse_json_list(raw) if isinstance(r, str) and r != "hub"]

    def _assigned_service_roles(self, nodes: list[dict]) -> set[str]:
        return {
            str(role).strip().lower()
            for node in nodes
            for role in (node.get("roles") or [])
            if str(role).strip().lower() != "hub"
        }

    def get_enabled_roles(self) -> list[str]:
        """Services Cluster Setup should show ticked: the stored selection plus every service assigned to a node."""
        stored = self._stored_enabled_roles() or []
        enabled = set(stored) | self._assigned_service_roles(self.list_nodes())
        return [role for role in StackRenderer.VALID_ROLES if role in enabled and role != "hub"]

    def _normalize_enabled_roles(self, raw) -> list[str]:
        if not isinstance(raw, list):
            raise ClusterError("cluster.enabled_roles must be a list", status_code=400)
        try:
            cleaned = self._renderer.validate_roles(raw)
        except ValueError as exc:
            raise ClusterError(f"cluster.enabled_roles: {exc}", status_code=400) from exc
        return [role for role in StackRenderer.VALID_ROLES if role in cleaned and role != "hub"]

    def set_enabled_roles(self, roles: list[str]) -> list[str]:
        """Stores the Cluster Setup selection as it was applied (ticked services, assigned or not)."""
        clean = self._normalize_enabled_roles(list(roles))
        with self._db.get_connection() as conn:
            conn.execute(
                "INSERT INTO cluster_settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (self.ENABLED_ROLES_KEY, json.dumps(clean)),
            )
            conn.commit()
        return clean

    def get_setup_draft(self) -> dict[str, str | list[str]] | None:
        """Cluster Setup selection (ticked services -> chosen node(s), ""/[] if none) saved on change but not applied yet."""
        raw = self._raw_settings_map().get(self.SETUP_DRAFT_KEY)
        if raw is None:
            return None
        try:
            parsed = json.loads(raw)
        except ValueError:
            return None
        if not isinstance(parsed, dict):
            return None
        out: dict[str, str | list[str]] = {}
        for role, node in parsed.items():
            if not (isinstance(role, str) and role in StackRenderer.VALID_ROLES and role != "hub"):
                continue
            if isinstance(node, list):
                out[role] = [str(n).strip() for n in node if str(n or "").strip()]
            else:
                out[role] = str(node or "")
        return out

    def set_setup_draft(self, assignments: dict) -> dict[str, str | list[str]]:
        """Auto-saves the Cluster Setup selection without deploying; Apply & Deploy or an import replaces it."""
        if not isinstance(assignments, dict):
            raise ClusterError("cluster.setup_role_assignments must be an object", status_code=400)
        clean_roles = self._normalize_enabled_roles(list(assignments.keys()))
        node_ids = {n["node_id"] for n in self.list_nodes()}
        draft: dict[str, str | list[str]] = {}
        for role in clean_roles:
            raw_val = assignments.get(role)
            if isinstance(raw_val, list):
                draft[role] = [str(n).strip() for n in raw_val if str(n or "").strip() in node_ids]
            else:
                node = str(raw_val or "").strip()
                draft[role] = node if node in node_ids else ""
        with self._db.get_connection() as conn:
            conn.execute(
                "INSERT INTO cluster_settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (self.SETUP_DRAFT_KEY, json.dumps(draft)),
            )
            conn.commit()
        return draft

    def clear_setup_draft(self) -> None:
        with self._db.get_connection() as conn:
            conn.execute("DELETE FROM cluster_settings WHERE key = ?", (self.SETUP_DRAFT_KEY,))
            conn.commit()

    def _stored_service_settings(self, raw_advanced: dict) -> dict:
        stored = raw_advanced.get(self.SERVICE_SETTINGS_KEY)
        if not isinstance(stored, dict):
            return {}
        out = self._normalize_service_settings(stored)
        # a service saved from Cluster Setup (even with every field on default) no longer falls back to node values
        for service in self.SERVICE_ROLES:
            if isinstance(stored.get(service), dict):
                out.setdefault(service, {})
        return out

    def _legacy_service_settings(self, nodes: list[dict]) -> dict:
        """Service settings older installs kept on the nodes: the node running the service first, then any other."""
        legacy: dict = {}
        for service, role in self.SERVICE_ROLES.items():
            ordered = sorted(nodes, key=lambda n: 0 if role in (n.get("roles") or []) else 1)
            block: dict = {}
            port_key = self.SERVICE_LEGACY_NODE_KEYS[service]
            for node in ordered:
                ns = self._normalize_node_settings(node.get("settings") if isinstance(node.get("settings"), dict) else {})
                if port_key not in block and port_key in ns:
                    block[port_key] = ns[port_key]
                if service in ("llama", "instruct_llama") and isinstance(ns.get(service), dict):
                    for key, value in ns[service].items():
                        block.setdefault(key, value)
            if block:
                legacy[service] = block
        return legacy

    def _effective_service_settings(self, raw_advanced: dict, nodes: list[dict] | None = None) -> dict:
        """Cluster-level service settings, falling back per key to legacy per-node values."""
        stored = self._stored_service_settings(raw_advanced)
        legacy = self._legacy_service_settings(self.list_nodes() if nodes is None else nodes)
        out: dict = {}
        for service in self.SERVICE_ROLES:
            block = {} if service in stored else dict(legacy.get(service) or {})
            block.update(stored.get(service) or {})
            if block or service in stored:
                out[service] = block
        return out

    def _normalize_service_settings(self, raw) -> dict:
        if not isinstance(raw, dict):
            return {}
        out: dict = {}
        for service, port_key in self.SERVICE_LEGACY_NODE_KEYS.items():
            block = raw.get(service)
            if not isinstance(block, dict):
                continue
            clean: dict = {}
            val = block.get(port_key)
            if val is not None and not (isinstance(val, str) and val.strip() == ""):
                try:
                    parsed = int(val)
                except (TypeError, ValueError):
                    parsed = 0
                if parsed > 0:
                    if service != "stt" and parsed > 65535:
                        raise ClusterError(f"{port_key} must be between 1 and 65535", status_code=400)
                    if service != "stt" and parsed == StackRenderer.AGENT_RESERVED_PORT:
                        raise ClusterError(
                            f"{port_key} cannot be {StackRenderer.AGENT_RESERVED_PORT} (reserved for rueckgrat-agent)",
                            status_code=400,
                        )
                    clean[port_key] = parsed
            if service in ("llama", "instruct_llama"):
                clean.update(self._normalize_llama_block(block))
            # keep the (possibly empty) block: it marks the service as saved at cluster level
            out[service] = clean
        return out

    def _with_legacy_nomad_node(self, advanced: dict, raw_advanced: dict) -> dict:
        """Older settings could point NOMAD at a paired node (nomad_source "node" + nomad_node_id). NOMAD is a
        plain URL now, so such settings get that node's current address as nomad_node_url until a URL is saved."""
        adv = dict(advanced)
        if str(raw_advanced.get("nomad_source") or "").strip().lower() != "node":
            return adv
        if self._renderer.normalize_nomad_url(raw_advanced.get("nomad_url")):
            return adv
        node_id = str(raw_advanced.get("nomad_node_id") or "").strip()
        node = self.get_node(node_id) if node_id else None
        if node is None:
            return adv
        host = str(node.get("ip") or "").strip() or str(node.get("hostname") or "").strip()
        adv["nomad_source"] = "node"
        adv["nomad_node_url"] = self._renderer.nomad_url_for_host(host)
        return adv

    def _get_internal_advanced(self, settings: dict, *, include_secrets: bool) -> dict:
        adv = dict(settings.get("advanced") or {})
        raw_advanced = self._parse_json_dict(self._raw_settings_map().get("advanced_json"))
        adv = self._with_legacy_nomad_node(adv, raw_advanced)
        adv.pop("hf_token_set", None)
        adv.pop("cloudflare_tunnel_token_set", None)
        adv.pop("caddy_cert_fingerprint", None)
        adv[self.SERVICE_SETTINGS_KEY] = self._effective_service_settings(raw_advanced)
        if include_secrets:
            raw_map = self._raw_settings_map()
            adv["hf_token"] = (raw_map.get("hf_token") or "").strip()
            adv["cloudflare_tunnel_token"] = (raw_map.get("cloudflare_tunnel_token") or "").strip()
            adv["hub_secret_key"] = self._ensure_cluster_secret(
                "hub_secret_key", "HUB_SECRET_KEY", forbidden="change_this_later"
            )
            adv["node_auth_token"] = self._ensure_cluster_secret("node_auth_token", "NODE_AUTH_TOKEN")
            adv["llama_api_key"] = self._ensure_cluster_secret("llama_api_key", "LLAMA_API_KEY")
        else:
            adv["hf_token"] = "***" if settings.get("advanced", {}).get("hf_token_set") else ""
            adv["cloudflare_tunnel_token"] = (
                "***" if settings.get("advanced", {}).get("cloudflare_tunnel_token_set") else ""
            )
            adv["hub_secret_key"] = "***"
            adv["node_auth_token"] = "***"
            adv["llama_api_key"] = "***"
        return adv

    def _normalize_models(self, models: dict, existing: dict) -> dict:
        cleaned = dict(existing)
        for key in StackRenderer.DEFAULT_MODELS:
            if key in models and isinstance(models[key], str) and models[key].strip():
                cleaned[key] = models[key].strip()
        return cleaned

    def _normalize_advanced(self, incoming: dict, existing: dict) -> tuple[dict, str | None, str | None]:
        """Normalizes cluster-level advanced settings; returns (cleaned_dict, next_hf_token, next_cf_token)."""
        cleaned, _ = StoragePolicy.migrate_legacy_camera_days(existing)
        incoming, _ = StoragePolicy.migrate_legacy_camera_days(incoming)
        next_hf_token: str | None = None
        if incoming.get("clear_hf_token"):
            next_hf_token = ""
        elif isinstance(incoming.get("hf_token"), str) and incoming["hf_token"].strip():
            next_hf_token = incoming["hf_token"].strip()

        next_cf_token: str | None = None
        if incoming.get("clear_cloudflare_tunnel_token"):
            next_cf_token = ""
        elif (
            isinstance(incoming.get("cloudflare_tunnel_token"), str)
            and incoming["cloudflare_tunnel_token"].strip()
        ):
            next_cf_token = self._renderer.extract_cloudflare_tunnel_token(incoming["cloudflare_tunnel_token"])

        for key, default_val in StackRenderer.CLUSTER_ADVANCED_DEFAULTS.items():
            if key not in incoming:
                continue
            val = incoming[key]
            if val is None or (isinstance(val, str) and val.strip() == ""):
                cleaned.pop(key, None)
                continue
            if isinstance(default_val, int):
                try:
                    parsed = int(val)
                except (TypeError, ValueError):
                    continue
                if key in ("caddy_http_port", "caddy_https_port"):
                    if parsed == StackRenderer.AGENT_RESERVED_PORT:
                        raise ClusterError(
                            f"{key} cannot be {StackRenderer.AGENT_RESERVED_PORT} (reserved for rueckgrat-agent)",
                            status_code=400,
                        )
                    if parsed < 1 or parsed > 65535:
                        raise ClusterError(f"{key} must be between 1 and 65535", status_code=400)
                if key in STORAGE_SETTING_KEYS:
                    if parsed < 0:
                        raise ClusterError(f"{key} must be 0 or greater", status_code=400)
                    if key == "storage_warn_free_pct" and parsed > 100:
                        raise ClusterError("storage_warn_free_pct must be between 0 and 100", status_code=400)
                cleaned[key] = parsed
            else:
                text = str(val).strip()
                if key == "signup_mode" and text not in ("open", "invite"):
                    continue
                if key == "file_share" and text not in ("none", "webdav", "smb"):
                    continue
                if key in ("hub_docs", "job_worker_json", "camera_detection", "caddy_enabled", "cloudflare_enabled"):
                    text = "true" if text.lower() in ("true", "1", "yes", "on") else "false"
                cleaned[key] = text
                if key == "nomad_url":
                    normalized = StackRenderer.normalize_nomad_url(text)
                    if not normalized:
                        raise ClusterError("nomad_url must be a host or http(s) URL", status_code=400)
                    cleaned[key] = normalized
                if key == "nomad_enabled":
                    cleaned[key] = "true" if text.lower() in ("true", "1", "yes", "on") else "false"
                if key == "nomad_meilisearch_port":
                    if not text.isdigit() or not 1 <= int(text) <= 65535:
                        raise ClusterError("nomad_meilisearch_port must be between 1 and 65535", status_code=400)
                    cleaned[key] = str(int(text))
        # the Advanced tab's NOMAD URL keeps working on its own: a url typed there switches NOMAD on,
        # clearing it there switches NOMAD off
        legacy_node = (
            str(existing.get("nomad_source") or "").strip().lower() == "node"
            and not self._renderer.normalize_nomad_url(existing.get("nomad_url"))
        )
        if (
            "nomad_url" in incoming
            and "nomad_enabled" not in incoming
            and (
                legacy_node
                or StackRenderer.normalize_nomad_url(incoming.get("nomad_url"))
                != StackRenderer.normalize_nomad_url(existing.get("nomad_url"))
            )
        ):
            cleaned["nomad_enabled"] = "true" if str(incoming.get("nomad_url") or "").strip() else "false"
        if "nomad_url" in incoming or "nomad_enabled" in incoming:
            # NOMAD is a plain URL now: drop the old paired-node choice
            cleaned.pop("nomad_source", None)
            cleaned.pop("nomad_node_id", None)
        return cleaned, next_hf_token, next_cf_token

    def _normalize_llama_block(self, raw) -> dict:
        if not isinstance(raw, dict):
            return {}
        out: dict = {}
        for key in self.LLAMA_TUNING_INT_KEYS:
            val = raw.get(key)
            if val is None or (isinstance(val, str) and val.strip() == ""):
                continue
            try:
                out[key] = int(val)
            except (TypeError, ValueError):
                pass
        for key in self.LLAMA_TUNING_FLOAT_KEYS:
            val = raw.get(key)
            if val is None or (isinstance(val, str) and val.strip() == ""):
                continue
            try:
                out[key] = float(val)
            except (TypeError, ValueError):
                pass
        for key in self.LLAMA_TUNING_STR_KEYS:
            val = raw.get(key)
            if val is None:
                continue
            text = str(val).strip()
            if not text:
                continue
            if key == "flash_attn" and text not in ("on", "off", "auto"):
                continue
            out[key] = text
        return out

    def _normalize_node_settings(self, raw: dict | None) -> dict:
        if not isinstance(raw, dict):
            return {}
        out: dict = {}
        for key in self.NODE_STR_KEYS:
            val = raw.get(key)
            if isinstance(val, str) and val.strip():
                cleaned = val.strip()
                if key == "host_models_dir":
                    try:
                        cleaned = StackRenderer.validate_models_dir(cleaned)
                    except ValueError as exc:
                        raise ClusterError(str(exc), status_code=400) from exc
                out[key] = cleaned
        for key in self.NODE_INT_KEYS:
            val = raw.get(key)
            if val is None or (isinstance(val, str) and val.strip() == ""):
                continue
            try:
                parsed = int(val)
                if parsed > 0:
                    out[key] = parsed
            except (TypeError, ValueError):
                pass
        for block_key in ("llama", "instruct_llama"):
            block = self._normalize_llama_block(raw.get(block_key))
            if block:
                out[block_key] = block
        return out


    @staticmethod
    def _draft_node_roles(nodes: list[dict], draft: dict[str, str | list[str]]) -> dict[str, list[str]]:
        """Per-node roles of the auto-saved Cluster Setup selection; nodes that are gone are skipped."""
        from .cluster_planner import ClusterPlanner

        node_ids = {node["node_id"] for node in nodes}
        known: dict[str, str | list[str]] = {}
        for role, target in draft.items():
            if isinstance(target, list):
                known[role] = [n for n in target if n in node_ids]
            else:
                known[role] = target if target in node_ids else ""
        return ClusterPlanner().build_node_roles_from_role_assignments(nodes, known)

    def export_settings(self, *, include_secrets: bool = False) -> dict:
        """Cluster and per-node configuration as a versioned document. Secrets only on request;
        agent auth tokens, TLS private keys and runtime state are never exported."""
        settings = self.get_settings()
        advanced = dict(settings["advanced"])
        for key in ("hf_token_set", "cloudflare_tunnel_token_set", "caddy_cert_fingerprint", "nomad_source", "nomad_node_id", self.SERVICE_SETTINGS_KEY):
            advanced.pop(key, None)
        if settings["nomad"]["url"]:
            advanced["nomad_url"] = settings["nomad"]["url"]
        raw = self._raw_settings_map()
        secrets_out = {
            key: ((raw.get(key) or "").strip() if include_secrets else None)
            for key in self.SECRET_KEYS
        }
        # Cluster Setup auto-saves its selection as a draft until Apply & Deploy: export what Cluster Setup shows
        node_list = self.list_nodes()
        draft = self.get_setup_draft()
        draft_roles = None if draft is None else self._draft_node_roles(node_list, draft)
        enabled_roles = (
            self.get_enabled_roles() if draft is None
            else [role for role in StackRenderer.VALID_ROLES if role in draft and role != "hub"]
        )
        nodes = []
        for node in node_list:
            nodes.append({
                "node_id": node["node_id"],
                "hostname": node["hostname"],
                "ip": node["ip"],
                "mode": node["mode"],
                "roles": list(node["roles"]) if draft_roles is None else draft_roles[node["node_id"]],
                "gpu_backend": node["gpu_backend"],
                "source_url": node["source_url"],
                "source_sha256": node["source_sha256"],
                "settings": dict(node["settings"]),
            })
        return {
            "schema_version": self.SETTINGS_SCHEMA_VERSION,
            "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "secrets_included": bool(include_secrets),
            "cluster": {
                "cluster_id": settings["cluster_id"],
                **{key: settings[key] for key in self.CLUSTER_TEXT_KEYS},
                "allow_internet_hub_manager": settings["allow_internet_hub_manager"],
                "agent_update": dict(settings["agent_update"]),
                "models": dict(settings["models"]),
                "advanced": advanced,
                "service_settings": settings["service_settings"],
                "enabled_roles": enabled_roles,
                "secrets": secrets_out,
            },
            "nodes": nodes,
        }

    @staticmethod
    def _is_blank_secret(value) -> bool:
        return value is None or (isinstance(value, str) and value.strip() in ("", "***"))

    def _match_import_node_in(self, exported: dict, candidates: list[dict]) -> tuple[dict | None, bool]:
        """Match by node id, then by a unique hostname/name, then by a unique ip.
        Returns (match, ambiguous); ambiguous means a hostname or ip fitted more than one candidate."""
        node_id = str(exported.get("node_id") or "").strip()
        for node in candidates:
            if node_id and node["node_id"] == node_id:
                return node, False
        ambiguous = False
        for field in ("hostname", "name"):
            wanted = str(exported.get(field) or "").strip().lower()
            if not wanted:
                continue
            hits = [n for n in candidates if str(n["hostname"] or "").strip().lower() == wanted]
            if len(hits) == 1:
                return hits[0], False
            ambiguous = ambiguous or len(hits) > 1
        for field in ("ip", "address"):
            wanted = str(exported.get(field) or "").strip().lower()
            if not wanted:
                continue
            hits = [n for n in candidates if str(n.get("ip") or "").strip().lower() == wanted]
            if len(hits) == 1:
                return hits[0], False
            ambiguous = ambiguous or len(hits) > 1
        return None, ambiguous

    def _match_import_node(self, exported: dict, nodes: list[dict], taken: set[str]) -> dict | None:
        """Prefers online nodes, so a re-paired host gets the settings instead of its stale offline duplicate
        (even when the exported node id belongs to that duplicate)."""
        free = [n for n in nodes if n["node_id"] not in taken]
        online_free = [n for n in free if n.get("online")]
        match, ambiguous = self._match_import_node_in(exported, online_free)
        if match is not None or ambiguous:
            return match
        return self._match_import_node_in(exported, free)[0]

    def import_settings(self, document: dict) -> dict:
        """Restores an exported document onto the Hub without deploying: revisions are not bumped,
        so the user reviews the result and deploys explicitly. Everything is validated before anything is written."""
        if not isinstance(document, dict):
            raise ClusterError("Settings file must be a JSON object", status_code=400)
        version = document.get("schema_version")
        if isinstance(version, bool) or version != self.SETTINGS_SCHEMA_VERSION:
            raise ClusterError(
                f"Unsupported settings schema_version: {document.get('schema_version')!r} "
                f"(expected {self.SETTINGS_SCHEMA_VERSION})",
                status_code=400,
            )
        cluster = document.get("cluster", {})
        if not isinstance(cluster, dict):
            raise ClusterError("cluster must be an object", status_code=400)
        exported_nodes = document.get("nodes", [])
        if not isinstance(exported_nodes, list) or not all(isinstance(n, dict) for n in exported_nodes):
            raise ClusterError("nodes must be a list of objects", status_code=400)

        current_nodes = self.list_nodes()
        taken: set[str] = set()
        planned: list[tuple[dict, dict]] = []
        unmatched: list[dict] = []
        id_map: dict[str, str] = {}
        for exported in exported_nodes:
            target = self._match_import_node(exported, current_nodes, taken)
            if target is None:
                unmatched.append({
                    "node_id": str(exported.get("node_id") or ""),
                    "hostname": str(exported.get("hostname") or exported.get("name") or ""),
                })
                continue
            taken.add(target["node_id"])
            if exported.get("node_id"):
                id_map[str(exported["node_id"])] = target["node_id"]
            roles = exported.get("roles", target["roles"])
            if not isinstance(roles, list):
                raise ClusterError(f"roles of node {target['node_id']} must be a list", status_code=400)
            gpu = exported.get("gpu_backend", exported.get("gpu_type"))
            node_settings = exported.get("settings")
            if node_settings is not None and not isinstance(node_settings, dict):
                raise ClusterError(f"settings of node {target['node_id']} must be an object", status_code=400)
            try:
                self._renderer.validate_roles(roles)
                if gpu is not None:
                    self._renderer.validate_gpu_backend(str(gpu))
                if node_settings is not None:
                    self._normalize_node_settings(node_settings)
            except (ValueError, ClusterError) as exc:
                raise ClusterError(f"Node {target['hostname'] or target['node_id']}: {exc}", status_code=400) from exc
            planned.append((target, {
                "roles": roles,
                "gpu": None if gpu is None else str(gpu),
                "source_url": exported.get("source_url", exported.get("source_override")),
                "source_sha256": exported.get("source_sha256"),
                "settings": node_settings,
            }))

        models = cluster.get("models")
        if models is not None and not isinstance(models, dict):
            raise ClusterError("cluster.models must be an object", status_code=400)
        advanced = cluster.get("advanced", {})
        if not isinstance(advanced, dict):
            raise ClusterError("cluster.advanced must be an object", status_code=400)
        advanced = {k: v for k, v in advanced.items() if k not in self.SECRET_KEYS and k != self.SERVICE_SETTINGS_KEY}
        service_settings = cluster.get(self.SERVICE_SETTINGS_KEY)
        if service_settings is not None and not isinstance(service_settings, dict):
            raise ClusterError("cluster.service_settings must be an object", status_code=400)
        if service_settings is None:
            # older exports kept LLM ports, llama.cpp tuning and STT workers on the nodes
            legacy_nodes = [
                {"roles": n.get("roles") or [], "settings": n.get("settings") or {}}
                for n in exported_nodes
                if isinstance(n.get("settings") or {}, dict)
            ]
            service_settings = self._legacy_service_settings(legacy_nodes) or None
        if service_settings is not None:
            try:
                self._normalize_service_settings(service_settings)
            except ClusterError:
                raise
        enabled_roles = cluster.get("enabled_roles")
        if enabled_roles is not None:
            enabled_roles = self._normalize_enabled_roles(enabled_roles)
        elif any(not isinstance(n.get("roles") or [], list) for n in exported_nodes):
            raise ClusterError("roles of exported nodes must be a list", status_code=400)
        # older exports have no enabled_roles: the services of all exported nodes (matched or not) were the selection
        legacy_enabled = self._assigned_service_roles([
            n for n in exported_nodes if isinstance(n.get("roles") or [], list)
        ])
        secrets_in = cluster.get("secrets", {})
        if not isinstance(secrets_in, dict):
            raise ClusterError("cluster.secrets must be an object", status_code=400)
        # older exports could point NOMAD at a paired node: turn that into the node's address (NOMAD is a plain URL now)
        if (
            str(advanced.get("nomad_source") or "").strip().lower() == "node"
            and not self._renderer.normalize_nomad_url(advanced.get("nomad_url"))
        ):
            exported_id = str(advanced.get("nomad_node_id") or "").strip()
            target_id = id_map.get(exported_id, exported_id)
            node = next((n for n in current_nodes if n["node_id"] == target_id), None)
            if node is not None:
                host = str(node.get("ip") or "").strip() or str(node.get("hostname") or "").strip()
                advanced["nomad_url"] = self._renderer.nomad_url_for_host(host)
        advanced.pop("nomad_source", None)
        advanced.pop("nomad_node_id", None)
        # the Cloudflare node is stored by node id: follow the id mapping when nodes were matched by hostname
        cf_node = str(advanced.get("cloudflare_node_id") or "").strip()
        if cf_node and cf_node in id_map:
            advanced["cloudflare_node_id"] = id_map[cf_node]
        # older exports carried a manual cloudflare_hub_addr; the address is derived from the node now
        advanced.pop("cloudflare_hub_addr", None)

        secrets_preserved: list[str] = []
        secrets_updated: list[str] = []
        for key in self.SECRET_KEYS:
            if self._is_blank_secret(secrets_in.get(key)):
                secrets_preserved.append(key)
            else:
                advanced[key] = str(secrets_in[key]).strip()
                secrets_updated.append(key)

        raw = self._raw_settings_map()
        before_adv = self._parse_json_dict(raw.get("advanced_json"))
        self._normalize_advanced(advanced, before_adv)
        if models is not None:
            for slot, value in models.items():
                if slot in StackRenderer.DEFAULT_MODELS and not isinstance(value, str):
                    raise ClusterError(f"cluster.models.{slot} must be a string", status_code=400)

        kwargs: dict = {"bump_affected": False}
        for key in self.CLUSTER_TEXT_KEYS:
            if isinstance(cluster.get(key), str):
                kwargs[key] = cluster[key]
        if cluster.get("allow_internet_hub_manager") is not None:
            kwargs["allow_internet_hub_manager"] = self._parse_bool_setting(
                cluster["allow_internet_hub_manager"], "cluster.allow_internet_hub_manager")
        agent_update = cluster.get("agent_update")
        if isinstance(agent_update, dict):
            for field, arg in self.AGENT_UPDATE_KEYS.items():
                if isinstance(agent_update.get(field), str):
                    kwargs[arg] = agent_update[field]
        if models is not None:
            kwargs["models"] = models
        kwargs["advanced"] = advanced
        if service_settings is not None:
            kwargs["service_settings"] = service_settings
            kwargs["replace_service_settings"] = True

        self.update_settings(**kwargs)

        matched = []
        for target, change in planned:
            self.update_node_roles(
                target["node_id"],
                change["roles"],
                gpu_backend=change["gpu"],
                source_url=None if change["source_url"] is None else str(change["source_url"]),
                source_sha256=None if change["source_sha256"] is None else str(change["source_sha256"]),
                node_settings=change["settings"],
                bump_revision=False,
            )
            matched.append({"node_id": target["node_id"], "hostname": target["hostname"]})

        # keep services that could not be placed (unmatched nodes) ticked in Cluster Setup
        if enabled_roles is None:
            enabled_roles = [r for r in legacy_enabled if r in StackRenderer.VALID_ROLES]
        self.set_enabled_roles(sorted(set(enabled_roles) | legacy_enabled))
        self.clear_setup_draft()
        # imported settings are not deployed yet: remember it so Apply & Deploy pushes them even though the DB matches
        self._mark_pending_deploy()

        return {
            "ok": True,
            "cluster_updated": True,
            "matched_nodes": matched,
            "unmatched_nodes": unmatched,
            "secrets_preserved": secrets_preserved,
            "secrets_updated": secrets_updated,
            "deployed": False,
        }

    def bump_node_revision(self, node_id: str) -> dict | None:
        with self._db.get_connection() as conn:
            row = conn.execute("SELECT desired_revision FROM cluster_nodes WHERE node_id = ?", (node_id,)).fetchone()
            if row is None:
                return None
            next_rev = self._next_revision(row["desired_revision"])
            conn.execute(
                "UPDATE cluster_nodes SET desired_revision = ?, pending_deploy = 0 WHERE node_id = ?",
                (next_rev, node_id),
            )
            conn.commit()
        return self.get_node(node_id)

    def _cloudflare_node_id(self, adv_raw: dict, nodes: list[dict]) -> str:
        """Node that runs cloudflared for the stored advanced settings ("" when the tunnel is off)."""
        adv = dict(adv_raw)
        adv.setdefault("cloudflare_enabled", StackRenderer.CLUSTER_ADVANCED_DEFAULTS["cloudflare_enabled"])
        return self._renderer.resolve_cloudflare_node_id(adv, nodes)

    def _mark_pending_deploy(self, node_ids: set[str] | None = None) -> None:
        """Remembers settings saved without a deploy (import, auto-saved settings) until Apply & Deploy pushes them."""
        with self._db.get_connection() as conn:
            if node_ids is None:
                conn.execute("UPDATE cluster_nodes SET pending_deploy = 1")
            else:
                for node_id in node_ids:
                    conn.execute("UPDATE cluster_nodes SET pending_deploy = 1 WHERE node_id = ?", (node_id,))
            conn.commit()

    def _clear_pending_deploy(self, node_ids: set[str]) -> None:
        with self._db.get_connection() as conn:
            for node_id in node_ids:
                conn.execute("UPDATE cluster_nodes SET pending_deploy = 0 WHERE node_id = ?", (node_id,))
            conn.commit()

    def _pending_deploy_node_ids(self) -> set[str]:
        with self._db.get_connection() as conn:
            rows = conn.execute("SELECT node_id FROM cluster_nodes WHERE pending_deploy != 0").fetchall()
        return {row["node_id"] for row in rows}

    def _never_deployed_by_setup(self, node: dict, cf_node: str) -> bool:
        """A node Cluster Setup never deployed and that has no deploy queued: freshly paired (revisions "") or the
        bootstrap hub stack ("bootstrap-1"), while it has something to run besides the bootstrap hub."""
        desired = node.get("desired_revision") or ""
        applied = node.get("applied_revision") or ""
        if desired != applied or applied not in ("", "bootstrap-1"):
            return False
        roles = set(node.get("roles") or [])
        if node.get("mode") == "hub":
            roles.add("hub")
        if cf_node and node["node_id"] == cf_node:
            roles.add("cloudflared")
        return bool(roles - {"hub"}) or ("cloudflared" in roles)

    def is_cluster_installed(self) -> bool:
        """#330 True once the cluster is installed and all in sync: it has nodes, none of them still waits for its first
        Cluster Setup deploy (freshly paired, or the bootstrap hub stack), none has saved settings waiting for
        Apply & Deploy, and every node is Synced (nothing pending, deploying, failed or canceled)."""
        nodes = self.list_nodes()
        if not nodes:
            return False
        pending = self._pending_deploy_node_ids()
        for node in nodes:
            applied = node.get("applied_revision") or ""
            if applied in ("", "bootstrap-1") or node["node_id"] in pending:
                return False
            if node.get("deploy_status") != "Synced":
                return False
        return True

    def deploy_undeployed_nodes(self, skip_node_ids: set[str] | None = None) -> list[dict]:
        """Apply & Deploy: bumps nodes whose saved settings are not deployed yet although the form matches the DB,
        i.e. imported or auto-saved settings (pending_deploy) and nodes never deployed by Cluster Setup."""
        skip = skip_node_ids or set()
        pending = self._pending_deploy_node_ids()
        nodes = self.list_nodes()
        cf_node = self._cloudflare_node_id(self._parse_json_dict(self._raw_settings_map().get("advanced_json")), nodes)
        deployed: list[dict] = []
        handled: set[str] = set()
        for node in nodes:
            nid = node["node_id"]
            if nid in skip:
                # already bumped by this Apply
                handled.add(nid)
                continue
            if nid in pending or self._never_deployed_by_setup(node, cf_node):
                updated = self.bump_node_revision(nid)
                if updated is not None:
                    deployed.append(updated)
                handled.add(nid)
        self._clear_pending_deploy(handled | skip)
        return deployed

    def bump_all_nodes_for_deploy(self, skip_node_ids: set[str] | None = None) -> list[dict]:
        """Bumps every paired node not already bumped so all nodes pull a fresh local source tarball."""
        skip = skip_node_ids or set()
        nodes = self.list_nodes()
        deployed: list[dict] = []
        handled: set[str] = set()
        for node in nodes:
            nid = node["node_id"]
            if nid in skip:
                handled.add(nid)
                continue
            updated = self.bump_node_revision(nid)
            if updated is not None:
                deployed.append(updated)
            handled.add(nid)
        self._clear_pending_deploy(handled | skip)
        return deployed

    def _purge_expired_local_sources_locked(self, now: float | None = None) -> None:
        current = time.monotonic() if now is None else now
        expired = [tok for tok, (exp, _path, _sha) in self._local_source_archives.items() if exp <= current]
        for tok in expired:
            _exp, archive_path, _sha = self._local_source_archives.pop(tok)
            try:
                archive_path.unlink(missing_ok=True)
            except OSError:
                pass
            if self._active_local_source_token == tok:
                self._active_local_source_token = ""

    def _active_local_source_locked(self, now: float | None = None) -> tuple[str, str] | None:
        self._purge_expired_local_sources_locked(now)
        tok = self._active_local_source_token
        if not tok:
            return None
        entry = self._local_source_archives.get(tok)
        if entry is None:
            self._active_local_source_token = ""
            return None
        _exp, archive_path, sha256 = entry
        if not archive_path.is_file():
            self._local_source_archives.pop(tok, None)
            self._active_local_source_token = ""
            return None
        return tok, sha256

    def prepare_local_source_deploy(self, fallback_hub_url: str = "") -> dict | None:
        """If local_source_dir is configured, fetches a fresh .tar.gz from the selected node's agent
        and registers it under a short-lived random token so all paired nodes can pull it."""
        settings = self.get_settings()
        local_dir = (settings.get("local_source_dir") or "").strip()
        if not local_dir:
            with self._lock:
                self._active_local_source_token = ""
                self._purge_expired_local_sources_locked()
            return None

        target_id = (settings.get("local_source_node_id") or "").strip()
        with self._db.get_connection() as conn:
            if target_id:
                row = conn.execute(
                    "SELECT node_id, hostname, agent_url, cert_fingerprint, auth_token, mode "
                    "FROM cluster_nodes WHERE node_id = ?",
                    (target_id,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT node_id, hostname, agent_url, cert_fingerprint, auth_token, mode "
                    "FROM cluster_nodes WHERE mode = 'hub' ORDER BY created_at LIMIT 1"
                ).fetchone()

        if row is None:
            if target_id:
                raise ClusterError(f"Local source node '{target_id}' was not found in the cluster", status_code=400)
            raise ClusterError("No Hub node is paired in the cluster to pack local source", status_code=400)

        node_id = row["node_id"]
        hostname = row["hostname"] or node_id
        agent_url = (row["agent_url"] or "").strip()
        cert_fp = (row["cert_fingerprint"] or "").strip()
        auth_token = (row["auth_token"] or "").strip()
        if not agent_url:
            raise ClusterError(
                f"Local source node '{hostname}' has no agent URL configured",
                status_code=400,
            )

        try:
            tarball = self._agent_client.fetch_source_tarball(
                agent_url,
                auth_token,
                cert_fp,
                local_dir,
            )
        except AgentClientError as exc:
            raise ClusterError(
                f"Could not pack local source from {hostname}:{local_dir} — {exc}",
                status_code=502,
            ) from exc

        sha256 = hashlib.sha256(tarball).hexdigest()
        tmp_file = tempfile.NamedTemporaryFile(
            prefix="rg_local_source_",
            suffix=".tar.gz",
            delete=False,
        )
        tmp_path = Path(tmp_file.name)
        try:
            tmp_file.write(tarball)
            tmp_file.close()
        except OSError as exc:
            tmp_file.close()
            tmp_path.unlink(missing_ok=True)
            raise ClusterError(f"Failed to store local source tarball: {exc}", status_code=500) from exc

        token = secrets.token_urlsafe(32)
        expires_at = time.monotonic() + self.LOCAL_SOURCE_TTL_SECONDS
        with self._lock:
            self._purge_expired_local_sources_locked()
            self._local_source_archives[token] = (expires_at, tmp_path, sha256)
            self._active_local_source_token = token
            self._active_local_source_fallback_hub_url = (fallback_hub_url or "").strip().rstrip("/")

        return {
            "token": token,
            "sha256": sha256,
            "node_id": node_id,
            "hostname": hostname,
            "path": local_dir,
            "size_bytes": len(tarball),
        }

    def get_local_source_archive(self, token: str) -> Path | None:
        """Returns the local source tarball Path for an active unexpired token, or None."""
        if not token:
            return None
        with self._lock:
            self._purge_expired_local_sources_locked()
            matched_path: Path | None = None
            for active_token, (_exp, path, _sha) in self._local_source_archives.items():
                if hmac.compare_digest(active_token, token):
                    matched_path = path
                    break
            if matched_path is None or not matched_path.is_file():
                return None
            return matched_path

    def _node_ids_for_roles(
        self,
        role_filter: set[str] | None = None,
        extra_node_ids: set[str] | None = None,
    ) -> set[str]:
        extra = extra_node_ids or set()
        nodes = self.list_nodes()
        cf_node = self._cloudflare_node_id(self._parse_json_dict(self._raw_settings_map().get("advanced_json")), nodes)
        selected: set[str] = set()
        for node in nodes:
            roles = set(node.get("roles") or [])
            if node.get("mode") == "hub":
                roles.add("hub")
            # a node without roles still runs something when cloudflared is placed on it,
            # and nodes named explicitly (e.g. the one cloudflared just moved away from) must redeploy too
            if node["node_id"] == cf_node and cf_node:
                roles.add("cloudflared")
            if node["node_id"] in extra:
                selected.add(node["node_id"])
                continue
            if not roles:
                continue
            if role_filter is not None and not (roles & role_filter):
                continue
            selected.add(node["node_id"])
        return selected

    def _bump_nodes_for_roles(
        self,
        role_filter: set[str] | None = None,
        extra_node_ids: set[str] | None = None,
    ) -> list[dict]:
        bumped: list[dict] = []
        nodes = self.list_nodes()
        order = [n["node_id"] for n in nodes]
        selected = self._node_ids_for_roles(role_filter, extra_node_ids)
        for node_id in order:
            if node_id not in selected:
                continue
            updated = self.bump_node_revision(node_id)
            if updated is not None:
                bumped.append(updated)
        return bumped

    def update_settings(
        self,
        *,
        cluster_name: str | None = None,
        default_source_url: str | None = None,
        default_source_sha256: str | None = None,
        local_source_node_id: str | None = None,
        local_source_dir: str | None = None,
        allow_internet_hub_manager: bool | None = None,
        hub_url: str | None = None,
        hub_cert_fingerprint: str | None = None,
        agent_update_version: str | None = None,
        agent_update_url: str | None = None,
        agent_update_sha256: str | None = None,
        models: dict | None = None,
        advanced: dict | None = None,
        service_settings: dict | None = None,
        replace_service_settings: bool = False,
        bump_affected: bool = True,
        defer_deploy: bool = False,
    ) -> dict:
        before_raw = self._raw_settings_map()
        before_models = self._renderer._resolve_models(self._parse_json_dict(before_raw.get("models_json")))
        before_adv_raw = self._parse_json_dict(before_raw.get("advanced_json"))
        before_hf = (before_raw.get("hf_token") or "").strip()
        before_cf = (before_raw.get("cloudflare_tunnel_token") or "").strip()
        nodes_before = self.list_nodes()
        cf_node_before = self._cloudflare_node_id(before_adv_raw, nodes_before)

        updates: dict[str, str | None] = {
            "cluster_name": cluster_name,
            "default_source_url": default_source_url,
            "default_source_sha256": default_source_sha256,
            "local_source_node_id": local_source_node_id,
            "local_source_dir": local_source_dir,
            "hub_url": hub_url,
            "hub_cert_fingerprint": hub_cert_fingerprint,
            "agent_update_version": agent_update_version,
            "agent_update_url": agent_update_url,
            "agent_update_sha256": agent_update_sha256,
        }

        affected_roles: set[str] = set()
        before_services = self._effective_service_settings(before_adv_raw)
        changed_services: set[str] = set()
        next_adv_base = dict(before_adv_raw)
        if advanced is not None:
            next_adv_base, next_hf_pre, next_cf_pre = self._normalize_advanced(advanced, before_adv_raw)
        if service_settings is not None:
            stored_services = self._stored_service_settings(before_adv_raw)
            incoming_services = self._normalize_service_settings(service_settings)
            # the incoming document (Cluster Setup form or import) describes every service it sends;
            # services it leaves out keep their stored values
            merged_services = dict(stored_services)
            if replace_service_settings:
                merged_services = {}
            for service, block in incoming_services.items():
                merged_services[service] = block
            if merged_services:
                next_adv_base[self.SERVICE_SETTINGS_KEY] = merged_services
            else:
                next_adv_base.pop(self.SERVICE_SETTINGS_KEY, None)
            after_services = self._effective_service_settings(next_adv_base)
            for service, role in self.SERVICE_ROLES.items():
                if (after_services.get(service) or {}) != (before_services.get(service) or {}):
                    changed_services.add(role)
            if next_adv_base != before_adv_raw and advanced is None:
                updates["advanced_json"] = json.dumps(next_adv_base)

        if allow_internet_hub_manager is not None:
            # #326 only read by the Hub on each request: stored at once, no node needs a deploy
            updates[self.ALLOW_INTERNET_HUB_MANAGER_KEY] = (
                "true" if self._parse_bool_setting(allow_internet_hub_manager, "allow_internet_hub_manager") else "false"
            )

        if models is not None:
            next_models = self._normalize_models(models, before_models)
            if next_models != before_models:
                updates["models_json"] = json.dumps(next_models)
                for slot, roles in self.MODEL_SLOT_ROLES.items():
                    if next_models.get(slot) != before_models.get(slot):
                        affected_roles.update(roles)

        if advanced is not None:
            next_adv, next_hf, next_cf = self._normalize_advanced(advanced, before_adv_raw)
            if service_settings is not None:
                if self.SERVICE_SETTINGS_KEY in next_adv_base:
                    next_adv[self.SERVICE_SETTINGS_KEY] = next_adv_base[self.SERVICE_SETTINGS_KEY]
                else:
                    next_adv.pop(self.SERVICE_SETTINGS_KEY, None)
            if next_adv != before_adv_raw:
                updates["advanced_json"] = json.dumps(next_adv)
                changed_keys = {
                    k for k in set(next_adv) | set(before_adv_raw)
                    if next_adv.get(k) != before_adv_raw.get(k)
                }
                # #300 storage retention settings are read live from the hub DB and need no redeploy
                if changed_keys - set(STORAGE_SETTING_KEYS):
                    affected_roles.add("hub")
                if changed_keys & set(self.NODE_ADVANCED_KEYS):
                    affected_roles.update(StackRenderer.NODE_ROLES)
            if next_hf is not None and next_hf != before_hf:
                updates["hf_token"] = next_hf
                affected_roles.update(StackRenderer.VALID_ROLES)
            if next_cf is not None and next_cf != before_cf:
                updates["cloudflare_tunnel_token"] = next_cf
                affected_roles.add("hub")

        if changed_services:
            affected_roles.update(changed_services)
            affected_roles.add("hub")

        with self._db.get_connection() as conn:
            for key, value in updates.items():
                if value is not None:
                    conn.execute(
                        "INSERT INTO cluster_settings (key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (key, str(value).strip()),
                    )
            conn.commit()

        extra_node_ids: set[str] = set()
        cf_node_after = self._cloudflare_node_id(
            self._parse_json_dict(self._raw_settings_map().get("advanced_json")), nodes_before
        )
        if cf_node_after != cf_node_before:
            # cloudflared moved: the node it left must redeploy to drop it, the node it moved to to start it
            extra_node_ids = {nid for nid in (cf_node_before, cf_node_after) if nid}
        elif cf_node_after and ("advanced_json" in updates or "cloudflare_tunnel_token" in updates):
            # settings rendered into the cloudflared node's compose/.env (tunnel token, caddy host, ...)
            extra_node_ids = {cf_node_after}

        # cluster-wide values rendered into every node's stack
        source_changed = any(
            key in updates and updates[key] is not None
            and str(updates[key]).strip() != (before_raw.get(key) or "").strip()
            for key in ("cluster_name", "default_source_url", "default_source_sha256", "local_source_node_id", "local_source_dir")
        )
        if source_changed:
            affected_roles.update(StackRenderer.VALID_ROLES)

        if defer_deploy:
            # auto-saved settings: store now, deploy when the user clicks Apply & Deploy
            if affected_roles or extra_node_ids:
                self._mark_pending_deploy(self._node_ids_for_roles(affected_roles, extra_node_ids))
        elif bump_affected and (affected_roles or extra_node_ids):
            self._bump_nodes_for_roles(affected_roles, extra_node_ids)

        return self.get_settings()

    def list_nodes(self) -> list[dict]:
        with self._db.get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM cluster_nodes ORDER BY CASE WHEN mode = 'hub' THEN 0 ELSE 1 END, hostname, node_id"
            ).fetchall()
        return [self._serialize_node(row) for row in rows]

    def get_node(self, node_id: str) -> dict | None:
        with self._db.get_connection() as conn:
            row = conn.execute("SELECT * FROM cluster_nodes WHERE node_id = ?", (node_id,)).fetchone()
        return self._serialize_node(row) if row is not None else None

    def list_node_log_sources(self) -> list[dict]:
        """Paired nodes with the connection details the Hub needs to read their agent logs.

        Includes each node's agent bearer token, so the result is only used server-side.
        """
        with self._db.get_connection() as conn:
            rows = conn.execute(
                "SELECT node_id, hostname, agent_url, cert_fingerprint, auth_token FROM cluster_nodes "
                "ORDER BY CASE WHEN mode = 'hub' THEN 0 ELSE 1 END, hostname, node_id"
            ).fetchall()
        nodes = {n["node_id"]: n for n in self.list_nodes()}
        sources = []
        for row in rows:
            node = nodes.get(row["node_id"]) or {}
            sources.append({
                "node_id": row["node_id"],
                "hostname": row["hostname"] or row["node_id"],
                "agent_url": row["agent_url"] or "",
                "cert_fingerprint": row["cert_fingerprint"] or "",
                "auth_token": row["auth_token"] or "",
                "online": bool(node.get("online")),
            })
        return sources

    def fetch_node_logs(
        self,
        source: dict,
        tail: int = 200,
        since: str = "",
        service: str = "",
        include_agent: bool = True,
    ) -> tuple[int, dict]:
        return self._agent_client.fetch_node_logs(
            source.get("agent_url", ""),
            source.get("auth_token", ""),
            source.get("cert_fingerprint", ""),
            tail=tail,
            since=since,
            service=service,
            include_agent=include_agent,
        )

    def authenticate_node(self, node_id: str, bearer_token: str) -> bool:
        if not node_id or not bearer_token:
            return False
        with self._db.get_connection() as conn:
            row = conn.execute(
                "SELECT auth_token FROM cluster_nodes WHERE node_id = ?",
                (node_id,),
            ).fetchone()
        if row is None or not row["auth_token"]:
            return False
        return hmac.compare_digest(row["auth_token"], bearer_token)

    def record_heartbeat(self, node_id: str, bearer_token: str, payload: dict, client_ip: str = "") -> dict | None:
        if not self.authenticate_node(node_id, bearer_token):
            return None

        now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
        applied_revision = str(payload.get("applied_revision") or "")
        agent_version = str(payload.get("agent_version") or "")
        hardware = payload.get("hardware") if isinstance(payload.get("hardware"), dict) else {}
        containers = payload.get("containers") if isinstance(payload.get("containers"), list) else []
        last_error = str(payload.get("last_error") or "")
        # Older agents do not send deploy progress; keep whatever was stored for them.
        deploy = self._normalize_deploy(payload.get("deploy"))
        hostname = str(payload.get("hostname") or hardware.get("hostname") or "")

        # A self-update error reported before a newly queued update was handed to the node belongs to the
        # previous attempt; drop it until the node reports the outcome of the new attempt.
        if self._is_stale_self_update_error(node_id, last_error, agent_version):
            last_error = ""
        prev_error = ""
        prev_error_at = ""
        last_error_at = ""

        detected_backend = self._detect_gpu_backend(hardware)
        with self._db.get_connection() as conn:
            prev = conn.execute(
                "SELECT gpu_backend, hardware_json, agent_url, desired_revision, canceled_revision, deploy_json, "
                "last_error, last_error_at FROM cluster_nodes WHERE node_id = ?",
                (node_id,),
            ).fetchone()
            if prev is not None:
                prev_error = str(prev["last_error"] or "")
                prev_error_at = str(prev["last_error_at"] or "") if "last_error_at" in prev.keys() else ""
            if not last_error:
                last_error_at = ""
            elif last_error == prev_error and prev_error_at:
                last_error_at = prev_error_at
            elif last_error == prev_error:
                # Error stored before error times were recorded: keep its time unknown.
                last_error_at = ""
            else:
                last_error_at = now_iso
            prev_hw = self._parse_json_dict(prev["hardware_json"]) if prev is not None else {}
            prev_had_gpus = bool(prev_hw.get("gpus"))
            next_backend = prev["gpu_backend"] if prev is not None else "cpu"
            if next_backend == "cpu" and not prev_had_gpus and detected_backend != "cpu":
                next_backend = detected_backend
            next_agent_url = prev["agent_url"] if prev is not None else ""
            if not next_agent_url and client_ip:
                next_agent_url = f"https://{client_ip}:8443"

            prev_canceled_rev = int(prev["canceled_revision"] or 0) if prev is not None else 0
            prev_deploy = self._parse_json_dict(prev["deploy_json"]) if prev is not None else {}
            prev_desired_num = self._revision_number(prev["desired_revision"]) if prev is not None else 0
            if deploy is not None and prev_canceled_rev > 0:
                target_num = self._revision_number(deploy.get("target_revision"))
                if (
                    prev_deploy.get("state") == "canceling"
                    and deploy.get("state") in self.DEPLOY_ACTIVE_STATES
                    and (target_num == 0 or target_num <= prev_canceled_rev)
                ):
                    deploy = {**deploy, "state": "canceling", "message": "Cancel requested…"}
                elif (
                    prev_deploy.get("state") == "canceled"
                    and deploy.get("state") == "idle"
                    and prev_desired_num > 0
                    and prev_desired_num <= prev_canceled_rev
                ):
                    deploy = prev_deploy

            conn.execute(
                """
                UPDATE cluster_nodes
                SET applied_revision = ?,
                    agent_version = ?,
                    hardware_json = ?,
                    containers_json = ?,
                    last_seen_at = ?,
                    last_error = ?,
                    last_error_at = ?,
                    gpu_backend = ?,
                    deploy_json = CASE WHEN ? THEN ? ELSE deploy_json END,
                    agent_url = ?,
                    hostname = CASE WHEN ? != '' THEN ? ELSE hostname END
                WHERE node_id = ?
                """,
                (
                    applied_revision,
                    agent_version,
                    json.dumps(hardware),
                    json.dumps(containers),
                    now_iso,
                    last_error,
                    last_error_at,
                    next_backend,
                    1 if deploy is not None else 0,
                    json.dumps(deploy or {}),
                    next_agent_url,
                    hostname,
                    hostname,
                    node_id,
                ),
            )
            row = conn.execute("SELECT * FROM cluster_nodes WHERE node_id = ?", (node_id,)).fetchone()
            conn.commit()

        if deploy is not None:
            self._record_deploy_run(node_id, deploy, prev_deploy)
        if last_error.startswith(self.SELF_UPDATE_ERROR_PREFIX) and last_error != prev_error:
            self._record_agent_update_failure(node_id, last_error, last_error_at or now_iso)

        discovered_peers = payload.get("discovered_peers")
        if isinstance(discovered_peers, list):
            self._ingest_discovered_peers(discovered_peers)

        response: dict = {"ok": True}
        settings = self.get_settings()

        resolved_hub_url = self.resolve_hub_url(settings)
        if resolved_hub_url.startswith("https://"):
            hub_fp = self.resolve_hub_cert_fingerprint(settings)
            if len(hub_fp) == 64:
                response["hub_endpoint"] = {
                    "hub_url": resolved_hub_url,
                    "hub_cert_fingerprint": hub_fp,
                }

        canceled_revision = int(row["canceled_revision"] or 0) if "canceled_revision" in row.keys() else 0
        if canceled_revision > 0:
            response["cancel_revision"] = canceled_revision

        desired_revision = row["desired_revision"] or ""
        desired_num = self._revision_number(desired_revision)
        is_canceled = canceled_revision > 0 and desired_num > 0 and desired_num <= canceled_revision
        if desired_revision and desired_revision != applied_revision and not is_canceled:
            response["desired_stack"] = self._render_stack_for_row(row, settings, include_secrets=True)

        update_cfg = settings["agent_update"]
        if (
            update_cfg["version"]
            and update_cfg["download_url"]
            and agent_version != update_cfg["version"]
            and self.is_agent_binary_downloadable(update_cfg["download_url"])
        ):
            response["agent_update"] = {
                "version": update_cfg["version"],
                "download_url": update_cfg["download_url"],
                "sha256": update_cfg["sha256"],
            }
        else:
            pending_update = self._take_pending_agent_update(node_id, agent_version, last_error)
            if pending_update is not None:
                response["agent_update"] = pending_update

        container_commands = self._settle_container_commands(node_id, containers)
        if container_commands:
            response["container_commands"] = container_commands

        return response

    # ---- container start/stop from Hub Management ---------------------------------------------

    CONTAINER_COMMAND_ACTIONS = ("start", "stop")
    CONTAINER_COMMAND_TTL_SECONDS = 120.0   # an agent that does not carry a command out drops it after this

    @staticmethod
    def _container_service(container: dict) -> str:
        service = str(container.get("service") or "").strip()
        if service:
            return service
        return str(container.get("name") or "").strip().lstrip("/")

    @staticmethod
    def _container_is_running(container: dict) -> bool:
        state = str(container.get("state") or container.get("status") or "").strip().lower()
        return state == "running" or state.startswith("running") or state == "up" or state.startswith("up ")

    @classmethod
    def _container_command_done(cls, command: dict, containers: list) -> bool:
        """a stop is done once the service's container is no longer running (or gone), a start once it runs"""
        service = command.get("service")
        matching = [c for c in containers if isinstance(c, dict) and cls._container_service(c) == service]
        if command.get("action") == "start":
            return any(cls._container_is_running(c) for c in matching)
        return not any(cls._container_is_running(c) for c in matching)

    def _settle_container_commands(self, node_id: str, containers: list) -> list[dict]:
        """Drops the node's pending container commands that the reported containers show as done or that expired,
        and returns the rest ({"service", "action"}) for the heartbeat response. They are sent again on every
        heartbeat until then, so a lost response does not lose the command."""
        now = time.time()
        with self._db.get_connection() as conn:
            row = conn.execute(
                "SELECT container_commands_json FROM cluster_nodes WHERE node_id = ?", (node_id,)
            ).fetchone()
            if row is None:
                return []
            pending = self._parse_json_list(row["container_commands_json"])
            kept = [
                c for c in pending
                if isinstance(c, dict)
                and now - float(c.get("requested_at") or 0) < self.CONTAINER_COMMAND_TTL_SECONDS
                and not self._container_command_done(c, containers)
            ]
            if kept != pending:
                conn.execute(
                    "UPDATE cluster_nodes SET container_commands_json = ? WHERE node_id = ?",
                    (json.dumps(kept), node_id),
                )
                conn.commit()
        return [{"service": c["service"], "action": c["action"]} for c in kept]

    def request_container_action(self, node_id: str, service: str, action: str) -> dict:
        """Queues a start or stop of one container of a node's stack. The node's agent gets it with its next
        heartbeat responses until the container reports the requested state (or the command expires)."""
        service = str(service or "").strip()
        action = str(action or "").strip().lower()
        if action not in self.CONTAINER_COMMAND_ACTIONS:
            raise ClusterError(f"Unknown container action: {action}", status_code=400)
        with self._db.get_connection() as conn:
            row = conn.execute("SELECT * FROM cluster_nodes WHERE node_id = ?", (node_id,)).fetchone()
            if row is None:
                raise ClusterError(f"Unknown node: {node_id}", status_code=404)
            containers = self._parse_json_list(row["containers_json"])
            if not service or service not in {
                self._container_service(c) for c in containers if isinstance(c, dict)
            }:
                raise ClusterError(f"Unknown container on node {node_id}: {service}", status_code=404)
            pending = self._parse_json_list(row["container_commands_json"]) if "container_commands_json" in row.keys() else []
            # a newer request for the same container replaces an older one
            pending = [c for c in pending if isinstance(c, dict) and c.get("service") != service]
            pending.append({"service": service, "action": action, "requested_at": time.time()})
            conn.execute(
                "UPDATE cluster_nodes SET container_commands_json = ? WHERE node_id = ?",
                (json.dumps(pending), node_id),
            )
            conn.commit()
        return {"ok": True, "node_id": node_id, "service": service, "action": action}

    # ---- #337 GitHub branches for the source branch pickers ------------------------------------

    GITHUB_BRANCHES_URL = "https://api.github.com/repos/tanzfisch/Rueckgrat/branches"
    GITHUB_BRANCHES_CACHE_SECONDS = 300.0
    GITHUB_BRANCHES_MAX_PAGES = 20
    SOURCE_BRANCH_ARCHIVE_PREFIX = "https://github.com/tanzfisch/Rueckgrat/archive/refs/heads/"

    @classmethod
    def source_branch_archive_url(cls, branch: str) -> str:
        """Source tarball URL of a branch, each path segment percent-encoded (e.g. feature/#335 -> feature/%23335)."""
        encoded = "/".join(quote(segment, safe="") for segment in branch.split("/"))
        return f"{cls.SOURCE_BRANCH_ARCHIVE_PREFIX}{encoded}.tar.gz"

    def list_github_branches(self, offline: bool = False) -> dict:
        """Branches of tanzfisch/Rueckgrat for the Cluster page's branch pickers, cached for a few minutes.
        Returns {"available": bool, "branches": [{"name", "source_url"}]}; available is False (and the list empty)
        while simulated offline or when GitHub cannot be reached, so the text fields stay the way to set a source."""
        if offline:
            return {"available": False, "branches": []}
        with self._github_branches_lock:
            cached = self._github_branches_cache
            if cached is None or time.monotonic() - cached[0] >= self.GITHUB_BRANCHES_CACHE_SECONDS:
                try:
                    names = self._fetch_github_branches()
                except (urllib.error.URLError, OSError, ValueError) as exc:
                    logging.getLogger(__name__).warning(f"Could not list the GitHub branches for the source picker: {exc}")
                    return {"available": False, "branches": []}
                cached = (time.monotonic(), names)
                self._github_branches_cache = cached
            names = list(cached[1])
        return {
            "available": True,
            "branches": [{"name": name, "source_url": self.source_branch_archive_url(name)} for name in names],
        }

    def _fetch_github_branches(self) -> list[str]:
        """All branch names from the public GitHub API, page by page (100 per page)."""
        names: list[str] = []
        for page in range(1, self.GITHUB_BRANCHES_MAX_PAGES + 1):
            url = f"{self.GITHUB_BRANCHES_URL}?per_page=100&page={page}"
            request = urllib.request.Request(
                url, headers={"User-Agent": "rueckgrat-hub", "Accept": "application/vnd.github+json"}
            )
            with urllib.request.urlopen(request, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                link = resp.headers.get("Link") or ""
            if not isinstance(data, list):
                raise ValueError("unexpected GitHub branches response")
            names.extend(str(item["name"]) for item in data if isinstance(item, dict) and item.get("name"))
            if 'rel="next"' not in link:
                break
        return sorted(dict.fromkeys(names), key=str.lower)

    # ---- agent self-update from GitHub Releases ----------------------------------------------

    AGENT_RELEASES_URL = "https://github.com/tanzfisch/Rueckgrat/releases"
    AGENT_UPDATE_PENDING_KEY = "agent_update_pending"
    SELF_UPDATE_ERROR_PREFIX = "Self-update failed:"
    AGENT_RELEASE_CACHE_SECONDS = 600.0
    # A release asset that is not downloadable yet (GitHub's storage can answer 403 for a freshly uploaded
    # asset) is probed again after this many seconds; a downloadable one is trusted for longer.
    AGENT_BINARY_PROBE_RETRY_SECONDS = 45.0
    AGENT_BINARY_PROBE_OK_SECONDS = 600.0
    AGENT_BINARY_PROBE_TIMEOUT_SECONDS = 10
    # A queued agent update whose attempts keep failing for a transient reason (HTTP 403, 429, 5xx, 618,
    # connection errors) is given up this long after its first such failure.
    AGENT_UPDATE_RETRY_LIMIT_SECONDS = 15 * 60

    @staticmethod
    def normalize_agent_arch(value: str) -> str:
        arch = str(value or "").strip().lower()
        if arch in ("x86_64", "amd64", "x64"):
            return "x86_64"
        if arch in ("aarch64", "arm64"):
            return "aarch64"
        return ""

    def _node_agent_arch(self, node: dict) -> str:
        """Release architecture of a node; agents that do not report it yet (v0.1.0) are treated as x86_64."""
        hardware = node.get("hardware") if isinstance(node.get("hardware"), dict) else {}
        return self.normalize_agent_arch(hardware.get("arch", "")) or "x86_64"

    @staticmethod
    def _agent_release_asset_url(tag: str, arch: str, checksum: bool = False) -> str:
        name = f"rueckgrat-agent-linux-{arch}" + (".sha256" if checksum else "")
        if not tag or tag == "latest":
            return f"{ClusterManager.AGENT_RELEASES_URL}/latest/download/{name}"
        return f"{ClusterManager.AGENT_RELEASES_URL}/download/{tag}/{name}"

    def get_latest_agent_release_tag(self) -> str:
        """Latest rueckgrat-agent release tag on GitHub (e.g. "v0.51.0"), from the release redirect."""
        return self._latest_release_tag("x86_64")

    def _fetch_release_text(self, url: str) -> str:
        """Downloads a small release asset (follows GitHub's redirect to the asset storage)."""
        request = urllib.request.Request(url, headers={"User-Agent": "rueckgrat-hub"})
        try:
            with urllib.request.urlopen(request, timeout=20) as resp:
                return resp.read(4096).decode("utf-8", "replace")
        except (urllib.error.URLError, OSError) as exc:
            raise ClusterError(f"Could not download {url}: {exc}", status_code=502) from exc

    def _latest_release_tag(self, arch: str) -> str:
        """Learns the latest release tag from GitHub's first redirect (/releases/latest/... -> /releases/download/<tag>/...)."""
        url = self._agent_release_asset_url("latest", arch, checksum=True)

        class _NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None

        opener = urllib.request.build_opener(_NoRedirect)
        request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "rueckgrat-hub"})
        location = ""
        try:
            with opener.open(request, timeout=20) as resp:
                location = resp.headers.get("Location") or ""
        except urllib.error.HTTPError as exc:
            location = (exc.headers.get("Location") or "") if exc.headers else ""
        except (urllib.error.URLError, OSError) as exc:
            raise ClusterError(f"Could not reach GitHub Releases: {exc}", status_code=502) from exc
        marker = "/releases/download/"
        if marker not in location:
            raise ClusterError("Could not determine the latest Rückgrat release on GitHub", status_code=502)
        tag = location.split(marker, 1)[1].split("/", 1)[0].strip()
        if not tag:
            raise ClusterError("Could not determine the latest Rückgrat release on GitHub", status_code=502)
        return tag

    @staticmethod
    def parse_sha256_file(text: str) -> str:
        """First 64-hex token of a sha256sum output line ("<digest>  <filename>")."""
        for token in (text or "").replace("*", " ").split():
            candidate = token.strip().lower()
            if len(candidate) == 64 and all(c in "0123456789abcdef" for c in candidate):
                return candidate
        raise ClusterError("Release SHA-256 file did not contain a 64-hex digest", status_code=502)

    def resolve_agent_release(self, arch: str, tag: str = "latest", cache: dict | None = None) -> dict:
        """Agent update directive ({version, download_url, sha256}) for one architecture from GitHub Releases."""
        arch = self.normalize_agent_arch(arch) or "x86_64"
        tag = (tag or "latest").strip() or "latest"
        store = self._agent_release_cache if cache is None else cache
        key = (tag, arch)
        cached = store.get(key)
        if cached is not None and (cache is not None or time.monotonic() - cached["_at"] < self.AGENT_RELEASE_CACHE_SECONDS):
            return {k: v for k, v in cached.items() if k != "_at"}
        resolved_tag = self._latest_release_tag(arch) if tag == "latest" else tag
        sha_text = self._fetch_release_text(self._agent_release_asset_url(resolved_tag, arch, checksum=True))
        directive = {
            "version": resolved_tag[1:] if resolved_tag.startswith("v") else resolved_tag,
            "download_url": self._agent_release_asset_url(resolved_tag, arch),
            "sha256": self.parse_sha256_file(sha_text),
        }
        entry = dict(directive)
        entry["_at"] = time.monotonic()
        store[key] = entry
        if tag == "latest":
            store[("latest", arch)] = entry
        return directive

    def _probe_agent_binary(self, url: str) -> bool:
        """Whether the agent binary at `url` can be downloaded now: a ranged GET of its first byte, following
        GitHub's redirect to the asset storage like the agent's own download does."""
        request = urllib.request.Request(
            url, headers={"User-Agent": "rueckgrat-hub", "Range": "bytes=0-0"}
        )
        try:
            with urllib.request.urlopen(request, timeout=self.AGENT_BINARY_PROBE_TIMEOUT_SECONDS) as resp:
                status = getattr(resp, "status", None)
                if status is None and hasattr(resp, "getcode"):
                    status = resp.getcode()
                return (status is None or status in (200, 206)) and bool(resp.read(1))
        except (urllib.error.URLError, OSError, ValueError):
            return False

    def is_agent_binary_downloadable(self, url: str) -> bool:
        """Cached result of _probe_agent_binary, so heartbeats and Dashboard refreshes do not hammer GitHub."""
        url = str(url or "").strip()
        if not url:
            return False
        now = time.monotonic()
        with self._agent_binary_probe_lock:
            cached = self._agent_binary_probe_cache.get(url)
        if cached is not None:
            checked_at, ok = cached
            ttl = self.AGENT_BINARY_PROBE_OK_SECONDS if ok else self.AGENT_BINARY_PROBE_RETRY_SECONDS
            if now - checked_at < ttl:
                return ok
        ok = self._probe_agent_binary(url)
        with self._agent_binary_probe_lock:
            self._agent_binary_probe_cache[url] = (time.monotonic(), ok)
        return ok

    def agent_release_binaries_downloadable(self, version: str, arches: list[str] | set[str]) -> bool:
        """Whether the agent binary of release `version` is downloadable for every architecture in `arches`."""
        version = str(version or "").strip()
        if not version:
            return True
        tag = version if version.startswith("v") else "v" + version
        wanted = {self.normalize_agent_arch(a) or "x86_64" for a in arches} or {"x86_64"}
        return all(self.is_agent_binary_downloadable(self._agent_release_asset_url(tag, arch)) for arch in sorted(wanted))

    def outdated_agent_arches(self, latest_version: str) -> set[str]:
        """Architectures of the paired nodes whose agent is older than `latest_version`."""
        arches: set[str] = set()
        for node in self.list_nodes():
            if not self._runs_agent_version_or_newer(str(node.get("agent_version") or ""), latest_version):
                arches.add(self._node_agent_arch(node))
        return arches

    def _pending_agent_updates(self) -> dict:
        return self._parse_json_dict(self._raw_settings_map().get(self.AGENT_UPDATE_PENDING_KEY))

    def get_agent_update_retrying_node_ids(self) -> set[str]:
        """Nodes whose queued agent update failed for a transient reason and is being retried (not given up)."""
        pending = self._pending_agent_updates()
        if not pending:
            return set()
        result: set[str] = set()
        for node in self.list_nodes():
            directive = pending.get(node["node_id"])
            if not isinstance(directive, dict):
                continue
            version = str(directive.get("version") or "")
            if not version or version == str(node.get("agent_version") or ""):
                continue
            last_error = str(node.get("last_error") or "")
            if (
                directive.get("delivered")
                and last_error.startswith(self.SELF_UPDATE_ERROR_PREFIX)
                and self._is_retryable_self_update_error(last_error)
            ):
                result.add(node["node_id"])
        return result

    def get_pending_agent_update_waiting_node_ids(self) -> set[str]:
        """Nodes whose queued agent update is held back because its binary is not downloadable yet."""
        pending = self._pending_agent_updates()
        result: set[str] = set()
        versions = {n["node_id"]: str(n.get("agent_version") or "") for n in self.list_nodes()}
        for node_id, directive in pending.items():
            if not isinstance(directive, dict) or node_id not in versions:
                continue
            version = str(directive.get("version") or "")
            url = str(directive.get("download_url") or "")
            if version and url and version != versions[node_id] and not self.is_agent_binary_downloadable(url):
                result.add(node_id)
        return result

    def get_pending_agent_update_versions(self) -> dict[str, str]:
        """#330 node_id -> version of the agent self-update queued for that node (read-only; a queued update
        whose version the node already runs is not listed). Unlike _take_pending_agent_update nothing is consumed."""
        pending = self._pending_agent_updates()
        if not pending:
            return {}
        versions = {n["node_id"]: str(n.get("agent_version") or "") for n in self.list_nodes()}
        result: dict[str, str] = {}
        for node_id, directive in pending.items():
            if not isinstance(directive, dict) or node_id not in versions:
                continue
            version = str(directive.get("version") or "")
            if version and directive.get("download_url") and version != versions[node_id]:
                result[node_id] = version
        return result

    def _store_pending_agent_updates(self, pending: dict) -> None:
        with self._db.get_connection() as conn:
            conn.execute(
                "INSERT INTO cluster_settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (self.AGENT_UPDATE_PENDING_KEY, json.dumps(pending)),
            )
            conn.commit()

    def request_agent_update(
        self,
        node_id: str | None = None,
        *,
        tag: str = "latest",
        version: str = "",
        url: str = "",
        sha256: str = "",
    ) -> dict:
        """Queues an agent self-update for one node (or every paired node). Without an explicit url + sha256
        the binary and checksum come from GitHub Releases for each node's CPU architecture. The queued
        directive is handed to the node on its next heartbeat, once."""
        nodes = self.list_nodes()
        if node_id:
            nodes = [n for n in nodes if n["node_id"] == node_id]
            if not nodes:
                raise ClusterError("Node not found", status_code=404)
        url = (url or "").strip()
        sha256 = (sha256 or "").strip().lower()
        version = (version or "").strip()
        if bool(url) != bool(sha256):
            raise ClusterError("url and sha256 must be given together", status_code=400)
        if sha256 and (len(sha256) != 64 or any(c not in "0123456789abcdef" for c in sha256)):
            raise ClusterError("sha256 must be 64 hex characters", status_code=400)
        if url and not version:
            raise ClusterError("version is required with an explicit url", status_code=400)

        cache: dict = {}
        pending = self._pending_agent_updates()
        queued = []
        for node in nodes:
            if url:
                directive = {"version": version, "download_url": url, "sha256": sha256}
            else:
                directive = self.resolve_agent_release(self._node_agent_arch(node), tag, cache)
            if self._runs_agent_version_or_newer(str(node.get("agent_version") or ""), str(directive.get("version") or "")):
                # Already on the target version (or newer): nothing to update on this node.
                continue
            pending[node["node_id"]] = directive
            queued.append({
                "node_id": node["node_id"],
                "hostname": node.get("hostname", ""),
                "arch": self._node_agent_arch(node),
                **directive,
            })
        self._store_pending_agent_updates(pending)
        if queued:
            # A new update supersedes the previous attempt's self-update error.
            with self._db.get_connection() as conn:
                for node in queued:
                    conn.execute(
                        "UPDATE cluster_nodes SET last_error = '', last_error_at = '' "
                        "WHERE node_id = ? AND last_error LIKE ?",
                        (node["node_id"], self.SELF_UPDATE_ERROR_PREFIX + "%"),
                    )
                conn.commit()
        return {"ok": True, "nodes": queued}

    @staticmethod
    def _runs_agent_version_or_newer(current: str, target: str) -> bool:
        """Whether a node reporting `current` already runs `target` or a newer release."""
        from .update_checker import UpdateChecker

        cur = UpdateChecker.parse_semver(current)
        tgt = UpdateChecker.parse_semver(target)
        if cur is not None and tgt is not None:
            return cur >= tgt
        strip = lambda v: v.strip()[1:] if v.strip().startswith("v") else v.strip()
        return bool(strip(target)) and strip(current) == strip(target)

    def _take_pending_agent_update(self, node_id: str, agent_version: str, last_error: str = "") -> dict | None:
        """Hands the queued self-update to the node. After a failed attempt it stays queued (and is handed out
        again on later heartbeats) until the node runs the target version, so a transient download failure such
        as an intermittent HTTP 403 from GitHub's release asset storage is retried on the next heartbeat. It is
        dropped when the node runs the target version, when an attempt failed for a reason that retrying
        cannot fix (e.g. HTTP 404 or a checksum mismatch), or when an attempt left no error but did not change
        the version."""
        pending = self._pending_agent_updates()
        directive = pending.get(node_id)
        if directive is None:
            return None
        if not isinstance(directive, dict):
            pending.pop(node_id, None)
            self._store_pending_agent_updates(pending)
            return None
        version = str(directive.get("version") or "")
        done = not version or not directive.get("download_url") or version == agent_version
        retrying = False
        if not done and directive.get("delivered"):
            if last_error.startswith(self.SELF_UPDATE_ERROR_PREFIX):
                if self._is_retryable_self_update_error(last_error):
                    retrying = True
                    now = time.time()
                    first = directive.get("first_retry_failure_at")
                    if not isinstance(first, (int, float)):
                        directive["first_retry_failure_at"] = now
                        pending[node_id] = directive
                        self._store_pending_agent_updates(pending)
                    elif now - float(first) >= self.AGENT_UPDATE_RETRY_LIMIT_SECONDS:
                        # Transient failures kept coming for the whole retry window: give up.
                        done = True
                else:
                    done = True
            elif not last_error:
                # The attempt neither failed nor changed the version (e.g. the node already runs this binary).
                done = True
        if done:
            pending.pop(node_id, None)
            self._store_pending_agent_updates(pending)
            return None
        if not self.is_agent_binary_downloadable(str(directive.get("download_url") or "")):
            # The binary is not downloadable yet (e.g. GitHub's storage still answers 403 for a freshly
            # uploaded release asset): keep it queued and hand it out on a later heartbeat.
            return None
        if not directive.get("delivered"):
            # From now on the node's reported self-update error belongs to this update.
            directive["delivered"] = True
            pending[node_id] = directive
            self._store_pending_agent_updates(pending)
        return {
            "version": version,
            "download_url": str(directive.get("download_url") or ""),
            "sha256": str(directive.get("sha256") or ""),
        }

    @staticmethod
    def _is_retryable_self_update_error(last_error: str) -> bool:
        """Whether another attempt of the same agent self-update can succeed: download failures except HTTP
        4xx client errors other than 403 (asset storage refuses a signed URL), 408 and 429."""
        match = re.search(r"Failed to download agent update \(HTTP (\d+)\)", last_error)
        if match:
            status = int(match.group(1))
            return status >= 500 or status in (403, 408, 429, 618)
        return "Failed to download agent update" in last_error

    def _is_stale_self_update_error(self, node_id: str, last_error: str, agent_version: str) -> bool:
        """True when the node reports a self-update failure from before its queued update was handed out."""
        if not last_error.startswith(self.SELF_UPDATE_ERROR_PREFIX):
            return False
        directive = self._pending_agent_updates().get(node_id)
        if not isinstance(directive, dict) or directive.get("delivered"):
            return False
        version = str(directive.get("version") or "")
        return bool(version) and version != agent_version

    def probe_node(self, agent_url: str) -> dict:
        try:
            return self._agent_client.probe(agent_url)
        except AgentClientError as exc:
            raise ClusterError(str(exc), status_code=502) from exc

    def resolve_hub_cert_fingerprint(self, settings: dict | None = None, nodes: list[dict] | None = None) -> str:
        """Normalized 64-char lowercase hex SHA-256 fingerprint of the Hub's TLS cert (Caddy when enabled)."""
        cfg = settings if settings is not None else self.get_settings()
        adv = cfg.get("advanced") or {}
        caddy_enabled = str(adv.get("caddy_enabled", "true")).lower() == "true"
        if caddy_enabled:
            fp = ClusterCa.normalize_fingerprint(str(adv.get("caddy_cert_fingerprint") or ""))
            if len(fp) != 64:
                try:
                    node_list = nodes if nodes is not None else self.list_nodes()
                    _, _, raw_fp = self._ensure_caddy_cert(settings=cfg, nodes=node_list)
                    fp = ClusterCa.normalize_fingerprint(raw_fp)
                except ClusterError:
                    fp = ""
            if len(fp) == 64:
                return fp
        return ClusterCa.normalize_fingerprint(str(cfg.get("hub_cert_fingerprint") or ""))

    def resolve_hub_url(self, settings: dict | None = None, fallback: str = "") -> str:
        """Hub URL worker agents use: HTTPS via Caddy on the Hub node's LAN IP when Caddy is enabled,
        else HTTP on the Hub port, else RUECKGRAT_HUB_URL / stored hub_url / fallback."""
        cfg = settings if settings is not None else self.get_settings()
        lan_ip = self._renderer.hub_lan_address(self.list_nodes(), "")
        if lan_ip:
            adv = cfg.get("advanced") or {}
            host = f"[{lan_ip}]" if ":" in lan_ip and not lan_ip.startswith("[") else lan_ip
            caddy_enabled = str(adv.get("caddy_enabled", "true")).lower() == "true"
            if caddy_enabled:
                try:
                    https_port = int(adv.get("caddy_https_port") or 443)
                except (TypeError, ValueError):
                    https_port = 443
                return f"https://{host}" if https_port == 443 else f"https://{host}:{https_port}"
            try:
                port = int(adv.get("hub_port") or os.environ.get("HUB_PORT") or 14223)
            except (TypeError, ValueError):
                port = 14223
            return f"http://{host}:{port}"
        for candidate in (
            os.environ.get("RUECKGRAT_HUB_URL", "").strip(),
            str(cfg.get("hub_url") or "").strip(),
            (fallback or "").strip(),
        ):
            if candidate:
                return candidate.rstrip("/")
        return ""

    def pair_node(self, agent_url: str, pairing_code: str = "", hub_url: str = "") -> dict:
        code = (pairing_code or "").strip()

        info = self.probe_node(agent_url)
        node_id = str(info.get("node_id") or "").strip()
        if not node_id:
            raise ClusterError("Agent /api/info did not include node_id", status_code=502)

        mode = str(info.get("mode") or "unpaired")
        if mode == "unpaired":
            if not code:
                raise ClusterError("pairing_code is required", status_code=400)
        elif mode != "worker":
            raise ClusterError(f"Agent is already in mode '{mode}'", status_code=409)

        settings = self.get_settings()
        resolved_hub_url = self.resolve_hub_url(settings, fallback=hub_url)
        if not resolved_hub_url:
            raise ClusterError("Hub URL could not be determined; the Hub node has not reported its LAN IP yet", status_code=400)

        auth_token = secrets.token_hex(32)
        cert_fp = str(info.get("cert_fingerprint") or "").strip().lower()
        pair_payload = {
            "pairing_code": code,
            "hub_url": resolved_hub_url,
            "hub_cert_fingerprint": self.resolve_hub_cert_fingerprint(settings),
            "auth_token": auth_token,
            "cluster_id": settings["cluster_id"],
            "cluster_name": settings["cluster_name"],
        }

        try:
            self._agent_client.pair(info["agent_url"], cert_fp, pair_payload)
        except AgentClientError as exc:
            msg = str(exc)
            if "(403)" in msg:
                status = 403
            elif "(409)" in msg:
                status = 409
            elif "(400)" in msg:
                status = 400
            else:
                status = 502
            raise ClusterError(msg, status_code=status) from exc

        hardware = info.get("hardware") if isinstance(info.get("hardware"), dict) else {}
        default_backend = self._detect_gpu_backend(hardware)
        hostname = str(info.get("hostname") or "")
        agent_version = str(info.get("agent_version") or "")

        with self._db.get_connection() as conn:
            conn.execute(
                """
                INSERT INTO cluster_nodes (
                    node_id, hostname, agent_url, cert_fingerprint, auth_token,
                    mode, cluster_name, roles_json, gpu_backend,
                    hardware_json, agent_version
                ) VALUES (?, ?, ?, ?, ?, 'worker', ?, '[]', ?, ?, ?)
                ON CONFLICT(node_id) DO UPDATE SET
                    hostname = excluded.hostname,
                    agent_url = excluded.agent_url,
                    cert_fingerprint = excluded.cert_fingerprint,
                    auth_token = excluded.auth_token,
                    mode = 'worker',
                    cluster_name = excluded.cluster_name,
                    gpu_backend = excluded.gpu_backend,
                    hardware_json = excluded.hardware_json,
                    agent_version = excluded.agent_version
                """,
                (
                    node_id,
                    hostname,
                    info["agent_url"],
                    cert_fp,
                    auth_token,
                    settings["cluster_name"],
                    default_backend,
                    json.dumps(hardware),
                    agent_version,
                ),
            )
            conn.commit()

        with self._lock:
            self._discovered_peers.pop(node_id, None)

        return self.get_node(node_id)

    def update_node_roles(
        self,
        node_id: str,
        roles: list[str],
        *,
        gpu_backend: str | None = None,
        source_url: str | None = None,
        source_sha256: str | None = None,
        node_settings: dict | None = None,
        bump_revision: bool = True,
    ) -> dict:
        try:
            clean_roles = self._renderer.validate_roles(roles)
            clean_backend = (
                self._renderer.validate_gpu_backend(gpu_backend)
                if gpu_backend is not None
                else None
            )
        except ValueError as exc:
            raise ClusterError(str(exc), status_code=400) from exc

        with self._db.get_connection() as conn:
            row = conn.execute("SELECT * FROM cluster_nodes WHERE node_id = ?", (node_id,)).fetchone()
            if row is None:
                raise ClusterError(f"Unknown node: {node_id}", status_code=404)

            next_rev = self._next_revision(row["desired_revision"]) if bump_revision else row["desired_revision"]
            final_backend = clean_backend if clean_backend is not None else row["gpu_backend"]
            final_source = row["source_url"] if source_url is None else source_url.strip()
            final_sha = row["source_sha256"] if source_sha256 is None else source_sha256.strip()
            existing_settings = self._parse_json_dict(row["settings_json"]) if "settings_json" in row.keys() else {}
            final_settings = (
                self._normalize_node_settings(node_settings)
                if node_settings is not None
                else existing_settings
            )
            if node_settings is not None:
                # the per-node form no longer edits service settings; keep legacy values as fallback
                kept_legacy = self._normalize_node_settings(existing_settings)
                for key in self.LEGACY_NODE_SERVICE_KEYS:
                    if key not in node_settings and key in kept_legacy:
                        final_settings[key] = kept_legacy[key]

            conn.execute(
                """
                UPDATE cluster_nodes
                SET roles_json = ?,
                    gpu_backend = ?,
                    source_url = ?,
                    source_sha256 = ?,
                    settings_json = ?,
                    desired_revision = ?,
                    pending_deploy = ?
                WHERE node_id = ?
                """,
                (
                    json.dumps(clean_roles),
                    final_backend,
                    final_source,
                    final_sha,
                    json.dumps(final_settings),
                    next_rev,
                    (int(row["pending_deploy"] or 0) if (not bump_revision and "pending_deploy" in row.keys()) else 0),
                    node_id,
                ),
            )
            conn.commit()

        return self.get_node(node_id)

    def cancel_node_deploy(self, node_id: str) -> dict:
        with self._db.get_connection() as conn:
            row = conn.execute("SELECT * FROM cluster_nodes WHERE node_id = ?", (node_id,)).fetchone()
            if row is None:
                raise ClusterError(f"Unknown node: {node_id}", status_code=404)

            desired_rev = row["desired_revision"] or ""
            existing_canceled = int(row["canceled_revision"] or 0) if "canceled_revision" in row.keys() else 0
            deploy = self._parse_json_dict(row["deploy_json"]) if "deploy_json" in row.keys() else {}
            target_rev = str(deploy.get("target_revision") or desired_rev)

            cancel_num = max(
                existing_canceled,
                self._revision_number(desired_rev),
                self._revision_number(target_rev),
            )
            state = str(deploy.get("state") or "idle")
            if state in self.DEPLOY_ACTIVE_STATES or state == "canceling":
                next_deploy = {
                    **deploy,
                    "state": "canceling",
                    "target_revision": target_rev,
                    "message": "Cancel requested…",
                    "error": "",
                }
            else:
                next_deploy = {
                    **deploy,
                    "state": "canceled",
                    "target_revision": target_rev,
                    "message": "Canceled by user",
                    "error": "",
                }

            conn.execute(
                "UPDATE cluster_nodes SET canceled_revision = ?, deploy_json = ? WHERE node_id = ?",
                (cancel_num, json.dumps(next_deploy), node_id),
            )
            conn.commit()
        self._record_deploy_run(node_id, next_deploy, deploy)
        return self.get_node(node_id)

    def remove_node(self, node_id: str) -> bool:
        nodes = self.list_nodes()
        cf_node = self._cloudflare_node_id(self._parse_json_dict(self._raw_settings_map().get("advanced_json")), nodes)
        with self._db.get_connection() as conn:
            cursor = conn.execute("DELETE FROM cluster_nodes WHERE node_id = ?", (node_id,))
            conn.execute("DELETE FROM cluster_node_logs WHERE node_id = ?", (node_id,))
            conn.commit()
            removed = cursor.rowcount == 1
        if removed and cf_node == node_id:
            # cloudflared falls back to the hub node, which has to redeploy to start it
            for node in nodes:
                if node["node_id"] != node_id and (node.get("mode") == "hub" or "hub" in (node.get("roles") or [])):
                    self.bump_node_revision(node["node_id"])
        return removed

    def render_node_compose(self, node_id: str) -> dict:
        with self._db.get_connection() as conn:
            row = conn.execute("SELECT * FROM cluster_nodes WHERE node_id = ?", (node_id,)).fetchone()
        if row is None:
            raise ClusterError(f"Unknown node: {node_id}", status_code=404)
        return self._render_stack_for_row(row, self.get_settings(), include_secrets=False)

    def get_discovered_peers(self, *, modes: tuple[str, ...] = ("unpaired",)) -> list[dict]:
        paired_ids = {node["node_id"] for node in self.list_nodes()}
        allowed_modes = set(modes)
        now = time.monotonic()
        fresh: list[dict] = []
        with self._lock:
            expired: list[str] = []
            for peer_id, (seen_at, peer) in self._discovered_peers.items():
                if now - seen_at > self.PEER_TTL_SECONDS or peer_id in paired_ids:
                    expired.append(peer_id)
                elif peer.get("mode") in allowed_modes:
                    fresh.append(dict(peer))
            for peer_id in expired:
                self._discovered_peers.pop(peer_id, None)
        fresh.sort(key=lambda item: (item.get("hostname") or "", item.get("node_id") or ""))
        return fresh

    def _ingest_discovered_peers(self, peers: list) -> None:
        now = time.monotonic()
        with self._lock:
            for item in peers:
                if not isinstance(item, dict):
                    continue
                peer_id = str(item.get("node_id") or "").strip()
                if not peer_id:
                    continue
                ip = str(item.get("ip") or "").strip()
                port = int(item.get("port") or 8443)
                peer_entry = {
                    "node_id": peer_id,
                    "hostname": str(item.get("hostname") or ""),
                    "ip": ip,
                    "port": port,
                    "agent_url": f"https://{ip}:{port}" if ip else "",
                    "mode": str(item.get("mode") or "unpaired"),
                    "cluster_id": str(item.get("cluster_id") or ""),
                    "cluster_name": str(item.get("cluster_name") or ""),
                    "cert_fingerprint": str(item.get("cert_fingerprint") or ""),
                    "hardware": item.get("hardware") if isinstance(item.get("hardware"), dict) else {},
                }
                self._discovered_peers[peer_id] = (now, peer_entry)

    def _render_stack_for_row(self, row, settings: dict, *, include_secrets: bool = True) -> dict:
        roles = self._parse_json_list(row["roles_json"])
        revision = row["desired_revision"] or "rev-0"
        source_url = row["source_url"] or settings["default_source_url"]
        source_sha256 = row["source_sha256"] if row["source_url"] else settings["default_source_sha256"]
        if (settings.get("local_source_dir") or "").strip():
            with self._lock:
                active_local = self._active_local_source_locked()
                fallback_hub = self._active_local_source_fallback_hub_url
            if active_local is not None:
                local_token, local_sha = active_local
                hub_base = (self.resolve_hub_url(settings) or fallback_hub).rstrip("/")
                source_url = (
                    f"{hub_base}/api/cluster/local-source/{local_token}"
                    if hub_base
                    else f"/api/cluster/local-source/{local_token}"
                )
                source_sha256 = local_sha
        node_settings = self._parse_json_dict(row["settings_json"]) if "settings_json" in row.keys() else {}
        adv = self._get_internal_advanced(settings, include_secrets=include_secrets)
        nodes = self.list_nodes()
        hardware = self._parse_json_dict(row["hardware_json"]) if "hardware_json" in row.keys() else {}
        caddy_cert_pem = ""
        caddy_key_pem = ""
        if "hub" in roles and str(adv.get("caddy_enabled", "true")).lower() == "true":
            cert_pem, key_pem, _ = self._ensure_caddy_cert(settings=settings, nodes=nodes)
            caddy_cert_pem = cert_pem
            caddy_key_pem = key_pem if include_secrets else "# redacted in preview\n"
        cluster_ca_cert_pem = ""
        node_tls_cert_pem = ""
        node_tls_key_pem = ""
        try:
            cluster_ca_cert_pem = self._ca.get_ca_cert_pem()
            if any(r in self._renderer.NODE_ROLES for r in roles):
                node_ip = self._extract_host(row["agent_url"])
                node_hostname = str(row["hostname"] or "").strip()
                is_hub_node = "hub" in roles or (row["mode"] == "hub")
                node_sans = ClusterCa.collect_node_sans(
                    ip=node_ip,
                    hostname=node_hostname,
                    is_hub_node=is_hub_node,
                )
                n_cert, n_key = self._ca.ensure_node_cert(
                    row["node_id"],
                    node_sans,
                    common_name=node_hostname or row["node_id"],
                )
                node_tls_cert_pem = n_cert
                node_tls_key_pem = n_key if include_secrets else "# redacted in preview\n"
        except ClusterCaError as exc:
            raise ClusterError(str(exc), status_code=500) from exc
        return self._renderer.render(
            revision=revision,
            roles=roles,
            gpu_backend=row["gpu_backend"] or "cpu",
            cluster_name=row["cluster_name"] or settings["cluster_name"],
            source_url=source_url,
            source_sha256=source_sha256,
            hub_url=self.resolve_hub_url(settings),
            models=settings.get("models"),
            node_settings=node_settings,
            cluster_advanced=adv,
            cluster_nodes=nodes,
            current_node_id=row["node_id"],
            caddy_cert_pem=caddy_cert_pem,
            caddy_key_pem=caddy_key_pem,
            cluster_ca_cert_pem=cluster_ca_cert_pem,
            node_tls_cert_pem=node_tls_cert_pem,
            node_tls_key_pem=node_tls_key_pem,
            cuda_version=str(hardware.get("cuda_version") or ""),
            amd_gfx=str(hardware.get("amd_gfx") or ""),
            gpus=hardware.get("gpus") if isinstance(hardware.get("gpus"), list) else None,
        )

    @staticmethod
    def _pem_sha256_fingerprint(cert_pem: str) -> str:
        der = ssl.PEM_cert_to_DER_cert(cert_pem)
        digest = hashlib.sha256(der).hexdigest().upper()
        return ":".join(digest[i:i + 2] for i in range(0, len(digest), 2))

    def _ensure_caddy_cert(
        self,
        *,
        settings: dict,
        nodes: list[dict],
        force: bool = False,
    ) -> tuple[str, str, str]:
        adv = settings.get("advanced") or {}
        hosts = self._renderer.collect_caddy_hosts(
            cluster_advanced=adv,
            hub_url=settings.get("hub_url") or "",
            cluster_nodes=nodes,
        )
        san_str = self._renderer.caddy_cert_san(hosts)
        required_sans = {s for s in san_str.split(",") if s}

        raw = self._raw_settings_map()
        existing_cert = (raw.get("caddy_cert_pem") or "").strip()
        existing_key = (raw.get("caddy_key_pem") or "").strip()
        existing_sans = {s for s in (raw.get("caddy_cert_sans") or "").split(",") if s}
        existing_fp = (raw.get("caddy_cert_fingerprint") or "").strip()

        if (
            not force
            and existing_cert
            and existing_key
            and required_sans.issubset(existing_sans)
        ):
            if not existing_fp:
                existing_fp = self._pem_sha256_fingerprint(existing_cert)
            return existing_cert + "\n", existing_key + "\n", existing_fp

        cn = (str(adv.get("caddy_host") or "rueckgrat.hub").strip() or "rueckgrat.hub")[:64]
        with tempfile.TemporaryDirectory(prefix="rg_caddy_cert_") as tmpdir:
            key_path = Path(tmpdir) / "rueckgrat-caddy.key"
            cert_path = Path(tmpdir) / "rueckgrat-caddy.cert"
            proc = subprocess.run(
                [
                    "openssl", "req", "-x509", "-nodes", "-days", "3650",
                    "-newkey", "rsa:2048",
                    "-keyout", str(key_path),
                    "-out", str(cert_path),
                    "-subj", f"/CN={cn}",
                    "-addext", f"subjectAltName = {san_str}",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0 or not cert_path.is_file() or not key_path.is_file():
                raise ClusterError(
                    f"Failed to generate Caddy TLS certificate: {(proc.stderr or proc.stdout).strip()}",
                    status_code=500,
                )
            cert_pem = cert_path.read_text(encoding="utf-8")
            key_pem = key_path.read_text(encoding="utf-8")

        fingerprint = self._pem_sha256_fingerprint(cert_pem)
        with self._db.get_connection() as conn:
            for key, value in (
                ("caddy_cert_pem", cert_pem.strip()),
                ("caddy_key_pem", key_pem.strip()),
                ("caddy_cert_sans", san_str),
                ("caddy_cert_fingerprint", fingerprint),
            ):
                conn.execute(
                    "INSERT INTO cluster_settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, value),
                )
            conn.commit()
        return cert_pem, key_pem, fingerprint

    def get_hub_access_info(self, settings: dict | None = None, nodes: list[dict] | None = None) -> dict:
        cfg = settings if settings is not None else self.get_settings()
        node_list = nodes if nodes is not None else self.list_nodes()
        adv = cfg.get("advanced") or {}
        caddy_enabled = str(adv.get("caddy_enabled", "true")).lower() == "true"
        caddy_host = str(adv.get("caddy_host") or "rueckgrat.hub").strip() or "rueckgrat.hub"
        caddy_http_port = int(adv.get("caddy_http_port") or 80)
        caddy_https_port = int(adv.get("caddy_https_port") or 443)
        port_suffix = "" if caddy_https_port == 443 else f":{caddy_https_port}"
        chat_url = f"https://{caddy_host}{port_suffix}" if caddy_enabled else ""

        lan_ip = ""
        for node in node_list:
            if node.get("mode") == "hub" or "hub" in (node.get("roles") or []):
                ip = str(node.get("ip") or "").strip()
                if ip and ip not in ("127.0.0.1", "localhost"):
                    lan_ip = ip
                    break
        if not lan_ip:
            hub_host = self._extract_host(cfg.get("hub_url"))
            if hub_host and hub_host not in ("127.0.0.1", "localhost"):
                lan_ip = hub_host
        lan_url = f"https://{lan_ip}{port_suffix}" if (caddy_enabled and lan_ip) else ""

        cf_enabled = str(adv.get("cloudflare_enabled", "false")).lower() == "true"
        cf_hostname = str(adv.get("cloudflare_hostname") or "").strip()
        cf_url = f"https://{cf_hostname}" if (cf_enabled and cf_hostname) else ""

        cert_fp = str(adv.get("caddy_cert_fingerprint") or "").strip()
        if caddy_enabled and not cert_fp:
            try:
                _, _, cert_fp = self._ensure_caddy_cert(settings=cfg, nodes=node_list)
            except ClusterError:
                cert_fp = ""

        return {
            "caddy_enabled": caddy_enabled,
            "caddy_host": caddy_host,
            "caddy_http_port": caddy_http_port,
            "caddy_https_port": caddy_https_port,
            "chat_url": chat_url,
            "lan_ip": lan_ip,
            "lan_url": lan_url,
            "cloudflare_enabled": cf_enabled,
            "cloudflare_hostname": cf_hostname,
            "cloudflare_url": cf_url,
            "cert_fingerprint": cert_fp,
        }

    def _serialize_node(self, row) -> dict:
        last_seen_at = row["last_seen_at"]
        online = False
        if last_seen_at:
            try:
                seen_dt = datetime.fromisoformat(last_seen_at)
                if seen_dt.tzinfo is None:
                    seen_dt = seen_dt.replace(tzinfo=timezone.utc)
                age = (datetime.now(timezone.utc) - seen_dt).total_seconds()
                online = age <= self.ONLINE_THRESHOLD_SECONDS
            except ValueError:
                online = False

        desired_rev = row["desired_revision"] or ""
        applied_rev = row["applied_revision"] or ""
        canceled_rev = int(row["canceled_revision"] or 0) if "canceled_revision" in row.keys() else 0
        deploy_dict = self._parse_json_dict(row["deploy_json"]) if "deploy_json" in row.keys() else {}
        return {
            "node_id": row["node_id"],
            "hostname": row["hostname"],
            "ip": self._extract_host(row["agent_url"]),
            "agent_url": row["agent_url"],
            "cert_fingerprint": row["cert_fingerprint"],
            "mode": row["mode"],
            "cluster_name": row["cluster_name"],
            "roles": self._parse_json_list(row["roles_json"]),
            "gpu_backend": row["gpu_backend"],
            "source_url": row["source_url"],
            "source_sha256": row["source_sha256"],
            "settings": self._parse_json_dict(row["settings_json"]) if "settings_json" in row.keys() else {},
            "desired_revision": desired_rev,
            "applied_revision": applied_rev,
            "canceled_revision": canceled_rev,
            "synced": bool(not desired_rev or desired_rev == applied_rev),
            "deploy_status": self._deploy_status(
                desired_rev,
                applied_rev,
                deploy_dict,
                canceled_rev,
            ),
            "hardware": self._parse_json_dict(row["hardware_json"]),
            "containers": self._parse_json_list(row["containers_json"]),
            "container_commands": [
                {"service": c.get("service"), "action": c.get("action")}
                for c in (self._parse_json_list(row["container_commands_json"]) if "container_commands_json" in row.keys() else [])
                if isinstance(c, dict)
            ],
            "deploy": self._parse_json_dict(row["deploy_json"]) if "deploy_json" in row.keys() else {},
            "last_seen_at": last_seen_at,
            "online": online,
            "last_error": row["last_error"],
            "last_error_at": (row["last_error_at"] or "") if "last_error_at" in row.keys() else "",
            "agent_version": row["agent_version"],
            "created_at": row["created_at"],
        }

    # ---- deploy logs and agent self-update failures for the Logs page ----------------------------

    def _record_deploy_run(self, node_id: str, deploy: dict, prev_deploy: dict) -> None:
        """Keeps the deploy run a node reports in cluster_node_logs, one row per run (identified by its
        started_at), updated while the run progresses. A run without log output, message or error is not kept."""
        state = str(deploy.get("state") or "idle")
        lines = [str(line) for line in (deploy.get("log_tail") or [])]
        message = str(deploy.get("message") or "")
        error = str(deploy.get("error") or "")
        if state == "idle" or not (lines or error or (message and state != "queued")):
            return
        try:
            started = int(deploy.get("started_at") or 0)
        except (TypeError, ValueError):
            started = 0
        target = str(deploy.get("target_revision") or "")
        run_key = str(started) if started > 0 else "rev:" + target
        now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
        started_iso = (
            datetime.fromtimestamp(started, timezone.utc).isoformat(timespec="seconds") if started > 0 else now_iso
        )
        with self._db.get_connection() as conn:
            existing = conn.execute(
                "SELECT id FROM cluster_node_logs WHERE node_id = ? AND service = ? AND run_key = ?",
                (node_id, self.DEPLOY_LOG_SERVICE, run_key),
            ).fetchone()
            if existing is None and started <= 0 and state == str(prev_deploy.get("state") or ""):
                return
            conn.execute(
                '''
                INSERT INTO cluster_node_logs
                    (node_id, service, run_key, started_at, updated_at, state, target, message, log_text, error)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (node_id, service, run_key) DO UPDATE SET
                    updated_at = excluded.updated_at,
                    state = excluded.state,
                    target = excluded.target,
                    message = excluded.message,
                    log_text = excluded.log_text,
                    error = excluded.error
                ''',
                (node_id, self.DEPLOY_LOG_SERVICE, run_key, started_iso, now_iso, state, target, message,
                 "\n".join(lines), error),
            )
            self._trim_node_logs(conn, node_id, self.DEPLOY_LOG_SERVICE)
            conn.commit()

    def _record_agent_update_failure(self, node_id: str, last_error: str, at_iso: str) -> None:
        """Keeps a newly reported agent self-update failure in cluster_node_logs for the Logs page."""
        with self._db.get_connection() as conn:
            conn.execute(
                '''
                INSERT OR IGNORE INTO cluster_node_logs
                    (node_id, service, run_key, started_at, updated_at, state, error)
                VALUES (?, ?, ?, ?, ?, 'failed', ?)
                ''',
                (node_id, self.AGENT_UPDATE_LOG_SERVICE, at_iso + "|" + last_error, at_iso, at_iso, last_error),
            )
            self._trim_node_logs(conn, node_id, self.AGENT_UPDATE_LOG_SERVICE)
            conn.commit()

    def _trim_node_logs(self, conn, node_id: str, service: str) -> None:
        conn.execute(
            '''
            DELETE FROM cluster_node_logs WHERE node_id = ? AND service = ? AND id NOT IN (
                SELECT id FROM cluster_node_logs WHERE node_id = ? AND service = ? ORDER BY id DESC LIMIT ?
            )
            ''',
            (node_id, service, node_id, service, self.DEPLOY_LOG_RUNS_PER_NODE),
        )

    def list_node_log_entries(self) -> list[dict]:
        """Log entries of the deploy runs and agent self-update failures the Hub recorded for its paired nodes,
        for the Deploy source of the Logs page. Each run gives a header line, its deploy log lines (all stamped with the run's start)
        and, when it failed, an error line; each self-update failure gives one error line."""
        with self._db.get_connection() as conn:
            rows = conn.execute(
                '''
                SELECT l.*, n.hostname FROM cluster_node_logs l
                JOIN cluster_nodes n ON n.node_id = l.node_id
                ORDER BY l.id
                '''
            ).fetchall()
        entries: list[dict] = []
        for row in rows:
            name = row["hostname"] or row["node_id"]

            def add(ts: str, level: str, line: str) -> None:
                entries.append({
                    "ts": ts,
                    "node_id": row["node_id"],
                    "node": name,
                    "service": row["service"],
                    "level": level,
                    "line": line,
                })

            if row["service"] == self.AGENT_UPDATE_LOG_SERVICE:
                add(row["started_at"], "error", str(row["error"]))
                continue
            state = str(row["state"])
            head = "Deploy " + state + (" (" + row["target"] + ")" if row["target"] else "")
            if row["message"]:
                head += ": " + row["message"]
            add(row["started_at"], "error" if state == "failed" else "info", head)
            for line in str(row["log_text"] or "").splitlines():
                add(row["started_at"], "info", line)
            error = str(row["error"] or "")
            if error:
                known = set(str(row["log_text"] or "").splitlines())
                for line in error.splitlines():
                    if line and line not in known:
                        add(row["started_at"], "error", line)
        return entries

    def _normalize_deploy(self, raw) -> dict | None:
        if not isinstance(raw, dict):
            return None
        state = str(raw.get("state") or "idle").strip().lower()
        if state not in self.DEPLOY_STATES:
            state = "idle"
        try:
            started_at = int(raw.get("started_at") or 0)
        except (TypeError, ValueError):
            started_at = 0
        log_tail = raw.get("log_tail")
        if isinstance(log_tail, str):
            lines = log_tail.splitlines()
        elif isinstance(log_tail, list):
            lines = [str(line) for line in log_tail]
        else:
            lines = []
        lines = lines[-self.DEPLOY_LOG_TAIL_LINES:]
        while len(lines) > 1 and sum(len(line) + 1 for line in lines) > self.DEPLOY_LOG_TAIL_CHARS:
            lines.pop(0)
        return {
            "state": state,
            "target_revision": str(raw.get("target_revision") or ""),
            "message": str(raw.get("message") or "")[:500],
            "started_at": max(started_at, 0),
            "log_tail": lines,
            "error": str(raw.get("error") or "")[-self.DEPLOY_ERROR_CHARS:],
            **self._normalize_deploy_progress(raw),
        }

    @staticmethod
    def _normalize_deploy_progress(raw: dict) -> dict:
        """Determinate download progress (progress_total_bytes, progress_bytes, progress_pct,
        progress_speed_bps) reported by newer agents; empty when unknown or not sent (older agents)."""
        try:
            total = int(raw.get("progress_total_bytes") or 0)
            done = int(raw.get("progress_bytes") or 0)
            speed = float(raw.get("progress_speed_bps") or 0)
        except (TypeError, ValueError, OverflowError):
            return {}
        if total <= 0:
            return {}
        done = min(max(done, 0), total)
        if speed != speed or speed < 0:  # NaN or negative
            speed = 0.0
        return {
            "progress_bytes": done,
            "progress_total_bytes": total,
            "progress_pct": round(100.0 * done / total, 1),
            "progress_speed_bps": speed,
        }

    def _deploy_status(self, desired_rev: str, applied_rev: str, deploy: dict, canceled_rev: int = 0) -> str:
        state = str(deploy.get("state") or "idle")
        desired_num = self._revision_number(desired_rev)
        is_canceled = bool(desired_rev) and desired_rev != applied_rev and canceled_rev > 0 and desired_num > 0 and desired_num <= canceled_rev
        pending = bool(desired_rev) and desired_rev != applied_rev and not is_canceled
        if state == "canceling":
            return "Canceling…"
        if state == "downloading_models":
            return "Downloading models"
        if state in self.DEPLOY_ACTIVE_STATES:
            return state.capitalize()
        if state == "canceled" and not pending:
            return "Canceled"
        if is_canceled:
            return "Canceled"
        if state == "failed" and (pending or deploy.get("target_revision") == applied_rev):
            return "Failed"
        if pending:
            return "Pending"
        return "Synced"

    @staticmethod
    def _revision_number(revision: str | None) -> int:
        text = (revision or "").strip()
        if text.startswith("rev-"):
            text = text[4:]
        if text.isdigit():
            val = int(text)
            return val if val > 0 else 0
        return 0

    def _next_revision(self, current: str | None) -> str:
        text = (current or "").strip()
        if text.startswith("rev-"):
            try:
                return f"rev-{int(text[4:]) + 1}"
            except ValueError:
                pass
        return "rev-1"

    @staticmethod
    def _gpu_number(value) -> float | None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value) if value >= 0 else None

    def get_gpu_telemetry(self) -> list[dict]:
        """latest live GPU metrics of every paired node, from its last heartbeat: per GPU utilization_pct and
        vram_used_mb / vram_total_mb / vram_free_mb (headroom). A value is None when the node does not report it
        (older agents, unsupported GPU). Offline nodes keep their last sample, marked not online."""
        result = []
        for node in self.list_nodes():
            hardware = node.get("hardware") if isinstance(node.get("hardware"), dict) else {}
            gpus = hardware.get("gpus") if isinstance(hardware.get("gpus"), list) else []
            entries = []
            for index, gpu in enumerate(gpus):
                if not isinstance(gpu, dict):
                    continue
                total = self._gpu_number(gpu.get("vram_total_mb", gpu.get("vram_mb")))
                free = self._gpu_number(gpu.get("vram_free_mb"))
                used = self._gpu_number(gpu.get("vram_used_mb"))
                if used is None and total is not None and free is not None:
                    used = max(0.0, total - free)
                if free is None and total is not None and used is not None:
                    free = max(0.0, total - used)
                util = self._gpu_number(gpu.get("utilization_pct"))
                entries.append({
                    "index": index,
                    "name": str(gpu.get("name") or f"GPU {index}"),
                    "utilization_pct": None if util is None else min(util, 100.0),
                    "vram_used_mb": None if used is None else round(used),
                    "vram_total_mb": None if total is None else round(total),
                    "vram_free_mb": None if free is None else round(free),
                })
            result.append({
                "node_id": node.get("node_id"),
                "hostname": node.get("hostname") or "",
                "online": bool(node.get("online")),
                "sampled_at": node.get("last_seen_at"),
                "gpus": entries,
            })
        return result

    def get_gpu_utilization_pct(self) -> float | None:
        """the highest live GPU utilization reported by an online node, None when no online node reports one
        (usage analytics samples this during inference)"""
        values = [
            gpu["utilization_pct"]
            for node in self.get_gpu_telemetry() if node["online"]
            for gpu in node["gpus"] if gpu["utilization_pct"] is not None
        ]
        return max(values) if values else None

    def get_sandbox_node_headroom(self, contact_counts: dict[str, int]) -> dict[str, dict]:
        """#245 Computes remaining RAM/disk headroom per cluster node for sandbox contact placement,
        reserving resources for all configured services (running or idle)."""
        from .cluster_planner import ClusterPlanner

        planner = ClusterPlanner()
        models = self.get_settings().get("models")
        estimates = planner.role_estimates_for(models) if models else None
        out: dict[str, dict] = {}
        for node in self.list_nodes():
            nid = node["node_id"]
            out[nid] = planner.sandbox_node_headroom(
                node,
                assigned_contacts=int(contact_counts.get(nid, 0)),
                role_estimates=estimates,
            )
        return out

    def get_host_resource_usage(self) -> list[dict]:
        """latest GPU, CPU and RAM utilization of every online paired node, from its last heartbeat (usage analytics
        samples this at inference end). gpu_util_pct is the node's highest GPU utilization, None without a GPU or
        when it is not reported; cpu_util_pct is None for agents that do not report it yet; ram_util_pct is the
        share of RAM in use (total minus available)."""
        telemetry = {node["node_id"]: node for node in self.get_gpu_telemetry()}
        result = []
        for node in self.list_nodes():
            if not node.get("online"):
                continue
            hardware = node.get("hardware") if isinstance(node.get("hardware"), dict) else {}
            gpu_values = [
                gpu["utilization_pct"]
                for gpu in telemetry.get(node.get("node_id"), {}).get("gpus", [])
                if gpu["utilization_pct"] is not None
            ]
            cpu = self._gpu_number(hardware.get("cpu_util_pct"))
            ram_total = self._gpu_number(hardware.get("ram_total_mb"))
            ram_free = self._gpu_number(hardware.get("ram_free_mb"))
            ram_used = None
            ram_pct = None
            if ram_total is not None and ram_total > 0 and ram_free is not None:
                ram_used = max(0.0, ram_total - ram_free)
                ram_pct = min(100.0, 100.0 * ram_used / ram_total)
            result.append({
                "node_id": node.get("node_id"),
                "hostname": node.get("hostname") or node.get("node_id") or "",
                "gpu_util_pct": max(gpu_values) if gpu_values else None,
                "cpu_util_pct": None if cpu is None else min(cpu, 100.0),
                "ram_util_pct": None if ram_pct is None else round(ram_pct, 1),
                "ram_used_mb": None if ram_used is None else round(ram_used),
                "ram_total_mb": None if ram_total is None or ram_total <= 0 else round(ram_total),
            })
        return result

    def _detect_gpu_backend(self, hardware: dict) -> str:
        gpus = hardware.get("gpus") if isinstance(hardware, dict) else None
        if isinstance(gpus, list) and gpus:
            for gpu in gpus:
                name = str(gpu.get("name") or "").lower() if isinstance(gpu, dict) else ""
                if any(tag in name for tag in ("nvidia", "geforce", "rtx", "gtx", "tesla", "quadro", "a100", "h100")):
                    return "nvidia"
                if any(tag in name for tag in ("amd", "radeon", "instinct")):
                    return "amd"
        return "cpu"

    def _extract_host(self, url: str | None) -> str:
        text = (url or "").strip()
        if not text:
            return ""
        parsed = urlparse(text if "://" in text else f"https://{text}")
        return parsed.hostname or ""

    def _parse_json_list(self, raw: str | None) -> list:
        try:
            parsed = json.loads(raw or "[]")
            return parsed if isinstance(parsed, list) else []
        except json.JSONDecodeError:
            return []

    def _parse_json_dict(self, raw: str | None) -> dict:
        try:
            parsed = json.loads(raw or "{}")
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
