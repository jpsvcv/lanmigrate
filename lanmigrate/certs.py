"""Optional TLS certificate generation for LanMigrate (local CA + server cert).

Requires the optional ``cryptography`` package (``pip install 'lanmigrate[tls]'``).
The core server/client only need the Python standard library; they consume the
PEM files produced here via ``--tls-cert``/``--tls-key`` and ``--ca``.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import ipaddress
import os
import socket
from pathlib import Path

from .common import LanMigrateError, ValidationError


def _load_crypto():
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    except ImportError as exc:  # pragma: no cover - depends on optional extra
        raise LanMigrateError(
            "TLS certificate generation requires the optional dependency 'cryptography' "
            "(install with: pip install 'lanmigrate[tls]')"
        ) from exc
    return x509, hashes, serialization, rsa, ExtendedKeyUsageOID, NameOID


def generate_ca_and_server_cert(
    out_dir,
    ips=(),
    dns_names=(),
    force: bool = False,
    common_name: str | None = None,
    ca_days: int = 825,
    server_days: int = 825,
) -> dict:
    """Create a local CA and a TLS server certificate/key pair in *out_dir*.

    Returns a dictionary with paths and SHA-256 fingerprints (no private key
    material). Existing files are kept unless *force* is true.
    """
    x509, hashes, serialization, rsa, ExtendedKeyUsageOID, NameOID = _load_crypto()
    ips = tuple(ips or ())
    dns_names = tuple(dns_names or ())
    out = Path(out_dir).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    ca_key_p = out / "ca.key"
    ca_crt_p = out / "ca.crt"
    srv_key_p = out / "server.key"
    srv_crt_p = out / "server.crt"
    full_p = out / "server-fullchain.crt"
    if not force and any(p.exists() for p in (ca_key_p, ca_crt_p, srv_key_p, srv_crt_p)):
        raise LanMigrateError(f"TLS files already exist in {out} (use --force to regenerate)")

    hostname = socket.gethostname() or "lanmigrate-server"
    dns_list: list[str] = []
    for name in (*dns_names, hostname, "localhost"):
        name = str(name or "").strip()
        if name and name not in dns_list:
            dns_list.append(name)
    ip_list: list[str] = []
    for raw in (*ips, "127.0.0.1"):
        raw = str(raw or "").strip()
        if not raw:
            continue
        try:
            parsed_ip = str(ipaddress.ip_address(raw))
        except ValueError as exc:
            raise ValidationError(f"invalid IP address for certificate SAN: {raw!r}") from exc
        if parsed_ip not in ip_list:
            ip_list.append(parsed_ip)

    now = _dt.datetime.now(_dt.timezone.utc)
    not_before = now - _dt.timedelta(days=1)

    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    ca_name = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "LanMigrate"),
            x509.NameAttribute(NameOID.COMMON_NAME, "LanMigrate Local CA"),
        ]
    )
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(not_before)
        .not_valid_after(not_before + _dt.timedelta(days=ca_days))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, content_commitment=False, key_encipherment=False,
                data_encipherment=False, key_agreement=False, key_cert_sign=True,
                crl_sign=True, encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )

    srv_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    san = [x509.DNSName(d) for d in dns_list] + [x509.IPAddress(ipaddress.ip_address(i)) for i in ip_list]
    srv_name = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "LanMigrate"),
            x509.NameAttribute(NameOID.COMMON_NAME, str(common_name or hostname)),
        ]
    )
    srv_cert = (
        x509.CertificateBuilder()
        .subject_name(srv_name)
        .issuer_name(ca_name)
        .public_key(srv_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(not_before)
        .not_valid_after(not_before + _dt.timedelta(days=server_days))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, content_commitment=False, key_encipherment=True,
                data_encipherment=False, key_agreement=False, key_cert_sign=False,
                crl_sign=False, encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectAlternativeName(san), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(srv_key.public_key()), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False
        )
        .sign(ca_key, hashes.SHA256())
    )

    key_pem = serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()
    ca_crt_pem = ca_cert.public_bytes(serialization.Encoding.PEM)
    srv_crt_pem = srv_cert.public_bytes(serialization.Encoding.PEM)
    ca_key_p.write_bytes(ca_key.private_bytes(*key_pem))
    srv_key_p.write_bytes(srv_key.private_bytes(*key_pem))
    ca_crt_p.write_bytes(ca_crt_pem)
    srv_crt_p.write_bytes(srv_crt_pem)
    full_p.write_bytes(srv_crt_pem + ca_crt_pem)
    for p in (ca_key_p, srv_key_p):
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass

    der_enc = serialization.Encoding.DER
    ca_fp = hashlib.sha256(ca_cert.public_bytes(der_enc)).hexdigest().upper()
    srv_fp = hashlib.sha256(srv_cert.public_bytes(der_enc)).hexdigest().upper()
    return {
        "out_dir": str(out),
        "ca_cert": str(ca_crt_p),
        "ca_key": str(ca_key_p),
        "server_cert": str(srv_crt_p),
        "server_key": str(srv_key_p),
        "server_fullchain": str(full_p),
        "dns_names": dns_list,
        "ip_addresses": ip_list,
        "ca_fingerprint_sha256": ":".join(ca_fp[i : i + 2] for i in range(0, len(ca_fp), 2)),
        "server_fingerprint_sha256": ":".join(srv_fp[i : i + 2] for i in range(0, len(srv_fp), 2)),
        "valid_until": (not_before + _dt.timedelta(days=server_days)).strftime("%Y-%m-%d"),
    }
