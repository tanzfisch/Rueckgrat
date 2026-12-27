import re
from urllib.parse import urlsplit

from ..logger import get_logger
from .camera_privacy import CameraPrivacy
from .onvif_client import OnvifClient

logger = get_logger()

CLOUD_USER = "admin"        # Tapo's local API on newer firmware: user "admin" with the TP-Link cloud account password
MODELS = re.compile(r"\b(c\d{3}|tc\d{2})\b")      # Tapo camera models: C100, C200, C210, ..., TC60, TC70


class TapoCameraPrivacy(CameraPrivacy):
    """a Tapo camera's privacy mode through Tapo's local API on port 443 (getLensMaskConfig / setLensMaskConfig), with
    pytapo, which handles the logins of the different firmware versions (the camera account, admin with the TP-Link
    cloud password, KLAP, SPAKE2+). newer firmware wants "admin" and the TP-Link cloud account password (the camera's
    cloud_password, if one is stored), older firmware takes the camera account (the camera's ONVIF / RTSP login)"""

    def __init__(self, camera: dict, onvif: OnvifClient | None, username: str = "", password: str = "",
                 cloud_password: str = ""):
        self._camera = camera or {}
        self._onvif = onvif
        self._username = username or ""
        self._password = password or ""
        self._cloud_password = cloud_password or ""
        self._detail = ""

    @classmethod
    def matches(cls, camera: dict, info: dict) -> bool:
        """whether camera (Camera.to_dict), whose ONVIF device information is info ({"vendor", "model", ...}, {} if
        unknown), is a Tapo: its vendor, model or name says Tapo or TP-Link, or its model is a Tapo model (C100, ...)"""
        sources = (camera or {}, info or {})
        names = " ".join(str(source.get(key) or "") for source in sources for key in ("vendor", "model", "name")).lower()
        if "tapo" in names or "tp-link" in names or "tp link" in names or "tplink" in names:
            return True
        models = " ".join(str(source.get("model") or "") for source in sources).lower()
        return bool(MODELS.search(models))

    def detail(self) -> str:
        return self._detail

    def _host(self) -> str:
        host = str(self._camera.get("host") or "")
        if not host and self._onvif is not None:
            host = urlsplit(self._onvif._device_url).hostname or ""
        return host

    def _logins(self) -> list[tuple[str, str, str]]:
        """(user, password, cloud password) to try, in order: admin with the stored TP-Link cloud password, then the
        camera account. never logged"""
        logins = []
        if self._cloud_password:
            logins.append((CLOUD_USER, self._cloud_password, self._cloud_password))
        if self._username:
            logins.append((self._username, self._password, self._cloud_password))
        return logins

    def _connect(self):
        """a logged in pytapo Tapo, None if pytapo is missing or no login worked"""
        try:
            from pytapo import Tapo
        except ImportError:
            self._detail = "tapo: pytapo is not installed on the camera node"
            return None
        host = self._host()
        logins = self._logins()
        if not host or not logins:
            self._detail = "tapo: the camera has no address or no login"
            return None
        for user, password, cloud_password in logins:
            try:
                return Tapo(host, user, password, cloudPassword=cloud_password)
            except Exception as e:      # the message may name the login: only its type is logged
                logger.debug(f"tapo login at {host} failed: {type(e).__name__}")
        self._detail = "tapo: the camera refused the login (newer firmware needs admin and the TP-Link cloud password)"
        return None

    @staticmethod
    def _state(answer) -> bool | None:
        enabled = str((answer or {}).get("enabled", "")).lower() if isinstance(answer, dict) else ""
        return {"on": True, "off": False}.get(enabled)

    def get_privacy_mode(self) -> bool | None:
        self._detail = ""
        tapo = self._connect()
        if tapo is None:
            return None
        try:
            state = self._state(tapo.getPrivacyMode())
        except Exception as e:
            logger.debug(f"tapo privacy mode at {self._host()} not read: {type(e).__name__}")
            state = None
        if state is None:
            self._detail = "tapo: the camera's privacy mode could not be read"
        return state

    def set_privacy_mode(self, enabled: bool) -> bool | None:
        self._detail = ""
        tapo = self._connect()
        if tapo is None:
            return None
        try:
            state = self._state(tapo.getPrivacyMode())
            if state != bool(enabled):
                tapo.setPrivacyMode(bool(enabled))
                state = self._state(tapo.getPrivacyMode())       # what the camera has now
        except Exception as e:
            logger.debug(f"tapo privacy mode at {self._host()} not set: {type(e).__name__}")
            self._detail = "tapo: the camera did not take the privacy mode"
            return None
        if state is None or state != bool(enabled):
            self._detail = "tapo: the camera did not take the privacy mode"
            return None
        return state
