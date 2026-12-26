"""the identifying string Chat and Surveillance send to the hub on the websocket handshake (Dashboard: clients online)."""
import socket
import sys

from rueckgrat_client.utils.hub import Hub


def test_ident_names_the_app_the_platform_and_the_host(monkeypatch):
    monkeypatch.setattr(Hub, "_app", "chat")
    ident = Hub.client_ident()
    parts = ident.split(" | ")
    assert parts[0].startswith("Chat")
    assert len(parts) >= 2
    if sys.platform.startswith("linux"):
        assert parts[1].startswith("Linux")
    assert parts[-1] == socket.gethostname()
    monkeypatch.setattr(Hub, "_app", "surveillance")
    assert Hub.client_ident().startswith("Surveillance")


def test_linux_platform_names_the_distribution(monkeypatch):
    if not sys.platform.startswith("linux") or hasattr(sys, "getandroidapilevel"):
        return
    monkeypatch.setattr("platform.freedesktop_os_release", lambda: {"NAME": "Debian GNU/Linux", "VERSION_ID": "13"})
    assert Hub._platform_text() == "Linux (Debian 13)"


def test_one_header_carries_the_ident_and_an_app_without_a_name_sends_nothing(monkeypatch):
    monkeypatch.setattr(Hub, "_app", "chat")
    headers = Hub._client_headers()
    assert list(headers) == ["X-Rueckgrat-Client"]
    assert headers["X-Rueckgrat-Client"] == Hub.client_ident()
    headers["X-Rueckgrat-Client"].encode("latin-1")
    monkeypatch.setattr(Hub, "_app", "")
    assert Hub._client_headers() == {}


def test_header_value_is_latin1_and_one_line():
    assert Hub._header_value("Chat\n 0.58 | ホスト") == "Chat 0.58 | ???"
