import asyncio
import select
import socket
import time
import uuid
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit, unquote

from app.common import get_logger
from ..camera import Camera
from .discoverer import Discoverer
from .local_networks import LocalNetworks
logger = get_logger()

PROBE = """<?xml version="1.0" encoding="UTF-8"?>
<e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope" xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing" \
xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" xmlns:dn="http://www.onvif.org/ver10/network/wsdl">
<e:Header><w:MessageID>uuid:{message_id}</w:MessageID>\
<w:To e:mustUnderstand="true">urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>\
<w:Action e:mustUnderstand="true">http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action></e:Header>
<e:Body><d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe></e:Body></e:Envelope>"""


class OnvifDiscoverer(Discoverer):
    """ONVIF WS-Discovery: a Probe for NetworkVideoTransmitter to 239.255.255.250:3702 from every local interface
    (multicast leaves only through the default route otherwise), sent twice (udp). each ProbeMatch is a camera with its
    ONVIF service url, its endpoint uuid and the name, model and maker of its scopes. needs the host network in docker"""
    MULTICAST = ("239.255.255.250", 3702)

    def __init__(self, addresses: list[str] | None = None, target: tuple[str, int] = MULTICAST):
        """addresses: the local IPv4 addresses to probe from, None: LocalNetworks. target: where the probe goes"""
        self._addresses = addresses
        self._target = target

    def name(self) -> str:
        return "onvif"

    async def discover(self, timeout: float) -> list[Camera]:
        return await asyncio.to_thread(self._discover, timeout)

    def _discover(self, timeout: float) -> list[Camera]:
        addresses = self._addresses if self._addresses is not None else LocalNetworks().addresses()
        sockets = [sock for sock in (self._socket(address) for address in addresses) if sock]
        probe = PROBE.format(message_id=uuid.uuid4()).encode()
        found: dict[str, Camera] = {}
        try:
            for _ in range(2):
                for sock in sockets:
                    try:
                        sock.sendto(probe, self._target)
                    except OSError as e:
                        logger.debug(f"onvif probe not sent: {e!r}")
            deadline = time.monotonic() + timeout
            while sockets and (left := deadline - time.monotonic()) > 0:
                readable, _, _ = select.select(sockets, [], [], left)
                for sock in readable:
                    try:
                        data, (sender, _) = sock.recvfrom(65535)
                    except OSError:
                        continue
                    camera = self.parse(data, sender)
                    if camera:
                        found.setdefault(camera.host(), camera).merge(camera)
        finally:
            for sock in sockets:
                sock.close()
        return list(found.values())

    @staticmethod
    def _socket(address: str):
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(address))
            sock.bind((address, 0))
            return sock
        except OSError as e:
            logger.debug(f"no onvif probe from {address}: {e!r}")
            return None

    @classmethod
    def parse(cls, data: bytes, sender: str) -> Camera | None:
        """a ProbeMatch as a Camera, None if data is none"""
        try:
            root = ET.fromstring(data)
        except ET.ParseError:
            return None
        texts = {}
        for element in root.iter():
            local = element.tag.rsplit("}", 1)[-1]
            if local in ("XAddrs", "Scopes", "Address") and element.text and local not in texts:
                texts[local] = element.text.strip()
        xaddrs = texts.get("XAddrs", "").split()
        if not xaddrs:
            return None
        # a camera with several interfaces names them all: the one the answer came from
        url = next((x for x in xaddrs if urlsplit(x).hostname == sender), xaddrs[0])
        scopes = cls._scopes(texts.get("Scopes", ""))
        address = texts.get("Address", "")
        return Camera(urlsplit(url).hostname or sender, uid=address if address.startswith("urn:") else "",
                      name=scopes.get("name", ""), vendor=scopes.get("mfr", scopes.get("manufacturer", "")),
                      model=scopes.get("hardware", ""), onvif_url=url, found_by=("onvif",))

    @staticmethod
    def _scopes(text: str) -> dict[str, str]:
        """onvif://www.onvif.org/name/Front%20Door -> {"name": "Front Door"}"""
        scopes = {}
        for scope in text.split():
            parts = urlsplit(scope).path.strip("/").split("/", 1)
            if len(parts) == 2 and parts[0] not in scopes:
                scopes[parts[0].lower()] = unquote(parts[1]).replace("_", " ")
        return scopes
