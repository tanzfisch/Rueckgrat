"""#331 defensive hardening: no auth tokens in DEBUG logs, NODE_AUTH_TOKEN only to cluster nodes, login
rate-limit client IP not spoofable through forwarding headers, node ids / peer urls not in inline onclick JS."""
import io
import logging

import pytest
from fastapi import FastAPI, Request

from app.cluster.hub_manager_access import HubManagerAccess
from app.common.logger import RedactSecretsFilter
from app.utils.infrastructure import Infrastructure


# ------------------------------------------------------------------ tokens in DEBUG logs
def _capture(logger_name):
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setLevel(logging.DEBUG)
    log = logging.getLogger(logger_name)
    old_level, old_handlers, old_propagate = log.level, log.handlers[:], log.propagate
    log.handlers = [handler]
    log.setLevel(logging.DEBUG)
    log.propagate = False
    RedactSecretsFilter.install()
    return log, stream, (old_level, old_handlers, old_propagate)


def _restore(log, state):
    log.setLevel(state[0])
    log.handlers = state[1]
    log.propagate = state[2]


@pytest.mark.parametrize("logger_name", ["uvicorn.error", "websockets.client", "websockets.server"])
def test_websocket_handshake_authorization_is_redacted(logger_name):
    RedactSecretsFilter.install()
    log, stream, state = _capture(logger_name)
    try:
        log.debug("< %s: %s", "authorization", "Bearer eyJhbGciOi.secret-token.sig")
        log.debug("< %s: %s", "cookie", "session=abc123")
        log.debug("< %s: %s", "host", "rueckgrat.loga.co.nz")
    finally:
        _restore(log, state)
    out = stream.getvalue()
    assert "secret-token" not in out
    assert "abc123" not in out
    assert "< authorization: ***" in out
    assert "< cookie: ***" in out
    assert "< host: rueckgrat.loga.co.nz" in out


def test_bearer_and_query_tokens_are_redacted_elsewhere():
    f = RedactSecretsFilter()
    rec = logging.LogRecord("x", logging.DEBUG, __file__, 1, "sent Authorization: Bearer %s to node", ("tok-123",), None)
    f.filter(rec)
    assert rec.getMessage() == "sent Authorization: Bearer *** to node"
    rec = logging.LogRecord("x", logging.INFO, __file__, 1, 'GET /downloads/a.png?access_token=abc&x=1 HTTP/1.1', None, None)
    f.filter(rec)
    assert "abc" not in rec.getMessage() and "x=1" in rec.getMessage()
    rec = logging.LogRecord("x", logging.INFO, __file__, 1, "llm slot context 40192, long replies 20000 tokens", None, None)
    f.filter(rec)
    assert rec.getMessage() == "llm slot context 40192, long replies 20000 tokens"


# ------------------------------------------------------------------ NODE_AUTH_TOKEN only to nodes
class _Node:
    def __init__(self, addr, port):
        self.addr = addr
        self.port = port


class _Resp:
    status_code = 200
    reason = "OK"
    headers = {"content-length": "3"}

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size):
        yield b"abc"


def _download_headers(monkeypatch, tmp_path, url):
    monkeypatch.setenv("NODE_AUTH_TOKEN", "cluster-node-secret")
    infra = Infrastructure.__new__(Infrastructure)
    infra.nodes = [_Node("192.168.2.239", 8001), _Node("rueckgrat.image", "8001")]
    seen = {}

    def fake_get(u, **kwargs):
        seen.update(kwargs)
        return _Resp()

    monkeypatch.setattr("app.utils.infrastructure.requests.get", fake_get)
    infra._download_file(url, str(tmp_path / "f.bin"))
    return seen.get("headers") or {}


@pytest.mark.parametrize("url", [
    "http://192.168.2.239:8001/downloads/models/llm/model.gguf",
    "http://rueckgrat.image:8001/downloads/models/x.bin",
])
def test_model_download_from_node_sends_node_token(monkeypatch, tmp_path, url):
    assert _download_headers(monkeypatch, tmp_path, url) == {"Authorization": "Bearer cluster-node-secret"}


@pytest.mark.parametrize("url", [
    "https://huggingface.co/org/model/resolve/main/model.gguf",
    "http://192.168.2.239:9999/downloads/models/x.bin",      # same host, not a node port
    "http://192.168.2.50:8001/downloads/models/x.bin",       # not a cluster node
    "https://192.168.2.239.evil.example:8001/x",
    "file:///etc/passwd",
])
def test_model_download_from_elsewhere_never_sends_node_token(monkeypatch, tmp_path, url):
    assert "Authorization" not in _download_headers(monkeypatch, tmp_path, url)


# ------------------------------------------------------------------ rate-limit client ip
def _request(peer, headers):
    raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "method": "POST", "path": "/login", "headers": raw, "client": (peer, 40000),
                    "query_string": b"", "scheme": "http", "server": ("hub", 14223)})


def test_direct_lan_client_cannot_spoof_rate_limit_ip():
    spoof = {"CF-Connecting-IP": "203.0.113.9", "X-Forwarded-For": "198.51.100.9", "X-Real-IP": "198.51.100.10"}
    assert HubManagerAccess.client_ip(_request("192.168.2.77", spoof)) == "192.168.2.77"
    assert HubManagerAccess.client_ip(_request("203.0.113.5", spoof)) == "203.0.113.5"
    assert HubManagerAccess.client_ip(_request("192.168.2.77", {})) == "192.168.2.77"


def test_proxy_peers_still_give_the_real_client_ip():
    assert HubManagerAccess.client_ip(_request("172.18.0.3", {"CF-Connecting-IP": "203.0.113.9"})) == "203.0.113.9"
    assert HubManagerAccess.client_ip(_request("172.18.0.1", {"X-Forwarded-For": "192.168.2.20"})) == "192.168.2.20"
    assert HubManagerAccess.client_ip(_request("127.0.0.1", {"X-Real-IP": "192.168.2.21"})) == "192.168.2.21"
    assert HubManagerAccess.client_ip(_request("172.18.0.3", {})) == "172.18.0.3"


def test_webdav_direct_client_cannot_spoof_rate_limit_ip():
    env = {"REMOTE_ADDR": "192.168.2.77", "HTTP_CF_CONNECTING_IP": "203.0.113.9", "HTTP_X_FORWARDED_FOR": "198.51.100.9"}
    assert HubManagerAccess.client_ip_from_environ(env) == "192.168.2.77"
    env = {"REMOTE_ADDR": "172.18.0.3", "HTTP_CF_CONNECTING_IP": "203.0.113.9"}
    assert HubManagerAccess.client_ip_from_environ(env) == "203.0.113.9"


def test_internet_detection_for_hub_management_is_unchanged():
    # a LAN peer that carries Cloudflare headers is still an internet request (cloudflared on another node)
    assert HubManagerAccess.is_internet_request(_request("192.168.2.177", {"CF-Ray": "abc"}))
    assert not HubManagerAccess.is_internet_request(_request("192.168.2.177", {}))


# ------------------------------------------------------------------ inline onclick
def test_cluster_page_puts_node_ids_and_peer_urls_in_data_attributes():
    from app.cluster.cluster_page import ClusterPage
    html = ClusterPage().render(cluster_name="")
    for call in ("pairHost(\\'", "cancelNodeDeploy(\\'", "updateAgents(\\'", "removeNode(\\'", "toggleCompose(\\'"):
        assert call not in html, call
    assert 'data-pair-url="' in html and 'data-remove-node="' in html
