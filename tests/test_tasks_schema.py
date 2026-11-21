"""Schema ``task-item.v1`` and the response readers of ``papaia_kit.tasks``."""

from __future__ import annotations

import copy
import json
import re
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

from papaia_kit.tasks import (
    FORMAT,
    TaskContractError,
    parse_summary,
    parse_task_list,
    validate_task_item,
)
from tests.conftest import REPO_ROOT

SCHEMA_PATH = REPO_ROOT / "schemas" / "task-item.v1.schema.json"
SCHEMA: dict[str, Any] = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

# The shape Flow serves today (ADR 0071 of the Flow repository).
FLOW_ITEM: dict[str, Any] = {
    "format": "papaia.task-item/1",
    "id": "flow:release:7:data_owner",
    "source": "flow",
    "kind": "release_slot",
    "title": {
        "de": "Version von „Rechnungseingang“ freigeben (Datenverantwortung)",
        "en": "Approve the version of “Rechnungseingang” (data owner)",
    },
    "subject": "Rechnungseingang",
    "folder": "Finanzen",
    "href": "/tasks/releases/7?slot=data_owner",
    "created_at": "2026-11-20T08:00:00.123456+00:00",
    "due_at": "2026-11-24T17:00:00Z",
    "risk_level": "H",
    "ref": {"release_id": 7, "slot": "data_owner", "environment": "production"},
    "decide": {"where": "flow", "max_age_s": 300, "one_click": False},
}

STUDIO_ITEM: dict[str, Any] = {
    "format": "papaia.task-item/1",
    "id": "studio:review:19",
    "source": "studio",
    "kind": "app_review",
    "title": {"de": "App „Urlaubsantrag“ prüfen", "en": "Review the app “Urlaubsantrag”"},
    "href": "/reviews/19",
    "open_in": {"module": "studio", "target": "task", "id": "19"},
    "app_ref": "app-urlaub",
    "due_at": None,
}

MINIMAL: dict[str, Any] = {
    "format": "papaia.task-item/1",
    "id": "data:kpi-review:3",
    "source": "data",
    "kind": "kpi_review",
    "title": {"de": "Kennzahl prüfen", "en": "Review a key figure"},
    "href": "/kpis/3/review",
    "due_at": None,
}


def _validator(ref: str = "") -> Draft202012Validator:
    """Validator for the root (an item) or for a definition such as ``#/$defs/list``."""
    Draft202012Validator.check_schema(SCHEMA)
    registry: Registry[Any] = Registry().with_resource(
        SCHEMA["$id"], Resource.from_contents(SCHEMA)
    )
    schema = {"$ref": SCHEMA["$id"] + ref}
    return Draft202012Validator(schema, registry=registry, format_checker=FormatChecker())


def _with(item: dict[str, Any], **changes: Any) -> dict[str, Any]:
    result = copy.deepcopy(item)
    for key, value in changes.items():
        if value is _DROP:
            del result[key]
        else:
            result[key] = value
    return result


_DROP = object()


def test_schema_names_its_file_and_has_a_changelog_entry() -> None:
    assert SCHEMA["$id"].endswith("/" + SCHEMA_PATH.name)
    changelog = (REPO_ROOT / "schemas" / "CHANGELOG.md").read_text(encoding="utf-8")
    version = re.escape(SCHEMA["x-papaia-schema-version"])
    assert re.search(rf"^## task-item\.v1 {version} ", changelog, re.MULTILINE)
    assert SCHEMA["properties"]["format"]["const"] == FORMAT


@pytest.mark.parametrize("item", [FLOW_ITEM, STUDIO_ITEM, MINIMAL], ids=["flow", "studio", "min"])
def test_items_of_every_source_are_valid(item: dict[str, Any]) -> None:
    assert list(_validator().iter_errors(item)) == []
    validate_task_item(item)


@pytest.mark.parametrize(
    ("name", "item"),
    [
        ("unknown field", _with(MINIMAL, body="Bitte den Vertrag mit Kunde X prüfen")),
        ("run input", _with(FLOW_ITEM, input={"amount": 1200})),
        ("approve link", _with(FLOW_ITEM, approve_url="https://flow.example.org/approve?t=1")),
        ("wrong format", _with(MINIMAL, format="papaia.task-item/2")),
        ("no id", _with(MINIMAL, id=_DROP)),
        ("no source", _with(MINIMAL, source=_DROP)),
        ("no title", _with(MINIMAL, title=_DROP)),
        ("no href", _with(MINIMAL, href=_DROP)),
        ("no due_at", _with(MINIMAL, due_at=_DROP)),
        ("title in one language", _with(MINIMAL, title={"de": "Prüfen"})),
        ("title too long", _with(MINIMAL, title={"de": "x" * 201, "en": "x"})),
        ("title with line break", _with(MINIMAL, title={"de": "a\nb", "en": "a"})),
        ("absolute href", _with(MINIMAL, href="https://evil.example.org/x")),
        ("protocol-relative href", _with(MINIMAL, href="//evil.example.org/x")),
        ("javascript href", _with(MINIMAL, href="javascript:alert(1)")),
        ("href with fragment", _with(MINIMAL, href="/kpis/3#x")),
        ("due without offset", _with(MINIMAL, due_at="2026-11-24T17:00:00")),
        ("due as date", _with(MINIMAL, due_at="2026-11-24")),
        (
            "one-click decision",
            _with(FLOW_ITEM, decide={"where": "flow", "max_age_s": 0, "one_click": True}),
        ),
        ("ref with content", _with(FLOW_ITEM, ref={"note": "Kunde X hat angerufen"})),
        ("nested ref", _with(FLOW_ITEM, ref={"run": {"input": 1}})),
        (
            "unknown open_in field",
            _with(
                STUDIO_ITEM, open_in={"module": "studio", "target": "task", "id": "1", "data": "x"}
            ),
        ),
        ("risk level", _with(FLOW_ITEM, risk_level="X")),
        ("source with capitals", _with(MINIMAL, source="Flow")),
    ],
)
def test_items_beyond_the_contract_are_rejected(name: str, item: dict[str, Any]) -> None:
    assert not _validator().is_valid(item), name
    with pytest.raises(TaskContractError):
        validate_task_item(item)


# The schema pattern checks only the digit shape and the installed validator has
# no RFC 3339 checker, so these pass the schema and must be caught by the kit.
NOT_AN_INSTANT = [
    "2026-02-30T10:00:00Z",
    "2026-13-01T10:00:00Z",
    "2026-01-01T25:00:00Z",
    "2026-01-01T10:60:00Z",
    "2026-12-31T23:59:60Z",
    "2026-01-01T10:00:00+99:00",
    "2026-01-01T10:00:00+05:75",
    "0000-01-01T00:00:00Z",
    "9999-12-31T23:00:00-05:00",
    "0001-01-01T00:30:00+01:00",
]


@pytest.mark.parametrize("field", ["due_at", "created_at"])
@pytest.mark.parametrize("value", NOT_AN_INSTANT)
def test_timestamps_must_be_real_instants(field: str, value: str) -> None:
    item = _with(MINIMAL, **{field: value})
    with pytest.raises(TaskContractError, match=f"{field}: not a valid timestamp") as caught:
        validate_task_item(item)
    assert value not in str(caught.value)
    body = json.dumps({"format": FORMAT, "tasks": [MINIMAL, _with(item, id="data:x:2")]})
    with pytest.raises(TaskContractError, match=f"tasks/1/{field}: not a valid timestamp"):
        parse_task_list(body.encode(), source="data")


@pytest.mark.parametrize(
    "value",
    ["2026-11-24T17:00:00Z", "2026-11-24T17:00:00.123456789+23:59", "2028-02-29T00:00:00-12:00"],
)
def test_valid_timestamps_with_any_offset_are_accepted(value: str) -> None:
    validate_task_item(_with(MINIMAL, due_at=value, created_at=value))


def test_list_and_summary_definitions() -> None:
    lists = _validator("#/$defs/list")
    assert lists.is_valid({"format": FORMAT, "tasks": [FLOW_ITEM, MINIMAL]})
    assert not lists.is_valid({"format": FORMAT, "tasks": [MINIMAL], "next": "x"})
    assert not lists.is_valid({"tasks": []})
    summary = _validator("#/$defs/summary")
    assert summary.is_valid({"open": 3, "overdue": 1, "revision": "r-17"})
    assert not summary.is_valid({"open": 3, "overdue": 1})
    assert not summary.is_valid({"open": -1, "overdue": 0, "revision": "r"})
    assert not summary.is_valid({"open": 1, "overdue": 0, "revision": "r", "tasks": []})


def test_parse_task_list_checks_the_source_and_returns_items() -> None:
    body = json.dumps({"format": FORMAT, "tasks": [FLOW_ITEM]}).encode()
    (item,) = parse_task_list(body, source="flow")
    assert item["id"] == FLOW_ITEM["id"]
    with pytest.raises(TaskContractError, match="source"):
        parse_task_list(body, source="studio")


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"[]",
        b"not json",
        b'{"format": "papaia.task-item/1", "tasks": [], "tasks": []}',
        b'{"format": "papaia.task-item/1", "tasks": [NaN]}',
        "﻿{}".encode(),
        b"\xff\xfe",
    ],
)
def test_parse_task_list_refuses_malformed_bodies(body: bytes) -> None:
    with pytest.raises(TaskContractError):
        parse_task_list(body, source="flow")


def test_parse_task_list_refuses_duplicate_ids() -> None:
    body = json.dumps({"format": FORMAT, "tasks": [MINIMAL, MINIMAL]}).encode()
    with pytest.raises(TaskContractError, match="duplicate"):
        parse_task_list(body, source="data")


def test_contract_errors_never_echo_values() -> None:
    secret_title = "Gehalt von Erika Mustermann"
    item = _with(MINIMAL, title={"de": secret_title, "en": "x" * 300})
    body = json.dumps({"format": FORMAT, "tasks": [item]}).encode()
    with pytest.raises(TaskContractError) as caught:
        parse_task_list(body, source="data")
    assert secret_title not in str(caught.value)
    assert "x" * 50 not in str(caught.value)


def test_parse_summary() -> None:
    summary = parse_summary(b'{"open": 3, "overdue": 1, "revision": "r-17"}')
    assert (summary.open, summary.overdue, summary.revision) == (3, 1, "r-17")
    for body in (
        b'{"open": 1, "overdue": 2, "revision": "r"}',  # more overdue than open
        b'{"open": 1.0, "overdue": 0, "revision": "r"}',
        b'{"open": true, "overdue": 0, "revision": "r"}',
        b'{"open": 1, "overdue": 0, "revision": "r", "extra": 1}',
    ):
        with pytest.raises(TaskContractError):
            parse_summary(body)
