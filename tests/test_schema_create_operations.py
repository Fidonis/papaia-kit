"""Create operations: ``resource.id_field`` in exposes.v1 and platform-services.v1.

A create names no existing object, so it is the only operation that may leave
out ``resource.id_field``. Both schemas state the same condition, and every
operation a manifest may declare under exposes.v1 must stay valid when the core
copies it into the catalog (platform-services.v1); otherwise an add-on with a
create tool cannot be installed.
"""

from __future__ import annotations

import copy
import itertools
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator

from tests.conftest import FIXTURES
from tests.schema_helpers import EXAMPLES, SCHEMAS, load_json, validator
from tests.test_schema_exposes import mcp_entry, operation, rest_entry

Json = dict[str, Any]

EXPOSES_SCHEMA: Json = load_json(SCHEMAS / "exposes.v1.schema.json")
SERVICES_SCHEMA: Json = load_json(SCHEMAS / "platform-services.v1.schema.json")
EXPOSES = validator("exposes.v1.schema.json")
SERVICES = validator("platform-services.v1.schema.json")
CATALOG: Json = load_json(EXAMPLES / "platform-services.example.json")
EXAMPLE_MANIFESTS = ("paperless", "flow", "studio", "probe")

CREATE_TOOLS_FIXTURE = FIXTURES / "create-operations" / "paperless-create-tools.yaml"
CREATE_TOOLS = ("upload_document", "create_tag", "create_correspondent")

# Fields of an operation the catalog carries; the core copies exactly these.
CATALOG_FIELDS = frozenset(SERVICES_SCHEMA["$defs"]["Operation"]["properties"])

EFFECTS = ("read", "write", "send", "delete", "check")
RETRIES = ("safe", "idempotent", "at_most_once")
RESOURCES: dict[str, Json | None] = {
    "no resource": None,
    "type only": {"type": "document"},
    "type and id_field": {"type": "document", "id_field": "document_id"},
}


def _paperless_index() -> int:
    return next(i for i, e in enumerate(CATALOG["services"]) if e["id"] == "paperless.documents")


P = _paperless_index()


# --- documents built around one operation ---------------------------------------


def to_catalog(op: Json) -> Json:
    """The catalog operation the core renders from a manifest operation."""
    return {key: copy.deepcopy(value) for key, value in op.items() if key in CATALOG_FIELDS}


def in_manifest(op: Json) -> list[Json]:
    entry = rest_entry() if op["via"] == "rest" else mcp_entry()
    # A service-only entry owes no standard operations, so the operation under
    # test can stand alone.
    entry["identity"] = ["service"]
    entry.pop("standard_operations", None)
    entry["operations"] = [op]
    return [entry]


def in_catalog(op: Json) -> Json:
    catalog = copy.deepcopy(CATALOG)
    catalog["services"][P]["operations"] = [op]
    return catalog


def missing(check: Draft202012Validator, document: Any) -> set[str]:
    """JSON pointers of every field a ``required`` keyword misses, plus other errors."""
    pointers: set[str] = set()
    for error in check.iter_errors(document):
        at = "".join(f"/{part}" for part in error.absolute_path)
        if error.validator == "required" and isinstance(error.instance, dict):
            absent = [name for name in error.validator_value if name not in error.instance]
            pointers.update(f"{at}/{name}" for name in absent)
        else:
            pointers.add(f"{at}: {error.message}")
    return pointers


def manifest_op(effect: str, retry: str, resource: Json | None, via: str = "tools") -> Json:
    extra: Json = {"retry": retry}
    if via == "rest":
        extra.update(via="rest", method="POST", path="/api/v1/documents")
    op = operation("documents_op", effect, **extra)
    op.pop("resource", None)
    if resource is not None:
        op["resource"] = copy.deepcopy(resource)
    return op


# --- the two shapes -------------------------------------------------------------

CREATES = [
    pytest.param("tools", id="tool"),
    pytest.param("rest", id="rest POST"),
]


@pytest.mark.parametrize("via", [p.values[0] for p in CREATES])
def test_create_without_id_field_is_valid_in_both_schemas(via: str) -> None:
    op = manifest_op("write", "at_most_once", {"type": "document"}, via)
    assert missing(EXPOSES, in_manifest(op)) == set()
    assert missing(SERVICES, in_catalog(to_catalog(op))) == set()


@pytest.mark.parametrize("via", ["tools", "rest"])
def test_create_may_still_name_an_id_field(via: str) -> None:
    # A write repeated never automatically may also act on an existing object
    # (add a note to a document); it then names the id as before.
    op = manifest_op("write", "at_most_once", {"type": "document", "id_field": "document_id"}, via)
    assert missing(EXPOSES, in_manifest(op)) == set()
    assert missing(SERVICES, in_catalog(to_catalog(op))) == set()


NOT_CREATES = [
    pytest.param("read", "safe", id="read"),
    pytest.param("write", "idempotent", id="update"),
    pytest.param("write", "safe", id="write repeated freely"),
    pytest.param("delete", "idempotent", id="delete"),
    pytest.param("delete", "at_most_once", id="delete at most once"),
    pytest.param("check", "safe", id="check"),
    pytest.param("send", "at_most_once", id="send"),
]


@pytest.mark.parametrize(("effect", "retry"), NOT_CREATES)
def test_catalog_refuses_other_operations_without_id_field(effect: str, retry: str) -> None:
    op = to_catalog(manifest_op(effect, retry, {"type": "document"}))
    assert missing(SERVICES, in_catalog(op)) == {f"/services/{P}/operations/0/resource/id_field"}


@pytest.mark.parametrize(("effect", "retry"), NOT_CREATES)
def test_manifest_refuses_other_operations_without_id_field(effect: str, retry: str) -> None:
    op = manifest_op(effect, retry, {"type": "document"})
    assert missing(EXPOSES, in_manifest(op)) == {"/0/operations/0/resource/id_field"}


@pytest.mark.parametrize(("effect", "retry"), NOT_CREATES)
def test_other_operations_with_id_field_stay_valid(effect: str, retry: str) -> None:
    op = manifest_op(effect, retry, {"type": "document", "id_field": "document_id"})
    assert missing(EXPOSES, in_manifest(op)) == set()
    assert missing(SERVICES, in_catalog(to_catalog(op))) == set()


def test_resource_still_requires_its_type() -> None:
    op = manifest_op("write", "at_most_once", {"id_field": "document_id"})
    assert "/0/operations/0/resource/type" in missing(EXPOSES, in_manifest(op))
    assert f"/services/{P}/operations/0/resource/type" in missing(
        SERVICES, in_catalog(to_catalog(op))
    )


# --- contract: exposes.v1 operations map to valid catalog operations ------------


def _matrix() -> list[tuple[str, str, str, str]]:
    return list(itertools.product(("tools", "rest"), EFFECTS, RETRIES, RESOURCES))


def test_every_manifest_operation_maps_to_a_valid_catalog_operation() -> None:
    accepted = []
    for via, effect, retry, shape in _matrix():
        op = manifest_op(effect, retry, RESOURCES[shape], via)
        if missing(EXPOSES, in_manifest(op)):
            continue
        accepted.append((via, effect, retry, shape))
        catalog_errors = missing(SERVICES, in_catalog(to_catalog(op)))
        assert catalog_errors == set(), (via, effect, retry, shape, catalog_errors)
    # Not vacuous: creates without id_field are among the accepted operations.
    assert ("tools", "write", "at_most_once", "type only") in accepted
    assert ("rest", "write", "at_most_once", "type only") in accepted


def test_both_schemas_accept_the_same_resource_shapes() -> None:
    # The catalog neither widens nor narrows what a manifest may declare.
    differing = []
    for via, effect, retry, shape in _matrix():
        op = manifest_op(effect, retry, RESOURCES[shape], via)
        manifest_ok = not missing(EXPOSES, in_manifest(op))
        catalog_ok = not missing(SERVICES, in_catalog(to_catalog(op)))
        if manifest_ok != catalog_ok:
            differing.append((via, effect, retry, shape, manifest_ok))
    assert differing == []


def _example_operations() -> list[Any]:
    params = []
    for name in EXAMPLE_MANIFESTS:
        manifest = yaml.safe_load((EXAMPLES / f"{name}.papaia-app.yaml").read_text("utf-8"))
        for entry in manifest["exposes"]:
            for op in entry.get("operations", []):
                params.append(pytest.param(entry["kind"], op, id=f"{name}:{op['name']}"))
    return params


@pytest.mark.parametrize(("kind", "op"), _example_operations())
def test_example_manifest_operations_map_to_valid_catalog_operations(kind: str, op: Json) -> None:
    assert missing(SERVICES, in_catalog(to_catalog(op))) == set(), kind


def _id_field_rule(schema: Json) -> list[Json]:
    return [
        branch
        for branch in schema["$defs"]["Operation"]["allOf"]
        if "id_field" in str(branch.get("else", ""))
    ]


def test_both_schemas_state_the_same_condition_in_json_schema() -> None:
    exposes_rule = _id_field_rule(EXPOSES_SCHEMA)
    services_rule = _id_field_rule(SERVICES_SCHEMA)
    assert len(exposes_rule) == 1
    assert exposes_rule == services_rule
    assert SERVICES_SCHEMA["$defs"]["Operation"]["properties"]["resource"]["required"] == ["type"]
    assert EXPOSES_SCHEMA["$defs"]["Operation"]["properties"]["resource"]["required"] == ["type"]


# --- round trip: the paperless create tools -------------------------------------


def _create_tools() -> list[Json]:
    loaded: Json = yaml.safe_load(CREATE_TOOLS_FIXTURE.read_text(encoding="utf-8"))
    tools: list[Json] = loaded["operations"]
    return tools


def test_fixture_holds_the_three_paperless_create_tools() -> None:
    tools = _create_tools()
    assert tuple(op["name"] for op in tools) == CREATE_TOOLS
    assert all("id_field" not in op["resource"] for op in tools)


@pytest.mark.parametrize("name", CREATE_TOOLS)
def test_paperless_create_tool_validates_under_both_schemas(name: str) -> None:
    (op,) = [op for op in _create_tools() if op["name"] == name]
    assert missing(EXPOSES, in_manifest(op)) == set()
    assert missing(SERVICES, in_catalog(to_catalog(op))) == set()


def test_paperless_create_tools_together_in_one_entry_and_catalog() -> None:
    tools = _create_tools()
    entry = mcp_entry()
    entry["operations"] = [*entry["operations"], *copy.deepcopy(tools)]
    assert missing(EXPOSES, [entry]) == set()
    catalog = copy.deepcopy(CATALOG)
    catalog["services"][P]["operations"].extend(to_catalog(op) for op in tools)
    assert missing(SERVICES, catalog) == set()


# --- golden examples ------------------------------------------------------------


def _resources(operations: list[Json]) -> dict[str, Json]:
    return {op["name"]: op["resource"] for op in operations if "resource" in op}


def test_example_catalog_shows_both_resource_shapes() -> None:
    resources = _resources(CATALOG["services"][P]["operations"])
    assert resources["add_note"] == {"type": "document", "id_field": "document_id"}
    assert resources["upload_document"] == {"type": "document"}
    assert missing(SERVICES, CATALOG) == set()


def test_example_manifest_shows_both_resource_shapes() -> None:
    manifest = yaml.safe_load((EXAMPLES / "paperless.papaia-app.yaml").read_text("utf-8"))
    resources = _resources([op for e in manifest["exposes"] for op in e.get("operations", [])])
    assert "id_field" in resources["add_note"]
    assert resources["upload_document"] == {"type": "document"}
