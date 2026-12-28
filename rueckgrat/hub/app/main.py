from silero_vad import load_silero_vad
import json
import random
import re
import asyncio
import os
import io
import secrets
import queue
import time
from tqdm import tqdm
from pathlib import Path
import numpy as np
import torch

from fastapi.responses import StreamingResponse, Response, FileResponse, HTMLResponse
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, WebSocketException, HTTPException, Depends, Request, Body
from pydantic import ValidationError
from fastapi.security import HTTPBearer
from fastapi.concurrency import run_in_threadpool
from starlette.websockets import WebSocketState

from pydantic import BaseModel, ConfigDict, Field
from typing import Annotated, Literal
from contextlib import asynccontextmanager
from app.utils import ChatDB, Infrastructure, ImageType, ImageStore, fence_code
from app.utils.usage_analytics import UsageAnalytics
from app.tools import ToolRegistry, SpawnAgentJobTool, TaskTool
from app.tools.notes_tool import NotesTool
from app.utils.user_notes import UserNotes, NoteError, NoteNotFound
from app.tools.map_tool import MapTiles
from app.tools.conversion_tool import RateRefresher
from app.agent_jobs import AgentJob
from app.agent_jobs.job_monitor import JobMonitor
from app.tasks import TaskQueue, MetaTask, AssistantImageTask, ContactGeneratorTask, TranslateTask, GenerateImageTask
from app.utils.generic_image_prompt_compiler import GenericImagePromptCompiler
from app.tasks.transcript_tasks import TranscriptSummaryTask, TranscriptEnhanceTask, enhanceable
from app.tasks.turns import Turns
from app.utils.tts_stream import TtsStreams
from app.utils.sandbox_volume import SandboxVolume
from app.utils.contact_model import Contact
from app.utils.default_contact import DefaultContact
from app.utils.profile_image_refresh import ProfileImageRefresh
from app.utils.voices import Voices
from app.utils.sandbox_container import SandboxReaper
from app.utils.file_share import FileShare
from app.utils.sandbox_dav import SandboxDav
from app.utils.sandbox_smb import SandboxSmb
from app.companion import CompanionScheduler
from app.companion.outreach import Outreach
from app.companion.user_tasks import UserTasks, TaskError, TaskNotFound
from app.utils.clock import user_timezone_name, valid_timezone
from app.utils.user_location import UserLocation
from app.utils.document_render import Diagram, DiagramFailed
from app.utils.camera_broker import CameraBroker
from app.cluster import ClusterManager, ClusterRouter
from app.cluster.online_clients import OnlineClients
from app.cluster.hub_manager_access import HubManagerAccess
from app.cluster.hub_shell import HubShell
from app.cluster.users_page import UsersPage
from app.utils.login_rate_limiter import LoginRateLimiter
from app.maintenance import MaintenanceSweeper, maintenance_tasks
from collections import Counter
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, InvalidHashError
from jose import jwt
from datetime import datetime, timedelta, timezone

from app.common import get_logger, logger_context, Utils, API_VERSION, ChatRequest, GetMessagesRequest, MessageQueue, GetModelURLResponse, HubTTSRequest
from app.common.transcript_command import TranscriptCommand
logger = get_logger()
# the release of this hub: the hub's compose file mounts the project's changelog.md next to app/ (/hub/changelog.md)
HUB_VERSION = Utils.release_version(Path(__file__).resolve().parents[1])

DB_PATH = "/hub/db/chat.db"

@asynccontextmanager
async def lifespan(app: FastAPI):
    MessageQueue.set_require_user(True)

    logger.info("connecting infrastructure")
    app.state.infrastructure = Infrastructure()
    await app.state.infrastructure.connect_nodes()

    logger.info("loading db")
    
    app.state.db = ChatDB(DB_PATH)
    app.state.cluster = ClusterManager(app.state.db)
    SandboxVolume.configure(
        app.state.db,
        app.state.infrastructure,
        headroom_provider=app.state.cluster.get_sandbox_node_headroom,
    )
    # #326 usage analytics: logs every finished LLM inference (LlmTelemetry listener) with the cluster's GPU utilization
    app.state.usage_analytics = UsageAnalytics(app.state.db, app.state.cluster.get_gpu_utilization_pct,
                                               app.state.cluster.get_host_resource_usage)
    app.state.usage_analytics.start()
    stale_jobs = app.state.db.fail_stale_jobs()     # their threads died with the last hub, before any new job can start
    if stale_jobs:
        logger.info(f"{stale_jobs} interrupted job(s) set to failed")
    interrupted = app.state.db.interrupt_protocols()    # #215 the jobs and passes that ran when the last hub stopped
    if interrupted:
        logger.info(f"{interrupted} protocol(s) of interrupted jobs or passes")
    old_protocols = app.state.db.prune_protocols()     # #174 job protocols older than PROTOCOL_RETENTION_HOURS
    if old_protocols:
        logger.info(f"{old_protocols} old job protocol(s) deleted")
    app.state.image_store = ImageStore(app.state.db, app.state.infrastructure)
    app.state.task_queue = TaskQueue(max_parallel = 10)
    app.state.profile_image_refresh = ProfileImageRefresh(app.state.db, app.state.infrastructure, app.state.task_queue)
    app.state.turns = Turns(app.state.db)

    app.state.map_tiles = MapTiles(app.state.infrastructure)
    app.state.cameras = CameraBroker(app.state.db, app.state.infrastructure, app.state.image_store)     # #273
    app.state.cameras.start()   # #273 the detection's events from the camera relay node
    app.state.map_tiles.clear_offline()     # drawn by the last hub, maybe with other fonts or style

    logger.info("loading tool registry")
    app.state.tool_registry = ToolRegistry(
        infrastructure=app.state.infrastructure,
        db=app.state.db,
        task_queue=app.state.task_queue
    )

    # agent jobs (spawned jobs and companions) write into conversations: not while a reply is made, pushed only to an open /ws,
    # the message is in the db anyway
    app.state.connections = Counter()   # user_id -> open /ws connections
    app.state.online_clients = OnlineClients()   # the open /ws connections of the apps, for the Dashboard
    AgentJob.set_turns(app.state.turns)
    AgentJob.connections = app.state.connections
    SpawnAgentJobTool.tool_registry = app.state.tool_registry    # the job's workers use the tools like a chat reply
    # #215 the Backroom: the running jobs and passes and their protocols, live to the user's open /ws
    JobMonitor().configure(app.state.db, AgentJob.user_connected)
    Outreach().configure(app.state.db, app.state.tool_registry)

    # proactive companions: a CompanionJob per due row of their calendars
    app.state.companion = CompanionScheduler(app.state.db, app.state.infrastructure, app.state.tool_registry)
    app.state.companion.start()
    app.state.cameras.set_wake(app.state.companion.wake)     # #273 a camera event for the companions
    # #170 the user's tasks: the task tool and the /tasks routes, the scheduler fires them
    app.state.tasks = UserTasks(app.state.db, wake=app.state.companion.wake)
    TaskTool.tasks = app.state.tasks
    # #289 the user's notes, lists and bookmarks: the notes tool and the /notes routes
    app.state.notes = UserNotes(app.state.db)
    NotesTool.notes = app.state.notes

    # #193 #225 the contacts' files as a network drive (HUB_FILE_SHARE)
    if file_share is not None:
        if isinstance(file_share, SandboxDav):
            file_share.set_rate_limiter(login_rate_limiter)
        file_share.configure(app.state.db, verified_user_id)
        file_share.start()
        logger.info(f"the contacts' files are shared over {FileShare.kind()}")

    # #300 storage measurement (cached for Dashboard) and retention pruning across all hub data kinds
    from app.utils.storage_retention import StorageManager
    app.state.storage = StorageManager(app.state.db, image_store=app.state.image_store)

    # nightly maintenance in each user's quiet hours (HUB_MAINTENANCE_START/END), waits while a reply is being made
    app.state.maintenance = MaintenanceSweeper(
        app.state.db,
        app.state.task_queue,
        maintenance_tasks(app.state.db, app.state.infrastructure, storage_manager=app.state.storage),
        is_busy=lambda: app.state.turns.any_busy() or not app.state.task_queue.queue.empty(),
    )
    app.state.maintenance.start()

    # the contacts' sandbox containers: stopped when idle, those of an older sandbox image removed (made again on use).
    # When sandbox nodes are configured in Infrastructure, each sandbox node runs its own SandboxReaper.
    app.state.sandboxes = None if app.state.infrastructure.sandbox_nodes() else SandboxReaper()
    if app.state.sandboxes is not None:
        app.state.sandboxes.start()

    # the exchange rates for conversions without the internet: right away when none are saved (first start), then daily
    app.state.rates = RateRefresher(app.state.infrastructure)
    app.state.rates.start()

    logger.info("loading vad")
    app.state.vad = load_silero_vad(onnx=True)
    torch.set_num_threads(1)

    logger.info("\n"
    "          ╭───────────────────────────╮\n"
    "          │     🚀   Rückgrat   🚀    │\n"
    "          │                           │\n"
    "          │      Hub  initialized     │\n"
    "          ╰───────────────────────────╯")

    yield

    app.state.companion.stop()
    app.state.cameras.stop()
    app.state.maintenance.stop()
    if app.state.sandboxes is not None:
        app.state.sandboxes.stop()
    if file_share is not None:
        file_share.stop()
    app.state.rates.stop()
    JobMonitor().stop()
    app.state.task_queue.stop()

    logger.info("hub shut down")


# the interactive api docs (/docs, /redoc, /openapi.json) list every endpoint to anyone who can reach the hub,
# also through the cloudflare tunnel. off unless HUB_DOCS=true (e.g. for local development)
_docs = os.environ.get("HUB_DOCS", "").lower() in ("1", "true", "yes")
app = FastAPI(lifespan=lifespan, **({} if _docs else {"docs_url": None, "redoc_url": None, "openapi_url": None}))
security = HTTPBearer(auto_error=False)
# #193 #225 the contacts' files as a network drive, the hub's users log in with their passwords: HUB_FILE_SHARE webdav (the
# hub serves it) or smb (the smb service, the hub keeps its users and shares), off otherwise
file_share = {"webdav": SandboxDav, "smb": SandboxSmb}.get(FileShare.kind(), lambda: None)()
if file_share is not None:
    file_share.mount(app)

########### user handling
# #331 HTTP security headers middleware for Hub Management (and safe baseline headers elsewhere)
@app.middleware("http")
async def _security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    if HubManagerAccess.is_hub_manager_path(request.url.path, request.headers.get("accept", "")):
        for header, value in HubShell.SECURITY_HEADERS.items():
            response.headers.setdefault(header, value)
    else:
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


def _load_or_create_secret_key(db_path: str = DB_PATH) -> str:
    """#331 Returns the JWT signing key from HUB_SECRET_KEY, or loads/creates a 32-byte random secret
    persisted alongside the Hub DB (.secret_key with 0600 permissions). Never uses a hardcoded default."""
    env_key = os.environ.get("HUB_SECRET_KEY", "").strip()
    if env_key and env_key != "change_this_later":
        return env_key

    key_file = Path(db_path).parent / ".secret_key"
    try:
        if key_file.is_file():
            stored = key_file.read_text(encoding="utf-8").strip()
            if stored and stored != "change_this_later":
                return stored
    except OSError:
        pass

    generated = secrets.token_hex(32)
    try:
        key_file.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(key_file), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, (generated + "\n").encode("utf-8"))
        finally:
            os.close(fd)
        os.chmod(key_file, 0o600)
        logger.info("generated and persisted a new HUB_SECRET_KEY in %s", key_file)
    except OSError as exc:
        logger.warning("could not persist generated HUB_SECRET_KEY to %s (%s); using ephemeral random key", key_file, exc)
    return generated


SECRET_KEY = _load_or_create_secret_key(DB_PATH)
login_rate_limiter = LoginRateLimiter()
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60
SESSION_WATCH_SECONDS = 2       # how often an open websocket checks that its user's access has not changed
# the app keeps the refresh token (stay logged in after a restart), POST /refresh swaps it for a new pair.
# a random token, the db keeps its sha256 (refresh_tokens): every refresh rotates it (30 days from the last
# use), POST /logout and a password change revoke it, a rotated token used again revokes all of the user's
REFRESH_TOKEN_EXPIRE_DAYS = 30

ph = PasswordHasher()
# #331 Precomputed dummy hash verified when a submitted username does not exist to prevent timing enumeration
_DUMMY_PASSWORD_HASH = ph.hash("rueckgrat-dummy-timing-password")

def token_payload(token: str) -> dict:
    """the claims of a valid access token. 401 when it is bad, expired, or from before the user's access changed
    (its "ver" is not the user's session_version: ChatDB._set_user_access), so the app logs in again"""
    try:
        payload = jwt.decode(
            token,
            SECRET_KEY,
            algorithms=[ALGORITHM]
        )
        if payload.get("type") == "refresh":
            raise ValueError("a refresh token is no access token")
        if payload.get("ver", 0) != app.state.db.session_version(payload["sub"]):   # tokens from before the column have none: 0
            raise ValueError("the user's access changed")
        return payload

    except Exception:        
        raise HTTPException(status_code=401, detail="Invalid token")

def decode_token(token: str):
    return token_payload(token)["sub"]

def hash_password(password: str) -> str:
    return ph.hash(password)

def verify_password(password: str, hashed: str) -> bool:
    if not hashed:
        return False
    try:
        ph.verify(hashed, password)
        return True
    except VerifyMismatchError:
        return False
    except InvalidHashError:
        return False

def password_accepted(user: dict, password: str) -> bool:
    """whether password logs the user in. a user an admin made without a password (users.no_password) logs in with an
    empty password only, any other password is refused. every other user needs their password: an empty one never
    logs them in, even if their stored password were empty"""
    if user["no_password"]:
        verify_password(password or "", _DUMMY_PASSWORD_HASH)     # same time as a wrong password
        return not password
    if not password:
        verify_password(password, _DUMMY_PASSWORD_HASH)
        return False
    return verify_password(password, user["password"])

def verified_user_id(username: str, password: str) -> int | None:
    """the id of the user when the password is theirs, else None (WebDAV's login)"""
    user = app.state.db.get_user(username or "")
    if not user:
        verify_password(password or "", _DUMMY_PASSWORD_HASH)
        return None
    return user["id"] if password_accepted(user, password or "") else None

def password_given(username: str, password: str):
    """the user signed up, logged in or set a new password with this one: the file share takes it (SMB's login)"""
    if file_share is not None:
        user = app.state.db.get_user(username)
        if user:
            file_share.remember(user, password)

def create_access_token(username: str, session_version: int = 0):
    expire = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    payload = {
        "sub": username,
        "ver": session_version,
        "exp": expire
    }
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)

def create_refresh_token() -> str:
    """opaque, 256 random bits. the caller stores its hash"""
    return secrets.token_urlsafe(32)

def get_current_user(credentials=Depends(security)):
    # a missing or expired token is a 401, not a request for nobody's (empty) data
    if credentials is None:
        raise HTTPException(status_code=401)
    return decode_token(credentials.credentials)

async def get_current_user_ws(websocket: WebSocket):
    auth_header = websocket.headers.get("authorization")
    
    if not auth_header:
        await websocket.close(code=4001, reason="Missing token")
        raise Exception("No auth")  # or return None if you prefer
    
    try:
        scheme, token = auth_header.split()
        if scheme.lower() != "bearer":
            raise ValueError
        payload = token_payload(token)
    except Exception:
        await websocket.close(code=4001, reason="Invalid token")
        raise
    websocket.state.session_watch = asyncio.create_task(close_when_access_changes(websocket, payload["sub"], payload.get("ver", 0)))
    return payload["sub"]

async def close_when_access_changes(websocket: WebSocket, username: str, version: int):
    """the user's access changed (Hub Management: their session version went up) or the user is gone: the open websocket is
    closed, so the app reconnects, is refused and goes back to the login. ends with the websocket"""
    while websocket.application_state != WebSocketState.DISCONNECTED:
        await asyncio.sleep(SESSION_WATCH_SECONDS)
        if websocket.application_state == WebSocketState.CONNECTED and await run_in_threadpool(app.state.db.session_version, username) != version:
            logger.info(f"closing the websocket of {username}: their access changed")
            try:
                await websocket.close(code=4001, reason="Access changed")
            except RuntimeError:
                pass    # closed by the handler meanwhile

def get_camera_user(username: str = Depends(get_current_user)):
    """#273 the logged in user, who may use the cameras (cameras_allowed or surveillance_allowed): 403 for the others. the
    permission is read from the db on every request, a change in Hub Management counts at once"""
    if not app.state.db.user_cameras_allowed(app.state.db.get_user_id(username)):
        raise HTTPException(status_code=403, detail="no access to the cameras")
    return username

def get_surveillance_user(username: str = Depends(get_current_user)):
    """#273 the logged in user, who may use the surveillance tool (surveillance_allowed, COD-95 surveillance_manage_allowed
    includes it): 403 for the others"""
    if not app.state.db.user_surveillance_allowed(app.state.db.get_user_id(username)):
        raise HTTPException(status_code=403, detail="no access to the surveillance tool")
    return username

def get_surveillance_manager(username: str = Depends(get_current_user)):
    """COD-95 the logged in user, who may change the surveillance (surveillance_manage_allowed): 403 for the others, users
    who may only look at it too"""
    if not app.state.db.user_surveillance_manage_allowed(app.state.db.get_user_id(username)):
        raise HTTPException(status_code=403, detail="no permission to change the surveillance")
    return username

async def get_camera_user_ws(username: str = Depends(get_current_user_ws)):
    """#273 get_camera_user for a websocket: closed with 1008 (policy violation) for the others"""
    if not app.state.db.user_cameras_allowed(app.state.db.get_user_id(username)):
        raise WebSocketException(code=1008, reason="no access to the cameras")
    return username

users_page = UsersPage()

app.include_router(ClusterRouter(
    lambda: app.state.cluster, get_current_user, hub_version=HUB_VERSION,
    hash_password=hash_password,                                   # the Users sub-site hashes like signup
    on_user_created=lambda user_id: add_default_contact(user_id),   # #279 defined below, called per request
    on_password_set=lambda username, password: password_given(username, password),   # the file share (SMB) takes it
).get_router())

@app.get("/users")
def get_users(request: Request):
    # a browser opening the Hub Management Users sub-site (Accept: text/html) gets the page, which asks for the sign-in
    # itself and loads the users from /api/cluster/users. The apps' user list below stays as it is for every other client.
    if "text/html" in request.headers.get("accept", "").lower():
        from app.cluster.hub_manager_access import HubManagerAccess
        HubManagerAccess(app.state.cluster).enforce(request)   # #326 LAN-only unless allowed from the internet
        from app.cluster.web_i18n import WebI18n
        return HTMLResponse(
            content=users_page.render(
                cluster_name=app.state.cluster.get_settings().get("cluster_name", ""),
                lang=WebI18n.resolve_request_language(request),
            ),
            headers=HubShell.SECURITY_HEADERS,
        )
    # invite mode: the hub is public, never hand out who has an account.
    # Clients log in with a typed name instead (chat login_page)
    if SIGNUP_MODE == "invite":
        raise HTTPException(status_code=403, detail="user list disabled in invite mode")
    users = app.state.db.get_users()
    return {"users": users}

@app.get("/users/me")
def get_user_data(username: str = Depends(get_current_user)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        user_data = app.state.db.get_user_data(user_id) or {}
        user_data["profile_image_key"] = app.state.db.get_user_profile_image_key(user_id)
        return {"user_data": user_data}

class UpdateUserDataRequest(BaseModel):
    user_id: int
    user_data: dict

@app.patch("/users/me")
def update_contact(request: UpdateUserDataRequest, username: str = Depends(get_current_user)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if user_id != request.user_id:
            return {"status": "wrong user"}

        if app.state.db.update_user_data(
            user_id = request.user_id,
            user_data = request.user_data
        ):
            return {"status": "ok"}
        else:
            return {"status": "failed"}

# "open": anyone can create an account (default, fine for local use)
# "invite": signup needs a valid invite token, use this when the hub is reachable from the internet
SIGNUP_MODE = os.environ.get("SIGNUP_MODE", "open").lower()
if SIGNUP_MODE not in ("open", "invite"):
    raise RuntimeError(f"invalid SIGNUP_MODE {SIGNUP_MODE}, expected open or invite")

INVITE_ERRORS = {
    "unknown": "this invite code is not valid",
    "expired": "this invite has expired",
    "exhausted": "this invite has already been used",
    "email mismatch": "this invite belongs to a different email address",
}

class UserCreate(BaseModel):
    user_name: str
    user_passwd: str
    invite_token: str | None = None
    email: str | None = None

def add_default_contact(user_id: int):
    """the default character for a new user, queued on the hub's task queue (see DefaultContact)"""
    DefaultContact(app.state.db, app.state.infrastructure, app.state.task_queue).add_to(user_id)

@app.post("/users")
def create_user(user: UserCreate):
    if SIGNUP_MODE == "open":
        user_id = app.state.db.create_user(user.user_name, hash_password(user.user_passwd))
        if user_id:
            with logger_context(user_id):
                add_default_contact(user_id)
                password_given(user.user_name, user.user_passwd)
        return {"user_id": user_id}

    if not user.invite_token:
        raise HTTPException(status_code=403, detail="invite required")

    user_id, reason = app.state.db.create_user_with_invite(
        user.user_name, hash_password(user.user_passwd), user.invite_token, user.email
    )
    if reason == "username exists":
        raise HTTPException(status_code=409, detail="username already exists")
    if reason:
        logger.warning(f"signup rejected for {user.user_name}: invite {reason}")
        raise HTTPException(status_code=403, detail=INVITE_ERRORS.get(reason, "invite not accepted"))

    add_default_contact(user_id)
    password_given(user.user_name, user.user_passwd)
    return {"user_id": user_id}

@app.get("/signup-mode")
def get_signup_mode():
    return {"mode": SIGNUP_MODE}

class LoginRequest(BaseModel):
    user_name: str
    user_passwd: str
    timezone: str = ""      # the device's IANA timezone, used while the user has not chosen one (remember_device_timezone)

def remember_device_timezone(user_id: int, timezone: str):
    """the timezone the app's device is in (/login, /refresh): the user's time while they have not chosen one in the settings"""
    if valid_timezone(timezone):
        app.state.db.set_device_timezone(user_id, timezone)

@app.post("/login")
def login(data: LoginRequest, request: Request):
    client_ip = HubManagerAccess.client_ip(request)
    retry_after = login_rate_limiter.check(client_ip, data.user_name)
    if retry_after > 0:
        raise HTTPException(
            status_code=429,
            detail="Too many login attempts. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    user = app.state.db.get_user(data.user_name)

    if not user:
        verify_password(data.user_passwd or "", _DUMMY_PASSWORD_HASH)
        login_rate_limiter.record_failure(client_ip, data.user_name)
        raise HTTPException(status_code=401)

    if not password_accepted(user, data.user_passwd or ""):
        login_rate_limiter.record_failure(client_ip, data.user_name)
        raise HTTPException(status_code=401)

    login_rate_limiter.record_success(client_ip, data.user_name)
    remember_device_timezone(user["id"], data.timezone)
    password_given(user["username"], data.user_passwd or "")
    return session_response(user)

def session_response(user: dict, refresh_token: str | None = None) -> dict:
    """a new access token plus a refresh token: the given one (already stored by a rotation) or a new stored one"""
    if refresh_token is None:
        refresh_token = create_refresh_token()
        app.state.db.add_refresh_token(user["id"], refresh_token, REFRESH_TOKEN_EXPIRE_DAYS)
    return {
        "access_token": create_access_token(user["username"], user["session_version"]),
        "refresh_token": refresh_token,
        "user_id": user["id"],
        "user_name": user["username"],
        "nsfw_allowed": bool(user["nsfw_allowed"]),
        "cameras_allowed": bool(user["cameras_allowed"] or user["surveillance_allowed"] or user["surveillance_manage_allowed"]),      # #273 surveillance includes the cameras
        "surveillance_allowed": bool(user["surveillance_allowed"] or user["surveillance_manage_allowed"]),      # COD-95 managing includes looking
        "surveillance_manage_allowed": bool(user["surveillance_manage_allowed"])
    }

class RefreshRequest(BaseModel):
    refresh_token: str
    timezone: str = ""      # see LoginRequest

@app.post("/refresh")
def refresh(data: RefreshRequest):
    """a new access and refresh token for a valid refresh token (the old one is used up), 401 if it is unknown,
    expired, already used or its user is gone. old jwt refresh tokens (before #146) are unknown: log in once"""
    new_token = create_refresh_token()
    user_id, reason = app.state.db.rotate_refresh_token(data.refresh_token, new_token, REFRESH_TOKEN_EXPIRE_DAYS)
    with logger_context(user_id):
        user = app.state.db.get_user_by_id(user_id) if user_id is not None else None
        if not user:
            if reason == "reused":
                logger.warning("a refresh token was used twice, all sessions of its user are revoked")
            else:
                logger.debug(f"refresh refused: {reason}")
            raise HTTPException(status_code=401, detail="Invalid token")
        remember_device_timezone(user_id, data.timezone)
        return session_response(user, new_token)

class LogoutRequest(BaseModel):
    refresh_token: str = ""

@app.post("/logout")
def logout(data: LogoutRequest, username: str = Depends(get_current_user)):
    """revokes the session (refresh token) of this device. the access token runs out by itself (minutes)"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if user_id is None:
            raise HTTPException(status_code=401)
        if data.refresh_token:
            app.state.db.delete_refresh_token(user_id, data.refresh_token)
        return {"status": "ok"}

class ChangePasswordRequest(BaseModel):
    current_passwd: str
    new_passwd: str

@app.post("/users/me/password")
def change_password(request: ChangePasswordRequest, username: str = Depends(get_current_user)):
    # signup has no password rules, so the new password is only hashed the same way.
    # every stay-logged-in session and active access token of the user is revoked (update_password bumps
    # session_version); this device gets a fresh token pair with the new session_version
    user = app.state.db.get_user(username) if username else None
    if not user:
        raise HTTPException(status_code=401)
    if not password_accepted(user, request.current_passwd or ""):
        raise HTTPException(status_code=403, detail="current password is wrong")
    if not app.state.db.update_password(user["id"], hash_password(request.new_passwd)):
        raise HTTPException(status_code=500, detail="failed to change password")
    app.state.db.delete_refresh_tokens(user["id"])
    password_given(user["username"], request.new_passwd)
    user = app.state.db.get_user_by_id(user["id"]) or user
    return {"status": "ok", **session_response(user)}

# the email is optional and only informational, so just a format check: no verification, not unique
EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")

class TimezoneRequest(BaseModel):
    timezone: str

@app.get("/users/me/timezone")
def get_timezone(username: str = Depends(get_current_user)):
    """the user's timezone and where it comes from: "setting" (they chose it), "device" (their app's), "default" """
    timezone, source = user_timezone_name(app.state.db, app.state.db.get_user_id(username))
    return {"timezone": timezone, "source": source}

@app.put("/users/me/timezone")
def set_timezone(request: TimezoneRequest, username: str = Depends(get_current_user)):
    """IANA name, e.g. Pacific/Auckland. the companion plans and keeps quiet hours in it"""
    if not valid_timezone(request.timezone):
        raise HTTPException(status_code=400, detail="unknown timezone")
    app.state.db.set_user_timezone(app.state.db.get_user_id(username), request.timezone)
    return {"status": "ok"}

@app.delete("/users/me/timezone")
def clear_timezone(username: str = Depends(get_current_user)):
    """drops the chosen timezone: the user's time follows their device again (user_timezone_name)"""
    app.state.db.set_user_timezone(app.state.db.get_user_id(username), None)
    return {"status": "ok"}

class LocationRequest(BaseModel):
    location: str

class DeviceLocationRequest(BaseModel):
    latitude: float
    longitude: float

@app.get("/users/me/location")
def get_location(username: str = Depends(get_current_user)):
    """#265 the user's websearch location and where it comes from: "setting" (manual), "device" (phone GPS), or "" """
    user_id = app.state.db.get_user_id(username)
    location, source = UserLocation.resolve(app.state.db, user_id)
    device_location = app.state.db.get_device_location(user_id) or ""
    return {"location": location, "source": source, "device_location": device_location}

@app.put("/users/me/location")
def set_location(request: LocationRequest, username: str = Depends(get_current_user)):
    """#265 manual websearch location override (blank clears the override so phone location counts again)"""
    cleaned = UserLocation.normalize(request.location)
    if cleaned and len(cleaned) > UserLocation.MAX_LENGTH:
        raise HTTPException(status_code=400, detail=f"location is too long (max {UserLocation.MAX_LENGTH} characters)")
    user_id = app.state.db.get_user_id(username)
    app.state.db.set_user_location(user_id, cleaned)
    location, source = UserLocation.resolve(app.state.db, user_id)
    return {"status": "ok", "location": location, "source": source}

@app.delete("/users/me/location")
def clear_location(username: str = Depends(get_current_user)):
    """#265 clears the manual websearch location override so the phone's location counts again"""
    user_id = app.state.db.get_user_id(username)
    app.state.db.set_user_location(user_id, None)
    location, source = UserLocation.resolve(app.state.db, user_id)
    return {"status": "ok", "location": location, "source": source}

@app.put("/users/me/device_location")
def set_device_location(request: DeviceLocationRequest, username: str = Depends(get_current_user)):
    """#265 updates the user's phone GPS location by reverse-geocoding coordinates to a locality name"""
    if not UserLocation.valid_coordinates(request.latitude, request.longitude):
        raise HTTPException(status_code=400, detail="invalid coordinates")
    user_id = app.state.db.get_user_id(username)
    online = app.state.infrastructure is None or app.state.infrastructure.available("internet")
    resolved = UserLocation.reverse_geocode(request.latitude, request.longitude) if online else None
    if not resolved:
        return {"status": "unavailable", "location": app.state.db.get_device_location(user_id) or ""}
    app.state.db.set_device_location(user_id, resolved)
    return {"status": "ok", "location": resolved}

@app.delete("/users/me/device_location")
def clear_device_location(username: str = Depends(get_current_user)):
    """#265 clears the stored phone GPS location"""
    app.state.db.set_device_location(app.state.db.get_user_id(username), None)
    return {"status": "ok"}

class TtsVoiceRequest(BaseModel):
    voice_id: str

@app.get("/users/me/tts_voice")
def get_tts_voice(username: str = Depends(get_current_user)):
    """the voice the text_to_speech tool speaks with: one of the user's voice uuids, "" the contact's voice"""
    return {"voice_id": app.state.db.get_user_tts_voice(app.state.db.get_user_id(username)) or ""}

@app.put("/users/me/tts_voice")
def set_tts_voice(request: TtsVoiceRequest, username: str = Depends(get_current_user)):
    """one of the user's voice uuids (POST /voices, POST /voices/predefined/<id>), "" the contact's voice again"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        voice = own_voice(user_id, request.voice_id.strip())
        if request.voice_id.strip() and not voice:
            raise HTTPException(status_code=400, detail="unknown voice")
        app.state.db.set_user_tts_voice(user_id, voice or None)
        return {"status": "ok", "voice_id": voice}

class EmailRequest(BaseModel):
    email: str

@app.get("/users/me/email")
def get_email(username: str = Depends(get_current_user)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if user_id is None:
            raise HTTPException(status_code=401)
        return {"email": app.state.db.get_email(user_id)}

@app.put("/users/me/email")
def set_email(request: EmailRequest, username: str = Depends(get_current_user)):
    # empty means no email, anything else is stored as typed
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if user_id is None:
            raise HTTPException(status_code=401)
        if request.email and not EMAIL_PATTERN.fullmatch(request.email):
            raise HTTPException(status_code=400, detail="not a valid email address")
        if not app.state.db.set_email(user_id, request.email):
            raise HTTPException(status_code=500, detail="failed to save email")
        return {"status": "ok"}

class GitHubTokenRequest(BaseModel):
    token: str

@app.get("/users/me/github_token")
def get_github_token_status(username: str = Depends(get_current_user)):
    """#335 whether the user has an agent GitHub token stored on the Hub (never returns the token itself)"""
    user_id = app.state.db.get_user_id(username)
    if user_id is None:
        raise HTTPException(status_code=401)
    return {"has_github_token": app.state.db.has_user_github_token(user_id)}

@app.put("/users/me/github_token")
def set_github_token(request: GitHubTokenRequest, username: str = Depends(get_current_user)):
    """#335 stores the user's dedicated agent GitHub token server-side on the Hub"""
    user_id = app.state.db.get_user_id(username)
    if user_id is None:
        raise HTTPException(status_code=401)
    cleaned = (request.token or "").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="github token must not be empty")
    if len(cleaned) > 512 or any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise HTTPException(status_code=400, detail="invalid github token format")
    app.state.db.set_user_github_token(user_id, cleaned)
    return {"status": "ok", "has_github_token": True}

@app.delete("/users/me/github_token")
def clear_github_token(username: str = Depends(get_current_user)):
    """#335 removes the user's stored agent GitHub token from the Hub"""
    user_id = app.state.db.get_user_id(username)
    if user_id is None:
        raise HTTPException(status_code=401)
    app.state.db.set_user_github_token(user_id, None)
    return {"status": "ok", "has_github_token": False}

########### system handling
@app.get("/health")
def health():
    """the app's heartbeat (every 10 s): the status and the capabilities, so the app shows only what works now. api and
    version are what the chat checks it fits this hub (Hub.compatibility)"""
    status = app.state.infrastructure.get_status()
    capabilities = app.state.infrastructure.capabilities()
    missing = [f"{node.url} {node.error}" for node in status.nodes if not node.ok]
    if missing:
        logger.warning(f"health degraded: {', '.join(missing)}")
        return {"status": "degraded", "message": f"{len(missing)} node(s) not reachable, see the hub log", "capabilities": capabilities,
                "expected": app.state.infrastructure.expected(), "api": API_VERSION, "version": HUB_VERSION}

    return {"status": "ok", "capabilities": capabilities, "expected": app.state.infrastructure.expected(),
            "api": API_VERSION, "version": HUB_VERSION}

@app.get("/capabilities")
def get_capabilities():
    """what can be used now: {"llm", "instruct_llm", "tts", "stt", "image", "decision", "embedding", "internet", "library", "offline_map": bool,
    "expected": [names], "internet_mode": "probed" or "simulated offline" (hub setting, the internet counts as not there)}.
    expected: what the system is set up for (configured, the internet always), not available there means missing. no login, like /signup-mode"""
    return {**app.state.infrastructure.capabilities(), "expected": app.state.infrastructure.expected(),
            "internet_mode": app.state.infrastructure.internet_mode()}

def profile_image_refresh() -> ProfileImageRefresh:
    """the hub's ProfileImageRefresh (made at startup, or here for an app started without its lifespan)"""
    refresh = getattr(app.state, "profile_image_refresh", None)
    if refresh is None:
        refresh = app.state.profile_image_refresh = ProfileImageRefresh(
            app.state.db, app.state.infrastructure, app.state.task_queue)
    return refresh

########### contact handling
@app.get("/contacts")
def get_contacts(username: str = Depends(get_current_user)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        contacts = app.state.db.get_contacts(user_id)

        for contact in contacts:
            images = app.state.db.get_contact_images(contact["id"])
            contact["images"] = images

        # contacts still on the fallback profile picture get one in the background if image generation is online now
        profile_image_refresh().refresh_missing(user_id, [contact["id"] for contact in contacts])

        return {"contacts": contacts}

@app.get("/contact/{contact_id}")
def get_contact(contact_id: int, username: str = Depends(get_current_user)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.db.owns_contact(user_id, contact_id):
            raise HTTPException(status_code=404, detail="contact not found")
        contact = app.state.db.get_contact_by_id(contact_id)
        images = app.state.db.get_contact_images(contact_id)
        contact["images"] = images

        profile_image_refresh().refresh_missing(user_id, [contact_id])

        return {"contact": contact}

@app.post("/contacts")
def create_contact(username: str = Depends(get_current_user)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        contact_name = f"new_contact_{random.randint(0,100000)}"
        contact_id = app.state.db.create_contact(user_id, contact_name)
        return {"contact_id": contact_id}

class UpdateContactRequest(BaseModel):
    contact_data: Contact

@app.patch("/contacts/{contact_id}")
def update_contact(contact_id: int, request: UpdateContactRequest, username: str = Depends(get_current_user)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.db.owns_contact(user_id, contact_id):
            raise HTTPException(status_code=404, detail="contact not found")
        request.contact_data.resolve_voice(lambda voice_id: resolve_voice_id(user_id, voice_id))

        job = AssistantImageTask(
            user_id = user_id,
            contact_id = contact_id,
            db = app.state.db, 
            infrastructure = app.state.infrastructure, 
            image_type = ImageType.UpperBody,
            store_image_as = "profile",
            width = 1024,
            height = 1024,
        )        
        image_before = profile_image_hash(job)
        app.state.db.update_contact(user_id, contact_id, request.contact_data)

        # an unchanged look keeps the current profile image, e.g. one the user uploaded or picked from the gallery
        if image_before is None or profile_image_hash(job) != image_before or not app.state.db.get_current_profile_image_key(contact_id):
            app.state.task_queue.add(job)

        return {"status": "ok"}

def profile_image_hash(job: AssistantImageTask) -> str | None:
    """hash (= file name) of the profile image the contact's data asks for, None if the data can't make one yet"""
    try:
        return Utils.hash_image_request(job.build_request())
    except Exception:
        return None

########### contact and user images: upload or pick from the gallery

def store_uploaded_image(data: bytes) -> str:
    """raw png, jpeg or webp bytes as /hub/images/<sha256>.<ext>. raises HTTPException on bad input.
    the same bytes again reuse that file. an upload has no stored generation, so ImageStore.ensure
    never generates it again: a lost upload is gone"""
    try:
        return app.state.image_store.store_uploaded_image(data)
    except ValueError as e:
        detail = str(e)
        raise HTTPException(status_code=413 if detail == "image too large" else 400, detail=detail)

def set_contact_image(contact_id: int, file_key: str) -> dict:
    """the image becomes the contact's current profile image (the newest 'profile' row), older ones stay"""
    if app.state.db.add_contact_image(contact_id, file_key, "profile") == -1:
        raise HTTPException(status_code=500, detail="failed to set the contact image")
    return {"status": "ok", "file_key": file_key}

def set_user_image(user_id: int, file_key: str | None) -> dict:
    """the image becomes the user's current profile image, or None clears it.
    a previous key that nothing else uses is released (file and generation go)"""
    previous = app.state.db.set_user_profile_image_key(user_id, file_key)
    if previous and previous != file_key:
        app.state.image_store.release([previous])
    return {"status": "ok", "file_key": file_key} if file_key else {"status": "ok"}

@app.post("/contacts/{contact_id}/image")
async def upload_contact_image(contact_id: int, request: Request, username: str = Depends(get_current_user)):
    """
    raw image bytes in the body (png, jpeg or webp), no multipart, like POST /voices.
    stored as /hub/images/<sha256 of the bytes>.<ext>, the same bytes again reuse that file.
    an upload has no stored generation, so ImageStore.ensure never generates it again: a lost upload is gone
    """
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.db.owns_contact(user_id, contact_id):
            raise HTTPException(status_code=404, detail="contact not found")
        return set_contact_image(contact_id, store_uploaded_image(await request.body()))

@app.put("/contacts/{contact_id}/image/{file_key}")
def pick_contact_image(contact_id: int, file_key: str, username: str = Depends(get_current_user)):
    """an image from the user's gallery becomes the contact's image. the file and its stored generation
    (if it has one, then it can still be generated again) are shared, only a new contact_images row points to it"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.db.owns_contact(user_id, contact_id):
            raise HTTPException(status_code=404, detail="contact not found")
        if not app.state.db.user_has_image(user_id, file_key) or not app.state.image_store.ensure(file_key):
            raise HTTPException(status_code=404, detail="image not found")
        return set_contact_image(contact_id, file_key)

@app.post("/users/me/image")
async def upload_user_image(request: Request, username: str = Depends(get_current_user)):
    """raw image bytes in the body (png, jpeg or webp), no multipart, like POST /contacts/{id}/image.
    stored as /hub/images/<sha256>.<ext> and becomes the user's current profile image"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return set_user_image(user_id, store_uploaded_image(await request.body()))

@app.put("/users/me/image/{file_key}")
def pick_user_image(file_key: str, username: str = Depends(get_current_user)):
    """an image from the user's gallery becomes their profile image. the file is shared, only the key changes"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.db.user_has_image(user_id, file_key) or not app.state.image_store.ensure(file_key):
            raise HTTPException(status_code=404, detail="image not found")
        return set_user_image(user_id, file_key)

@app.delete("/users/me/image")
def delete_user_image(username: str = Depends(get_current_user)):
    """clears the user's profile image. the file stays if the gallery or a contact still uses it"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return set_user_image(user_id, None)

class CompanionRequest(BaseModel):
    enabled: bool

@app.put("/contacts/{contact_id}/companion")
def set_companion(contact_id: int, request: CompanionRequest, username: str = Depends(get_current_user)):
    """a companion has a life of its own and may write first (app/companion). off drops its calendar"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.db.set_contact_companion(user_id, contact_id, request.enabled):
            raise HTTPException(status_code=404, detail="contact not found")
        if not request.enabled:
            Outreach().drop_contact(contact_id)
        app.state.companion.wake()
        return {"status": "ok"}

########### #170 the user's tasks (app/companion/user_tasks.py), the same checks and limits as the task tool
class CreateTaskRequest(BaseModel):
    contact_id: int
    task: str
    when: str = ""      # the user's local time: "07:30", "tomorrow 07:30", "2026-11-18 07:30", "in 20 minutes"
    repeat: str = ""    # once, hourly, daily, weekdays, weekly, every N minutes / hours
    alarm: bool = False

class EditTaskRequest(BaseModel):
    task: str | None = None
    when: str | None = None
    repeat: str | None = None
    alarm: bool | None = None

def _task_call(call):
    """runs a UserTasks call: TaskError -> 400 with its reason, TaskNotFound -> 404"""
    try:
        return call()
    except TaskNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except TaskError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/tasks")
def get_tasks(username: str = Depends(get_current_user)):
    """the user's open tasks over all contacts, next first, and the limits"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return {"tasks": app.state.tasks.list(user_id), "limits": app.state.tasks.limits()}

@app.post("/tasks")
def create_task(request: CreateTaskRequest, username: str = Depends(get_current_user)):
    """a new task, in the contact's latest conversation. a contact that is no companion is switched to one
    ("companion_switched_on" in the task), tasks only run for companions"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return {"task": _task_call(lambda: app.state.tasks.create(user_id, request.contact_id, request.task, request.when,
                                                                  request.repeat, request.alarm))}

@app.patch("/tasks/{task_id}")
def edit_task(task_id: int, request: EditTaskRequest, username: str = Depends(get_current_user)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return {"task": _task_call(lambda: app.state.tasks.edit(user_id, task_id, request.task, request.when, request.repeat, request.alarm))}

@app.delete("/tasks/{task_id}")
def delete_task(task_id: int, username: str = Depends(get_current_user)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        _task_call(lambda: app.state.tasks.cancel(user_id, task_id))
        return {"status": "ok"}


########### #289 the user's notes, lists and bookmarks (app/utils/user_notes.py), the same checks as the notes tool
class CreateNoteRequest(BaseModel):
    contact_id: int
    kind: str = "note"      # note, list or bookmark
    title: str = ""
    content: str = ""
    items: list[str] = []   # a list's items
    tags: str = ""

class EditNoteRequest(BaseModel):
    title: str | None = None
    content: str | None = None
    tags: str | None = None
    append: str | None = None

class NoteItemRequest(BaseModel):
    text: str | None = None
    items: list[str] | None = None
    checked: bool | None = None

def _note_call(call):
    """runs a UserNotes call: NoteError -> 400 with its reason, NoteNotFound -> 404"""
    try:
        return call()
    except NoteNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except NoteError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/notes")
def get_notes(contact_id: int | None = None, kind: str | None = None, q: str | None = None,
             username: str = Depends(get_current_user)):
    """the user's notes, lists and bookmarks over all contacts, newest change first, filtered by contact, kind or search"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return {"notes": _note_call(lambda: app.state.notes.list(user_id, contact_id, kind or None, q))}

@app.post("/notes")
def create_note(request: CreateNoteRequest, username: str = Depends(get_current_user)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return {"note": _note_call(lambda: app.state.notes.create(user_id, request.contact_id, request.kind, request.title,
                                                                 request.content, request.items, request.tags))}

@app.patch("/notes/{note_id}")
def edit_note(note_id: int, request: EditNoteRequest, username: str = Depends(get_current_user)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return {"note": _note_call(lambda: app.state.notes.edit(user_id, note_id, request.title, request.content,
                                                               request.tags, request.append))}

@app.delete("/notes/{note_id}")
def delete_note(note_id: int, username: str = Depends(get_current_user)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        _note_call(lambda: app.state.notes.delete(user_id, note_id))
        return {"status": "ok"}

@app.post("/notes/{note_id}/items")
def add_note_items(note_id: int, request: NoteItemRequest, username: str = Depends(get_current_user)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        items = request.items if request.items is not None else request.text
        return {"note": _note_call(lambda: app.state.notes.add_items(user_id, note_id, items))}

@app.patch("/notes/{note_id}/items/{item_id}")
def edit_note_item(note_id: int, item_id: int, request: NoteItemRequest, username: str = Depends(get_current_user)):
    """changes an item's text and/or ticks or unticks it"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return {"note": _note_call(lambda: app.state.notes.edit_item(user_id, note_id, item_id, request.text, request.checked))}

@app.delete("/notes/{note_id}/items/{item_id}")
def delete_note_item(note_id: int, item_id: int, username: str = Depends(get_current_user)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return {"note": _note_call(lambda: app.state.notes.remove_item(user_id, note_id, item_id=item_id))}

@app.delete("/contacts/{contact_id}")
def delete_contact(contact_id: int, username: str = Depends(get_current_user)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.db.owns_contact(user_id, contact_id):
            raise HTTPException(status_code=404, detail="contact not found")
        image_keys = app.state.db.get_contact_image_keys(contact_id)
        if app.state.db.delete_contact(contact_id):
            released_images = app.state.image_store.release(image_keys, drop_conversation_images=False)
            SandboxVolume(user_id, contact_id).remove()
            return {"status": "ok", "released_images": released_images}
        else:
            return {"status": "failed to delete contact"}

@app.get("/file_share")
def get_file_share(request: Request, username: str = Depends(get_current_user)):
    """how the logged in user mounts their contacts' files on a computer (FileShare.connect, the app's network settings), None
    without a file share. the host the app reached the hub with goes into the addresses"""
    user = app.state.db.get_user(username)
    if not user:
        raise HTTPException(status_code=401)
    with logger_context(user["id"]):
        if file_share is None:
            return {"file_share": None}
        return {"file_share": file_share.connect(user, app.state.db.get_contacts(user["id"]), request.headers.get("host", ""))}

@app.get("/contacts/{contact_id}/memories")
def get_contact_memories(contact_id: int, username: str = Depends(get_current_user)):
    """what the contact remembered of the logged in user (remember tool), texts only"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.db.owns_contact(user_id, contact_id):
            raise HTTPException(status_code=404, detail="contact not found")
        return {"memories": app.state.db.get_contact_memories(user_id, contact_id)}

@app.delete("/contacts/{contact_id}/memories/{memory_id}")
def delete_contact_memory(contact_id: int, memory_id: int, username: str = Depends(get_current_user)):
    """removes one memory (and its vector) the contact has of the logged in user"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.db.delete_contact_memory(user_id, contact_id, memory_id):
            raise HTTPException(status_code=404, detail="memory not found")
        return {"status": "ok"}

########### conversations handling
@app.get("/contacts/{contact_id}/conversations")
def get_conversations(contact_id: int, username: str = Depends(get_current_user)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.db.owns_contact(user_id, contact_id):
            raise HTTPException(status_code=404, detail="contact not found")
        conversations = app.state.db.get_conversations(user_id, contact_id)
        return {"conversations": conversations}

@app.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: int, username: str = Depends(get_current_user)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.db.owns_conversation(user_id, conversation_id):
            raise HTTPException(status_code=404, detail="conversation not found")
        conversation = app.state.db.get_conversation(conversation_id)
        return {"conversation": conversation}

class CreateConversationRequest(BaseModel):
    contact_id: int

@app.post("/conversations")
def create_conversation(request: CreateConversationRequest, username: str = Depends(get_current_user)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.db.owns_contact(user_id, request.contact_id):
            raise HTTPException(status_code=404, detail="contact not found")
        conversation_id = app.state.db.create_conversation(user_id, request.contact_id)
        return {"conversation_id": conversation_id}

@app.delete("/conversations/{conversation_id}")
def delete_conversation(conversation_id: int, username: str = Depends(get_current_user)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.db.owns_conversation(user_id, conversation_id):
            raise HTTPException(status_code=404, detail="conversation not found")
        image_keys = app.state.db.get_conversation_image_keys(conversation_id)
        if app.state.db.delete_conversation(conversation_id):
            released_images = app.state.image_store.release(image_keys)
            from app.utils.text_files import remove_conversation_files
            remove_conversation_files(user_id, conversation_id)
            return {"status": "ok", "released_images": released_images}
        else:
            return {"status": "failed to delete conversation"}

@app.get("/conversations/{conversation_id}/messages")
def get_messages(
    conversation_id: int,
    max_messages: int | None = None,
    request: GetMessagesRequest | None = Body(default=None),
    username: str = Depends(get_current_user),
):
    user_id = app.state.db.get_user_id(username)
    limit = max_messages if max_messages is not None else (request.max_messages if request is not None else 100)
    with logger_context(user_id):
        if not app.state.db.owns_conversation(user_id, conversation_id):
            raise HTTPException(status_code=404, detail="conversation not found")
        messages = app.state.db.get_messages_by_conversation(conversation_id, limit) or []
        attachments = app.state.db.get_attachments_for_messages([message["id"] for message in messages])
        from app.utils.text_files import payloads_for_messages
        text_files = payloads_for_messages(app.state.db, [message["id"] for message in messages])
        for message in messages:
            message["attachments"] = attachments.get(message["id"], [])
            if message["id"] in text_files:
                message["text_files"] = text_files[message["id"]]
        return {"messages": messages}

@app.get("/messages/{message_id}/attachments")
def get_messages(message_id: int, username: str = Depends(get_current_user)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.db.owns_message(user_id, message_id):
            raise HTTPException(status_code=404, detail="message not found")
        attachments = app.state.db.get_attachments_for_message(message_id)
        return {"attachments": attachments}

########### text to speech
@app.post("/tts")
def text_to_speech(request: HubTTSRequest, username: str = Depends(get_current_user)):
    wav = app.state.infrastructure.tts(request.text, own_voice(app.state.db.get_user_id(username), request.voice))
    if wav is None:
        raise HTTPException(status_code=503, detail="text to speech not available")
    return Response(content=wav, media_type="audio/wav")

@app.websocket("/ws/tts")
async def tts_endpoint(websocket: WebSocket, username: str = Depends(get_current_user_ws)):
    """speech of a reply in 1 s pieces. client: {"speak": {reply_id, text, voice, message_id, language, stream}} starts a reply,
    with stream true it is still being written and {"text": {reply_id, text, final}} hands over its whole text so far,
    {"resume": {reply_id, last_seq}} continues one after a reconnect, {"ack": seq} confirms a piece
    (only then the hub forgets it), {"stop": reply_id} drops it. hub: {"reply_id", "piece"}, or {"gone": reply_id}"""
    await websocket.accept()
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):        
        reply, sent = None, -1  # sent: the last seq sent on this connection
        inbox = asyncio.Queue()

        async def read():
            try:
                while (msg := await websocket.receive())["type"] != "websocket.disconnect":
                    inbox.put_nowait(msg)
            finally:
                inbox.put_nowait({"type": "websocket.disconnect"})

        reader = asyncio.create_task(read())
        try:
            while True:
                try:
                    msg = await asyncio.wait_for(inbox.get(), 0.02)
                except asyncio.TimeoutError:
                    msg = None
                if msg and msg["type"] == "websocket.disconnect":
                    break  # the reply stays queued for a resume
                data = json.loads(msg["text"]) if msg and msg.get("text") else {}
                if "speak" in data:
                    speak = data["speak"]
                    reply, sent = TtsStreams.start(app.state.infrastructure, user_id, speak["reply_id"], speak.get("text", ""),
                                                own_voice(user_id, speak.get("voice", "")), speak.get("message_id"), speak.get("language", ""),
                                                final=not speak.get("stream")), -1
                elif "text" in data:
                    streaming = TtsStreams.get(user_id, data["text"]["reply_id"])
                    if streaming:
                        streaming.set_text(data["text"].get("text", ""), bool(data["text"].get("final")))
                elif "resume" in data:
                    reply_id, sent = data["resume"]["reply_id"], data["resume"]["last_seq"]
                    reply = TtsStreams.get(user_id, reply_id)
                    if reply is None:
                        await websocket.send_json({"gone": reply_id})
                    elif reply.ack(sent):
                        TtsStreams.stop(user_id, reply_id)
                        reply = None
                elif "ack" in data and reply and reply.ack(data["ack"]):
                    TtsStreams.stop(user_id, reply.reply_id)  # the client has the whole reply
                    reply = None
                elif "stop" in data:
                    TtsStreams.stop(user_id, data["stop"])
                    reply = None

                if reply and reply.dropped.is_set():
                    await websocket.send_json({"gone": reply.reply_id})
                    reply = None
                for piece in reply.after(sent) if reply else []:
                    await websocket.send_json({"reply_id": reply.reply_id, "piece": piece})
                    sent = piece["seq"]
        except WebSocketDisconnect:
            pass
        finally:
            reader.cancel()

########### voice handling
MAX_VOICE_UPLOAD_BYTES = 20 * 1024 * 1024

def store_voice(user_id: int, data: bytes, predefined_id: str = "") -> str:
    return Voices(app.state.db).store(user_id, data, predefined_id)

def load_predefined_voices() -> list:
    return Voices(app.state.db).load_predefined()

@app.post("/voices")
async def upload_voice(request: Request, username: str = Depends(get_current_user)):
    """
    raw wav bytes in the request body (content-type audio/wav), no multipart.
    saves the file as /hub/voices/<uuid>.wav and returns the uuid. the voice is not linked to a contact yet
    """
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        data = await request.body()
        if not data:
            raise HTTPException(status_code=400, detail="empty upload")
        if len(data) > MAX_VOICE_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="voice file too large")

        voice_id = store_voice(user_id, data)
        return {"status": "ok", "voice_id": voice_id}

def find_stored_predefined_voice(user_id: int, entry: dict) -> str:
    """uuid of the user's stored copy of a predefined voice, "" if not stored yet. uploads never match"""
    return app.state.db.find_predefined_voice(user_id, entry["id"]) or ""

def resolve_voice_id(user_id: int, value: str) -> str:
    return Voices(app.state.db).resolve(user_id, value)

def own_voice(user_id: int, voice: str) -> str:
    """voice ("" the default) if it is one of the user's voices, else "": no one speaks with another user's voice"""
    if not voice:
        return ""
    own = app.state.db.find_user_voice(user_id, voice)
    if not own:
        logger.warning(f"user {user_id} asked for a voice not theirs: {voice}, using the default")
    return own or ""

@app.get("/voices/predefined")
def get_predefined_voices(username: str = Depends(get_current_user)):
    # only what the client needs to show a selection, the id is the key.
    # voice_id lets the client map a contact's stored voice back to the predefined entry it came from
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        voices = [
            {
                "id": v["id"], "name": v["name"], "description": v.get("description", ""), "gender": v.get("gender", ""), "language": v.get("language", ""),
                "voice_id": find_stored_predefined_voice(user_id, v),
            }
            for v in load_predefined_voices()
        ]
        return {"voices": voices}

def read_predefined_voice(predefined_id: str) -> bytes:
    return Voices(app.state.db).read_predefined(predefined_id)

@app.get("/voices/predefined/{predefined_id}")
def get_predefined_voice_sample(predefined_id: str, username: str = Depends(get_current_user)):
    # the sample wav itself, so the client can play it before choosing the voice
    return Response(content=read_predefined_voice(predefined_id), media_type="audio/wav")

@app.post("/voices/predefined/{predefined_id}")
def use_predefined_voice(predefined_id: str, username: str = Depends(get_current_user)):
    """
    copies a predefined voice into the user's voices, so it works like an uploaded one.
    returns the uuid of the stored voice, the same predefined voice always maps to the same uuid per user
    """
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        data = read_predefined_voice(predefined_id)
        voice_id = store_voice(user_id, data, predefined_id)
        return {"status": "ok", "voice_id": voice_id}

@app.delete("/voices/{voice_id}")
def delete_voice(voice_id: str, username: str = Depends(get_current_user)):
    # only the owner can remove a voice, an unknown or foreign id looks the same to the client
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.db.remove_voice(voice_id, user_id):
            raise HTTPException(status_code=404, detail="voice not found")
        app.state.infrastructure.drop_voice(voice_id)
        return {"status": "ok", "voice_id": voice_id}

########### image generation info
@app.get("/images/{file_key}/generation")
def get_image_generation(file_key: str, username: str = Depends(get_current_user)):
    """everything that went into one image (prompts, seed, model, size, steps, cfg)"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.db.user_has_image(user_id, file_key):
            raise HTTPException(status_code=404, detail="no generation info for this image")
        generation = app.state.db.get_image_generation(file_key)
        if generation is None:
            raise HTTPException(status_code=404, detail="no generation info for this image")
        return {"file_key": file_key, "generation": generation}

########### image generation tool
@app.get("/generated-images")
def get_generated_images(username: str = Depends(get_current_user)):
    """the latest prompts of the image tool (pending, done or failed, file_name only when done), oldest first.
    only their own, the user comes from the token"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return {"images": app.state.db.get_generated_images(user_id)}

########### transcribe app (#198)
# the app records through /ws/audio with the transcript's id in audio.start: the hub stores every final text there
# (start / end in seconds of the recording), the bookmarks come through here. continuing a transcript records on
# after its end: the app's offset starts there
class CreateTranscriptRequest(BaseModel):
    language: str = ""      # whisper language code, "" = detected per utterance

class TranscriptBookmarkRequest(BaseModel):
    at: float               # seconds of the recording
    label: str = ""

class TranscriptBookmarkLabelRequest(BaseModel):
    label: str

class TranscriptSegmentRequest(BaseModel):
    text: str | None        # the user's text for the segment, None: back to the recognised one

class TranscriptHeadingRequest(BaseModel):
    at: float               # seconds of the recording, between the segments it goes between
    text: str

class TranscriptPart(BaseModel):
    start: float
    end: float
    text: str
    kind: str = ""          # "" or "heading"

class TranscriptSplitRequest(BaseModel):
    parts: list[TranscriptPart]     # in order: [before], heading, [after]

class TranscriptSummaryRequest(BaseModel):
    text: str               # the transcript as the app shows it (Transcript.plain_text), headings as "## ..." lines

class TranscriptEnhanceRequest(BaseModel):
    title: str = ""         # the copy's name: the app's title of the original plus " (enhanced)"

class EnhanceImagePromptRequest(BaseModel):
    prompt: str
    negative_prompt: str = ""    # the wand of the negative field, when it has text: the negative prompt to improve

TRANSCRIPT_TITLE_MAX = 200

SEGMENT_TEXT_MAX = 20000

BOOKMARK_LABEL_MAX = 200

def owned_transcript(user_id: int, transcript_id: int):
    if not app.state.db.owns_transcript(user_id, transcript_id):
        raise HTTPException(status_code=404, detail="transcript not found")

@app.post("/transcripts")
def create_transcript(request: CreateTranscriptRequest, username: str = Depends(get_current_user)):
    """a new, empty recording: {"transcript_id"}"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        transcript_id = app.state.db.create_transcript(user_id, request.language)
        if not transcript_id:
            raise HTTPException(status_code=500, detail="transcript could not be created")
        return {"transcript_id": transcript_id}

RECORDING_TRANSCRIPTS = Counter()  # transcript id -> the /ws/audio connections recording into it now
EMPTY_TRANSCRIPT_SECONDS = 3600     # an empty transcript (a recording that got no text) older than this is dropped

def recording_transcript(transcript_id: int, change: int):
    """counts a /ws/audio connection recording into transcript_id (+1) or done with it (-1), RECORDING_TRANSCRIPTS"""
    if transcript_id:
        RECORDING_TRANSCRIPTS[transcript_id] += change
        if RECORDING_TRANSCRIPTS[transcript_id] <= 0:
            del RECORDING_TRANSCRIPTS[transcript_id]

@app.get("/transcripts")
def get_transcripts(username: str = Depends(get_current_user)):
    """the user's transcripts, newest first, without their text (see ChatDB.get_transcripts). the empty ones left by
    older apps (a recording without text, the app deletes those itself now) go first, not the ones being recorded"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        app.state.db.delete_empty_transcripts(user_id, EMPTY_TRANSCRIPT_SECONDS, keep=list(RECORDING_TRANSCRIPTS))
        return {"transcripts": app.state.db.get_transcripts(user_id)}

@app.get("/transcripts/{transcript_id}")
def get_transcript(transcript_id: int, username: str = Depends(get_current_user)):
    """one transcript with its segments and bookmarks"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        owned_transcript(user_id, transcript_id)
        transcript = app.state.db.get_transcript(transcript_id)
        if transcript is None:
            raise HTTPException(status_code=500, detail="transcript could not be read")
        return {"transcript": transcript}

@app.delete("/transcripts/{transcript_id}")
def delete_transcript(transcript_id: int, username: str = Depends(get_current_user)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.db.delete_transcript(user_id, transcript_id):
            raise HTTPException(status_code=404, detail="transcript not found")
        return {"status": "ok"}

@app.post("/transcripts/{transcript_id}/bookmarks")
def add_transcript_bookmark(transcript_id: int, request: TranscriptBookmarkRequest, username: str = Depends(get_current_user)):
    """{"bookmark_id"}"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        owned_transcript(user_id, transcript_id)
        bookmark_id = app.state.db.add_transcript_bookmark(transcript_id, max(0.0, request.at), request.label.strip()[:BOOKMARK_LABEL_MAX])
        if not bookmark_id:
            raise HTTPException(status_code=500, detail="bookmark could not be saved")
        return {"bookmark_id": bookmark_id}

@app.post("/transcripts/{transcript_id}/headings")
def add_transcript_heading(transcript_id: int, request: TranscriptHeadingRequest, username: str = Depends(get_current_user)):
    """the user added a heading after the recording: {"segment_id"}, edited (emptied) like any segment"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        owned_transcript(user_id, transcript_id)
        text = request.text.strip()[:SEGMENT_TEXT_MAX]
        segment_id = app.state.db.add_transcript_heading(transcript_id, request.at, text) if text else 0
        if not segment_id:
            raise HTTPException(status_code=500, detail="heading could not be saved")
        return {"segment_id": segment_id}

@app.post("/transcripts/{transcript_id}/summary")
def summarize_transcript(transcript_id: int, request: TranscriptSummaryRequest, username: str = Depends(get_current_user)):
    """a summary in a few sentences, made by the llm while the app waits: {"summary"}. not stored"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        owned_transcript(user_id, transcript_id)
        if not request.text.strip():
            raise HTTPException(status_code=400, detail="nothing to summarize")
        job = TranscriptSummaryTask(app.state.infrastructure, request.text.strip())
        app.state.task_queue.run(job)
        if not job.summary:
            raise HTTPException(status_code=502, detail="the summary could not be made")
        return {"summary": job.summary}

@app.post("/transcripts/{transcript_id}/enhance")
def enhance_transcript(transcript_id: int, request: TranscriptEnhanceRequest, username: str = Depends(get_current_user)):
    """a new transcript, a copy with what was said cleaned up by the llm (filler words out, grammar fixed) segment by
    segment, so its headings and bookmarks stay where they were. the original stays as it is.
    {"transcript_id", "enhanced": segments changed, "segments": segments sent}. takes a while: the app waits"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        owned_transcript(user_id, transcript_id)
        transcript = app.state.db.get_transcript(transcript_id)
        if transcript is None:
            raise HTTPException(status_code=500, detail="transcript could not be read")
        said = [(s["id"], text) for s in transcript["segments"] if (text := enhanceable(s))]
        if not said:
            raise HTTPException(status_code=400, detail="nothing to enhance")
        job = TranscriptEnhanceTask(app.state.infrastructure, [text for _, text in said])
        app.state.task_queue.run(job)
        texts = {segment_id: text for (segment_id, _), text in zip(said, job.texts) if text}
        if not texts:
            raise HTTPException(status_code=502, detail="the transcript could not be enhanced")
        copy_id = app.state.db.copy_transcript(user_id, transcript, request.title.strip()[:TRANSCRIPT_TITLE_MAX], texts)
        if not copy_id:
            raise HTTPException(status_code=500, detail="the enhanced copy could not be saved")
        return {"transcript_id": copy_id, "enhanced": len(texts), "segments": len(said)}

@app.post("/enhance-image-prompt")
def enhance_image_prompt(request: EnhanceImagePromptRequest, username: str = Depends(get_current_user)):
    """#267 enhance an image prompt with the llm (quality, lighting, english) so the user can review it before generating.
    the prompt is not changed automatically when generating: only this call, triggered by the app's button, does it.
    {"positive_prompt", "negative_prompt"} or 502 when the llm could not do it"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        prompt = request.prompt.strip()
        if not prompt:
            raise HTTPException(status_code=400, detail="prompt is empty")
        seed = random.randint(0, 2**31 - 1)
        prompts = GenericImagePromptCompiler(prompt, app.state.infrastructure, 0.7, seed, request.negative_prompt.strip()).build()
        if not prompts or not prompts[0]:
            raise HTTPException(status_code=502, detail="the prompt could not be enhanced")
        positive_prompt, negative_prompt = prompts
        return {"positive_prompt": positive_prompt, "negative_prompt": negative_prompt}

@app.post("/transcripts/{transcript_id}/segments/{segment_id}/split")
def split_transcript_segment(transcript_id: int, segment_id: int, request: TranscriptSplitRequest,
                             username: str = Depends(get_current_user)):
    """a marked text made a heading: the segment becomes its parts at once (see ChatDB.split_transcript_segment),
    {"segment_ids"} in order, the first is the segment's own"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        owned_transcript(user_id, transcript_id)
        parts = [{"start": p.start, "end": max(p.end, p.start),
                  "text": p.text.strip()[:SEGMENT_TEXT_MAX], "kind": p.kind} for p in request.parts]
        if not 1 <= len(parts) <= 3 or any(not p["text"] or p["kind"] not in ("", TranscriptCommand.HEADING) for p in parts):
            raise HTTPException(status_code=400, detail="parts must be 1 to 3 with text, kind '' or 'heading'")
        ids = app.state.db.split_transcript_segment(transcript_id, segment_id, parts)
        if not ids:
            raise HTTPException(status_code=404, detail="segment not found or a part outside it")
        return {"segment_ids": ids}

@app.patch("/transcripts/{transcript_id}/segments/{segment_id}")
def edit_transcript_segment(transcript_id: int, segment_id: int, request: TranscriptSegmentRequest,
                            username: str = Depends(get_current_user)):
    """the user edited the text of a segment after the recording"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        owned_transcript(user_id, transcript_id)
        text = None if request.text is None else request.text.strip()[:SEGMENT_TEXT_MAX]
        if not app.state.db.edit_transcript_segment(transcript_id, segment_id, text):
            raise HTTPException(status_code=404, detail="segment not found")
        return {"status": "ok"}

@app.patch("/transcripts/{transcript_id}/bookmarks/{bookmark_id}")
def rename_transcript_bookmark(transcript_id: int, bookmark_id: int, request: TranscriptBookmarkLabelRequest,
                               username: str = Depends(get_current_user)):
    """a new label for the bookmark"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        owned_transcript(user_id, transcript_id)
        if not app.state.db.rename_transcript_bookmark(transcript_id, bookmark_id, request.label.strip()[:BOOKMARK_LABEL_MAX]):
            raise HTTPException(status_code=404, detail="bookmark not found")
        return {"status": "ok"}

@app.delete("/transcripts/{transcript_id}/bookmarks/{bookmark_id}")
def delete_transcript_bookmark(transcript_id: int, bookmark_id: int, username: str = Depends(get_current_user)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        owned_transcript(user_id, transcript_id)
        if not app.state.db.delete_transcript_bookmark(transcript_id, bookmark_id):
            raise HTTPException(status_code=404, detail="bookmark not found")
        return {"status": "ok"}

########### gallery
GALLERY_MAX_LIMIT = 200

CAMERA_LABEL_MAX = 100
CAMERA_LOGIN_MAX = 200

class UpdateCameraRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str | None = Field(default=None, max_length=CAMERA_LABEL_MAX)
    username: str | None = Field(default=None, max_length=CAMERA_LOGIN_MAX)
    password: str | None = Field(default=None, max_length=CAMERA_LOGIN_MAX)
    enabled: bool | None = None
    cloud_password: str | None = Field(default=None, max_length=CAMERA_LOGIN_MAX)   # a Tapo's TP-Link cloud password
CAMERA_EVENTS_DEFAULT_SECONDS = 24 * 3600

CameraLogMode = Literal["images", "text", "none"]
CameraColor = Annotated[str | None, Field(pattern=r"^#[0-9A-Fa-f]{6}$")]
CameraImportance = Annotated[float | None, Field(ge=0.0, le=1.0)]

class AddCameraFaceRequest(BaseModel):
    name: str
    event_face_id: int
    group_id: int | None = None         # #273 the person's group, or a new one: group_name (an existing one of that name is taken)
    group_name: str | None = None
    log_mode: CameraLogMode = "images"  # of a new group
    color: CameraColor = None
    importance: CameraImportance = None

class CameraFaceGroupRequest(BaseModel):
    name: str | None = None
    log_mode: CameraLogMode | None = None
    color: CameraColor = None
    importance: CameraImportance = None

class CameraCategoriesRequest(BaseModel):
    """#287 the categories of event kinds ({kind: category}) and the alarms of categories ({category: [alarm]}), the
    ones given"""
    kinds: dict[str, str] | None = None
    alarms: dict[str, list[str]] | None = None
    colors: dict[str, CameraColor] | None = None  # #294 {kind: "#RRGGBB"}, null: the kind's own colour again

class CameraAlarmRule(BaseModel):
    """#294 one alarm rule: who (group_id), what (kinds or legacy kind: known_face, unknown_face, etc.), where
    (camera_ids or legacy camera_id), when (time_start, time_end "HH:MM", days mon..sun), None or empty: any. category
    and colour ("#RRGGBB", "group": the people's group's colour, "category" or null: the category's colour)"""
    enabled: bool = True
    kind: str | None = None
    kinds: list[str] | None = None
    group_id: int | None = None
    camera_id: int | None = None
    camera_ids: list[int] | None = None
    time_start: str | None = None
    time_end: str | None = None
    days: list[str] = []
    category: str = "normal"
    color: str | None = None

class CameraAlarmRulesRequest(BaseModel):
    """#294 all alarm rules, in their order"""
    rules: list[CameraAlarmRule]

class CameraMapPositionRequest(BaseModel):
    """#313 a camera's placement on the surveillance map: normalized x, y in 0..1, compass angle 0..360 (0=up/north), fov 10..180.
    range: how far its FOV cone reaches, in shares of the map image's shorter side (0.03..1). omitted: the range stays"""
    x: float = Field(ge=0.0, le=1.0)
    y: float = Field(ge=0.0, le=1.0)
    angle: float = Field(ge=0.0, lt=360.0)
    fov: float = Field(default=90.0, ge=10.0, le=180.0)
    range: float | None = Field(default=None, ge=0.03, le=1.0)

class CameraIgnoreZone(BaseModel):
    """#273 a part of a camera's picture the detection leaves alone (the node's IgnoreZones): box [x0, y0, x1, y1] in
    shares of the picture, scope all or one detector, mask_snapshot: (scope all) black in every picture"""
    name: str = Field(default="", max_length=60)
    box: list[Annotated[float, Field(ge=0.0, le=1.0)]] = Field(min_length=4, max_length=4)
    scope: Literal["all", "motion", "person", "animal", "fire"] = "all"
    mask_snapshot: bool = False

class CameraSettingsRequest(BaseModel):
    """#273 a camera's settings (ChatDB.CAMERA_SETTINGS), the ones given: its feed interruption, what its events keep
    (log_mode), its detectors, its sound and its ignore zones"""
    model_config = ConfigDict(extra="forbid")
    feed_interrupted_enabled: bool | None = None
    feed_interrupted_grace_seconds: int | None = Field(default=None, ge=0, le=7 * 24 * 3600)
    feed_interrupted_black_threshold: int | None = Field(default=None, ge=0, le=50)     # FeedCheck.MAX_THRESHOLD
    log_mode: CameraLogMode | None = None
    motion_enabled: bool | None = None
    person_enabled: bool | None = None
    face_enabled: bool | None = None
    animal_enabled: bool | None = None
    fire_enabled: bool | None = None
    audio_enabled: bool | None = None
    glass_break_enabled: bool | None = None
    alarm_enabled: bool | None = None
    barking_enabled: bool | None = None
    baby_cry_enabled: bool | None = None
    smoke_threshold: int | None = Field(default=None, ge=0, le=100)      # percent, smoke is an event from it on
    recording_fps: int | None = Field(default=None, ge=1, le=15)         # #302 frames a second its clips keep
    detection_ms: int | None = Field(default=None, ge=200, le=10000)     # #302 every how many ms people and fire are looked for
    ignore_zones: list[CameraIgnoreZone] | None = Field(default=None, max_length=32)
    flip_upside_down: bool | None = None                                 # a camera mounted upside down: it turns its picture by 180 degrees itself

class UpdateCameraFaceRequest(BaseModel):
    name: str | None = None
    group_id: int | None = None         # 0: no group

@app.get("/cameras/detections")
def camera_live_detections(username: str = Depends(get_camera_user)):
    """what the detection found last on each camera, for the live view: {"cameras": {camera id: [{kind, label,
    box, score}]}}, the faces with their names. the apps ask while a live view shows the detection boxes"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return app.state.cameras.live_detections()


@app.get("/cameras/events")
def get_camera_events(since: float | None = None, until: float | None = None, camera_id: int | None = None,
                      username: str = Depends(get_surveillance_user)):
    """#273 what the camera detection saw (movement, people, faces) between since and until (unix seconds, default the
    last 24 hours), of one camera or all: {"events": [{id, camera_id, kind, started_at, ended_at, label, message, boxes,
    has_image, faces: [{id, box, score, name}]}]}, oldest first"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        until = time.time() if until is None else until
        since = until - CAMERA_EVENTS_DEFAULT_SECONDS if since is None else since
        return {"events": app.state.cameras.list_events(since, until, camera_id)}

@app.get("/cameras/events/{event_id}/image")
def get_camera_event_image(event_id: int, username: str = Depends(get_surveillance_user)):
    """#273 the snapshot (jpeg) of an event"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        image = app.state.cameras.event_image(event_id)
        if image is None:
            raise HTTPException(status_code=404, detail="no image")
        return Response(content=image, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

@app.delete("/cameras/events/{event_id}")
def delete_camera_event(event_id: int, username: str = Depends(get_surveillance_manager)):
    """#273 deletes an event with its snapshot, clip and faces (the cameras and their events are shared by all who may
    use the surveillance tool; COD-95 only those who may change it, get_surveillance_manager checks that). 404 for an
    unknown event or one deleted already"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.cameras.delete_event(event_id):
            raise HTTPException(status_code=404, detail="event not found")
        logger.info(f"camera event {event_id} deleted")
        return {"status": "ok"}

@app.get("/cameras/events/{event_id}/frames")
def get_camera_event_frames(event_id: int, username: str = Depends(get_surveillance_user)):
    """#273 the clip of an event, 5 frames a second (#302, before: one) from 5 s before its start to 5 s after its end: {"frames": [{id,
    at}]}, oldest first (empty while the node still records it, or for events without one)"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        frames = app.state.cameras.event_frames(event_id)
        if frames is None:
            raise HTTPException(status_code=404, detail="event not found")
        return {"frames": frames}

@app.get("/cameras/events/{event_id}/frames/{frame_id}")
def get_camera_event_frame(event_id: int, frame_id: int, username: str = Depends(get_surveillance_user)):
    """#273 one frame (jpeg) of an event's clip"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        image = app.state.cameras.event_frame(event_id, frame_id)
        if image is None:
            raise HTTPException(status_code=404, detail="no frame")
        return Response(content=image, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

@app.get("/cameras/events/{event_id}/audio")
def get_camera_event_audio(event_id: int, username: str = Depends(get_surveillance_user)):
    """#301 the sound of an event's clip (wav, 16 kHz mono), it begins at the event's audio_at. 404 without one"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        audio = app.state.cameras.event_audio(event_id)
        if audio is None:
            raise HTTPException(status_code=404, detail="no sound")
        return Response(content=audio, media_type="audio/wav", headers={"Cache-Control": "private, max-age=86400"})

@app.get("/cameras/faces")
def get_camera_faces(username: str = Depends(get_surveillance_user)):
    """#273 the people the camera detection knows: {"faces": [{id, name, samples, created_at}]}, never their features"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return {"faces": app.state.cameras.list_faces()}

@app.post("/cameras/faces")
def add_camera_face(request: AddCameraFaceRequest, username: str = Depends(get_surveillance_manager)):
    """#273 names the face of an event (event_face_id: an event's faces[].id): {"face": {id, name, event_id}}. the
    person's next events are named by it. #308 a face named before is named anew (corrected): the features it gave the
    person before go from them"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        name = request.name.strip()[:CAMERA_LABEL_MAX]
        if not name:
            raise HTTPException(status_code=400, detail="a name is needed")
        group_id = request.group_id
        group_name = (request.group_name or "").strip()[:CAMERA_LABEL_MAX]
        if group_name:
            group = app.state.cameras.group(group_name) or \
                app.state.cameras.create_group(group_name, request.log_mode, request.color, request.importance)
            group_id = group["id"] if group else None
        if group_id is not None and app.state.db.get_camera_face_group(group_id) is None:
            raise HTTPException(status_code=404, detail="group not found")
        face = app.state.cameras.add_face(user_id, name, request.event_face_id, group_id)
        if face is None:
            raise HTTPException(status_code=404, detail="face not found")
        return {"face": face}

@app.delete("/cameras/event-faces/{event_face_id}")
def clear_camera_event_face(event_face_id: int, username: str = Depends(get_surveillance_manager)):
    """#308 an event's face (an event's faces[].id) named wrong is nobody known again: {"status": "ok"}. the features it
    gave that person go from them, the event says its faces' names now"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.cameras.clear_face(event_face_id):
            raise HTTPException(status_code=404, detail="face not found")
        return {"status": "ok"}

@app.patch("/cameras/faces/{face_id}")
def update_camera_face(face_id: int, request: UpdateCameraFaceRequest, username: str = Depends(get_surveillance_manager)):
    """#273 a known person's name and group (group_id 0: no group), for their next events: {"status": "ok"}"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        name = request.name.strip()[:CAMERA_LABEL_MAX] if request.name is not None else None
        if name == "":
            raise HTTPException(status_code=400, detail="a name is needed")
        if not app.state.cameras.update_face(face_id, name, request.group_id):
            raise HTTPException(status_code=404, detail="person or group not found, or the name is taken")
        return {"status": "ok"}

@app.get("/cameras/face-groups")
def get_camera_face_groups(username: str = Depends(get_surveillance_user)):
    """#273 the groups of the known people: {"groups": [{id, name, log_mode, color, importance, people, created_at}]}"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return {"groups": app.state.cameras.list_groups()}

@app.post("/cameras/face-groups")
def create_camera_face_group(request: CameraFaceGroupRequest, username: str = Depends(get_surveillance_manager)):
    """#273 a new group (log_mode default images, importance by its log_mode unless given): {"group"}, 409 for a taken name"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        name = (request.name or "").strip()[:CAMERA_LABEL_MAX]
        if not name:
            raise HTTPException(status_code=400, detail="a name is needed")
        group = app.state.cameras.create_group(name, request.log_mode or "images", request.color, request.importance)
        if group is None:
            raise HTTPException(status_code=409, detail="there is a group of that name")
        return {"group": group}

@app.patch("/cameras/face-groups/{group_id}")
def update_camera_face_group(group_id: int, request: CameraFaceGroupRequest, username: str = Depends(get_surveillance_manager)):
    """#273 a group's name, log_mode, color, importance (the ones given), for the next events: {"group"}"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        name = request.name.strip()[:CAMERA_LABEL_MAX] if request.name is not None else None
        if name == "":
            raise HTTPException(status_code=400, detail="a name is needed")
        group = app.state.cameras.update_group(group_id, name=name, log_mode=request.log_mode, color=request.color,
                                               importance=request.importance)
        if group is None:
            raise HTTPException(status_code=404, detail="group not found or the name is taken")
        return {"group": group}

@app.delete("/cameras/face-groups/{group_id}")
def delete_camera_face_group(group_id: int, username: str = Depends(get_surveillance_manager)):
    """#273 the group goes, its people stay without one"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.cameras.delete_group(group_id):
            raise HTTPException(status_code=404, detail="group not found")
        return {"status": "ok"}

@app.get("/cameras/categories")
def get_camera_categories(username: str = Depends(get_surveillance_user)):
    """#287 {"kinds": {kind: category}, "alarms": {category: [alarm]}, "categories": [...], "alarm_kinds": [...]},
    #294 "colors": {kind: "#RRGGBB"} of the kinds whose colour was set"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return app.state.cameras.categories()

@app.patch("/cameras/categories")
def update_camera_categories(request: CameraCategoriesRequest, username: str = Depends(get_surveillance_manager)):
    """#287 the categories of the kinds given and the alarms of the categories given, #294 and the colours of the kinds
    given, for the next events: the same as GET. 400 for an unknown kind, category or alarm, 422 for a colour that is
    not #RRGGBB."""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        categories = app.state.cameras.update_categories(request.kinds, request.alarms, request.colors)
        if categories is None:
            raise HTTPException(status_code=400, detail="unknown event kind, category or alarm")
        return categories

@app.get("/cameras/alarm-rules")
def get_camera_alarm_rules(username: str = Depends(get_surveillance_user)):
    """#294 the priority-ordered alarm rules: {"rules": [{id, enabled, kind, group_id, camera_id, time_start, time_end,
    days, category, color}], "kinds": [...], "categories": [...], "days": [...]}"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return app.state.cameras.alarm_rules()

class AlarmSituationCreateRequest(BaseModel):
    name: str
    controls: dict | None = None
    categories: dict | None = None


class AlarmSituationUpdateRequest(BaseModel):
    name: str | None = None
    controls: dict | None = None
    categories: dict | None = None


class AlarmSafeRequest(BaseModel):
    event_id: int | None = None
    snooze_minutes: int | None = None


@app.get("/cameras/alarms/status")
def get_camera_alarm_status(username: str = Depends(get_surveillance_user)):
    """#310 active alarm situation, global snooze status, pending escalation count, available scripts and warning clips"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return app.state.cameras.alarm_status()


async def _upload_alarm_file(kind: str, name: str, overwrite: bool, keep_both: bool, request: Request):
    """#310 the raw bytes of a warning clip or script, stored on the hub. 409 when the name is taken and neither
    overwrite nor keep_both, 400 for a file that is not accepted"""
    try:
        stored = app.state.cameras.store_alarm_file(kind, name, await request.body(), overwrite, keep_both)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if stored.get("exists"):
        raise HTTPException(status_code=409, detail="a file of that name is on the hub already")
    return stored


@app.put("/cameras/alarms/warning-clips")
async def upload_camera_alarm_clip(request: Request, name: str, overwrite: bool = False, keep_both: bool = False,
                                   username: str = Depends(get_surveillance_manager)):
    """#310 uploads an audio warning clip (raw bytes) into the hub's alarm clips folder"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return await _upload_alarm_file("clip", name, overwrite, keep_both, request)


@app.put("/cameras/alarms/scripts")
async def upload_camera_alarm_script(request: Request, name: str, overwrite: bool = False, keep_both: bool = False,
                                     username: str = Depends(get_surveillance_manager)):
    """#310 uploads a .py or .sh alarm script (raw bytes) into the hub's alarm scripts folder, run in the hub container"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return await _upload_alarm_file("script", name, overwrite, keep_both, request)


class AlarmTestClipRequest(BaseModel):
    camera_id: int
    warning_clip: str


@app.post("/cameras/alarms/test-warning-clip")
def play_camera_alarm_test_clip(request: AlarmTestClipRequest, username: str = Depends(get_surveillance_user)):
    """#310 a test alarm from the Alarms dialog: plays the category's warning clip on the camera's speaker, as a real
    alarm does. no event is stored, nothing is marked as a false alarm, nothing is snoozed. 404 if the clip is not on
    the hub"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.cameras.play_test_warning_clip(request.camera_id, request.warning_clip):
            raise HTTPException(status_code=404, detail="the warning clip is not on the hub")
        return {"playing": True, "camera_id": request.camera_id, "warning_clip": request.warning_clip}


class AlarmTestDeterrenceRequest(BaseModel):
    camera_id: int
    spotlight: bool = False
    siren: bool = False


@app.post("/cameras/alarms/test-deterrence")
def start_camera_alarm_test_deterrence(request: AlarmTestDeterrenceRequest,
                                       username: str = Depends(get_surveillance_user)):
    """#310 a test alarm from the Alarms dialog: switches the category's camera spotlight and/or siren on the camera,
    as a real alarm does. no event is stored, nothing is marked as a false alarm, nothing is snoozed"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        result = app.state.cameras.start_test_deterrence(request.camera_id, request.spotlight, request.siren)
        return result or {"supported": False, "spotlight": False, "siren": False, "detail": "the camera did not answer"}


@app.delete("/cameras/alarms/test-deterrence")
def stop_camera_alarm_test_deterrence(username: str = Depends(get_surveillance_user)):
    """#310 switches off the test alarm's camera spotlight and siren"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        app.state.cameras.stop_test_deterrence()
        return {"active": False}


@app.delete("/cameras/alarms/test-warning-clip")
def stop_camera_alarm_test_clip(username: str = Depends(get_surveillance_user)):
    """#310 stops the test alarm's warning clip on the camera"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        app.state.cameras.stop_test_warning_clip()
        return {"playing": False}


@app.get("/cameras/alarms/situations")
def list_camera_alarm_situations(username: str = Depends(get_surveillance_user)):
    """#310 all user-configurable alarm situations"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        situations = app.state.cameras.list_alarm_situations()
        active = next((s["id"] for s in situations if s.get("is_active")), None)
        return {"situations": situations, "active_id": active}


@app.post("/cameras/alarms/situations")
def create_camera_alarm_situation(request: AlarmSituationCreateRequest, username: str = Depends(get_surveillance_manager)):
    """#310 creates a new alarm situation"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        created = app.state.cameras.create_alarm_situation(request.name, request.controls, request.categories)
        if created is None:
            raise HTTPException(status_code=400, detail="invalid or duplicate situation name")
        return created


@app.patch("/cameras/alarms/situations/{situation_id}")
def update_camera_alarm_situation(situation_id: int, request: AlarmSituationUpdateRequest,
                                  username: str = Depends(get_surveillance_manager)):
    """#310 updates an alarm situation's name, controls or per-category actions"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        updated = app.state.cameras.update_alarm_situation(
            situation_id, name=request.name, controls=request.controls, categories=request.categories
        )
        if updated is None:
            raise HTTPException(status_code=400, detail="situation not found or invalid name")
        return updated


@app.delete("/cameras/alarms/situations/{situation_id}")
def delete_camera_alarm_situation(situation_id: int, username: str = Depends(get_surveillance_manager)):
    """#310 deletes an alarm situation (at least one must remain)"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.cameras.delete_alarm_situation(situation_id):
            raise HTTPException(status_code=400, detail="cannot delete situation")
        return {"deleted": True}


@app.post("/cameras/alarms/situations/{situation_id}/activate")
def activate_camera_alarm_situation(situation_id: int, username: str = Depends(get_surveillance_user)):
    """#310 switches the active alarm situation (e.g. Home / Away / Night)"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        activated = app.state.cameras.activate_alarm_situation(situation_id)
        if activated is None:
            raise HTTPException(status_code=404, detail="situation not found")
        return activated


@app.post("/cameras/alarms/safe")
def mark_camera_alarm_safe(request: AlarmSafeRequest, username: str = Depends(get_surveillance_user)):
    """#310 unified We're-safe / False-alarm / Global-snooze button"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return app.state.cameras.mark_alarm_safe(
            user_id=user_id, event_id=request.event_id, snooze_minutes=request.snooze_minutes
        )


@app.delete("/cameras/alarms/snooze")
def clear_camera_alarm_snooze(username: str = Depends(get_surveillance_user)):
    """#310 clears global alarm snooze early"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return app.state.cameras.clear_alarm_snooze()


@app.put("/cameras/alarm-rules")
def update_camera_alarm_rules(request: CameraAlarmRulesRequest, username: str = Depends(get_surveillance_manager)):
    """#294 all alarm rules, in their order (the old ones go): the same as GET. 400 for a rule that is not valid"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        rules = app.state.cameras.update_alarm_rules([rule.model_dump() for rule in request.rules])
        if rules is None:
            raise HTTPException(status_code=400, detail="invalid alarm rule")
        return rules

@app.get("/cameras/settings/export")
def export_camera_settings(username: str = Depends(get_surveillance_manager)):
    """#329 the surveillance settings and the known people as one .tar.gz: settings.json {version 2, exported_at,
    cameras (with their logins in plain text), camera_map (with the background image), people_groups, categories,
    alarm_rules}, people.json (the known people with their face features) and crops/ (their face pictures)"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        from datetime import datetime
        archive = app.state.cameras.export_archive()
        name = f"surveillance_settings_{datetime.now().strftime('%Y-%m-%d')}.tar.gz"
        return Response(content=archive, media_type="application/gzip",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.post("/cameras/settings/import")
async def import_camera_settings(request: Request, username: str = Depends(get_surveillance_manager)):
    """stores an exported surveillance file (the body of GET /cameras/settings/export): the .tar.gz with the settings
    and the known people (#329, merged: people and samples added, nobody deleted), or an older settings json.
    {cameras, cameras_added, people_groups, alarm_rules, people_added, samples_added}. 400 (nothing stored) for a file
    that is not valid"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        raw = await request.body()      # #329 the .tar.gz, or an older settings json
        result, problem = await run_in_threadpool(app.state.cameras.import_archive, user_id, raw)
        if problem is not None:
            raise HTTPException(status_code=400, detail=problem)
        return result


@app.delete("/cameras/faces/{face_id}")
def delete_camera_face(face_id: int, username: str = Depends(get_surveillance_manager)):
    """#273 forgets a known person"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.cameras.delete_face(face_id):
            raise HTTPException(status_code=404, detail="face not found")
        return {"status": "ok"}

@app.get("/cameras/map")
def get_camera_map(username: str = Depends(get_surveillance_user)):
    """#313 surveillance map metadata and camera placements"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return app.state.cameras.camera_map()

@app.get("/cameras/map/image")
def get_camera_map_image(username: str = Depends(get_surveillance_user)):
    """#313 the uploaded surveillance map background image, 404 if none"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        result = app.state.cameras.map_image()
        if result is None:
            raise HTTPException(status_code=404, detail="no map image")
        data, media_type = result
        return Response(content=data, media_type=media_type, headers={"Cache-Control": "no-store"})

@app.put("/cameras/map/image")
async def upload_camera_map_image(request: Request, username: str = Depends(get_surveillance_manager)):
    """#313 uploads a PNG, JPEG or WebP image as the surveillance map background (raw bytes in body)"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        try:
            return app.state.cameras.set_map_image(await request.body())
        except ValueError as e:
            detail = str(e)
            raise HTTPException(status_code=413 if detail == "image too large" else 400, detail=detail)

@app.delete("/cameras/map/image")
def delete_camera_map_image(username: str = Depends(get_surveillance_manager)):
    """#313 removes the surveillance map background image"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return app.state.cameras.delete_map_image()

@app.put("/cameras/{camera_id}/map")
def set_camera_map_position(camera_id: int, request: CameraMapPositionRequest, username: str = Depends(get_surveillance_manager)):
    """#313 sets a camera's position, orientation, FOV and range on the surveillance map"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        camera = app.state.cameras.set_camera_map_position(camera_id, request.x, request.y, request.angle, request.fov,
                                                          request.range)
        if camera is None:
            raise HTTPException(status_code=404, detail="camera not found")
        return {"camera": camera}

@app.delete("/cameras/{camera_id}/map")
def clear_camera_map_position(camera_id: int, username: str = Depends(get_surveillance_manager)):
    """#313 removes a camera's placement from the surveillance map"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.cameras.clear_camera_map_position(camera_id):
            raise HTTPException(status_code=404, detail="camera not found")
        return {"status": "ok"}

@app.get("/cameras")
def get_cameras(username: str = Depends(get_camera_user)):
    """#273 the cameras (ChatDB.get_cameras, without their logins) and whether the camera relay is there now"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        return {"cameras": app.state.db.get_cameras(), "available": app.state.cameras.available()}

@app.post("/cameras/scan")
def scan_cameras(username: str = Depends(get_surveillance_manager)):
    """#273 looks for cameras on the camera relay node's network now, keeps them and resolves their streams. slow (seconds)"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.cameras.available():
            raise HTTPException(status_code=503, detail="no camera relay")
        cameras = app.state.cameras.scan(user_id)
        if cameras is None:
            raise HTTPException(status_code=502, detail="the camera scan failed")
        return {"cameras": cameras}

@app.patch("/cameras/{camera_id}")
def update_camera(camera_id: int, request: UpdateCameraRequest, username: str = Depends(get_surveillance_manager)):
    """#273 the user's name for the camera and its login (a new login resolves its streams again): {"camera"}"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        label = None if request.label is None else request.label.strip()[:CAMERA_LABEL_MAX]
        login_name = None if request.username is None else request.username.strip()[:CAMERA_LOGIN_MAX]
        password = None if request.password is None else request.password[:CAMERA_LOGIN_MAX]
        cloud_password = None if request.cloud_password is None else request.cloud_password[:CAMERA_LOGIN_MAX]
        camera = app.state.cameras.update(camera_id, label, login_name, password, request.enabled, cloud_password)
        if camera is None:
            raise HTTPException(status_code=404, detail="camera not found")
        return {"camera": camera}

@app.patch("/cameras/{camera_id}/settings")
def update_camera_settings(camera_id: int, request: CameraSettingsRequest, username: str = Depends(get_surveillance_manager)):
    """#273 the camera's settings (feed interruption, log_mode, detectors, sound, ignore zones: ChatDB.CAMERA_SETTINGS,
    the ones given), the camera's "settings" say them, the node's detection hears of them: {"camera"}"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        settings = request.model_dump(exclude_none=True)
        if "flip_upside_down" in settings:
            # the camera turns its picture itself (its own rotation setting), not the node in software. not supported or
            # not taken: nothing is saved, the app puts its switch back
            flip = app.state.cameras.flip(camera_id, bool(settings.pop("flip_upside_down")))
            if flip is None:
                raise HTTPException(status_code=404, detail="camera not found or no camera relay")
            if not flip["supported"]:
                raise HTTPException(status_code=409, detail=flip["detail"] or "the camera cannot flip its picture")
        camera = app.state.cameras.update_settings(camera_id, **settings) if settings else app.state.db.get_camera(camera_id)
        if camera is None:
            raise HTTPException(status_code=404, detail="camera not found")
        return {"camera": camera}

@app.get("/cameras/{camera_id}/flip")
def get_camera_flip(camera_id: int, username: str = Depends(get_surveillance_manager)):
    """a camera mounted upside down: whether it turns its picture by 180 degrees itself (its own rotation setting):
    {"supported", "flipped", "detail"}"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        flip = app.state.cameras.flip(camera_id)
        if flip is None:
            raise HTTPException(status_code=404, detail="camera not found or no camera relay")
        return flip


@app.post("/cameras/{camera_id}/resolve")
def resolve_camera(camera_id: int, username: str = Depends(get_surveillance_manager)):
    """#273 the camera's streams again: {"camera"}"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        camera = app.state.cameras.resolve(camera_id)
        if camera is None:
            raise HTTPException(status_code=404, detail="camera not found")
        return {"camera": camera}

@app.delete("/cameras/{camera_id}")
def delete_camera(camera_id: int, username: str = Depends(get_surveillance_manager)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.cameras.delete(camera_id):
            raise HTTPException(status_code=404, detail="camera not found")
        return {"status": "ok"}


class CameraZoomRequest(BaseModel):
    """#309 zoom in or out one step (direction), or to a position (0.0 wide to 1.0 tele)"""
    direction: Literal["in", "out"] | None = None
    position: float | None = Field(default=None, ge=0.0, le=1.0)


@app.get("/cameras/{camera_id}/zoom")
def get_camera_zoom(camera_id: int, username: str = Depends(get_camera_user)):
    """#309 whether the camera has an optical zoom and where it is: {"supported", "position"} (0.0 wide to 1.0 tele)"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        zoom = app.state.cameras.zoom(camera_id)
        if zoom is None:
            raise HTTPException(status_code=404, detail="camera not found or no camera relay")
        return zoom

@app.post("/cameras/{camera_id}/zoom")
def set_camera_zoom(camera_id: int, request: CameraZoomRequest, username: str = Depends(get_camera_user)):
    """#309 moves the camera's optical zoom in or out one step, or to a position: {"supported", "position"} afterwards"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if request.direction is None and request.position is None:
            raise HTTPException(status_code=400, detail="direction or position needed")
        zoom = app.state.cameras.zoom(camera_id, request.direction or "", request.position)
        if zoom is None:
            raise HTTPException(status_code=404, detail="camera not found or no camera relay")
        return zoom


@app.get("/cameras/{camera_id}/stream")
def camera_stream(camera_id: int, kind: str = "sub", username: str = Depends(get_camera_user)):
    """#273 the camera's live main or sub stream as fragmented MP4, from the node's go2rtc through the hub"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        upstream = app.state.cameras.stream(camera_id, kind)
        if upstream is None:
            raise HTTPException(status_code=404, detail="stream not available")

    def chunks():
        try:
            yield from upstream.iter_content(64 * 1024)
        except Exception:
            pass    # the camera, the node or go2rtc ended the stream
        finally:
            upstream.close()
    return StreamingResponse(chunks(), media_type="video/mp4", headers={"Cache-Control": "no-store"})

TALK_FORMAT = {"encoding": "pcm_s16le", "sample_rate": 16000, "channels": 1}    # what the node's go2rtc reads (Go2rtcProcess.TALK_INPUT)

@app.websocket("/ws/cameras/{camera_id}/talk")
async def camera_talk(websocket: WebSocket, camera_id: int, username: str = Depends(get_camera_user_ws)):
    """#273 push-to-talk to the camera's speaker, the app's AudioStreamer talking: {"type": "audio.start", encoding,
    sample_rate, channels} first, then the recorded audio (binary), {"type": "audio.stop"} at the end. the hub answers
    {"type": "talk.ready"} or {"type": "error", "text"} (then closes) and closes after audio.stop when all audio is at the
    node. the audio streams on to the node's go2rtc, which sends it to the camera's RTSP backchannel"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        await websocket.accept()
        audio = queue.Queue()   # the recorded audio, also while the talk starts, None ends it
        talk = None

        async def run_talk():
            """starts the talk at the node, then uploads the audio until it ends"""
            token = await asyncio.to_thread(app.state.cameras.start_talk, camera_id)
            if token is None:
                await websocket.send_json({"type": "error", "text": "this camera takes no audio"})
                await websocket.close()
                return
            await websocket.send_json({"type": "talk.ready"})
            await asyncio.to_thread(app.state.cameras.talk, token, iter(audio.get, None))

        try:
            # always reading (uvicorn stops reading at 32 queued messages, the app's pings go unanswered then)
            while (msg := await websocket.receive())["type"] != "websocket.disconnect":
                if msg.get("bytes"):
                    if talk is not None:
                        audio.put(msg["bytes"])
                    continue
                data = json.loads(msg.get("text") or "{}")
                if data.get("type") == "audio.stop":
                    break
                if data.get("type") == "audio.start" and talk is None:
                    if any(data.get(key) != value for key, value in TALK_FORMAT.items()):
                        await websocket.send_json({"type": "error", "text": "unsupported audio format"})
                        break
                    talk = asyncio.create_task(run_talk())
        except (WebSocketDisconnect, RuntimeError):
            pass    # the app went away, or run_talk closed it
        finally:
            audio.put(None)     # the end of the upload, the end of the talk
            if talk is not None:
                await asyncio.gather(talk, return_exceptions=True)
        try:
            await websocket.close()
        except Exception:
            pass    # closed already

@app.get("/cameras/{camera_id}/snapshot")
def camera_snapshot(camera_id: int, username: str = Depends(get_camera_user)):
    """#273 one still image of the camera (jpeg)"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        image = app.state.cameras.snapshot(camera_id)
        if image is None:
            raise HTTPException(status_code=404, detail="no snapshot")
        return Response(content=image, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

@app.get("/gallery")
def get_gallery(limit: int = 60, offset: int = 0, username: str = Depends(get_current_user)):
    """all images of the logged in user across all contacts (and the image tool), newest first, one page.
    next_offset is None on the last page. an image whose file is gone and that has no stored generation
    can't be downloaded (or generated again), it is left out. a profile still rendering has its generation already"""
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        limit = max(1, min(limit, GALLERY_MAX_LIMIT))
        offset = max(0, offset)
        rows = app.state.db.get_user_images(user_id, limit, offset)
        image_dir = Path("/hub/images")
        images = [
            {k: v for k, v in row.items() if k != "has_generation"}
            for row in rows
            if row["has_generation"] or (image_dir / row["file_key"]).is_file()
        ]
        return {"images": images, "next_offset": offset + len(rows) if len(rows) == limit else None}

########### model handling
@app.get("/models/{model_name}/url", response_model=GetModelURLResponse)
def get_model_url(model_name: str, username: str = Depends(get_current_user)):
    sources = app.state.infrastructure.get_model_url(model_name)
    return GetModelURLResponse(
        model_urls=sources
    )

########### map tiles
@app.get("/map/tiles/{z}/{x}/{y}")
async def get_map_tile(z: int, x: int, y: int, username: str = Depends(get_current_user)):
    """one openstreetmap tile for a map bubble. the hub fetches it with its own user agent and caches it (tile policy),
    so the client talks to no one but its hub. without the internet the hub draws it from NOMAD's map files"""
    tile = await run_in_threadpool(app.state.map_tiles.tile, z, x, y)
    if tile is None:
        raise HTTPException(status_code=404, detail="tile not available")
    return Response(content=tile, media_type="image/png", headers={"Cache-Control": "max-age=604800"})

########### diagrams
class DiagramRequest(BaseModel):
    source: str
    theme: str = "light"    # the chat's mode, light or dark
    background: str = ""    # #rrggbb of what the diagram sits on, "" the theme's default

@app.post("/diagrams")
async def draw_diagram(request: DiagramRequest, username: str = Depends(get_current_user)):
    """a ```mermaid block of a chat bubble as a png (Diagram) in the chat's theme on the bubble's background, the chat
    shows it in place of the code. 422 with mermaid's error when it can not be read (or for an unknown theme or a
    background that is not #rrggbb), 503 when the hub can not draw it now"""
    try:
        png = await run_in_threadpool(Diagram(request.source, request.theme, request.background).png)
    except DiagramFailed as e:
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        logger.warning(f"diagram not drawn: {repr(e)}")
        raise HTTPException(status_code=503, detail="diagrams can not be drawn now")
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "max-age=604800"})

@app.get("/messages/{message_id}/files/{stored_name}")
def download_message_file(message_id: int, stored_name: str, username: str = Depends(get_current_user)):
    """the text file attached to a message, saved under the AI's real name"""
    from app.utils.text_files import FILES_ROOT, _STORED, message_dir
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not _STORED.fullmatch(stored_name) or not app.state.db.owns_message(user_id, message_id):
            raise HTTPException(status_code=404, detail="file not found")
        row = app.state.db.get_message_file(message_id, stored_name)
        if row is None or row["user_id"] != user_id:
            raise HTTPException(status_code=404, detail="file not found")
        path = message_dir(row["user_id"], row["conversation_id"], row["message_id"], FILES_ROOT) / stored_name
        if not path.is_file():
            raise HTTPException(status_code=404, detail="file not found")
        download_name = row["real_name"].rsplit("/", 1)[-1] or "file"
        # streamed: an attached audio file is up to 100 MB (TextToSpeechTool.max_attach_bytes)
        return FileResponse(path, media_type=row["file_type"], headers=attachment_headers(download_name))

########### conversation files (the sandbox volume of bash, shared by all conversations of the contact)
def conversation_files(username: str, conversation_id: int, read):
    """read(volume) on the volume of the logged in user's conversation's contact: 404 for a conversation not theirs or
    a path that isn't there, 400 for a path leaving the files, 503 without docker"""
    from docker.errors import DockerException
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):
        if not app.state.db.owns_conversation(user_id, conversation_id):
            raise HTTPException(status_code=404, detail="conversation not found")
        try:
            return read(SandboxVolume.of_conversation(app.state.db, user_id, conversation_id))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="file not found")
        except DockerException as e:
            logger.error(f"conversation {conversation_id} files: {repr(e)}")
            raise HTTPException(status_code=503, detail="the files are not available")

def attachment_headers(name: str, size: int | None = None) -> dict:
    from urllib.parse import quote
    return {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
            **({"Content-Length": str(size)} if size is not None else {})}

@app.get("/conversations/{conversation_id}/files")
def list_conversation_files(conversation_id: int, path: str = "", username: str = Depends(get_current_user)):
    """one folder of the conversation's files ("" the root): {"path", "entries": [{"name", "path", "type", "size",
    "modified"}]}. a conversation without files yet has an empty root"""
    entries = conversation_files(username, conversation_id, lambda volume: volume.entries(path))
    return {"path": path, "entries": entries}

@app.get("/conversations/{conversation_id}/files/download")
def download_conversation_file(conversation_id: int, path: str, username: str = Depends(get_current_user)):
    """one file of the conversation's files, streamed"""
    name, size, chunks = conversation_files(username, conversation_id, lambda volume: volume.read_file(path))
    return StreamingResponse(chunks, media_type="application/octet-stream", headers=attachment_headers(name, size))

@app.get("/conversations/{conversation_id}/files/zip")
def zip_conversation_files(conversation_id: int, path: str = "", exclude: bool = True,
                           username: str = Depends(get_current_user)):
    """a folder of the conversation's files ("" all of them) as one zip. exclude: without .git, caches and installed
    packages (EXCLUDED in sandbox_volume)"""
    import tempfile
    target = tempfile.SpooledTemporaryFile(max_size=32 * 1024 * 1024)
    try:
        name = conversation_files(username, conversation_id, lambda volume: volume.write_zip(target, path, exclude))
    except BaseException:
        target.close()
        raise
    size = target.tell()
    target.seek(0)

    def chunks():
        with target:
            while data := target.read(64 * 1024):
                yield data
    return StreamingResponse(chunks(), media_type="application/zip", headers=attachment_headers(name, size))

########### downloads
@app.get("/downloads/{file_path:path}")
async def download_file(file_path: str, username: str = Depends(get_current_user)):
    # needs a valid token (401 without). only the image directory is served (/hub also holds the database, the voices
    # and the config, which no client asks for), and only the user's own images (db.user_has_image: their gallery).
    # 404 for a foreign, unknown or missing one alike (the app retries an image that is still being made)
    base_path = Path("/hub").resolve()
    path = (base_path / file_path).resolve()
    user_id = app.state.db.get_user_id(username)

    if path.parent != base_path / "images" or not app.state.db.user_has_image(user_id, path.name):
        logger.warning(f"user {user_id}: no image of theirs at {file_path}")
        raise HTTPException(status_code=404, detail="file not found")

    if not os.path.exists(path):
        await run_in_threadpool(app.state.image_store.ensure, path.name)

    if not os.path.exists(path):
        logger.error(f"file not found {path}")
        raise HTTPException(status_code=404, detail="file not found")

    file_size = os.path.getsize(path)
    filename = path.name

    def iterfile():
        with open(path, "rb") as f:
            with tqdm(total=file_size, unit="B", unit_scale=True, desc=filename) as pbar:
                while chunk := f.read(1024 * 64):  # 64KB chunks
                    yield chunk
                    pbar.update(len(chunk))

    return StreamingResponse(
        iterfile(),
        media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )

def _job_request(data: dict, key: str) -> tuple[str, dict]:
    """#215 (job_id, the request) of a Backroom request {key: {job_id, ...}}, job_id "" if it has none"""
    request = data.get(key) if isinstance(data.get(key), dict) else {}
    return str(request.get("job_id") or ""), request


def _contact_event(data: dict, key: str) -> tuple[int | None, int | None]:
    """#167 (contact_id, conversation_id) of {key: {contact_id, conversation_id}}, None when a value is missing or not an int"""
    request = data.get(key) if isinstance(data.get(key), dict) else {}
    def number(name):
        try:
            return int(request[name]) if request.get(name) is not None else None
        except (TypeError, ValueError):
            return None
    return number("contact_id"), number("conversation_id")


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket, username: str = Depends(get_current_user_ws)):
    await websocket.accept()

    closed = asyncio.Event()
    user_id = app.state.db.get_user_id(username)
    # the websocket's own queue: what its requests produce (the jobs, their status and results) comes back to it,
    # not to the user's other websockets (another device), MessageQueue.connect
    session = MessageQueue().connect(user_id)
    # what the app said about itself on the handshake (older apps: nothing), shown on the Dashboard
    if not hasattr(app.state, "online_clients"):   # tests that run the app without its lifespan
        app.state.online_clients = OnlineClients()
    online_client = app.state.online_clients.connect(username, websocket.headers, HubManagerAccess.client_ip(websocket))
    with logger_context(user_id):
        app.state.connections[user_id] += 1
        await run_in_threadpool(JobMonitor().send_snapshot, user_id, session)   # #215 the Backroom's jobs

        async def safe_close(code: int = 1000):
            if not closed.is_set():
                closed.set()
                try:
                    await websocket.close(code=code)
                except RuntimeError:
                    # already closed at ASGI level
                    pass

        # receive from client
        async def receiver():
            try:
                while not closed.is_set():
                    text = await websocket.receive_text()
                    app.state.online_clients.seen(online_client)
                    try:
                        data = json.loads(text)
                    except json.JSONDecodeError:
                        logger.warning(f"user {user_id}: malformed JSON on /ws")
                        await websocket.send_text(json.dumps({"error": "invalid json"}))
                        continue
                    if not isinstance(data, dict):
                        logger.warning(f"user {user_id}: non-object JSON frame on /ws")
                        await websocket.send_text(json.dumps({"error": "invalid request"}))
                        continue

                    if "chat" in data:
                        if not isinstance(data["chat"], dict):
                            logger.warning(f"user {user_id}: non-object chat payload on /ws")
                            await websocket.send_text(json.dumps({"error": "invalid chat request"}))
                            continue
                        try:
                            chat_request = ChatRequest(**data["chat"])
                        except (ValidationError, TypeError) as e:
                            logger.warning(f"user {user_id}: invalid chat request on /ws: {e}")
                            await websocket.send_text(json.dumps({"error": "invalid chat request"}))
                            continue

                        # conversation and contact ids come from the client: only their owner may write into them
                        # (and get the replies, the contact's profile and memories that go into them)
                        if not (app.state.db.owns_conversation(user_id, chat_request.conversation_id)
                                and app.state.db.owns_contact(user_id, chat_request.contact_id)):
                            logger.warning(f"user {user_id} sent a chat message to foreign or unknown conversation {chat_request.conversation_id} / contact {chat_request.contact_id}")
                            await websocket.send_text(json.dumps({"error": "conversation not found"}))
                            continue

                        if not (chat_request.content or "").strip() and not chat_request.poll_answer:
                            logger.debug(f"user {user_id}: ignoring empty chat message in conversation {chat_request.conversation_id}")
                            continue

                        chosen = None
                        if chat_request.poll_answer:   # the poll is locked with the choice, the content is the answer for the model
                            answer = chat_request.poll_answer
                            try:
                                chosen = app.state.db.answer_poll(int(answer.get("message_id")), chat_request.conversation_id, list(answer.get("chosen") or []))
                            except (TypeError, ValueError):
                                chosen = None
                            if chosen is None:
                                logger.warning(f"user {user_id}: poll answer for message {answer.get('message_id')} not stored, no open poll or invalid choice")

                        if chat_request.content == "ping":
                            MessageQueue().send_data({ 
                                "chat": {
                                    "conversation_id": chat_request.conversation_id,
                                    "role": "assistant",
                                    "content": "pong",
                                    "tool_calls": [] 
                                }
                            }, user_id=user_id)
                        else:
                            # unfenced code gets ``` fences 
                            fenced = chat_request.content if chat_request.poll_answer else fence_code(chat_request.content)
                            if fenced != chat_request.content:
                                chat_request.content = fenced
                                MessageQueue().send_data({"fenced": {"conversation_id": chat_request.conversation_id, "content": fenced}}, user_id=user_id)
                            
                            Outreach().on_user_message(user_id, chat_request.contact_id)
                            answer_text = chat_request.content or (f"Chosen: {', '.join(chosen)}" if chosen else "")
                            can_resume = not chat_request.poll_answer or chosen is not None
                            if can_resume and SpawnAgentJobTool.resume_waiting(
                                user_id, chat_request.conversation_id, answer_text, poll_answer=chat_request.poll_answer
                            ):
                                app.state.db.add_message(chat_request.conversation_id, chat_request.role, answer_text, chat_request.name)
                                MessageQueue().set_status("working on job", user_id=user_id, conversation_id=chat_request.conversation_id)
                            else:
                                SpawnAgentJobTool.add_message(user_id, chat_request.conversation_id, chat_request.content)
                                job = MetaTask(user_id, chat_request, app.state.db, app.state.infrastructure, app.state.tool_registry, app.state.turns)
                                app.state.turns.start(job)  # stores the user message, or merges it into the reply still being made
                                app.state.task_queue.add(job)
                    elif "cancel_job" in data:
                        # #152 the cancel button of a job, only the job's own user can cancel it
                        JobMonitor().cancel(user_id, _job_request(data, "cancel_job")[0])
                    elif "get_jobs" in data:    # #215 the Backroom: the snapshot again
                        await run_in_threadpool(JobMonitor().send_snapshot, user_id, session)
                    elif "watch_protocol" in data:  # its lines after after_seq, then live, to this websocket only
                        job_id, request = _job_request(data, "watch_protocol")
                        try:
                            after_seq = max(0, int(request.get("after_seq") or 0))
                        except (TypeError, ValueError):
                            after_seq = 0
                        await run_in_threadpool(JobMonitor().watch, session, user_id, job_id, after_seq)
                    elif "unwatch_protocol" in data:
                        JobMonitor().unwatch(session, _job_request(data, "unwatch_protocol")[0])
                    elif "get_protocol_output" in data:     # a long text of a line, when the app expands it
                        job_id, request = _job_request(data, "get_protocol_output")
                        await run_in_threadpool(JobMonitor().send_output, session, user_id, job_id, str(request.get("ref") or ""))
                    elif "generate" in data:
                        generate = data["generate"]
                        if "generate_profile" in generate:
                            user_input = generate["generate_profile"]
                            if "voice_id" in user_input:
                                user_input["voice_id"] = resolve_voice_id(user_id, user_input["voice_id"])
                            job = ContactGeneratorTask(user_input, user_id, app.state.db, app.state.infrastructure)
                            app.state.task_queue.add(job)
                        else:
                            logger.error(f"unknown generation request")
                            await websocket.send_text(
                                json.dumps({"status": "unknown generation request"})
                            )
                    elif "translate" in data:
                        translate = data["translate"]   # translator mode, the result goes back as {"translate": ...}
                        job = TranslateTask(app.state.infrastructure, translate["from_language"], translate["to_language"],
                                        translate["text"], translate.get("request_id", ""), user_id=user_id)
                        app.state.task_queue.add(job)
                    elif "generate_image" in data:
                        generate_image = data["generate_image"]   # image tool, the result goes back as {"generated_image": ...}
                        job = GenerateImageTask(user_id, generate_image["prompt"], app.state.db, app.state.infrastructure, generate_image.get("request_id", ""), generate_image.get("negative_prompt", ""),
                                            generate_image.get("width"), generate_image.get("height"),
                                            generate_image.get("quality"), generate_image.get("batch"), generate_image.get("seed"), generate_image.get("steps"))
                        app.state.task_queue.add(job)
                    elif "contact_opened" in data:  # #167 the surprise version of a held reach-out, if there is one
                        contact_id, conversation_id = _contact_event(data, "contact_opened")
                        if contact_id is not None and conversation_id is not None and app.state.db.owns_contact(user_id, contact_id)                                 and app.state.db.owns_conversation(user_id, conversation_id):
                            await run_in_threadpool(Outreach().on_opened, user_id, contact_id, conversation_id, session)
                        else:
                            logger.warning(f"user {user_id} sent contact_opened for foreign or unknown contact {contact_id} / conversation {conversation_id}")
                    elif "contact_closed" in data:
                        contact_id, _ = _contact_event(data, "contact_closed")
                        Outreach().on_closed(session, contact_id)
                    elif "typing" in data:
                        contact_id, conversation_id = _contact_event(data, "typing")
                        if contact_id is not None and app.state.db.owns_contact(user_id, contact_id):
                            Outreach().on_typing(user_id, contact_id)
                        else:
                            logger.warning(f"user {user_id} sent typing for foreign or unknown contact {contact_id}")
                    else:                    
                        logger.error(f"unknown request {data}")
                        await websocket.send_text(
                            json.dumps({"error": "unknown request"})
                        )

            except WebSocketDisconnect:
                print("Client disconnected (receiver)")
                await safe_close()

            except Exception as e:
                logger.error(f"receiver failure {repr(e)}")
                await safe_close(code=1011)

        async def sender():
            try:
                while not closed.is_set():
                    message = MessageQueue().pop_message(session=session)   # only this websocket's messages
                    if message:
                        try:
                            await websocket.send_text(json.dumps(message))
                        except RuntimeError:
                            break
                    else:
                        await asyncio.sleep(0.01)  # or use a proper event/queue

            except WebSocketDisconnect:
                print("Client disconnected (sender)")
                await safe_close()

            except Exception as e:
                logger.error(f"sender failure {repr(e)}")
                await safe_close(code=1011)

        with MessageQueue.user_scope(user_id, session):     # the task copies it: the receiver's jobs answer this websocket (TaskQueue.add)
            receiver_task = asyncio.create_task(receiver())
        sender_task = asyncio.create_task(sender())

        try:
            await asyncio.wait(
                [receiver_task, sender_task],
                return_when=asyncio.FIRST_EXCEPTION
            )

            await safe_close()
        finally:    # also when the handler is cancelled: an open session would swallow the user's messages
            MessageQueue().disconnect(session)
            JobMonitor().disconnect(session)    # its protocol watches end
            Outreach().disconnect(session)
            app.state.connections[user_id] -= 1
            app.state.online_clients.disconnect(online_client)
            for task in (receiver_task, sender_task):
                task.cancel()

        await asyncio.gather(receiver_task, sender_task, return_exceptions=True)

SPEECH = 0.5
SILENCE_MS = 2000
PARTIAL_MS = 1000
TRANSCRIPT_UTTERANCE_MS = 30000     # transcribe app: a longer utterance is finished anyway, it may talk without a pause
STT_WAIT_SECONDS = 5                # a final waits this long for speech recognition to come back (node reconnecting), then the app gets an error
STT_UNAVAILABLE = "speech recognition is not available right now"

def pcm16_to_float(b: bytes) -> np.ndarray:
    return np.frombuffer(b, dtype=np.int16).astype(np.float32) / 32768.0

@app.websocket("/ws/audio")
async def audio_endpoint(websocket: WebSocket, username: str = Depends(get_current_user_ws)):
    user_id = app.state.db.get_user_id(username)
    with logger_context(user_id):

        await websocket.accept()
        utterance = []
        voiced = False
        silence = 0
        spoken_ms = 0
        busy = False
        buf = bytearray()
        meta = {"sample_rate": 16000, "channels": 1, "encoding": "pcm_s16le", "language": ""}  # language "" = whisper detects it
        frame = 512
        # transcribe app (#198): finals are stored in this transcript. offset: seconds of the recording before the first
        # sample of this connection (the app counts them, also across reconnects), position: samples through the vad since
        transcript_id = 0
        offset = 0.0
        position = 0
        utterance_start = 0
        voiced_end = 0

        def seconds(samples: int) -> float:
            return round(offset + samples / 16000, 2)

        async def transcribe(wav, kind: str, start: float = 0.0, end: float = 0.0):
            nonlocal busy
            if kind == "partial" and (busy or not app.state.infrastructure.available("stt")):
                return
            if not await app.state.infrastructure.wait_available("stt", STT_WAIT_SECONDS):
                logger.warning(f"{STT_UNAVAILABLE}, the utterance is lost")
                await websocket.send_json({"type": "error", "text": STT_UNAVAILABLE})
                return
            busy = True
            try:
                pcm16 = (np.clip(wav, -1.0, 1.0) * 32767).astype(np.int16).tobytes()
                text = await asyncio.to_thread(app.state.infrastructure.stt, pcm16, kind, meta["language"])
                stored = {}
                if kind == "final" and text and transcript_id:
                    stored["id"] = await asyncio.to_thread(app.state.db.add_transcript_segment, transcript_id, start, end, text)
                    command = TranscriptCommand.parse(text)
                    if stored["id"] and command and command.get_kind() == TranscriptCommand.BOOKMARK:   # "bookmark <label>": stored like a tapped one
                        label = command.get_argument()
                        if not label:       # "bookmark" alone: Bookmark n, like a tapped one
                            stored_transcript = await asyncio.to_thread(app.state.db.get_transcript, transcript_id)
                            label = TranscriptCommand.next_bookmark_label([b["label"] for b in (stored_transcript or {}).get("bookmarks", [])])
                        bookmark_id = await asyncio.to_thread(app.state.db.add_transcript_bookmark, transcript_id, start, label)
                        stored["bookmark"] = {"id": bookmark_id, "at": start, "label": label}
                if text or (kind == "final" and text is not None):
                    await websocket.send_json({"type": kind, "text": text, **({"start": start, "end": end, **stored} if kind == "final" else {})})
            finally:
                busy = False

        async def finish_utterance():
            nonlocal utterance, voiced, silence, spoken_ms
            if voiced and utterance:
                await transcribe(np.concatenate(utterance), "final", seconds(utterance_start), seconds(voiced_end))
            utterance = []
            voiced = False
            silence = 0
            spoken_ms = 0

        inbox = asyncio.Queue()

        async def read():
            # always reading: uvicorn stops reading at 32 queued messages, then the client's pings
            # go unanswered while stt runs and it drops the connection
            try:
                while (msg := await websocket.receive())["type"] != "websocket.disconnect":
                    inbox.put_nowait(msg)
            finally:
                inbox.put_nowait({"type": "websocket.disconnect"})

        reader = asyncio.create_task(read())
        try:
            while True:
                await asyncio.sleep(0)  # lets the reader run between messages
                msg = await inbox.get()
                if msg.get("type") == "websocket.disconnect":
                    break

                if "text" in msg and msg["text"]:
                    data = json.loads(msg["text"])
                    if data.get("type") == "audio.start":
                        meta.update({k: data[k] for k in ("sample_rate", "channels", "encoding", "language") if k in data})
                        recording_transcript(transcript_id, -1)     # a second audio.start: the earlier one is over
                        transcript_id = int(data.get("transcript_id") or 0)
                        if transcript_id and not app.state.db.owns_transcript(user_id, transcript_id):
                            logger.warning(f"audio for transcript {transcript_id} of another user, not stored")
                            transcript_id = 0
                        recording_transcript(transcript_id, +1)     # not dropped as empty while it records
                        offset = max(0.0, float(data.get("offset") or 0))
                        if await app.state.infrastructure.wait_available("stt", STT_WAIT_SECONDS):
                            await websocket.send_json({"type": "audio.ready"})
                        else:
                            await websocket.send_json({"type": "error", "text": STT_UNAVAILABLE})
                    elif data.get("type") == "audio.stop":
                        # the app stops on purpose: the words still in the utterance are transcribed, then the hub closes
                        await finish_utterance()
                        await websocket.close()
                        break
                    continue

                chunk = msg.get("bytes")
                if not chunk:
                    continue
                buf.extend(chunk)
                audio = pcm16_to_float(bytes(buf))

                while len(audio) >= frame:
                    piece = audio[:frame]
                    audio = audio[frame:]
                    buf = bytearray(audio.astype(np.int16).tobytes())
                    position += frame
                    prob = app.state.vad(torch.from_numpy(piece), 16000).item()
                    if prob >= SPEECH:
                        if not voiced:
                            utterance_start = position - frame
                        voiced = True
                        voiced_end = position
                        silence = 0
                        utterance.append(piece)
                        spoken_ms += frame / 16
                        if transcript_id and len(utterance) * frame >= TRANSCRIPT_UTTERANCE_MS * 16:
                            await finish_utterance()
                        elif spoken_ms >= PARTIAL_MS and inbox.empty():
                            spoken_ms = 0
                            wav = np.concatenate(utterance)
                            await transcribe(wav, "partial")
                    elif voiced:
                        silence += frame / 16
                        utterance.append(piece)
                        if silence >= SILENCE_MS:
                            await finish_utterance()

        except WebSocketDisconnect:
            pass
        finally:
            reader.cancel()
            recording_transcript(transcript_id, -1)
            if transcript_id:
                app.state.db.set_transcript_duration(transcript_id, seconds(position))