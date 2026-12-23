import os
import re
import socket
import ssl
import hashlib
from pathlib import Path
from typing import Optional

import certifi

from rueckgrat_client.common import get_logger
logger = get_logger()


class HubTrust:
    """#251 which certificate the chat trusts for one hub (host:port), trust on first use for a hub on the LAN.
    a hub the public CAs (certifi) verify, e.g. through the cloudflare tunnel, is used as before and never pinned.
    a hub with a certificate they don't know (caddy's self-signed one) is pinned on first use: check() fetches it from
    the TLS handshake, the user compares its fingerprint and accept() stores it. from then on only that certificate is
    trusted for this host:port, a different one is CHANGED and nothing connects until the user forgets the pin.
    the certificate the build script copied next to the app is the hub's already, it is pinned without asking.
    one PEM file per hub in pin_dir, so the pins of other hubs stay when the network settings point somewhere else"""
    PUBLIC = "public"            # verified by the public CAs, nothing pinned
    PINNED = "pinned"            # verified by this hub's pinned certificate
    UNKNOWN = "unknown"          # a certificate nobody vouches for yet, the user is asked (fingerprint())
    CHANGED = "changed"          # not the pinned certificate: refused
    INVALID = "invalid"          # the right certificate, but not usable as it is (name, expiry, see error())
    DECLINED = "declined"        # the user did not trust it, asked again at the next start
    UNREACHABLE = "unreachable"  # no TLS handshake, checked again later

    INSTALLER_CERT = "rueckgrat-caddy.cert"  # the build scripts copy the hub's certificate there (scripts/build_packages.sh, scripts/windows_installer.ps1)
    BUNDLE = "rueckgrat-ca-bundle.pem"       # public CAs + the installer's certificate until the hub was checked
    TIMEOUT = 5  # s, of a handshake

    def __init__(self, host: str, port, pin_dir: Path, cache_dir: Path, installer_cert: Optional[Path] = None):
        self._host = (host or "").strip().lower()
        self._port = str(port or "").strip()
        self._pin_dir = Path(pin_dir)
        self._cache_dir = Path(cache_dir)
        self._installer_cert = Path(installer_cert) if installer_cert else None
        self._state: Optional[str] = None
        self._presented: Optional[bytes] = None    # DER of the certificate the hub showed at the last check
        self._error = ""

    @classmethod
    def for_hub(cls, host: str, port, data_dir: Path) -> "HubTrust":
        """the pins in the app's data folder (next to rueckgrat.conf), the installer's certificate in the assets or ~/.ssh"""
        assets = os.getenv("FLET_ASSETS_DIR")
        paths = [*([Path(assets) / cls.INSTALLER_CERT] if assets else []), Path.home() / ".ssh" / cls.INSTALLER_CERT]
        installer = next((p for p in paths if p.is_file()), None)
        cache = Path(os.getenv("FLET_APP_STORAGE_CACHE") or Path.home() / ".cache")
        return cls(host, port, Path(data_dir) / "hub-certs", cache, installer)

    # --- state ---

    def key(self) -> str:
        return f"{self._host}:{self._port}"

    def state(self) -> Optional[str]:
        return self._state

    def error(self) -> str:
        """why the last check could not trust the hub (INVALID, UNREACHABLE), "" otherwise"""
        return self._error

    def pending(self) -> bool:
        """not checked yet or the hub was not reachable: check() again"""
        return self._state in (None, self.UNREACHABLE)

    def fingerprint(self) -> str:
        """SHA-256 of the certificate the hub showed at the last check, "" before"""
        return self._fingerprint(self._presented) if self._presented else ""

    def pinned_fingerprint(self) -> str:
        der = self._pinned_der()
        return self._fingerprint(der) if der else ""

    def ca_file(self) -> str:
        """what requests (verify=), websockets and ssl contexts (cafile=) trust for this hub: only the pin once there is
        one, the public CAs for a public certificate, the public CAs and the installer's certificate until checked"""
        if self._pin_path().is_file():
            return str(self._pin_path())
        if self._installer_cert and self._state != self.PUBLIC:
            return self._bundle()
        return certifi.where()

    # --- the check and the user's answer ---

    def check(self) -> str:
        """one TLS handshake with the trusted certificates, a second one without verification to see the certificate
        when that fails. blocking (up to 2 * TIMEOUT), run it off the ui loop"""
        self._error = ""
        try:
            self._state = self._check()
        except (OSError, ValueError) as e:  # ssl.SSLError is an OSError, ValueError: the port is no number
            self._state, self._error = self.UNREACHABLE, repr(e)
        logger.info(f"hub certificate {self.key()}: {self._state} {self._error}".rstrip())
        return self._state

    def accept(self) -> bool:
        """the user trusts the UNKNOWN certificate (its fingerprint()): pinned for this host:port"""
        if self._state != self.UNKNOWN or not self._presented:
            return False
        self._pin(self._presented)
        self._state = self.PINNED
        return True

    def decline(self):
        if self._state == self.UNKNOWN:
            self._state = self.DECLINED

    def forget(self) -> bool:
        """drops this hub's pin (the user's choice, e.g. the hub got a new certificate), the next check() asks again"""
        if not self._pin_path().is_file():
            return False
        self._pin_path().unlink()
        logger.info(f"forgot the certificate of {self.key()}")
        self._state, self._presented, self._error = None, None, ""
        return True

    def _check(self) -> str:
        pinned = self._pinned_der()
        trusted = ssl.DER_cert_to_PEM_cert(pinned) if pinned else None
        try:
            self._handshake(self._context(trusted))
            self._presented = pinned
            return self.PINNED if pinned else self.PUBLIC
        except ssl.SSLCertVerificationError as e:
            error = e
        self._presented = self._handshake(self._context(None, verify=False))
        if pinned:
            if self._presented != pinned:
                return self.CHANGED
            self._error = error.verify_message      # e.g. a name the certificate is not for, or expired
            return self.INVALID
        # would the certificate work as the only trusted one? a name it is not made for or an expired one would not
        try:
            self._handshake(self._context(ssl.DER_cert_to_PEM_cert(self._presented)))
        except ssl.SSLCertVerificationError as e:
            self._error = e.verify_message
            return self.INVALID
        if self._presented == self._installer_der():
            self._pin(self._presented)
            return self.PINNED
        return self.UNKNOWN

    def _context(self, trusted_pem: Optional[str], verify: bool = True) -> ssl.SSLContext:
        """trusted_pem: the only certificate trusted, None: the public CAs (like requests)"""
        if not verify:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
            return context
        if trusted_pem:
            return ssl.create_default_context(cadata=trusted_pem)
        return ssl.create_default_context(cafile=certifi.where())

    def _handshake(self, context: ssl.SSLContext) -> bytes:
        """the DER of the hub's certificate, raises when the context does not trust it or the hub is not reachable"""
        with socket.create_connection((self._host, int(self._port)), timeout=self.TIMEOUT) as sock:
            with context.wrap_socket(sock, server_hostname=self._host) as tls:
                return tls.getpeercert(binary_form=True)

    # --- files ---

    def _pin_path(self) -> Path:
        name = re.sub(r"[^a-z0-9.-]", "_", self._host) + "_" + re.sub(r"[^0-9]", "_", self._port)
        return self._pin_dir / f"{name}.pem"

    def _pinned_der(self) -> Optional[bytes]:
        return self._read_der(self._pin_path())

    def _installer_der(self) -> Optional[bytes]:
        return self._read_der(self._installer_cert) if self._installer_cert else None

    def _pin(self, der: bytes):
        self._pin_dir.mkdir(parents=True, exist_ok=True)
        self._pin_path().write_text(ssl.DER_cert_to_PEM_cert(der))
        logger.info(f"pinned the certificate of {self.key()}: {self._fingerprint(der)}")

    def _bundle(self) -> str:
        """public CAs + the installer's certificate in one PEM file, so both cloudflare and direct caddy connections
        verify before the hub was checked (the way the chat trusted the hub before #251)"""
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        bundle = self._cache_dir / self.BUNDLE
        bundle.write_text(Path(certifi.where()).read_text().rstrip() + "\n" + self._installer_cert.read_text())
        return str(bundle)

    @staticmethod
    def _read_der(path: Path) -> Optional[bytes]:
        try:
            return ssl.PEM_cert_to_DER_cert(path.read_text())
        except (OSError, ValueError):
            return None

    @staticmethod
    def _fingerprint(der: bytes) -> str:
        digest = hashlib.sha256(der).hexdigest().upper()
        return ":".join(digest[i:i + 2] for i in range(0, len(digest), 2))
