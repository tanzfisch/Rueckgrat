import ipaddress
import socket
import struct

from app.common import get_logger
logger = get_logger()

SIOCGIFADDR = 0x8915
SIOCGIFNETMASK = 0x891B


class LocalNetworks:
    """the IPv4 networks of this machine's interfaces, where the cameras are looked for. loopback and the virtual ones
    (docker's bridges, vpn tunnels) are skipped. a network larger than a /MIN_PREFIX is probed as the /MIN_PREFIX around
    the machine's own address, so a scan stays short. linux only (the node), elsewhere none"""
    SKIP = ("lo", "docker", "br-", "veth", "virbr", "tun", "tap", "wg", "zt", "tailscale")
    MIN_PREFIX = 24

    def __init__(self, interfaces: list[tuple[str, str, int]] | None = None):
        """interfaces: [(name, address, prefix)], None: this machine's"""
        self._interfaces = self._read() if interfaces is None else [i for i in interfaces if not i[0].startswith(self.SKIP)]

    def addresses(self) -> list[str]:
        return [address for _, address, _ in self._interfaces]

    def networks(self) -> list[ipaddress.IPv4Network]:
        networks = []
        for _, address, prefix in self._interfaces:
            network = ipaddress.ip_network(f"{address}/{max(prefix, self.MIN_PREFIX)}", strict=False)
            if network not in networks:
                networks.append(network)
        return networks

    def hosts(self) -> list[str]:
        """every address of the networks but this machine's own"""
        own = set(self.addresses())
        return [str(host) for network in self.networks() for host in network.hosts() if str(host) not in own]

    @classmethod
    def _read(cls) -> list[tuple[str, str, int]]:
        try:
            import fcntl
        except ImportError:
            return []
        found = []
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            for _, name in socket.if_nameindex():
                if name.startswith(cls.SKIP):
                    continue
                packed = struct.pack("256s", name[:15].encode())
                try:
                    address = socket.inet_ntoa(fcntl.ioctl(sock.fileno(), SIOCGIFADDR, packed)[20:24])
                    mask = socket.inet_ntoa(fcntl.ioctl(sock.fileno(), SIOCGIFNETMASK, packed)[20:24])
                except OSError:
                    continue    # down or without IPv4
                found.append((name, address, ipaddress.IPv4Network(f"0.0.0.0/{mask}").prefixlen))
        logger.debug(f"local networks: {', '.join(name for name, _, _ in found) or 'none'}")
        return found
