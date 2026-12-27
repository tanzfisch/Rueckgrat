import base64
import hashlib
import os
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from xml.sax.saxutils import escape

from ..logger import get_logger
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
PTZ = 'xmlns:tptz="http://www.onvif.org/ver20/ptz/wsdl"'      # #309 the PTZ service, which also moves the zoom
ZOOM_SPACES = ("AbsoluteZoomPositionSpace", "RelativeZoomTranslationSpace", "ContinuousZoomVelocitySpace")
ZOOM_STEP = 0.1             # #309 one zoom in or out: a tenth of the zoom range (continuous zoom: ZOOM_PULSE seconds at full speed)
ZOOM_PULSE = 0.5
ZOOM_TRAVEL = 7.0           # #309 continuous zoom: seconds at full speed from wide to tele (a Reolink P437 takes about 5 s),
                            # and long enough to reach an end whatever the start
ZOOM_SETTLE = 3.0           # #309 how long a zoom waits at most for the lens to arrive before it reads the position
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
        self._ptz_url: str | None = None     # #309 the PTZ service's url, "" if the camera has none, None: not asked yet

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
        """{"vendor", "model", "firmware", "serial", "hardware_id"}, empty strings when the camera does not tell"""
        root = self._call(self._device_url, "<tds:GetDeviceInformation/>")
        return {"vendor": self._text(root, "Manufacturer"), "model": self._text(root, "Model"),
                "firmware": self._text(root, "FirmwareVersion"), "serial": self._text(root, "SerialNumber"),
                "hardware_id": self._text(root, "HardwareId")}

    def camera_info(self) -> dict:
        """what the camera tells about itself, for its settings: its device information (vendor, model, firmware, serial,
        hardware_id), its media profiles (profiles: [{name, codec, width, height, fps, bitrate, audio, audio_output, ptz}]),
        its video sources (sources: [{width, height, fps, lens: [focal lengths in mm]}]), the ONVIF services it has
        (capabilities: e.g. ["Media", "PTZ"]) and its MAC address (mac). what it does not tell or does not answer is left
        out, so a camera that answers only some of it still gives the rest. {} if it answers none"""
        info = {}
        try:
            info.update({key: value for key, value in self.device_information().items() if value})
        except Exception as e:
            logger.debug(f"onvif device information at {self._device_url} failed: {e!r}")
        for key, read in (("capabilities", self._capabilities), ("mac", self._mac_address),
                          ("profiles", self._profile_info), ("sources", self._video_sources)):
            try:
                value = read()
            except Exception as e:      # a camera that answers something unexpected: the rest is still read
                logger.debug(f"onvif {key} at {self._device_url} failed: {e!r}")
                value = None
            if value:
                info[key] = value
        return info

    def _capabilities(self) -> list[str]:
        """the ONVIF services the camera has, by the parts of its GetCapabilities answer that name an address"""
        root = self._call(self._device_url, "<tds:GetCapabilities><tds:Category>All</tds:Category></tds:GetCapabilities>")
        capabilities = self._find(root, "Capabilities")
        if capabilities is None:
            return []
        names = []
        for part in capabilities:
            name = part.tag.rsplit("}", 1)[-1]
            if name == "Extension":
                names += [child.tag.rsplit("}", 1)[-1] for child in part if self._text(child, "XAddr")]
            elif self._text(part, "XAddr"):
                names.append(name)
        return names

    def _mac_address(self) -> str:
        return self._text(self._call(self._device_url, "<tds:GetNetworkInterfaces/>"), "HwAddress").lower()

    def _profile_info(self) -> list[dict]:
        """each media profile's video (codec, size, fps, bitrate in kbit/s), its audio input (encoding and sample rate in
        kHz), whether it has an audio output (two-way audio) and a PTZ configuration"""
        profiles = []
        for profile in self._all(self._call(self._media(), "<trt:GetProfiles/>"), "Profiles"):
            encoder = self._find(profile, "VideoEncoderConfiguration")
            entry = {"name": profile.get("token") or self._text(profile, "Name")}
            if encoder is not None:
                resolution = self._find(encoder, "Resolution")
                rate = self._find(encoder, "RateControl")
                entry.update(codec=self._text(encoder, "Encoding"), width=self._int(self._text(resolution, "Width")),
                             height=self._int(self._text(resolution, "Height")), fps=self._int(self._text(rate, "FrameRateLimit")),
                             bitrate=self._int(self._text(rate, "BitrateLimit")))
            audio = self._find(profile, "AudioEncoderConfiguration")
            if audio is not None:
                encoding, khz = self._text(audio, "Encoding"), self._int(self._text(audio, "SampleRate"))
                entry["audio"] = " ".join(part for part in (encoding, f"{khz} kHz" if khz else "") if part) or "yes"
            if self._find(profile, "AudioOutputConfiguration") is not None or self._find(profile, "AudioDecoderConfiguration") is not None:
                entry["audio_output"] = True
            if self._find(profile, "PTZConfiguration") is not None:
                entry["ptz"] = True
            profiles.append({key: value for key, value in entry.items() if value not in ("", 0, None)})
        return profiles

    def _video_sources(self) -> list[dict]:
        """each video source's native size and frame rate, and the focal lengths (mm) of its lens if it describes it"""
        sources = []
        for source in self._all(self._call(self._media(), "<trt:GetVideoSources/>"), "VideoSources"):
            resolution = self._find(source, "Resolution")
            entry = {"width": self._int(self._text(resolution, "Width")), "height": self._int(self._text(resolution, "Height"))}
            try:
                entry["fps"] = round(float(self._text(source, "Framerate")), 2)
            except ValueError:
                pass
            lens = []
            for description in self._all(source, "LensDescription"):
                try:
                    lens.append(round(float(description.get("FocalLength", "")), 2))
                except ValueError:
                    pass
            if lens:
                entry["lens"] = lens
            sources.append({key: value for key, value in entry.items() if value})
        return [source for source in sources if source]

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

    def zoom(self) -> dict:
        """#309 whether the camera's lens can zoom (ONVIF PTZ with a zoom space) and where it is: {"supported", "position"}
        (position 0.0 wide to 1.0 tele, None if the camera does not tell)"""
        token = self._zoom_profile()
        if not token:
            return {"supported": False, "position": None}
        return {"supported": True, "position": self._zoom_position(token)}

    def set_zoom(self, direction: str = "", position: float | None = None, estimated: float | None = None) -> dict:
        """#309 moves the zoom: direction "in" or "out" by ZOOM_STEP, or to position (0.0 wide to 1.0 tele). a camera that
        can move the zoom to a position gets AbsoluteMove, else a step is RelativeMove, else ContinuousMove for
        ZOOM_PULSE seconds. a position on a camera with only continuous zoom is reached by ContinuousMove for the share
        of ZOOM_TRAVEL between where it is and the position, from estimated (where it was left last, None: unknown, then
        it goes to the wide end first). answers like zoom(), once the lens stopped. a camera without zoom answers
        supported False"""
        token = self._zoom_profile()
        if not token:
            return {"supported": False, "position": None}
        spaces = self._zoom_spaces()
        before = self._zoom_position(token)
        target = None
        if position is not None:
            target = min(1.0, max(0.0, float(position)))
        elif before is not None and direction in ("in", "out"):
            target = min(1.0, max(0.0, before + (ZOOM_STEP if direction == "in" else -ZOOM_STEP)))
        moved = False
        if target is not None and "AbsoluteZoomPositionSpace" in spaces:
            moved = self._ptz_call(f"<tptz:AbsoluteMove {PTZ}><tptz:ProfileToken>{escape(token)}</tptz:ProfileToken>"
                                   f'<tptz:Position><tt:Zoom x="{target:.3f}"/></tptz:Position></tptz:AbsoluteMove>') is not None
        if not moved and position is None and direction in ("in", "out"):
            step = ZOOM_STEP if direction == "in" else -ZOOM_STEP
            if "RelativeZoomTranslationSpace" in spaces:
                moved = self._ptz_call(f"<tptz:RelativeMove {PTZ}><tptz:ProfileToken>{escape(token)}</tptz:ProfileToken>"
                                       f'<tptz:Translation><tt:Zoom x="{step:.3f}"/></tptz:Translation></tptz:RelativeMove>') is not None
            if not moved and "ContinuousZoomVelocitySpace" in spaces:
                moved = self._continuous_zoom(token, 1.0 if direction == "in" else -1.0, ZOOM_PULSE)
        if not moved and position is not None and "ContinuousZoomVelocitySpace" in spaces:
            return self._continuous_zoom_to(token, target, before if before is not None else estimated)
        if not moved:
            logger.info(f"onvif zoom at {self._device_url} not moved")
        return {"supported": True, "position": self._settled_zoom(token) if moved else before}

    def _continuous_zoom_to(self, token: str, target: float, current: float | None) -> dict:
        """#309 a position on a camera with only continuous zoom. an end (0.0, 1.0) is reached by moving there for
        ZOOM_TRAVEL, whatever the start. else it moves from current towards the target, or from the wide end if current
        is unknown. the answer's position is the target, None if a move failed"""
        if target <= 0.0 or target >= 1.0:
            moved = self._continuous_zoom(token, 1.0 if target >= 1.0 else -1.0, ZOOM_TRAVEL)
        else:
            if current is None:
                if not self._continuous_zoom(token, -1.0, ZOOM_TRAVEL):
                    return {"supported": True, "position": None}
                current = 0.0
            seconds = abs(target - current) * ZOOM_TRAVEL
            moved = seconds < 0.05 or self._continuous_zoom(token, 1.0 if target > current else -1.0, seconds)
        return {"supported": True, "position": round(target, 3) if moved else None}

    def _continuous_zoom(self, token: str, speed: float, seconds: float) -> bool:
        """ContinuousMove at speed (-1.0 out to 1.0 in) for seconds, then Stop"""
        moved = self._ptz_call(f"<tptz:ContinuousMove {PTZ}><tptz:ProfileToken>{escape(token)}</tptz:ProfileToken>"
                               f'<tptz:Velocity><tt:Zoom x="{speed:.1f}"/></tptz:Velocity></tptz:ContinuousMove>') is not None
        if moved:
            time.sleep(seconds)
            self._ptz_call(f"<tptz:Stop {PTZ}><tptz:ProfileToken>{escape(token)}</tptz:ProfileToken>"
                           "<tptz:Zoom>true</tptz:Zoom></tptz:Stop>")
        return moved

    def _zoom_profile(self) -> str:
        """the token of the media profile that moves the zoom: the one with a PTZ configuration whose node zooms (the
        first profile, if it names none), "" if the camera has no PTZ service or none of its nodes zooms"""
        if not self._ptz():
            return ""
        root = self._call(self._media(), "<trt:GetProfiles/>")
        profiles = [p for p in self._all(root, "Profiles") if p.get("token")]
        with_ptz = [p for p in profiles if self._find(p, "PTZConfiguration") is not None]
        nodes = self._zoom_nodes()
        if nodes is None:       # the camera does not tell its nodes: a profile with a PTZ configuration, if it has zoom now
            for profile in with_ptz:
                if self._zoom_position(profile.get("token")) is not None:
                    return profile.get("token")
            return ""
        for profile in with_ptz:
            node = self._text(self._find(profile, "PTZConfiguration"), "NodeToken")
            if not node or node in nodes:
                return profile.get("token")
        if nodes and not with_ptz and profiles:
            return profiles[0].get("token")
        return ""

    def _zoom_nodes(self) -> set | None:
        """the tokens of the PTZ nodes that zoom (they have a zoom space), None if the camera does not answer GetNodes"""
        root = self._ptz_call(f"<tptz:GetNodes {PTZ}/>")
        if root is None:
            return None
        nodes = set()
        for node in self._all(root, "PTZNode"):
            if any(e.tag.rsplit("}", 1)[-1] in ZOOM_SPACES for e in node.iter()):
                nodes.add(node.get("token") or "")
        return nodes

    def _zoom_spaces(self) -> set:
        """the zoom spaces of all the camera's PTZ nodes (ZOOM_SPACES). all of them if it does not answer GetNodes: then
        each move is tried"""
        root = self._ptz_call(f"<tptz:GetNodes {PTZ}/>")
        if root is None:
            return set(ZOOM_SPACES)
        return {e.tag.rsplit("}", 1)[-1] for e in root.iter()} & set(ZOOM_SPACES)

    def _zoom_position(self, token: str) -> float | None:
        return self._status_zoom(self._zoom_status(token))[0]

    def _zoom_status(self, token: str):
        return self._ptz_call(f"<tptz:GetStatus {PTZ}><tptz:ProfileToken>{escape(token)}</tptz:ProfileToken></tptz:GetStatus>")

    @classmethod
    def _status_zoom(cls, root) -> tuple[float | None, bool]:
        """(zoom position, moving) of a GetStatus answer"""
        zoom = cls._find(root, "Zoom")
        moving = cls._text(cls._find(root, "MoveStatus"), "Zoom").upper() == "MOVING"
        try:
            return (round(float(zoom.get("x")), 3) if zoom is not None else None), moving
        except (TypeError, ValueError):
            return None, moving

    def _settled_zoom(self, token: str) -> float | None:
        """the zoom position once the lens stopped moving (its MoveStatus not MOVING), at most ZOOM_SETTLE seconds"""
        deadline = time.monotonic() + ZOOM_SETTLE
        while True:
            root = self._zoom_status(token)
            position, moving = self._status_zoom(root)
            if root is None or not moving or time.monotonic() > deadline:
                return position
            time.sleep(0.25)

    def _ptz(self) -> str:
        """the PTZ service's url (GetCapabilities), "" if the camera names none"""
        if self._ptz_url is None:
            root = self._call(self._device_url, "<tds:GetCapabilities><tds:Category>All</tds:Category></tds:GetCapabilities>")
            self._ptz_url = self._text(self._find(root, "PTZ"), "XAddr") if root is not None else ""
        return self._ptz_url

    def _ptz_call(self, body: str):
        return self._call(self._ptz(), body) if self._ptz() else None

    def trigger_deterrence(self, spotlight: bool = False, siren: bool = False, active: bool = True,
                           camera: dict | None = None) -> dict:
        """#310 triggers or stops a camera's spotlight/floodlight or integrated siren through the CameraDeterrence of
        the camera's vendor (camera: Camera.to_dict, {} if unknown). never raises; returns {supported, spotlight,
        siren, detail}"""
        if not spotlight and not siren:
            return {"supported": False, "spotlight": False, "siren": False, "detail": "nothing requested"}
        from .camera_deterrences import CameraDeterrences
        spot_ok, siren_ok, details = CameraDeterrences.for_camera(camera or {}, self).set(spotlight, siren, active)
        return {
            "supported": spot_ok or siren_ok,
            "spotlight": spot_ok,
            "siren": siren_ok,
            "detail": ", ".join(details) if details else "not supported by camera",
        }

    def flip_upside_down(self, flipped: bool | None = None, camera: dict | None = None) -> dict:
        """whether the camera turns its picture by 180 degrees itself (mounted upside down), set so first if flipped is
        given, through the CameraFlip of the camera's vendor (camera: Camera.to_dict, {} if unknown). never raises;
        returns {supported, flipped, detail}"""
        from .camera_flips import CameraFlips
        control = CameraFlips.for_camera(camera or {}, self)
        state = control.get() if flipped is None else control.set(bool(flipped))
        if state is None or (flipped is not None and state != bool(flipped)):
            return {"supported": False, "flipped": None,
                    "detail": control.detail() or "the camera did not turn its picture as asked"}
        return {"supported": True, "flipped": state, "detail": ""}

    def network_protocols(self) -> dict:
        """the camera's network protocols (GetNetworkProtocols): {name: (enabled, port)}, names lower case, e.g.
        {"http": (False, 80), "https": (True, 443), "rtsp": (True, 554)}. {} if the camera does not answer"""
        protocols = {}
        for protocol in self._all(self._call(self._device_url, "<tds:GetNetworkProtocols/>"), "NetworkProtocols"):
            name = self._text(protocol, "Name").lower()
            if name:
                port = self._find(protocol, "Port")
                protocols[name] = (self._text(protocol, "Enabled").lower() == "true",
                                   self._int(port.text or "") if port is not None else 0)
        return protocols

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
