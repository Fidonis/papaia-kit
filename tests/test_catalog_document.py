"""Checks the catalog reader applies to services.json and groups.json before any use."""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from papaia_kit.catalog import (
    MAX_BYTES,
    CatalogError,
    State,
    content_hash,
    parse_groups,
    parse_services,
)
from tests.schema_helpers import EXAMPLES, load_json

SERVICES: dict[str, Any] = load_json(EXAMPLES / "platform-services.example.json")
GROUPS: dict[str, Any] = load_json(EXAMPLES / "platform-groups.example.json")


def _bytes(document: Any) -> bytes:
    return json.dumps(document, ensure_ascii=False).encode("utf-8")


def _rehash(document: dict[str, Any]) -> dict[str, Any]:
    for entry in document["services"]:
        entry["content_hash"] = content_hash(entry)
    return document


def _problems(data: bytes) -> tuple[str, ...]:
    with pytest.raises(CatalogError) as caught:
        parse_services(data)
    return caught.value.problems


def test_example_catalog_parses() -> None:
    catalog = parse_services(_bytes(SERVICES))
    assert catalog.generated_at == SERVICES["generated_at"]
    assert list(catalog.entries) == [e["id"] for e in SERVICES["services"]]
    assert catalog.digest.startswith("sha256:")
    data = catalog.entries["data"]
    assert data.state is State.STOPPED
    assert data.kind == "ui"
    assert catalog.entries["paperless.documents"].state is State.RUNNING
    assert catalog.surface("flow") is not None
    assert catalog.surface("flow").entry_id == "flow.console"  # type: ignore[union-attr]
    assert catalog.branding is not None
    assert catalog.branding["name"] == "Beispiel GmbH"


def test_parsed_catalog_is_immutable() -> None:
    catalog = parse_services(_bytes(SERVICES))
    entry = catalog.entries["paperless.documents"]
    with pytest.raises(TypeError):
        entry.data["version"] = "x"  # type: ignore[index]
    with pytest.raises(TypeError):
        catalog.entries["new"] = entry  # type: ignore[index]
    assert isinstance(entry.data["operations"], tuple)
    with pytest.raises(AttributeError):
        catalog.data["services"].append(1)


def test_digest_covers_the_file_bytes() -> None:
    a = parse_services(_bytes(SERVICES))
    b = parse_services(json.dumps(SERVICES, indent=2).encode())
    assert a.digest != b.digest
    assert a.entries["probe.echo"].content_hash == b.entries["probe.echo"].content_hash


@pytest.mark.parametrize(
    ("data", "problem"),
    [
        (b"", "not JSON"),
        (b"{", "not JSON"),
        (b"\xff\xfe{}", "not UTF-8"),
        (b'{"a": NaN}', "not JSON"),
        (b'{"a": Infinity}', "not JSON"),
        (b'{"format": "a", "format": "b"}', "duplicate member name"),
        (b'{"a": 1e400}', "number out of range"),
        (b'{"a": -1e400}', "number out of range"),
        (b'{"a": 1' + b"0" * 5000 + b"}", "number out of range"),
        (b"[]", "(root): fails type"),
        (b"{}", "(root): fails required"),
    ],
)
def test_malformed_files(data: bytes, problem: str) -> None:
    assert any(problem in p for p in _problems(data))


def test_duplicate_member_name_is_not_echoed() -> None:
    data = b'{"format": "a", "secret-member-name": 1, "secret-member-name": 2}'
    assert _problems(data) == ("file: duplicate member name",)


def _with_operation_input_schema(input_schema: str) -> bytes:
    """The example catalog with one operation's input schema replaced by raw JSON text."""
    document = copy.deepcopy(SERVICES)
    entry = next(e for e in document["services"] if e.get("operations"))
    entry["operations"][0]["input_schema"] = {"type": "object", "maximum": "@@MARK@@"}
    text = _bytes(document).decode("utf-8")
    return text.replace('"@@MARK@@"', input_schema).encode("utf-8")


def test_overflow_number_is_rejected_while_loading() -> None:
    assert _problems(_with_operation_input_schema("1e400")) == ("file: number out of range",)


def test_entry_without_canonical_form_is_invalid() -> None:
    # 2**53 + 1: valid JSON and schema, but a double cannot hold it (RFC 8785, I-JSON).
    document = copy.deepcopy(SERVICES)
    index, entry = next((i, e) for i, e in enumerate(document["services"]) if e.get("operations"))
    problems = _problems(_with_operation_input_schema(str(2**53 + 1)))
    assert problems == (f"services/{index}/content_hash: entry has no canonical form",)
    assert entry["id"] not in str(problems)


def test_lone_surrogate_is_invalid_without_echoing_the_value() -> None:
    document = copy.deepcopy(SERVICES)
    document["services"][1]["title"]["de"] = "@@MARK@@"
    text = _bytes(document).decode("utf-8").replace("@@MARK@@", "Ch\\ud800at")
    problems = _problems(text.encode("utf-8"))
    assert problems == ("services/1/content_hash: entry has no canonical form",)
    assert "Ch" not in str(problems)


@pytest.mark.parametrize("depth", [65, 200_000])
def test_deep_nesting_is_rejected(depth: int) -> None:
    data = b'{"format": ' + b"[" * depth + b"]" * depth + b"}"
    assert len(data) <= MAX_BYTES
    assert _problems(data) == ("file: nesting too deep",)


def test_nesting_up_to_the_limit_reaches_the_schema() -> None:
    data = b'{"format": ' + b"[" * 63 + b"]" * 63 + b"}"
    assert "file: nesting too deep" not in _problems(data)


def test_size_limit() -> None:
    padded = _bytes(SERVICES) + b" " * (MAX_BYTES + 1 - len(_bytes(SERVICES)))
    assert len(padded) == MAX_BYTES + 1
    assert _problems(padded) == (f"file: larger than {MAX_BYTES} bytes",)
    exact = _bytes(SERVICES) + b" " * (MAX_BYTES - len(_bytes(SERVICES)))
    parse_services(exact)


def test_unknown_field_is_rejected_without_echoing_the_value() -> None:
    document = copy.deepcopy(SERVICES)
    document["services"][0]["remark"] = "value-that-must-not-be-logged"
    problems = _problems(_bytes(_rehash(document)))
    assert problems == ("services/0: fails additionalProperties",)
    assert "value-that-must-not-be-logged" not in str(problems)


def test_content_hash_must_match_the_entry() -> None:
    document = copy.deepcopy(SERVICES)
    document["services"][2]["version"] = "9.9.9"
    assert _problems(_bytes(document)) == ("services/2/content_hash: does not match the entry",)
    parse_services(_bytes(_rehash(document)))


def test_duplicate_entry_id() -> None:
    document = copy.deepcopy(SERVICES)
    document["services"].append(copy.deepcopy(document["services"][0]))
    index = len(document["services"]) - 1
    assert _problems(_bytes(document)) == (f"services/{index}/id: duplicate entry id",)


def test_duplicate_switcher_id_across_entries() -> None:
    document = copy.deepcopy(SERVICES)
    studio = next(e for e in document["services"] if e["id"] == "studio")
    clone = copy.deepcopy(studio)
    clone["id"] = "studio-copy"
    document["services"].append(clone)
    index = len(document["services"]) - 1
    assert _problems(_bytes(_rehash(document))) == (
        f"services/{index}/ui/0/id: duplicate switcher id",
    )


def test_schema_conditionals_apply() -> None:
    document = copy.deepcopy(SERVICES)
    data = next(e for e in document["services"] if e["id"] == "data")
    del data["state"]
    problems = _problems(_bytes(_rehash(document)))
    assert any(p.endswith("fails required") for p in problems)


def test_problem_list_is_bounded() -> None:
    document = copy.deepcopy(SERVICES)
    for entry in document["services"]:
        entry["unknown_a"] = 1
        entry["version"] = ""
        entry["trust"] = "root"
    assert len(_problems(_bytes(document))) == 20


def test_input_must_be_bytes() -> None:
    with pytest.raises(TypeError):
        parse_services(json.dumps(SERVICES))  # type: ignore[arg-type]


def test_groups_parse_and_offer_only_non_technical() -> None:
    groups = parse_groups(_bytes(GROUPS))
    assert [g.path for g in groups.groups] == [
        "/vertrieb",
        "/vertrieb/sued",
        "/buendel/studio-autorin",
    ]
    assert [g.path for g in groups.offerable()] == ["/vertrieb", "/vertrieb/sued"]
    assert groups.generated_at == GROUPS["generated_at"]


def test_groups_with_duplicate_id_are_rejected() -> None:
    document = copy.deepcopy(GROUPS)
    clone = copy.deepcopy(document["groups"][0])
    clone["path"] = "/other"
    document["groups"].append(clone)
    with pytest.raises(CatalogError) as caught:
        parse_groups(_bytes(document))
    assert caught.value.problems == ("groups/3/id: duplicate group id",)


def test_groups_with_member_list_are_rejected() -> None:
    document = copy.deepcopy(GROUPS)
    document["groups"][0]["members"] = ["someone"]
    with pytest.raises(CatalogError) as caught:
        parse_groups(_bytes(document))
    assert caught.value.problems == ("groups/0: fails additionalProperties",)


def test_services_file_is_not_a_groups_file() -> None:
    with pytest.raises(CatalogError):
        parse_groups(_bytes(SERVICES))
    with pytest.raises(CatalogError):
        parse_services(_bytes(GROUPS))


def _lowered(kind: str, declared: str) -> dict[str, Any]:
    document = copy.deepcopy(SERVICES)
    entry = next(e for e in document["services"] if e.get(kind))
    entry[kind][0]["data_class_max"] = "internal"
    entry[kind][0]["data_class_declared"] = declared
    return document


def _place(document: dict[str, Any], kind: str) -> str:
    index = next(i for i, e in enumerate(document["services"]) if e.get(kind))
    return f"services/{index}/{kind}/0/data_class_declared"


@pytest.mark.parametrize("kind", ["operations", "events"])
def test_a_class_lowered_by_the_operator_is_read(kind: str) -> None:
    document = _rehash(_lowered(kind, "professional_secret"))
    catalog = parse_services(_bytes(document))
    entry_id = next(e["id"] for e in document["services"] if e.get(kind))
    item = catalog.entries[entry_id].data[kind][0]
    assert (item["data_class_max"], item["data_class_declared"]) == (
        "internal",
        "professional_secret",
    )


@pytest.mark.parametrize("kind", ["operations", "events"])
@pytest.mark.parametrize("declared", ["internal", "public"])
def test_a_declared_class_not_above_the_effective_one_is_refused(kind: str, declared: str) -> None:
    # An operator only ever lowers a class; equal or lower is no ceiling but a raise.
    document = _rehash(_lowered(kind, declared))
    assert _problems(_bytes(document)) == (
        f"{_place(document, kind)}: not higher than data_class_max",
    )
