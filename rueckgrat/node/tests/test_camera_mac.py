"""the MAC addresses of the cameras a scan found: ArpTable reads the node's ARP table and leaves out the default
gateway's MAC, DiscoveryManager puts them on the cameras it found"""
import asyncio

from app.common.camera import Camera
from app.common.camera.discovery import ArpTable, Discoverer, DiscoveryManager

ARP = """IP address       HW type     Flags       HW address            Mask     Device
192.168.2.1      0x1         0x2         74:83:C2:06:48:14     *        eth0
192.168.2.115    0x1         0x2         EC:71:DB:DF:50:E7     *        eth0
192.168.2.116    0x1         0x2         ec-71-db-5f-8f-ad     *        eth0
192.168.2.50     0x1         0x0         00:00:00:00:00:00     *        eth0
192.168.2.60     0x1         0x2         00:00:00:00:00:00     *        eth0
10.9.0.7         0x1         0x2         74:83:c2:06:48:14     *        eth0
"""
ROUTE = """Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT
eth0\t00000000\t0102A8C0\t0003\t0\t0\t100\t00000000\t0\t0\t0
eth0\t0002A8C0\t00000000\t0001\t0\t0\t100\t00FFFFFF\t0\t0\t0
"""


def table(tmp_path, arp=ARP, route=ROUTE):
    (tmp_path / "arp").write_text(arp)
    (tmp_path / "route").write_text(route)
    return ArpTable(str(tmp_path / "arp"), str(tmp_path / "route"))


def test_macs_are_normalized_and_incomplete_or_empty_ones_left_out(tmp_path):
    macs = table(tmp_path).macs()
    assert macs["192.168.2.115"] == "ec:71:db:df:50:e7"
    assert macs["192.168.2.116"] == "ec:71:db:5f:8f:ad"
    assert "192.168.2.50" not in macs and "192.168.2.60" not in macs


def test_the_gateway_and_its_mac_are_never_a_cameras(tmp_path):
    arp = table(tmp_path)
    assert arp.mac("192.168.2.1") == ""
    assert arp.mac("10.9.0.7") == ""          # behind the router: the router's MAC
    assert arp.mac("192.168.2.115") == "ec:71:db:df:50:e7"
    assert arp.mac("192.168.2.200") == ""


def test_without_proc_files_there_are_no_macs(tmp_path):
    assert ArpTable(str(tmp_path / "none"), str(tmp_path / "none")).macs() == {}


def test_normalize(tmp_path):
    assert ArpTable.normalize("AA-BB-CC-DD-EE-FF") == "aa:bb:cc:dd:ee:ff"
    assert ArpTable.normalize("00:00:00:00:00:00") == "" and ArpTable.normalize("nonsense") == ""


class Found(Discoverer):
    def __init__(self, *cameras):
        self._cameras = cameras

    def name(self):
        return "found"

    async def discover(self, timeout):
        return list(self._cameras)


def test_a_scan_puts_the_mac_on_the_cameras_it_found(tmp_path):
    manager = DiscoveryManager([Found(Camera("192.168.2.115"), Camera("192.168.2.116", uid="urn:uuid:b")), Found(Camera("10.9.0.7"))],
                               table(tmp_path))
    found = {c.host(): c.to_dict() for c in asyncio.run(manager.scan(1))}
    assert found["192.168.2.115"]["mac"] == "ec:71:db:df:50:e7"
    assert found["192.168.2.116"]["mac"] == "ec:71:db:5f:8f:ad"
    assert found["10.9.0.7"]["mac"] == ""
    assert Camera.from_dict(found["192.168.2.116"]).mac() == "ec:71:db:5f:8f:ad"
