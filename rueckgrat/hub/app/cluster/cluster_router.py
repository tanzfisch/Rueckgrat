from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from .analytics_page import AnalyticsPage
from .cluster_log_collector import ClusterLogCollector
from .cluster_manager import ClusterError, ClusterManager
from .cluster_planner import ClusterPlanner
from .cluster_page import ClusterPage
from .dashboard_page import DashboardPage
from .hub_manager_access import HubManagerAccess
from .hub_shell import HubShell
from .web_i18n import WebI18n
from .debug_page import DebugPage
from .protocols_page import ProtocolsPage
from .logs_page import LogsPage
from .node_readiness import NodeReadiness
from .stack_renderer import StackRenderer
from .update_checker import UpdateChecker


class HeartbeatRequest(BaseModel):
    node_id: str
    agent_version: str = ""
    applied_revision: str = ""
    hostname: str = ""
    hardware: dict = Field(default_factory=dict)
    containers: list[dict] = Field(default_factory=list)
    discovered_peers: list[dict] = Field(default_factory=list)
    last_error: str = ""
    deploy: dict | None = None


class ProbeNodeRequest(BaseModel):
    agent_url: str


class PairNodeRequest(BaseModel):
    agent_url: str
    pairing_code: str = ""
    hub_url: str = ""


class UpdateRolesRequest(BaseModel):
    roles: list[str]
    gpu_backend: str | None = None
    source_url: str | None = None
    source_sha256: str | None = None
    settings: dict | None = None


class PlanRequest(BaseModel):
    features: list[str] | None = None
    feature_assignments: dict[str, str] | None = None
    roles: list[str] | None = None
    role_assignments: dict[str, str | list[str]] | None = None
    models: dict[str, str] | None = None


class PlanApplyRequest(BaseModel):
    feature_assignments: dict[str, str] | None = None
    role_assignments: dict[str, str | list[str]] | None = None
    models: dict[str, str] | None = None
    nomad: dict | None = None
    service_settings: dict | None = None
    enabled_roles: list[str] | None = None


class AgentUpdateRequest(BaseModel):
    node_id: str | None = None
    tag: str = "latest"
    version: str = ""
    url: str = ""
    sha256: str = ""


class UpdateSettingsRequest(BaseModel):
    cluster_name: str | None = None
    default_source_url: str | None = None
    default_source_sha256: str | None = None
    local_source_node_id: str | None = None
    local_source_dir: str | None = None
    allow_internet_hub_manager: bool | None = None
    hub_url: str | None = None
    hub_cert_fingerprint: str | None = None
    agent_update_version: str | None = None
    agent_update_url: str | None = None
    agent_update_sha256: str | None = None
    models: dict[str, str] | None = None
    advanced: dict | None = None
    # auto-save: store the settings without deploying; Apply & Deploy pushes them later
    defer_deploy: bool = False
    # auto-save: Cluster Setup selection (ticked service -> chosen node) not applied yet
    setup_role_assignments: dict[str, str | list[str]] | None = None
    service_settings: dict | None = None


class ProtonmailAccountRequest(BaseModel):
    """#338 hub-level Proton Mail Bridge settings & Rueckgrat's own email account; blank password keeps stored one"""
    imap_host: str | None = None
    imap_port: int | None = None
    smtp_host: str | None = None
    smtp_port: int | None = None
    hub_address: str | None = None
    hub_password: str | None = None
    clear_hub_password: bool = False
    alert_recipient: str | None = None


class MatrixAccountRequest(BaseModel):
    """#339 the Matrix account settings; a blank password or access token keeps the stored one"""
    homeserver_url: str | None = None
    user: str | None = None
    password: str | None = None
    access_token: str | None = None
    clear_password: bool = False
    clear_access_token: bool = False
    allowed_users: str | None = None


class SetupAdminRequest(BaseModel):
    username: str
    password: str


class CreateUserRequest(BaseModel):
    username: str
    password: str = ""
    no_password: bool = False       # the admin chose "No password": the user logs in with the username only
    nsfw_allowed: bool = False
    cameras_allowed: bool = False
    surveillance_allowed: bool = False
    surveillance_manage_allowed: bool = False
    is_admin: bool = False


class ResetPasswordRequest(BaseModel):
    password: str = ""
    no_password: bool = False       # the admin chose "No password" instead of a new password


class UpdatePermissionsRequest(BaseModel):
    nsfw_allowed: bool | None = None
    cameras_allowed: bool | None = None
    surveillance_allowed: bool | None = None
    surveillance_manage_allowed: bool | None = None
    is_admin: bool | None = None


class CreateInviteRequest(BaseModel):
    email: str | None = None
    days: float = 7                 # 0 = never expires, like "invite create --days 0"
    max_uses: int = 1
    allow_nsfw: bool = False
    allow_cameras: bool = False
    allow_surveillance: bool = False
    allow_surveillance_manage: bool = False


class UpdateInvitePermissionsRequest(BaseModel):
    allow_nsfw: bool | None = None
    allow_cameras: bool | None = None
    allow_surveillance: bool | None = None
    allow_surveillance_manage: bool | None = None


class UpdateLogLevelRequest(BaseModel):
    level: str


class UpdateOfflineSimulateRequest(BaseModel):
    enabled: bool


class MaintenanceRunRequest(BaseModel):
    job: str | None = None
    all: bool = False
    user: str | None = None


class ClusterRouter:
    """FastAPI router exposing cluster heartbeat, admin API, and the Hub Management web UI (/dashboard, /cluster, /users)."""

    # #233 fonts the Hub serves for Hindi and Bengali (see hub_font)
    HUB_FONTS = frozenset({"NotoSansDevanagari-Regular.ttf", "NotoSansBengali-Regular.ttf", "RueckgratFlags.ttf"})


    # the user permission columns the Users page sets (user create / user modify), and their ChatDB setters
    _USER_PERMISSIONS = ("nsfw_allowed", "cameras_allowed", "surveillance_allowed", "surveillance_manage_allowed")
    _ADMIN_PERMISSION = "is_admin"     # #326 may open Hub Management
    _NO_PASSWORD_ADMIN = "A user without a password cannot be an admin"
    # #326 invite permissions of the Invites API (allow_*) -> their invites columns
    _INVITE_PERMISSIONS = {"allow_nsfw": "nsfw_allowed", "allow_cameras": "cameras_allowed",
                           "allow_surveillance": "surveillance_allowed",
                           "allow_surveillance_manage": "surveillance_manage_allowed"}
    _INVITE_SIGNUP_URL = "https://rickratz.com/?invite={token}"     # the signup url placeholder of the former hub management tool
    ADMIN_REQUIRED = "Admin access required"

    def __init__(
        self,
        get_manager: Callable[[], ClusterManager],
        get_current_user: Callable,
        page: ClusterPage | None = None,
        dashboard_page: DashboardPage | None = None,
        hub_version: str = "",
        hash_password: Callable[[str], str] | None = None,
        on_user_created: Callable[[int], None] | None = None,
        on_password_set: Callable[[str, str], None] | None = None,
    ) -> None:
        self._get_manager = get_manager
        self._get_current_user = get_current_user
        self._page = page or ClusterPage()
        self._dashboard_page = dashboard_page or DashboardPage()
        self._fallback_storage = None
        self._logs_page = LogsPage()
        self._debug_page = DebugPage()
        self._protocols_page = ProtocolsPage()
        self._analytics_page = AnalyticsPage()
        from app.maintenance.manual_maintenance_run import ManualMaintenanceRun
        self._manual_maintenance = ManualMaintenanceRun()
        self._hash_password = hash_password
        self._on_user_created = on_user_created
        self._on_password_set = on_password_set
        self._hub_version = hub_version
        self._planner = ClusterPlanner()
        self._update_checker: UpdateChecker | None = None
        # #326 Hub Management is LAN-only unless allow_internet_hub_manager is on
        self._router = APIRouter(dependencies=[Depends(self._enforce_hub_manager_access)])
        self._setup_lock = threading.Lock()   # first-run admin account: one creation at a time
        self._register_routes()
        self._register_setup_routes()
        self._register_user_routes()
        self._register_invite_routes()
        self._register_debug_routes()
        self._register_matrix_routes()
        self._register_protonmail_routes()
        self._register_blocked_sender_routes()
        self._register_analytics_routes()

    def _enforce_hub_manager_access(self, request: Request) -> None:
        HubManagerAccess(self._get_manager()).enforce(request)

    def get_router(self) -> APIRouter:
        return self._router

    def _updates(self) -> UpdateChecker:
        """#326 the Dashboard's GitHub update check (one per router, so its cache is shared)"""
        if self._update_checker is None:
            self._update_checker = UpdateChecker(self._get_manager(), ClusterRouter._simulate_offline)
        return self._update_checker

    # #326 the log levels the former hub management's "log-level" takes (formerly hub_management.LOG_LEVELS)
    _LOG_LEVELS = ("debug", "info", "warning", "error", "critical")
    _DEFAULT_LOG_LEVEL = "debug"       # get_logger() starts the hub and the nodes at DEBUG

    @classmethod
    def _log_level_state(cls) -> dict:
        from app.utils.hub_settings import HubSettings, SETTINGS_PATH
        from app.utils.infrastructure import LOG_LEVEL
        stored = (HubSettings(SETTINGS_PATH).stored(LOG_LEVEL) or "").strip().lower()
        is_set = stored in cls._LOG_LEVELS
        return {
            "level": stored if is_set else cls._DEFAULT_LOG_LEVEL,
            "stored": is_set,
            "default": cls._DEFAULT_LOG_LEVEL,
            "choices": list(cls._LOG_LEVELS),
        }

    @staticmethod
    def _nomad_advanced(nomad: dict) -> dict:
        """Cluster Setup's NOMAD (Offline Knowledge) block -> the advanced settings keys it owns."""
        enabled = nomad.get("enabled")
        if isinstance(enabled, str):
            enabled = enabled.strip().lower() in ("true", "1", "yes", "on")
        url = str(nomad.get("url") or "").strip()
        advanced: dict = {
            "nomad_enabled": "true" if enabled else "false",
            "nomad_url": url,
            "nomad_meilisearch_port": str(nomad.get("meilisearch_port") or "").strip(),
        }
        if enabled and not url:
            raise ClusterError("Enter the NOMAD host or URL", status_code=400)
        return advanced

    @staticmethod
    def _with_enabled_roles(assignments: dict[str, str | list[str]], enabled_roles: list[str]) -> dict[str, str | list[str]]:
        """Enabled services without a node stay ticked in Cluster Setup with no node selected."""
        merged = dict(assignments)
        for role in enabled_roles:
            merged.setdefault(role, [] if role in ClusterPlanner.MULTI_NODE_ROLES else "")
        return merged

    def _setup_selection(self, manager: ClusterManager, nodes: list[dict]) -> dict[str, str | list[str]]:
        """What Cluster Setup shows ticked: a selection auto-saved on change but not applied yet, otherwise the
        services assigned to nodes plus the stored selection."""
        draft = manager.get_setup_draft()
        if draft is not None:
            return draft
        return ClusterRouter._with_enabled_roles(
            self._planner.infer_active_role_assignments(nodes), manager.get_enabled_roles()
        )

    @staticmethod
    def _renderer_order(roles: list[str]) -> list[str]:
        role_set = {str(r).strip().lower() for r in roles}
        return [role for role in StackRenderer.VALID_ROLES if role in role_set]

    def _extract_bearer(self, request: Request) -> str:
        header = request.headers.get("authorization", "")
        parts = header.split(None, 1)
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return ""
        return parts[1].strip()

    @staticmethod
    def _container_running(container: dict) -> bool:
        state = str(container.get("state") or container.get("status") or "").strip().lower()
        return state == "running" or state.startswith("running") or state == "up" or state.startswith("up ")

    @staticmethod
    def _online_clients(request: Request) -> list[dict]:
        """the apps connected to the hub right now (Dashboard "Clients online"), [] before the hub set them up"""
        clients = getattr(request.app.state, "online_clients", None)
        return clients.list() if clients is not None else []

    def _hub_info(self, request: Request) -> dict:
        """Hub status, version and capabilities from app.state.infrastructure (absent in lightweight test apps)."""
        info: dict = {"available": False, "status": "unknown", "version": self._hub_version, "capabilities": {}, "expected": []}
        infra = getattr(request.app.state, "infrastructure", None)
        if infra is None:
            return info
        try:
            status = infra.get_status()
            nodes = list(getattr(status, "nodes", []) or [])
            info["status"] = "degraded" if any(not getattr(n, "ok", True) for n in nodes) else "ok"
            info["capabilities"] = dict(infra.capabilities() or {})
            info["expected"] = list(infra.expected() or [])
            info["available"] = True
        except Exception:
            info["available"] = False
        return info

    @staticmethod
    def _hub_stats(request: Request) -> dict:
        """Users, activity, jobs, cameras and memory summary counts from app.state.db (absent in lightweight test apps)."""
        stats: dict = {"available": False, "users": 0, "active_users": 0, "running_agent_jobs": 0, "cameras": 0, "cameras_online": 0, "memory": {}}
        db = getattr(request.app.state, "db", None)
        if db is None:
            return stats
        try:
            hub_stats = db.hub_stats() or {}      # active users: the last 24 hours
            stats["users"] = int(hub_stats.get("users") or 0)
            stats["active_users"] = int(hub_stats.get("active_users") or 0)
            stats["running_agent_jobs"] = int(hub_stats.get("running_agent_jobs") or 0)
            stats["cameras"] = len(db.get_cameras() or [])
            cameras = getattr(request.app.state, "cameras", None)
            # without the camera relay node no camera streams
            stats["cameras_online"] = int(db.cameras_online() or 0) if cameras is None or cameras.available() else 0
            memory = db.summary_status() or {}
            stats["memory"] = {k: memory.get(k) for k in ("conversations", "summarized", "missing", "stale", "without_vector", "last_update")}
            stats["available"] = True
        except Exception:
            stats["available"] = False
        return stats

    def _nomad_status(self, request: Request, nomad: dict) -> dict:
        """Cluster NOMAD settings plus what the running hub sees of NOMAD (its url, library and offline map)."""
        status = dict(nomad)
        status.update({"hub_url": "", "hub_source": "", "library": None, "offline_map": None, "kiwix_url": ""})
        infra = getattr(request.app.state, "infrastructure", None)
        running = infra.nomad() if infra is not None and hasattr(infra, "nomad") else None
        if running is None:
            return status
        try:
            status["hub_url"] = running.url()
            status["hub_source"] = infra.settings().source("nomad_url") if infra.settings() is not None else ""
            status["library"] = running.library() is not None
            status["offline_map"] = running.offline_map() is not None
            status["kiwix_url"] = running.kiwix_url()
        except Exception:
            pass
        return status

    @staticmethod
    def _simulate_offline() -> bool:
        """#326 the hub setting simulate_offline, as the former hub management's "offline status" reads it"""
        from app.utils.hub_settings import HubSettings, SETTINGS_PATH
        from app.utils.infrastructure import SIMULATE_OFFLINE
        return HubSettings(SETTINGS_PATH).get(SIMULATE_OFFLINE) == "1"

    def _storage_manager(self, request: Request, db=None):
        storage = getattr(request.app.state, "storage", None)
        if storage is not None:
            return storage
        if self._fallback_storage is None:
            from app.utils.storage_retention import StorageManager
            target_db = db if db is not None else getattr(request.app.state, "db", None) or self._get_manager()._db
            self._fallback_storage = StorageManager(target_db, image_store=getattr(request.app.state, "image_store", None))
        return self._fallback_storage

    def _storage_snapshot(self, request: Request, nodes: list[dict]) -> dict:
        try:
            return self._storage_manager(request).dashboard_snapshot(nodes)
        except Exception as e:
            logger.debug(f"dashboard storage snapshot failed: {e!r}")
            return {"kinds": [], "total_bytes": 0, "warn_free_pct": 10, "warn_free_gb": 20, "nodes": [], "has_low_disk": False}

    def _maintenance_tasks(self, request: Request, db) -> list:
        """the hub's maintenance jobs (summaries, retention), with the running hub's infrastructure when there is one"""
        from app.maintenance import maintenance_tasks
        return maintenance_tasks(db, getattr(request.app.state, "infrastructure", None),
                                 storage_manager=self._storage_manager(request, db))

    def _maintenance_sweeper(self, request: Request, db, tasks):
        """the running hub's MaintenanceSweeper (waits while a reply is being made, uses the hub's nodes), else one like
        the former hub management's "maintenance run" makes: its own node lookup over http and its own task queue"""
        sweeper = getattr(request.app.state, "maintenance", None)
        if sweeper is not None:
            return sweeper
        import asyncio
        from app.maintenance import MaintenanceSweeper, maintenance_tasks
        from app.tasks import TaskQueue
        from app.utils import Infrastructure
        infrastructure = getattr(request.app.state, "infrastructure", None)
        if infrastructure is None:
            infrastructure = Infrastructure()
            asyncio.run(infrastructure.connect_nodes(connect=False))
        return MaintenanceSweeper(db, getattr(request.app.state, "task_queue", None) or TaskQueue(),
                                  maintenance_tasks(db, infrastructure, storage_manager=self._storage_manager(request, db)))

    def _services(self, nodes: list[dict], models: dict) -> list[dict]:
        """One row per enabled service: the node hosting it and the selected model(s)."""
        slot_by_role = {
            "llama": ("llama",),
            "instruct_llama": ("instruct_llama",),
            "tts": ("tts",),
            "image_gen": ("image_sfw", "image_nsfw"),
            "cameras": ("camera_detection",),
        }
        labels = {"hub": "Hub"}
        for role, meta in ClusterPlanner.ROLE_META.items():
            labels[role] = meta.get("label", role)
        hosts: dict[str, dict] = {}
        for node in nodes:
            roles = list(node.get("roles") or [])
            if node.get("mode") == "hub" and "hub" not in roles:
                roles.append("hub")
            for role in roles:
                hosts.setdefault(role, node)
        rows = []
        for role in StackRenderer.VALID_ROLES:
            node = hosts.get(role)
            if node is None:
                continue
            rows.append({
                "role": role,
                "label": labels.get(role, role),
                "node_id": node.get("node_id", ""),
                "hostname": node.get("hostname", ""),
                "node_online": bool(node.get("online")),
                "models": [{"slot": slot, "id": models.get(slot, "")} for slot in slot_by_role.get(role, ())],
            })
        return rows

    def _get_admin_user(self) -> Callable:
        """#326 dependency for the Hub Management routes: the signed-in user, who must be an admin (users.is_admin).
        401 without a valid sign-in (from get_current_user), 403 "Admin access required" for a signed-in non-admin.
        The admin flag is read on every request, so a change on the Users page counts at once."""
        current_user = Depends(self._get_current_user)

        def get_admin_user(request: Request, username: str = current_user) -> str:
            db = getattr(request.app.state, "db", None)
            # an app without a user db (lightweight tests) has no admins to check; the hub always has one
            if db is not None and not db.user_is_admin(username):
                raise HTTPException(status_code=403, detail=self.ADMIN_REQUIRED)
            return username

        return get_admin_user

    def _users_db(self, request: Request):
        """the hub's ChatDB (app.state.db), 503 in an app without one"""
        db = getattr(request.app.state, "db", None)
        if db is None:
            raise HTTPException(status_code=503, detail="User database not available")
        return db

    def _hash_user_password(self, password: str) -> str:
        """the hub's argon2 hashing (main.hash_password), argon2 directly when no hasher was given"""
        if self._hash_password is not None:
            return self._hash_password(password)
        from argon2 import PasswordHasher
        return PasswordHasher().hash(password)

    @staticmethod
    def _find_user(db, user_id: int) -> dict:
        user = db.get_user_by_id(user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User not found")
        return user

    @staticmethod
    def _find_invite(db, invite_id: int) -> dict:
        invite = next((row for row in db.get_invites() if row["id"] == invite_id), None)
        if invite is None:
            raise HTTPException(status_code=404, detail="Invite not found")
        return invite

    @classmethod
    def _invite_json(cls, row: dict) -> dict:
        """one invite of get_invites for the Invites table, without any token (only its hash is stored).
        Status as in the former hub management's "invite list"."""
        if row["uses"] >= row["max_uses"]:
            status = "used"
        elif row["expires_at"] is not None and row["expires_at"] <= datetime.now(timezone.utc).isoformat(timespec="seconds"):
            status = "expired"
        else:
            status = "open"
        invite = {k: row[k] for k in ("id", "created_by", "email", "uses", "max_uses", "expires_at", "created_at")}
        invite["status"] = status
        invite.update({allow: bool(row[column]) for allow, column in cls._INVITE_PERMISSIONS.items()})
        return invite

    def _register_setup_routes(self) -> None:
        """First-run admin account for Hub Management, without sign-in. While the hub has no users at all, the
        sign-in screen asks for the admin account instead; POST creates it with every permission, once."""
        router = self._router

        @router.get("/api/cluster/setup-status")
        def setup_status(request: Request):
            db = self._users_db(request)
            mode = os.environ.get("SIGNUP_MODE", "open").strip().lower()   # same default as main.py
            return {"needs_admin": not db.get_users(), "signup_mode": mode}

        @router.post("/api/cluster/setup-admin", status_code=201)
        def setup_admin(payload: SetupAdminRequest, request: Request):
            db = self._users_db(request)
            name = payload.username.strip()
            if not name:
                raise HTTPException(status_code=400, detail="Username must not be empty")
            if not payload.password:
                raise HTTPException(status_code=400, detail="Password must not be empty")
            with self._setup_lock:
                if db.get_users():
                    raise HTTPException(status_code=409, detail="The admin account already exists. Please sign in.")
                # the first account gets every permission (the former hub management tool's user permission columns)
                perms = {perm: True for perm in self._USER_PERMISSIONS}
                user_id = db.create_user(name, self._hash_user_password(payload.password), is_admin=True, **perms)
            if not user_id:
                raise HTTPException(status_code=409, detail="Username already exists")
            if self._on_user_created is not None:
                self._on_user_created(user_id)     # #279 the default contact a signup gets
            if self._on_password_set is not None:
                self._on_password_set(name, payload.password)
            return {"ok": True, "user_id": user_id, "username": name}

    def _register_user_routes(self) -> None:
        """Hub Management Users (/users): the former hub management tool's user commands over HTTP, for signed-in users like
        the other /api/cluster routes. Never returns password hashes."""
        router = self._router
        user_dep = Depends(self._get_admin_user())

        @router.get("/api/cluster/users")
        def list_users(request: Request, username: str = user_dep):
            db = self._users_db(request)
            users = []
            db_rows = db.get_users_admin()
            for row in db_rows:
                user = {k: row[k] for k in ("id", "username", "created_at")}
                user.update({k: bool(row[k]) for k in self._USER_PERMISSIONS})
                user[self._ADMIN_PERMISSION] = bool(row[self._ADMIN_PERMISSION])
                user["no_password"] = bool(row["no_password"])
                user["admin_count"] = sum(1 for r in db_rows if r[self._ADMIN_PERMISSION])
                user["is_self"] = row["username"] == username
                users.append(user)
            return {"users": users, "current_user": username}

        @router.post("/api/cluster/users", status_code=201)
        def create_user(payload: CreateUserRequest, request: Request, _username: str = user_dep):
            db = self._users_db(request)
            name = payload.username.strip()
            if not name:
                raise HTTPException(status_code=400, detail="Username must not be empty")
            if payload.no_password:
                if payload.is_admin:
                    raise HTTPException(status_code=400, detail=self._NO_PASSWORD_ADMIN)
            elif not payload.password:
                raise HTTPException(status_code=400, detail="Password must not be empty")
            if db.get_user(name) is not None:
                raise HTTPException(status_code=409, detail="Username already exists")
            # same as the former hub management's "user create": argon2 hash and the chosen permissions.
            # no_password: no hash at all, the explicit flag lets the user log in with the username only
            stored = None if payload.no_password else self._hash_user_password(payload.password)
            user_id = db.create_user(name, stored, payload.nsfw_allowed,
                                     payload.cameras_allowed, payload.surveillance_allowed,
                                     payload.surveillance_manage_allowed, is_admin=payload.is_admin,
                                     no_password=payload.no_password)
            if not user_id:
                raise HTTPException(status_code=409, detail="Username already exists")
            if self._on_user_created is not None:
                self._on_user_created(user_id)     # #279 the default contact a signup gets
            if self._on_password_set is not None and not payload.no_password:
                self._on_password_set(name, payload.password)
            return {"ok": True, "user_id": user_id, "username": name}

        @router.post("/api/cluster/users/{user_id}/password")
        def reset_user_password(user_id: int, payload: ResetPasswordRequest, request: Request, _username: str = user_dep):
            db = self._users_db(request)
            user = self._find_user(db, user_id)
            if payload.no_password:
                # the user logs in with the username only from now on. never an admin, and not your own account
                if user[self._ADMIN_PERMISSION]:
                    raise HTTPException(status_code=409, detail=self._NO_PASSWORD_ADMIN)
                if user["username"] == _username:
                    raise HTTPException(status_code=409, detail="You cannot remove your own password")
                if not db.set_no_password(user_id):
                    raise HTTPException(status_code=500, detail="Failed to set the password")
                db.delete_refresh_tokens(user_id)
                if self._on_password_set is not None:
                    self._on_password_set(user["username"], "")     # the file share (SMB) drops its login
                return {"ok": True}
            if not payload.password:
                raise HTTPException(status_code=400, detail="Password must not be empty")
            if not db.update_password(user_id, self._hash_user_password(payload.password)):    # a user without a password gets one
                raise HTTPException(status_code=500, detail="Failed to set the password")
            db.delete_refresh_tokens(user_id)      # like a password change in the app: stay-logged-in sessions end
            if self._on_password_set is not None:
                self._on_password_set(user["username"], payload.password)
            return {"ok": True}

        @router.put("/api/cluster/users/{user_id}/permissions")
        def update_user_permissions(user_id: int, payload: UpdatePermissionsRequest, request: Request,
                                    _username: str = user_dep):
            db = self._users_db(request)
            user = self._find_user(db, user_id)
            setters = {
                "nsfw_allowed": db.set_user_nsfw,
                "cameras_allowed": db.set_user_cameras,
                "surveillance_allowed": db.set_user_surveillance,
                "surveillance_manage_allowed": db.set_user_surveillance_manage,
                self._ADMIN_PERMISSION: db.set_user_admin,
            }
            changes = payload.model_dump(exclude_none=True)
            if not changes:
                raise HTTPException(status_code=400, detail="No permission given")
            if changes.get(self._ADMIN_PERMISSION) and user["no_password"]:
                raise HTTPException(status_code=409, detail=self._NO_PASSWORD_ADMIN)
            if changes.get(self._ADMIN_PERMISSION) is False and user[self._ADMIN_PERMISSION]:
                if user["username"] == _username:
                    raise HTTPException(status_code=409, detail="You cannot remove your own admin access")
                if db.count_admins() <= 1:
                    raise HTTPException(status_code=409, detail="The last admin cannot lose admin access")
            for key in self._USER_PERMISSIONS + (self._ADMIN_PERMISSION,):
                if key in changes:
                    setters[key](user["username"], bool(changes[key]))
            updated = self._find_user(db, user_id)
            return {"ok": True, **{k: bool(updated[k]) for k in self._USER_PERMISSIONS + (self._ADMIN_PERMISSION,)}}

        @router.delete("/api/cluster/users/{user_id}")
        def delete_user(user_id: int, request: Request, username: str = user_dep):
            db = self._users_db(request)
            user = self._find_user(db, user_id)
            if user["username"] == username:
                raise HTTPException(status_code=409, detail="You cannot delete your own account")
            if len(db.get_users_admin()) <= 1:
                raise HTTPException(status_code=409, detail="The last user cannot be deleted")
            if user[self._ADMIN_PERMISSION] and db.count_admins() <= 1:
                raise HTTPException(status_code=409, detail="The last admin cannot be deleted")
            db.remove_user_by_id(user_id)
            return {"ok": True}

    def _register_invite_routes(self) -> None:
        """#326 Hub Management Users (/users), Invites: the former hub management tool's invite commands (create / list /
        remove / modify) over HTTP, for admins only. The db stores only a hash of each token, so a token is returned
        once, in the answer to its creation."""
        router = self._router
        user_dep = Depends(self._get_admin_user())

        @router.get("/api/cluster/invites")
        def list_invites(request: Request, _username: str = user_dep):
            db = self._users_db(request)
            return {"invites": [self._invite_json(row) for row in db.get_invites()]}

        @router.post("/api/cluster/invites", status_code=201)
        def create_invite(payload: CreateInviteRequest, request: Request, username: str = user_dep):
            db = self._users_db(request)
            if payload.max_uses < 1:
                raise HTTPException(status_code=400, detail="Max uses must be at least 1")
            if payload.days < 0:
                raise HTTPException(status_code=400, detail="Days must not be negative")
            email = (payload.email or "").strip() or None
            before = {row["id"] for row in db.get_invites()}
            # same as the former hub management's "invite create": 0 days = never, the token is only stored as a hash
            token = db.create_invite(username, email, payload.days or None, payload.max_uses, payload.allow_nsfw,
                                     payload.allow_cameras, payload.allow_surveillance,
                                     payload.allow_surveillance_manage)
            created = [row for row in db.get_invites() if row["id"] not in before]
            if not created:
                raise HTTPException(status_code=500, detail="Failed to create the invite")
            return {**self._invite_json(created[-1]), "token": token,
                    "signup_url": self._INVITE_SIGNUP_URL.format(token=token)}

        @router.put("/api/cluster/invites/{invite_id}/permissions")
        def update_invite_permissions(invite_id: int, payload: UpdateInvitePermissionsRequest, request: Request,
                                      _username: str = user_dep):
            db = self._users_db(request)
            self._find_invite(db, invite_id)
            # same setters as the former hub management's "invite modify" (only affects signups from now on)
            setters = {
                "allow_nsfw": db.set_invite_nsfw,
                "allow_cameras": db.set_invite_cameras,
                "allow_surveillance": db.set_invite_surveillance,
                "allow_surveillance_manage": db.set_invite_surveillance_manage,
            }
            changes = payload.model_dump(exclude_none=True)
            if not changes:
                raise HTTPException(status_code=400, detail="No permission given")
            for key, setter in setters.items():
                if key in changes:
                    setter(invite_id, bool(changes[key]))
            return {"ok": True, **self._invite_json(self._find_invite(db, invite_id))}

        @router.delete("/api/cluster/invites/{invite_id}")
        def delete_invite(invite_id: int, request: Request, _username: str = user_dep):
            db = self._users_db(request)
            if not db.remove_invite(invite_id):
                raise HTTPException(status_code=404, detail="Invite not found")
            return {"ok": True}

    # llm slot -> the cluster role of the node that runs it
    _LLM_SLOT_ROLES = {"llm": "llama", "instruct_llm": "instruct_llama"}

    @classmethod
    def _llm_hosts(cls, nodes: list[dict]) -> dict[str, str]:
        """llm slot -> hostname of the node running it (the hub when no node has the role)"""
        hosts: dict[str, str] = {}
        hub = next((n for n in nodes if n.get("mode") == "hub"), None)
        for slot, role in cls._LLM_SLOT_ROLES.items():
            node = next((n for n in nodes if role in (n.get("roles") or [])), hub)
            if node is not None:
                hosts[slot] = str(node.get("hostname") or node.get("node_id") or "")
        return hosts

    def _llm_telemetry(self, request: Request, nodes: list[dict]) -> dict:
        """live LLM queue depth, and the tokens per second per model (clean name and machine) and the hourly
        calls of the last 24 hours, from the inferences usage analytics logged in the hub's ChatDB"""
        from app.utils.llm_telemetry import get_llm_telemetry
        telemetry = get_llm_telemetry()
        db = getattr(request.app.state, "db", None)
        if db is None:
            return telemetry.snapshot()
        try:
            rows = db.get_inference_usage_since(db.usage_range_start("24h"))
        except Exception:
            return telemetry.snapshot()
        return telemetry.history_snapshot(rows, self._llm_hosts(nodes))

    def _register_routes(self) -> None:
        router = self._router
        user_dep = Depends(self._get_admin_user())

        @router.post("/api/cluster/heartbeat")
        def cluster_heartbeat(payload: HeartbeatRequest, request: Request):
            token = self._extract_bearer(request)
            if not token:
                raise HTTPException(status_code=401, detail="Missing bearer token")
            manager = self._get_manager()
            client_ip = request.client.host if request.client else ""
            result = manager.record_heartbeat(payload.node_id, token, payload.model_dump(), client_ip=client_ip)
            if result is None:
                raise HTTPException(status_code=401, detail="Invalid node credentials")
            return result

        @router.get("/api/cluster/nodes")
        def list_cluster_nodes(request: Request, include_existing: bool = False, _username: str = user_dep):
            manager = self._get_manager()
            nodes = NodeReadiness(getattr(request.app.state, "infrastructure", None)).add_to(manager.list_nodes())
            pending_agent_updates = manager.get_pending_agent_update_versions()
            retrying_agent_updates = manager.get_agent_update_retrying_node_ids()
            waiting_agent_updates = manager.get_pending_agent_update_waiting_node_ids()
            for node in nodes:
                node["agent_update_pending"] = pending_agent_updates.get(node["node_id"], "")
                node["agent_update_retrying"] = node["node_id"] in retrying_agent_updates
                node["agent_update_waiting"] = node["node_id"] in waiting_agent_updates
            settings = manager.get_settings()
            selected_models = settings.get("models") or self._planner.get_default_models()
            payload = {
                "nodes": nodes,
                "settings": settings,
                "discovered_peers": manager.get_discovered_peers(),
                "valid_roles": list(StackRenderer.VALID_ROLES),
                "valid_gpu_backends": list(StackRenderer.VALID_GPU_BACKENDS),
                "features": self._planner.get_features(),
                "role_estimates": self._planner.role_estimates_for(selected_models),
                "model_choices": self._planner.get_model_choices(),
                "sdxl_config_disk_gb": self._planner.get_sdxl_config_disk_gb(),
                "models": selected_models,
                "estimates_source": self._planner.get_estimates_source(),
                "estimates_are_placeholder": self._planner.get_estimates_source() != "registry.json",
                "active_feature_assignments": self._planner.infer_active_feature_assignments(nodes),
                "active_role_assignments": self._setup_selection(manager, nodes),
                "enabled_roles": manager.get_enabled_roles(),
            }
            if include_existing:
                payload["existing_peers"] = manager.get_discovered_peers(modes=("worker",))
            return payload

        @router.post("/api/cluster/plan")
        def plan_cluster_features(payload: PlanRequest, _username: str = user_dep):
            manager = self._get_manager()
            nodes = manager.list_nodes()
            models = payload.models if payload.models is not None else manager.get_settings().get("models")
            try:
                return self._planner.plan(
                    nodes,
                    selected_features=payload.features,
                    feature_assignments=payload.feature_assignments,
                    selected_roles=payload.roles,
                    role_assignments=payload.role_assignments,
                    models=models,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        @router.get("/api/cluster/local-source/{token}")
        def download_local_source_tarball(token: str):
            archive_path = self._get_manager().get_local_source_archive(token)
            if archive_path is None:
                raise HTTPException(status_code=404, detail="Local source archive not found or expired")
            return FileResponse(
                path=str(archive_path),
                media_type="application/gzip",
                filename="rueckgrat-local.tar.gz",
            )

        @router.post("/api/cluster/plan/apply")
        def apply_cluster_plan(payload: PlanApplyRequest, request: Request, _username: str = user_dep):
            manager = self._get_manager()
            nodes = manager.list_nodes()
            try:
                if payload.role_assignments is not None:
                    node_roles = self._planner.build_node_roles_from_role_assignments(nodes, payload.role_assignments)
                else:
                    node_roles = self._planner.build_node_roles(nodes, payload.feature_assignments or {})
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            try:
                local_source = manager.prepare_local_source_deploy(
                    fallback_hub_url=str(request.base_url).rstrip("/"),
                )
            except ClusterError as exc:
                raise HTTPException(status_code=exc.get_status_code(), detail=str(exc)) from exc

            nomad_bumped: set[str] = set()
            if payload.nomad is not None:
                before_revs = {n["node_id"]: n["desired_revision"] for n in nodes}
                try:
                    manager.update_settings(advanced=ClusterRouter._nomad_advanced(payload.nomad))
                except ClusterError as exc:
                    raise HTTPException(status_code=exc.get_status_code(), detail=str(exc)) from exc
                nomad_bumped = {
                    n["node_id"] for n in manager.list_nodes()
                    if n["desired_revision"] != before_revs.get(n["node_id"])
                }

            services_changed = False
            if payload.service_settings is not None:
                before_services = manager.get_settings().get("service_settings") or {}
                try:
                    after_services = manager.update_settings(
                        service_settings=payload.service_settings, bump_affected=False
                    ).get("service_settings") or {}
                except ClusterError as exc:
                    raise HTTPException(status_code=exc.get_status_code(), detail=str(exc)) from exc
                services_changed = after_services != before_services

            before_models = dict(manager.get_settings().get("models") or {})
            changed_model_roles: set[str] = set()
            if payload.models is not None:
                after_settings = manager.update_settings(models=payload.models, bump_affected=False)
                after_models = after_settings.get("models") or {}
                for slot, affected in ClusterManager.MODEL_SLOT_ROLES.items():
                    if after_models.get(slot) != before_models.get(slot):
                        changed_model_roles.update(affected)

            updated_by_id: dict[str, dict] = {}
            topology_changed = False
            for node in nodes:
                new_roles = node_roles.get(node["node_id"], [])
                current_roles = self._renderer_order(node.get("roles") or [])
                if new_roles == current_roles:
                    continue
                topology_changed = True
                try:
                    updated_by_id[node["node_id"]] = manager.update_node_roles(node["node_id"], new_roles)
                except ClusterError as exc:
                    raise HTTPException(status_code=exc.get_status_code(), detail=str(exc)) from exc

            extra_bump_roles = set(changed_model_roles)
            if topology_changed:
                extra_bump_roles.add("hub")
            if services_changed:
                # service settings are rendered into every node's .env and the hub's infrastructure.json
                extra_bump_roles.update(StackRenderer.VALID_ROLES)
            if extra_bump_roles:
                for node in nodes:
                    nid = node["node_id"]
                    if nid in updated_by_id:
                        continue
                    effective = set(node_roles.get(nid, []))
                    if node.get("mode") == "hub":
                        effective.add("hub")
                    if effective & extra_bump_roles:
                        bumped = manager.bump_node_revision(nid)
                        if bumped is not None:
                            updated_by_id[nid] = bumped

            # Cluster Setup was applied: its ticked services become the stored selection, so unticked ones stay off
            try:
                if payload.enabled_roles is not None:
                    manager.set_enabled_roles(payload.enabled_roles)
                elif payload.role_assignments is not None:
                    manager.set_enabled_roles(list(payload.role_assignments.keys()))
                else:
                    manager.set_enabled_roles([
                        role
                        for node in manager.list_nodes()
                        for role in (node.get("roles") or [])
                    ])
            except ClusterError as exc:
                raise HTTPException(status_code=exc.get_status_code(), detail=str(exc)) from exc
            manager.clear_setup_draft()

            if local_source is not None:
                for node in manager.bump_all_nodes_for_deploy(set(updated_by_id) | nomad_bumped):
                    updated_by_id[node["node_id"]] = node
            else:
                for node in manager.deploy_undeployed_nodes(set(updated_by_id) | nomad_bumped):
                    updated_by_id[node["node_id"]] = node
            for node in manager.list_nodes():
                if node["node_id"] in nomad_bumped:
                    updated_by_id[node["node_id"]] = node

            updated_nodes = [updated_by_id[n["node_id"]] for n in nodes if n["node_id"] in updated_by_id]
            if local_source is None and updated_nodes:
                # #326 remember the source archive that was just deployed, to spot newer archives later
                self._updates().record_deployed_source()
            result = {"updated_nodes": updated_nodes, "nodes": manager.list_nodes(), "settings": manager.get_settings()}
            if local_source is not None:
                result["local_source"] = {
                    "node_id": local_source["node_id"],
                    "hostname": local_source["hostname"],
                    "path": local_source["path"],
                    "size_bytes": local_source["size_bytes"],
                }
            return result

        @router.post("/api/cluster/nodes/probe")
        def probe_cluster_node(payload: ProbeNodeRequest, _username: str = user_dep):
            manager = self._get_manager()
            try:
                return manager.probe_node(payload.agent_url)
            except ClusterError as exc:
                raise HTTPException(status_code=exc.get_status_code(), detail=str(exc)) from exc

        @router.post("/api/cluster/nodes/pair")
        def pair_cluster_node(payload: PairNodeRequest, request: Request, _username: str = user_dep):
            manager = self._get_manager()
            fallback_hub_url = str(request.base_url).rstrip("/")
            try:
                return manager.pair_node(
                    payload.agent_url,
                    payload.pairing_code,
                    hub_url=payload.hub_url or fallback_hub_url,
                )
            except ClusterError as exc:
                raise HTTPException(status_code=exc.get_status_code(), detail=str(exc)) from exc

        @router.put("/api/cluster/nodes/{node_id}/roles")
        def update_cluster_node_roles(
            node_id: str,
            payload: UpdateRolesRequest,
            _username: str = user_dep,
        ):
            manager = self._get_manager()
            try:
                return manager.update_node_roles(
                    node_id,
                    payload.roles,
                    gpu_backend=payload.gpu_backend,
                    source_url=payload.source_url,
                    source_sha256=payload.source_sha256,
                    node_settings=payload.settings,
                )
            except ClusterError as exc:
                raise HTTPException(status_code=exc.get_status_code(), detail=str(exc)) from exc

        @router.post("/api/cluster/nodes/{node_id}/cancel")
        def cancel_cluster_node_deploy(node_id: str, _username: str = user_dep):
            manager = self._get_manager()
            try:
                return manager.cancel_node_deploy(node_id)
            except ClusterError as exc:
                raise HTTPException(status_code=exc.get_status_code(), detail=str(exc)) from exc

        @router.delete("/api/cluster/nodes/{node_id}")
        def delete_cluster_node(node_id: str, _username: str = user_dep):
            manager = self._get_manager()
            if not manager.remove_node(node_id):
                raise HTTPException(status_code=404, detail="Node not found")
            return {"ok": True}

        @router.post("/api/cluster/agents/update")
        def update_cluster_agents(payload: AgentUpdateRequest | None = None, _username: str = user_dep):
            req = payload or AgentUpdateRequest()
            try:
                return self._get_manager().request_agent_update(
                    req.node_id, tag=req.tag, version=req.version, url=req.url, sha256=req.sha256
                )
            except ClusterError as exc:
                raise HTTPException(status_code=exc.get_status_code(), detail=str(exc)) from exc

        @router.get("/api/cluster/source-branches")
        def list_source_branches(_username: str = user_dep):
            """#337 branches of tanzfisch/Rueckgrat with their source tarball URLs, for the Cluster page's branch pickers"""
            return self._get_manager().list_github_branches(offline=self._simulate_offline())

        @router.get("/api/cluster/settings/export")
        def export_cluster_settings(include_secrets: bool = False, _username: str = user_dep):
            document = self._get_manager().export_settings(include_secrets=include_secrets)
            return Response(
                content=json.dumps(document, indent=2) + "\n",
                media_type="application/json",
                headers={"Content-Disposition": 'attachment; filename="rueckgrat-cluster-settings.json"'},
            )

        @router.post("/api/cluster/settings/import")
        async def import_cluster_settings(request: Request, _username: str = user_dep):
            try:
                document = await request.json()
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="Settings file is not valid JSON") from exc
            try:
                return self._get_manager().import_settings(document)
            except ClusterError as exc:
                raise HTTPException(status_code=exc.get_status_code(), detail=str(exc)) from exc

        @router.put("/api/cluster/settings")
        def update_cluster_settings(payload: UpdateSettingsRequest, request: Request, _username: str = user_dep):
            manager = self._get_manager()
            try:
                kwargs = payload.model_dump()
                if kwargs.get("service_settings") is None:
                    kwargs.pop("service_settings", None)
                setup_draft = kwargs.pop("setup_role_assignments", None)
                if setup_draft is not None:
                    manager.set_setup_draft(setup_draft)
                result = manager.update_settings(**kwargs)
                storage = getattr(request.app.state, "storage", None) or self._fallback_storage
                if storage is not None:
                    storage.invalidate_cache()
                return result
            except ClusterError as exc:
                raise HTTPException(status_code=exc.get_status_code(), detail=str(exc)) from exc

        @router.get("/api/cluster/nodes/{node_id}/compose")
        def preview_node_compose(node_id: str, _username: str = user_dep):
            manager = self._get_manager()
            try:
                return manager.render_node_compose(node_id)
            except ClusterError as exc:
                raise HTTPException(status_code=exc.get_status_code(), detail=str(exc)) from exc

        @router.get("/hub-logo.png", include_in_schema=False)
        def hub_logo():
            # the chat app's logo, recoloured to the header text colour, used as the R of Rückgrat in the top bar
            return Response(content=Path(__file__).with_name("logo.png").read_bytes(), media_type="image/png",
                            headers={"Cache-Control": "public, max-age=86400"})

        @router.get("/hub-fonts/{name}", include_in_schema=False)
        def hub_font(name: str):
            # #233 the bundled Noto Sans Devanagari / Bengali fonts (OFL 1.1, LICENSE beside them), copies of the
            # client_common fonts: the Hub image is built from rueckgrat/hub only and mounts only client_common's common/
            if name not in self.HUB_FONTS:
                raise HTTPException(status_code=404, detail="Font not found")
            return Response(
                content=Path(__file__).with_name("fonts").joinpath(name).read_bytes(),
                media_type="font/ttf",
                headers={"Cache-Control": "public, max-age=604800"},
            )

        @router.get("/hub-favicon.png", include_in_schema=False)
        def hub_favicon():
            return Response(content=Path(__file__).with_name("favicon.png").read_bytes(), media_type="image/png",
                            headers={"Cache-Control": "public, max-age=86400"})

        @router.get("/", include_in_schema=False)
        def root_redirect():
            # #330 once the cluster is installed and all in sync the Dashboard is the default page, before that Cluster
            target = "/dashboard" if self._get_manager().is_cluster_installed() else "/cluster"
            return RedirectResponse(url=target, status_code=302)

        @router.get("/dashboard", response_class=HTMLResponse)
        def dashboard_ui(request: Request):
            cluster_name = self._get_manager().get_settings().get("cluster_name", "")
            lang = WebI18n.resolve_request_language(request)
            return HTMLResponse(content=self._dashboard_page.render(cluster_name=cluster_name, lang=lang), headers=HubShell.SECURITY_HEADERS)

        @router.get("/api/dashboard")
        def dashboard_data(request: Request, _username: str = user_dep):
            manager = self._get_manager()
            nodes = NodeReadiness(getattr(request.app.state, "infrastructure", None)).add_to(manager.list_nodes())
            pending_agent_updates = manager.get_pending_agent_update_versions()
            retrying_agent_updates = manager.get_agent_update_retrying_node_ids()
            waiting_agent_updates = manager.get_pending_agent_update_waiting_node_ids()
            for node in nodes:
                node["agent_update_pending"] = pending_agent_updates.get(node["node_id"], "")
                node["agent_update_retrying"] = node["node_id"] in retrying_agent_updates
                node["agent_update_waiting"] = node["node_id"] in waiting_agent_updates
            settings = manager.get_settings()
            models = settings.get("models") or self._planner.get_default_models()
            containers = [c for n in nodes for c in (n.get("containers") or []) if isinstance(c, dict)]
            deploy = {"synced": 0, "deploying": 0, "pending": 0, "failed": 0, "canceled": 0}
            for node in nodes:
                status = node.get("deploy_status") or ("Synced" if node.get("synced") else "Pending")
                if status == "Synced":
                    deploy["synced"] += 1
                elif status == "Failed":
                    deploy["failed"] += 1
                elif status == "Pending":
                    deploy["pending"] += 1
                elif status == "Canceled":
                    deploy["canceled"] += 1
                else:
                    deploy["deploying"] += 1
            return {
                "hub": self._hub_info(request),
                "access": manager.get_hub_access_info(settings, nodes),
                "cluster": {
                    "name": settings.get("cluster_name", ""),
                    "nodes_total": len(nodes),
                    "nodes_online": sum(1 for n in nodes if n.get("online")),
                    "containers_total": len(containers),
                    "containers_running": sum(1 for c in containers if self._container_running(c)),
                    "deploy": deploy,
                },
                "nodes": nodes,
                "clients": self._online_clients(request),
                "models": models,
                "role_estimates": self._planner.role_estimates_for(models),
                "services": self._services(nodes, models),
                "stats": self._hub_stats(request),
                "nomad": self._nomad_status(request, settings.get("nomad") or {}),
                "simulate_offline": self._simulate_offline(),
                "gpu_telemetry": manager.get_gpu_telemetry(),
                "llm_telemetry": self._llm_telemetry(request, nodes),
                "storage": self._storage_snapshot(request, nodes),
                "updates": self._updates().get_cached(),
            }

        @router.post("/api/cluster/updates/check")
        def check_cluster_updates(_username: str = user_dep):
            """#326 runs the GitHub update checks now (source archive and agent releases) and returns the result"""
            return self._updates().refresh()

        @router.post("/api/cluster/updates/deploy")
        def deploy_cluster_updates(request: Request, _username: str = user_dep):
            """Bumps all paired nodes to rebuild and deploy from the configured source without changing roles or settings."""
            manager = self._get_manager()
            try:
                local_source = manager.prepare_local_source_deploy(
                    fallback_hub_url=str(request.base_url).rstrip("/"),
                )
            except ClusterError as exc:
                raise HTTPException(status_code=exc.get_status_code(), detail=str(exc)) from exc
            updated_nodes = manager.bump_all_nodes_for_deploy()
            if local_source is None and updated_nodes:
                self._updates().record_deployed_source()
            result = {"updated_nodes": updated_nodes, "nodes": manager.list_nodes()}
            if local_source is not None:
                result["local_source"] = {
                    "node_id": local_source["node_id"],
                    "hostname": local_source["hostname"],
                    "path": local_source["path"],
                    "size_bytes": local_source["size_bytes"],
                }
            return result


        @router.get("/api/cluster/logs")
        def cluster_logs(
            node_id: str = "",
            service: str = "",
            level: str = "",
            q: str = "",
            since: str = "1h",
            tail: int = ClusterLogCollector.DEFAULT_TAIL,
            include_agent: bool = True,
            _username: str = user_dep,
        ):
            try:
                return ClusterLogCollector(self._get_manager()).collect(
                    node_id=node_id,
                    service=service,
                    level=level,
                    q=q,
                    since=since,
                    tail=tail,
                    include_agent=include_agent,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        @router.get("/api/cluster/log-level")
        def get_log_level(_username: str = user_dep):
            """#326 the log level of the running hub and its nodes (the former hub management's "log-level"): the stored hub setting,
            else the default DEBUG the hub and nodes start with"""
            return self._log_level_state()

        @router.put("/api/cluster/log-level")
        def set_log_level(payload: UpdateLogLevelRequest, _username: str = user_dep):
            """#326 stores the level like the former hub management's "log-level LEVEL" (hub setting log_level, upper case). the running
            hub reads it within a few seconds and passes it on to its nodes, no restart"""
            from app.utils.hub_settings import HubSettings, SETTINGS_PATH
            from app.utils.infrastructure import LOG_LEVEL
            level = payload.level.strip().lower()
            if level not in self._LOG_LEVELS:
                raise HTTPException(status_code=400,
                                    detail="Invalid log level: " + payload.level + " (one of " + ", ".join(self._LOG_LEVELS) + ")")
            HubSettings(SETTINGS_PATH).set(LOG_LEVEL, level.upper())
            return self._log_level_state()

        @router.get("/logs", response_class=HTMLResponse)
        def logs_ui(request: Request):
            cluster_name = self._get_manager().get_settings().get("cluster_name", "")
            lang = WebI18n.resolve_request_language(request)
            return HTMLResponse(content=self._logs_page.render(cluster_name=cluster_name, lang=lang), headers=HubShell.SECURITY_HEADERS)

        @router.get("/protocols", response_class=HTMLResponse)
        def protocols_ui(request: Request):
            cluster_name = self._get_manager().get_settings().get("cluster_name", "")
            lang = WebI18n.resolve_request_language(request)
            return HTMLResponse(content=self._protocols_page.render(cluster_name=cluster_name, lang=lang), headers=HubShell.SECURITY_HEADERS)

        @router.get("/debug", response_class=HTMLResponse)
        def debug_ui(request: Request):
            cluster_name = self._get_manager().get_settings().get("cluster_name", "")
            lang = WebI18n.resolve_request_language(request)
            return HTMLResponse(content=self._debug_page.render(cluster_name=cluster_name, lang=lang), headers=HubShell.SECURITY_HEADERS)

        @router.get("/analytics", response_class=HTMLResponse)
        def analytics_ui(request: Request):
            cluster_name = self._get_manager().get_settings().get("cluster_name", "")
            lang = WebI18n.resolve_request_language(request)
            return HTMLResponse(content=self._analytics_page.render(cluster_name=cluster_name, lang=lang), headers=HubShell.SECURITY_HEADERS)

        @router.get("/cluster", response_class=HTMLResponse)
        def cluster_ui(request: Request):
            cluster_name = self._get_manager().get_settings().get("cluster_name", "")
            lang = WebI18n.resolve_request_language(request)
            return HTMLResponse(content=self._page.render(cluster_name=cluster_name, lang=lang), headers=HubShell.SECURITY_HEADERS)

    def _register_debug_routes(self) -> None:
        """#326 the Debug Tools sub-site (/debug): the former hub management's "offline simulate", "maintenance status/run" and
        "protocol list/show/tools", for admins only"""
        router = self._router
        user_dep = Depends(self._get_admin_user())

        @router.get("/api/cluster/debug/offline-simulate")
        def get_offline_simulate(_username: str = user_dep):
            return {"enabled": self._simulate_offline()}

        @router.put("/api/cluster/debug/offline-simulate")
        def set_offline_simulate(payload: UpdateOfflineSimulateRequest, _username: str = user_dep):
            """stores it like the former hub management's "offline simulate on|off", the running hub picks it up within seconds"""
            from app.utils.hub_settings import HubSettings, SETTINGS_PATH
            from app.utils.infrastructure import SIMULATE_OFFLINE
            HubSettings(SETTINGS_PATH).set(SIMULATE_OFFLINE, "1" if payload.enabled else "")
            return {"enabled": self._simulate_offline()}

        @router.get("/api/cluster/debug/maintenance")
        def get_maintenance(request: Request, _username: str = user_dep):
            from app.maintenance import sweeper
            from app.maintenance.manual_maintenance_run import ManualMaintenanceRun
            db = self._users_db(request)
            tasks = self._maintenance_tasks(request, db)
            return {
                "window": {
                    "start": f"{sweeper.QUIET_START:%H:%M}",
                    "end": f"{sweeper.QUIET_END:%H:%M}",
                    "batch": sweeper.BATCH,
                    "interval_minutes": sweeper.INTERVAL_MINUTES,
                    "small_batch": sweeper.SMALL_BATCH,
                },
                "jobs": [{"name": name, "status": status}
                         for name, status in ManualMaintenanceRun.job_status(tasks).items()],
                "users": sorted(u["username"] for u in db.get_users()),
                "run": self._manual_maintenance.state(),
            }

        @router.post("/api/cluster/debug/maintenance/run", status_code=202)
        def run_maintenance(payload: MaintenanceRunRequest, request: Request, _username: str = user_dep):
            """starts the waiting maintenance now in the background, like the former hub management's
            "maintenance run [--job NAME] [--all] [--user NAME]". 409 while a manual run is going"""
            db = self._users_db(request)
            tasks = self._maintenance_tasks(request, db)
            job = (payload.job or "").strip() or None
            names = [t.name for t in tasks]
            if job is not None and job not in names:
                raise HTTPException(status_code=400, detail=f"Unknown job {job}, known: {', '.join(names)}")
            user = (payload.user or "").strip() or None
            user_id = None
            if user is not None:
                user_id = db.get_user_id(user)
                if user_id is None:
                    raise HTTPException(status_code=404, detail="User not found")
            sweeper = self._maintenance_sweeper(request, db, tasks)
            if not self._manual_maintenance.start(sweeper, tasks, job, payload.all, user, user_id):
                raise HTTPException(status_code=409, detail="A maintenance run is already going")
            return {"started": True, "run": self._manual_maintenance.state()}

        @router.get("/api/cluster/debug/protocols")
        def list_protocols(request: Request, limit: int = 50, _username: str = user_dep):
            """the newest protocols first, like the former hub management's "protocol list --limit N" """
            if limit < 1 or limit > 500:
                raise HTTPException(status_code=400, detail="limit must be between 1 and 500")
            return {"protocols": self._users_db(request).get_protocols(limit)}

        # before /protocols/{protocol_id}, so "tools" is not taken as a protocol id
        @router.get("/api/cluster/debug/protocols/tools")
        def protocol_tools(request: Request, _username: str = user_dep):
            """per tool: calls, failures, durations and the last error, like the former hub management's "protocol tools" """
            return {"tools": self._users_db(request).protocol_tool_stats()}

        @router.get("/api/cluster/debug/protocols/{protocol_id}")
        def show_protocol(protocol_id: int, request: Request, _username: str = user_dep):
            """one protocol with its plan, lines, tool calls and outputs, like the former hub management's "protocol show ID --json" """
            protocol = self._users_db(request).get_protocol(protocol_id)
            if protocol is None:
                raise HTTPException(status_code=404, detail="Protocol not found")
            return protocol

    def _usage_analytics(self, request: Request):
        """the hub's UsageAnalytics (app.state.usage_analytics); an app without one reads the hub's ChatDB directly"""
        analytics = getattr(request.app.state, "usage_analytics", None)
        if analytics is None:
            from app.utils.usage_analytics import UsageAnalytics
            analytics = UsageAnalytics(self._users_db(request))
        return analytics

    def _register_analytics_routes(self) -> None:
        """#326 the Analytics sub-site (/analytics): usage of the hub's LLM inferences per model, per user and per
        conversation, for admins only"""
        router = self._router
        user_dep = Depends(self._get_admin_user())

        @router.get("/api/cluster/analytics")
        def usage_analytics(request: Request, range: str = "7d", _username: str = user_dep):
            """summary, model dominance, per-user usage and the heaviest conversations of a range (24h, 7d, 30d, all)"""
            from app.utils.usage_analytics import UsageAnalytics
            if range not in UsageAnalytics.get_ranges():
                raise HTTPException(status_code=400, detail="range must be one of " + ", ".join(UsageAnalytics.get_ranges()))
            return self._usage_analytics(request).get_analytics(range)

    def _register_matrix_routes(self) -> None:
        """#339 the Matrix account the hub uses (hub settings, read live) and a connection test, for the Cluster Setup
        Matrix block. the self-hosted homeserver itself is switched on with the cluster settings (matrix_enabled)"""
        router = self._router
        user_dep = Depends(self._get_admin_user())

        @router.get("/api/cluster/matrix")
        def get_matrix(_username: str = user_dep):
            from app.utils.matrix_client import MatrixSettings
            return MatrixSettings().public()

        @router.put("/api/cluster/matrix")
        def put_matrix(payload: MatrixAccountRequest, _username: str = user_dep):
            from app.utils.matrix_client import MatrixError, MatrixSettings
            settings = MatrixSettings()
            try:
                settings.save(payload.model_dump(exclude_unset=True))
            except MatrixError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return settings.public()

        @router.post("/api/cluster/matrix/test")
        def test_matrix(_username: str = user_dep):
            from app.utils.matrix_client import MatrixClient
            return MatrixClient().status()

    def _register_protonmail_routes(self) -> None:
        """#338 hub-level Proton Mail Bridge settings & Rueckgrat's own email account (hub settings, read live)"""
        router = self._router
        user_dep = Depends(self._get_admin_user())

        @router.get("/api/cluster/protonmail")
        def get_protonmail(_username: str = user_dep):
            from app.utils.email_client import HubEmailSettings
            return HubEmailSettings().public()

        @router.put("/api/cluster/protonmail")
        def put_protonmail(payload: ProtonmailAccountRequest, _username: str = user_dep):
            from app.utils.email_client import EmailError, HubEmailSettings
            settings = HubEmailSettings()
            try:
                settings.save(payload.model_dump(exclude_unset=True))
            except EmailError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return settings.public()

        @router.post("/api/cluster/protonmail/test")
        def test_protonmail(_username: str = user_dep):
            from app.utils.email_client import HubMailer
            return HubMailer().status()

    def _register_blocked_sender_routes(self) -> None:
        """#338 #339 pending non-whitelisted email/Matrix senders for admin review in Hub Management"""
        router = self._router
        user_dep = Depends(self._get_admin_user())

        @router.get("/api/cluster/blocked-senders")
        def list_blocked_senders(request: Request, _username: str = user_dep):
            db = self._users_db(request)
            return {"blocked_senders": db.list_blocked_senders()}

        @router.post("/api/cluster/blocked-senders/{entry_id}/whitelist")
        def whitelist_blocked_sender(entry_id: int, request: Request, _username: str = user_dep):
            from app.utils.email_client import EmailError, format_allowed_senders, parse_allowed_senders
            from app.utils.matrix_client import MatrixError, MatrixSettings, format_allowed_matrix_users
            db = self._users_db(request)
            entry = db.get_blocked_sender(entry_id)
            if not entry:
                raise HTTPException(status_code=404, detail="blocked sender entry not found")
            channel = entry["channel"]
            sender = entry["sender"]
            try:
                if channel == "email":
                    contact_id = entry["contact_id"]
                    if contact_id is None:
                        raise HTTPException(status_code=400, detail="blocked email entry has no contact_id")
                    row = db.get_contact_email_account(contact_id)
                    if not row:
                        raise HTTPException(status_code=404, detail="contact email account not found")
                    existing = list(parse_allowed_senders(row.get("allowed_senders") or "", strict=False))
                    merged = format_allowed_senders([*existing, sender])
                    db.set_contact_email_account(contact_id, {"allowed_senders": merged})
                elif channel == "matrix":
                    settings = MatrixSettings()
                    merged = format_allowed_matrix_users([*settings.allowed_users(), sender])
                    settings.save({"allowed_users": merged})
                else:
                    raise HTTPException(status_code=400, detail=f"unsupported channel: {channel}")
            except (EmailError, MatrixError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            db.delete_blocked_sender(entry_id)
            return {"status": "whitelisted", "id": entry_id, "channel": channel, "sender": sender}

        @router.delete("/api/cluster/blocked-senders/{entry_id}")
        def dismiss_blocked_sender(entry_id: int, request: Request, _username: str = user_dep):
            db = self._users_db(request)
            if not db.delete_blocked_sender(entry_id):
                raise HTTPException(status_code=404, detail="blocked sender entry not found")
            return {"status": "dismissed", "id": entry_id}

