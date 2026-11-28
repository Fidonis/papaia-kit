"""Generation, propagation and validation of the correlation id."""

from __future__ import annotations

import json
import re
import time
import uuid
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from papaia_kit.correlation import (
    CORRELATION_HEADER,
    MAX_CORRELATION_ID_LENGTH,
    MCP_META_KEY,
    accept_correlation_id,
    correlation_headers,
    correlation_id_from_headers,
    correlation_id_from_mcp_meta,
    is_valid_correlation_id,
    mcp_meta,
    new_correlation_id,
)
from tests.conftest import REPO_ROOT

VECTORS: dict[str, Any] = json.loads(
    (REPO_ROOT / "testing" / "vectors" / "correlation-id.json").read_text(encoding="utf-8")
)
ACCEPTED = VECTORS["accepted"]
REPLACED = VECTORS["replaced"]
UUID_V7 = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")


def _value(vector: dict[str, Any]) -> str:
    value: str = vector["value"] * vector.get("repeat", 1)
    return value


def _ids(vectors: list[dict[str, Any]]) -> list[str]:
    return [v["name"] for v in vectors]


def test_constants_match_the_contract() -> None:
    assert CORRELATION_HEADER == VECTORS["header"] == "X-Papaia-Correlation-Id"
    assert MAX_CORRELATION_ID_LENGTH == 64
    assert MCP_META_KEY == "correlation_id"


def _schema_rule() -> Draft202012Validator:
    """The correlation id rule of papaia.audit/1, taken from the schema file alone."""
    schema = json.loads((REPO_ROOT / "schemas" / "audit.v1.schema.json").read_text("utf-8"))
    registry: Registry[Any] = Registry().with_resource(
        schema["$id"], Resource.from_contents(schema)
    )
    return Draft202012Validator(
        {"$ref": schema["$id"] + "#/$defs/correlation_id"}, registry=registry
    )


def test_schema_definition_matches_the_rule() -> None:
    """The header rule and the audit schema agree on every vector, token shapes included."""
    schema = json.loads((REPO_ROOT / "schemas" / "audit.v1.schema.json").read_text("utf-8"))
    lengths = [part.get("maxLength") for part in schema["$defs"]["correlation_id"]["allOf"]]
    assert MAX_CORRELATION_ID_LENGTH in lengths
    rule = _schema_rule()
    for vector in ACCEPTED:
        assert rule.is_valid(_value(vector)), vector["name"]
    for vector in REPLACED:
        assert not rule.is_valid(_value(vector)), vector["name"]


@pytest.mark.parametrize(
    "value",
    ["c0a8-sk", "task-0123456789abcdefghij0123", "disk-0123456789abcdefghij0123", "AKIA-short"],
)
def test_prefix_inside_a_word_or_too_short_is_kept(value: str) -> None:
    assert _schema_rule().is_valid(value)
    assert accept_correlation_id(value) == value


@pytest.mark.parametrize("vector", ACCEPTED, ids=_ids(ACCEPTED))
def test_accepted_value_is_kept(vector: dict[str, Any]) -> None:
    value = _value(vector)
    assert is_valid_correlation_id(value)
    assert accept_correlation_id(value) == value


@pytest.mark.parametrize("vector", REPLACED, ids=_ids(REPLACED))
def test_replaced_value_gets_a_new_id(vector: dict[str, Any]) -> None:
    value = _value(vector)
    assert not is_valid_correlation_id(value)
    replacement = accept_correlation_id(value)
    assert UUID_V7.fullmatch(replacement)
    # replaced, never shortened or repaired
    assert not value.startswith(replacement)
    assert replacement not in value


@pytest.mark.parametrize(
    "value", [None, 7, b"c0a8", ["c0a8"]], ids=["none", "int", "bytes", "list"]
)
def test_non_string_is_replaced(value: object) -> None:
    assert not is_valid_correlation_id(value)
    assert UUID_V7.fullmatch(accept_correlation_id(value))


def test_new_id_is_uuid_v7_with_current_time() -> None:
    before = int(time.time() * 1000)
    value = new_correlation_id()
    after = int(time.time() * 1000)
    parsed = uuid.UUID(value)
    assert parsed.version == 7
    assert parsed.variant == uuid.RFC_4122
    assert before <= parsed.int >> 80 <= after
    assert is_valid_correlation_id(value)
    assert len(value) == 36


def test_new_ids_are_unique() -> None:
    values = {new_correlation_id() for _ in range(2000)}
    assert len(values) == 2000


def test_header_lookup_is_case_insensitive() -> None:
    assert correlation_id_from_headers({"x-papaia-correlation-id": "c0a8-1"}) == "c0a8-1"
    assert correlation_id_from_headers([("X-PAPAIA-CORRELATION-ID", "c0a8-2")]) == "c0a8-2"


def test_missing_header_gets_a_new_id() -> None:
    assert UUID_V7.fullmatch(correlation_id_from_headers({"traceparent": "00-ab-cd-01"}))


def test_repeated_header_is_replaced() -> None:
    headers = [(CORRELATION_HEADER, "c0a8-1"), (CORRELATION_HEADER.lower(), "c0a8-2")]
    value = correlation_id_from_headers(headers)
    assert UUID_V7.fullmatch(value)


def test_repeated_identical_header_is_kept() -> None:
    headers = [(CORRELATION_HEADER, "c0a8-1"), (CORRELATION_HEADER.lower(), "c0a8-1")]
    assert correlation_id_from_headers(headers) == "c0a8-1"


def test_traceparent_never_becomes_the_correlation_id() -> None:
    trace = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    value = correlation_id_from_headers({"traceparent": trace})
    assert value not in trace


def test_outgoing_headers_and_mcp_meta_carry_the_id() -> None:
    value = new_correlation_id()
    assert correlation_headers(value) == {CORRELATION_HEADER: value}
    assert mcp_meta(value) == {MCP_META_KEY: value}
    assert correlation_id_from_mcp_meta({MCP_META_KEY: value, "progressToken": 1}) == value


@pytest.mark.parametrize("meta", [None, {}, {MCP_META_KEY: "a b"}, {MCP_META_KEY: 5}])
def test_invalid_mcp_meta_gets_a_new_id(meta: dict[str, object] | None) -> None:
    assert UUID_V7.fullmatch(correlation_id_from_mcp_meta(meta))


@pytest.mark.parametrize(
    "meta",
    [[MCP_META_KEY, "c0a8-1"], "correlation_id", 5, b"c0a8", [("correlation_id", "c0a8-1")]],
    ids=["list", "string", "int", "bytes", "pairs"],
)
def test_mcp_meta_that_is_not_an_object_gets_a_new_id(meta: object) -> None:
    """``_meta`` comes from the wire; a malformed request must not raise."""
    assert UUID_V7.fullmatch(correlation_id_from_mcp_meta(meta))


@pytest.mark.parametrize(
    "value", ["", "a b", "a" * 65, "c0a8\r\nX-Other: 1", "AKIA0000000000000000"]
)
def test_propagating_an_invalid_id_is_refused(value: str) -> None:
    """Propagation only forwards an id that went through acceptance."""
    with pytest.raises(ValueError, match="correlation id") as exc:
        correlation_headers(value)
    assert value not in str(exc.value) or value == ""
    with pytest.raises(ValueError, match="correlation id"):
        mcp_meta(value)


@pytest.mark.parametrize("vector", REPLACED, ids=_ids(REPLACED))
def test_replaced_value_never_reaches_headers_or_meta(vector: dict[str, Any]) -> None:
    """Incoming header and _meta both replace the value; the new id is what propagates."""
    value = _value(vector)
    from_header = correlation_id_from_headers({CORRELATION_HEADER: value})
    from_meta = correlation_id_from_mcp_meta({MCP_META_KEY: value})
    for accepted in (from_header, from_meta):
        assert UUID_V7.fullmatch(accepted)
        if value:
            assert value not in json.dumps(correlation_headers(accepted))
            assert value not in json.dumps(mcp_meta(accepted))
