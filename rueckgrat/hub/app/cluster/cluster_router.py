from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from .cluster_manager import ClusterError, ClusterManager
from .cluster_planner import ClusterPlanner
from .cluster_page import ClusterPage
from .dashboard_page import DashboardPage
from .stack_renderer import StackRenderer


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
    pairing_code: str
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
    role_assignments: dict[str, str] | None = None
    models: dict[str, str] | None = None


class PlanApplyRequest(BaseModel):
    feature_assignments: dict[str, str] | None = None
    role_assignments: dict[str, str] | None = None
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
    hub_url: str | None = None
    hub_cert_fingerprint: str | None = None
    agent_update_version: str | None = None
    agent_update_url: str | None = None
    agent_update_sha256: str | None = None
    models: dict[str, str] | None = None
    advanced: dict | None = None
    # auto-save: store the settings without deploying; Apply & Deploy pushes them later
    defer_deploy: bool = False
    service_settings: dict | None = None


class SetupAdminRequest(BaseModel):
    username: str
    password: str


class CreateUserRequest(BaseModel):
    username: str
    password: str
    nsfw_allowed: bool = False
    cameras_allowed: bool = False
    surveillance_allowed: bool = False
    surveillance_manage_allowed: bool = False


class ResetPasswordRequest(BaseModel):
    password: str


class UpdatePermissionsRequest(BaseModel):
    nsfw_allowed: bool | None = None
    cameras_allowed: bool | None = None
    surveillance_allowed: bool | None = None
    surveillance_manage_allowed: bool | None = None


class ClusterRouter:
    """FastAPI router exposing cluster heartbeat, admin API, and the Hub Management web UI (/dashboard, /cluster, /users)."""

    # the user permission columns the hub management tool sets (user create / user modify), and their ChatDB setters
    _USER_PERMISSIONS = ("nsfw_allowed", "cameras_allowed", "surveillance_allowed", "surveillance_manage_allowed")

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
        self._hash_password = hash_password
        self._on_user_created = on_user_created
        self._on_password_set = on_password_set
        self._hub_version = hub_version
        self._planner = ClusterPlanner()
        self._router = APIRouter()
        self._setup_lock = threading.Lock()   # first-run admin account: one creation at a time
        self._register_routes()
        self._register_setup_routes()
        self._register_user_routes()

    def get_router(self) -> APIRouter:
        return self._router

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
    def _with_enabled_roles(assignments: dict[str, str], enabled_roles: list[str]) -> dict[str, str]:
        """Enabled services without a node stay ticked in Cluster Setup with no node selected."""
        merged = dict(assignments)
        for role in enabled_roles:
            merged.setdefault(role, "")
        return merged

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
        stats: dict = {"available": False, "users": 0, "active_last_10min": 0, "running_agent_jobs": 0, "cameras": 0, "memory": {}}
        db = getattr(request.app.state, "db", None)
        if db is None:
            return stats
        try:
            hub_stats = db.hub_stats(active_minutes=10) or {}
            stats["users"] = int(hub_stats.get("users") or 0)
            stats["active_last_10min"] = int(hub_stats.get("active_last_10min") or 0)
            stats["running_agent_jobs"] = int(hub_stats.get("running_agent_jobs") or 0)
            stats["cameras"] = len(db.get_cameras() or [])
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

    def _services(self, nodes: list[dict], models: dict) -> list[dict]:
        """One row per enabled service: the node hosting it and the selected model(s)."""
        slot_by_role = {
            "llama": ("llama",),
            "instruct_llama": ("instruct_llama",),
            "tts": ("tts",),
            "image_gen": ("image_sfw", "image_nsfw"),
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
                # the first account gets every permission (the hub management tool's user permission columns)
                perms = {perm: True for perm in self._USER_PERMISSIONS}
                user_id = db.create_user(name, self._hash_user_password(payload.password), **perms)
            if not user_id:
                raise HTTPException(status_code=409, detail="Username already exists")
            if self._on_user_created is not None:
                self._on_user_created(user_id)     # #279 the default contact a signup gets
            if self._on_password_set is not None:
                self._on_password_set(name, payload.password)
            return {"ok": True, "user_id": user_id, "username": name}

    def _register_user_routes(self) -> None:
        """Hub Management Users (/users): the hub management tool's user commands over HTTP, for signed-in users like
        the other /api/cluster routes. Never returns password hashes."""
        router = self._router
        user_dep = Depends(self._get_current_user)

        @router.get("/api/cluster/users")
        def list_users(request: Request, username: str = user_dep):
            db = self._users_db(request)
            users = []
            for row in db.get_users_admin():
                user = {k: row[k] for k in ("id", "username", "created_at")}
                user.update({k: bool(row[k]) for k in self._USER_PERMISSIONS})
                user["is_self"] = row["username"] == username
                users.append(user)
            return {"users": users, "current_user": username}

        @router.post("/api/cluster/users", status_code=201)
        def create_user(payload: CreateUserRequest, request: Request, _username: str = user_dep):
            db = self._users_db(request)
            name = payload.username.strip()
            if not name:
                raise HTTPException(status_code=400, detail="Username must not be empty")
            if not payload.password:
                raise HTTPException(status_code=400, detail="Password must not be empty")
            if db.get_user(name) is not None:
                raise HTTPException(status_code=409, detail="Username already exists")
            # same as hub management's "user create": argon2 hash and the chosen permissions
            user_id = db.create_user(name, self._hash_user_password(payload.password), payload.nsfw_allowed,
                                     payload.cameras_allowed, payload.surveillance_allowed,
                                     payload.surveillance_manage_allowed)
            if not user_id:
                raise HTTPException(status_code=409, detail="Username already exists")
            if self._on_user_created is not None:
                self._on_user_created(user_id)     # #279 the default contact a signup gets
            if self._on_password_set is not None:
                self._on_password_set(name, payload.password)
            return {"ok": True, "user_id": user_id, "username": name}

        @router.post("/api/cluster/users/{user_id}/password")
        def reset_user_password(user_id: int, payload: ResetPasswordRequest, request: Request, _username: str = user_dep):
            db = self._users_db(request)
            if not payload.password:
                raise HTTPException(status_code=400, detail="Password must not be empty")
            user = self._find_user(db, user_id)
            if not db.update_password(user_id, self._hash_user_password(payload.password)):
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
            }
            changes = payload.model_dump(exclude_none=True)
            if not changes:
                raise HTTPException(status_code=400, detail="No permission given")
            for key in self._USER_PERMISSIONS:
                if key in changes:
                    setters[key](user["username"], bool(changes[key]))
            updated = self._find_user(db, user_id)
            return {"ok": True, **{k: bool(updated[k]) for k in self._USER_PERMISSIONS}}

        @router.delete("/api/cluster/users/{user_id}")
        def delete_user(user_id: int, request: Request, username: str = user_dep):
            db = self._users_db(request)
            user = self._find_user(db, user_id)
            if user["username"] == username:
                raise HTTPException(status_code=409, detail="You cannot delete your own account")
            if len(db.get_users_admin()) <= 1:
                raise HTTPException(status_code=409, detail="The last user cannot be deleted")
            db.remove_user_by_id(user_id)
            return {"ok": True}

    def _register_routes(self) -> None:
        router = self._router
        user_dep = Depends(self._get_current_user)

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
        def list_cluster_nodes(_username: str = user_dep):
            manager = self._get_manager()
            nodes = manager.list_nodes()
            settings = manager.get_settings()
            selected_models = settings.get("models") or self._planner.get_default_models()
            return {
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
                "active_role_assignments": ClusterRouter._with_enabled_roles(
                    self._planner.infer_active_role_assignments(nodes), manager.get_enabled_roles()
                ),
                "enabled_roles": manager.get_enabled_roles(),
            }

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

        @router.post("/api/cluster/plan/apply")
        def apply_cluster_plan(payload: PlanApplyRequest, _username: str = user_dep):
            manager = self._get_manager()
            nodes = manager.list_nodes()
            try:
                if payload.role_assignments is not None:
                    node_roles = self._planner.build_node_roles_from_role_assignments(nodes, payload.role_assignments)
                else:
                    node_roles = self._planner.build_node_roles(nodes, payload.feature_assignments or {})
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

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

            for node in manager.deploy_undeployed_nodes(set(updated_by_id) | nomad_bumped):
                updated_by_id[node["node_id"]] = node
            for node in manager.list_nodes():
                if node["node_id"] in nomad_bumped:
                    updated_by_id[node["node_id"]] = node

            updated_nodes = [updated_by_id[n["node_id"]] for n in nodes if n["node_id"] in updated_by_id]
            return {"updated_nodes": updated_nodes, "nodes": manager.list_nodes(), "settings": manager.get_settings()}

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
        def update_cluster_settings(payload: UpdateSettingsRequest, _username: str = user_dep):
            manager = self._get_manager()
            try:
                kwargs = payload.model_dump()
                if kwargs.get("service_settings") is None:
                    kwargs.pop("service_settings", None)
                return manager.update_settings(**kwargs)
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

        @router.get("/hub-favicon.png", include_in_schema=False)
        def hub_favicon():
            return Response(content=Path(__file__).with_name("favicon.png").read_bytes(), media_type="image/png",
                            headers={"Cache-Control": "public, max-age=86400"})

        @router.get("/", include_in_schema=False)
        def root_redirect():
            return RedirectResponse(url="/dashboard", status_code=302)

        @router.get("/dashboard", response_class=HTMLResponse)
        def dashboard_ui():
            cluster_name = self._get_manager().get_settings().get("cluster_name", "")
            return HTMLResponse(content=self._dashboard_page.render(cluster_name=cluster_name))

        @router.get("/api/dashboard")
        def dashboard_data(request: Request, _username: str = user_dep):
            manager = self._get_manager()
            nodes = manager.list_nodes()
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
                "models": models,
                "role_estimates": self._planner.role_estimates_for(models),
                "services": self._services(nodes, models),
                "stats": self._hub_stats(request),
                "nomad": self._nomad_status(request, settings.get("nomad") or {}),
            }

        @router.get("/cluster", response_class=HTMLResponse)
        def cluster_ui():
            cluster_name = self._get_manager().get_settings().get("cluster_name", "")
            return HTMLResponse(content=self._page.render(cluster_name=cluster_name))
