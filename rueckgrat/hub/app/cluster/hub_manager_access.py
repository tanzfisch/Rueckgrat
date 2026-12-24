from __future__ import annotations

import ipaddress
from typing import TYPE_CHECKING

from fastapi import HTTPException, Request

if TYPE_CHECKING:
    from .cluster_manager import ClusterManager


class HubManagerAccess:
    """#326 whether a request may reach Hub Management (its pages and /api/cluster data) from the public internet.

    Cluster setting allow_internet_hub_manager is off by default, so Hub Management is LAN-only. The check runs on
    every request, so toggling the setting counts at once without a restart or a Caddy reload. The apps' own traffic
    (/login, chat, cameras, WebSockets, ...) and the agents' calls to the Hub (heartbeat, local source download) are
    never restricted here."""

    SETTING_KEY = "allow_internet_hub_manager"
    DENIED = "Hub Management is restricted to the local network."

    # any of these means the request came in through Cloudflare (tunnel or proxy), even when the peer is a LAN address
    _CLOUDFLARE_HEADERS = ("cf-connecting-ip", "cf-ray", "cf-visitor", "cf-ipcountry")
    # names the test client and a local browser use instead of an IP address
    _LOCAL_HOST_NAMES = ("testclient", "localhost")
    # ranges that are not the public internet: loopback, RFC 1918, link-local, CGNAT, IPv6 loopback, ULA, link-local
    _LOCAL_NETWORKS = tuple(ipaddress.ip_network(n) for n in (
        "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "100.64.0.0/10",
        "::1/128", "fc00::/7", "fe80::/10",
    ))
    _PAGES = ("/", "/dashboard", "/cluster", "/logs", "/users", "/analytics", "/protocols", "/debug", "/hub-logo.png", "/hub-favicon.png")
    # called by rueckgrat-agent, not by Hub Management
    _AGENT_PATHS = ("/api/cluster/heartbeat",)
    _AGENT_PREFIXES = ("/api/cluster/local-source/",)

    def __init__(self, manager: ClusterManager) -> None:
        self._manager = manager

    def allows_internet(self) -> bool:
        return self._manager.get_allow_internet_hub_manager()

    @classmethod
    def is_hub_manager_path(cls, path: str, accept: str = "") -> bool:
        """Hub Management pages and APIs. /users is Hub Management only for browsers (Accept: text/html); other
        clients get the apps' user list there."""
        path = path.rstrip("/") or "/"
        if path in cls._AGENT_PATHS or path.startswith(cls._AGENT_PREFIXES):
            return False
        if path == "/users":
            return "text/html" in (accept or "").lower()
        if path in cls._PAGES or path == "/api/dashboard":
            return True
        return path == "/api/cluster" or path.startswith("/api/cluster/")

    @classmethod
    def _parse_address(cls, text: str):
        """an IP from a header hop or peer ("1.2.3.4", "1.2.3.4:56", "[::1]:56", "::ffff:192.168.2.39"), with an
        IPv4-mapped IPv6 address turned into its IPv4 address; None when it is not an IP"""
        text = (text or "").strip().strip('"')
        if not text:
            return None
        if text.startswith("["):
            text = text[1:].split("]", 1)[0]
        elif text.count(":") == 1 and "." in text:
            text = text.split(":", 1)[0]
        if "%" in text:
            text = text.split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(text)
        except ValueError:
            return None
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        return ip

    @classmethod
    def _is_public_address(cls, ip) -> bool:
        return not any(ip.version == net.version and ip in net for net in cls._LOCAL_NETWORKS)

    @classmethod
    def _extract_client_ip(cls, candidates: list[str]) -> str:
        for raw in candidates:
            text = (raw or "").strip()
            if not text:
                continue
            ip = cls._parse_address(text)
            if ip is not None:
                return str(ip)
            return text.lower()
        return "unknown"

    # #331 peers that may put the client address into Cf-Connecting-Ip / X-Forwarded-For / X-Real-IP: Caddy and
    # cloudflared reach the hub from loopback or a Docker bridge network (172.16.0.0/12). Any other peer (a LAN or
    # internet client on the published hub port) could write those headers itself to get a new rate-limit bucket
    _PROXY_NETWORKS = tuple(ipaddress.ip_network(n) for n in ("127.0.0.0/8", "::1/128", "172.16.0.0/12"))

    @classmethod
    def _peer_is_proxy(cls, peer: str) -> bool:
        peer = (peer or "").strip()
        if peer.lower() in cls._LOCAL_HOST_NAMES:
            return True
        ip = cls._parse_address(peer)
        return ip is not None and any(ip.version == net.version and ip in net for net in cls._PROXY_NETWORKS)

    @classmethod
    def client_ip(cls, request: Request) -> str:
        """Client IP for rate limiting: prefers Cf-Connecting-Ip when behind Cloudflare,
        then X-Forwarded-For / X-Real-IP, then the direct peer host. The forwarded headers only count when the
        direct peer is a local proxy (Caddy, cloudflared), otherwise the peer itself is the client."""
        headers = request.headers
        peer = request.client.host if request.client is not None and request.client.host else ""
        if peer and not cls._peer_is_proxy(peer):
            return cls._extract_client_ip([peer])
        candidates: list[str] = []
        if headers.get("cf-connecting-ip"):
            candidates.append(headers["cf-connecting-ip"])
        for value in headers.getlist("x-forwarded-for"):
            candidates.extend(value.split(","))
        if headers.get("x-real-ip"):
            candidates.append(headers["x-real-ip"])
        if request.client is not None and request.client.host:
            candidates.append(request.client.host)
        return cls._extract_client_ip(candidates)

    @classmethod
    def client_ip_from_environ(cls, environ: dict) -> str:
        """WSGI environ equivalent of client_ip() (used by WebDAV auth)."""
        candidates: list[str] = []
        peer = str(environ.get("REMOTE_ADDR") or "")
        if peer and not cls._peer_is_proxy(peer):
            return cls._extract_client_ip([peer])
        if environ.get("HTTP_CF_CONNECTING_IP"):
            candidates.append(str(environ["HTTP_CF_CONNECTING_IP"]))
        if environ.get("HTTP_X_FORWARDED_FOR"):
            candidates.extend(str(environ["HTTP_X_FORWARDED_FOR"]).split(","))
        if environ.get("HTTP_X_REAL_IP"):
            candidates.append(str(environ["HTTP_X_REAL_IP"]))
        if environ.get("REMOTE_ADDR"):
            candidates.append(str(environ["REMOTE_ADDR"]))
        return cls._extract_client_ip(candidates)

    @classmethod
    def is_internet_request(cls, request: Request) -> bool:
        """True when the request came from the public internet: a Cloudflare header is present, or the Cloudflare
        client IP, any X-Forwarded-For hop, X-Real-IP or the direct peer is a public address."""
        headers = request.headers
        if any(name in headers for name in cls._CLOUDFLARE_HEADERS):
            return True
        candidates: list[str] = []
        if headers.get("cf-connecting-ip"):
            candidates.append(headers["cf-connecting-ip"])
        for value in headers.getlist("x-forwarded-for"):
            candidates.extend(value.split(","))
        if headers.get("x-real-ip"):
            candidates.append(headers["x-real-ip"])
        if request.client is not None and request.client.host:
            candidates.append(request.client.host)
        for candidate in candidates:
            if candidate.strip().lower() in cls._LOCAL_HOST_NAMES:
                continue
            ip = cls._parse_address(candidate)
            if ip is not None and cls._is_public_address(ip):
                return True
        return False

    def is_blocked(self, request: Request) -> bool:
        if not self.is_hub_manager_path(request.url.path, request.headers.get("accept", "")):
            return False
        if self.allows_internet():
            return False
        return self.is_internet_request(request)

    def enforce(self, request: Request) -> None:
        """403 "Hub Management is restricted to the local network." for a blocked request"""
        if self.is_blocked(request):
            raise HTTPException(status_code=403, detail=self.DENIED)
