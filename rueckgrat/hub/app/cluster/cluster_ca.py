"""#327 Internal Cluster CA for TLS between Hub and Cluster Nodes."""
from __future__ import annotations

import hashlib
import ipaddress
import os
import ssl
import subprocess
import tempfile
import threading
from pathlib import Path


class ClusterCaError(RuntimeError):
    """Raised when generating or signing cluster TLS certificates fails."""


class ClusterCa:
    """Manages an ECDSA P-256 internal Cluster CA persisted in cluster_settings,
    and signs per-node server certificates with SANs (IPs + DNS names)."""

    CA_CERT_KEY = "cluster_ca_cert_pem"
    CA_KEY_KEY = "cluster_ca_key_pem"
    CA_FP_KEY = "cluster_ca_fingerprint"
    NODE_CERT_PREFIX = "node_tls_cert:"
    NODE_KEY_PREFIX = "node_tls_key:"
    NODE_SANS_PREFIX = "node_tls_sans:"
    NODE_CA_FP_PREFIX = "node_tls_ca_fp:"
    DEFAULT_DAYS = 3650
    DEFAULT_CA_PATH = Path("/hub/config/cluster-ca.crt")

    def __init__(self, db) -> None:
        self._db = db
        self._lock = threading.Lock()

    @staticmethod
    def normalize_fingerprint(fingerprint: str) -> str:
        """Normalizes a SHA-256 fingerprint to 64 lowercase hex characters without colons."""
        return "".join(ch for ch in (fingerprint or "").strip().lower() if ch in "0123456789abcdef")

    @staticmethod
    def cert_sha256_fingerprint(cert_pem: str, *, colons: bool = False) -> str:
        der = ssl.PEM_cert_to_DER_cert(cert_pem)
        digest = hashlib.sha256(der).hexdigest()
        if colons:
            upper = digest.upper()
            return ":".join(upper[i:i + 2] for i in range(0, len(upper), 2))
        return digest.lower()

    @staticmethod
    def collect_node_sans(
        ip: str = "",
        hostname: str = "",
        *,
        is_hub_node: bool = False,
        extra: list[str] | None = None,
    ) -> list[str]:
        candidates: list[str] = [
            "localhost",
            "127.0.0.1",
            "::1",
            "node",
            "rueckgrat_node",
        ]
        if is_hub_node:
            candidates.append("host.docker.internal")
        if ip and ip.strip():
            candidates.append(ip.strip().strip("[]"))
        if hostname and hostname.strip():
            candidates.append(hostname.strip())
        for item in extra or []:
            cleaned = (item or "").strip().strip("[]")
            if cleaned:
                candidates.append(cleaned)

        seen: set[str] = set()
        result: list[str] = []
        for host in candidates:
            cleaned = host.strip().rstrip(".")
            if not cleaned:
                continue
            key = cleaned.lower()
            if key not in seen:
                seen.add(key)
                result.append(cleaned)
        return result

    @staticmethod
    def format_san_extension(hosts: list[str]) -> str:
        entries: list[str] = []
        for host in hosts:
            cleaned = (host or "").strip().strip("[]")
            if not cleaned:
                continue
            try:
                ipaddress.ip_address(cleaned)
                entries.append(f"IP:{cleaned}")
            except ValueError:
                entries.append(f"DNS:{cleaned}")
        return ",".join(entries)

    def _read_settings(self, keys: list[str]) -> dict[str, str]:
        if not keys:
            return {}
        placeholders = ",".join("?" for _ in keys)
        with self._db.get_connection() as conn:
            rows = conn.execute(
                f"SELECT key, value FROM cluster_settings WHERE key IN ({placeholders})",
                tuple(keys),
            ).fetchall()
        return {row["key"]: (row["value"] or "") for row in rows}

    def _write_settings(self, items: list[tuple[str, str]]) -> None:
        with self._db.get_connection() as conn:
            for key, value in items:
                conn.execute(
                    "INSERT INTO cluster_settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, value),
                )
            conn.commit()

    @staticmethod
    def _run_openssl(args: list[str], error_context: str) -> None:
        proc = subprocess.run(
            ["openssl", *args],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise ClusterCaError(f"{error_context}: {detail}")

    def ensure_ca(self, *, force: bool = False) -> tuple[str, str, str]:
        """Returns (ca_cert_pem, ca_key_pem, ca_fingerprint_hex), creating and persisting the CA if needed."""
        with self._lock:
            existing = self._read_settings([self.CA_CERT_KEY, self.CA_KEY_KEY, self.CA_FP_KEY])
            cert_pem = existing.get(self.CA_CERT_KEY, "").strip()
            key_pem = existing.get(self.CA_KEY_KEY, "").strip()
            fp = self.normalize_fingerprint(existing.get(self.CA_FP_KEY, ""))
            if not force and cert_pem and key_pem:
                if len(fp) != 64:
                    fp = self.cert_sha256_fingerprint(cert_pem)
                    self._write_settings([(self.CA_FP_KEY, fp)])
                return cert_pem + "\n", key_pem + "\n", fp

            with tempfile.TemporaryDirectory(prefix="rg_cluster_ca_") as tmpdir:
                tmp = Path(tmpdir)
                key_path = tmp / "ca.key"
                cert_path = tmp / "ca.crt"
                ext_path = tmp / "ca.cnf"
                ext_path.write_text(
                    "[req]\n"
                    "distinguished_name = dn\n"
                    "x509_extensions = v3_ca\n"
                    "prompt = no\n"
                    "[dn]\n"
                    "CN = Rueckgrat Cluster CA\n"
                    "[v3_ca]\n"
                    "basicConstraints = critical, CA:TRUE, pathlen:0\n"
                    "keyUsage = critical, keyCertSign, cRLSign\n"
                    "subjectKeyIdentifier = hash\n",
                    encoding="utf-8",
                )
                self._run_openssl(
                    ["ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", str(key_path)],
                    "Failed to generate Cluster CA private key",
                )
                self._run_openssl(
                    [
                        "req", "-x509", "-new", "-sha256",
                        "-days", str(self.DEFAULT_DAYS),
                        "-key", str(key_path),
                        "-out", str(cert_path),
                        "-config", str(ext_path),
                    ],
                    "Failed to generate Cluster CA certificate",
                )
                cert_pem = cert_path.read_text(encoding="utf-8")
                key_pem = key_path.read_text(encoding="utf-8")

            fp = self.cert_sha256_fingerprint(cert_pem)
            self._write_settings([
                (self.CA_CERT_KEY, cert_pem.strip()),
                (self.CA_KEY_KEY, key_pem.strip()),
                (self.CA_FP_KEY, fp),
            ])
            return cert_pem, key_pem, fp

    def get_ca_cert_pem(self) -> str:
        cert_pem, _, _ = self.ensure_ca()
        return cert_pem

    def get_ca_fingerprint(self, *, colons: bool = False) -> str:
        cert_pem, _, fp = self.ensure_ca()
        if colons:
            return self.cert_sha256_fingerprint(cert_pem, colons=True)
        return fp

    def sign_server_cert(
        self,
        common_name: str,
        sans: list[str],
        *,
        days: int = DEFAULT_DAYS,
    ) -> tuple[str, str]:
        """Signs a fresh ECDSA P-256 server leaf certificate with the internal Cluster CA."""
        ca_cert_pem, ca_key_pem, _ = self.ensure_ca()
        san_str = self.format_san_extension(sans)
        if not san_str:
            raise ClusterCaError("Cannot sign server certificate without at least one SAN")
        cn = ((common_name or "").strip() or "rueckgrat-node")[:64]

        with tempfile.TemporaryDirectory(prefix="rg_leaf_cert_") as tmpdir:
            tmp = Path(tmpdir)
            ca_cert_path = tmp / "ca.crt"
            ca_key_path = tmp / "ca.key"
            leaf_key_path = tmp / "leaf.key"
            leaf_csr_path = tmp / "leaf.csr"
            leaf_cert_path = tmp / "leaf.crt"
            ext_path = tmp / "leaf.ext"

            ca_cert_path.write_text(ca_cert_pem, encoding="utf-8")
            ca_key_path.write_text(ca_key_pem, encoding="utf-8")
            ext_path.write_text(
                "basicConstraints = critical, CA:FALSE\n"
                "keyUsage = critical, digitalSignature, keyEncipherment\n"
                "extendedKeyUsage = serverAuth\n"
                f"subjectAltName = {san_str}\n"
                "authorityKeyIdentifier = keyid,issuer\n",
                encoding="utf-8",
            )

            self._run_openssl(
                ["ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", str(leaf_key_path)],
                "Failed to generate server private key",
            )
            self._run_openssl(
                [
                    "req", "-new", "-sha256",
                    "-key", str(leaf_key_path),
                    "-out", str(leaf_csr_path),
                    "-subj", f"/CN={cn}",
                ],
                "Failed to generate server CSR",
            )
            self._run_openssl(
                [
                    "x509", "-req", "-sha256",
                    "-in", str(leaf_csr_path),
                    "-CA", str(ca_cert_path),
                    "-CAkey", str(ca_key_path),
                    "-CAcreateserial",
                    "-out", str(leaf_cert_path),
                    "-days", str(days),
                    "-extfile", str(ext_path),
                ],
                "Failed to sign server certificate with Cluster CA",
            )
            return leaf_cert_path.read_text(encoding="utf-8"), leaf_key_path.read_text(encoding="utf-8")

    def ensure_node_cert(
        self,
        node_id: str,
        sans: list[str],
        *,
        common_name: str = "",
        force: bool = False,
    ) -> tuple[str, str]:
        """Returns (cert_pem, key_pem) for a node, re-signing automatically if SANs or CA changed."""
        clean_id = (node_id or "").strip()
        if not clean_id:
            raise ClusterCaError("node_id is required to sign a node certificate")

        _, _, ca_fp = self.ensure_ca()
        san_str = self.format_san_extension(sans)
        required_sans = {s for s in san_str.split(",") if s}

        cert_k = f"{self.NODE_CERT_PREFIX}{clean_id}"
        key_k = f"{self.NODE_KEY_PREFIX}{clean_id}"
        sans_k = f"{self.NODE_SANS_PREFIX}{clean_id}"
        cafp_k = f"{self.NODE_CA_FP_PREFIX}{clean_id}"

        with self._lock:
            stored = self._read_settings([cert_k, key_k, sans_k, cafp_k])
            existing_cert = stored.get(cert_k, "").strip()
            existing_key = stored.get(key_k, "").strip()
            existing_sans = {s for s in stored.get(sans_k, "").split(",") if s}
            existing_ca_fp = self.normalize_fingerprint(stored.get(cafp_k, ""))

            if (
                not force
                and existing_cert
                and existing_key
                and existing_ca_fp == ca_fp
                and required_sans.issubset(existing_sans)
            ):
                return existing_cert + "\n", existing_key + "\n"

        cn = (common_name or "").strip() or f"rueckgrat-node-{clean_id[:16]}"
        cert_pem, key_pem = self.sign_server_cert(cn, sans)
        with self._lock:
            self._write_settings([
                (cert_k, cert_pem.strip()),
                (key_k, key_pem.strip()),
                (sans_k, san_str),
                (cafp_k, ca_fp),
            ])
        return cert_pem, key_pem

    def sync_ca_file(self, path: Path | None = None) -> bool:
        """Writes the Cluster CA certificate to disk if the target directory is writable."""
        target = path or Path(os.environ.get("CLUSTER_CA_CERT", str(self.DEFAULT_CA_PATH)))
        try:
            cert_pem = self.get_ca_cert_pem()
            if target.is_file():
                try:
                    if target.read_text(encoding="utf-8") == cert_pem:
                        return True
                except OSError:
                    pass
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(target.suffix + ".tmp")
            tmp.write_text(cert_pem, encoding="utf-8")
            os.chmod(tmp, 0o644)
            os.replace(tmp, target)
            return True
        except OSError:
            return False
