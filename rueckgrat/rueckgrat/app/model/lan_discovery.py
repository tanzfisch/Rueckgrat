"""#311 LAN discovery of the Rückgrat application: the machines this user can install Rückgrat on.

Follows install.sh's LAN discovery without changing install.sh: the IPv4 subnets of this machine's LAN interfaces are
scanned for an open ssh port (22), then each such machine is checked with a read-only probe over an ssh key login
(BatchMode, so nothing is asked and no password is used). This machine is checked directly, without ssh.
"""

import getpass
import ipaddress
import shutil
import socket
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.model.discovered_host import DiscoveredHost


class LanDiscovery:
    """Finds the machines on the LAN that this user can log in to with the ssh key and use to install Rückgrat."""

    SCAN_MAX_HOSTS = 1024     # a bigger subnet is narrowed to the /24 around this machine's address
    SCAN_TIMEOUT = 1.0        # seconds for one port 22 probe
    SCAN_JOBS = 64            # probes at the same time
    SSH_TIMEOUT = 5           # seconds for the ssh login of one host
    SSH_PORT = 22
    REMOTE_DIR = "Rueckgrat-install"
    VIRTUAL_INTERFACE_PREFIXES = (
        "docker", "br-", "veth", "virbr", "cni", "flannel", "podman", "lxc", "lxd", "vmnet", "vboxnet",
        "tun", "tap", "wg", "tailscale", "zt",
    )

    # read-only checks, the same ones as install.sh's LAN_PROBE_CMD; prints key=value lines
    PROBE_CMD = r'''
echo "name=$(uname -n)"
if sudo -n true 2>/dev/null; then echo sudo=yes
elif id -nG | grep -qwE 'sudo|wheel|admin'; then echo sudo=password
else echo sudo=no; fi
if command -v rsync >/dev/null 2>&1; then echo rsync=yes; else echo rsync=no; fi
n=0 r=0
if command -v docker >/dev/null 2>&1; then
    d=docker; docker info >/dev/null 2>&1 || d="sudo -n docker"
    n=$($d ps -aq --filter label=com.docker.compose.project=rueckgrat 2>/dev/null | wc -l)
    r=$($d ps -q --filter label=com.docker.compose.project=rueckgrat 2>/dev/null | wc -l)
fi
echo "running=$r"
if [ "$n" -gt 0 ] || [ -f "$HOME/$REMOTE_DIR/install.sh" ]; then echo installed=yes; else echo installed=no; fi
ss_out=$(ss -H -ltnp 2>/dev/null </dev/null || true)
docker_out=""
command -v docker >/dev/null 2>&1 && docker_out=$($d ps --format '{{.Names}} {{.Ports}}' 2>/dev/null </dev/null || true)
smbd=$(systemctl is-active smbd 2>/dev/null </dev/null || true)
printf '%s\n' "$ss_out" | awk -v docker_out="$docker_out" -v smbd="$smbd" '
BEGIN {
    n = split(docker_out, lines, "\n")
    for (i = 1; i <= n; i++) {
        split(lines[i], f, " ")
        m = split(substr(lines[i], length(f[1]) + 1), g, /, */)
        for (j = 1; j <= m; j++) {
            if (g[j] ~ /->/ && g[j] ~ /tcp/) {
                split(g[j], a, "->"); sub(/.*:/, "", a[1]); published[a[1]] = f[1]
            }
        }
    }
}
{
    port = $4; sub(/.*:/, "", port)
    if (port !~ /^[0-9]+$/) next
    listen[port] = 1
    if (match($0, /users:\(\("[^"]+"/)) {
        h = substr($0, RSTART + 9, RLENGTH - 10)
        if (!(port in holder) || holder[port] == "") holder[port] = h
    }
}
END {
    out = ""
    for (port in listen) {
        if (port in published) h = published[port]
        else if (port in holder && holder[port] != "") h = holder[port]
        else if (port == 445 && smbd == "active") h = "smbd"
        else h = ""
        out = out (out == "" ? "" : ",") port ":" h
    }
    print "listen=" out
}'
'''

    def __init__(self, user: str | None = None):
        self._user = user or getpass.getuser()
        self._subnets: list[str] = []
        self._hosts: list[DiscoveredHost] = []
        self._ssh_host_count = 0

    def get_user(self) -> str:
        return self._user

    def set_user(self, user: str) -> None:
        """The user of the ssh key login of the next discovery, like install.sh -u."""
        self._user = user.strip() or getpass.getuser()

    def get_subnets(self) -> list[str]:
        return list(self._subnets)

    def get_hosts(self) -> list[DiscoveredHost]:
        return list(self._hosts)

    def get_ssh_host_count(self) -> int:
        """How many addresses had an open ssh port (including this machine)."""
        return self._ssh_host_count

    # --- subnets -------------------------------------------------------------------------------------------

    def find_subnets(self) -> list[str]:
        """The IPv4 subnets of this machine's LAN interfaces as <own ip>/<prefix>, virtual interfaces skipped."""
        if shutil.which("ip") is None:
            return []
        try:
            out = subprocess.run(["ip", "-o", "-4", "addr", "show", "scope", "global"],
                                 capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.TimeoutExpired):
            return []
        return self.parse_subnets(out)

    @classmethod
    def parse_subnets(cls, ip_output: str) -> list[str]:
        subnets: list[str] = []
        for line in ip_output.splitlines():
            parts = line.split()
            if len(parts) < 4:
                continue
            iface = parts[1].split("@")[0]
            if iface.startswith(cls.VIRTUAL_INTERFACE_PREFIXES):
                continue
            cidr = parts[3]
            if "/" in cidr and cidr not in subnets:
                subnets.append(cidr)
        return sorted(subnets)

    @classmethod
    def scan_network(cls, subnet: str) -> ipaddress.IPv4Network:
        """The network scanned for a subnet, narrowed to the /24 around this machine's address if it is too big."""
        iface = ipaddress.IPv4Interface(subnet)
        if iface.network.num_addresses > cls.SCAN_MAX_HOSTS:
            return ipaddress.IPv4Interface(f"{iface.ip}/24").network
        return iface.network

    @classmethod
    def subnet_hosts(cls, subnet: str) -> list[str]:
        network = cls.scan_network(subnet)
        if network.prefixlen >= 31:
            return []
        return [str(addr) for addr in network.hosts()]

    # --- port scan -----------------------------------------------------------------------------------------

    def _port_open(self, addr: str) -> bool:
        try:
            with socket.create_connection((addr, self.SSH_PORT), timeout=self.SCAN_TIMEOUT):
                return True
        except OSError:
            return False

    def find_ssh_hosts(self, subnets: list[str]) -> list[str]:
        """The addresses in the subnets with an open ssh port, sorted."""
        candidates: list[str] = []
        for subnet in subnets:
            for addr in self.subnet_hosts(subnet):
                if addr not in candidates:
                    candidates.append(addr)
        if not candidates:
            return []
        with ThreadPoolExecutor(max_workers=self.SCAN_JOBS) as pool:
            open_flags = list(pool.map(self._port_open, candidates))
        found = [addr for addr, is_open in zip(candidates, open_flags) if is_open]
        return sorted(found, key=lambda a: tuple(int(p) for p in a.split(".")))

    # --- probe ---------------------------------------------------------------------------------------------

    def _probe_input(self) -> str:
        return f"REMOTE_DIR={self.REMOTE_DIR}\n{self.PROBE_CMD}"

    def probe_local(self, addr: str) -> DiscoveredHost:
        host = DiscoveredHost(addr)
        host.set_local(True)
        try:
            result = subprocess.run(["sh", "-s"], input=self._probe_input(), capture_output=True, text=True,
                                    timeout=self.SSH_TIMEOUT * 3)
            host.read_probe_output(result.stdout)
        except (OSError, subprocess.TimeoutExpired):
            pass
        return host

    def probe_ssh(self, addr: str, known_hosts: Path) -> DiscoveredHost:
        """ssh key login as this user. New host keys go to a throwaway file, a changed key still fails."""
        host = DiscoveredHost(addr)
        user_known = Path.home() / ".ssh" / "known_hosts"
        cmd = [
            "ssh", "-o", "BatchMode=yes", "-o", f"ConnectTimeout={self.SSH_TIMEOUT}", "-o", f"User={self._user}",
            "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={known_hosts} {user_known}",
            addr, "sh", "-s",
        ]
        try:
            result = subprocess.run(cmd, input=self._probe_input(), capture_output=True, text=True,
                                    timeout=self.SSH_TIMEOUT * 3)
            host.read_probe_output(result.stdout)
            if not host.is_reachable():
                host.set_host_key_changed(self.is_host_key_changed(result.stderr))
        except (OSError, subprocess.TimeoutExpired):
            pass
        return host

    @staticmethod
    def is_host_key_changed(stderr: str) -> bool:
        """ssh refused the login because the host key differs from the known one (install.sh checks the same texts)."""
        return "HOST IDENTIFICATION HAS CHANGED" in stderr or "Host key verification failed" in stderr

    def reprobe(self, addr: str) -> DiscoveredHost:
        """Checks one machine again, read-only. Blocking, run it in a worker thread."""
        if addr in self.local_addresses(self._subnets or self.find_subnets()):
            return self.probe_local(addr)
        with tempfile.TemporaryDirectory(prefix="rueckgrat-discovery-") as tmp:
            return self.probe_ssh(addr, Path(tmp) / "known_hosts")

    # --- discovery -----------------------------------------------------------------------------------------

    @staticmethod
    def local_addresses(subnets: list[str]) -> set[str]:
        addrs = {s.split("/")[0] for s in subnets}
        addrs.add("127.0.0.1")
        try:
            addrs.update(socket.gethostbyname_ex(socket.gethostname())[2])
        except OSError:
            pass
        return addrs

    def discover(self) -> list[DiscoveredHost]:
        """Scans the LAN and probes the machines with ssh. Blocking, run it in a worker thread."""
        self._subnets = self.find_subnets()
        local = self.local_addresses(self._subnets)
        ssh_hosts = self.find_ssh_hosts(self._subnets) if self._subnets else []
        # this machine is always checked directly, it needs no ssh to install on itself
        local_lan = [s.split("/")[0] for s in self._subnets]
        targets: list[str] = list(ssh_hosts)
        for addr in local_lan:
            if addr not in targets:
                targets.append(addr)
        targets.sort(key=lambda a: tuple(int(p) for p in a.split(".")))
        self._ssh_host_count = len(ssh_hosts)

        hosts: list[DiscoveredHost] = []
        with tempfile.TemporaryDirectory(prefix="rueckgrat-discovery-") as tmp:
            known_hosts = Path(tmp) / "known_hosts"
            with ThreadPoolExecutor(max_workers=self.SCAN_JOBS) as pool:
                futures = [
                    pool.submit(self.probe_local, addr) if addr in local else pool.submit(self.probe_ssh, addr, known_hosts)
                    for addr in targets
                ]
                hosts = [f.result() for f in futures]
        self._hosts = hosts
        return self.get_hosts()
