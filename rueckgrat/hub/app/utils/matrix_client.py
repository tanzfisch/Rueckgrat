"""
#339 Matrix: the hub's Matrix client (Client-Server API, /_matrix/client/v3) for the matrix tool and the Cluster Setup
Matrix block. The homeserver is the optional self-hosted Tuwunel container next to the hub (stack_renderer, Cluster Setup
"Matrix"), reached as http://matrix:6167, or another homeserver whose URL is entered in Cluster Setup.

Settings:
  cluster settings (advanced_json, written into the hub's .env on deploy): matrix_enabled, matrix_server_name,
      matrix_port, matrix_registration_token -> MATRIX_ENABLED, MATRIX_SERVER_NAME, MATRIX_PORT,
      MATRIX_REGISTRATION_TOKEN in the hub container
  hub settings (hub_settings.json, read live): matrix_homeserver_url (another homeserver, "" the self-hosted one),
      matrix_user, matrix_password, matrix_access_token
The access token of a password login is kept in memory only. Passwords, tokens and the registration token are never logged.
"""
import os
import re
import threading
import time
import uuid
from datetime import datetime
from typing import Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote, urlparse

import requests

from .hub_settings import HubSettings

from app.common import get_logger
logger = get_logger()

API = "/_matrix/client/v3"
TIMEOUT = 15
DEFAULT_HOMESERVER = "http://matrix:6167"     # the self-hosted homeserver on the hub's compose network
DEFAULT_SERVER_NAME = "rueckgrat.local"
DEFAULT_PORT = 6167
DEFAULT_LIMIT = 20
MAX_LIMIT = 100
TOKEN_REJECTED = ("M_UNKNOWN_TOKEN", "M_MISSING_TOKEN")

SETTING_HOMESERVER = "matrix_homeserver_url"
SETTING_USER = "matrix_user"
SETTING_PASSWORD = "matrix_password"
SETTING_ACCESS_TOKEN = "matrix_access_token"
SETTING_ALLOWED_USERS = "matrix_allowed_users"

_MATRIX_USER_RE = re.compile(r"^@[^\s:]+:[^\s:]+$")


class MatrixError(Exception):
    """Matrix can not do what was asked; the message can be shown to the user"""


def _truthy(value) -> bool:
    return str(value or "").strip().lower() in ("true", "1", "yes", "on")


def parse_allowed_matrix_users(raw: str | Iterable[str] | None, *, strict: bool = True) -> Tuple[str, ...]:
    """parses comma/semicolon/newline-separated Matrix user IDs (@localpart:domain) into a deduplicated lowercase tuple."""
    if raw is None or raw == "":
        return ()
    if isinstance(raw, str):
        tokens = re.split(r"[,;\n\r]+", raw)
    else:
        tokens = list(raw)
    result: List[str] = []
    for item in tokens:
        token = str(item or "").strip().lower()
        if not token:
            continue
        if not _MATRIX_USER_RE.match(token):
            if strict:
                raise MatrixError(f"allowed_users contains an invalid Matrix user ID (expected @user:server): '{item}'")
            continue
        if token not in result:
            result.append(token)
    return tuple(result)


def format_allowed_matrix_users(raw: str | Iterable[str] | None) -> str:
    return ", ".join(parse_allowed_matrix_users(raw, strict=True))


class MatrixSettings:
    """the Matrix settings of the hub: the deployed self-hosted homeserver (environment) and the account the hub uses
    (hub settings). secrets are only told as set or not set"""

    def __init__(self, settings: Optional[HubSettings] = None, environ: Optional[Dict[str, str]] = None):
        self._settings = settings if settings is not None else HubSettings()
        self._environ = environ if environ is not None else os.environ

    def _env(self, key: str) -> str:
        return str(self._environ.get(key, "") or "").strip()

    def service_enabled(self) -> bool:
        """the self-hosted homeserver is deployed next to the hub"""
        return _truthy(self._env("MATRIX_ENABLED"))

    def server_name(self) -> str:
        return self._env("MATRIX_SERVER_NAME") or DEFAULT_SERVER_NAME

    def port(self) -> int:
        port = self._env("MATRIX_PORT")
        return int(port) if port.isdigit() else DEFAULT_PORT

    def registration_token(self) -> str:
        return self._env("MATRIX_REGISTRATION_TOKEN")

    def homeserver_override(self) -> str:
        return self._settings.get(SETTING_HOMESERVER).strip().rstrip("/")

    def homeserver_url(self) -> str:
        return self.homeserver_override() or DEFAULT_HOMESERVER

    def user(self) -> str:
        return self._settings.get(SETTING_USER).strip()

    def password(self) -> str:
        return self._settings.get(SETTING_PASSWORD)

    def access_token(self) -> str:
        return self._settings.get(SETTING_ACCESS_TOKEN).strip()

    def allowed_users(self) -> Tuple[str, ...]:
        return parse_allowed_matrix_users(self._settings.get(SETTING_ALLOWED_USERS), strict=False)

    def allowed_users_text(self) -> str:
        return ", ".join(self.allowed_users())

    def has_whitelist(self) -> bool:
        return bool(self.allowed_users())

    def is_allowed_user(self, user_id: str) -> bool:
        uid = str(user_id or "").strip().lower()
        return bool(uid and uid in self.allowed_users())

    def enabled(self) -> bool:
        """Matrix can be used: the self-hosted homeserver is deployed, or another homeserver is entered"""
        return self.service_enabled() or bool(self.homeserver_override())

    def configured(self) -> bool:
        return self.enabled() and bool(self.user() or self.access_token())

    def public(self) -> dict:
        """what Cluster Setup shows, without secrets"""
        return {
            "service_enabled": self.service_enabled(),
            "server_name": self.server_name(),
            "port": self.port(),
            "registration_token": self.registration_token(),
            "homeserver_url": self.homeserver_override(),
            "user": self.user(),
            "password_set": bool(self.password()),
            "access_token_set": bool(self.access_token()),
            "allowed_users": self.allowed_users_text(),
        }

    def save(self, values: dict) -> None:
        """stores the account settings that are given. a blank password or access token keeps the stored one,
        clear_password / clear_access_token remove it. MatrixError for a homeserver URL that is not http(s)"""
        if "homeserver_url" in values and values["homeserver_url"] is not None:
            url = str(values["homeserver_url"]).strip().rstrip("/")
            if url:
                parsed = urlparse(url if "://" in url else "http://" + url)
                if parsed.scheme not in ("http", "https") or not parsed.hostname:
                    raise MatrixError("the homeserver URL must be an http(s) URL")
                url = url if "://" in url else "http://" + url
            self._settings.set(SETTING_HOMESERVER, url)
        if "user" in values and values["user"] is not None:
            self._settings.set(SETTING_USER, str(values["user"]).strip())
        if values.get("clear_password"):
            self._settings.set(SETTING_PASSWORD, "")
        elif isinstance(values.get("password"), str) and values["password"] != "":
            self._settings.set(SETTING_PASSWORD, values["password"])
        if values.get("clear_access_token"):
            self._settings.set(SETTING_ACCESS_TOKEN, "")
        elif isinstance(values.get("access_token"), str) and values["access_token"].strip():
            self._settings.set(SETTING_ACCESS_TOKEN, values["access_token"].strip())
        if "allowed_users" in values and values["allowed_users"] is not None:
            self._settings.set(SETTING_ALLOWED_USERS, format_allowed_matrix_users(values["allowed_users"]))


class MatrixClient:
    """Matrix Client-Server API calls as the configured account. MatrixError when Matrix is off, not configured,
    unreachable or refuses"""

    _tokens: Dict[tuple, str] = {}      # (homeserver, user) -> access token of a password login, this process only
    _lock = threading.Lock()

    def __init__(self, settings: Optional[MatrixSettings] = None, http=requests, clock: Callable[[], float] = time.time):
        self._settings = settings if settings is not None else MatrixSettings()
        self._http = http
        self._clock = clock
        self._txn = 0
        self._me = ""

    def settings(self) -> MatrixSettings:
        return self._settings

    # ------------------------------------------------------------ HTTP

    def _url(self, path: str) -> str:
        return self._settings.homeserver_url() + path

    def _send(self, method: str, path: str, *, token: str = "", body=None, params=None, timeout: float = TIMEOUT):
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            response = self._http.request(method, self._url(path), headers=headers, json=body, params=params,
                                          timeout=timeout)
        except requests.RequestException as e:
            logger.info(f"matrix: homeserver not reachable ({type(e).__name__})")
            raise MatrixError(f"the Matrix homeserver {self._settings.homeserver_url()} can not be reached")
        try:
            data = response.json()
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        return response.status_code, data

    @staticmethod
    def _error(status: int, data: dict) -> MatrixError:
        reason = str(data.get("error") or "").strip() or f"HTTP {status}"
        return MatrixError(f"the Matrix homeserver refused: {reason}")

    def _check_ready(self) -> None:
        if not self._settings.enabled():
            raise MatrixError("Matrix is not enabled. Switch on the Matrix homeserver in Cluster Setup and deploy, "
                              "or enter the URL of a Matrix homeserver there")
        if not (self._settings.user() or self._settings.access_token()):
            raise MatrixError("Matrix has no account yet. Enter the Matrix user and its password (or an access token) "
                              "in Cluster Setup")

    def _require_whitelist(self) -> None:
        self._check_ready()
        if not self._settings.has_whitelist():
            raise MatrixError(
                "No whitelisted Matrix users are configured. "
                "Add allowed Matrix user IDs (e.g. @user:server) in Cluster Setup."
            )

    def _my_user_id(self) -> str:
        if not self._me:
            try:
                self.whoami()
            except MatrixError:
                pass
        return self._me.strip().lower()

    # ------------------------------------------------------------ login

    def _login(self) -> str:
        user, password = self._settings.user(), self._settings.password()
        if not user or not password:
            raise MatrixError("Matrix has no password for its user. Enter the password in Cluster Setup")
        status, data = self._send("POST", f"{API}/login", body={
            "type": "m.login.password",
            "identifier": {"type": "m.id.user", "user": user},
            "password": password,
            "initial_device_display_name": "Rueckgrat",
        })
        if status == 200 and data.get("access_token"):
            return str(data["access_token"])
        if status in (401, 403) and self._settings.registration_token() and not self._settings.homeserver_override():
            registered = self._register(user, password)
            if registered:
                return registered
        logger.info(f"matrix: login failed (HTTP {status}, {data.get('errcode', '')})")
        raise MatrixError("the Matrix login failed: " + (str(data.get("error") or f"HTTP {status}")))

    def _register(self, user: str, password: str) -> str:
        """registers the account on the self-hosted homeserver with its registration token, when it does not exist yet.
        "" when it could not be registered (e.g. the user exists and the password is wrong)"""
        localpart = user[1:].split(":", 1)[0] if user.startswith("@") else user.split(":", 1)[0]
        body = {"username": localpart, "password": password, "initial_device_display_name": "Rueckgrat"}
        status, data = self._send("POST", f"{API}/register", body=body)
        if status == 200 and data.get("access_token"):
            logger.info("matrix: account registered")
            return str(data["access_token"])
        session = (data.get("session") or "") if status == 401 else ""
        if not session:
            return ""
        body["auth"] = {"type": "m.login.registration_token", "token": self._settings.registration_token(),
                        "session": session}
        status, data = self._send("POST", f"{API}/register", body=body)
        if status == 200 and data.get("access_token"):
            logger.info("matrix: account registered")
            return str(data["access_token"])
        # a flow with more stages (dummy): finish them when the token stage was accepted
        session = (data.get("session") or "") if status == 401 else ""
        completed = {stage for flow in data.get("completed", []) for stage in [flow]} if session else set()
        if session and data.get("errcode") in (None, "") and "m.login.registration_token" in completed:
            body["auth"] = {"type": "m.login.dummy", "session": session}
            status, data = self._send("POST", f"{API}/register", body=body)
            if status == 200 and data.get("access_token"):
                logger.info("matrix: account registered")
                return str(data["access_token"])
        logger.info(f"matrix: account not registered (HTTP {status}, {data.get('errcode', '')})")
        return ""

    def _token(self, fresh: bool = False) -> str:
        configured = self._settings.access_token()
        if configured:
            return configured
        key = (self._settings.homeserver_url(), self._settings.user())
        with self._lock:
            cached = self._tokens.get(key)
        if cached and not fresh:
            return cached
        token = self._login()
        with self._lock:
            self._tokens[key] = token
        return token

    def _call(self, method: str, path: str, *, body=None, params=None, ok_statuses=(200,), timeout: float = TIMEOUT) -> dict:
        """an authenticated call; a rejected login token is replaced by a new login once"""
        self._check_ready()
        token = self._token()
        status, data = self._send(method, path, token=token, body=body, params=params, timeout=timeout)
        if status == 401 and data.get("errcode") in TOKEN_REJECTED and not self._settings.access_token():
            token = self._token(fresh=True)
            status, data = self._send(method, path, token=token, body=body, params=params, timeout=timeout)
        if status not in ok_statuses:
            raise self._error(status, data)
        return data

    # ------------------------------------------------------------ sync (#339 MatrixWatcher)

    def whoami(self) -> str:
        """the user id of the hub's Matrix account"""
        user_id = str(self._call("GET", f"{API}/account/whoami").get("user_id") or "")
        self._me = user_id
        return user_id

    def sync(self, since: str = "", timeout_ms: int = 0) -> dict:
        """/_matrix/client/v3/sync: without since the current state (timeout_ms 0: returns at once), with since only what
        happened after it, waiting up to timeout_ms for something new. the HTTP timeout covers the long poll"""
        params = {"timeout": int(timeout_ms)}
        if since:
            params["since"] = since
        return self._call("GET", f"{API}/sync", params=params, timeout=TIMEOUT + int(timeout_ms) / 1000)

    # ------------------------------------------------------------ rooms

    def joined_rooms(self) -> List[dict]:
        """the joined rooms: [{"room_id", "name", "alias"}]"""
        rooms = []
        for room_id in self._call("GET", f"{API}/joined_rooms").get("joined_rooms") or []:
            name = self._state(room_id, "m.room.name").get("name") or ""
            alias = self._state(room_id, "m.room.canonical_alias").get("alias") or ""
            if not name:
                name = self._member_name(room_id)
            rooms.append({"room_id": room_id, "name": str(name), "alias": str(alias)})
        return rooms

    def _state(self, room_id: str, event_type: str) -> dict:
        try:
            return self._call("GET", f"{API}/rooms/{quote(room_id, safe='')}/state/{event_type}")
        except MatrixError:
            return {}

    def _member_name(self, room_id: str) -> str:
        """a room without a name: the names of its other members"""
        try:
            members = self._call("GET", f"{API}/rooms/{quote(room_id, safe='')}/joined_members").get("joined") or {}
        except MatrixError:
            return ""
        me = self._me
        names = [str(info.get("display_name") or user) for user, info in members.items()
                 if user != me and isinstance(info, dict)]
        return ", ".join(names[:3])


    def resolve_room(self, room: str) -> str:
        """the room id of a room given as room id (!...), alias (#...), or name. MatrixError when none or several match"""
        text = str(room or "").strip()
        if not text:
            raise MatrixError("which room? give its name, alias or id")
        if text.startswith("!"):
            return text
        if text.startswith("#"):
            return self._resolve_alias(text)
        rooms = self.joined_rooms()
        lowered = text.lower()
        exact = [r for r in rooms if r["name"].lower() == lowered or r["alias"].lower() == lowered
                 or r["alias"].lower() == f"#{lowered}:{self._settings.server_name()}"]
        matches = exact or [r for r in rooms if lowered in r["name"].lower()]
        if len(matches) == 1:
            return matches[0]["room_id"]
        if len(matches) > 1:
            raise MatrixError(f"several rooms match '{text}': " + ", ".join(
                f"{r['name'] or r['room_id']} ({r['alias'] or r['room_id']})" for r in matches))
        if " " not in text:
            alias = text if ":" in text else f"#{text}:{self._settings.server_name()}"
            try:
                return self._resolve_alias(alias)
            except MatrixError:
                pass
        raise MatrixError(f"there is no joined room called '{text}'")

    def _resolve_alias(self, alias: str) -> str:
        data = self._call("GET", f"{API}/directory/room/{quote(alias, safe='')}")
        room_id = str(data.get("room_id") or "")
        if not room_id:
            raise MatrixError(f"there is no room with the alias {alias}")
        return room_id

    def _room_label(self, room_id: str) -> str:
        name = self._state(room_id, "m.room.name").get("name") or ""
        return str(name) or room_id

    # ------------------------------------------------------------ actions

    def status(self) -> dict:
        """{"homeserver", "reachable", "enabled", "configured", "user_id", "rooms", "error"}"""
        settings = self._settings
        result = {"homeserver": settings.homeserver_url(), "reachable": False, "enabled": settings.enabled(),
                  "configured": settings.configured(), "user_id": "", "rooms": 0, "error": ""}
        try:
            status, data = self._send("GET", "/_matrix/client/versions")
        except MatrixError as e:
            result["error"] = str(e)
            return result
        result["reachable"] = status == 200 and "versions" in data
        if not result["reachable"]:
            result["error"] = f"the Matrix homeserver answered HTTP {status}"
            return result
        if not settings.configured():
            return result
        try:
            who = self._call("GET", f"{API}/account/whoami")
            result["user_id"] = str(who.get("user_id") or "")
            self._me = result["user_id"]
            result["rooms"] = len(self._call("GET", f"{API}/joined_rooms").get("joined_rooms") or [])
        except MatrixError as e:
            result["error"] = str(e)
        return result

    def list_rooms(self) -> List[dict]:
        self._check_ready()
        try:
            self._me = str(self._call("GET", f"{API}/account/whoami").get("user_id") or "")
        except MatrixError:
            self._me = ""
        return self.joined_rooms()

    def read_messages(self, room: str, limit=DEFAULT_LIMIT) -> dict:
        """{"room_id", "room", "messages": [{"sender", "sender_name", "time", "body"}]} oldest first"""
        self._require_whitelist()
        try:
            count = int(limit) if limit not in (None, "") else DEFAULT_LIMIT
        except (TypeError, ValueError):
            raise MatrixError("limit must be a number")
        count = max(1, min(MAX_LIMIT, count))
        room_id = self.resolve_room(room)
        me = self._my_user_id()
        data = self._call("GET", f"{API}/rooms/{quote(room_id, safe='')}/messages",
                          params={"dir": "b", "limit": count * 3})
        names = {}
        try:
            names = self._call("GET", f"{API}/rooms/{quote(room_id, safe='')}/joined_members").get("joined") or {}
        except MatrixError:
            pass
        messages = []
        for event in data.get("chunk") or []:
            if not isinstance(event, dict) or event.get("type") != "m.room.message":
                continue
            content = event.get("content") or {}
            body = content.get("body")
            if not isinstance(body, str):
                continue
            sender = str(event.get("sender") or "")
            if sender.lower() != me and not self._settings.is_allowed_user(sender):
                continue
            info = names.get(sender) if isinstance(names.get(sender), dict) else {}
            stamp = event.get("origin_server_ts")
            when = datetime.fromtimestamp(stamp / 1000).strftime("%Y-%m-%d %H:%M") if isinstance(stamp, (int, float)) else ""
            messages.append({"sender": sender, "sender_name": str(info.get("display_name") or sender),
                             "time": when, "body": body})
            if len(messages) >= count:
                break
        messages.reverse()
        return {"room_id": room_id, "room": self._room_label(room_id), "messages": messages}

    def send_message(self, room: str, text: str) -> dict:
        self._require_whitelist()
        text = str(text or "")
        if not text.strip():
            raise MatrixError("there is no message to send")
        room_id = self.resolve_room(room)
        me = self._my_user_id()
        joined = self._call("GET", f"{API}/rooms/{quote(room_id, safe='')}/joined_members").get("joined") or {}
        disallowed = [u for u in joined if str(u).strip().lower() != me and not self._settings.is_allowed_user(str(u))]
        if disallowed:
            raise MatrixError(
                f"Cannot send to room '{room}': non-whitelisted member(s) present: {', '.join(disallowed)}"
            )
        self._txn += 1
        txn = f"rueckgrat-{int(self._clock() * 1000)}-{uuid.uuid4().hex[:8]}"
        data = self._call("PUT", f"{API}/rooms/{quote(room_id, safe='')}/send/m.room.message/{txn}",
                          body={"msgtype": "m.text", "body": text})
        return {"room_id": room_id, "room": self._room_label(room_id), "event_id": str(data.get("event_id") or "")}

    def create_room(self, name: str, invite=None, is_direct: bool = False) -> dict:
        self._require_whitelist()
        name = str(name or "").strip()
        invited = self._user_ids(invite)
        if not name and not (is_direct and invited):
            raise MatrixError("the new room needs a name")
        disallowed = [u for u in invited if not self._settings.is_allowed_user(u)]
        if disallowed:
            raise MatrixError("Cannot invite non-whitelisted Matrix user(s): " + ", ".join(disallowed))
        body: dict = {"preset": "trusted_private_chat" if is_direct else "private_chat", "is_direct": bool(is_direct)}
        if name:
            body["name"] = name
        if invited:
            body["invite"] = invited
        data = self._call("POST", f"{API}/createRoom", body=body)
        room_id = str(data.get("room_id") or "")
        return {"room_id": room_id, "room": name or room_id, "invited": invited}

    def join_room(self, room: str) -> dict:
        self._require_whitelist()
        text = str(room or "").strip()
        if not text:
            raise MatrixError("which room? give its alias or id")
        if not text.startswith(("!", "#")):
            text = text if ":" in text else f"#{text}:{self._settings.server_name()}"
        data = self._call("POST", f"{API}/join/{quote(text, safe='')}", body={})
        room_id = str(data.get("room_id") or "")
        return {"room_id": room_id, "room": self._room_label(room_id) if room_id else text}

    def invite_user(self, room: str, user_id: str) -> dict:
        self._require_whitelist()
        invited = self._user_ids(user_id)
        if len(invited) != 1:
            raise MatrixError("give one Matrix user id to invite, like @name:server")
        if not self._settings.is_allowed_user(invited[0]):
            raise MatrixError(f"Cannot invite '{invited[0]}': user is not in the Matrix whitelist.")
        room_id = self.resolve_room(room)
        self._call("POST", f"{API}/rooms/{quote(room_id, safe='')}/invite", body={"user_id": invited[0]})
        return {"room_id": room_id, "room": self._room_label(room_id), "user_id": invited[0]}

    def _user_ids(self, users) -> List[str]:
        if users is None or users == "":
            return []
        if isinstance(users, str):
            users = [part for part in users.replace(";", ",").split(",")]
        if not isinstance(users, (list, tuple)):
            raise MatrixError("invite must be a Matrix user id or a list of them")
        result = []
        for user in users:
            text = str(user or "").strip()
            if not text:
                continue
            if not text.startswith("@"):
                text = "@" + text
            if ":" not in text:
                text = f"{text}:{self._settings.server_name()}"
            if text not in result:
                result.append(text)
        return result
