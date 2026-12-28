"""
certs.py – Lokale Root-CA & automatische LAN-TLS-Zertifikate (HTTPS)
====================================================================
Erzeugt mit `cryptography` (ohne externes openssl/mkcert):
  - Lokale ECDSA-Root-CA (`recordings/certs/ca.crt` + `ca.key`, 10 Jahre)
  - Automatisches Server-Zertifikat (`server.crt` + `server.key`, 365 Tage)
    mit allen erkannten lokalen IPv4-Adressen, `localhost`, `<hostname>.local`
    und `wisi-tv.local` als SubjectAlternativeName (SAN).

Wird genutzt für:
  - Parallelen HTTPS-Server-Listener (z. B. Port 8443 neben HTTP 8888)
  - Root-CA Download (`/wisi-local-ca.crt`) & Apple `.mobileconfig` (`com.apple.security.root`)
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import ipaddress
import logging
import os
from pathlib import Path
import socket
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from ..cli.discovery import _get_local_ipv4_addresses
from .scheduler import RECORDINGS_DIR

log = logging.getLogger("wisi.https")

DEFAULT_CERT_DIR = RECORDINGS_DIR / "certs"
DEFAULT_MDNS_HOST = "wisi-tv.local"
CA_COMMON_NAME = "WISI OR S2D Local CA"


@dataclass
class CertBundleInfo:
    cert_dir: Path
    ca_cert_path: Path
    ca_key_path: Path
    server_cert_path: Path
    server_key_path: Path
    dns_names: list[str]
    ip_addresses: list[str]
    ca_fingerprint_sha256: str
    expires_at: str


def _safe_hostname() -> str:
    raw = (socket.gethostname() or "wisi-tv").strip().lower()
    clean = "".join(c if c.isalnum() or c == "-" else "-" for c in raw).strip("-")
    return clean or "wisi-tv"


def normalize_san_hosts(raw: str | list[str] | None) -> list[str]:
    """Normalisiert Hostnamen/IPs (entfernt Schema, Pfad, Port und Duplikate)."""
    if raw is None:
        return []
    tokens: list[str] = []
    items = [raw] if isinstance(raw, str) else list(raw)
    for entry in items:
        text = str(entry or "")
        for part in text.replace(";", ",").replace("\n", ",").split(","):
            for tok in part.split():
                v = tok.strip().lower()
                if not v:
                    continue
                if "://" in v:
                    v = v.split("://", 1)[1]
                v = v.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].strip()
                if v.startswith("[") and "]" in v:
                    v = v[1 : v.index("]")]
                elif v.count(":") == 1:
                    host_part, port_part = v.rsplit(":", 1)
                    if port_part.isdigit():
                        v = host_part
                v = v.rstrip(".")
                if v and v not in tokens:
                    tokens.append(v)
    return tokens


def collect_local_san_targets(extra_hosts: list[str] | None = None) -> tuple[list[str], list[str]]:
    """Sammelt lokale DNS-Namen (.local), IPv4-Adressen und optionale externe Hosts (z. B. MyFRITZ!)."""
    host_short = _safe_hostname()
    dns_candidates = ["localhost", f"{host_short}.local", DEFAULT_MDNS_HOST, host_short]
    ip_candidates = ["127.0.0.1", *_get_local_ipv4_addresses()]
    env_extra = normalize_san_hosts(os.environ.get("WISI_EXTERNAL_HOST", ""))
    norm_extra = normalize_san_hosts(extra_hosts)

    dns_set: list[str] = []
    ip_set: list[str] = []

    def _add_host(val: str) -> None:
        v = val.strip().lower()
        if not v:
            return
        try:
            ipaddress.ip_address(v)
            if v not in ip_set:
                ip_set.append(v)
        except ValueError:
            if v not in dns_set:
                dns_set.append(v)

    for item in ip_candidates:
        _add_host(item)
    for item in dns_candidates:
        _add_host(item)
    for item in [*env_extra, *norm_extra]:
        _add_host(item)

    return dns_set, ip_set


def _write_private_key(path: Path, key: ec.EllipticCurvePrivateKey) -> None:
    pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    path.write_bytes(pem)
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def _load_ca(ca_cert_path: Path, ca_key_path: Path) -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey] | None:
    if not ca_cert_path.is_file() or not ca_key_path.is_file():
        return None
    try:
        cert = x509.load_pem_x509_certificate(ca_cert_path.read_bytes())
        key = serialization.load_pem_private_key(ca_key_path.read_bytes(), password=None)
        if not isinstance(key, ec.EllipticCurvePrivateKey):
            return None
        now = datetime.now(timezone.utc)
        if cert.not_valid_after_utc <= now + timedelta(days=30):
            return None
        return cert, key
    except Exception as exc:
        log.warning("Bestehende Root-CA ungültig, erzeuge neu: %s", exc)
        return None


def ensure_local_ca(cert_dir: Path = DEFAULT_CERT_DIR) -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey]:
    """Lädt oder erzeugt die lokale WISI OR S2D Root-CA (ECDSA P-256, 10 Jahre)."""
    cert_dir.mkdir(parents=True, exist_ok=True)
    ca_cert_path = cert_dir / "ca.crt"
    ca_key_path = cert_dir / "ca.key"

    loaded = _load_ca(ca_cert_path, ca_key_path)
    if loaded is not None:
        return loaded

    ca_key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(timezone.utc) - timedelta(minutes=5)
    subject = issuer = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, CA_COMMON_NAME),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "WISI OR S2D Server"),
    ])
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=1), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    _write_private_key(ca_key_path, ca_key)
    ca_cert_path.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
    log.info("Lokale Root-CA erzeugt: %s", ca_cert_path)
    return ca_cert, ca_key


def _leaf_covers_targets(
    leaf_cert_path: Path,
    leaf_key_path: Path,
    ca_cert: x509.Certificate,
    dns_names: list[str],
    ip_addresses: list[str],
) -> x509.Certificate | None:
    if not leaf_cert_path.is_file() or not leaf_key_path.is_file():
        return None
    try:
        cert = x509.load_pem_x509_certificate(leaf_cert_path.read_bytes())
        _ = serialization.load_pem_private_key(leaf_key_path.read_bytes(), password=None)
        now = datetime.now(timezone.utc)
        if cert.not_valid_after_utc <= now + timedelta(days=14):
            return None
        if cert.issuer != ca_cert.subject:
            return None
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        existing_dns = {d.lower() for d in san.get_values_for_type(x509.DNSName)}
        existing_ips = {str(ip) for ip in san.get_values_for_type(x509.IPAddress)}
        if not set(dns_names).issubset(existing_dns):
            return None
        if not set(ip_addresses).issubset(existing_ips):
            return None
        return cert
    except Exception:
        return None


def ensure_server_cert(
    cert_dir: Path = DEFAULT_CERT_DIR,
    extra_hosts: list[str] | None = None,
    force: bool = False,
) -> CertBundleInfo:
    """Stellt ein gültiges SAN-Server-Zertifikat (365 Tage) für alle LAN-IPs & .local bereit."""
    ca_cert, ca_key = ensure_local_ca(cert_dir)
    dns_names, ip_addresses = collect_local_san_targets(extra_hosts=extra_hosts)

    server_cert_path = cert_dir / "server.crt"
    server_key_path = cert_dir / "server.key"
    ca_cert_path = cert_dir / "ca.crt"
    ca_key_path = cert_dir / "ca.key"

    leaf_cert = None if force else _leaf_covers_targets(server_cert_path, server_key_path, ca_cert, dns_names, ip_addresses)
    if leaf_cert is None:
        leaf_key = ec.generate_private_key(ec.SECP256R1())
        now = datetime.now(timezone.utc) - timedelta(minutes=5)
        san_entries: list[x509.GeneralName] = [x509.DNSName(name) for name in dns_names]
        for ip_str in ip_addresses:
            san_entries.append(x509.IPAddress(ipaddress.ip_address(ip_str)))

        subject = x509.Name([
            x509.NameAttribute(NameOID.COMMON_NAME, DEFAULT_MDNS_HOST),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "WISI OR S2D Server"),
        ])
        leaf_cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(ca_cert.subject)
            .public_key(leaf_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now)
            .not_valid_after(now + timedelta(days=365))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=True,
                    key_cert_sign=False,
                    crl_sign=False,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(leaf_key.public_key()), critical=False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(
                    ca_cert.extensions.get_extension_for_class(x509.SubjectKeyIdentifier).value
                ),
                critical=False,
            )
            .sign(ca_key, hashes.SHA256())
        )
        _write_private_key(server_key_path, leaf_key)
        server_cert_path.write_bytes(leaf_cert.public_bytes(serialization.Encoding.PEM))
        log.info("Lokales Server-Zertifikat erstellt (%s, %d IPs)", ", ".join(dns_names), len(ip_addresses))

    try:
        san_val = leaf_cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        out_dns = [d.lower() for d in san_val.get_values_for_type(x509.DNSName)]
        out_ips = [str(ip) for ip in san_val.get_values_for_type(x509.IPAddress)]
    except Exception:
        out_dns, out_ips = dns_names, ip_addresses

    fp_bytes = ca_cert.fingerprint(hashes.SHA256())
    fp_hex = ":".join(f"{b:02X}" for b in fp_bytes)
    return CertBundleInfo(
        cert_dir=cert_dir,
        ca_cert_path=ca_cert_path,
        ca_key_path=ca_key_path,
        server_cert_path=server_cert_path,
        server_key_path=server_key_path,
        dns_names=out_dns,
        ip_addresses=out_ips,
        ca_fingerprint_sha256=fp_hex,
        expires_at=leaf_cert.not_valid_after_utc.strftime("%Y-%m-%d"),
    )


def get_ca_der_bytes(cert_dir: Path = DEFAULT_CERT_DIR) -> bytes:
    ca_cert, _ = ensure_local_ca(cert_dir)
    return ca_cert.public_bytes(serialization.Encoding.DER)


def get_ca_pem_bytes(cert_dir: Path = DEFAULT_CERT_DIR) -> bytes:
    ca_cert, _ = ensure_local_ca(cert_dir)
    return ca_cert.public_bytes(serialization.Encoding.PEM)


def get_cert_info(cert_dir: Path = DEFAULT_CERT_DIR) -> dict[str, Any]:
    bundle = ensure_server_cert(cert_dir)
    return {
        "ready": bundle.server_cert_path.is_file() and bundle.server_key_path.is_file(),
        "mdns_host": f"{_safe_hostname()}.local",
        "alias_host": DEFAULT_MDNS_HOST,
        "ca_fingerprint_sha256": bundle.ca_fingerprint_sha256,
        "dns_names": bundle.dns_names,
        "ip_addresses": bundle.ip_addresses,
        "expires_at": bundle.expires_at,
        "cert_dir": str(bundle.cert_dir),
    }
