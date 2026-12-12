from urllib.parse import quote, urlsplit, urlunsplit


class CameraCredentials:
    """the user name and password of a camera (RTSP, ONVIF, its snapshot). never logged: repr and str only tell whether
    they are set"""

    def __init__(self, username: str = "", password: str = ""):
        self._username = username or ""
        self._password = password or ""

    def username(self) -> str:
        return self._username

    def password(self) -> str:
        return self._password

    def is_set(self) -> bool:
        return bool(self._username)

    def apply_to(self, url: str) -> str:
        """url with the credentials in it (rtsp://user:pass@host/...), what go2rtc opens. a url that has its own stays as it is"""
        if not self.is_set() or not url:
            return url
        parts = urlsplit(url)
        if "@" in parts.netloc:
            return url
        auth = quote(self._username, safe="") + (":" + quote(self._password, safe="") if self._password else "")
        return urlunsplit((parts.scheme, f"{auth}@{parts.netloc}", parts.path, parts.query, parts.fragment))

    @staticmethod
    def strip(url: str) -> str:
        """url without the user name and password some cameras put into the urls they report"""
        parts = urlsplit(url or "")
        if "@" not in parts.netloc:
            return url or ""
        return urlunsplit((parts.scheme, parts.netloc.rsplit("@", 1)[1], parts.path, parts.query, parts.fragment))

    def __repr__(self) -> str:
        return f"CameraCredentials({'set' if self.is_set() else 'none'})"

    __str__ = __repr__
