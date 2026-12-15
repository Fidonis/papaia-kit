"""Event delivery (contract/events.md): envelope, signature and the receiver's check."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

import papaia_kit
from papaia_kit import events
from tests.conftest import REPO_ROOT

VECTORS: dict[str, Any] = json.loads(
    (REPO_ROOT / "testing" / "vectors" / "events.v1.json").read_text(encoding="utf-8")
)
SECRET = base64.b64encode(bytes(range(32))).decode()
PREVIOUS = base64.b64encode(bytes(range(32, 64))).decode()
BODY = b'{"specversion":"1.0","id":"e-1"}'


@pytest.mark.parametrize("case", VECTORS["sign"], ids=lambda case: case["name"])
def test_sign_gives_the_signature_of_the_vector(case: dict[str, Any]) -> None:
    body = case["body"].encode("utf-8")
    assert events.sign(case["secret"], case["id"], case["timestamp"], body) == case["signature"]


@pytest.mark.parametrize("case", VECTORS["verify"], ids=lambda case: case["name"])
def test_verify_gives_the_answer_of_the_vector(case: dict[str, Any]) -> None:
    body = case["body"].encode("utf-8")
    assert events.verify(case["secrets"], case["headers"], body, now=case["now"]) is case["valid"]


def test_the_vectors_ship_with_the_package_and_cover_both_sides() -> None:
    assert (Path(papaia_kit.vectors_dir()) / "events.v1.json").is_file()
    assert VECTORS["format"] == "papaia.event-vectors/1"
    names = [case["name"] for case in VECTORS["verify"]]
    assert len(names) == len(set(names))
    assert {True, False} == {case["valid"] for case in VECTORS["verify"]}


def test_headers_sign_the_time_of_the_attempt() -> None:
    sent = events.headers(SECRET, "e-1", BODY, timestamp=1765620000)
    assert sent == {
        "webhook-id": "e-1",
        "webhook-timestamp": "1765620000",
        "webhook-signature": events.sign(SECRET, "e-1", 1765620000, BODY),
        "content-type": "application/cloudevents+json",
    }
    assert events.verify([SECRET], sent, BODY, now=1765620000)
    # A retry keeps the id and signs anew: the receiver dedupes on the id.
    retry = events.headers(SECRET, "e-1", BODY, timestamp=1765620600)
    assert retry["webhook-id"] == sent["webhook-id"]
    assert events.verify([SECRET], retry, BODY, now=1765620600)
    assert not events.verify([SECRET], sent, BODY, now=1765620600)


def test_rotation_accepts_the_previous_secret_only_while_it_is_listed() -> None:
    sent = events.headers(PREVIOUS, "e-2", BODY, timestamp=100)
    assert events.verify([SECRET, PREVIOUS], sent, BODY, now=100)
    assert not events.verify([SECRET], sent, BODY, now=100)


def test_verify_takes_a_list_of_secrets_not_one() -> None:
    with pytest.raises(TypeError, match="list of secrets"):
        events.verify(SECRET, {}, BODY)


@pytest.mark.parametrize(
    "request_headers",
    [
        {},
        {"webhook-id": "e-1", "webhook-timestamp": "100", "webhook-signature": ""},
        {"webhook-id": "", "webhook-timestamp": "100", "webhook-signature": "v1,AAAA"},
        {"webhook-id": "e 1", "webhook-timestamp": "100", "webhook-signature": "v1,AAAA"},
        {"webhook-id": "e-1", "webhook-timestamp": "-100", "webhook-signature": "v1,AAAA"},
        {"webhook-id": "e-1", "webhook-timestamp": "١٠٠", "webhook-signature": "v1,AAAA"},
        {"webhook-id": "e-1", "webhook-timestamp": "100", "webhook-signature": "v1,ÄÖÜ"},
    ],
)
def test_malformed_headers_are_refused(request_headers: dict[str, str]) -> None:
    assert events.verify([SECRET], request_headers, BODY, now=100) is False


def test_a_body_that_is_not_bytes_is_refused() -> None:
    sent = events.headers(SECRET, "e-1", BODY, timestamp=100)
    assert events.verify([SECRET], sent, BODY.decode(), now=100) is False  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("secret", "message"),
    [
        ("not base64!", "not base64"),
        (base64.b64encode(b"short").decode(), "24 to 64 bytes"),
        (base64.b64encode(bytes(65)).decode(), "24 to 64 bytes"),
        (None, "base64 string"),
    ],
)
def test_sign_refuses_an_unusable_secret(secret: Any, message: str) -> None:
    with pytest.raises(events.EventSignatureError, match=message):
        events.sign(secret, "e-1", 100, BODY)


@pytest.mark.parametrize(
    ("msg_id", "timestamp", "body"),
    [
        ("", 100, BODY),
        ("e 1", 100, BODY),
        ("e-1", -1, BODY),
        ("e-1", 1.5, BODY),
        ("e-1", True, BODY),
        ("e-1", 100, "text"),
    ],
)
def test_sign_refuses_what_a_header_cannot_carry(msg_id: str, timestamp: Any, body: Any) -> None:
    with pytest.raises(events.EventSignatureError):
        events.sign(SECRET, msg_id, timestamp, body)


def test_cloud_event_is_structured_cloudevents() -> None:
    when = datetime(2026, 12, 13, 11, 0, tzinfo=timezone(timedelta(hours=1)))
    event = events.cloud_event(
        "paperless.documents", "document.added", 1, {"document_id": 4711},
        event_id="3f6c1d2e-8a4b-4c7d-9e10-2b5a6f7c8d90", occurred=when,
    )  # fmt: skip
    assert event == {
        "specversion": "1.0",
        "id": "3f6c1d2e-8a4b-4c7d-9e10-2b5a6f7c8d90",
        "source": "paperless.documents",
        "type": "paperless.documents/document.added@1",
        "time": "2026-12-13T10:00:00.000Z",
        "datacontenttype": "application/json",
        "data": {"document_id": 4711},
    }
    fresh = events.cloud_event("flow.links", "flow.run.finished", 2, {})
    assert fresh["id"] != events.cloud_event("flow.links", "flow.run.finished", 2, {})["id"]
    assert fresh["time"].endswith("Z") and datetime.fromisoformat(fresh["time"]).tzinfo == UTC


@pytest.mark.parametrize(
    ("entry", "name", "version"),
    [
        ("Paperless", "document.added", 1),
        ("paperless.documents", "Document", 1),
        ("paperless.documents", "document", 1),
        ("paperless.documents", "document." + "a" * 120, 1),
        ("a" * 129, "document.added", 1),
        ("paperless.documents", "document.added", 0),
        ("paperless.documents", "document.added", True),
        ("a/b", "document.added", 1),
    ],
)
def test_event_type_refuses_names_outside_exposes(entry: Any, name: Any, version: Any) -> None:
    with pytest.raises(ValueError):
        events.event_type(entry, name, version)


@pytest.mark.parametrize(
    "entry", ["crm_api", "1password.vault", "paperless.documents-v2", "a" * 128, "x"]
)
def test_event_type_takes_every_catalog_id_of_exposes(entry: str) -> None:
    # CatalogId of exposes.v1: ^[a-z0-9][a-z0-9._-]{0,127}$
    assert events.event_type(entry, "document.added", 1) == f"{entry}/document.added@1"


def test_cloud_event_needs_a_time_zone_and_a_header_safe_id() -> None:
    with pytest.raises(ValueError, match="time zone"):
        events.cloud_event("flow.links", "flow.run.finished", 1, {}, occurred=datetime(2026, 1, 1))
    with pytest.raises(ValueError, match="event_id"):
        events.cloud_event("flow.links", "flow.run.finished", 1, {}, event_id="a b")
