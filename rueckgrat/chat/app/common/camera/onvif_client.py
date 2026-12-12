import base64
import hashlib
import os
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from xml.sax.saxutils import escape

from app.common import get_logger
from .camera_credentials import CameraCredentials
logger = get_logger()

ENVELOPE = ('<?xml version="1.0" encoding="UTF-8"?><s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
            'xmlns:tds="http://www.onvif.org/ver10/device/wsdl" xmlns:trt="http://www.onvif.org/ver10/media/wsdl" '
            'xmlns:tt="http://www.onvif.org/ver10/schema"><s:Header>{header}</s:Header><s:Body>{body}</s:Body></s:Envelope>')
SECURITY = ('<wsse:Security s:mustUnderstand="1" '
            'xmlns:wsse="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd" '
            'xmlns:wsu="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"><wsse:UsernameToken>'
            '<wsse:Username>{username}</wsse:Username><wsse:Password Type="http://docs.oasis-open.org/wss/2004/01/'
            'oasis-200401-wss-username-token-profile-1.0#PasswordDigest">{digest}</wsse:Password><wsse:Nonce EncodingType='
            '"http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary">{nonce}</wsse:Nonce>'
            '<wsu:Created>{created}</wsu:Created></wsse:UsernameToken></wsse:Security>')
STREAM_SETUP = ('<trt:StreamSetup><tt:Stream>RTP-Unicast</tt:Stream><tt:Transport><tt:Protocol>RTSP</tt:Protocol>'
                '</tt:Transport></trt:StreamSetup>')


class OnvifClient:
    """the few ONVIF calls the cameras need, as plain SOAP: the camera's clock, maker and model, its media profiles and
    their RTSP and snapshot urls. authenticated with a WS-Security password digest on the camera's clock (cameras
    refuse a digest a few minutes off). no zeep or lxml"""

    def __init__(self, device_url: str, credentials: CameraCredentials | None = None, timeout: float = 5.0):
        self._device_url = device_url
        self._credentials = credentials or CameraCredentials()
        self._timeout = timeout
        self._offset: float | None = None   # the camera's clock minus ours, seconds
        self._media_url = ""

    def system_time_offset(self) -> float | None:
        """the camera's clock minus ours in seconds (GetSystemDateAndTime needs no login), None if it is no ONVIF device"""
        root = self._call(self._device_url, "<tds:GetSystemDateAndTime/>", secure=False)
        utc = self._find(root, "UTCDateTime")
        if utc is None:
            return None
        try:
            values = {key: int(self._text(utc, key)) for key in ("Year", "Month", "Day", "Hour", "Minute", "Second")}
            camera = datetime(values["Year"], values["Month"], values["Day"], values["Hour"], values["Minute"],
                              values["Second"], tzinfo=timezone.utc)
        except (TypeError, ValueError):
            return 0.0
        self._offset = (camera - datetime.now(timezone.utc)).total_seconds()
        return self._offset

    def device_information(self) -> dict:
        """{"vendor", "model"}, empty strings when the camera does not tell"""
        root = self._call(self._device_url, "<tds:GetDeviceInformation/>")
        return {"vendor": self._text(root, "Manufacturer"), "model": self._text(root, "Model")}

    def profiles(self) -> list[dict]:
        """the media profiles [{token, codec, width, height}] in the camera's order, [] on an error"""
        root = self._call(self._media(), "<trt:GetProfiles/>")
        profiles = []
        for profile in self._all(root, "Profiles"):
            encoder = self._find(profile, "VideoEncoderConfiguration")
            if not profile.get("token") or encoder is None:
                continue
            resolution = self._find(encoder, "Resolution")
            profiles.append({"token": profile.get("token"), "codec": self._text(encoder, "Encoding"),
                             "width": self._int(self._text(resolution, "Width")),
                             "height": self._int(self._text(resolution, "Height"))})
        return profiles

    def stream_uri(self, token: str) -> str:
        body = f"<trt:GetStreamUri>{STREAM_SETUP}<trt:ProfileToken>{escape(token)}</trt:ProfileToken></trt:GetStreamUri>"
        return CameraCredentials.strip(self._text(self._call(self._media(), body), "Uri"))

    def snapshot_uri(self, token: str) -> str:
        body = f"<trt:GetSnapshotUri><trt:ProfileToken>{escape(token)}</trt:ProfileToken></trt:GetSnapshotUri>"
        return CameraCredentials.strip(self._text(self._call(self._media(), body), "Uri"))

    def _media(self) -> str:
        """the media service's url (GetCapabilities), the device service's if it names none"""
        if not self._media_url:
            root = self._call(self._device_url, "<tds:GetCapabilities><tds:Category>Media</tds:Category></tds:GetCapabilities>")
            media = self._find(root, "Media")
            self._media_url = self._text(media, "XAddr") or self._device_url
        return self._media_url

    def _security(self) -> str:
        if not self._credentials.is_set():
            return ""
        if self._offset is None:
            self.system_time_offset()
        nonce = os.urandom(16)
        created = (datetime.now(timezone.utc) + timedelta(seconds=self._offset or 0)).strftime("%Y-%m-%dT%H:%M:%SZ")
        digest = base64.b64encode(hashlib.sha1(nonce + created.encode() + self._credentials.password().encode()).digest())
        return SECURITY.format(username=escape(self._credentials.username()), digest=digest.decode(),
                               nonce=base64.b64encode(nonce).decode(), created=created)

    def _call(self, url: str, body: str, secure: bool = True):
        """the answer's xml root, None on an error (a SOAP fault, not reachable). never logs the request (credentials)"""
        data = ENVELOPE.format(header=self._security() if secure else "", body=body).encode()
        request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/soap+xml; charset=utf-8"})
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                return ET.fromstring(response.read())
        except urllib.error.HTTPError as e:
            logger.debug(f"onvif {body[1:body.find('>')]} at {url}: http {e.code}")
        except (OSError, ET.ParseError, ValueError) as e:
            logger.debug(f"onvif {body[1:body.find('>')]} at {url} failed: {e!r}")
        return None

    @staticmethod
    def _all(root, name: str) -> list:
        return [] if root is None else [e for e in root.iter() if e.tag.rsplit("}", 1)[-1] == name]

    @classmethod
    def _find(cls, root, name: str):
        found = cls._all(root, name)
        return found[0] if found else None

    @classmethod
    def _text(cls, root, name: str) -> str:
        element = cls._find(root, name)
        return (element.text or "").strip() if element is not None else ""

    @staticmethod
    def _int(text: str) -> int:
        try:
            return int(text)
        except ValueError:
            return 0
