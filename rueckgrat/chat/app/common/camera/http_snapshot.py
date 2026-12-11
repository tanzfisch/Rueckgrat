import urllib.request

from app.common import get_logger
from .camera_credentials import CameraCredentials
logger = get_logger()


class HttpSnapshot:
    """one still image of a camera from its snapshot url (ONVIF GetSnapshotUri), with Basic or Digest login"""

    def __init__(self, url: str, credentials: CameraCredentials | None = None, timeout: float = 5.0):
        self._url = url
        self._credentials = credentials or CameraCredentials()
        self._timeout = timeout

    def fetch(self) -> bytes | None:
        """the image's bytes, None on an error"""
        handlers = []
        if self._credentials.is_set():
            passwords = urllib.request.HTTPPasswordMgrWithDefaultRealm()
            passwords.add_password(None, self._url, self._credentials.username(), self._credentials.password())
            handlers = [urllib.request.HTTPDigestAuthHandler(passwords), urllib.request.HTTPBasicAuthHandler(passwords)]
        try:
            with urllib.request.build_opener(*handlers).open(self._url, timeout=self._timeout) as response:
                return response.read()
        except (OSError, ValueError) as e:
            logger.debug(f"snapshot failed: {type(e).__name__}")
            return None
