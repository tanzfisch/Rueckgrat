"""#331 the hub's downloads from a node and pushing a custom voice to the tts node carry
Authorization: Bearer NODE_AUTH_TOKEN, like the other hub to node calls"""
from pathlib import Path

import pytest

from app.utils.infrastructure import DownloadQueue, Infrastructure

TOKEN = "cluster-node-secret"


class _Node:
    addr = "node"
    port = 8001


class _Queue:
    def __init__(self):
        self.calls = []

    def add(self, **kwargs):
        self.calls.append(("add", kwargs))

    def download(self, **kwargs):
        self.calls.append(("download", kwargs))
        return True


class _Resp:
    def __init__(self, status_code=200):
        self.status_code = status_code
        self.reason = "OK"
        self.headers = {"Content-Type": "image/png", "content-length": "3"}

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size):
        yield b"png"


def _infra(token_env):
    infra = Infrastructure.__new__(Infrastructure)
    infra.node_by_type = {"text_to_image": _Node()}
    infra.download_queue = _Queue()
    return infra


@pytest.mark.parametrize("asynchronous, kind", [(False, "download"), (True, "add")])
def test_download_passes_node_token(monkeypatch, asynchronous, kind):
    monkeypatch.setenv("NODE_AUTH_TOKEN", TOKEN)
    infra = _infra(TOKEN)
    infra.download("images/a.png", "/hub/images", asynchronous=asynchronous)
    assert len(infra.download_queue.calls) == 1
    got_kind, kwargs = infra.download_queue.calls[0]
    assert got_kind == kind
    assert kwargs["url"] == "http://node:8001/downloads/images/a.png"
    assert kwargs["access_token"] == TOKEN


def test_download_queue_sends_bearer_header(monkeypatch, tmp_path):
    """the token Infrastructure.download hands over ends up as the Authorization header of the GET"""
    monkeypatch.setenv("NODE_AUTH_TOKEN", TOKEN)
    infra = _infra(TOKEN)
    infra.download("images/a.png", str(tmp_path), asynchronous=False)
    token = infra.download_queue.calls[0][1]["access_token"]

    seen = []

    def fake_get(url, stream=False, headers=None, verify=None):
        seen.append(headers)
        return _Resp()

    monkeypatch.setattr("app.common.download_queue.requests.get", fake_get)
    queue = DownloadQueue.__new__(DownloadQueue)
    import threading
    queue._stop = threading.Event()
    assert queue.download("http://node:8001/downloads/images/a.png", str(tmp_path), access_token=token)
    assert seen == [{"Authorization": f"Bearer {TOKEN}"}]
    assert (tmp_path / "a.png").read_bytes() == b"png"


def test_push_voice_sends_node_token(monkeypatch, tmp_path):
    monkeypatch.setenv("NODE_AUTH_TOKEN", TOKEN)
    voice_dir = tmp_path
    (voice_dir / "custom.wav").write_bytes(b"RIFF")
    real_path = Path

    def fake_path(p):
        return voice_dir if str(p) == "/hub/voices" else real_path(p)

    monkeypatch.setattr("app.utils.infrastructure.Path", fake_path)
    calls = []

    def fake_head(url, timeout=None, **kw):
        calls.append(("head", url, kw.get("headers")))
        return _Resp(404)

    def fake_put(url, data=None, headers=None, timeout=None):
        calls.append(("put", url, headers))
        return _Resp(200)

    monkeypatch.setattr("app.utils.infrastructure.requests.head", fake_head)
    monkeypatch.setattr("app.utils.infrastructure.requests.put", fake_put)
    infra = Infrastructure.__new__(Infrastructure)
    assert infra._push_voice("http://node:8001", "custom") is True
    assert calls == [
        ("head", "http://node:8001/voices/custom", {"Authorization": f"Bearer {TOKEN}"}),
        ("put", "http://node:8001/voices/custom", {"Content-Type": "audio/wav", "Authorization": f"Bearer {TOKEN}"}),
    ]
