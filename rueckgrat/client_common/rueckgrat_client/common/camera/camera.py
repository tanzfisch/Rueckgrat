class Camera:
    """a camera on the local network as discovery found it: its address and what the discoverers learned about it.
    the discoverers each find a part (ONVIF its service and id, mDNS its name, the port probe its RTSP port), merge()
    puts the parts of one host together"""

    def __init__(self, host: str, uid: str = "", name: str = "", vendor: str = "", model: str = "", onvif_url: str = "",
                 rtsp_port: int = 0, found_by=(), mac: str = ""):
        self._host = host
        self._uid = uid or ""
        self._name = name or ""
        self._vendor = vendor or ""
        self._model = model or ""
        self._onvif_url = onvif_url or ""
        self._rtsp_port = int(rtsp_port or 0)
        self._found_by = set(found_by)
        self._mac = mac or ""

    def host(self) -> str:
        return self._host

    def uid(self) -> str:
        """the camera's own id (its ONVIF endpoint uuid) if it told one, else its address"""
        return self._uid or f"host:{self._host}"

    def name(self) -> str:
        return self._name

    def vendor(self) -> str:
        return self._vendor

    def model(self) -> str:
        return self._model

    def onvif_url(self) -> str:
        return self._onvif_url

    def rtsp_port(self) -> int:
        return self._rtsp_port

    def mac(self) -> str:
        """its hardware address on the local network (the node's ARP table), "" if unknown or behind a router"""
        return self._mac

    def set_mac(self, mac: str) -> None:
        self._mac = mac or ""

    def found_by(self) -> list[str]:
        return sorted(self._found_by)

    def merge(self, other: "Camera") -> None:
        """what other (the same host, another discoverer) knows and this one does not"""
        self._uid = self._uid or other._uid
        self._name = self._name or other._name
        self._vendor = self._vendor or other._vendor
        self._model = self._model or other._model
        self._onvif_url = self._onvif_url or other._onvif_url
        self._rtsp_port = self._rtsp_port or other._rtsp_port
        self._found_by |= other._found_by
        self._mac = self._mac or other._mac

    def to_dict(self) -> dict:
        return {"uid": self.uid(), "host": self._host, "name": self._name, "vendor": self._vendor, "model": self._model,
                "onvif_url": self._onvif_url, "rtsp_port": self._rtsp_port, "found_by": self.found_by(),
                "mac": self._mac}

    @classmethod
    def from_dict(cls, data: dict) -> "Camera":
        uid = data.get("uid", "")
        return cls(data["host"], "" if uid.startswith("host:") else uid, data.get("name", ""), data.get("vendor", ""),
                   data.get("model", ""), data.get("onvif_url", ""), data.get("rtsp_port", 0), data.get("found_by", ()),
                   data.get("mac", ""))
