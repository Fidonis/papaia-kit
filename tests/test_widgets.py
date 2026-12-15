"""Widgets of catalog entries (contract/exposes.md "Widgets", decision record 0001).

The shared vectors ``contract/vectors/widgets.json`` run against the schema
``exposes.v1`` and the manifest check ``widgets``; the rendered form is checked
against ``platform-services.v1``.
"""

from __future__ import annotations

import copy
import re
from typing import Any

import pytest
import yaml

from papaia_kit.conformance import check_manifest_documents
from tests.conftest import REPO_ROOT
from tests.schema_helpers import EXAMPLES, errors, load_json, validator

Json = dict[str, Any]

VECTORS: Json = load_json(REPO_ROOT / "contract" / "vectors" / "widgets.json")
EXPOSES = validator("exposes.v1.schema.json")
CATALOG = validator("platform-services.v1.schema.json")
CATALOG_EXAMPLE: Json = load_json(EXAMPLES / "platform-services.example.json")


def _document(vector: Json) -> Json:
    document: Json = copy.deepcopy(VECTORS["base"])
    entry: Json = document["exposes"][vector.get("entry_index", 0)]
    for other in document["exposes"]:
        other.pop("widgets", None)
    entry["widgets"] = copy.deepcopy(vector["widgets"])
    for key, value in vector.get("entry", {}).items():
        if value is None:
            entry.pop(key, None)
        else:
            entry[key] = value
    return document


def _places(document: Json) -> list[str]:
    result = check_manifest_documents([("m.yaml", document)])
    (case,) = [c for c in result.cases if c.name == "widgets"]
    return [failure.split(": ", 1)[0] for failure in case.failures]


CASES = VECTORS["cases"]


def test_vectors_name_their_format() -> None:
    assert VECTORS["format"] == "papaia.vectors.widgets/1"
    names = [case["name"] for case in CASES]
    assert len(names) == len(set(names))


@pytest.mark.parametrize("vector", CASES, ids=[case["name"] for case in CASES])
def test_vector_against_the_schema(vector: Json) -> None:
    found = errors(EXPOSES, _document(vector)["exposes"])
    assert (found == []) is vector["schema"], found


@pytest.mark.parametrize(
    "vector", [c for c in CASES if c["schema"]], ids=[c["name"] for c in CASES if c["schema"]]
)
def test_vector_against_the_manifest_check(vector: Json) -> None:
    assert _places(_document(vector)) == vector["places"]


def test_valid_vectors_pass_every_other_check() -> None:
    for vector in CASES:
        if not vector["schema"] or vector["places"]:
            continue
        result = check_manifest_documents([("m.yaml", _document(vector))])
        failed = [(c.name, c.failures) for c in result.cases if not c.ok]
        # The vectors' module `archive` is fictitious: the register lists none of
        # its roles, so the check `names` reports them and nothing else fails.
        assert [name for name, _ in failed] in ([], ["names"]), (vector["name"], failed)
        for _, failures in failed:
            assert all(
                re.search(r"'archive-(member|admin)' is not a registered role$", f)
                for f in failures
            ), (vector["name"], failures)


def test_message_names_the_operation_effect() -> None:
    (vector,) = [c for c in CASES if c["name"] == "operation that writes"]
    result = check_manifest_documents([("m.yaml", _document(vector))])
    (case,) = [c for c in result.cases if c.name == "widgets"]
    assert case.failures == (
        "exposes/0/widgets/0/operation: 'upload_document' has effect 'write'; a widget reads only",
    )


def test_input_failure_names_the_keyword_not_the_value() -> None:
    (vector,) = [c for c in CASES if c["name"] == "input argument of the wrong type"]
    result = check_manifest_documents([("m.yaml", _document(vector))])
    (case,) = [c for c in result.cases if c.name == "widgets"]
    assert case.failures == (
        "exposes/0/widgets/0/input/page_size: does not fit input_schema (type)",
    )


def test_input_is_not_checked_against_a_broken_input_schema() -> None:
    (vector,) = [c for c in CASES if c["name"] == "list widget with every field"]
    document = _document(vector)
    document["exposes"][0]["operations"][0]["input_schema"]["properties"]["query"] = {
        "type": "no-such-type"
    }
    result = check_manifest_documents([("m.yaml", document)])
    failed = {c.name for c in result.cases if not c.ok}
    assert "schema" in failed
    assert "widgets" not in failed


def test_widget_roles_go_through_the_naming_register() -> None:
    (vector,) = [c for c in CASES if c["name"] == "list widget with every field"]
    document = _document(vector)
    document["exposes"][0]["widgets"][0]["visible_for_roles"] = ["papaia-flow-console"]
    result = check_manifest_documents([("m.yaml", document)])
    names = [f for c in result.cases if c.name == "names" for f in c.failures]
    assert any(f.startswith("exposes/0/widgets/0/visible_for_roles/0: ") for f in names), names


def test_paperless_example_declares_a_widget() -> None:
    manifest = yaml.safe_load((EXAMPLES / "paperless.papaia-app.yaml").read_text(encoding="utf-8"))
    (entry,) = [e for e in manifest["exposes"] if "widgets" in e]
    assert entry["kind"] == "mcp"
    assert [w["operation"] for w in entry["widgets"]] == ["search_documents"]
    assert _places(manifest) == []


# --- rendered catalog -------------------------------------------------------------


def _rendered() -> Json:
    """The example catalog with one rendered widget on its mcp entry."""
    catalog: Json = copy.deepcopy(CATALOG_EXAMPLE)
    entry = next(e for e in catalog["services"] if e["id"] == "paperless.documents")
    entry["widgets"] = [
        {
            "id": "inbox",
            "title": {"de": "Neu im Posteingang", "en": "New in the inbox"},
            "operation": "search_documents",
            "input": {"query": "tag:inbox"},
            "content_type": "list",
            "refresh": 300,
            "visible_for_roles": ["paperless-reader"],
            "link_target": {
                "module": "paperless",
                "target": "documents",
                "item_target": "document",
            },
        }
    ]
    return catalog


def _widget(catalog: Json) -> Json:
    entry = next(e for e in catalog["services"] if e["id"] == "paperless.documents")
    widget: Json = entry["widgets"][0]
    return widget


def test_rendered_widget_is_valid_in_the_catalog() -> None:
    assert errors(CATALOG, _rendered()) == []


@pytest.mark.parametrize("field", ["input", "refresh", "title", "visible_for_roles"])
def test_catalog_requires_the_filled_defaults(field: str) -> None:
    catalog = _rendered()
    del _widget(catalog)[field]
    assert errors(CATALOG, catalog)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("refresh", 59),
        ("refresh", 86401),
        ("content_type", "html"),
        ("title", {"en": "New in the inbox"}),
        ("visible_for_roles", []),
        ("link_target", {"module": "paperless", "target": "documents", "url": "/x"}),
        ("url", "https://example.org"),
    ],
)
def test_catalog_rejects_a_bad_widget(field: str, value: object) -> None:
    catalog = _rendered()
    _widget(catalog)[field] = value
    assert errors(CATALOG, catalog)


@pytest.mark.parametrize("kind", ["ui", "me"])
def test_catalog_rejects_widgets_on_ui_and_me_entries(kind: str) -> None:
    catalog = _rendered()
    entry = next(e for e in catalog["services"] if e["id"] == "paperless.documents")
    entry["kind"] = kind
    assert errors(CATALOG, catalog)


def test_widget_field_is_documented_in_both_contracts() -> None:
    exposes = (REPO_ROOT / "contract" / "exposes.md").read_text(encoding="utf-8")
    services = (REPO_ROOT / "contract" / "platform-services.md").read_text(encoding="utf-8")
    for field in ("operation", "input", "content_type", "refresh", "link_target"):
        assert f"`{field}`" in exposes
        assert f"`{field}`" in services
    assert re.search(r"^## Widgets$", exposes, re.MULTILINE)
    assert re.search(r"^### 2\.8 Widgets", services, re.MULTILINE)
