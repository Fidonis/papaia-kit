"""Recording format of provider suites and its pinned digest."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from papaia_kit.conformance import (
    RECORDING_FORMAT,
    RecordingError,
    check_recording_file,
    dump_recording,
    load_recording,
    recording_digest,
)
from tests.schema_helpers import validator

Json = dict[str, Any]
DIGEST = "sha256:" + "ab" * 32


def recording() -> Json:
    return {
        "format": RECORDING_FORMAT,
        "kit_version": "0.1.0",
        "suite": "server",
        "schema_version": "1.0.0",
        "provider": {
            "catalog_id": "probe.notes",
            "image": "registry.example.org/probe-mcp:0.1.0",
            "image_digest": DIGEST,
        },
        "recorded_at": "2026-11-20T09:00:00Z",
        "exchanges": [
            {
                "name": "read_note as owner",
                "request": {
                    "transport": "mcp",
                    "method": "tools/call",
                    "headers": {"x-papaia-correlation-id": "c-1"},
                    "body": {"name": "read_note", "arguments": {"note_id": "n-1"}},
                },
                "response": {"status": 200, "body": {"content": [{"type": "text"}]}},
            },
            {
                "name": "rest without token",
                "request": {"transport": "http", "method": "GET", "path": "/api/v1/notes"},
                "response": {"status": 401, "headers": {"content-type": "application/json"}},
            },
        ],
    }


def test_schema_is_valid_2020_12() -> None:
    check = validator("recording.v1.schema.json")
    assert check.is_valid(recording())
    Draft202012Validator.check_schema(check.schema)


def test_round_trip_keeps_the_digest(tmp_path: Path) -> None:
    data = dump_recording(recording())
    document = load_recording(data)
    assert document == recording()
    assert recording_digest(document) == recording_digest(recording())
    path = tmp_path / "probe.recording.json"
    path.write_bytes(data)
    assert check_recording_file(path, pin=recording_digest(document)) == []


def test_digest_ignores_formatting_but_not_content() -> None:
    pretty = json.dumps(recording(), indent=4).encode()
    assert recording_digest(load_recording(pretty)) == recording_digest(recording())
    changed = recording()
    changed["exchanges"][1]["response"]["status"] = 403
    assert recording_digest(changed) != recording_digest(recording())


def test_altered_copy_fails_against_the_pin(tmp_path: Path) -> None:
    pin = recording_digest(recording())
    altered = recording()
    altered["exchanges"][0]["response"]["body"] = {"content": []}
    path = tmp_path / "probe.recording.json"
    path.write_bytes(dump_recording(altered))
    (message,) = check_recording_file(path, pin=pin)
    assert message == f"recording: digest {recording_digest(altered)} does not match the pin {pin}"


@pytest.mark.parametrize(
    ("mutate", "reason"),
    [
        (lambda r: r["exchanges"][0]["request"]["headers"].update(Authorization="x"), "headers"),
        (lambda r: r["exchanges"][1]["response"]["headers"].update({"set-cookie": "x"}), "headers"),
        (lambda r: r.update(extra=1), "extra"),
        (lambda r: r["provider"].update(image_digest="sha256:abc"), "image_digest"),
        (lambda r: r.update(exchanges=[]), "exchanges"),
        (lambda r: r.update(format="papaia.conformance-recording/2"), "format"),
    ],
)
def test_invalid_recording_is_rejected(mutate: Any, reason: str) -> None:
    document = copy.deepcopy(recording())
    mutate(document)
    with pytest.raises(RecordingError) as raised:
        load_recording(json.dumps(document).encode())
    assert any(reason in problem for problem in raised.value.problems), raised.value.problems


def test_token_shaped_value_is_rejected_anywhere() -> None:
    document = recording()
    token = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ4In0.c2lnbmF0dXJl"
    document["exchanges"][0]["response"]["body"] = {"data": [{"value": token}]}
    with pytest.raises(RecordingError) as raised:
        dump_recording(document)
    assert raised.value.problems == [
        "exchanges/0/response/body/data/0/value: looks like a token; recordings never carry tokens"
    ]
    assert token not in str(raised.value)


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (b"\xff", "not UTF-8"),
        (b"{", "not JSON"),
        (b'{"a": 1, "a": 2}', "duplicate member name"),
        (b"[]", "fails type"),
    ],
)
def test_unreadable_recording_is_rejected(data: bytes, reason: str) -> None:
    with pytest.raises(RecordingError) as raised:
        load_recording(data)
    assert any(reason in p for p in raised.value.problems), raised.value.problems


def test_pin_must_be_a_sha256_digest(tmp_path: Path) -> None:
    path = tmp_path / "r.json"
    path.write_bytes(dump_recording(recording()))
    with pytest.raises(ValueError, match="pin"):
        check_recording_file(path, pin="md5:abc")


def test_missing_file_is_reported(tmp_path: Path) -> None:
    (message,) = check_recording_file(tmp_path / "absent.json")
    assert message.startswith("recording: cannot read")
