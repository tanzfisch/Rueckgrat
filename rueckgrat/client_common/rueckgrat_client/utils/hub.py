from ..common.i18n import get_language
import os
import sys
import socket
import platform
import time
import requests
import asyncio
import json
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from rueckgrat_client.common import get_logger, Utils, API_VERSION, API_MIN, DownloadQueue, ChatRequest, GetMessagesRequest, WebSocketClient
from .hub_trust import HubTrust
logger = get_logger()

def device_timezone() -> str:
    """this device's IANA timezone, e.g. Pacific/Auckland: TZ, /etc/timezone or the /etc/localtime link (linux, macos),
    else the current utc offset as Etc/GMT-13 (windows, android). the hub uses it while the user has not chosen one"""
    name = os.environ.get("TZ", "").lstrip(":")
    if not name:
        try:
            name = Path("/etc/timezone").read_text().strip()
        except OSError:
            pass
    if not name and os.path.islink("/etc/localtime"):
        name = os.path.realpath("/etc/localtime").partition("zoneinfo/")[2]
    if not name:
        offset = datetime.now().astimezone().utcoffset()
        hours, rest = divmod(int(offset.total_seconds()) if offset else 0, 3600)
        if not rest:
            name = f"Etc/GMT{-hours:+d}" if hours else "UTC"     # Etc/GMT-13 is UTC+13
    return name

class Hub:
    user_id = -1
    user_name = ""
    access_token = ""
    refresh_token = ""
    token_time = 0.0    # time.time() of the access token (wall clock, it counts while the phone sleeps), it is refreshed before the hub's 60 minutes run out
    nsfw_allowed = False
    cameras_allowed = False         # #273 the hub's answer at login: may the user watch the cameras (surveillance_allowed includes it)
    surveillance_allowed = False    # #273 may the user use the surveillance tool
    surveillance_manage_allowed = False    # COD-95 may the user change the surveillance (cameras, settings, people, groups, events)
    download_queue = DownloadQueue()
    ws_task = None
    websocket_client = None
    _last_health: Optional[str] = None
    capabilities: Optional[dict] = None    # the hub's at the last heartbeat (check_health), see Capabilities
    expected: Optional[list] = None        # the capabilities the system is set up for, same heartbeat
    _api: Optional[int] = None             # the hub's api number at the last heartbeat, 0: it reports none. None: no answer yet
    _hub_version = ""                      # the hub's release at the last heartbeat, "" without
    # compatibility(): the api number of the hub against this chat's API_MIN..API_VERSION
    UNKNOWN, COMPATIBLE, LEGACY, TOO_OLD, TOO_NEW = "unknown", "ok", "legacy", "too old", "too new"
    _refresh_lock: Optional[asyncio.Lock] = None
    _session_handlers: list[Callable[[bool], None]] = []
    _trust: Optional[HubTrust] = None
    server_cert = ""
    _switch_handlers: list[Callable[[], None]] = []
    _app = ""       # which app this is (chat, surveillance), told to the hub on the websocket handshake

    @classmethod
    def init(cls, config, app: str = ""):
        cls.config = config
        cls._app = app
        # retry often, so the app is connected (and the banner green) right when the hub is back. one client for every
        # hub: the handlers registered on it stay when the network settings switch to another hub (#251)
        cls.websocket_client = WebSocketClient("", None, max_retry_delay=2)
        cls._use_address()

    @classmethod
    def _use_address(cls):
        """the hub at the config's host and port: its urls, which certificate is trusted for it (#251 the pin of a LAN
        hub, the public CAs for cloudflare, see HubTrust) and what requests and the websocket use"""
        cls.url = f"https://{cls.config.host}:{cls.config.port}"
        cls.uri = f"wss://{cls.config.host}:{cls.config.port}/ws"
        cls._trust = HubTrust.for_hub(cls.config.host, cls.config.port, cls.config.data_dir())
        cls.websocket_client.uri = cls.uri
        cls.websocket_client.set_extra_headers(cls._client_headers())
        cls._use_ca_file()

        logger.info(f"hub: {cls.url}")
        logger.info(f"hub ws: {cls.uri}")
        logger.info(f"hub cert: {cls.server_cert}")

    @classmethod
    def _client_headers(cls) -> dict:
        """the one identifying string of this app, sent on the websocket handshake so the hub Dashboard can list the
        clients online. the hub stores and shows it as it is. an app that does not say which it is sends nothing"""
        if not cls._app:
            return {}
        return {"X-Rueckgrat-Client": cls._header_value(cls.client_ident())}

    @classmethod
    def client_ident(cls) -> str:
        """e.g. "Chat 0.58.0 | Linux (Debian 13) | devbox": the app, its release, the platform and the hostname"""
        # the release like the Credits settings show it: changelog.md in the checkout, or in assets/ of the packaged app
        here = Path(__file__).resolve()
        repo_root = here.parents[4] if len(here.parents) > 4 else None
        version = Utils.release_version(repo_root, Path(os.getenv("FLET_ASSETS_DIR") or "assets"))
        names = {"chat": "Chat", "surveillance": "Surveillance"}
        parts = [names.get(cls._app, cls._app) + ("" if version == "unknown" else " " + version), cls._platform_text()]
        host = cls._hostname()
        if host:
            parts.append(host)
        return " | ".join(parts)

    @classmethod
    def _platform_text(cls) -> str:
        """the OS this app runs on, e.g. "Linux (Debian 13)", "Windows 11", "macOS 15.2", "Android 14"""
        if sys.platform == "android" or hasattr(sys, "getandroidapilevel"):
            release = platform.release()
            return "Android" + (" " + release if release and release[0].isdigit() else "")
        if sys.platform.startswith("linux"):
            try:
                info = platform.freedesktop_os_release()
            except OSError:
                return "Linux"
            name = (info.get("NAME") or "").replace(" GNU/Linux", "").replace(" Linux", "").strip()
            version = (info.get("VERSION_ID") or "").strip()
            detail = " ".join(x for x in (name, version) if x)
            return f"Linux ({detail})" if detail else "Linux"
        if sys.platform == "win32":
            return "Windows " + platform.release()
        if sys.platform == "darwin":
            version = platform.mac_ver()[0]
            return "macOS" + (" " + version if version else "")
        if sys.platform == "ios":
            return "iOS"
        return platform.system() or sys.platform

    @staticmethod
    def _hostname() -> str:
        try:
            return socket.gethostname().strip()
        except OSError:
            return ""

    @staticmethod
    def _header_value(text: str) -> str:
        """a header carries latin-1 only, and no line breaks"""
        text = " ".join(text.split())
        return text.encode("latin-1", "replace").decode("latin-1")


    @classmethod
    async def switch_hub(cls) -> bool:
        """#251 the network settings were saved: another host or port is used right away, no restart. the session is the
        old hub's, it is logged out there (best effort) and dropped. the old hub's pin stays, the new hub's certificate
        is checked like at a start (see register_hub_switch). False: the same hub, nothing changes"""
        cls.config.reload()     # the settings page saved with its own config
        if f"https://{cls.config.host}:{cls.config.port}" == cls.url:
            return False
        logger.info(f"switching from the hub {cls.url}")
        if cls.access_token or cls.has_stored_session():
            await cls.logout()
        else:
            await cls.close_connection()
        cls._last_health = None
        cls._api, cls._hub_version = None, ""
        cls._use_address()
        for cb in list(cls._switch_handlers):
            try:
                cb()
            except Exception as e:
                logger.error(f"hub switch handler {cb!r} failed: {e!r}")
        return True

    @classmethod
    def register_hub_switch(cls, callback: Callable[[], None]):
        """callback() once switch_hub uses another hub: its certificate is not checked yet (hub_trust().pending())"""
        cls._switch_handlers.append(callback)

    @classmethod
    def hub_trust(cls) -> HubTrust:
        """the hub's certificate state (key, fingerprints, error), changed only through the methods below"""
        return cls._trust

    @classmethod
    def check_trust(cls) -> str:
        """#251 checks the hub's certificate (blocking, a TLS handshake), see HubTrust.check. UNKNOWN: ask the user,
        then trust_certificate() or decline_certificate()"""
        state = cls._trust.check()
        cls._use_ca_file()
        return state

    @classmethod
    def trust_certificate(cls) -> bool:
        """the user trusts the certificate the hub showed (trust on first use): pinned for this hub"""
        accepted = cls._trust.accept()
        cls._use_ca_file()
        return accepted

    @classmethod
    def decline_certificate(cls):
        cls._trust.decline()

    @classmethod
    def forget_certificate(cls) -> bool:
        """drops this hub's pin, the next check asks again. the other hubs' pins stay"""
        forgotten = cls._trust.forget()
        cls._use_ca_file()
        return forgotten

    @classmethod
    def _use_ca_file(cls):
        cls.server_cert = cls._trust.ca_file()
        if cls.websocket_client:
            cls.websocket_client.server_cert = cls.server_cert   # read on every (re)connect

    @classmethod
    def get_user_name(cls):
        return cls.user_name

    @classmethod
    def shutdown(cls):
        cls.download_queue.stop()

    @classmethod
    def download_file(cls, image_path: str, download_path: str, max_retry: int = 5, callback=None):
        url = f"{cls.url}/downloads/{image_path}"
        cls.download(url, download_path, max_retry=max_retry, callback=callback)

    @classmethod
    def download(cls, url: str, download_path: str, asynchronous: bool = True, callback=None, max_retry: int = 5, force_download: bool=False):
        if asynchronous:
            cls.download_queue.add(
                url=url, 
                download_path=download_path, 
                access_token=cls.access_token, 
                server_cert=cls.server_cert, 
                max_retry=max_retry,
                force_download=force_download,
                callback=callback)
        else:
            cls.download_queue.download(
                url=url, 
                download_path=download_path, 
                access_token=cls.access_token, 
                server_cert=cls.server_cert, 
                force_download=force_download
            )

    @classmethod
    def camera_access(cls) -> bool:
        """#273 the user may use the cameras (the hub says no to the others, the apps do not offer them)"""
        return cls.cameras_allowed or cls.surveillance_allowed

    @classmethod
    def _on_login_success(cls, token: str):
        cls.ws_task = asyncio.create_task(cls._start_websocket(token))

    @classmethod
    def _set_session(cls, data: dict):
        """takes the tokens of /login or /refresh and stores the refresh token, so a restart stays logged in"""
        cls.access_token = data.get("access_token", "")
        cls.refresh_token = data.get("refresh_token", "")
        cls.token_time = time.time()
        cls.user_id = data.get("user_id", -1)
        cls.user_name = data.get("user_name", cls.user_name)
        cls.nsfw_allowed = bool(data.get("nsfw_allowed", False))
        cls.cameras_allowed = bool(data.get("cameras_allowed", False))
        cls.surveillance_allowed = bool(data.get("surveillance_allowed", False))
        cls.surveillance_manage_allowed = bool(data.get("surveillance_manage_allowed", False))
        cls.config.refresh_token = cls.refresh_token
        cls._notify_session(True)

    @classmethod
    def register_session_change(cls, callback: Callable[[bool], None]):
        """callback(True) after a login or session refresh, callback(False) on logout"""
        cls._session_handlers.append(callback)

    @classmethod
    def _notify_session(cls, logged_in: bool):
        for cb in list(cls._session_handlers):
            try:
                cb(logged_in)
            except Exception as e:
                logger.error(f"session handler {cb!r} failed: {e!r}")

    @classmethod
    def has_stored_session(cls) -> bool:
        cls.refresh_token = cls.refresh_token or cls.config.refresh_token
        return bool(cls.refresh_token)

    @classmethod
    async def refresh_session(cls) -> bool | None:
        """new tokens for the stored refresh token. True: logged in, False: no session or the hub refused it
        (the stored one is dropped), None: hub not reachable, keep the session and try again later"""
        if not cls.has_stored_session():
            return False
        if cls.is_blocked():
            return None     # keep the session until the hub fits again
        # one refresh at a time: each refresh token works once (the hub rotates it), a second request with the
        # same token would be refused. whoever waited gets the result of the refresh before it
        if cls._refresh_lock is None:
            cls._refresh_lock = asyncio.Lock()
        token = cls.refresh_token
        async with cls._refresh_lock:
            if cls.refresh_token != token:
                return bool(cls.refresh_token)
            return await cls._refresh_session()

    @classmethod
    async def _refresh_session(cls) -> bool | None:
        try:
            response = await asyncio.to_thread(requests.post, f"{cls.url}/refresh",
                                               json={"refresh_token": cls.refresh_token, "timezone": device_timezone()},
                                               timeout=10, verify=cls.server_cert)
        except Exception as e:
            logger.error(f"failed to refresh the session {repr(e)}")
            return None
        if response.status_code == 200:
            cls._set_session(response.json())
            cls.websocket_client.start(cls.access_token)   # same user: running, the next reconnect uses the new token
            return True
        logger.error(f"refresh session - {response.status_code} {response.reason}")
        if response.status_code == 401:
            cls.refresh_token = ""
            cls.config.refresh_token = ""
            return False
        return None

    @classmethod
    async def stop_websocket(cls):
        if cls.ws_task:
            cls.ws_task.cancel()
            try:
                await cls.ws_task
            except asyncio.CancelledError:
                pass

    @classmethod
    async def close_connection(cls):
        """stops the websocket and its supervisor (no reconnects)"""
        await cls.stop_websocket()
        if cls.websocket_client:
            await cls.websocket_client.close()

    @classmethod
    async def logout(cls):
        """
        Revokes the session on the hub (best effort: unreachable or an expired access token
        still logs out here), forgets it and closes the websocket.
        """
        if cls.refresh_token and cls.access_token:
            try:
                response = await asyncio.to_thread(requests.post, f"{cls.url}/logout", json={"refresh_token": cls.refresh_token},
                                                   headers={"Authorization": f"Bearer {cls.access_token}"},
                                                   timeout=5, verify=cls.server_cert)
                if response.status_code != 200:
                    logger.debug(f"logout on the hub - {response.status_code} {response.reason}")
            except Exception as e:
                logger.debug(f"logout on the hub failed {repr(e)}")
        await cls.close_connection()

        logger.info(f"logged out {cls.user_name} id:{cls.user_id}")
    
        cls.access_token = ""
        cls.refresh_token = ""
        cls.config.refresh_token = ""
        cls.user_id = -1
        cls.user_name = ""
        cls.nsfw_allowed = False
        cls.cameras_allowed = cls.surveillance_allowed = cls.surveillance_manage_allowed = False
        cls._notify_session(False)

    @classmethod
    async def _start_websocket(cls, token: str):
        # supervised: reconnects after drops. a second login replaces the old token's supervisor
        if cls.is_blocked():
            return
        await cls.websocket_client.close()
        cls.websocket_client.start(token)

    @classmethod
    async def check_connection(cls) -> bool:
        """see WebSocketClient.check_alive, e.g. when the app comes back from the background"""
        return await cls.websocket_client.check_alive()

    @classmethod
    def register_connection_state(cls, callback: Callable[[str], None]):
        """see WebSocketClient.register_state_change"""
        cls.websocket_client.register_state_change(callback)

    @classmethod
    def unregister_connection_state(cls, callback: Callable[[str], None]):
        cls.websocket_client.unregister_state_change(callback)

    @classmethod
    def unregister_incomming_message(cls, callback: Callable[[dict], None]):
        cls.websocket_client.unregister_incomming_message(callback)

    @classmethod
    def register_incomming_message(cls, callback: Callable[[dict], None]):
        cls.websocket_client.register_incomming_message(callback)

    @classmethod
    def chat(cls, contact_id: int, conversation_id: int, role: str, user_role_name: str, content: str, temperature: float, poll_answer: dict | None = None) -> bool:
        chat_request = ChatRequest(
            contact_id=contact_id,
            conversation_id=conversation_id,
            role=role,
            name=user_role_name,
            content=content,
            temperature=temperature,
            poll_answer=poll_answer,
            language=get_language(),
        )
        payload = {"chat": chat_request.model_dump()}
        return cls.websocket_client.send_message(json.dumps(payload))

    @classmethod
    def translate(cls, from_language: str, to_language: str, text: str, request_id: str) -> bool:
        """translator mode: the hub answers with {"translate": {request_id, ..., translation or error}}"""
        payload = {"translate": {"from_language": from_language, "to_language": to_language, "text": text, "request_id": request_id}}
        return cls.websocket_client.send_message(json.dumps(payload))

    @classmethod
    def generate_image(cls, prompt: str, request_id: str, negative_prompt: str = "",
                       width: int | None = None, height: int | None = None, quality: str | None = None,
                       batch: int = 1, seed: int | None = None, steps: int | None = None) -> bool:
        """image tool: the hub answers with {"generated_image": {request_id, prompt, filename, image_path or error}}.
        an empty negative prompt: the hub uses its default"""
        payload = {"generate_image": {"prompt": prompt, "request_id": request_id, "negative_prompt": negative_prompt,
                            "width": width, "height": height, "quality": quality, "batch": batch, "seed": seed,
                            **({"steps": steps} if steps else {})}}
        return cls.websocket_client.send_message(json.dumps(payload))

    @classmethod
    def enhance_image_prompt(cls, prompt: str, negative_prompt: str = "") -> tuple[str, str] | None:
        """#267 the enhance button of the image page: the hub rewrites the prompt with the llm (quality, lighting,
        english) and returns (positive_prompt, negative_prompt) to show in place, None when it failed"""
        url = f"{cls.url}/enhance-image-prompt"
        try:
            response = requests.post(
                url,
                headers={"Authorization": f"Bearer {cls.access_token}"},
                json={"prompt": prompt, "negative_prompt": negative_prompt},
                timeout=60,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                data = response.json()
                return data.get("positive_prompt", ""), data.get("negative_prompt", "")
            logger.error(f"enhance_image_prompt - {response.status_code} {response.reason}")
            if response.status_code == 401:
                cls.access_token = ""
        except Exception as e:
            logger.error(f"failed to enhance_image_prompt {repr(e)}")
        return None

    @classmethod
    def cancel_job(cls, job_id: str) -> bool:
        """#152 the cancel button of a background job: the hub stops it and answers with a job_update state cancelled"""
        payload = {"cancel_job": {"job_id": job_id}}
        return cls.websocket_client.send_message(json.dumps(payload))

    @classmethod
    def get_jobs(cls) -> bool:
        """#215 the Backroom: the hub answers with {"jobs": {"items": [job_update, ...]}} (it also sends it on connect)"""
        return cls.websocket_client.send_message(json.dumps({"get_jobs": {}}))

    @classmethod
    def watch_protocol(cls, job_id: str, after_seq: int = 0) -> bool:
        """#215 the hub sends the protocol's lines after after_seq as {"protocol_lines": {job_id, lines, plan}}, then the
        new ones as they come, until unwatch_protocol. {"protocol_error": {job_id}}: the user has no such protocol"""
        return cls.websocket_client.send_message(json.dumps({"watch_protocol": {"job_id": job_id, "after_seq": after_seq}}))

    @classmethod
    def unwatch_protocol(cls, job_id: str) -> bool:
        return cls.websocket_client.send_message(json.dumps({"unwatch_protocol": {"job_id": job_id}}))

    @classmethod
    def get_protocol_output(cls, job_id: str, ref: str) -> bool:
        """#215 a long text of a protocol line (its data.out ref): {"protocol_output": {job_id, ref, kind, text}}"""
        return cls.websocket_client.send_message(json.dumps({"get_protocol_output": {"job_id": job_id, "ref": ref}}))

    @classmethod
    def contact_opened(cls, contact_id: int, conversation_id: int) -> bool:
        """#167 the user opened this contact's conversation: a held surprise message is posted if there is one"""
        return cls.websocket_client.send_message(json.dumps({"contact_opened": {"contact_id": contact_id, "conversation_id": conversation_id}}))

    @classmethod
    def contact_closed(cls, contact_id: int) -> bool:
        """#167 the user left this contact's conversation"""
        return cls.websocket_client.send_message(json.dumps({"contact_closed": {"contact_id": contact_id}}))

    @classmethod
    def typing(cls, contact_id: int, conversation_id: int) -> bool:
        """#167 the user started typing: a still-held reach-out is dropped"""
        return cls.websocket_client.send_message(json.dumps({"typing": {"contact_id": contact_id, "conversation_id": conversation_id}}))

    @classmethod
    def generate(cls, prompt: dict) -> bool:
        payload = {"generate": prompt}
        return cls.websocket_client.send_message(json.dumps(payload))

    @classmethod
    def check_health(cls):
        """returns True when everything is up. only logs when the state changes. keeps the hub's capabilities (what can be
        used now) in capabilities and its api and release for compatibility(). not reachable: the last ones stay"""
        url = f"{cls.url}/health"
        try:
            response = requests.get(url, timeout=30, verify=cls.server_cert)
            if response.status_code == 200:
                data = response.json()
                status = data.get("status", "error")
                message = data.get("message", "")
                cls.capabilities = data.get("capabilities", cls.capabilities)
                cls.expected = data.get("expected", cls.expected)
                api = data.get("api", 0)      # an older hub reports none
                cls._api = api if isinstance(api, int) else 0
                cls._hub_version = str(data.get("version", ""))
            else:
                status, message = "unreachable", f"http {response.status_code}"
        except Exception as e:
            status, message = "unreachable", repr(e)

        if status != cls._last_health:
            if status == "ok":
                pass  # success is silent
            elif status == "degraded":
                logger.warning(f"some nodes not connected: {message}")
            elif status == "unreachable":
                logger.error(f"hub not reachable: {message}")
            else:
                logger.error(f"system unhealthy: {message}")
            cls._last_health = status

        return status == "ok"

    @classmethod
    def hub_api(cls) -> Optional[int]:
        return cls._api

    @classmethod
    def hub_version(cls) -> str:
        return cls._hub_version

    @classmethod
    def compatibility(cls) -> str:
        """whether this chat speaks the hub's api (its last heartbeat): COMPATIBLE, LEGACY (an older hub reports no api,
        only a warning), TOO_OLD / TOO_NEW (the hub's api is outside API_MIN..API_VERSION, see is_blocked), UNKNOWN (no answer yet)"""
        if cls._api is None:
            return cls.UNKNOWN
        if cls._api == 0:
            return cls.LEGACY
        if cls._api < API_MIN:
            return cls.TOO_OLD
        if cls._api > API_VERSION:
            return cls.TOO_NEW
        return cls.COMPATIBLE

    @classmethod
    def is_blocked(cls) -> bool:
        """a hub that is too old or too new: no login, no websocket (a stored session waits)"""
        return cls.compatibility() in (cls.TOO_OLD, cls.TOO_NEW)

    @classmethod
    def get_users(cls):
        url = f"{cls.url}/users"

        try:
            response = requests.get(
                url,
                timeout=10,
                verify=cls.server_cert,
            )

            if response.status_code == 200:
                data = response.json()
                return data.get("users", [])
            else:
                logger.error(f"get users - {response.status_code} {response.reason}")

        except Exception as e:
            logger.error(f"failed to get_users {repr(e)}")

        return []

    @classmethod
    def get_user_data(cls):
        url = f"{cls.url}/users/me"

        try:
            response = requests.get(
                url,
                json={
                    "user_id": cls.user_id
                },                  
                headers = {
                    "Authorization": f"Bearer {cls.access_token}"
                },   
                timeout=10,
                verify=cls.server_cert,
            )

            if response.status_code == 200:
                data = response.json()

                user_data = data.get("user_data", None)
                if not user_data:
                    return user_data

                if user_data.get("profile"):
                    profile = json.loads(user_data["profile"])
                    user_data.pop("profile")
                    user_data["profile"] = profile

                return user_data
            else:
                logger.error(f"failed to get user data - {response.status_code} {response.reason}")

        except Exception as e:
            logger.error(f"failed to get user data {repr(e)}")

        return {} 
    
    @classmethod
    def update_user_data(cls, data: dict):
        url = f"{cls.url}/users/me"

        try:
            response = requests.patch(
                url,
                json={
                    "user_id": cls.user_id,
                    "user_data": data
                },                 
                headers = {
                    "Authorization": f"Bearer {cls.access_token}",
                    "Content-Type": "application/json"
                },                                
                timeout=10,
                verify=cls.server_cert,
            )

            if response.status_code in (200, 204):
                return True
            else:
                logger.error(f"failed to update user data {response.status_code} {response.reason}")
                return False

        except Exception as e:
            logger.error(f"failed to update user data {repr(e)}")
            return False    

    @classmethod
    def get_contacts(cls) -> list | None:
        """None if the hub could not be asked, Hub.access_token is cleared when the session expired"""
        url = f"{cls.url}/contacts"

        try:
            response = requests.get(
                url,
                headers = {
                    "Authorization": f"Bearer {cls.access_token}"
                },   
                timeout=10,
                verify=cls.server_cert,
            )

            if response.status_code == 200:
                data = response.json()
                return data.get("contacts", [])
            logger.error(f"get contacts - {response.status_code} {response.reason}")
            if response.status_code == 401:
                cls.access_token = ""

        except Exception as e:
            logger.error(f"failed to get_contacts {repr(e)}")

        return None

    @classmethod
    def create_contact(cls) -> int:
        url = f"{cls.url}/contacts"

        try:
            response = requests.post(
                url,
                headers = {
                    "Authorization": f"Bearer {cls.access_token}"
                },                
                timeout=10,
                verify=cls.server_cert,
            )

            if response.status_code == 200:                
                data = response.json()
                return data.get("contact_id", -1)
            else:
                logger.error(f"create contact - {response.status_code} {response.reason}")

        except Exception as e:
            logger.error(f"failed to create_contact {repr(e)}")

        return -1    
    
    @classmethod
    def update_contact(cls, contact_id: int, data: dict):
        url = f"{cls.url}/contacts/{contact_id}"

        try:
            response = requests.patch(
                url,
                json={
                    "contact_data": data
                },                 
                headers = {
                    "Authorization": f"Bearer {cls.access_token}",
                    "Content-Type": "application/json"
                },                                
                timeout=10,
                verify=cls.server_cert,
            )

            if response.status_code in (200, 204):
                return True
            else:
                logger.error(f"failed to update contact: {response.status_code} {response.reason}")
                return False

        except Exception as e:
            logger.error(f"failed to update_contact {repr(e)}")
            return False

    @classmethod
    def get_generated_images(cls) -> list | None:
        """the latest prompts of the image tool of this user, oldest first, [{id, prompt, request_id, status, file_name, created_at}]
        with status pending (file_name None), done or failed.
        None if the hub could not be asked"""
        try:
            response = requests.get(
                f"{cls.url}/generated-images",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return response.json().get("images", [])
            logger.error(f"get generated images - {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to get_generated_images {repr(e)}")
        return None

    @classmethod
    def get_gallery(cls, offset: int = 0, limit: int = 60) -> dict | None:
        """one page of all images of this user, newest first: {images: [{file_key, contact_id, contact_name,
        conversation_id, created_at}], next_offset (None on the last page)}. None if the hub could not be asked"""
        try:
            response = requests.get(
                f"{cls.url}/gallery",
                params={"offset": offset, "limit": limit},
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return response.json()
            logger.error(f"failed to get gallery {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to get_gallery {repr(e)}")
        return None

    @classmethod
    def get_image_generation(cls, file_key: str) -> dict | None:
        """#249 everything that went into one image (GET /images/{file_key}/generation): the image request without its
        output, {positive_prompt, negative_prompt, seed, width, height, steps, cfg, model, reference_image_key (only
        with a face reference)}. {} if the hub has none for it (404: not the user's image, or not generated, e.g. an
        upload). None if the hub could not be asked"""
        try:
            response = requests.get(
                f"{cls.url}/images/{file_key}/generation",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return response.json().get("generation") or {}
            if response.status_code == 404:
                return {}
            logger.error(f"get image generation - {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to get_image_generation {repr(e)}")
        return None

    @classmethod
    def _json(cls, send, path: str, timeout: float = 10, **kwargs):
        """the hub's json answer of path, None on an error"""
        try:
            response = send(
                f"{cls.url}{path}",
                headers=cls.auth_headers(),
                timeout=timeout,
                verify=cls.server_cert,
                **kwargs,
            )
            if response.status_code == 200:
                return response.json()
            logger.error(f"{path} - {response.status_code} {response.reason}")
            if response.status_code == 401:     # the token ran out or the hub logged the user out: the apps' refresh finds out which
                cls.access_token = ""
        except Exception as e:
            logger.error(f"failed to reach {path} {repr(e)}")
        return None

    @classmethod
    def auth_headers(cls) -> dict:
        """what a request to the hub authenticates with, e.g. a player that opens a hub url itself (CameraTile)"""
        return {"Authorization": f"Bearer {cls.access_token}"}

    @classmethod
    def _transcripts(cls, send, route: str = "", timeout: float = 10, **kwargs):
        """#198 the hub's json answer of /transcripts{route}, None on an error"""
        return cls._json(send, f"/transcripts{route}", timeout, **kwargs)

    @classmethod
    def get_cameras(cls) -> tuple[list | None, bool]:
        """#273 the user's cameras [{id, name, label, host, vendor, model, found_by, status, has_login, last_seen, streams:
        [{kind, codec, width, height}]}] (None on an error) and whether the hub's camera relay is there now"""
        data = cls._json(requests.get, "/cameras")
        return (data.get("cameras", []), bool(data.get("available"))) if data else (None, False)

    @classmethod
    def scan_cameras(cls) -> list | None:
        """#273 the hub's camera relay looks for cameras now (all its discoverers): the user's cameras afterwards, None on an error. slow"""
        data = cls._json(requests.post, "/cameras/scan", timeout=180)
        return data.get("cameras", []) if data else None

    @classmethod
    def update_camera(cls, camera_id: int, **changes) -> dict | None:
        """#273 changes: label, username, password (None or left out: unchanged). the camera afterwards, None on an error"""
        data = cls._json(requests.patch, f"/cameras/{camera_id}", timeout=120, json=changes)
        return data.get("camera") if data else None

    @classmethod
    def update_camera_settings(cls, camera_id: int, **settings) -> dict | None:
        """#273 the camera's settings (the hub's names: feed_interrupted_enabled, _grace_seconds, _black_threshold,
        log_mode, <detector>_enabled, audio_enabled, <sound>_enabled, ignore_zones; the ones given). the camera
        afterwards, None on an error"""
        data = cls._json(requests.patch, f"/cameras/{camera_id}/settings", json=settings)
        return data.get("camera") if data else None

    @classmethod
    def resolve_camera(cls, camera_id: int) -> dict | None:
        """#273 the camera's streams looked up again, the camera afterwards or None"""
        data = cls._json(requests.post, f"/cameras/{camera_id}/resolve", timeout=120)
        return data.get("camera") if data else None

    @classmethod
    def delete_camera(cls, camera_id: int) -> bool:
        return cls._json(requests.delete, f"/cameras/{camera_id}") is not None

    @classmethod
    def get_camera_zoom(cls, camera_id: int) -> dict | None:
        """#309 whether the camera has an optical zoom and where it is: {"supported", "position"} (0.0 wide to 1.0 tele),
        None on an error"""
        return cls._json(requests.get, f"/cameras/{camera_id}/zoom", timeout=30)

    @classmethod
    def set_camera_zoom(cls, camera_id: int, direction: str | None = None, position: float | None = None) -> dict | None:
        """#309 moves the camera's optical zoom one step in or out (direction "in" / "out"), or to position (0.0 to 1.0):
        {"supported", "position"} afterwards, None on an error"""
        body = {k: v for k, v in (("direction", direction), ("position", position)) if v is not None}
        return cls._json(requests.post, f"/cameras/{camera_id}/zoom", timeout=30, json=body)

    @classmethod
    def camera_stream_url(cls, camera_id: int, kind: str = "sub") -> str:
        """#273 where the camera's main or sub stream plays as MP4 (with auth_headers, trusting server_cert)"""
        return f"{cls.url}/cameras/{camera_id}/stream?kind={kind}"

    @classmethod
    def camera_talk_uri(cls, camera_id: int) -> str:
        """#273 the websocket of push-to-talk to the camera's speaker (AudioStreamer, with access_token and server_cert)"""
        return f"{cls.uri}/cameras/{camera_id}/talk"

    @classmethod
    def get_camera_snapshot(cls, camera_id: int) -> bytes | None:
        """#273 one still image (jpeg) of the camera, None on an error"""
        try:
            response = requests.get(f"{cls.url}/cameras/{camera_id}/snapshot", headers=cls.auth_headers(), timeout=15,
                                    verify=cls.server_cert)
            if response.status_code == 200:
                return response.content
        except Exception as e:
            logger.debug(f"camera snapshot failed {repr(e)}")
        return None

    @classmethod
    def get_camera_events(cls, since: float, until: float, camera_id: int | None = None) -> list | None:
        """#273 what the camera detection saw between since and until (unix seconds), oldest first: [{id, camera_id, kind,
        started_at, ended_at, label, message, boxes, has_image, faces: [{id, box, score, name}]}], None on an error"""
        params = {"since": since, "until": until} | ({"camera_id": camera_id} if camera_id is not None else {})
        data = cls._json(requests.get, "/cameras/events", timeout=30, params=params)
        return data.get("events", []) if data else None

    @classmethod
    def get_camera_event_image(cls, event_id: int) -> bytes | None:
        """#273 the snapshot (jpeg) of an event, None on an error"""
        try:
            response = requests.get(f"{cls.url}/cameras/events/{event_id}/image", headers=cls.auth_headers(), timeout=15,
                                    verify=cls.server_cert)
            if response.status_code == 200:
                return response.content
        except Exception as e:
            logger.debug(f"camera event image failed {repr(e)}")
        return None

    @classmethod
    def delete_camera_event(cls, event_id: int) -> bool:
        """#273 deletes an event of the camera detection with its snapshot and clip, False on an error"""
        return cls._json(requests.delete, f"/cameras/events/{event_id}") is not None

    @classmethod
    def get_camera_event_frames(cls, event_id: int) -> list | None:
        """#273 the clip of an event, 5 frames a second (#302, before: one) from 5 s before its start to 5 s after its end: [{id, at}],
        oldest first, None on an error"""
        data = cls._json(requests.get, f"/cameras/events/{event_id}/frames")
        return data.get("frames", []) if data else None

    @classmethod
    def get_camera_event_frame(cls, event_id: int, frame_id: int) -> bytes | None:
        """#273 one frame (jpeg) of an event's clip, None on an error"""
        try:
            response = requests.get(f"{cls.url}/cameras/events/{event_id}/frames/{frame_id}", headers=cls.auth_headers(),
                                    timeout=15, verify=cls.server_cert)
            if response.status_code == 200:
                return response.content
        except Exception as e:
            logger.debug(f"camera event frame failed {repr(e)}")
        return None

    @classmethod
    def get_camera_event_audio(cls, event_id: int) -> bytes | None:
        """#301 the sound (wav) of an event's clip, it begins at the event's audio_at. None without one or on an error"""
        try:
            response = requests.get(f"{cls.url}/cameras/events/{event_id}/audio", headers=cls.auth_headers(),
                                    timeout=30, verify=cls.server_cert)
            if response.status_code == 200:
                return response.content
        except Exception as e:
            logger.debug(f"camera event audio failed {repr(e)}")
        return None

    @classmethod
    def get_camera_faces(cls) -> list | None:
        """#273 the people the camera detection knows [{id, name, group_id, group, samples, created_at}], None on an error"""
        data = cls._json(requests.get, "/cameras/faces")
        return data.get("faces", []) if data else None

    @classmethod
    def add_camera_face(cls, name: str, event_face_id: int, group_id: int | None = None, group: dict | None = None) -> dict | None:
        """#273 an event's face (its faces[].id) is name's: {id, name, event_id}, None on an error. group_id: their group,
        group: a new one instead ({name, log_mode, color}, an existing one of that name is taken)"""
        request = {"name": name, "event_face_id": event_face_id, "group_id": group_id}
        if group:
            request.update(group_name=group["name"], log_mode=group.get("log_mode", "images"), color=group.get("color"))
        data = cls._json(requests.post, "/cameras/faces", json=request)
        return data.get("face") if data else None

    @classmethod
    def clear_camera_event_face(cls, event_face_id: int) -> bool:
        """#308 an event's face (its faces[].id) named wrong is nobody known again, the features it gave that person go.
        False on an error"""
        return cls._json(requests.delete, f"/cameras/event-faces/{event_face_id}") is not None

    @classmethod
    def update_camera_face(cls, face_id: int, **changes) -> bool:
        """#273 a known person's name and group_id (0: no group)"""
        return cls._json(requests.patch, f"/cameras/faces/{face_id}", json=changes) is not None

    @classmethod
    def get_camera_face_groups(cls) -> list | None:
        """#273 the groups of the known people [{id, name, log_mode, color, importance, people}], None on an error"""
        data = cls._json(requests.get, "/cameras/face-groups")
        return data.get("groups", []) if data else None

    @classmethod
    def create_camera_face_group(cls, name: str, log_mode: str = "images", color: str | None = None) -> dict | None:
        data = cls._json(requests.post, "/cameras/face-groups", json={"name": name, "log_mode": log_mode, "color": color})
        return data.get("group") if data else None

    @classmethod
    def update_camera_face_group(cls, group_id: int, **changes) -> dict | None:
        """#273 a group's name, log_mode, color or importance"""
        data = cls._json(requests.patch, f"/cameras/face-groups/{group_id}", json=changes)
        return data.get("group") if data else None

    @classmethod
    def get_camera_categories(cls) -> dict | None:
        """#287 {kinds: {kind: category}, alarms: {category: [alarm]}, categories, alarm_kinds}, #294 colors:
        {kind: "#RRGGBB"} of the kinds whose colour was set, None on an error"""
        return cls._json(requests.get, "/cameras/categories")

    @classmethod
    def update_camera_categories(cls, kinds: dict | None = None, alarms: dict | None = None,
                                 colors: dict | None = None) -> dict | None:
        """#287 the categories of the kinds given and the alarms of the categories given, #294 and the colours of the
        kinds given ({kind: "#RRGGBB"}, None: the kind's own colour again): the same as get_camera_categories, None when
        the hub refused it"""
        return cls._json(requests.patch, "/cameras/categories", json={"kinds": kinds, "alarms": alarms, "colors": colors})

    @classmethod
    def export_camera_settings(cls) -> dict | None:
        """#329 the surveillance settings and the known people as the bytes of one .tar.gz (settings.json: cameras with
        their logins in plain text, the map image, groups of people, categories, alarm rules; people.json and crops/),
        None on an error or without the permission to change them"""
        try:
            response = requests.get(f"{cls.url}/cameras/settings/export", headers=cls.auth_headers(), timeout=60,
                                    verify=cls.server_cert)
            if response.status_code == 200:
                return response.content
            logger.error(f"/cameras/settings/export - {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to reach /cameras/settings/export {repr(e)}")
        return None

    @classmethod
    def import_camera_settings(cls, data: dict | bytes) -> tuple[dict | None, str]:
        """stores an exported surveillance file, the .tar.gz bytes (#329, with the known people) or an older settings
        json object: ({cameras, cameras_added, people_groups, alarm_rules, people_added, samples_added}, ""), or
        (None, why) when the hub refused it or did not answer"""
        try:
            body = {"data": data} if isinstance(data, bytes) else {"json": data}
            response = requests.post(f"{cls.url}/cameras/settings/import", headers=cls.auth_headers(), timeout=120,
                                     verify=cls.server_cert, **body)
            if response.status_code == 200:
                return response.json(), ""
            logger.error(f"/cameras/settings/import - {response.status_code} {response.reason}")
            try:
                detail = response.json().get("detail")
            except ValueError:
                detail = None
            return None, str(detail) if detail else f"the hub refused it ({response.status_code})"
        except Exception as e:
            logger.error(f"failed to reach /cameras/settings/import {repr(e)}")
        return None, "the hub did not answer"

    @classmethod
    def get_camera_alarm_rules(cls) -> dict | None:
        """#294 {rules: [{id, enabled, kind, group_id, camera_id, time_start, time_end, days, category, color}], kinds,
        categories, days}: the priority-ordered alarm rules, None on an error"""
        return cls._json(requests.get, "/cameras/alarm-rules")

    @classmethod
    def update_camera_alarm_rules(cls, rules: list[dict]) -> dict | None:
        """#294 all alarm rules, in their order (the old ones go): the same as get_camera_alarm_rules, None when the hub
        refused it"""
        return cls._json(requests.put, "/cameras/alarm-rules", json={"rules": rules})

    @classmethod
    def get_camera_alarm_status(cls) -> dict | None:
        """#310 active situation, snooze state, pending escalation count, available scripts and warning clips"""
        return cls._json(requests.get, "/cameras/alarms/status")

    @classmethod
    def upload_camera_alarm_clip(cls, name: str, data: bytes, overwrite: bool = False,
                                 keep_both: bool = False) -> dict | None:
        """#310 uploads a warning clip to the hub"""
        return cls._upload_camera_alarm_file("/cameras/alarms/warning-clips", name, data, overwrite, keep_both)

    @classmethod
    def upload_camera_alarm_script(cls, name: str, data: bytes, overwrite: bool = False,
                                   keep_both: bool = False) -> dict | None:
        """#310 uploads a .py or .sh alarm script to the hub"""
        return cls._upload_camera_alarm_file("/cameras/alarms/scripts", name, data, overwrite, keep_both)

    @classmethod
    def _upload_camera_alarm_file(cls, path: str, name: str, data: bytes, overwrite: bool, keep_both: bool) -> dict | None:
        """{"name", list} stored, {"exists": True} when the hub has that name already (409), None on an error"""
        try:
            response = requests.put(f"{cls.url}{path}", data=data,
                                    params={"name": name, "overwrite": overwrite, "keep_both": keep_both},
                                    headers={**cls.auth_headers(), "Content-Type": "application/octet-stream"},
                                    timeout=60, verify=cls.server_cert)
            if response.status_code == 200:
                return response.json()
            if response.status_code == 409:
                return {"exists": True, "name": name}
            logger.error(f"{path} - {response.status_code} {response.reason}")
        except Exception as e:
            logger.debug(f"alarm file upload failed {repr(e)}")
        return None

    @classmethod
    def play_camera_alarm_test_clip(cls, camera_id: int, warning_clip: str) -> dict | None:
        """#310 a test alarm: the hub plays the warning clip on the camera's speaker, as for a real alarm"""
        return cls._json(requests.post, "/cameras/alarms/test-warning-clip",
                         json={"camera_id": int(camera_id), "warning_clip": warning_clip})

    @classmethod
    def stop_camera_alarm_test_clip(cls) -> dict | None:
        """#310 stops the test alarm's warning clip on the camera"""
        return cls._json(requests.delete, "/cameras/alarms/test-warning-clip")

    @classmethod
    def start_camera_alarm_test_deterrence(cls, camera_id: int, spotlight: bool, siren: bool) -> dict | None:
        """#310 a test alarm: the hub switches the camera's spotlight and/or siren on, as for a real alarm"""
        return cls._json(requests.post, "/cameras/alarms/test-deterrence",
                         json={"camera_id": int(camera_id), "spotlight": bool(spotlight), "siren": bool(siren)})

    @classmethod
    def stop_camera_alarm_test_deterrence(cls) -> dict | None:
        """#310 switches off the test alarm's camera spotlight and siren"""
        return cls._json(requests.delete, "/cameras/alarms/test-deterrence")

    @classmethod
    def get_camera_alarm_situations(cls) -> dict | None:
        """#310 {situations: [...], active_id: int | None}"""
        return cls._json(requests.get, "/cameras/alarms/situations")

    @classmethod
    def create_camera_alarm_situation(cls, name: str, controls: dict | None = None,
                                      categories: dict | None = None) -> dict | None:
        body = {"name": name}
        if controls is not None:
            body["controls"] = controls
        if categories is not None:
            body["categories"] = categories
        return cls._json(requests.post, "/cameras/alarms/situations", json=body)

    @classmethod
    def update_camera_alarm_situation(cls, situation_id: int, name: str | None = None,
                                      controls: dict | None = None, categories: dict | None = None) -> dict | None:
        body = {}
        if name is not None:
            body["name"] = name
        if controls is not None:
            body["controls"] = controls
        if categories is not None:
            body["categories"] = categories
        return cls._json(requests.patch, f"/cameras/alarms/situations/{situation_id}", json=body)

    @classmethod
    def delete_camera_alarm_situation(cls, situation_id: int) -> bool:
        return cls._json(requests.delete, f"/cameras/alarms/situations/{situation_id}") is not None

    @classmethod
    def activate_camera_alarm_situation(cls, situation_id: int) -> dict | None:
        return cls._json(requests.post, f"/cameras/alarms/situations/{situation_id}/activate")

    @classmethod
    def mark_camera_alarm_safe(cls, event_id: int | None = None, snooze_minutes: int | None = None) -> dict | None:
        body = {}
        if event_id is not None:
            body["event_id"] = event_id
        if snooze_minutes is not None:
            body["snooze_minutes"] = snooze_minutes
        return cls._json(requests.post, "/cameras/alarms/safe", json=body)

    @classmethod
    def clear_camera_alarm_snooze(cls) -> dict | None:
        return cls._json(requests.delete, "/cameras/alarms/snooze")

    @classmethod
    def delete_camera_face_group(cls, group_id: int) -> bool:
        return cls._json(requests.delete, f"/cameras/face-groups/{group_id}") is not None

    @classmethod
    def delete_camera_face(cls, face_id: int) -> bool:
        return cls._json(requests.delete, f"/cameras/faces/{face_id}") is not None

    @classmethod
    def get_camera_map(cls) -> dict | None:
        """#313 surveillance map metadata and camera placements: {image, width, height, cameras}, None on error"""
        return cls._json(requests.get, "/cameras/map")

    @classmethod
    def get_camera_map_image(cls) -> bytes | None:
        """#313 uploaded surveillance map background image bytes, None if absent or on error"""
        try:
            response = requests.get(f"{cls.url}/cameras/map/image", headers=cls.auth_headers(), timeout=15,
                                    verify=cls.server_cert)
            if response.status_code == 200:
                return response.content
        except Exception as e:
            logger.debug(f"camera map image failed {repr(e)}")
        return None

    @classmethod
    def upload_camera_map_image(cls, data: bytes) -> dict | None:
        """#313 uploads PNG/JPEG/WebP bytes as the surveillance map background image, returning updated map metadata"""
        try:
            response = requests.put(f"{cls.url}/cameras/map/image", data=data,
                                    headers={**cls.auth_headers(), "Content-Type": "application/octet-stream"},
                                    timeout=30, verify=cls.server_cert)
            if response.status_code == 200:
                return response.json()
        except Exception as e:
            logger.debug(f"upload camera map image failed {repr(e)}")
        return None

    @classmethod
    def delete_camera_map_image(cls) -> dict | None:
        """#313 removes the surveillance map background image, returning updated map metadata"""
        return cls._json(requests.delete, "/cameras/map/image")

    @classmethod
    def set_camera_map_position(cls, camera_id: int, x: float, y: float, angle: float, fov: float,
                                range: float | None = None) -> dict | None:
        """#313 places or updates a camera on the surveillance map, returning its map entry or None. range (#313): how far
        its FOV cone reaches, in shares of the map image's shorter side, None: the hub keeps the camera's range"""
        request = {"x": float(x), "y": float(y), "angle": float(angle), "fov": float(fov)}
        if range is not None:
            request["range"] = float(range)
        data = cls._json(requests.put, f"/cameras/{camera_id}/map", json=request)
        return data.get("camera") if data else None

    @classmethod
    def clear_camera_map_position(cls, camera_id: int) -> bool:
        """#313 removes a camera's placement from the surveillance map"""
        return cls._json(requests.delete, f"/cameras/{camera_id}/map") is not None

    @classmethod
    def create_transcript(cls, language: str = "") -> int:
        """a new recording of the transcribe app, its id or 0"""
        data = cls._transcripts(requests.post, json={"language": language})
        return data.get("transcript_id", 0) if data else 0

    @classmethod
    def get_transcripts(cls) -> list | None:
        """the user's transcripts, newest first: [{id, language, duration, created_at, segments, bookmarks, preview}]. None on an error"""
        data = cls._transcripts(requests.get)
        return data.get("transcripts", []) if data else None

    @classmethod
    def get_transcript(cls, transcript_id: int) -> dict | None:
        """{id, language, duration, created_at, segments: [{id, start, end, text, edited}], bookmarks: [{id, at, label}]}, None on an error"""
        data = cls._transcripts(requests.get, f"/{transcript_id}")
        return data.get("transcript") if data else None

    @classmethod
    def delete_transcript(cls, transcript_id: int) -> bool:
        return cls._transcripts(requests.delete, f"/{transcript_id}") is not None

    @classmethod
    def add_transcript_bookmark(cls, transcript_id: int, at: float, label: str = "") -> int:
        """a bookmark at second at of the recording, its id or 0"""
        data = cls._transcripts(requests.post, f"/{transcript_id}/bookmarks", json={"at": at, "label": label})
        return data.get("bookmark_id", 0) if data else 0

    @classmethod
    def add_transcript_heading(cls, transcript_id: int, at: float, text: str) -> int:
        """a heading added at second at (between two segments), its segment id or 0"""
        data = cls._transcripts(requests.post, f"/{transcript_id}/headings", json={"at": at, "text": text})
        return data.get("segment_id", 0) if data else 0

    @classmethod
    def summarize_transcript(cls, transcript_id: int, text: str) -> str | None:
        """a summary of text (Transcript.plain_text) in a few sentences by the hub's llm, None on an error. slow"""
        data = cls._transcripts(requests.post, f"/{transcript_id}/summary", timeout=600, json={"text": text})
        return data.get("summary") if data else None

    @classmethod
    def enhance_transcript(cls, transcript_id: int, title: str) -> int:
        """an enhanced copy (filler words out, grammar fixed) named title, its id or 0. slow: the llm goes through all of it"""
        data = cls._transcripts(requests.post, f"/{transcript_id}/enhance", timeout=3600, json={"title": title})
        return data.get("transcript_id", 0) if data else 0

    @classmethod
    def split_transcript_segment(cls, transcript_id: int, segment_id: int, parts: list[dict]) -> list[int]:
        """the segment becomes parts [{start, end, text, kind}] at once, their ids in order or [] on an error"""
        data = cls._transcripts(requests.post, f"/{transcript_id}/segments/{segment_id}/split", json={"parts": parts})
        return data.get("segment_ids", []) if data else []

    @classmethod
    def edit_transcript_segment(cls, transcript_id: int, segment_id: int, text: str | None) -> bool:
        """the user's text for a segment, None: back to the recognised one"""
        return cls._transcripts(requests.patch, f"/{transcript_id}/segments/{segment_id}", json={"text": text}) is not None

    @classmethod
    def rename_transcript_bookmark(cls, transcript_id: int, bookmark_id: int, label: str) -> bool:
        return cls._transcripts(requests.patch, f"/{transcript_id}/bookmarks/{bookmark_id}", json={"label": label}) is not None

    @classmethod
    def delete_transcript_bookmark(cls, transcript_id: int, bookmark_id: int) -> bool:
        return cls._transcripts(requests.delete, f"/{transcript_id}/bookmarks/{bookmark_id}") is not None

    @classmethod
    def _tasks(cls, send, route: str = "", **kwargs) -> tuple[dict | None, str | None]:
        """#170 (the hub's json answer of /tasks{route}, None) or (None, why not: the hub's reason or that it failed)"""
        try:
            response = send(
                f"{cls.url}/tasks{route}",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
                **kwargs,
            )
            if response.status_code == 200:
                return response.json(), None
            logger.error(f"tasks{route} - {response.status_code} {response.reason}")
            try:
                body = response.json()
            except ValueError:
                body = None
            detail = body.get("detail") if isinstance(body, dict) else None
            return None, detail if isinstance(detail, str) else f"the hub answered {response.status_code}"
        except Exception as e:
            logger.error(f"failed to reach tasks{route} {repr(e)}")
            return None, "could not reach the hub"

    @classmethod
    def get_tasks(cls) -> tuple[list | None, dict]:
        """the user's open tasks over all contacts, next first: [{id, contact_id, contact_name, task, repeat, repeat_text,
        alarm, next_run, next_run_local, when}] (None on an error) and the limits {max_tasks, min_interval_minutes}"""
        data, _ = cls._tasks(requests.get)
        return (data.get("tasks", []), data.get("limits", {})) if data else (None, {})

    @classmethod
    def get_contact_tasks(cls, contact_id: int) -> list | None:
        """the open tasks of one contact, None on an error"""
        tasks, _ = cls.get_tasks()
        return None if tasks is None else [task for task in tasks if task["contact_id"] == contact_id]

    @classmethod
    def create_task(cls, contact_id: int, task: str, when: str, repeat: str, alarm: bool) -> tuple[dict | None, str | None]:
        """(the new task, None) or (None, why not). the task has companion_switched_on when its contact became a companion"""
        data, error = cls._tasks(requests.post, json={"contact_id": contact_id, "task": task, "when": when, "repeat": repeat, "alarm": alarm})
        return (data.get("task"), None) if data else (None, error)

    @classmethod
    def edit_task(cls, task_id: int, **changes) -> tuple[dict | None, str | None]:
        """changes: task, when, repeat, alarm. (the task, None) or (None, why not)"""
        data, error = cls._tasks(requests.patch, f"/{task_id}", json=changes)
        return (data.get("task"), None) if data else (None, error)

    @classmethod
    def delete_task(cls, task_id: int) -> str | None:
        """cancels a task: None, else why not"""
        _, error = cls._tasks(requests.delete, f"/{task_id}")
        return error

    @classmethod
    def _notes(cls, send, route: str = "", **kwargs) -> tuple[dict | None, str | None]:
        """#289 (the hub's json answer of /notes{route}, None) or (None, why not: the hub's reason or that it failed)"""
        try:
            response = send(
                f"{cls.url}/notes{route}",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
                **kwargs,
            )
            if response.status_code == 200:
                return response.json(), None
            logger.error(f"notes{route} - {response.status_code} {response.reason}")
            try:
                body = response.json()
            except ValueError:
                body = None
            detail = body.get("detail") if isinstance(body, dict) else None
            return None, detail if isinstance(detail, str) else f"the hub answered {response.status_code}"
        except Exception as e:
            logger.error(f"failed to reach notes{route} {repr(e)}")
            return None, "could not reach the hub"

    @classmethod
    def get_notes(cls, contact_id: int | None = None, kind: str | None = None, q: str | None = None) -> tuple[list | None, str | None]:
        """the user's notes, lists and bookmarks, newest change first: [{id, contact_id, contact_name, kind, title, content,
        tags, source, items: [{id, text, checked}], updated_at}], None on an error (and why)"""
        params = {key: value for key, value in (("contact_id", contact_id), ("kind", kind), ("q", q)) if value not in (None, "")}
        data, error = cls._notes(requests.get, params=params)
        return (data.get("notes", []), None) if data else (None, error)

    @classmethod
    def create_note(cls, contact_id: int, kind: str, title: str = "", content: str = "", items: list | None = None) -> tuple[dict | None, str | None]:
        data, error = cls._notes(requests.post, json={"contact_id": contact_id, "kind": kind, "title": title,
                                                     "content": content, "items": items or []})
        return (data.get("note"), None) if data else (None, error)

    @classmethod
    def edit_note(cls, note_id: int, **changes) -> tuple[dict | None, str | None]:
        """changes: title, content, tags, append. (the entry, None) or (None, why not)"""
        data, error = cls._notes(requests.patch, f"/{note_id}", json=changes)
        return (data.get("note"), None) if data else (None, error)

    @classmethod
    def delete_note(cls, note_id: int) -> str | None:
        _, error = cls._notes(requests.delete, f"/{note_id}")
        return error

    @classmethod
    def add_note_items(cls, note_id: int, items: list) -> tuple[dict | None, str | None]:
        data, error = cls._notes(requests.post, f"/{note_id}/items", json={"items": items})
        return (data.get("note"), None) if data else (None, error)

    @classmethod
    def edit_note_item(cls, note_id: int, item_id: int, text: str | None = None, checked: bool | None = None) -> tuple[dict | None, str | None]:
        changes = {key: value for key, value in (("text", text), ("checked", checked)) if value is not None}
        data, error = cls._notes(requests.patch, f"/{note_id}/items/{item_id}", json=changes)
        return (data.get("note"), None) if data else (None, error)

    @classmethod
    def delete_note_item(cls, note_id: int, item_id: int) -> tuple[dict | None, str | None]:
        data, error = cls._notes(requests.delete, f"/{note_id}/items/{item_id}")
        return (data.get("note"), None) if data else (None, error)

    @classmethod
    def upload_contact_image(cls, contact_id: int, data: bytes) -> Optional[str]:
        """png, jpeg or webp bytes become the contact's profile image, returns its file key or None"""
        return cls._set_contact_image(requests.post, f"contacts/{contact_id}/image", data)

    @classmethod
    def pick_contact_image(cls, contact_id: int, file_key: str) -> Optional[str]:
        """an image of the gallery becomes the contact's profile image, returns its file key or None"""
        return cls._set_contact_image(requests.put, f"contacts/{contact_id}/image/{file_key}")

    @classmethod
    def upload_user_image(cls, data: bytes) -> Optional[str]:
        """png, jpeg or webp bytes become the user's profile image, returns its file key or None"""
        return cls._set_contact_image(requests.post, "users/me/image", data)

    @classmethod
    def pick_user_image(cls, file_key: str) -> Optional[str]:
        """an image of the gallery becomes the user's profile image, returns its file key or None"""
        return cls._set_contact_image(requests.put, f"users/me/image/{file_key}")

    @classmethod
    def remove_user_image(cls) -> bool:
        """clears the user's profile image. True if the hub accepted it"""
        try:
            response = requests.delete(
                f"{cls.url}/users/me/image",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=60,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return True
            logger.error(f"remove user image - {response.status_code} {response.text}")
        except Exception as e:
            logger.error(f"failed to remove the user image {repr(e)}")
        return False

    @classmethod
    def _set_contact_image(cls, send, path: str, data: bytes | None = None) -> Optional[str]:
        try:
            response = send(
                f"{cls.url}/{path}",
                data=data,
                headers={"Authorization": f"Bearer {cls.access_token}", "Content-Type": "application/octet-stream"},
                timeout=60,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return response.json().get("file_key")
            logger.error(f"set image - {response.status_code} {response.text}")
        except Exception as e:
            logger.error(f"failed to set the image {repr(e)}")
        return None

    @classmethod
    def set_contact_companion(cls, contact_id: int, enabled: bool) -> bool:
        """switches the companion (plans its own day, may write first) of a contact on or off"""
        try:
            response = requests.put(
                f"{cls.url}/contacts/{contact_id}/companion",
                json={"enabled": enabled},
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return True
            logger.error(f"set contact companion - {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to set_contact_companion {repr(e)}")
        return False

    @classmethod
    def get_contact_email(cls, contact_id: int) -> dict | None:
        """#338 returns the contact's public Proton Mail account settings (without password)"""
        try:
            response = requests.get(
                f"{cls.url}/contacts/{contact_id}/email",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return response.json()
            logger.error(f"get contact email - {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to get_contact_email {repr(e)}")
        return None

    @classmethod
    def set_contact_email(cls, contact_id: int, values: dict) -> dict | None:
        """#338 saves the contact's Proton Mail address and/or Bridge password"""
        try:
            response = requests.put(
                f"{cls.url}/contacts/{contact_id}/email",
                json=values,
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return response.json()
            logger.error(f"set contact email - {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to set_contact_email {repr(e)}")
        return None

    @classmethod
    def test_contact_email(cls, contact_id: int) -> dict:
        """#338 tests IMAP/SMTP connectivity for the contact's Proton Mail account"""
        try:
            response = requests.post(
                f"{cls.url}/contacts/{contact_id}/email/test",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=20,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return response.json()
            return {"ok": False, "error": f"{response.status_code} {response.reason}"}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @classmethod
    def get_contact(cls, contact_id: int):
        url = f"{cls.url}/contact/{contact_id}"

        try:
            response = requests.get(
                url,
                headers = {
                    "Authorization": f"Bearer {cls.access_token}"
                },   
                timeout=10,
                verify=cls.server_cert,
            )

            if response.status_code == 200:
                data = response.json()
                return data.get("contact", {})
            else:
                logger.error(f"get contact - {response.status_code} {response.reason}")

        except Exception as e:
            logger.error(f"failed to get_contact {repr(e)}")

        return {} 

    @classmethod
    def get_file_share(cls) -> dict | None:
        """how to mount the user's contacts' files on a computer: {title, notes, contacts: [{name, address}]}. None without
        a file share on the hub or when it could not be asked"""
        try:
            response = requests.get(
                f"{cls.url}/file_share",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return response.json().get("file_share")
            logger.error(f"get file share - {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to get_file_share {repr(e)}")
        return None

    @classmethod
    def get_contact_memories(cls, contact_id: int) -> list | None:
        """what the contact remembered of this user, newest first, [{id, text, created_at}]. None if the hub could not be asked"""
        try:
            response = requests.get(
                f"{cls.url}/contacts/{contact_id}/memories",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return response.json().get("memories", [])
            logger.error(f"get contact memories - {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to get_contact_memories {repr(e)}")
        return None

    @classmethod
    def delete_contact_memory(cls, contact_id: int, memory_id: int) -> bool:
        """removes one memory of the contact on the hub, False if that failed"""
        try:
            response = requests.delete(
                f"{cls.url}/contacts/{contact_id}/memories/{memory_id}",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return True
            logger.error(f"delete contact memory - {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to delete_contact_memory {repr(e)}")
        return False

    @classmethod
    def get_signup_mode(cls) -> str:
        """
        Returns "open" or "invite". Falls back to "invite" if the hub can't tell,
        an invite hub then still rejects the signup with a clear message.
        """
        url = f"{cls.url}/signup-mode"

        try:
            response = requests.get(url, timeout=10, verify=cls.server_cert)
            if response.status_code == 200:
                return response.json().get("mode", "open")
            logger.error(f"get signup mode - {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to get_signup_mode {repr(e)}")

        return "invite"

    @classmethod
    def create_user(cls, user_name, user_passwd, invite_token: str | None = None, email: str | None = None) -> tuple[int, str | None]:
        """
        Returns (user_id, None) on success or (-1, error message for the user).
        """
        url = f"{cls.url}/users"

        body = {
            "user_name": user_name,
            "user_passwd": user_passwd
        }
        if invite_token:
            body["invite_token"] = invite_token
        if email:
            body["email"] = email

        try:
            response = requests.post(
                url,
                json=body,
                timeout=10,
                verify=cls.server_cert,
            )

            if response.status_code == 200:
                data = response.json()
                user_id = data.get("user_id")
                if user_id is None:
                    return -1, "username already exists"
                return user_id, None

            logger.error(f"create user - {response.status_code} {response.reason}")
            try:
                detail = response.json().get("detail")
            except ValueError:
                detail = None
            return -1, detail if isinstance(detail, str) else f"signup failed ({response.status_code})"

        except Exception as e:
            logger.error(f"failed to create_user {repr(e)}")
            return -1, "could not reach the hub"

    @classmethod
    def create_conversation(cls, contact_id: int) -> int:
        url = f"{cls.url}/conversations"

        try:
            response = requests.post(
                url,
                headers = {
                    "Authorization": f"Bearer {cls.access_token}"
                },                
                json={
                    "contact_id": contact_id
                },                
                timeout=10,
                verify=cls.server_cert,
            )

            if response.status_code == 200:                
                data = response.json()
                return data.get("conversation_id", -1)
            else:
                logger.error(f"create conversation - {response.status_code} {response.reason}")

        except Exception as e:
            logger.error(f"failed to create_conversation {repr(e)}")

        return -1     

    @classmethod
    def delete_conversation(cls, conversation_id: int) -> list[str]:
        """returns the images the hub released with the conversation (nobody else uses them), [] on failure"""
        url = f"{cls.url}/conversations/{conversation_id}"

        try:
            response = requests.delete(
                url,
                headers = {
                    "Authorization": f"Bearer {cls.access_token}"
                },                
                timeout=10,
                verify=cls.server_cert,
            )

            if response.status_code == 200:
                return response.json().get("released_images", [])
            else:
                logger.error(f"delete_conversation - {response.status_code} {response.reason}")

        except Exception as e:
            logger.error(f"failed to delete_conversation {repr(e)}")

        return []

    @classmethod
    def delete_contact(cls, contact_id: int) -> list[str]:
        """returns the images the hub released with the contact (nobody else uses them), [] on failure"""
        url = f"{cls.url}/contacts/{contact_id}"

        try:
            response = requests.delete(
                url,
                headers = {
                    "Authorization": f"Bearer {cls.access_token}"
                },                
                timeout=10,
                verify=cls.server_cert,
            )

            if response.status_code == 200:
                return response.json().get("released_images", [])
            else:
                logger.error(f"delete_contact - {response.status_code} {response.reason}")

        except Exception as e:
            logger.error(f"failed to delete_contact {repr(e)}")

        return []

    @classmethod
    def get_conversations(cls, contact_id):
        url = f"{cls.url}/contacts/{contact_id}/conversations"

        try:
            response = requests.get(
                url,
                headers = {
                    "Authorization": f"Bearer {cls.access_token}"
                },
                timeout=10,
                verify=cls.server_cert,
            )

            if response.status_code == 200:
                data = response.json()
                return data.get("conversations", [])
            else:
                logger.error(f"get_conversations - {response.status_code} {response.reason}")

        except Exception as e:
            logger.error(f"failed to get_conversations {repr(e)}")

        return []      

    @classmethod
    def get_conversation(cls, conversation_id):
        url = f"{cls.url}/conversations/{conversation_id}"

        try:
            response = requests.get(
                url,
                headers={
                    "Authorization": f"Bearer {cls.access_token}"
                },
                timeout=10,
                verify=cls.server_cert,
            )

            if response.status_code == 200:
                data = response.json()
                return data.get("conversation")
            else:
                logger.error(f"get_conversation - {response.status_code} {response.reason}")

        except Exception as e:
            logger.error(f"failed to get_conversation {repr(e)}")

        return None

    @classmethod
    def get_messages(cls, conversation_id: int, max_messages: int = 100):
        """the last max_messages of a conversation, each with its "attachments" list"""
        url = f"{cls.url}/conversations/{conversation_id}/messages"

        request = GetMessagesRequest(
            max_messages=max_messages
        )

        try:
            response = requests.get(
                url,
                headers = {
                    "Authorization": f"Bearer {cls.access_token}"
                },
                json=request.model_dump(),
                timeout=10,
                verify=cls.server_cert,
            )

            if response.status_code == 200:
                data = response.json()
                return data.get("messages", [])
            else:
                logger.error(f"failed to get messages {response.status_code} {response.reason}")

        except Exception as e:
            logger.error(f"failed to get messages {repr(e)}")

        return []

    @classmethod
    def get_message_file(cls, message_id: int, stored_name: str) -> bytes | None:
        """the attached text file. None when the hub has no such file"""
        try:
            response = requests.get(
                f"{cls.url}/messages/{message_id}/files/{stored_name}",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=30,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return response.content
            logger.error(f"get message file - {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to get_message_file {repr(e)}")
        return None

    @classmethod
    def save_message_file(cls, message_id: int, stored_name: str, path: str) -> bool:
        """streams the attached file into path (an audio file is up to 100 MB, it is never held in memory as a whole).
        False when the hub has no such file or writing failed"""
        try:
            with requests.get(
                f"{cls.url}/messages/{message_id}/files/{stored_name}",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=30,
                verify=cls.server_cert,
                stream=True,
            ) as response:
                if response.status_code != 200:
                    logger.error(f"save message file - {response.status_code} {response.reason}")
                    return False
                with open(path, "wb") as f:
                    for chunk in response.iter_content(64 * 1024):
                        f.write(chunk)
            return True
        except Exception as e:
            logger.error(f"failed to save_message_file {repr(e)}")
            return False

    @classmethod
    def _get_conversation_files(cls, conversation_id: int, route: str, params: dict, timeout: int):
        """the hub's answer for the conversation's sandbox files, None on an error"""
        try:
            response = requests.get(
                f"{cls.url}/conversations/{conversation_id}/files{route}",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                params=params,
                timeout=timeout,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return response
            logger.error(f"conversation files{route} {params} - {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to get conversation files{route} {repr(e)}")
        return None

    @classmethod
    def get_conversation_files(cls, conversation_id: int, path: str = "") -> list | None:
        """one folder of the conversation's sandbox files: [{"name", "path", "type", "size", "modified"}], None on an error"""
        response = cls._get_conversation_files(conversation_id, "", {"path": path}, 30)
        return response.json().get("entries", []) if response is not None else None

    @classmethod
    def get_conversation_file(cls, conversation_id: int, path: str) -> bytes | None:
        """one file of the conversation's sandbox files"""
        response = cls._get_conversation_files(conversation_id, "/download", {"path": path}, 120)
        return response.content if response is not None else None

    @classmethod
    def get_conversation_files_zip(cls, conversation_id: int, path: str = "", exclude: bool = True) -> bytes | None:
        """a folder of the conversation's sandbox files ("" all) as a zip. exclude: without .git, caches, packages"""
        response = cls._get_conversation_files(conversation_id, "/zip", {"path": path, "exclude": str(exclude).lower()}, 300)
        return response.content if response is not None else None

    @classmethod
    def get_attachments(cls, message_id):
        url = f"{cls.url}/messages/{message_id}/attachments"

        try:
            response = requests.get(
                url,
                headers = {
                    "Authorization": f"Bearer {cls.access_token}"
                },
                timeout=10,
                verify=cls.server_cert,
            )

            if response.status_code == 200:
                data = response.json()
                return data.get("attachments", [])
            else:
                logger.error(f"failed to get attachments {response.status_code} {response.reason}")

        except Exception as e:
            logger.error(f"failed to get attachments {repr(e)}")

        return []

    @classmethod
    def get_diagram(cls, source: str, mode: str, background: str) -> bytes | None:
        """png bytes of a mermaid diagram the hub draws in the chat's mode ("light", "dark") on background (#rrggbb, what
        it sits on). None when it can not be drawn (not valid mermaid, no hub). an older hub draws it light on white"""
        try:
            response = requests.post(
                f"{cls.url}/diagrams",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                json={"source": source, "theme": mode, "background": background},
                timeout=90,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return response.content
            logger.info(f"diagram not drawn - {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to get_diagram {repr(e)}")
        return None

    @classmethod
    def get_map_tile(cls, z: int, x: int, y: int) -> bytes | None:
        """png bytes of one openstreetmap tile, the hub fetches and caches them. None if it has none"""
        try:
            response = requests.get(
                f"{cls.url}/map/tiles/{z}/{x}/{y}",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=15,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return response.content
            logger.error(f"get map tile - {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to get_map_tile {repr(e)}")
        return None

    @classmethod
    def get_email(cls) -> str:
        """the user's optional email, "" if none is set or the hub can't be reached"""
        try:
            response = requests.get(
                f"{cls.url}/users/me/email",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return response.json().get("email", "")
            logger.error(f"get email - {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to get_email {repr(e)}")
        return ""

    @classmethod
    def set_email(cls, email: str) -> str | None:
        """returns None on success, else an error message for the user"""
        try:
            response = requests.put(
                f"{cls.url}/users/me/email",
                json={"email": email},
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return None
            logger.error(f"set email - {response.status_code} {response.reason}")
            try:
                detail = response.json().get("detail")
            except ValueError:
                detail = None
            return detail if isinstance(detail, str) else f"saving the email failed ({response.status_code})"
        except Exception as e:
            logger.error(f"failed to set_email {repr(e)}")
            return "could not reach the hub"

    @classmethod
    def get_timezone(cls) -> str:
        """the user's IANA timezone (the hub answers UTC if none is set), "" if the hub can't be reached"""
        try:
            response = requests.get(
                f"{cls.url}/users/me/timezone",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return response.json().get("timezone", "")
            logger.error(f"get timezone - {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to get_timezone {repr(e)}")
        return ""

    @classmethod
    def set_timezone(cls, timezone: str) -> str | None:
        """IANA name, e.g. Pacific/Auckland. returns None on success, else an error message for the user"""
        return cls._change_timezone(requests.put, {"timezone": timezone})

    @classmethod
    def clear_timezone(cls) -> str | None:
        """drops the chosen timezone, the hub uses this device's again. returns None on success, else an error message"""
        return cls._change_timezone(requests.delete, None)

    @classmethod
    def _change_timezone(cls, send, body: dict | None) -> str | None:
        """PUT (set_timezone) or DELETE (clear_timezone) of /users/me/timezone. None on success, else an error message"""
        try:
            response = send(
                f"{cls.url}/users/me/timezone",
                json=body,
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return None
            logger.error(f"set timezone - {response.status_code} {response.reason}")
            try:
                detail = response.json().get("detail")
            except ValueError:
                detail = None
            return detail if isinstance(detail, str) else f"saving the timezone failed ({response.status_code})"
        except Exception as e:
            logger.error(f"failed to change the timezone {repr(e)}")
            return "could not reach the hub"

    @classmethod
    def has_github_token(cls) -> bool:
        """#335 whether the current user has a server-side agent GitHub token configured on the Hub"""
        try:
            response = requests.get(
                f"{cls.url}/users/me/github_token",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return bool(response.json().get("has_github_token"))
            logger.error(f"get github token status - {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to has_github_token {repr(e)}")
        return False

    @classmethod
    def set_github_token(cls, token: str) -> str | None:
        """#335 stores the user's dedicated agent GitHub token on the Hub. returns None on success, else error text"""
        cleaned = (token or "").strip()
        if not cleaned:
            return "github token must not be empty"
        try:
            response = requests.put(
                f"{cls.url}/users/me/github_token",
                json={"token": cleaned},
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return None
            logger.error(f"set github token - {response.status_code} {response.reason}")
            try:
                detail = response.json().get("detail")
            except ValueError:
                detail = None
            return detail if isinstance(detail, str) else f"saving the GitHub token failed ({response.status_code})"
        except Exception as e:
            logger.error(f"failed to set_github_token {repr(e)}")
            return "could not reach the hub"

    @classmethod
    def clear_github_token(cls) -> str | None:
        """#335 removes the user's stored agent GitHub token from the Hub. returns None on success, else error text"""
        try:
            response = requests.delete(
                f"{cls.url}/users/me/github_token",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return None
            logger.error(f"clear github token - {response.status_code} {response.reason}")
            try:
                detail = response.json().get("detail")
            except ValueError:
                detail = None
            return detail if isinstance(detail, str) else f"removing the GitHub token failed ({response.status_code})"
        except Exception as e:
            logger.error(f"failed to clear_github_token {repr(e)}")
            return "could not reach the hub"

    @classmethod
    def get_location(cls) -> dict:
        """#265 {"location": str, "source": "setting"|"device"|"", "device_location": str} for local web searches"""
        empty = {"location": "", "source": "", "device_location": ""}
        try:
            response = requests.get(
                f"{cls.url}/users/me/location",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                data = response.json()
                return {
                    "location": data.get("location") or "",
                    "source": data.get("source") or "",
                    "device_location": data.get("device_location") or "",
                }
            logger.error(f"get location - {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to get_location {repr(e)}")
        return empty

    @classmethod
    def set_location(cls, location: str | None) -> str | None:
        """#265 manual websearch location override, None or blank clears it (phone location counts again).
        returns None on success, else an error message for the user"""
        cleaned = (location or "").strip()
        send = requests.put if cleaned else requests.delete
        body = {"location": cleaned} if cleaned else None
        try:
            response = send(
                f"{cls.url}/users/me/location",
                json=body,
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return None
            logger.error(f"set location - {response.status_code} {response.reason}")
            try:
                detail = response.json().get("detail")
            except ValueError:
                detail = None
            return detail if isinstance(detail, str) else f"saving the location failed ({response.status_code})"
        except Exception as e:
            logger.error(f"failed to change the location {repr(e)}")
            return "could not reach the hub"

    @classmethod
    def set_device_location(cls, latitude: float, longitude: float) -> tuple[str, str | None]:
        """#265 sends the phone's GPS coordinates to the hub to resolve to a locality name.
        returns (resolved_location, error_or_None)"""
        try:
            response = requests.put(
                f"{cls.url}/users/me/device_location",
                json={"latitude": float(latitude), "longitude": float(longitude)},
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=15,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                data = response.json()
                location = data.get("location") or ""
                if data.get("status") == "unavailable":
                    return location, "could not look up the phone's location on the hub"
                return location, None
            logger.error(f"set device location - {response.status_code} {response.reason}")
            try:
                detail = response.json().get("detail")
            except ValueError:
                detail = None
            return "", detail if isinstance(detail, str) else f"updating the phone location failed ({response.status_code})"
        except Exception as e:
            logger.error(f"failed to set_device_location {repr(e)}")
            return "", "could not reach the hub"

    @classmethod
    def clear_device_location(cls) -> str | None:
        """#265 clears the stored phone GPS location on the hub. returns None on success, else an error message"""
        try:
            response = requests.delete(
                f"{cls.url}/users/me/device_location",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return None
            logger.error(f"clear device location - {response.status_code} {response.reason}")
            return f"clearing the phone location failed ({response.status_code})"
        except Exception as e:
            logger.error(f"failed to clear_device_location {repr(e)}")
            return "could not reach the hub"

    @classmethod
    def change_password(cls, current_passwd: str, new_passwd: str) -> str | None:
        """returns None on success, else an error message for the user"""
        try:
            response = requests.post(
                f"{cls.url}/users/me/password",
                json={"current_passwd": current_passwd, "new_passwd": new_passwd},
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                # the hub logged every device out, this one gets a new session
                data = response.json()
                if data.get("refresh_token"):
                    cls._set_session({"user_name": cls.user_name, **data})
                    if cls.websocket_client:
                        cls.websocket_client.token = cls.access_token   # the next reconnect uses it (may run off the event loop, so no start())
                return None
            logger.error(f"change password - {response.status_code} {response.reason}")
            try:
                detail = response.json().get("detail")
            except ValueError:
                detail = None
            return detail if isinstance(detail, str) else f"changing the password failed ({response.status_code})"
        except Exception as e:
            logger.error(f"failed to change_password {repr(e)}")
            return "could not reach the hub"

    @classmethod
    def login_user(cls, user_name, user_passwd) -> str | None:
        """returns None on success, otherwise a message for the user"""
        if cls.is_blocked():
            return "this chat and the hub do not fit together, please update them to the same release"
        url = f"{cls.url}/login"
        cls.access_token = ""
        cls.user_name = ""
        cls.nsfw_allowed = False
        cls.cameras_allowed = cls.surveillance_allowed = cls.surveillance_manage_allowed = False

        try:
            response = requests.post(
                url,
                json={
                    "user_name": user_name,
                    "user_passwd": user_passwd,
                    "timezone": device_timezone()   # the user's time while they have not chosen a timezone
                },
                timeout=10,
                verify=cls.server_cert,
            )

            if response.status_code == 200:
                cls.user_name = user_name
                cls._set_session(response.json())
                cls._on_login_success(cls.access_token)
                return None

            logger.error(f"login failed {response.status_code} {response.reason}")
            if response.status_code == 401:
                return "wrong name or password"
            return f"login failed ({response.status_code})"

        except Exception as e:
            logger.error(f"login failed {repr(e)}")
            return "could not reach the hub"

    @classmethod
    def tts(cls, text: str, voice: str = "") -> Optional[bytes]:
        """ask the hub to speak text, returns wav bytes or None"""
        try:
            response = requests.post(
                f"{cls.url}/tts",
                json={"text": text, "voice": voice},
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=240,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return response.content
            logger.error(f"tts - {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to tts {repr(e)}")
        return None

    @classmethod
    def upload_voice(cls, wav: bytes | str | Path, gender: str = "") -> Optional[str]:
        """uploads a wav voice sample to the hub, returns the voice uuid or None"""
        try:
            data = wav if isinstance(wav, bytes) else Path(wav).read_bytes()
        except Exception as e:
            logger.error(f"failed to read voice file {repr(e)}")
            return None

        try:
            response = requests.post(
                f"{cls.url}/voices",
                data=data,
                params={"gender": gender} if gender else None,
                headers={
                    "Authorization": f"Bearer {cls.access_token}",
                    "Content-Type": "audio/wav"
                },
                timeout=60,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                voice_id = response.json().get("voice_id")
                logger.debug(f"uploaded voice. got id {voice_id}")
                return voice_id
            logger.error(f"upload_voice - {response.status_code} {response.text}")
        except Exception as e:
            logger.error(f"failed to upload_voice {repr(e)}")
        return None

    @classmethod
    def voice_of(cls, selection: dict | None, gender: str = "") -> Optional[str]:
        """the voice uuid of a VoiceSelector.get_voice() selection: None -> "" (no voice), the kept uuid, a predefined
        voice copied to the user's voices or an uploaded wav. None if the hub call failed"""
        if selection is None:
            return ""
        if "voice_id" in selection:
            return selection["voice_id"]
        if "predefined_id" in selection:
            return cls.use_predefined_voice(selection["predefined_id"])
        return cls.upload_voice(selection["bytes"], gender)

    @classmethod
    def get_tts_voice(cls) -> Optional[str]:
        """the voice uuid the user chose for the text_to_speech tool, "" the contact's voice, None if the hub can't be reached"""
        try:
            response = requests.get(
                f"{cls.url}/users/me/tts_voice",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return response.json().get("voice_id", "") or ""
            logger.error(f"get tts voice - {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to get_tts_voice {repr(e)}")
        return None

    @classmethod
    def set_tts_voice(cls, voice_id: str) -> str | None:
        """one of the user's voice uuids, "" the contact's voice again. None on success, else an error message for the user"""
        try:
            response = requests.put(
                f"{cls.url}/users/me/tts_voice",
                json={"voice_id": voice_id},
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return None
            logger.error(f"set tts voice - {response.status_code} {response.reason}")
            try:
                detail = response.json().get("detail")
            except ValueError:
                detail = None
            return detail if isinstance(detail, str) else f"saving the voice failed ({response.status_code})"
        except Exception as e:
            logger.error(f"failed to set_tts_voice {repr(e)}")
            return "could not reach the hub"

    @classmethod
    def get_predefined_voices(cls) -> list:
        """the voices that come with rueckgrat, each with id, name, description, gender and language"""
        try:
            response = requests.get(
                f"{cls.url}/voices/predefined",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=10,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return response.json().get("voices", [])
            logger.error(f"get_predefined_voices - {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to get_predefined_voices {repr(e)}")
        return []

    @classmethod
    def get_predefined_voice_sample(cls, predefined_id: str) -> Optional[bytes]:
        """wav bytes of a predefined voice, to listen to it before choosing it"""
        try:
            response = requests.get(
                f"{cls.url}/voices/predefined/{predefined_id}",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=30,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                return response.content
            logger.error(f"get_predefined_voice_sample - {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to get_predefined_voice_sample {repr(e)}")
        return None

    @classmethod
    def use_predefined_voice(cls, predefined_id: str) -> Optional[str]:
        """lets the hub copy a predefined voice to the user's voices, returns the voice uuid or None"""
        try:
            response = requests.post(
                f"{cls.url}/voices/predefined/{predefined_id}",
                headers={"Authorization": f"Bearer {cls.access_token}"},
                timeout=60,
                verify=cls.server_cert,
            )
            if response.status_code == 200:
                voice_id = response.json().get("voice_id")
                logger.debug(f"using predefined voice {predefined_id}. got id {voice_id}")
                return voice_id
            logger.error(f"use_predefined_voice - {response.status_code} {response.text}")
        except Exception as e:
            logger.error(f"failed to use_predefined_voice {repr(e)}")
        return None

    @classmethod
    def get_model(cls, model_name: str, model_path: Path):
        url = f"{cls.url}/models/{model_name}/url"

        try:
            response = requests.get(
                url,
                headers = {
                    "Authorization": f"Bearer {cls.access_token}"
                },
                timeout=10,
                verify=cls.server_cert,
            )

            if response.status_code == 200:
                data = response.json()
                sources = data.get("model_urls", [])

                logger.debug(f"found sources {sources}")

                for source in sources:
                    cls.download(
                        url=source,
                        download_path=model_path,
                        asynchronous=False
                    )
                
            else:
                logger.error(f"get_model - {response.status_code} {response.reason}")

        except Exception as e:
            logger.error(f"failed to get_model {repr(e)}")
