import asyncio

from app.common import get_logger
from ..camera import Camera
from .discoverer import Discoverer
logger = get_logger()

SERVICE_TYPES = ("_rtsp._tcp.local.", "_onvif._tcp.local.", "_axis-video._tcp.local.")


class MdnsDiscoverer(Discoverer):
    """mDNS / Bonjour: the cameras that announce an RTSP, ONVIF or Axis video service (Axis, NAS recorders, OpenIPC and
    DIY cameras; many consumer ONVIF cameras announce nothing). zeroconf is imported here only"""

    def __init__(self, service_types=SERVICE_TYPES, interfaces=None):
        """interfaces: zeroconf's InterfaceChoice or addresses, None: all"""
        self._service_types = list(service_types)
        self._interfaces = interfaces

    def name(self) -> str:
        return "mdns"

    async def discover(self, timeout: float) -> list[Camera]:
        try:
            from zeroconf import IPVersion, ServiceStateChange, InterfaceChoice
            from zeroconf.asyncio import AsyncZeroconf, AsyncServiceBrowser, AsyncServiceInfo
        except ImportError:
            logger.warning("zeroconf is not installed, no mDNS discovery")
            return []
        names: list[tuple[str, str]] = []

        def on_change(zeroconf, service_type, name, state_change):
            if state_change is ServiceStateChange.Added and (service_type, name) not in names:
                names.append((service_type, name))

        zc = AsyncZeroconf(interfaces=self._interfaces or InterfaceChoice.All, ip_version=IPVersion.V4Only)
        found: dict[str, Camera] = {}
        try:
            browser = AsyncServiceBrowser(zc.zeroconf, self._service_types, handlers=[on_change])
            await asyncio.sleep(timeout * 0.6)
            for service_type, name in list(names):
                info = AsyncServiceInfo(service_type, name)
                if not await info.async_request(zc.zeroconf, int(timeout * 400)):
                    continue
                for host in info.parsed_addresses(IPVersion.V4Only):
                    camera = self.camera(service_type, name, host, info.port or 0)
                    found.setdefault(host, camera).merge(camera)
            await browser.async_cancel()
        except Exception as e:
            logger.error(f"mDNS discovery failed: {e!r}")
        finally:
            await zc.async_close()
        return list(found.values())

    @staticmethod
    def camera(service_type: str, name: str, host: str, port: int) -> Camera:
        """the Camera of one announced service: its instance name, its RTSP port or ONVIF service"""
        instance = name[:-len(service_type)].rstrip(".") if name.endswith(service_type) else name
        if service_type.startswith("_onvif."):
            return Camera(host, name=instance, onvif_url=f"http://{host}:{port or 80}/onvif/device_service", found_by=("mdns",))
        if service_type.startswith("_axis-video."):
            return Camera(host, name=instance, vendor="Axis", rtsp_port=554, found_by=("mdns",))
        return Camera(host, name=instance, rtsp_port=port or 554, found_by=("mdns",))
