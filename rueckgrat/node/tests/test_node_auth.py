"""#331 Node Bearer token authentication and llama-server API key headers."""
from __future__ import annotations

import types
import pytest
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.utils.llamacpp_interface import LLamaCppInterface
from app.utils.node_auth import NodeAuth


def _build_test_app(auth: NodeAuth) -> FastAPI:
    app = FastAPI()

    @app.middleware("http")
    async def _enforce(request: Request, call_next):
        if not auth.allows_http_path(request.url.path) and not auth.is_authorized(request.headers.get("authorization")):
            return JSONResponse(
                status_code=401,
                content={"detail": "Unauthorized"},
                headers={"WWW-Authenticate": "Bearer"},
            )
        return await call_next(request)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/capabilities")
    def capabilities():
        return {"services": {}}

    @app.websocket("/ws")
    async def ws_endpoint(websocket: WebSocket):
        if not auth.is_authorized(websocket.headers.get("authorization")):
            await websocket.close(code=4001, reason="Unauthorized")
            return
        await websocket.accept()
        await websocket.send_json({"ok": True})
        await websocket.close()

    return app


def test_node_auth_disabled_when_env_unset(monkeypatch):
    monkeypatch.delenv("NODE_AUTH_TOKEN", raising=False)
    auth = NodeAuth()
    assert not auth.is_enabled()
    assert auth.is_authorized(None)
    assert auth.is_authorized("")


def test_node_auth_enforces_bearer_token_on_http_and_ws(monkeypatch):
    monkeypatch.setenv("NODE_AUTH_TOKEN", "super-secret-node-token")
    auth = NodeAuth()
    assert auth.is_enabled()
    client = TestClient(_build_test_app(auth))

    # /health stays open for Docker healthchecks
    assert client.get("/health").status_code == 200

    # Other HTTP routes reject missing, malformed, or wrong tokens with 401
    for headers in ({}, {"Authorization": "Basic abc"}, {"Authorization": "Bearer wrong"}):
        res = client.get("/capabilities", headers=headers)
        assert res.status_code == 401
        assert res.headers.get("www-authenticate") == "Bearer"

    # Valid Bearer token succeeds
    ok = client.get("/capabilities", headers={"Authorization": "Bearer super-secret-node-token"})
    assert ok.status_code == 200

    # WebSocket rejects missing/wrong token
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws"):
            pass
    assert exc_info.value.code == 4001

    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws", headers={"Authorization": "Bearer wrong"}):
            pass
    assert exc_info.value.code == 4001

    # WebSocket accepts valid Bearer token
    with client.websocket_connect("/ws", headers={"Authorization": "Bearer super-secret-node-token"}) as ws:
        assert ws.receive_json() == {"ok": True}


def test_llamacpp_interface_sends_api_key_header(monkeypatch):
    monkeypatch.setenv("LLAMA_API_KEY", "llama-secret-key")
    iface = LLamaCppInterface("127.0.0.1", 8080)
    assert iface._request_headers()["Authorization"] == "Bearer llama-secret-key"

    monkeypatch.delenv("LLAMA_API_KEY", raising=False)
    iface_no_key = LLamaCppInterface("127.0.0.1", 8080)
    assert "Authorization" not in iface_no_key._request_headers()
