"""Person route of papaia-audit (contract/audit.md "Person route", decision record 0002).

The shared vectors ``testing/vectors/audit-person-operations.v1.json`` run
against the reference selection ``person_operations``, against the schema
file on its own and against ``validate_person_page``.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from papaia_kit.audit import AuditEventError, validate_event
from papaia_kit.audit.person import (
    PERSON_EFFECTS,
    PERSON_PAGE_MAX,
    PERSON_ROUTE,
    PERSON_ROUTE_CALLER,
    person_operations,
    validate_person_page,
)
from tests.conftest import REPO_ROOT

Json = dict[str, Any]

SCHEMA_FILE = REPO_ROOT / "schemas" / "audit.v1.schema.json"
VECTORS: Json = json.loads(
    (REPO_ROOT / "testing" / "vectors" / "audit-person-operations.v1.json").read_text(
        encoding="utf-8"
    )
)
SELECTION: Json = VECTORS["selection"]
ROWS: list[Json] = [r["row"] for r in SELECTION["rows"]]
AUDIT_MD = (REPO_ROOT / "contract" / "audit.md").read_text(encoding="utf-8")
ME_MD = (REPO_ROOT / "contract" / "me-contract.md").read_text(encoding="utf-8")


def _raw_page_validator() -> Draft202012Validator:
    """Validator from the schema file alone, independent of the Python package."""
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    registry: Registry[Any] = Registry().with_resource(
        schema["$id"], Resource.from_contents(schema)
    )
    return Draft202012Validator(
        {"$ref": schema["$id"] + "#/$defs/person_operations_page"}, registry=registry
    )


RAW = _raw_page_validator()


def test_vectors_name_their_format_and_schema() -> None:
    assert VECTORS["format"] == "papaia.vectors.audit-person-operations/1"
    assert VECTORS["schema"] == "audit.v1.schema.json#/$defs/person_operations_page"


def test_schema_version_names_the_person_route() -> None:
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    assert schema["x-papaia-schema-version"] == "1.5.0"
    assert {"person_operation", "person_operations_page"} <= set(schema["$defs"])


@pytest.mark.parametrize("vector", SELECTION["rows"], ids=[r["name"] for r in SELECTION["rows"]])
def test_every_row_of_the_selection_is_a_valid_stored_row(vector: Json) -> None:
    validate_event(vector["row"], stage="stored")


def test_selection_matches_the_vector() -> None:
    assert person_operations(ROWS, SELECTION["sub"]) == SELECTION["operations"]


def test_selection_in_pages_keeps_the_order() -> None:
    items = person_operations(ROWS, SELECTION["sub"])
    size = SELECTION["page_size"]
    pages = [items[i : i + size] for i in range(0, len(items), size)]
    assert [item for page in pages for item in page] == SELECTION["operations"]
    for index, page in enumerate(pages):
        last = index == len(pages) - 1
        body = {"operations": page, "next_page_token": None if last else f"page.{index + 2}"}
        assert RAW.is_valid(body)


def test_selected_items_are_valid_pages() -> None:
    validate_person_page({"operations": SELECTION["operations"], "next_page_token": None})


def test_selection_never_answers_another_person() -> None:
    other = {r["sub"] for r in ROWS} - {SELECTION["sub"]}
    for sub in other:
        assert all(item["correlation_id"] != "c1-note" for item in person_operations(ROWS, sub))


def test_selection_leaves_out_reads_checks_callers_and_service_accounts() -> None:
    chosen = {item["correlation_id"] for item in person_operations(ROWS, SELECTION["sub"])}
    left_out = {"c5-read", "c6-check", "c7-other", "c8-svc", "c9-setting"}
    assert chosen.isdisjoint(left_out)
    assert {item["effect"] for item in SELECTION["operations"]} <= PERSON_EFFECTS
    # The caller's row of c1-note is left out; the server's row stands for both.
    assert [i["correlation_id"] for i in SELECTION["operations"]].count("c1-note") == 1


def test_selection_carries_no_values() -> None:
    allowed = {
        "time",
        "catalog_id",
        "operation",
        "effect",
        "result",
        "correlation_id",
        "object_type",
        "data_class",
    }
    for item in person_operations(ROWS, SELECTION["sub"]):
        assert set(item) <= allowed


def test_selection_needs_a_subject() -> None:
    with pytest.raises(ValueError, match="sub is empty"):
        person_operations(ROWS, "")


@pytest.mark.parametrize("vector", VECTORS["valid"], ids=[v["name"] for v in VECTORS["valid"]])
def test_valid_page(vector: Json) -> None:
    assert RAW.is_valid(vector["page"])
    validate_person_page(vector["page"])


@pytest.mark.parametrize("vector", VECTORS["invalid"], ids=[v["name"] for v in VECTORS["invalid"]])
def test_invalid_page(vector: Json) -> None:
    assert not RAW.is_valid(vector["page"])
    with pytest.raises(AuditEventError):
        validate_person_page(vector["page"])


def test_problems_name_place_and_rule_not_values() -> None:
    (vector,) = [v for v in VECTORS["invalid"] if v["name"] == "page token with a slash"]
    with pytest.raises(AuditEventError) as raised:
        validate_person_page(vector["page"])
    assert "a/b" not in str(raised.value)
    assert raised.value.problems == ("$.next_page_token: anyOf",)


def test_page_limit_matches_the_schema() -> None:
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    page = schema["$defs"]["person_operations_page"]
    assert page["properties"]["operations"]["maxItems"] == PERSON_PAGE_MAX
    item = schema["$defs"]["person_operation"]
    assert item["properties"]["effect"]["enum"] == sorted(
        PERSON_EFFECTS, key=["write", "send", "delete"].index
    )


def test_contract_text_states_the_route_and_its_rules() -> None:
    assert re.search(r"^## Person route$", AUDIT_MD, re.MULTILINE)
    assert f"GET {PERSON_ROUTE}?limit=100&page_token=" in AUDIT_MD
    assert f"only by the caller `{PERSON_ROUTE_CALLER}`" in AUDIT_MD
    for phrase in (
        "`role: server`",
        "`identity_kind: person`",
        "`read` or `check`",
        "`object_ref.id`",
    ):
        assert phrase in AUDIT_MD, phrase
    assert PERSON_ROUTE in ME_MD
    assert "person_operations_page" in ME_MD


def test_contract_example_is_a_valid_page() -> None:
    section = AUDIT_MD.split("## Person route", 1)[1].split("\n## ", 1)[0]
    (block,) = re.findall(r"```json\n(.*?)```", section, re.S)
    validate_person_page(json.loads(block))
