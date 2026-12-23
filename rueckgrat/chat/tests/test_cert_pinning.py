"""#251 trust on first use of the hub's certificate: HubTrust against a TLS server in this process on localhost,
its certificates made by openssl like the hub's caddy certificate. no window, no real hub"""
import shutil
import socket
import ssl
import subprocess
import threading
from pathlib import Path

import certifi
import pytest
import requests

import rueckgrat_client.utils.hub_trust as hub_trust_module
from app.utils import Hub
from rueckgrat_client.utils.hub_trust import HubTrust

pytestmark = pytest.mark.skipif(not shutil.which("openssl"), reason="needs openssl to make the test certificates")


def make_cert(folder: Path, name: str, san: str = "DNS:rueckgrat.hub,DNS:localhost,IP:127.0.0.1") -> tuple[Path, Path]:
    """a self-signed key/cert pair the way the hub's caddy certificate is made"""
    key, cert = folder / f"{name}.key", folder / f"{name}.cert"
    subprocess.run(["openssl", "req", "-x509", "-nodes", "-days", "2", "-newkey", "rsa:2048", "-keyout", str(key),
                    "-out", str(cert), "-subj", "/CN=rueckgrat.hub", "-addext", f"subjectAltName = {san}"],
                   check=True, capture_output=True)
    return key, cert


class TlsServer:
    """answers every connection with a tiny HTTP 200 over TLS with the given certificate, on 127.0.0.1"""
    def __init__(self, key: Path, cert: Path, port: int = 0):
        self._context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self._context.load_cert_chain(str(cert), str(key))
        self._sock = socket.socket()
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", port))
        self._sock.listen()
        self._sock.settimeout(0.2)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def port(self) -> int:
        return self._sock.getsockname()[1]

    def _serve(self):
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except OSError:
                continue
            try:
                conn.settimeout(2)
                with self._context.wrap_socket(conn, server_side=True) as tls:
                    tls.recv(4096)
                    tls.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
            except (OSError, ssl.SSLError):
                pass    # the client refused the certificate or only looked at it
            finally:
                conn.close()

    def close(self):
        self._stop.set()
        self._thread.join()
        self._sock.close()


@pytest.fixture
def certs(tmp_path):
    folder = tmp_path / "certs"
    folder.mkdir()
    return {name: make_cert(folder, name) for name in ("hub_a", "hub_b")}


@pytest.fixture
def servers():
    started = []
    def start(key, cert, port=0):
        server = TlsServer(key, cert, port)
        started.append(server)
        return server
    yield start
    for server in started:
        server.close()


def trust(tmp_path, port, host="localhost", installer=None) -> HubTrust:
    return HubTrust(host, port, tmp_path / "data" / "hub-certs", tmp_path / "cache", installer)


def test_first_use_asks_then_pins_per_host_and_port(tmp_path, certs, servers):
    server = servers(*certs["hub_a"])
    first = trust(tmp_path, server.port())
    assert first.check() == HubTrust.UNKNOWN
    assert first.fingerprint() and not first.pinned_fingerprint()
    with pytest.raises(requests.exceptions.SSLError):     # not trusted before the user said so
        requests.get(f"https://localhost:{server.port()}", verify=first.ca_file(), timeout=5)

    assert first.accept()
    pin = tmp_path / "data" / "hub-certs" / f"localhost_{server.port()}.pem"
    assert pin.is_file() and first.ca_file() == str(pin)
    assert first.pinned_fingerprint() == first.fingerprint()
    # the pin is what requests trusts now, the name check still works (localhost is in the certificate)
    assert requests.get(f"https://localhost:{server.port()}", verify=first.ca_file(), timeout=5).text == "ok"

    again = trust(tmp_path, server.port())     # the next start: pinned, nothing asked
    assert again.check() == HubTrust.PINNED and not again.pending()


def test_other_hub_keeps_its_own_pin(tmp_path, certs, servers):
    a, b = servers(*certs["hub_a"]), servers(*certs["hub_b"])
    hub_a = trust(tmp_path, a.port())
    hub_a.check()
    hub_a.accept()

    hub_b = trust(tmp_path, b.port())          # the network settings point to another hub
    assert hub_b.check() == HubTrust.UNKNOWN
    hub_b.accept()
    assert len(list((tmp_path / "data" / "hub-certs").glob("*.pem"))) == 2

    back = trust(tmp_path, a.port())           # and back again: the old pin is still used
    assert back.check() == HubTrust.PINNED
    assert back.pinned_fingerprint() == hub_a.pinned_fingerprint() != hub_b.pinned_fingerprint()


def test_changed_certificate_is_refused_until_forgotten(tmp_path, certs, servers):
    a = servers(*certs["hub_a"])
    port = a.port()
    hub = trust(tmp_path, port)
    hub.check()
    hub.accept()
    pinned = hub.pinned_fingerprint()
    a.close()

    servers(*certs["hub_b"], port=port)        # someone else answers on the same host:port
    changed = trust(tmp_path, port)
    assert changed.check() == HubTrust.CHANGED
    assert changed.fingerprint() != pinned and changed.pinned_fingerprint() == pinned
    assert not changed.accept()                # no silent re-pin
    assert changed.pinned_fingerprint() == pinned
    with pytest.raises(requests.exceptions.SSLError):
        requests.get(f"https://localhost:{port}", verify=changed.ca_file(), timeout=5)

    assert changed.forget() and changed.pending()   # the user's explicit choice: asked again
    assert changed.check() == HubTrust.UNKNOWN


def test_installer_certificate_is_pinned_without_asking(tmp_path, certs, servers):
    key, cert = certs["hub_a"]
    server = servers(key, cert)
    hub = trust(tmp_path, server.port(), installer=cert)
    assert Path(hub.ca_file()).read_text().endswith(cert.read_text())   # before the check: public CAs + installer's
    assert hub.check() == HubTrust.PINNED
    assert hub.ca_file() == str(tmp_path / "data" / "hub-certs" / f"localhost_{server.port()}.pem")

    other = servers(*certs["hub_b"])           # another hub is not vouched for by the installer's certificate
    assert trust(tmp_path, other.port(), installer=cert).check() == HubTrust.UNKNOWN


def test_public_certificate_is_never_pinned(tmp_path, certs, servers, monkeypatch):
    """a certificate the public CAs verify (cloudflare): used as before. the test's 'public CAs' are hub_a's cert"""
    key, cert = certs["hub_a"]
    server = servers(key, cert)
    monkeypatch.setattr(hub_trust_module.certifi, "where", lambda: str(cert))
    hub = trust(tmp_path, server.port(), installer=certs["hub_b"][1])
    assert hub.check() == HubTrust.PUBLIC
    assert hub.ca_file() == str(cert) and not hub.pinned_fingerprint()
    assert not (tmp_path / "data" / "hub-certs").exists()


def test_certificate_for_other_names_is_not_offered(tmp_path, servers):
    key, cert = make_cert(tmp_path, "other", san="DNS:rueckgrat.hub")
    server = servers(key, cert)
    hub = trust(tmp_path, server.port())       # connected as localhost, the certificate is only for rueckgrat.hub
    assert hub.check() == HubTrust.INVALID
    assert "mismatch" in hub.error().lower() and not hub.accept()


def test_unreachable_hub_is_checked_again(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    hub = trust(tmp_path, port)
    assert hub.check() == HubTrust.UNREACHABLE and hub.pending()
    assert trust(tmp_path, "no port").check() == HubTrust.UNREACHABLE


def test_hub_hands_the_pin_to_requests_and_the_websocket(tmp_path, certs, servers, monkeypatch):
    server = servers(*certs["hub_a"])
    monkeypatch.setenv("HOME", str(tmp_path))          # no installer certificate of this machine
    monkeypatch.delenv("FLET_ASSETS_DIR", raising=False)
    monkeypatch.setenv("FLET_APP_STORAGE_CACHE", str(tmp_path / "cache"))

    class Config:
        host, port = "localhost", str(server.port())
        def data_dir(self):
            return tmp_path / "data"

    for name in ("config", "url", "uri", "server_cert", "websocket_client", "_trust"):
        monkeypatch.setattr(Hub, name, getattr(Hub, name, None), raising=False)
    Hub.init(Config())
    assert Hub.check_trust() == HubTrust.UNKNOWN
    assert Hub.trust_certificate()
    assert Hub.server_cert == Hub.websocket_client.server_cert == Hub.hub_trust().ca_file()
    assert Hub.server_cert.endswith(f"localhost_{server.port()}.pem")
    assert Hub.forget_certificate() and Hub.hub_trust().pending()
    assert Hub.server_cert == Hub.websocket_client.server_cert == certifi.where()    # until asked again


def test_saved_network_settings_set_the_chat_up_for_a_reused_process(tmp_path, monkeypatch):
    """Android reopens the app in the same process: the first setup's save counts for the next session too"""
    from app.utils.config import RueckgratConfig
    monkeypatch.setenv("FLET_APP_STORAGE_DATA", str(tmp_path))
    config = RueckgratConfig()
    assert not config.has_config()          # first start: defaults written, the network settings are shown
    config.host, config.port = "rueckgrat.hub", "443"
    assert config.has_config()
    assert RueckgratConfig().has_config()   # a new process reads the file


def test_a_setting_saved_by_another_instance_survives_a_token_write(tmp_path, monkeypatch):
    """the network settings page saves the host with its own config, Hub's (read at the start) then stores the
    login token: the host stays"""
    from app.utils.config import RueckgratConfig
    monkeypatch.setenv("FLET_APP_STORAGE_DATA", str(tmp_path))
    hub_config = RueckgratConfig()
    RueckgratConfig().host = "hub.example"
    hub_config.refresh_token = "token"
    restarted = RueckgratConfig()
    assert (restarted.host, restarted.refresh_token) == ("hub.example", "token")


@pytest.fixture
def hub_on_config(tmp_path, monkeypatch):
    """Hub on a real config in tmp_path (no installer certificate, nothing reachable), its class state restored after"""
    from app.utils.config import RueckgratConfig
    monkeypatch.setenv("FLET_APP_STORAGE_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("FLET_APP_STORAGE_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("FLET_ASSETS_DIR", raising=False)
    for name in ("config", "url", "uri", "server_cert", "websocket_client", "_trust", "access_token", "refresh_token",
                 "_switch_handlers", "_session_handlers", "user_id", "user_name", "_last_health"):
        monkeypatch.setattr(Hub, name, getattr(Hub, name, None), raising=False)
    Hub._switch_handlers, Hub._session_handlers = [], []
    monkeypatch.setattr(requests, "post", lambda *a, **k: (_ for _ in ()).throw(requests.ConnectionError("offline")))
    config = RueckgratConfig()
    config.host, config.port = "hub-a.example", "443"
    Hub.init(config)
    return RueckgratConfig


def test_another_hub_is_used_right_away_and_the_old_session_dropped(hub_on_config, tmp_path):
    import asyncio
    old_pin = tmp_path / "data" / "hub-certs" / "hub-a.example_443.pem"
    old_pin.parent.mkdir(parents=True)
    old_pin.write_text("pinned")
    client, switched = Hub.websocket_client, []
    Hub.register_hub_switch(lambda: switched.append(Hub.url))
    Hub.access_token, Hub.refresh_token, Hub.config.refresh_token = "access", "refresh", "refresh"

    settings = hub_on_config()                  # the settings page saves with its own config
    settings.host, settings.port = "hub-b.example", "8443"
    assert asyncio.run(Hub.switch_hub())

    assert (Hub.url, Hub.uri) == ("https://hub-b.example:8443", "wss://hub-b.example:8443/ws")
    assert Hub.websocket_client is client and client.uri == Hub.uri           # its handlers stay
    assert Hub.hub_trust().key() == "hub-b.example:8443" and Hub.hub_trust().pending()
    assert Hub.server_cert == client.server_cert == certifi.where()
    assert (Hub.access_token, Hub.refresh_token, hub_on_config().refresh_token) == ("", "", "")
    assert switched == ["https://hub-b.example:8443"] and old_pin.read_text() == "pinned"
    assert hub_on_config().host == "hub-b.example"


def test_the_same_hub_again_changes_nothing(hub_on_config):
    import asyncio
    trust, switched = Hub.hub_trust(), []
    Hub.register_hub_switch(lambda: switched.append(True))
    Hub.refresh_token = Hub.config.refresh_token = "refresh"
    hub_on_config().host = "hub-a.example"
    assert not asyncio.run(Hub.switch_hub())
    assert Hub.hub_trust() is trust and Hub.refresh_token == "refresh" and not switched
