import asyncio

from app.common import get_logger
from ..camera import Camera
from ..onvif_client import OnvifClient
from ..rtsp_probe import RtspProbe
from .discoverer import Discoverer
from .local_networks import LocalNetworks
logger = get_logger()

RTSP_PORTS = (554, 8554)
ONVIF_PORTS = (80, 8080, 8000, 8899, 2020)


class PortProbeDiscoverer(Discoverer):
    """the cameras that announce nothing: every host of the local networks is tried on the RTSP and the usual ONVIF ports.
    an open RTSP port counts once it answers RTSP OPTIONS, an open http port once it answers ONVIF (unauthenticated
    GetSystemDateAndTime), so routers and printers with a web page are not taken for cameras"""

    def __init__(self, hosts: list[str] | None = None, rtsp_ports=RTSP_PORTS, onvif_ports=ONVIF_PORTS,
                 connect_timeout: float = 0.5, parallel: int = 256):
        """hosts: the addresses to probe, None: every host of LocalNetworks"""
        self._hosts = hosts
        self._rtsp_ports = tuple(rtsp_ports)
        self._onvif_ports = tuple(onvif_ports)
        self._connect_timeout = connect_timeout
        self._parallel = parallel

    def name(self) -> str:
        return "port_probe"

    async def discover(self, timeout: float) -> list[Camera]:
        hosts = self._hosts if self._hosts is not None else LocalNetworks().hosts()
        found: dict[str, Camera] = {}
        limit = asyncio.Semaphore(self._parallel)
        tasks = [asyncio.create_task(self._probe(host, port, limit, found))
                 for host in hosts for port in (*self._rtsp_ports, *self._onvif_ports)]
        if tasks:
            done, pending = await asyncio.wait(tasks, timeout=timeout)
            for task in pending:
                task.cancel()
        return list(found.values())

    async def _probe(self, host: str, port: int, limit: asyncio.Semaphore, found: dict) -> None:
        async with limit:
            if not await self._is_open(host, port):
                return
        if port in self._rtsp_ports:
            if await asyncio.to_thread(RtspProbe(host, port).options) is not None:
                camera = Camera(host, rtsp_port=port, found_by=("port_probe",))
                found.setdefault(host, camera).merge(camera)
        else:
            url = f"http://{host}:{port}/onvif/device_service"
            if await asyncio.to_thread(OnvifClient(url).system_time_offset) is not None:
                camera = Camera(host, onvif_url=url, found_by=("port_probe",))
                found.setdefault(host, camera).merge(camera)

    async def _is_open(self, host: str, port: int) -> bool:
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), self._connect_timeout)
        except (OSError, asyncio.TimeoutError):
            return False
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass
        return True
