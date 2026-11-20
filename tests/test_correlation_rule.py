"""One correlation id rule for the whole kit: header helpers, error envelope and schemas agree."""

from __future__ import annotations

import json
import re
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from papaia_kit import correlation, errors
from papaia_kit.errors import (
    ErrorClass,
    ErrorEnvelope,
    build_envelope,
    display_text_for,
    normalize_correlation_id,
    parse_envelope,
)
from tests.conftest import REPO_ROOT

VECTORS: dict[str, Any] = json.loads(
    (REPO_ROOT / "testing" / "vectors" / "correlation-id.json").read_text(encoding="utf-8")
)
ACCEPTED = VECTORS["accepted"]
REPLACED = VECTORS["replaced"]
KEY_SHAPED = [v for v in REPLACED if v["name"].startswith(("key_", "token_"))]
UUID_V7 = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")


def _schema(name: str) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((REPO_ROOT / "schemas" / name).read_text(encoding="utf-8"))
    return loaded


def _value(vector: dict[str, Any]) -> str:
    value: str = vector["value"] * vector.get("repeat", 1)
    return value


def _ids(vectors: list[dict[str, Any]]) -> list[str]:
    return [v["name"] for v in vectors]


def _body(correlation_id: str) -> dict[str, Any]:
    body = build_envelope("PK-ACCESS-001", correlation_id=_value(ACCEPTED[0])).to_dict()
    body["correlation_id"] = correlation_id
    return body


def test_vectors_cover_key_shapes() -> None:
    names = {v["name"] for v in KEY_SHAPED}
    assert {"key_sk", "key_glpat", "key_akia", "key_after_hyphen", "token_shape"} <= names


# --- error envelope ---------------------------------------------------------


@pytest.mark.parametrize("vector", REPLACED, ids=_ids(REPLACED))
def test_build_envelope_replaces_every_replaced_vector(vector: dict[str, Any]) -> None:
    value = _value(vector)
    envelope = build_envelope("PK-ACCESS-001", correlation_id=value)
    assert UUID_V7.fullmatch(envelope.correlation_id)
    rendered = json.dumps(envelope.to_dict(), ensure_ascii=False)
    if value:
        assert value not in rendered


@pytest.mark.parametrize("vector", ACCEPTED, ids=_ids(ACCEPTED))
def test_build_envelope_keeps_every_accepted_vector(vector: dict[str, Any]) -> None:
    value = _value(vector)
    assert build_envelope("PK-ACCESS-001", correlation_id=value).correlation_id == value


@pytest.mark.parametrize("vector", REPLACED, ids=_ids(REPLACED))
def test_parse_envelope_rejects_every_replaced_vector(vector: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="correlation_id is malformed"):
        parse_envelope(_body(_value(vector)))


@pytest.mark.parametrize("vector", ACCEPTED, ids=_ids(ACCEPTED))
def test_parse_envelope_accepts_every_accepted_vector(vector: dict[str, Any]) -> None:
    value = _value(vector)
    assert parse_envelope(_body(value)).correlation_id == value


@pytest.mark.parametrize("vector", KEY_SHAPED, ids=_ids(KEY_SHAPED))
def test_display_text_for_never_shows_a_key_shaped_id(vector: dict[str, Any]) -> None:
    value = _value(vector)
    received = ErrorEnvelope(
        type=ErrorClass.FORBIDDEN_OR_NOT_FOUND.type_uri,
        title="t",
        status=404,
        code="PK-ACCESS-001",
        error_class=ErrorClass.FORBIDDEN_OR_NOT_FOUND,
        message="m",
        hint="h",
        correlation_id=value,
        retryable=False,
    )
    shown = display_text_for(received)
    assert value not in " ".join(shown.parts())


@pytest.mark.parametrize("vector", ACCEPTED + REPLACED, ids=_ids(ACCEPTED + REPLACED))
def test_envelope_and_correlation_module_agree(vector: dict[str, Any]) -> None:
    value = _value(vector)
    valid = correlation.is_valid_correlation_id(value)
    assert valid is (vector in ACCEPTED)
    assert (normalize_correlation_id(value) == value) is valid
    assert (correlation.accept_correlation_id(value) == value) is valid


def test_kit_has_one_correlation_rule_and_one_generator() -> None:
    assert errors.normalize_correlation_id is correlation.accept_correlation_id
    envelope_module = vars(errors)["_envelope"]
    assert not hasattr(envelope_module, "_uuid7")
    assert not hasattr(envelope_module, "_CORRELATION_ID")


# --- schemas ----------------------------------------------------------------


def test_error_schema_uses_the_audit_correlation_rule() -> None:
    audit = _schema("audit.v1.schema.json")["$defs"]
    error = _schema("error.v1.schema.json")["$defs"]
    assert error["token_free"] == audit["token_free"]
    assert error["correlation_id"]["allOf"] == audit["correlation_id"]["allOf"]
    prop = _schema("error.v1.schema.json")["properties"]["correlation_id"]
    assert prop["$ref"] == "#/$defs/correlation_id"


@pytest.mark.parametrize("vector", ACCEPTED + REPLACED, ids=_ids(ACCEPTED + REPLACED))
def test_error_schema_agrees_with_the_correlation_module(vector: dict[str, Any]) -> None:
    validator = Draft202012Validator(
        _schema("error.v1.schema.json"), format_checker=FormatChecker()
    )
    value = _value(vector)
    assert validator.is_valid(_body(value)) is correlation.is_valid_correlation_id(value)


def test_error_schema_version_is_in_the_changelog() -> None:
    version = _schema("error.v1.schema.json")["x-papaia-schema-version"]
    changelog = (REPO_ROOT / "schemas" / "CHANGELOG.md").read_text(encoding="utf-8")
    assert re.search(rf"^## error\.v1 {re.escape(version)} ", changelog, re.MULTILINE)
