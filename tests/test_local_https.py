import datetime as dt
import ssl

from cryptography import x509
from twitchio import web

from src.local_https import CERT_NAME, KEY_NAME, ensure_localhost_cert, make_ssl_context


def test_cert_generated_for_localhost_and_reused(tmp_path):
    cert, key = ensure_localhost_cert(tmp_path)
    assert cert.name == CERT_NAME and key.name == KEY_NAME and cert.is_file() and key.is_file()
    parsed = x509.load_pem_x509_certificate(cert.read_bytes())
    sans = parsed.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert "localhost" in sans.get_values_for_type(x509.DNSName)
    assert parsed.not_valid_after_utc - dt.datetime.now(dt.timezone.utc) > dt.timedelta(days=365)
    first = cert.read_bytes()
    ensure_localhost_cert(tmp_path)
    assert cert.read_bytes() == first  # reused, not regenerated


def test_cert_regenerated_when_garbage(tmp_path):
    cert, key = ensure_localhost_cert(tmp_path)
    cert.write_text("garbage")
    ensure_localhost_cert(tmp_path)
    x509.load_pem_x509_certificate(cert.read_bytes())


def test_adapter_redirect_uri_is_https_localhost(tmp_path):
    ctx = make_ssl_context(tmp_path)
    assert isinstance(ctx, ssl.SSLContext)
    adapter = web.AiohttpAdapter(host="localhost", port=4343, ssl_context=ctx)
    assert adapter.redirect_url == "https://localhost:4343/oauth/callback"
