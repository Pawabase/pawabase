"""A database URL can pin the one certificate to trust (``ssl_ca``): a dedicated project's server has its own certificate for its IP."""

from __future__ import annotations

import base64
import datetime as dt
import ipaddress
import ssl

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from pawabase_server.data.source import DataSourceError, pinned_ca


def certificate(ip: str) -> bytes:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, ip)])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=30))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(ip))]), critical=False
        )
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.DER)


def test_a_url_without_ssl_ca_is_left_alone():
    url = "postgres://u:p@10.0.0.1:5432/db?ssl=require"
    assert pinned_ca(url) == (url, None)


def test_ssl_ca_becomes_a_context_trusting_only_that_certificate_and_leaves_the_url():
    der = certificate("102.209.46.249")
    url = f"postgres://u:p@102.209.46.249:5432/db?ssl=require&ssl_ca={base64.urlsafe_b64encode(der).decode().rstrip('=')}"
    rest, context = pinned_ca(url)
    assert rest == "postgres://u:p@102.209.46.249:5432/db?ssl=require"
    assert (
        isinstance(context, ssl.SSLContext)
        and context.check_hostname
        and context.verify_mode == ssl.CERT_REQUIRED
    )
    assert [c["subject"] for c in context.get_ca_certs()] == [
        ((("commonName", "102.209.46.249"),),)
    ]


def test_a_broken_ssl_ca_is_refused():
    with pytest.raises(DataSourceError, match="invalid ssl_ca"):
        pinned_ca("postgres://u:p@h:5432/db?ssl_ca=bm90LWEtY2VydA")
