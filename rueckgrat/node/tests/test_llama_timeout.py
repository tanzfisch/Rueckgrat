"""a non-streamed chat without its own timeout waits 600 s for llama.cpp, a streamed one keeps 240 s,
and a timeout the hub sends (agent jobs) is used as it is"""
from __future__ import annotations

from app.common import ChatRequestLlama
from app.utils import llamacpp_interface
from app.utils.llamacpp_interface import LLamaCppInterface


class _Response:
    status_code = 200

    def raise_for_status(self):
        pass

    def json(self):
        return {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}

    def iter_lines(self):
        return iter([])

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _timeouts(monkeypatch, stream: bool, timeout=None) -> list:
    seen = []

    def post(url, json, headers, timeout, stream=False):
        seen.append(timeout)
        return _Response()

    monkeypatch.setattr(llamacpp_interface.requests, "post", post)
    request = ChatRequestLlama(messages=[{"role": "user", "content": "hi"}], temperature=0.0, seed=1,
                               max_new_tokens=16, context_size=1024, stream=stream, stream_id="s" if stream else None,
                               timeout=timeout)
    LLamaCppInterface("llama-server", 8080, api_key="").chat(request, callback=(lambda data: None) if stream else None)
    return seen


def test_non_streamed_default_timeout_is_600(monkeypatch):
    assert _timeouts(monkeypatch, stream=False) == [600]


def test_streamed_default_timeout_stays_240(monkeypatch):
    assert _timeouts(monkeypatch, stream=True) == [240]


def test_request_timeout_wins(monkeypatch):
    assert _timeouts(monkeypatch, stream=False, timeout=1800) == [1800]
