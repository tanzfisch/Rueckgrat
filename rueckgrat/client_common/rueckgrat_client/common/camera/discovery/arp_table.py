import socket

from ...logger import get_logger
logger = get_logger()


class ArpTable:
    """the hardware (MAC) addresses of the hosts on this machine's local network, from the kernel's ARP table
    (/proc/net/arp, linux, no privileges needed). a host that was talked to recently is in it, as the camera discovery
    does. the default gateway's MAC is never given for a host: a camera behind a router would show the router's MAC"""
    NO_MAC = "00:00:00:00:00:00"
    COMPLETE = 0x2      # ATF_COM: the entry has a resolved MAC

    def __init__(self, arp_path: str = "/proc/net/arp", route_path: str = "/proc/net/route"):
        self._arp_path = arp_path
        self._route_path = route_path

    def macs(self) -> dict[str, str]:
        """{ip: mac} of the complete entries, without the default gateways"""
        entries = self._entries()
        gateways = self._gateways()
        gateway_macs = {entries[ip] for ip in gateways if ip in entries}
        return {ip: mac for ip, mac in entries.items() if ip not in gateways and mac not in gateway_macs}

    def mac(self, ip: str) -> str:
        """the MAC of ip, "" if unknown or the gateway's"""
        return self.macs().get(ip, "")

    @staticmethod
    def normalize(mac: str) -> str:
        """lowercase colon separated (aa:bb:cc:dd:ee:ff), "" if it is none or the empty MAC"""
        parts = (mac or "").strip().lower().replace("-", ":").split(":")
        if len(parts) != 6 or not all(len(p) in (1, 2) and all(c in "0123456789abcdef" for c in p) for p in parts):
            return ""
        mac = ":".join(p.zfill(2) for p in parts)
        return "" if mac == ArpTable.NO_MAC else mac

    def _entries(self) -> dict[str, str]:
        entries = {}
        try:
            with open(self._arp_path) as f:
                lines = f.read().splitlines()[1:]
        except OSError as e:
            logger.debug(f"no ARP table: {e}")
            return entries
        for line in lines:
            fields = line.split()
            if len(fields) < 4:
                continue
            try:
                complete = int(fields[2], 16) & self.COMPLETE
            except ValueError:
                continue
            mac = self.normalize(fields[3])
            if complete and mac:
                entries[fields[0]] = mac
        return entries

    def _gateways(self) -> set[str]:
        """the default gateways (destination 0.0.0.0)"""
        gateways = set()
        try:
            with open(self._route_path) as f:
                lines = f.read().splitlines()[1:]
        except OSError:
            return gateways
        for line in lines:
            fields = line.split()
            if len(fields) >= 3 and fields[1] == "00000000" and fields[2] != "00000000":
                try:
                    gateways.add(socket.inet_ntoa(bytes.fromhex(fields[2])[::-1]))
                except ValueError:
                    continue
        return gateways
