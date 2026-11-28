"""Positive and negative vectors for platform-groups.v1 (group list platform/groups.json)."""

from __future__ import annotations

from typing import Any

import pytest

from tests.schema_helpers import (
    DROP,
    EXAMPLES,
    SCHEMAS,
    KeyPath,
    errors,
    load_json,
    mutate,
    unguarded_end_anchors,
    walk_object_schemas,
)
from tests.schema_helpers import validator as make_validator

SCHEMA_FILE = "platform-groups.v1.schema.json"
CHECK = make_validator(SCHEMA_FILE)
EXAMPLE: dict[str, Any] = load_json(EXAMPLES / "platform-groups.example.json")
G = ("groups", 0)

# MN-11: the file carries exactly these fields per group, nothing about members.
GROUP_FIELDS = {"id", "path", "display_name", "technical"}


def test_schema_is_valid_2020_12_with_matching_id() -> None:
    schema = load_json(SCHEMAS / SCHEMA_FILE)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"].endswith("/" + SCHEMA_FILE)


def test_example_is_valid() -> None:
    assert errors(CHECK, EXAMPLE) == []


def test_group_carries_exactly_the_allowed_fields() -> None:
    schema = load_json(SCHEMAS / SCHEMA_FILE)
    group = schema["$defs"]["Group"]
    assert set(group["properties"]) == GROUP_FIELDS
    assert set(group["required"]) == GROUP_FIELDS


def test_every_pattern_rejects_a_trailing_newline() -> None:
    assert list(unguarded_end_anchors(load_json(SCHEMAS / SCHEMA_FILE))) == []


def test_every_object_rejects_unknown_fields() -> None:
    schema = load_json(SCHEMAS / SCHEMA_FILE)
    open_objects = [
        where
        for where, node in walk_object_schemas(schema)
        if node.get("additionalProperties") is not False
    ]
    assert open_objects == []


VALID: list[tuple[str, KeyPath, object]] = [
    ("empty group list", ("groups",), []),
    ("technical group", (*G, "technical"), True),
    ("nested path", (*G, "path"), "/vertrieb/sued/team 1"),
    ("uuid id", (*G, "id"), "3f2c9a6e-0b7d-4c1e-9a55-2d4f6e8b1c03"),
    ("umlauts in display name", (*G, "display_name", "de"), "Geschäftsführung"),
]


@pytest.mark.parametrize(("label", "path", "value"), VALID, ids=[v[0] for v in VALID])
def test_valid_variants(label: str, path: KeyPath, value: object) -> None:
    assert errors(CHECK, mutate(EXAMPLE, path, value)) == [], label


MEMBERS = [{"sub": "4c0a9e7e", "username": "anna"}]

INVALID: list[tuple[str, KeyPath, object]] = [
    ("id with trailing newline", (*G, "id"), "vertrieb\n"),
    # no member data, no personal data (RE-14, MN-11)
    ("group with member list", (*G, "members"), MEMBERS),
    ("group with member count", (*G, "member_count"), 12),
    ("group with sub groups", (*G, "subGroups"), [{"id": "x", "path": "/a/b"}]),
    ("group with attributes", (*G, "attributes"), {"papaia.technical": ["true"]}),
    ("group with realm roles", (*G, "realmRoles"), ["studio-member"]),
    ("top-level member list", ("members",), MEMBERS),
    ("top-level unknown field", ("users",), []),
    # format and envelope
    ("wrong format", ("format",), "papaia.platform-groups/2"),
    ("missing format", ("format",), DROP),
    ("missing generated_at", ("generated_at",), DROP),
    ("generated_at not a timestamp", ("generated_at",), "2026-11-20"),
    ("missing groups", ("groups",), DROP),
    ("groups not a list", ("groups",), {"vertrieb": {}}),
    # fields
    ("missing id", (*G, "id"), DROP),
    ("empty id", (*G, "id"), ""),
    ("id with slash", (*G, "id"), "a/b"),
    ("missing path", (*G, "path"), DROP),
    ("path without leading slash", (*G, "path"), "vertrieb"),
    ("path with empty segment", (*G, "path"), "/vertrieb//sued"),
    ("path with control character", (*G, "path"), "/vertrieb\n"),
    ("path too long", (*G, "path"), "/" + "a" * 1024),
    ("missing display name", (*G, "display_name"), DROP),
    ("display name as plain string", (*G, "display_name"), "Vertrieb"),
    ("display name missing de", (*G, "display_name", "de"), DROP),
    ("display name missing en", (*G, "display_name", "en"), DROP),
    ("display name empty", (*G, "display_name", "de"), ""),
    ("display name too long", (*G, "display_name", "en"), "x" * 201),
    ("display name unknown language", (*G, "display_name", "fr"), "Ventes"),
    ("missing technical", (*G, "technical"), DROP),
    ("technical as string", (*G, "technical"), "true"),
]


@pytest.mark.parametrize(("label", "path", "value"), INVALID, ids=[v[0] for v in INVALID])
def test_invalid_variants(label: str, path: KeyPath, value: object) -> None:
    assert errors(CHECK, mutate(EXAMPLE, path, value)) != [], label


def test_group_list_is_bounded() -> None:
    group = EXAMPLE["groups"][0]
    too_many = [{**group, "id": f"g{i}"} for i in range(5001)]
    assert errors(CHECK, mutate(EXAMPLE, ("groups",), too_many)) != []
