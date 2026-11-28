"""Inventory of work objects, format papaia.inventory/1 (schemas/inventory.v1.schema.json)."""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Iterator
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from tests.conftest import REPO_ROOT

SCHEMA_FILE = REPO_ROOT / "schemas" / "inventory.v1.schema.json"
EXAMPLE_FILE = REPO_ROOT / "contract" / "examples" / "inventory.v1.json"
DATA_CLASSES_FILE = REPO_ROOT / "schemas" / "data-classes.json"

ASSIST_KINDS = ("event_rule", "event_reminder")
KIND_MODULES = {
    "app": {"studio"},
    "workflow": {"flow"},
    "metric": {"data"},
    "dashboard": {"studio", "data"},
    "event_rule": {"assist"},
    "event_reminder": {"assist"},
}
STATES = ("entwurf", "privat", "geprüft", "freigegeben", "aktiv", "angehalten", "stillgelegt")
FLAGS = ("owner_inactive", "deputy_missing", "unused_180d", "confirmation_due", "class_above_role")


def _load(path: Any) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def schema() -> dict[str, Any]:
    document: dict[str, Any] = _load(SCHEMA_FILE)
    return document


@pytest.fixture(scope="module")
def check(schema: dict[str, Any]) -> Draft202012Validator:
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


@pytest.fixture
def example() -> dict[str, Any]:
    document: dict[str, Any] = _load(EXAMPLE_FILE)
    return document


def _item(example: dict[str, Any], kind: str) -> dict[str, Any]:
    item: dict[str, Any] = next(i for i in example["items"] if i["kind"] == kind)
    return copy.deepcopy(item)


def _document_with(example: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    document = copy.deepcopy(example)
    document["items"] = [item]
    return document


def _valid(check: Draft202012Validator, document: Any) -> bool:
    return not list(check.iter_errors(document))


def _object_schemas(node: Any, where: str = "#") -> Iterator[tuple[str, dict[str, Any]]]:
    if isinstance(node, dict):
        if node.get("type") == "object":
            yield where, node
        for key, value in node.items():
            yield from _object_schemas(value, f"{where}/{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _object_schemas(value, f"{where}/{index}")


def _checksum(document: dict[str, Any]) -> str:
    body = {key: value for key, value in document.items() if key != "checksum"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# --- schema file ----------------------------------------------------------------------


def test_schema_is_draft_2020_12_with_matching_id(schema: dict[str, Any]) -> None:
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"].endswith("/inventory.v1.schema.json")
    assert schema["properties"]["format"] == {"const": "papaia.inventory/1"}


def test_every_object_rejects_unknown_fields(schema: dict[str, Any]) -> None:
    objects = list(_object_schemas(schema))
    assert objects
    for where, node in objects:
        assert node.get("additionalProperties") is False, where


def test_data_class_enum_is_the_kit_scale(schema: dict[str, Any]) -> None:
    scale = [entry["id"] for entry in _load(DATA_CLASSES_FILE)["classes"]]
    assert schema["$defs"]["data_class"]["enum"] == scale


def test_kind_state_and_flag_vocabularies(schema: dict[str, Any]) -> None:
    item = schema["$defs"]["item"]["properties"]
    assert tuple(item["kind"]["enum"]) == tuple(KIND_MODULES)
    assert tuple(item["state"]["enum"]) == STATES
    assert tuple(item["flags"]["items"]["enum"]) == FLAGS


# --- example --------------------------------------------------------------------------


def test_example_is_valid(check: Draft202012Validator, example: dict[str, Any]) -> None:
    assert _valid(check, example), [e.message for e in check.iter_errors(example)]


def test_example_is_sorted_by_id_and_carries_its_checksum(example: dict[str, Any]) -> None:
    ids = [item["id"] for item in example["items"]]
    assert ids == sorted(ids)
    modules = [source["module"] for source in example["sources"]]
    assert modules == sorted(modules)
    assert example["checksum"] == _checksum(example)


def test_example_holds_no_content_for_assist_entries(example: dict[str, Any]) -> None:
    for item in example["items"]:
        if item["kind"] in ASSIST_KINDS:
            assert "title" not in item


# --- items ----------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ASSIST_KINDS)
def test_assist_entries_carry_owner_purpose_and_last_trigger(
    check: Draft202012Validator, example: dict[str, Any], kind: str
) -> None:
    item = _item(example, "event_reminder")
    item["kind"] = kind
    item["id"] = f"assist:{kind}:abc"
    assert _valid(check, _document_with(example, item))
    for field in ("owner_sub", "purpose"):
        broken = copy.deepcopy(item)
        del broken[field]
        assert not _valid(check, _document_with(example, broken)), field


@pytest.mark.parametrize("kind", ASSIST_KINDS)
def test_assist_entries_carry_no_title(
    check: Draft202012Validator, example: dict[str, Any], kind: str
) -> None:
    item = _item(example, kind)
    item["title"] = "Wenn eine Rechnung von Muster GmbH kommt"
    assert not _valid(check, _document_with(example, item))


@pytest.mark.parametrize(
    "purpose", ["", "free text purpose", "Assist.Event", "assist", "a" * 65, "assist.event\n"]
)
def test_purpose_is_an_identifier_not_free_text(
    check: Draft202012Validator, example: dict[str, Any], purpose: str
) -> None:
    item = _item(example, "event_rule")
    item["purpose"] = purpose
    assert not _valid(check, _document_with(example, item))


@pytest.mark.parametrize("kind", ["app", "workflow"])
def test_other_entries_need_title_version_and_sharing_but_no_purpose(
    check: Draft202012Validator, example: dict[str, Any], kind: str
) -> None:
    item = _item(example, kind)
    for field in ("title", "version", "shared_with"):
        broken = copy.deepcopy(item)
        del broken[field]
        assert not _valid(check, _document_with(example, broken)), field
    with_purpose = copy.deepcopy(item)
    with_purpose["purpose"] = "assist.event"
    assert not _valid(check, _document_with(example, with_purpose))


@pytest.mark.parametrize(("kind", "modules"), sorted(KIND_MODULES.items()))
def test_kind_belongs_to_its_modules(
    check: Draft202012Validator, example: dict[str, Any], kind: str, modules: set[str]
) -> None:
    base = _item(example, "event_rule" if kind in ASSIST_KINDS else "workflow")
    for module in ("studio", "flow", "data", "assist"):
        item = copy.deepcopy(base)
        item["kind"] = kind
        item["module"] = module
        item["id"] = f"{module}:{kind}:x1"
        assert _valid(check, _document_with(example, item)) is (module in modules), module


@pytest.mark.parametrize(
    "item_id",
    [
        "studio:workflow:invoice-intake",
        "flow:app:invoice-intake",
        "flow:workflow:",
        "flow:workflow:a/b",
        "flow-workflow-invoice",
        "flow:workflow:" + "x" * 129,
        "flow:workflow:invoice-intake\n",
    ],
)
def test_id_names_module_and_kind(
    check: Draft202012Validator, example: dict[str, Any], item_id: str
) -> None:
    item = _item(example, "workflow")
    item["id"] = item_id
    assert not _valid(check, _document_with(example, item))


@pytest.mark.parametrize("field", ["created_at", "last_used_at", "confirmed_at", "approved_at"])
@pytest.mark.parametrize(
    "value", ["2026-11-20T08:15:00Z", "20.11.2026", "2026-13-01", "2026-1-5", "2026-11-20\n"]
)
def test_days_carry_no_time(
    check: Draft202012Validator, example: dict[str, Any], field: str, value: str
) -> None:
    item = _item(example, "workflow")
    item[field] = value
    assert not _valid(check, _document_with(example, item))


def test_generation_day_carries_no_time(
    check: Draft202012Validator, example: dict[str, Any]
) -> None:
    example["generated_on"] = "2026-11-20T08:15:00Z"
    assert not _valid(check, example)


@pytest.mark.parametrize("value", ["secret", "Personal", "", None])
def test_max_data_class_is_on_the_scale(
    check: Draft202012Validator, example: dict[str, Any], value: object
) -> None:
    item = _item(example, "workflow")
    item["max_data_class"] = value
    assert not _valid(check, _document_with(example, item))


@pytest.mark.parametrize("missing", ["approver_sub", "approved_at"])
def test_approval_names_person_and_day_together(
    check: Draft202012Validator, example: dict[str, Any], missing: str
) -> None:
    item = _item(example, "workflow")
    del item[missing]
    assert not _valid(check, _document_with(example, item))


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("state",), "running"),
        (("flags",), ["deputy_missing", "deputy_missing"]),
        (("flags",), ["stale"]),
        (("shared_with", "persons"), -1),
        (("shared_with", "groups"), ["Buchhaltung Team"]),
        (("catalog_entries", 0, "effect"), "execute"),
        (("catalog_entries", 0, "operations"), ["get document"]),
        (("service_accounts",), [{"name": "svc-flow", "audience": "mcp-x", "secret": "x"}]),
        (("owner_sub",), ""),
        (("deputy_sub",), "x" * 256),
        (("title",), ""),
        (("title",), "x" * 201),
        (("version",), ""),
        (("version",), "4\n"),
        (("owner_sub",), "5b0e8f0a\n"),
        (("catalog_entries", 0, "catalog_id"), "paperless\n"),
    ],
)
def test_item_fields_are_validated(
    check: Draft202012Validator,
    example: dict[str, Any],
    path: tuple[str | int, ...],
    value: object,
) -> None:
    item = _item(example, "workflow")
    parent: Any = item
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = value
    assert not _valid(check, _document_with(example, item))


@pytest.mark.parametrize("field", ["content", "condition", "rows", "token", "description"])
def test_unknown_item_fields_are_rejected(
    check: Draft202012Validator, example: dict[str, Any], field: str
) -> None:
    item = _item(example, "event_rule")
    item[field] = "x"
    assert not _valid(check, _document_with(example, item))


@pytest.mark.parametrize(
    "required",
    [
        "id",
        "kind",
        "module",
        "state",
        "owner_sub",
        "catalog_entries",
        "max_data_class",
        "service_accounts",
        "created_at",
        "flags",
    ],
)
def test_required_item_fields(
    check: Draft202012Validator, example: dict[str, Any], required: str
) -> None:
    item = _item(example, "workflow")
    del item[required]
    assert not _valid(check, _document_with(example, item))


# --- document -------------------------------------------------------------------------


@pytest.mark.parametrize("required", ["format", "generated_on", "sources", "items", "checksum"])
def test_required_document_fields(
    check: Draft202012Validator, example: dict[str, Any], required: str
) -> None:
    del example[required]
    assert not _valid(check, example)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("format", "papaia.inventory/2"),
        ("checksum", "md5:abc"),
        ("checksum", "sha256:" + "A" * 64),
        ("checksum", "sha256:" + "a" * 64 + "\n"),
        ("sources", [{"module": "flow", "status": "down"}]),
        ("sources", [{"module": "crm", "status": "erreichbar"}]),
        ("sources", [{"module": "flow", "status": "erreichbar", "error": "timeout"}]),
        ("extra", True),
    ],
)
def test_document_fields_are_validated(
    check: Draft202012Validator, example: dict[str, Any], field: str, value: object
) -> None:
    example[field] = value
    assert not _valid(check, example)


def test_unreachable_module_is_listed_not_dropped(
    check: Draft202012Validator, example: dict[str, Any]
) -> None:
    example["sources"] = [{"module": "flow", "status": "nicht erreichbar"}]
    example["items"] = []
    assert _valid(check, example)
