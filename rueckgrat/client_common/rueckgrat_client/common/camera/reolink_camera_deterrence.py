import json
import ssl
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from ..logger import get_logger
from .camera_deterrence import CameraDeterrence
from .onvif_client import OnvifClient

logger = get_logger()

API_PATH = "/cgi-bin/api.cgi"
HTTPS_PORT = 443
HTTP_PORT = 80
TIMEOUT = 5.0
LOGIN_REQUIRED = -6         # the official API's error: please login first (the token expired or was released)
SIREN_TIMES = 30            # siren on: played this many times (alarm_mode "times"), unless stopped earlier


class ReolinkCameraDeterrence(CameraDeterrence):
    """#310 a Reolink camera's spotlight and siren through Reolink's official HTTP API (Camera HTTP API User Guide):
    POST /cgi-bin/api.cgi, Login for a token (the password goes in the login body, not in later urls), SetWhiteLed
    (WhiteLed state 1/0) for the spotlight, AudioAlarmPlay for the siren (alarm_mode "times" to play, "manul" with
    manual_switch 0 to stop). the camera's HTTP or HTTPS port must be enabled (Device Settings > Network > Advanced >
    Server Settings); which of them is on, and on which port, is read from the camera over ONVIF
    (GetNetworkProtocols). HTTPS is preferred"""

    def __init__(self, camera: dict, onvif: OnvifClient):
        self._camera = camera or {}
        self._onvif = onvif
        self._token = ""
        self._base = ""
        self._problem = ""

    @classmethod
    def matches(cls, camera: dict, info: dict) -> bool:
        names = " ".join(str(source.get(key) or "") for source in (camera or {}, info or {})
                         for key in ("vendor", "model", "name")).lower()
        return "reolink" in names

    def set(self, spotlight: bool, siren: bool, active: bool) -> tuple[bool, bool, list[str]]:
        spot_ok = False
        siren_ok = False
        details = []
        self._problem = ""
        state = "on" if active else "off"
        try:
            if not self._login():
                return False, False, [f"reolink: {self._problem}"]
            if spotlight:
                spot_ok = self._command("SetWhiteLed", {"WhiteLed": {"channel": 0, "state": 1 if active else 0}})
                details.append(f"reolink spotlight {state}" if spot_ok else "reolink spotlight failed")
            if siren:
                if active:
                    param = {"alarm_mode": "times", "manual_switch": 0, "times": SIREN_TIMES, "channel": 0}
                else:
                    param = {"alarm_mode": "manul", "manual_switch": 0, "channel": 0}
                siren_ok = self._command("AudioAlarmPlay", param)
                details.append(f"reolink siren {state}" if siren_ok else "reolink siren failed")
        except Exception as e:
            logger.debug(f"reolink deterrence at {self._host()} failed: {type(e).__name__}")
            details.append("reolink: request failed")
        finally:
            self._logout()
        return spot_ok, siren_ok, details

    def _host(self) -> str:
        host = str(self._camera.get("host") or "")
        if not host and self._onvif is not None:
            host = urlsplit(self._onvif._device_url).hostname or ""
        return host

    def _endpoints(self) -> list[str]:
        """the API base urls to try: HTTPS first if the camera has it enabled, then HTTP if enabled, with the ports
        the camera reports. if ONVIF does not tell, HTTPS 443 then HTTP 80"""
        protocols = self._onvif.network_protocols() if self._onvif is not None else {}
        host = self._host()
        if not protocols:
            return [f"https://{host}:{HTTPS_PORT}", f"http://{host}:{HTTP_PORT}"]
        endpoints = []
        for scheme, default in (("https", HTTPS_PORT), ("http", HTTP_PORT)):
            enabled, port = protocols.get(scheme, (False, default))
            if enabled:
                endpoints.append(f"{scheme}://{host}:{port or default}")
        if not endpoints:
            self._problem = ("the camera's HTTP and HTTPS ports are disabled; enable HTTPS (port 443) in the camera's "
                             "settings: Network > Advanced > Server Settings")
        return endpoints

    def _post(self, base: str, query: str, body: list) -> list | None:
        request = urllib.request.Request(f"{base}{API_PATH}?{query}", data=json.dumps(body).encode("utf-8"),
                                         headers={"Content-Type": "application/json"}, method="POST")
        context = ssl._create_unverified_context() if base.startswith("https") else None    # the camera's own certificate
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT, context=context) as response:
                data = json.loads(response.read().decode("utf-8", errors="ignore"))
        except (OSError, ValueError) as e:
            logger.debug(f"reolink api {query.split('&')[0]} at {base} failed: {type(e).__name__}")
            return None
        return data if isinstance(data, list) else None

    @staticmethod
    def _answer(data: list | None, cmd: str) -> dict:
        for item in data or []:
            if isinstance(item, dict) and str(item.get("cmd", "")).strip() == cmd:
                return item
        return {}

    def _login(self) -> bool:
        credentials = self._onvif._credentials if self._onvif is not None else None
        if credentials is None or not credentials.is_set():
            self._problem = "no camera login"
            return False
        endpoints = self._endpoints()
        if not endpoints and not self._problem:
            self._problem = "no address"
        for base in endpoints:
            body = [{"cmd": "Login", "param": {"User": {"Version": "0", "userName": credentials.username(),
                                                     "password": credentials.password()}}}]
            answer = self._answer(self._post(base, "cmd=Login", body), "Login")
            token = str(((answer.get("value") or {}).get("Token") or {}).get("name") or "")
            if answer.get("code") == 0 and token:
                self._base, self._token = base, token
                return True
            if answer:
                self._problem = f"login refused (code {answer.get('code')})"
                return False
        if not self._problem:
            self._problem = "the camera's HTTP API is not reachable"
        return False

    def _logout(self) -> None:
        if self._token:
            self._post(self._base, f"cmd=Logout&token={self._token}", [{"cmd": "Logout", "param": {}}])
        self._token = ""

    def _command(self, cmd: str, param: dict) -> bool:
        for attempt in range(2):
            answer = self._answer(self._post(self._base, f"cmd={cmd}&token={self._token}",
                                             [{"cmd": cmd, "action": 0, "param": param}]), cmd)
            if answer.get("code") == 0 and "error" not in answer:
                return True
            error = answer.get("error") if isinstance(answer.get("error"), dict) else {}
            if attempt == 0 and error.get("rspCode") == LOGIN_REQUIRED and self._login():
                continue
            logger.debug(f"reolink {cmd} at {self._host()} failed: code {answer.get('code')}")
            return False
        return False
