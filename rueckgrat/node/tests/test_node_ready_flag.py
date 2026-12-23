"""GET /health reports whether the node finished its startup (lifespan reached "Node initialized")"""
from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient

from app import main


def test_health_reports_ready_only_while_serving(monkeypatch):
    for flag in ("USE_LLAMA", "USE_INSTRUCT_LLAMA", "USE_IMAGE_GEN", "USE_TTS", "USE_STT", "USE_EMBEDDING",
                 "USE_DECISION", "USE_CAMERAS"):
        monkeypatch.delenv(flag, raising=False)
    monkeypatch.setattr(main, "CleanupWorker", lambda folder: type("W", (), {"start": lambda s: None, "stop": lambda s: None})())

    async def run():
        main.app.state.ready = False
        async with main.lifespan(main.app):
            assert main.health() == {"status": "ok", "ready": True}
        assert main.health() == {"status": "ok", "ready": False}

    asyncio.run(run())
    main.app.state.ready = False
    with TestClient(main.app) as client:
        assert client.get("/health").json() == {"status": "ok", "ready": True}
    assert main.health()["ready"] is False
