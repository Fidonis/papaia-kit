"""Delivery to papaia-audit over mutual TLS with a throwaway test PKI."""

from __future__ import annotations

import asyncio
import datetime as dt
import ipaddress
import json
import sqlite3
import ssl
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from papaia_kit.audit.transport import (
    INGEST_URL,
    HttpsIngestTransport,
    IngestError,
    ThreadedIngestTransport,
)
from papaia_kit.audit.writer import AuditWriter
from tests.audit_ingest import sqlite_connect
from tests.test_audit_writer import event

# Port range reserved for this test suite on shared hosts.
PORTS = range(58200, 58220)


@dataclass
class Pki:
    ca: Path
    server_cert: Path
    server_key: Path
    client_cert: Path
    client_key: Path
    other_ca: Path
    misnamed_cert: Path
    misnamed_key: Path


def _key() -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(ec.SECP256R1())


def _name(cn: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _ca(cn: str) -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey]:
    key = _key()
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(_name(cn))
        .issuer_name(_name(cn))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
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
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    return cert, key


def _leaf(
    cn: str,
    ca: tuple[x509.Certificate, ec.EllipticCurvePrivateKey],
    usage: x509.ObjectIdentifier,
    names: list[x509.GeneralName] | None = None,
) -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey]:
    key = _key()
    now = dt.datetime.now(dt.UTC)
    ca_cert, ca_key = ca
    cert = (
        x509.CertificateBuilder()
        .subject_name(_name(cn))
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([usage]), critical=False)
        .add_extension(
            x509.SubjectAlternativeName(
                names
                or [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    return cert, key


def _write(path: Path, cert: x509.Certificate, key: ec.EllipticCurvePrivateKey | None) -> None:
    path.with_suffix(".crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    if key is not None:
        path.with_suffix(".key").write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )


@pytest.fixture(scope="module")
def pki(tmp_path_factory: pytest.TempPathFactory) -> Pki:
    root = tmp_path_factory.mktemp("pki")
    ca = _ca("test platform ca")
    other = _ca("unrelated ca")
    server = _leaf("papaia-audit", ca, x509.oid.ExtendedKeyUsageOID.SERVER_AUTH)
    client = _leaf("papaia-flow", ca, x509.oid.ExtendedKeyUsageOID.CLIENT_AUTH)
    # Signed by the platform CA, but for a name other than the host dialled.
    misnamed = _leaf(
        "papaia-other",
        ca,
        x509.oid.ExtendedKeyUsageOID.SERVER_AUTH,
        [x509.DNSName("papaia-other.invalid")],
    )
    _write(root / "ca", ca[0], None)
    _write(root / "other-ca", other[0], None)
    _write(root / "server", *server)
    _write(root / "client", *client)
    _write(root / "misnamed", *misnamed)
    return Pki(
        ca=root / "ca.crt",
        server_cert=root / "server.crt",
        server_key=root / "server.key",
        client_cert=root / "client.crt",
        client_key=root / "client.key",
        other_ca=root / "other-ca.crt",
        misnamed_cert=root / "misnamed.crt",
        misnamed_key=root / "misnamed.key",
    )


class IngestServer:
    """Minimal mTLS ``POST /v1/ingest`` that records peers and acknowledges every row."""

    def __init__(self, pki: Pki, status: int = 200, *, misnamed: bool = False) -> None:
        self.requests: list[dict[str, Any]] = []
        self.status = status
        # Body of an answer other than 200 (papaia-audit's refusal); None: the ack.
        self.refusal: bytes | None = None
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers["Content-Length"])
                body = self.rfile.read(length)
                peer = self.connection.getpeercert()
                rows = [json.loads(line) for line in body.decode().splitlines()]
                outer.requests.append(
                    {
                        "path": self.path,
                        "content_type": self.headers["Content-Type"],
                        "peer": dict(item[0] for item in peer["subject"]),
                        "rows": rows,
                    }
                )
                reply = json.dumps(
                    {
                        "acknowledged": [
                            {"source_seq": r["source_seq"], "seq": 100 + i}
                            for i, r in enumerate(rows)
                        ]
                    }
                ).encode()
                if outer.status != 200 and outer.refusal is not None:
                    reply = outer.refusal
                self.send_response(outer.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)

            def log_message(self, format: str, *args: Any) -> None:
                return

        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        if misnamed:
            context.load_cert_chain(pki.misnamed_cert, pki.misnamed_key)
        else:
            context.load_cert_chain(pki.server_cert, pki.server_key)
        context.load_verify_locations(pki.ca)
        context.verify_mode = ssl.CERT_REQUIRED
        self.httpd = self._bind(Handler)
        self.httpd.socket = context.wrap_socket(self.httpd.socket, server_side=True)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @staticmethod
    def _bind(handler: type[BaseHTTPRequestHandler]) -> ThreadingHTTPServer:
        for port in PORTS:
            try:
                return ThreadingHTTPServer(("127.0.0.1", port), handler)
            except OSError:
                continue
        raise RuntimeError("no free port in the reserved range")

    @property
    def url(self) -> str:
        return f"https://127.0.0.1:{self.port}/v1/ingest"


@pytest.fixture
def server(pki: Pki) -> Iterator[IngestServer]:
    srv = IngestServer(pki)
    srv.thread.start()
    yield srv
    srv.httpd.shutdown()
    srv.httpd.server_close()


def transport(pki: Pki, url: str, **changes: Any) -> HttpsIngestTransport:
    options: dict[str, Any] = {
        "url": url,
        "cert_file": pki.client_cert,
        "key_file": pki.client_key,
        "ca_file": pki.ca,
        "timeout": 5.0,
    }
    options.update(changes)
    return HttpsIngestTransport(**options)


def test_default_url_is_the_audit_service() -> None:
    assert INGEST_URL == "https://papaia-audit:8443/v1/ingest"


@pytest.mark.parametrize(
    "url",
    [
        "http://papaia-audit:8443/v1/ingest",
        "papaia-audit:8443/v1/ingest",
        "https://user:pw@papaia-audit:8443/v1/ingest",
        "https://papaia-audit:8443/v1/ingest?x=1",
        "https:///v1/ingest",
    ],
)
def test_plaintext_and_odd_urls_are_refused(pki: Pki, url: str) -> None:
    with pytest.raises(ValueError):
        transport(pki, url)


def test_missing_client_certificate_is_refused(pki: Pki, tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        transport(pki, INGEST_URL, cert_file=tmp_path / "missing.crt")
    with pytest.raises(ValueError):
        transport(pki, INGEST_URL, timeout=0)


def test_writer_delivers_over_mtls(pki: Pki, server: IngestServer, tmp_path: Path) -> None:
    db = tmp_path / "module.db"
    writer = AuditWriter(sqlite_connect(db), transport(pki, server.url))
    writer.ensure_schema()
    with sqlite3.connect(db) as conn:
        writer.write(conn, event())
        writer.write(conn, event())
        conn.commit()
    result = writer.deliver_once()
    assert result.ok, result.error
    assert writer.status().depth == 0
    (request,) = server.requests
    assert request["path"] == "/v1/ingest"
    assert request["content_type"] == "application/x-ndjson"
    assert request["peer"]["commonName"] == "papaia-flow"
    assert [row["source_seq"] for row in request["rows"]] == [1, 2]


def test_server_outside_the_platform_pki_is_refused(
    pki: Pki, server: IngestServer, tmp_path: Path
) -> None:
    sender = transport(pki, server.url, ca_file=pki.other_ca)
    with pytest.raises(IngestError) as raised:
        sender.send(b"{}\n")
    assert raised.value.reason == "tls"
    assert server.requests == []


def test_server_certificate_for_another_name_is_refused(pki: Pki) -> None:
    srv = IngestServer(pki, misnamed=True)
    srv.thread.start()
    try:
        with pytest.raises(IngestError) as raised:
            transport(pki, srv.url).send(b"{}\n")
    finally:
        srv.httpd.shutdown()
        srv.httpd.server_close()
    assert raised.value.reason == "tls"
    assert srv.requests == []


def test_rejected_status_is_an_error(pki: Pki, server: IngestServer) -> None:
    server.status = 503
    with pytest.raises(IngestError) as raised:
        transport(pki, server.url).send(json.dumps({"source_seq": 1}).encode() + b"\n")
    assert raised.value.reason == "rejected"


@pytest.mark.parametrize(
    ("status", "body", "code", "detail"),
    [
        (
            422,
            b'{"error_code": "audit.invalid_submission"}',
            "audit.invalid_submission",
            "status 422 audit.invalid_submission",
        ),
        (
            422,
            b'{"error_code": "audit.unsupported_format"}',
            "audit.unsupported_format",
            "status 422 audit.unsupported_format",
        ),
        (422, b'{"error_code": "row 3: sub=4c0a9e1d is invalid"}', None, "status 422"),
        (422, b"<html>proxy error</html>", None, "status 422"),
        (
            503,
            b'{"error_code": "audit.unavailable"}',
            "audit.unavailable",
            "status 503 audit.unavailable",
        ),
        (403, b"", None, "status 403"),
    ],
)
def test_refusal_carries_status_and_reason_code(
    pki: Pki, server: IngestServer, *, status: int, body: bytes, code: str | None, detail: str
) -> None:
    server.status = status
    server.refusal = body
    with pytest.raises(IngestError) as raised:
        transport(pki, server.url).send(json.dumps({"source_seq": 1}).encode() + b"\n")
    error = raised.value
    assert (error.reason, error.status, error.code, error.detail) == (
        "rejected",
        status,
        code,
        detail,
    )
    assert "4c0a9e1d" not in str(error)


def test_failure_without_an_answer_has_no_status(pki: Pki) -> None:
    sender = transport(pki, "https://127.0.0.1:9/v1/ingest", timeout=1.0)
    with pytest.raises(IngestError) as raised:
        sender.send(b"{}\n")
    assert (raised.value.status, raised.value.code) == (None, None)


def test_unreachable_service_is_an_error(pki: Pki) -> None:
    sender = transport(pki, "https://127.0.0.1:9/v1/ingest", timeout=1.0)
    with pytest.raises(IngestError) as raised:
        sender.send(b"{}\n")
    assert raised.value.reason in {"unreachable", "tls"}


def test_threaded_transport_serves_the_async_writer(pki: Pki, server: IngestServer) -> None:
    sender = ThreadedIngestTransport(transport(pki, server.url))
    body = json.dumps({"source_seq": 1}).encode() + b"\n"
    reply = asyncio.run(sender.send(body))
    assert json.loads(reply) == {"acknowledged": [{"source_seq": 1, "seq": 100}]}
