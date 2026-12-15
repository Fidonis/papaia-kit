"""The papaia.audit/1 schema, its test vectors and the Python validator."""

from __future__ import annotations

import base64
import copy
import json
import re
import secrets
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

import papaia_kit
from papaia_kit import data_classes
from papaia_kit.audit import (
    AUDIT_FORMAT,
    AUDIT_SCHEMA_ID,
    MAX_EVENT_BYTES,
    MAX_STRING_LENGTH,
    AuditEventError,
    audit_schema,
    event_names,
    validate_event,
)
from papaia_kit.catalog import SELF_APPROVAL_FLAG
from papaia_kit.erasure import Kind
from tests.conftest import REPO_ROOT

SCHEMA_FILE = REPO_ROOT / "schemas" / "audit.v1.schema.json"
VECTORS_FILE = REPO_ROOT / "testing" / "vectors" / "audit.v1.json"

Row = dict[str, Any]


def _load_vectors() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(VECTORS_FILE.read_text(encoding="utf-8"))
    return data


VECTORS = _load_vectors()
VALID: dict[str, Row] = {v["name"]: v for v in VECTORS["valid"]}
# Invalid vectors the schema language rejects on its own, and those that only the
# additional checks of contract/audit.md ("Checks beyond the schema") reject.
SCHEMA_INVALID = [v for v in VECTORS["invalid"] if v.get("checked_by", "schema") == "schema"]
BEYOND_SCHEMA = [v for v in VECTORS["invalid"] if v.get("checked_by") == "validator"]


def _resolve(vector: Row) -> Row:
    """Full row of a vector: either its own row or its base row with the changes applied."""
    row: Row = copy.deepcopy(vector["row"] if "row" in vector else VALID[vector["base"]]["row"])
    row.update(copy.deepcopy(vector.get("set", {})))
    for name in vector.get("unset", []):
        row.pop(name)
    return row


def _raw_validator(stage: str) -> Draft202012Validator:
    """Validator built from the schema file alone, independent of the Python package."""
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    registry: Registry[Any] = Registry().with_resource(
        schema["$id"], Resource.from_contents(schema)
    )
    target = schema["$id"] if stage == "stored" else schema["$id"] + "#/$defs/submission"
    return Draft202012Validator(
        {"$ref": target}, registry=registry, format_checker=FormatChecker(("ipv4", "ipv6"))
    )


def _jwt() -> str:
    """A token of the usual three-part shape, built at run time so no literal sits in the tree."""

    def part(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    header = part(json.dumps({"alg": "RS256", "typ": "JWT", "kid": "k1"}).encode())
    claims = part(json.dumps({"sub": "4c0a", "azp": "flow-engine", "exp": 1}).encode())
    return f"{header}.{claims}.{part(secrets.token_bytes(64))}"


# ---------------------------------------------------------------- schema file


def test_schema_file_is_valid_json_schema_2020_12() -> None:
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"].endswith("/audit.v1.schema.json")
    assert schema["$id"] == AUDIT_SCHEMA_ID
    assert (
        schema["$defs"]["body"]["properties"]["format"]["const"]
        == AUDIT_FORMAT
        == ("papaia.audit/1")
    )


def test_schema_is_discoverable_through_the_package() -> None:
    assert (papaia_kit.schemas_dir() / "audit.v1.schema.json").is_file()
    assert audit_schema() == json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))


def test_schema_rejects_unknown_fields_at_every_level() -> None:
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    assert schema["unevaluatedProperties"] is False
    assert schema["$defs"]["submission"]["unevaluatedProperties"] is False
    for name in ("context", "object_ref", "detail"):
        assert schema["$defs"][name]["additionalProperties"] is False, name


TOKEN_TIME_FIELDS = ("token_iat", "token_auth_time", "token_remaining_s")


def test_token_time_fields_are_an_optional_minor_revision() -> None:
    # E-51: optional fields only, so every row written before stays valid.
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    major, minor, _ = map(int, schema["x-papaia-schema-version"].split("."))
    assert (major, minor) >= (1, 1)
    body = schema["$defs"]["body"]
    for name in TOKEN_TIME_FIELDS:
        assert name in body["properties"], name
        assert name not in body["required"], name
    for rule in body["allOf"]:
        assert not set(TOKEN_TIME_FIELDS) & set(rule.get("then", {}).get("required", []))


@pytest.mark.parametrize("name", TOKEN_TIME_FIELDS)
def test_token_time_alone_is_accepted_at_the_server(name: str) -> None:
    row = _resolve(VALID["operation_at_server_with_token_times"])
    for other in TOKEN_TIME_FIELDS:
        if other != name:
            del row[other]
    validate_event(row)
    row[name] = None
    validate_event(row)


@pytest.mark.parametrize("name", TOKEN_TIME_FIELDS)
def test_token_time_is_refused_outside_a_server_operation(name: str) -> None:
    caller = _resolve(VALID["operation_write_by_caller"])
    caller[name] = 0
    with pytest.raises(AuditEventError) as raised:
        validate_event(caller)
    assert any(p.startswith("$.role") for p in raised.value.problems), raised.value.problems
    caller[name] = None  # null says "not known" and is allowed in every row
    validate_event(caller)
    other = _resolve(VALID["audit_export_counted"])
    other[name] = 0
    with pytest.raises(AuditEventError):
        validate_event(other)


def test_token_time_problems_never_repeat_the_value() -> None:
    row = _resolve(VALID["operation_at_server_with_token_times"])
    row["token_iat"] = "eyJhbGciOiJub25lIn0.e30."
    with pytest.raises(AuditEventError) as raised:
        validate_event(row)
    assert "eyJ" not in str(raised.value)
    assert any(p.startswith("$.token_iat") for p in raised.value.problems)


def _patterns(node: object) -> Iterator[str]:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "pattern" and isinstance(value, str):
                yield value
            else:
                yield from _patterns(value)
    elif isinstance(node, list):
        for item in node:
            yield from _patterns(item)


def test_anchored_patterns_reject_a_trailing_newline_in_every_engine() -> None:
    """ECMA-262 ``$`` ends the string; Python's also matches before a final newline."""
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    anchored = [p for p in _patterns(schema) if p.startswith("^")]
    assert anchored
    for pattern in anchored:
        assert pattern.endswith("$(?!\\n)"), pattern


ERASURE_DETAIL_FIELDS = (
    "seq",
    "kind",
    "delivered",
    "renumbered",
    "renumbered_from",
    "trigger",
    "by_kind",
    "replayed_from",
    "journal_end",
    "journal_behind",
)


def test_erasure_journal_rows_are_an_optional_minor_revision() -> None:
    # Optional detail fields and new event names only: every row valid under
    # 1.1.0 stays valid (E-51). The fields came with 1.2.0.
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    version = tuple(int(part) for part in schema["x-papaia-schema-version"].split("."))
    assert version >= (1, 2, 0)
    detail = schema["$defs"]["detail"]
    assert detail["additionalProperties"] is False
    assert "required" not in detail
    for name in ERASURE_DETAIL_FIELDS:
        assert name in detail["properties"], name
    for name in (
        "erasure_replayed",
        "erasure_journaled",
        "erasure_journal_flushed",
        "erasure_renumbering_acknowledged",
    ):
        assert name in event_names(), name


def test_journal_kinds_match_the_journal_entry_schema() -> None:
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    entry = json.loads(
        (REPO_ROOT / "schemas" / "erasure-journal-entry.v1.schema.json").read_text(encoding="utf-8")
    )
    kinds = schema["$defs"]["journal_kind"]["enum"]
    assert kinds == entry["properties"]["kind"]["enum"]
    assert kinds == [kind.value for kind in Kind]


def test_event_names_cover_the_specified_events() -> None:
    names = event_names()
    assert "operation" in names
    for name in (
        "delegation_granted",
        "delegation_lifetime_changed",
        "four_eyes_changed",
        "exchange_rejected",
        "audit_read",
        "login_failed",
        "breakglass_login",
        "audit_person_query_confirmed",
        "legal_hold_lifted",
        "source_unlocked",
        "free_sql_blocked",
        "person_request_rejected",
    ):
        assert name in names, name


# ---------------------------------------------------------------- vectors


def test_vector_file_is_well_formed() -> None:
    assert VECTORS["schema"] == "audit.v1.schema.json"
    names = [v["name"] for v in VECTORS["valid"] + VECTORS["invalid"]]
    assert len(names) == len(set(names))
    for vector in VECTORS["valid"] + VECTORS["invalid"]:
        assert vector["stage"] in ("submission", "stored"), vector["name"]
    for vector in VECTORS["invalid"]:
        assert vector["reason"], vector["name"]
        assert ("row" in vector) != ("base" in vector), vector["name"]
        assert vector.get("checked_by", "schema") in ("schema", "validator"), vector["name"]
    reasons = {v["reason"] for v in VECTORS["invalid"]}
    assert {"token value", "token field", "content field"} <= reasons
    assert BEYOND_SCHEMA


def _ids(vectors: list[Row]) -> list[str]:
    return [v["name"] for v in vectors]


@pytest.mark.parametrize("vector", VECTORS["valid"], ids=_ids(VECTORS["valid"]))
def test_valid_vector_passes_schema(vector: Row) -> None:
    errors = list(_raw_validator(vector["stage"]).iter_errors(_resolve(vector)))
    assert errors == []


@pytest.mark.parametrize("vector", VECTORS["valid"], ids=_ids(VECTORS["valid"]))
def test_valid_vector_passes_validator(vector: Row) -> None:
    validate_event(_resolve(vector), stage=vector["stage"])


@pytest.mark.parametrize("vector", SCHEMA_INVALID, ids=_ids(SCHEMA_INVALID))
def test_invalid_vector_fails_schema(vector: Row) -> None:
    assert not _raw_validator(vector["stage"]).is_valid(_resolve(vector))


@pytest.mark.parametrize("vector", BEYOND_SCHEMA, ids=_ids(BEYOND_SCHEMA))
def test_beyond_schema_vector_is_marked_correctly(vector: Row) -> None:
    """'checked_by: validator' is reserved for rules the schema language cannot express."""
    assert _raw_validator(vector["stage"]).is_valid(_resolve(vector))


@pytest.mark.parametrize("vector", VECTORS["invalid"], ids=_ids(VECTORS["invalid"]))
def test_invalid_vector_fails_validator(vector: Row) -> None:
    with pytest.raises(AuditEventError):
        validate_event(_resolve(vector), stage=vector["stage"])


def test_stored_row_requires_the_hash() -> None:
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    assert "hash" in schema["required"]


def test_submission_rows_are_also_rejected_as_stored_rows() -> None:
    """A stored row carries what papaia-audit assigns; a bare submission is incomplete."""
    with pytest.raises(AuditEventError):
        validate_event(_resolve(VALID["operation_write_by_caller"]), stage="stored")


# ---------------------------------------------------------------- token values


def _token_slots() -> Iterator[tuple[str, Row]]:
    """Every string slot of a valid row, each filled with a full-size token value."""
    token = _jwt()
    base = _resolve(VALID["chain_with_origin_from_policy"])
    for name in (
        "sub",
        "azp",
        "aud",
        "origin_azp",
        "origin_asserted_by",
        "writer",
        "catalog_id",
        "operation",
        "error_code",
        "correlation_id",
        "client_ip",
    ):
        row = copy.deepcopy(base)
        row[name] = token
        yield name, row
    row = copy.deepcopy(base)
    row["object_ref"] = {"type": "document", "id": token}
    yield "object_ref.id", row
    row = copy.deepcopy(base)
    row["context"] = {"run": token}
    yield "context.run", row
    row = copy.deepcopy(base)
    row["detail"] = {"objects": [token]}
    yield "detail.objects", row
    service = _resolve(VALID["service_account_run"])
    service["service_account"] = token
    yield "service_account", service


@pytest.mark.parametrize(("slot", "row"), list(_token_slots()), ids=[s for s, _ in _token_slots()])
def test_full_size_token_is_rejected_in_every_slot(slot: str, row: Row) -> None:
    assert not _raw_validator("submission").is_valid(row), slot
    with pytest.raises(AuditEventError):
        validate_event(row)


def _key_values() -> Iterator[tuple[str, str]]:
    """Opaque keys with a well-known prefix, built at run time so no literal sits in the tree."""
    body = secrets.token_hex(20)
    yield "sk", "sk-" + body
    yield "sk-proj", "sk-proj-" + body
    yield "sk-ant", "sk-" + "ant-api03-" + body
    yield "ghp", "ghp_" + body
    yield "gho", "gho_" + body
    yield "github_pat", "github_pat_" + body
    yield "glpat", "glpat-" + body
    yield "xoxb", "xoxb-" + body
    yield "xoxp", "xoxp-" + body
    yield "akia", "AKIA" + secrets.token_hex(8).upper()


@pytest.mark.parametrize(("kind", "value"), list(_key_values()), ids=[k for k, _ in _key_values()])
def test_opaque_key_with_known_prefix_is_rejected(kind: str, value: str) -> None:
    for slot in ("error_code", "object_ref.id"):
        row = _resolve(VALID["denied_write_at_server"])
        if slot == "object_ref.id":
            row["object_ref"] = {"type": "document", "id": value}
        else:
            row[slot] = value
        assert not _raw_validator("submission").is_valid(row), (kind, slot)
        with pytest.raises(AuditEventError):
            validate_event(row)


def _server_field_keys() -> Iterator[tuple[str, str, str]]:
    """Prefixed keys that fit the character set of correlation_id, writer, catalog_id or operation.

    Each entry also names a control value of the same shape with a harmless
    prefix, so a rejection can only come from the token rule.
    """
    body = secrets.token_hex(12)
    upper = secrets.token_hex(8).upper()
    for slot in ("correlation_id", "writer", "catalog_id"):
        yield slot, "sk-" + body, "sx-" + body
        yield slot, "glpat-" + body, "glpxt-" + body
        yield slot, "xoxb-" + body, "xoxz-" + body
    yield "correlation_id", "AKIA" + upper, "AKIB" + upper
    yield "correlation_id", "req-AKIA" + upper, "req-AKIB" + upper
    yield "operation", "ghp_" + body, "ghx_" + body
    yield "operation", "gho_" + body, "ghx_" + body
    yield "operation", "github_pat_" + body, "github_pot_" + body
    yield "catalog_id", "flow.github_pat_" + body, "flow.github_pot_" + body


_SERVER_FIELD_KEYS = list(_server_field_keys())


@pytest.mark.parametrize(
    ("slot", "value", "control"),
    _SERVER_FIELD_KEYS,
    ids=[f"{slot}-{index}" for index, (slot, _, _) in enumerate(_SERVER_FIELD_KEYS)],
)
def test_opaque_key_is_rejected_in_every_identifier_field(
    slot: str, value: str, control: str
) -> None:
    row = _resolve(VALID["operation_write_by_caller"])
    row[slot] = control
    assert _raw_validator("submission").is_valid(row), slot
    validate_event(row)
    row[slot] = value
    assert not _raw_validator("submission").is_valid(row), slot
    with pytest.raises(AuditEventError) as exc:
        validate_event(row)
    assert exc.value.problems == (f"$.{slot}: value shaped like a token",)
    assert value not in str(exc.value)


# Strings whose pattern only admits digits, hex or addresses; no key shape fits.
_FIXED_SHAPE_STRINGS = {
    "$defs/body/properties/time",
    "$defs/sha256",
    "$defs/ip_address/anyOf/0",
    "$defs/ip_address/anyOf/1",
}


def _unguarded_strings(node: object, path: str, guarded: bool) -> Iterator[str]:
    """Paths of string schemas with a pattern that are not combined with the token rule."""
    if isinstance(node, list):
        for index, item in enumerate(node):
            yield from _unguarded_strings(item, f"{path}/{index}", guarded)
        return
    if not isinstance(node, dict):
        return
    if node.get("type") == "string" and "pattern" in node and not guarded:
        yield path
    all_of = node.get("allOf", [])
    with_rule = {"$ref": "#/$defs/token_free"} in all_of
    for key, child in node.items():
        if key in ("token_free", "not"):
            continue
        yield from _unguarded_strings(
            child, f"{path}/{key}".lstrip("/"), guarded or (key == "allOf" and with_rule)
        )


def test_every_identifier_string_is_token_free() -> None:
    """contract/audit.md: the token rule applies to every identifier field, server-set ones too."""
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    assert set(_unguarded_strings(schema, "", False)) == _FIXED_SHAPE_STRINGS


@pytest.mark.parametrize(
    "value",
    ["task-0123456789abcdefghij0123", "disk-0123456789abcdefghij0123", "risk_ghp_report"],
)
def test_identifiers_that_only_contain_a_prefix_inside_a_word_pass(value: str) -> None:
    row = _resolve(VALID["denied_write_at_server"])
    row["object_ref"] = {"type": "document", "id": value.replace("_", "-")}
    validate_event(row)
    row = _resolve(VALID["denied_write_at_server"])
    row["error_code"] = value
    validate_event(row)


# ---------------------------------------------------------------- resource limits

_FLOOD = "eyJ" * 100_000


@pytest.mark.parametrize("slot", ["sub", "object_ref.id"])
def test_oversized_token_like_value_is_rejected_quickly(slot: str) -> None:
    row = _resolve(VALID["operation_write_by_caller"])
    if slot == "sub":
        row["sub"] = _FLOOD
    else:
        row["object_ref"] = {"type": "document", "id": _FLOOD}
    started = time.perf_counter()
    with pytest.raises(AuditEventError) as exc:
        validate_event(row)
    assert time.perf_counter() - started < 1.0
    assert exc.value.problems == (f"$.{slot}: too long",)


def test_token_pattern_runs_in_linear_time_for_other_consumers() -> None:
    """Consumers without the length guard still get a bounded token pattern."""
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    pattern = re.compile(schema["$defs"]["token_free"]["not"]["pattern"])
    started = time.perf_counter()
    assert pattern.search(_FLOOD) is None
    assert time.perf_counter() - started < 1.0


def test_string_limit_is_the_longest_string_the_schema_allows() -> None:
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))

    def lengths(node: object) -> Iterator[int]:
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "maxLength" and isinstance(value, int):
                    yield value
                else:
                    yield from lengths(value)
        elif isinstance(node, list):
            for item in node:
                yield from lengths(item)

    assert max(lengths(schema)) == MAX_STRING_LENGTH == 256


def test_largest_valid_event_fits_the_size_limit() -> None:
    row = _resolve(VALID["sql_call_with_detail"])
    row["detail"]["objects"] = [f"o{i:02d}" + "x" * 253 for i in range(32)]
    row["object_ref"] = {"type": "document", "id": "d" * 256}
    validate_event(row)
    assert len(json.dumps(row).encode()) < MAX_EVENT_BYTES


def test_oversized_event_is_rejected() -> None:
    row = _resolve(VALID["operation_write_by_caller"])
    for index in range(200):
        row[f"extra_{index:03d}"] = "x" * 200
    with pytest.raises(AuditEventError) as exc:
        validate_event(row)
    assert exc.value.problems == ("$: event too large",)


def _compact_size(row: Row) -> int:
    return len(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _row_of_size(size: int) -> Row:
    """A row whose compact UTF-8 JSON form has exactly ``size`` bytes."""
    row = _resolve(VALID["sql_call_with_detail"])
    objects: list[str] = []
    row["detail"]["objects"] = objects
    row["error_code"] = ""
    while _compact_size(row) < size - 200:
        objects.append(f"o{len(objects):03d}" + "ä" * 120)
    row["error_code"] = "e" * (size - _compact_size(row))
    assert _compact_size(row) == size
    return row


def test_size_limit_is_measured_on_compact_utf8_json() -> None:
    """contract/audit.md: the limit applies to the UTF-8 bytes of compact JSON."""
    row = _row_of_size(MAX_EVENT_BYTES)
    # The same row is far larger with escaped non-ASCII and spaced separators.
    assert len(json.dumps(row).encode("utf-8")) > MAX_EVENT_BYTES
    with pytest.raises(AuditEventError) as exc:
        validate_event(row)
    assert "$: event too large" not in exc.value.problems
    with pytest.raises(AuditEventError) as exc:
        validate_event(_row_of_size(MAX_EVENT_BYTES + 1))
    assert exc.value.problems == ("$: event too large",)


@pytest.mark.parametrize(
    "change",
    [
        {"detail": {True: 1}},
        {"detail": {7: 1}},
        {"context": {None: "run-1"}},
        {"object_ref": {("type",): "document", "id": "d1"}},
    ],
    ids=["bool-key", "int-key", "none-key", "tuple-key"],
)
def test_nested_non_string_key_is_not_plain_json(change: Row) -> None:
    row = _resolve(VALID["operation_write_by_caller"])
    row.update(change)
    with pytest.raises(AuditEventError) as exc:
        validate_event(row)
    assert exc.value.problems == ("$: not plain JSON",)


def test_lifetime_change_event_is_a_minor_revision() -> None:
    # E-22: a change of the delegation lifetime is its own audit event; a new
    # event name adds to the vocabulary, so every row written before stays valid.
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    version = tuple(int(part) for part in schema["x-papaia-schema-version"].split("."))
    assert version >= (1, 3, 0)
    assert "delegation_lifetime_changed" in schema["$defs"]["event"]["enum"]


LIFETIME_DETAIL_FIELDS = ("idle_days_old", "idle_days_new", "max_days_old", "max_days_new")


def test_lifetime_values_are_optional_detail_fields() -> None:
    # sicherheit 1.10: each change records the old and the new value. The four
    # fields are optional in detail, so every row valid under 1.2.0 stays valid.
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    detail = schema["$defs"]["detail"]
    assert "required" not in detail
    for name in LIFETIME_DETAIL_FIELDS:
        assert name in detail["properties"], name


@pytest.mark.parametrize("name", LIFETIME_DETAIL_FIELDS)
@pytest.mark.parametrize(("value", "valid"), [(1, True), (365, True), (0, False), (366, False)])
def test_lifetime_value_bounds(name: str, value: int, valid: bool) -> None:
    row = _resolve(VALID["delegation_lifetime_change"])
    row["detail"][name] = value
    assert _raw_validator("submission").is_valid(row) is valid
    if valid:
        validate_event(row)
    else:
        with pytest.raises(AuditEventError):
            validate_event(row)


@pytest.mark.parametrize("missing", LIFETIME_DETAIL_FIELDS)
def test_lifetime_values_come_as_a_set_of_four(missing: str) -> None:
    row = _resolve(VALID["delegation_lifetime_change"])
    del row["detail"][missing]
    with pytest.raises(AuditEventError):
        validate_event(row)


@pytest.mark.parametrize("name", LIFETIME_DETAIL_FIELDS)
def test_lifetime_values_belong_to_the_lifetime_event_only(name: str) -> None:
    row = _resolve(VALID["sql_call_with_detail"])
    row["detail"][name] = 30
    with pytest.raises(AuditEventError):
        validate_event(row)


def test_allowed_lifetime_change_requires_the_values() -> None:
    row = _resolve(VALID["delegation_lifetime_change"])
    del row["detail"]
    with pytest.raises(AuditEventError):
        validate_event(row)


def test_refused_lifetime_change_may_omit_the_values() -> None:
    # A refused change (for example 400 days) names no new value: it would be
    # outside the range the event may record.
    validate_event(_resolve(VALID["delegation_lifetime_change_refused"]))


def test_lifetime_change_problems_never_repeat_the_value() -> None:
    row = _resolve(VALID["delegation_lifetime_change"])
    row["detail"]["max_days_new"] = 98765
    with pytest.raises(AuditEventError) as exc:
        validate_event(row)
    assert not any("98765" in problem for problem in exc.value.problems)


# ------------------------------------------------- four-eyes setting (E-18)


def test_four_eyes_event_is_a_minor_revision() -> None:
    # Ä-52 A4/A5: every change of approvals.four_eyes is its own event. A new
    # event name and optional detail fields only, so every row valid under
    # 1.3.0 stays valid.
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    version = tuple(int(part) for part in schema["x-papaia-schema-version"].split("."))
    assert version >= (1, 4, 0)
    assert "four_eyes_changed" in schema["$defs"]["event"]["enum"]
    detail = schema["$defs"]["detail"]
    assert "required" not in detail
    for name in FOUR_EYES_DETAIL_FIELDS:
        assert detail["properties"][name]["enum"] == ["on", "off"], name
    assert detail["properties"]["selbstfreigabe"] == {
        "description": detail["properties"]["selbstfreigabe"]["description"],
        "const": True,
    }


FOUR_EYES_DETAIL_FIELDS = ("four_eyes_old", "four_eyes_new")


@pytest.mark.parametrize(("old", "new"), [("off", "on"), ("on", "off")])
def test_allowed_four_eyes_change_records_both_values(old: str, new: str) -> None:
    row = _resolve(VALID["four_eyes_change"])
    row["detail"] = {"four_eyes_old": old, "four_eyes_new": new}
    validate_event(row)


@pytest.mark.parametrize("value", ["on", "off"])
def test_allowed_four_eyes_change_must_change_the_value(value: str) -> None:
    row = _resolve(VALID["four_eyes_change"])
    row["detail"] = {"four_eyes_old": value, "four_eyes_new": value}
    with pytest.raises(AuditEventError):
        validate_event(row)


@pytest.mark.parametrize("missing", FOUR_EYES_DETAIL_FIELDS)
def test_four_eyes_values_come_as_a_pair(missing: str) -> None:
    for base in ("four_eyes_change", "four_eyes_change_refused_in_kritis"):
        row = _resolve(VALID[base])
        del row["detail"][missing]
        with pytest.raises(AuditEventError):
            validate_event(row)


@pytest.mark.parametrize("name", FOUR_EYES_DETAIL_FIELDS)
def test_four_eyes_values_belong_to_the_four_eyes_event_only(name: str) -> None:
    row = _resolve(VALID["sql_call_with_detail"])
    row["detail"] = {"four_eyes_old": "off", "four_eyes_new": "on"}
    with pytest.raises(AuditEventError):
        validate_event(row)
    del row["detail"][name]
    with pytest.raises(AuditEventError):
        validate_event(row)


def test_refused_switch_off_in_kritis_is_stored_as_denied() -> None:
    # Ä-52 A5: the refusal is in the audit, with the value in effect and the
    # value asked for; the value itself stays on.
    row = _resolve(VALID["four_eyes_change_refused_in_kritis"])
    assert row["result"] == "denied"
    assert row["detail"] == {"four_eyes_old": "on", "four_eyes_new": "off"}
    validate_event(row)
    assert _raw_validator("submission").is_valid(row)


def test_refused_four_eyes_change_may_omit_the_values() -> None:
    validate_event(_resolve(VALID["four_eyes_change_refused_without_values"]))


def test_four_eyes_change_problems_never_repeat_the_value() -> None:
    row = _resolve(VALID["four_eyes_change"])
    row["detail"]["four_eyes_new"] = "zz-unique-value"
    with pytest.raises(AuditEventError) as exc:
        validate_event(row)
    assert not any("zz-unique-value" in problem for problem in exc.value.problems)


def test_self_approval_flag_is_allowed_on_any_allowed_approval() -> None:
    # Ä-52 A4: a module records an approval by the submitter while the setting
    # is off with the flag selbstfreigabe: true.
    for base in ("self_approval_flagged", "operation_write_by_caller"):
        row = _resolve(VALID[base])
        row["detail"] = {"selbstfreigabe": True}
        validate_event(row)


@pytest.mark.parametrize("result", ["denied", "error"])
def test_self_approval_flag_belongs_to_allowed_rows_only(result: str) -> None:
    row = _resolve(VALID["self_approval_flagged"])
    row["result"] = result
    with pytest.raises(AuditEventError):
        validate_event(row)


def test_self_approval_flag_matches_the_kit_name() -> None:
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    assert SELF_APPROVAL_FLAG in schema["$defs"]["detail"]["properties"]


def test_schema_version_has_a_changelog_entry() -> None:
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    version = schema["x-papaia-schema-version"]
    assert re.fullmatch(r"1\.[0-9]+\.[0-9]+", version)
    changelog = (REPO_ROOT / "schemas" / "CHANGELOG.md").read_text(encoding="utf-8")
    assert re.search(rf"^## audit\.v1 {re.escape(version)} ", changelog, re.MULTILINE)


def test_oversized_field_name_is_rejected_without_echo() -> None:
    row = _resolve(VALID["operation_write_by_caller"])
    name = "k" * 10_000
    row[name] = 1
    with pytest.raises(AuditEventError) as exc:
        validate_event(row)
    assert name not in str(exc.value)


def _nested(depth: int) -> dict[str, Any]:
    node: dict[str, Any] = {}
    for _ in range(depth):
        node = {"a": node}
    return node


@pytest.mark.parametrize("depth", [4, 100_000])
def test_deeply_nested_input_is_a_clean_rejection(depth: int) -> None:
    row = _resolve(VALID["sql_call_with_detail"])
    row["detail"] = _nested(depth)
    started = time.perf_counter()
    with pytest.raises(AuditEventError) as exc:
        validate_event(row)
    assert time.perf_counter() - started < 1.0
    assert any("nested too deeply" in problem for problem in exc.value.problems)


def test_wide_input_is_rejected_quickly() -> None:
    row = _resolve(VALID["sql_call_with_detail"])
    row["detail"] = {"objects": list(range(1_000_000))}
    started = time.perf_counter()
    with pytest.raises(AuditEventError):
        validate_event(row)
    assert time.perf_counter() - started < 1.0


# ---------------------------------------------------------------- validator errors


def test_error_names_the_field_but_never_echoes_the_value() -> None:
    token = _jwt()
    row = _resolve(VALID["operation_write_by_caller"])
    row["sub"] = token
    with pytest.raises(AuditEventError) as exc:
        validate_event(row)
    text = str(exc.value) + " ".join(exc.value.problems)
    assert token not in text
    assert token.split(".")[0] not in text
    assert any(problem.startswith("$.sub:") for problem in exc.value.problems)


def test_unknown_field_names_are_redacted_when_they_look_like_data() -> None:
    token = _jwt()
    row = _resolve(VALID["operation_write_by_caller"])
    row[token] = 1
    row["payload"] = "text"
    with pytest.raises(AuditEventError) as exc:
        validate_event(row)
    text = " ".join(exc.value.problems)
    assert token not in text
    assert "payload" in text
    assert "<redacted>" in text


@pytest.mark.parametrize(
    "key",
    [
        "abcdef0123456789abcdef0123456789",
        "0123456789abcdef",
        "deadbeefcafebabe",
        "q7x2m9k4p1z8",
        "correcthorsebatterystaple",
    ],
)
def test_unknown_field_name_that_could_be_a_secret_is_redacted(key: str) -> None:
    row = _resolve(VALID["operation_write_by_caller"])
    row[key] = 1
    with pytest.raises(AuditEventError) as exc:
        validate_event(row)
    text = str(exc.value) + " ".join(exc.value.problems)
    assert key not in text
    assert "$.<redacted>: unknown field" in exc.value.problems


@pytest.mark.parametrize("key", ["payload", "token", "content", "title", "query"])
def test_unknown_content_field_name_is_named(key: str) -> None:
    row = _resolve(VALID["operation_write_by_caller"])
    row[key] = 1
    with pytest.raises(AuditEventError) as exc:
        validate_event(row)
    assert f"$.{key}: unknown field" in exc.value.problems


def test_missing_field_is_named() -> None:
    row = _resolve(VALID["operation_write_by_caller"])
    del row["correlation_id"]
    with pytest.raises(AuditEventError) as exc:
        validate_event(row)
    assert "$.correlation_id: missing" in exc.value.problems


@pytest.mark.parametrize(
    "row",
    [
        None,
        "not an object",
        [1, 2],
        {1: "non-string key"},
        {"time": float("nan")},
        {"time": b"bytes"},
    ],
    ids=["none", "string", "list", "int-key", "nan", "bytes"],
)
def test_non_json_input_is_rejected(row: object) -> None:
    with pytest.raises(AuditEventError):
        validate_event(row)


def test_unknown_stage_is_a_programming_error() -> None:
    row = _resolve(VALID["operation_write_by_caller"])
    with pytest.raises(ValueError, match="stage"):
        validate_event(row, stage="draft")  # type: ignore[arg-type]


def test_audit_schema_hands_out_a_copy() -> None:
    """Changing the returned schema must not weaken validation for the process."""
    schema = audit_schema()
    schema["$defs"]["token_free"] = {}
    schema["$defs"]["body"]["properties"]["sub"] = {}
    assert audit_schema()["$defs"]["token_free"] != {}
    row = _resolve(VALID["operation_write_by_caller"])
    row["sub"] = "eyJhbGciOiJub25lIn0.e30."
    with pytest.raises(AuditEventError):
        validate_event(row)


def test_float_counter_is_named_without_value() -> None:
    row = _resolve(VALID["operation_write_by_caller"])
    row["source_seq"] = 3.0
    with pytest.raises(AuditEventError) as exc:
        validate_event(row)
    assert exc.value.problems == ("$.source_seq: invalid value (type)",)


def test_impossible_date_is_named_without_value() -> None:
    row = _resolve(VALID["operation_write_by_caller"])
    row["time"] = "2026-02-31T00:00:00.000Z"
    with pytest.raises(AuditEventError) as exc:
        validate_event(row)
    assert exc.value.problems == ("$.time: invalid value (format)",)


def test_bool_is_not_a_counter() -> None:
    row = _resolve(VALID["operation_write_by_caller"])
    row["source_seq"] = True
    with pytest.raises(AuditEventError):
        validate_event(row)


def test_validator_does_not_modify_the_row() -> None:
    row = _resolve(VALID["operation_write_by_caller"])
    before = copy.deepcopy(row)
    validate_event(row)
    assert row == before


def test_vectors_ship_with_the_package() -> None:
    shipped = Path(papaia_kit.vectors_dir())
    assert (shipped / "audit.v1.json").is_file()
    assert (shipped / "correlation-id.json").is_file()


# ------------------------------------------- data class change (operator ceiling)


CLASS_DETAIL_FIELDS = ("class_old", "class_new")


def test_data_class_change_is_a_minor_revision() -> None:
    # Optional detail fields only, so every row valid under 1.4.0 stays valid.
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    assert schema["x-papaia-schema-version"] == "1.5.0"
    detail = schema["$defs"]["detail"]
    assert "required" not in detail
    for name in CLASS_DETAIL_FIELDS:
        assert detail["properties"][name]["$ref"] == "#/$defs/data_class_value", name
    assert tuple(schema["$defs"]["data_class_value"]["enum"]) == data_classes.ids()
    assert "config_changed" in schema["$defs"]["event"]["enum"]


@pytest.mark.parametrize("value", data_classes.ids())
def test_allowed_class_change_must_change_the_class(value: str) -> None:
    row = _resolve(VALID["data_class_lowered"])
    row["detail"] = {"class_old": value, "class_new": value}
    with pytest.raises(AuditEventError):
        validate_event(row)


def test_a_refused_class_change_may_name_the_class_in_effect() -> None:
    row = _resolve(VALID["data_class_change_refused_same_person"])
    row["detail"] = {"class_old": "confidential", "class_new": "confidential"}
    validate_event(row)


@pytest.mark.parametrize(("old", "new"), [("professional_secret", "public"), ("public", "special")])
def test_a_class_change_goes_either_way(old: str, new: str) -> None:
    # Lowered by a ceiling, raised back to the declaration when it is revoked.
    row = _resolve(VALID["data_class_lowered"])
    row["detail"] = {"class_old": old, "class_new": new}
    validate_event(row)


@pytest.mark.parametrize("missing", CLASS_DETAIL_FIELDS)
def test_class_values_come_as_a_pair(missing: str) -> None:
    for base in ("data_class_lowered", "data_class_change_refused_same_person"):
        row = _resolve(VALID[base])
        del row["detail"][missing]
        with pytest.raises(AuditEventError):
            validate_event(row)


def test_operation_name_comes_only_with_the_classes() -> None:
    row = _resolve(VALID["data_class_lowered"])
    row["detail"] = {"operation_name": "search_documents"}
    with pytest.raises(AuditEventError):
        validate_event(row)


@pytest.mark.parametrize("name", CLASS_DETAIL_FIELDS)
def test_class_values_belong_to_config_changed_only(name: str) -> None:
    row = _resolve(VALID["four_eyes_change"])
    row["detail"] = {"class_old": "special", "class_new": "internal"}
    with pytest.raises(AuditEventError):
        validate_event(row)
    del row["detail"][name]
    with pytest.raises(AuditEventError):
        validate_event(row)


def test_class_change_keeps_the_justification_out() -> None:
    # The justification stays with the operator's record; statement_hash binds it.
    row = _resolve(VALID["data_class_lowered"])
    assert set(row["detail"]) == {"class_old", "class_new", "operation_name", "statement_hash"}
    row["detail"]["justification"] = "archive holds invoices only"
    with pytest.raises(AuditEventError):
        validate_event(row)
