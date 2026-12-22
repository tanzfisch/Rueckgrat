from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import socket
import ssl
from urllib.parse import urlencode, urlparse


class AgentClientError(RuntimeError):
    """Raised when communicating with a remote rueckgrat-agent fails."""


class AgentClient:
    """HTTPS client for probing and pairing remote rueckgrat-agent daemons with TOFU cert pinning."""

    def __init__(self, timeout_seconds: float = 10.0) -> None:
        self._timeout = timeout_seconds

    def normalize_url(self, raw_url: str) -> str:
        value = (raw_url or "").strip().rstrip("/")
        if not value:
            raise AgentClientError("agent_url must not be empty")
        if "://" not in value:
            value = f"https://{value}"
        parsed = urlparse(value)
        if parsed.scheme not in ("https", "http") or not parsed.hostname:
            raise AgentClientError(f"Invalid agent URL: {raw_url}")
        port = parsed.port or (8443 if parsed.scheme == "https" else 80)
        return f"{parsed.scheme}://{parsed.hostname}:{port}"

    def probe(self, agent_url: str) -> dict:
        normalized = self.normalize_url(agent_url)
        status, body, cert_fp = self._request("GET", normalized, "/api/info")
        if status < 200 or status >= 300:
            raise AgentClientError(f"Agent /api/info returned HTTP {status}: {body[:200]}")

        data = self._parse_json(body)
        reported_fp = str(data.get("cert_fingerprint") or "").strip().lower()
        if cert_fp:
            if reported_fp and not hmac.compare_digest(reported_fp, cert_fp):
                raise AgentClientError("Agent TLS certificate fingerprint does not match /api/info")
            data["cert_fingerprint"] = cert_fp
        elif reported_fp:
            data["cert_fingerprint"] = reported_fp
        data["agent_url"] = normalized
        return data

    def pair(self, agent_url: str, expected_fingerprint: str, payload: dict) -> dict:
        normalized = self.normalize_url(agent_url)
        expected = (expected_fingerprint or "").strip().lower()
        status, body, _cert_fp = self._request(
            "POST",
            normalized,
            "/api/pair",
            body=json.dumps(payload).encode("utf-8"),
            expected_fingerprint=expected,
        )
        if status < 200 or status >= 300:
            detail = self._extract_error(body) or f"HTTP {status}"
            raise AgentClientError(f"Agent pairing rejected ({status}): {detail}")
        return self._parse_json(body)

    def fetch_node_logs(
        self,
        agent_url: str,
        auth_token: str,
        cert_fingerprint: str,
        tail: int = 200,
        since: str = "",
        service: str = "",
        include_agent: bool = True,
    ) -> tuple[int, dict]:
        """Asks a paired agent for its recent logs (GET /api/logs) with the node's bearer token.

        Returns (HTTP status, parsed body). Older agents without the endpoint answer 404.
        """
        normalized = self.normalize_url(agent_url)
        params: dict[str, str] = {"tail": str(int(tail)), "include_agent": "true" if include_agent else "false"}
        if since:
            params["since"] = since
        if service:
            params["service"] = service
        status, body, _cert_fp = self._request(
            "GET",
            normalized,
            "/api/logs?" + urlencode(params),
            expected_fingerprint=(cert_fingerprint or "").strip().lower(),
            headers={"Authorization": "Bearer " + auth_token},
            timeout=5.0,   # a slow node must not hold up the combined log view
        )
        try:
            data = json.loads(body) if body else {}
        except json.JSONDecodeError:
            data = {}
        return status, data if isinstance(data, dict) else {}

    def fetch_source_tarball(
        self,
        agent_url: str,
        auth_token: str,
        cert_fingerprint: str,
        path: str,
    ) -> bytes:
        """Asks a paired agent to pack a local checkout directory as a .tar.gz archive."""
        normalized = self.normalize_url(agent_url)
        status, raw, _cert_fp = self._request_raw(
            "GET",
            normalized,
            "/api/source-tarball?" + urlencode({"path": path}),
            expected_fingerprint=(cert_fingerprint or "").strip().lower(),
            headers={
                "Authorization": "Bearer " + auth_token,
                "Accept": "application/gzip, application/json",
            },
            timeout=120.0,
        )
        if status != 200:
            detail = self._extract_error(raw.decode("utf-8", errors="replace")) or f"HTTP {status}"
            raise AgentClientError(f"Agent failed to pack local source ({status}): {detail}")
        if not raw:
            raise AgentClientError("Agent returned an empty source archive")
        return raw

    def _request(
        self,
        method: str,
        base_url: str,
        path: str,
        body: bytes | None = None,
        expected_fingerprint: str = "",
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> tuple[int, str, str]:
        status, raw, cert_fp = self._request_raw(
            method,
            base_url,
            path,
            body=body,
            expected_fingerprint=expected_fingerprint,
            headers=headers,
            timeout=timeout,
        )
        return status, raw.decode("utf-8", errors="replace"), cert_fp

    def _request_raw(
        self,
        method: str,
        base_url: str,
        path: str,
        body: bytes | None = None,
        expected_fingerprint: str = "",
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> tuple[int, bytes, str]:
        parsed = urlparse(base_url)
        host = parsed.hostname or ""
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        request_headers = {"Accept": "application/json"}
        request_headers.update(headers or {})
        if body is not None:
            request_headers["Content-Type"] = "application/json"

        conn: http.client.HTTPConnection | None = None
        try:
            cert_fp = ""
            if parsed.scheme == "https":
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE
                conn = http.client.HTTPSConnection(host, port, timeout=timeout or self._timeout, context=context)
                conn.connect()
                der_cert = conn.sock.getpeercert(binary_form=True)
                if not der_cert:
                    raise AgentClientError("Agent did not present a TLS certificate")
                cert_fp = hashlib.sha256(der_cert).hexdigest().lower()
                if expected_fingerprint and not hmac.compare_digest(cert_fp, expected_fingerprint):
                    raise AgentClientError("Pinned agent TLS certificate fingerprint mismatch")
            else:
                conn = http.client.HTTPConnection(host, port, timeout=timeout or self._timeout)
                conn.connect()

            conn.request(method, path, body=body, headers=request_headers)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, raw, cert_fp
        except AgentClientError:
            raise
        except (OSError, ssl.SSLError, http.client.HTTPException, socket.timeout) as exc:
            raise AgentClientError(f"Failed to connect to agent at {base_url}: {exc}") from exc
        finally:
            if conn is not None:
                try:
                    conn.close()
                except OSError:
                    pass

    def _parse_json(self, body: str) -> dict:
        try:
            parsed = json.loads(body) if body else {}
        except json.JSONDecodeError as exc:
            raise AgentClientError("Agent returned invalid JSON") from exc
        if not isinstance(parsed, dict):
            raise AgentClientError("Agent returned unexpected JSON shape")
        return parsed

    def _extract_error(self, body: str) -> str:
        try:
            parsed = json.loads(body)
            if isinstance(parsed, dict) and parsed.get("error"):
                return str(parsed["error"])
        except json.JSONDecodeError:
            pass
        return body.strip()[:200]
