"""the hub waits 615 s for a non-streamed chat without its own timeout, so the node (600 s for llama.cpp) answers first;
a timeout the caller sends (agent jobs) still gets 15 s more than the node's"""
from app.utils.infrastructure import Infrastructure


class _Node:
    addr = "node"
    port = 8001


class _Resp:
    status_code = 200

    def json(self):
        return {"role": "assistant", "content": "hi"}


def _timeouts(monkeypatch, **kwargs) -> list:
    infra = Infrastructure.__new__(Infrastructure)
    infra.node_by_type = {"text_to_text": _Node(), "text_to_instruct": _Node()}
    seen = []

    def fake_post(url, json=None, timeout=None, **kw):
        seen.append(timeout)
        return _Resp()

    monkeypatch.setattr("app.utils.infrastructure.requests.post", fake_post)
    assert infra.chat([{"role": "user", "content": "x"}], 0.5, 1, **kwargs) == "hi"
    return seen


def test_default_chat_timeout_outlasts_the_node(monkeypatch):
    assert _timeouts(monkeypatch) == [615]


def test_given_chat_timeout_gets_15_seconds_more(monkeypatch):
    assert _timeouts(monkeypatch, timeout=1800) == [1815]
