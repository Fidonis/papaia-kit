"""Personal-area contract version 2 (schema ``me-contract.v2``), its text and its vectors.

The schema, the normative text ``contract/me-contract.md`` and the shared vectors
``testing/vectors/me-contract.v2.json`` are one contract: the tests below compare the
names the text lists with the names the schema accepts, validate every example of the
text, and replay every vector (declarations, runtime entries and exchanges with the
module API).
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Iterator
from functools import cache
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

import papaia_kit
from tests.conftest import REPO_ROOT
from tests.schema_helpers import unguarded_end_anchors

SCHEMA_PATH = REPO_ROOT / "schemas" / "me-contract.v2.schema.json"
DOC_PATH = REPO_ROOT / "contract" / "me-contract.md"
VECTORS_PATH = REPO_ROOT / "testing" / "vectors" / "me-contract.v2.json"
CHANGELOG_PATH = REPO_ROOT / "schemas" / "CHANGELOG.md"
DATA_CLASSES_PATH = REPO_ROOT / "schemas" / "data-classes.json"

Json = dict[str, Any]

WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


@cache
def schema() -> Json:
    loaded: Json = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return loaded


@cache
def doc() -> str:
    return DOC_PATH.read_text(encoding="utf-8")


@cache
def vectors() -> Json:
    loaded: Json = json.loads(VECTORS_PATH.read_text(encoding="utf-8"))
    return loaded


def validator_for(pointer: str = "#") -> Draft202012Validator:
    """Validator of the root (``#``) or of one definition (``#/$defs/<name>``)."""
    if pointer == "#":
        return Draft202012Validator(schema())
    wrapper = {"$ref": pointer, "$defs": schema()["$defs"]}
    return Draft202012Validator(wrapper)


def error_text(check: Draft202012Validator, instance: object) -> str:
    return "\n".join(
        f"/{'/'.join(map(str, e.absolute_path))}: {e.message}" for e in check.iter_errors(instance)
    )


def _error_locations(errors: Iterator[ValidationError]) -> Iterator[str]:
    for error in errors:
        yield "/" + "/".join(str(part) for part in error.absolute_path)
        yield from _error_locations(iter(error.context or ()))


def error_locations(check: Draft202012Validator, instance: object) -> set[str]:
    return set(_error_locations(check.iter_errors(instance)))


# --- schema file ----------------------------------------------------------------


def test_schema_is_valid_json_schema_2020_12() -> None:
    assert schema()["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    Draft202012Validator.check_schema(schema())


def test_schema_id_names_the_file() -> None:
    assert schema()["$id"] == "https://schemas.papaia.dev/me-contract.v2.schema.json"


def test_schema_version_has_a_changelog_entry() -> None:
    version = schema()["x-papaia-schema-version"]
    assert re.fullmatch(r"2\.\d+\.\d+", version), "major version 2 belongs to me-contract.v2"
    changelog = CHANGELOG_PATH.read_text(encoding="utf-8")
    assert re.search(rf"^## me-contract\.v2 {re.escape(version)} ", changelog, re.MULTILINE)


_CONDITION_KEYWORDS = frozenset({"if", "then", "else", "not", "contains"})


def _objects(node: Any, where: str = "#") -> Iterator[tuple[str, Json]]:
    if isinstance(node, dict):
        if "properties" in node:
            yield where, node
        for key, value in node.items():
            if key in ("const", "enum", "default", "examples", *_CONDITION_KEYWORDS):
                continue
            yield from _objects(value, f"{where}/{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _objects(value, f"{where}/{index}")


def test_every_object_rejects_unknown_fields() -> None:
    open_objects = [
        where
        for where, node in _objects(schema())
        if node.get("additionalProperties") is not False
        and node.get("unevaluatedProperties") is not False
        and not str(node.get("$comment", "")).startswith("open object: ")
    ]
    assert open_objects == []


def test_every_end_anchor_rejects_a_trailing_newline() -> None:
    assert list(unguarded_end_anchors(schema())) == []


def test_data_classes_are_the_platform_scale() -> None:
    scale = json.loads(DATA_CLASSES_PATH.read_text(encoding="utf-8"))
    assert schema()["$defs"]["data_class"]["enum"] == [c["id"] for c in scale["classes"]]


def test_declaration_generation_is_two() -> None:
    assert schema()["properties"]["api"] == {"const": 2, "description": ANY_TEXT}


class _AnyText:
    def __eq__(self, other: object) -> bool:
        return isinstance(other, str) and len(other) > 0

    def __hash__(self) -> int:
        return 0


ANY_TEXT = _AnyText()


# --- schema and text name the same things (ME-18-A1) ----------------------------


def _section(heading: str) -> str:
    match = re.search(rf"^(#+) {re.escape(heading)}\n(.*?)(?=^#{{1,3}} |\Z)", doc(), re.M | re.S)
    assert match, f"section {heading!r} missing in {DOC_PATH.name}"
    return match.group(2)


def _table_rows(heading: str) -> list[list[str]]:
    rows = []
    for line in _section(heading).splitlines():
        if line.startswith("|") and not re.fullmatch(r"\|[\s|:-]+\|", line):
            rows.append([cell.strip() for cell in line.strip("|").split("|")])
    assert rows, f"no table in section {heading!r}"
    return rows[1:]


def _names(cell: str) -> list[str]:
    return re.findall(r"`([^`]+)`", cell)


def _first_column(heading: str) -> set[str]:
    return {name for row in _table_rows(heading) for name in _names(row[0])}


def test_text_and_schema_name_the_same_field_types() -> None:
    declared = set(schema()["$defs"]["field"]["properties"]["type"]["enum"])
    assert _first_column("Field types") == declared


def test_text_and_schema_name_the_same_operations() -> None:
    declared = set(schema()["$defs"]["collection_operation"]["enum"])
    assert _first_column("Collection operations") == declared


def test_text_and_schema_name_the_same_group_roles() -> None:
    assert _first_column("Group roles") == set(schema()["$defs"]["group_role"]["enum"])


def test_text_and_schema_name_the_same_erasure_modes() -> None:
    assert _first_column("Erasure modes") == set(schema()["$defs"]["erasure_mode"]["enum"])


def test_text_and_schema_name_the_same_field_error_codes() -> None:
    declared = set(schema()["$defs"]["field_error"]["properties"]["code"]["enum"])
    assert _first_column("Field error codes") == declared


def _schema_error_statuses() -> dict[str, set[int]]:
    pairs: dict[str, set[int]] = {}
    for rule in schema()["$defs"]["error"]["allOf"]:
        code = rule["if"]["properties"]["code"]["const"]
        statuses = rule["then"]["properties"]["status"]["enum"]
        pairs[code] = set(statuses)
    return pairs


def test_text_and_schema_pair_the_same_error_codes_and_statuses() -> None:
    from_text: dict[str, set[int]] = {}
    for row in _table_rows("Errors"):
        statuses = {int(s) for s in _names(row[0])}
        for code in _names(row[1]):
            from_text.setdefault(code, set()).update(statuses)
    assert from_text == _schema_error_statuses()
    assert set(from_text) == set(schema()["$defs"]["error"]["properties"]["code"]["enum"])


def test_text_and_schema_name_the_same_api_shapes() -> None:
    annotated = {pointer for pointer, _, _ in _annotated_blocks()}
    api_defs = {f"#/$defs/{name}" for name in schema()["$defs"]["api_message"]["enum"]}
    assert api_defs <= annotated, sorted(api_defs - annotated)


# --- examples of the text ---------------------------------------------------------


def _annotated_blocks() -> list[tuple[str, str, Any]]:
    blocks = re.findall(r"<!-- schema: (\S+) -->\n```(json|yaml)\n(.*?)```", doc(), re.S)
    parsed = []
    for pointer, language, body in blocks:
        value = json.loads(body) if language == "json" else yaml.safe_load(body)
        parsed.append((pointer, language, value))
    return parsed


def test_every_code_block_of_the_text_names_its_schema() -> None:
    all_blocks = len(re.findall(r"^```(?:json|yaml)$", doc(), re.M))
    assert all_blocks == len(_annotated_blocks()) > 10


@pytest.mark.parametrize(
    ("pointer", "value"),
    [(p, v) for p, _, v in _annotated_blocks()],
    ids=[f"{i}-{p.rsplit('/', 1)[-1]}" for i, (p, _, _) in enumerate(_annotated_blocks())],
)
def test_example_of_the_text_validates(pointer: str, value: Any) -> None:
    instance = value["personal_settings"] if pointer == "#" else value
    check = validator_for(pointer)
    assert check.is_valid(instance), error_text(check, instance)


def test_text_states_the_version_window() -> None:
    text = doc()
    assert "`API_MIN = 1`" in text and "`API_CURRENT = 2`" in text
    assert "read-only" in _section("Versions")


# --- declaration vectors (ME-18-A2, A3, A4) --------------------------------------


def _apply(base: Json, vector: Json) -> Json:
    if "declaration" in vector:
        result: Json = copy.deepcopy(vector["declaration"])
        return result
    result = copy.deepcopy(base)
    for pointer in vector.get("unset", []):
        parent, last = _resolve_parent(result, pointer)
        del parent[last]
    for pointer, value in vector.get("set", {}).items():
        parent, last = _resolve_parent(result, pointer)
        if isinstance(parent, list) and last == len(parent):
            parent.append(copy.deepcopy(value))
        else:
            parent[last] = copy.deepcopy(value)
    return result


def _resolve_parent(document: Any, pointer: str) -> tuple[Any, Any]:
    parts = [p.replace("~1", "/").replace("~0", "~") for p in pointer.split("/")[1:]]
    node = document
    for part in parts[:-1]:
        node = node[int(part)] if isinstance(node, list) else node[part]
    last: Any = int(parts[-1]) if isinstance(node, list) else parts[-1]
    return node, last


def _declaration_vectors(kind: str) -> list[Json]:
    found: list[Json] = vectors()["declarations"][kind]
    return found


def test_base_declaration_is_valid() -> None:
    base = vectors()["declarations"]["base"]
    check = validator_for()
    assert check.is_valid(base), error_text(check, base)


@pytest.mark.parametrize("vector", _declaration_vectors("valid"), ids=lambda v: v["name"])
def test_valid_declaration_vector_passes(vector: Json) -> None:
    declaration = _apply(vectors()["declarations"]["base"], vector)
    check = validator_for()
    assert check.is_valid(declaration), error_text(check, declaration)


@pytest.mark.parametrize("vector", _declaration_vectors("invalid"), ids=lambda v: v["name"])
def test_invalid_declaration_vector_is_rejected_at_its_place(vector: Json) -> None:
    declaration = _apply(vectors()["declarations"]["base"], vector)
    check = validator_for()
    assert not check.is_valid(declaration)
    assert vector["error_at"] in error_locations(check, declaration), error_text(check, declaration)


def test_declaration_vectors_cover_the_version_window() -> None:
    by_name = {v["name"]: v for v in _declaration_vectors("invalid")}
    assert by_name["generation_1_belongs_to_the_v1_schema"]["consumer"] == "v1_schema"
    assert by_name["generation_3_is_newer_than_the_consumer"]["consumer"] == "read_only"
    window = ("generation_1_belongs_to_the_v1_schema", "generation_3_is_newer_than_the_consumer")
    for name in window:
        assert by_name[name]["error_at"] == "/api"


def test_every_field_type_has_a_valid_vector() -> None:
    types: set[str] = set()
    for vector in [{"set": {}}, *_declaration_vectors("valid")]:
        declaration = _apply(vectors()["declarations"]["base"], vector)
        for group in declaration["groups"]:
            for field in group.get("settings", []) + group.get("item", {}).get("fields", []):
                types.add(field["type"])
    assert types == set(schema()["$defs"]["field"]["properties"]["type"]["enum"])


# --- runtime entries only narrow (ME-18-A5) -----------------------------------


def _narrows_options(field: Json, value: list[Json]) -> bool:
    values = [option["value"] for option in value]
    if len(values) != len(set(map(json.dumps, values))):
        return False
    declared: Any = field.get("options", [])
    if field["type"] == "boolean":
        return all(v is True or v is False for v in values)
    if declared == "runtime":
        return len(values) <= 64 and all("title" in option for option in value)
    allowed = [option["value"] for option in declared]
    return all(any(v == a and type(v) is type(a) for a in allowed) for v in values)


def _narrows_bounds(field: Json, value: Json) -> bool:
    kind = field["type"]
    if kind == "integer":
        return bool(field["min"] <= value["min"] <= value["max"] <= field["max"])
    if kind in ("text", "multiline_text"):
        return bool(value["max_length"] <= field["max_length"])
    if kind in ("date", "datetime"):
        return bool(value["max_days"] <= field.get("max_days", 3660))
    return False


def _narrows(field: Json, entry: str, value: Any) -> bool:
    """Reference check of the rule 'runtime may only narrow' for one entry."""
    if entry == "options":
        return _narrows_options(field, value)
    return _narrows_bounds(field, value)


@pytest.mark.parametrize("vector", vectors()["runtime"], ids=lambda v: v["name"])
def test_runtime_vector(vector: Json) -> None:
    field_check = validator_for("#/$defs/field")
    assert field_check.is_valid(vector["field"]), error_text(field_check, vector["field"])
    runtime = {vector["entry"]: {vector["field"]["key"]: vector["value"]}}
    runtime_check = validator_for("#/$defs/runtime")
    assert runtime_check.is_valid(runtime), error_text(runtime_check, runtime)
    expected = vector["expect"] == "keep"
    assert _narrows(vector["field"], vector["entry"], vector["value"]) is expected


def test_runtime_vectors_include_widening() -> None:
    assert {v["expect"] for v in vectors()["runtime"]} == {"keep", "drop"}


# --- exchanges with the module API --------------------------------------------


def _exchanges() -> list[Json]:
    found: list[Json] = vectors()["exchanges"]
    return found


@pytest.mark.parametrize("exchange", _exchanges(), ids=lambda e: e["name"])
def test_exchange_messages_validate(exchange: Json) -> None:
    for index, step in enumerate(exchange["steps"]):
        request, response = step["request"], step["response"]
        if "body" in request:
            check = validator_for(f"#/$defs/{request['def']}")
            assert check.is_valid(request["body"]), f"step {index} request\n" + error_text(
                check, request["body"]
            )
        key = request["headers"].get("Idempotency-Key")
        if key is not None:
            assert validator_for("#/$defs/idempotency_key").is_valid(key)
        match = request["headers"].get("If-Match")
        if match is not None:
            assert validator_for("#/$defs/etag").is_valid(match)
        definition = "error" if response["status"] >= 400 else response["def"]
        check = validator_for(f"#/$defs/{definition}")
        assert check.is_valid(response["body"]), f"step {index} response\n" + error_text(
            check, response["body"]
        )
        if response["status"] >= 400:
            assert response["body"]["status"] == response["status"]
        assert response["headers"].get("Cache-Control") == "no-store"


@pytest.mark.parametrize("exchange", _exchanges(), ids=lambda e: e["name"])
def test_every_write_carries_an_idempotency_key(exchange: Json) -> None:
    for step in exchange["steps"]:
        request = step["request"]
        if request["method"] in WRITE_METHODS and not exchange.get("missing_key"):
            assert "Idempotency-Key" in request["headers"], exchange["name"]


def _by_covers(covers: str) -> list[Json]:
    found = [e for e in _exchanges() if e["covers"] == covers]
    assert found, f"no exchange covers {covers!r}"
    return found


def test_missing_if_match_answers_428() -> None:
    for exchange in _by_covers("precondition_required"):
        (step,) = exchange["steps"]
        assert step["request"]["method"] in WRITE_METHODS
        assert "If-Match" not in step["request"]["headers"]
        assert step["response"]["status"] == 428
        assert step["response"]["body"]["code"] == "precondition_required"


def test_stale_if_match_answers_412_and_changes_nothing() -> None:
    for exchange in _by_covers("stale"):
        before, write, after = exchange["steps"]
        group = write["request"]["path"].rsplit("/", 1)[-1]
        current = before["response"]["body"]["groups"][group]["etag"]
        assert before["request"]["method"] == after["request"]["method"] == "GET"
        assert write["request"]["headers"]["If-Match"] != current
        assert write["response"]["status"] == 412
        assert write["response"]["body"]["code"] == "stale"
        assert write["response"]["body"]["etag"] == current
        assert after["response"]["body"] == before["response"]["body"]


def test_repeat_with_the_same_key_answers_the_first_answer() -> None:
    for exchange in _by_covers("idempotent_repeat"):
        first, repeat, reuse = exchange["steps"]
        assert repeat["request"] == first["request"]
        assert repeat["response"] == first["response"]
        assert (
            reuse["request"]["headers"]["Idempotency-Key"]
            == first["request"]["headers"]["Idempotency-Key"]
        )
        assert reuse["request"]["body"] != first["request"]["body"]
        assert reuse["response"]["status"] == 409
        assert reuse["response"]["body"]["code"] == "conflict"


def test_deletion_answers_a_receipt_that_a_repeat_keeps() -> None:
    exchanges = _by_covers("deletion_receipt")
    modes = set()
    for exchange in exchanges:
        first, repeat = exchange["steps"]
        assert first["request"] == repeat["request"]
        assert first["response"] == repeat["response"]
        body = first["response"]["body"]
        assert body["receipt_id"] and body["operation_id"]
        modes.add(body.get("mode", "item"))
    assert {"self", "request", "item"} <= modes


def test_sensitive_write_without_fresh_sign_in_names_the_limit() -> None:
    for exchange in _by_covers("step_up_required"):
        (step,) = exchange["steps"]
        assert step["response"]["status"] == 403
        assert step["response"]["body"]["code"] == "step_up_required"
        assert step["response"]["body"]["max_age"] == 300


def test_missing_idempotency_key_is_malformed() -> None:
    for exchange in _by_covers("idempotency_key_required"):
        (step,) = exchange["steps"]
        assert "Idempotency-Key" not in step["request"]["headers"]
        assert step["response"]["status"] == 400
        assert step["response"]["body"]["code"] == "malformed_request"


def test_expired_undo_is_refused() -> None:
    for exchange in _by_covers("undo_expired"):
        (step,) = exchange["steps"]
        assert step["response"]["status"] == 409
        assert step["response"]["body"]["code"] == "undo_expired"


# --- shipped with the package ------------------------------------------------


def test_schema_and_vectors_ship_with_the_package() -> None:
    assert (papaia_kit.schemas_dir() / "me-contract.v2.schema.json").is_file()
    assert (papaia_kit.vectors_dir() / "me-contract.v2.json").is_file()
    assert (papaia_kit.contract_dir() / "me-contract.md").is_file()


def test_indexes_list_the_contract() -> None:
    assert "`me-contract.v2.schema.json`" in (REPO_ROOT / "schemas" / "README.md").read_text(
        encoding="utf-8"
    )
    assert "me-contract.md" in (REPO_ROOT / "contract" / "README.md").read_text(encoding="utf-8")
    assert "me-contract.v2.json" in (REPO_ROOT / "testing" / "README.md").read_text(
        encoding="utf-8"
    )
