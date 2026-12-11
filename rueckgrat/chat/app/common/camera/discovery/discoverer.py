from ..camera import Camera


class Discoverer:
    """one way to find cameras on the local network (ONVIF, mDNS, a port probe, later SSDP or a vendor's own).
    DiscoveryManager runs all of them at once and merges what they found by host"""

    def name(self) -> str:
        raise NotImplementedError

    async def discover(self, timeout: float) -> list[Camera]:
        """the cameras found within timeout seconds, [] when none (a failure is logged, never raised)"""
        raise NotImplementedError
