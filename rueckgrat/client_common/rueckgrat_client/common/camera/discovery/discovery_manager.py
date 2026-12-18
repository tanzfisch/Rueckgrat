import asyncio

from ...logger import get_logger
from ..camera import Camera
from .discoverer import Discoverer
from .onvif_discoverer import OnvifDiscoverer
from .mdns_discoverer import MdnsDiscoverer
from .port_probe_discoverer import PortProbeDiscoverer
from .arp_table import ArpTable
logger = get_logger()


class DiscoveryManager:
    """a scan of the local network: every discoverer at once, what they found merged by host. runs when asked (the
    user's scan), never on its own"""

    def __init__(self, discoverers: list[Discoverer] | None = None, arp: ArpTable | None = None):
        """None: ONVIF WS-Discovery, mDNS and the RTSP / ONVIF port probe. arp: where the cameras' MACs come from"""
        self._discoverers = discoverers if discoverers is not None else [OnvifDiscoverer(), MdnsDiscoverer(), PortProbeDiscoverer()]
        self._arp = arp or ArpTable()

    async def scan(self, timeout: float) -> list[Camera]:
        results = await asyncio.gather(*(self._run(d, timeout) for d in self._discoverers))
        cameras: dict[str, Camera] = {}
        for found in results:
            for camera in found:
                cameras.setdefault(camera.host(), camera).merge(camera)
        macs = self._arp.macs()
        for camera in cameras.values():
            camera.set_mac(macs.get(camera.host(), camera.mac()))
        logger.info(f"camera scan: {len(cameras)} camera(s), "
                    + ", ".join(f"{d.name()} {len(found)}" for d, found in zip(self._discoverers, results)))
        return list(cameras.values())

    @staticmethod
    async def _run(discoverer: Discoverer, timeout: float) -> list[Camera]:
        try:
            return await asyncio.wait_for(discoverer.discover(timeout), timeout + 5)
        except Exception as e:
            logger.error(f"camera discovery {discoverer.name()} failed: {e!r}")
            return []
