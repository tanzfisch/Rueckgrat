from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import socket
import ssl
from urllib.parse import urlparse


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

    def _request(
        self,
        method: str,
        base_url: str,
        path: str,
        body: bytes | None = None,
        expected_fingerprint: str = "",
    ) -> tuple[int, str, str]:
        parsed = urlparse(base_url)
        host = parsed.hostname or ""
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        headers = {"Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"

        conn: http.client.HTTPConnection | None = None
        try:
            cert_fp = ""
            if parsed.scheme == "https":
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE
                conn = http.client.HTTPSConnection(host, port, timeout=self._timeout, context=context)
                conn.connect()
                der_cert = conn.sock.getpeercert(binary_form=True)
                if not der_cert:
                    raise AgentClientError("Agent did not present a TLS certificate")
                cert_fp = hashlib.sha256(der_cert).hexdigest().lower()
                if expected_fingerprint and not hmac.compare_digest(cert_fp, expected_fingerprint):
                    raise AgentClientError("Pinned agent TLS certificate fingerprint mismatch")
            else:
                conn = http.client.HTTPConnection(host, port, timeout=self._timeout)
                conn.connect()

            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", errors="replace")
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
