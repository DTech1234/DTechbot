"""Self-signed localhost certificate for the OAuth callback server (Twitch requires an https redirect URI).

The certificate is generated once into ``certs/`` (gitignored) and reused until it nears expiry.
It only protects a loopback connection between the owner's browser and this bot.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import ipaddress
import logging
import os
import ssl
from pathlib import Path

log = logging.getLogger("dtechbot.twitch")

DEFAULT_CERT_DIR = Path(__file__).resolve().parent.parent / "certs"
CERT_NAME = "localhost.crt"
KEY_NAME = "localhost.key"
VALID_DAYS = 825
RENEW_BEFORE_DAYS = 30


def _cert_is_fresh(cert_path: Path, now: dt.datetime | None = None) -> bool:
    """True if the PEM cert at ``cert_path`` exists, parses and is valid for > RENEW_BEFORE_DAYS."""
    try:
        from cryptography import x509

        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        now = now or dt.datetime.now(dt.timezone.utc)
        return cert.not_valid_after_utc - now > dt.timedelta(days=RENEW_BEFORE_DAYS) and cert.not_valid_before_utc <= now
    except Exception:
        return False


def ensure_localhost_cert(cert_dir: Path | str | None = None) -> tuple[Path, Path]:
    """Return ``(cert_path, key_path)``, generating a self-signed cert for localhost if missing/expiring."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    folder = Path(cert_dir) if cert_dir else DEFAULT_CERT_DIR
    cert_path, key_path = folder / CERT_NAME, folder / KEY_NAME
    if cert_path.is_file() and key_path.is_file() and _cert_is_fresh(cert_path):
        return cert_path, key_path

    folder.mkdir(parents=True, exist_ok=True)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=VALID_DAYS))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                 x509.IPAddress(ipaddress.ip_address("::1"))]
            ),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    with contextlib.suppress(OSError):
        os.chmod(key_path, 0o600)
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    log.info("Generated a self-signed localhost certificate in %s", folder)
    return cert_path, key_path


def make_ssl_context(cert_dir: Path | str | None = None) -> ssl.SSLContext:
    """Server-side SSL context using the (possibly freshly generated) localhost certificate."""
    cert_path, key_path = ensure_localhost_cert(cert_dir)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(str(cert_path), str(key_path))
    return ctx
