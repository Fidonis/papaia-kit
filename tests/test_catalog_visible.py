"""visible_modules, link_state and approval state against the shared vectors."""

from __future__ import annotations

import json
from typing import Any

import pytest

from papaia_kit.catalog import (
    REMOVED_ERROR_CLASS,
    REMOVED_ERROR_CODE,
    ApprovalState,
    EntryRemovedError,
    LinkState,
    approval_state,
    link_state,
    parse_services,
    require_entry,
    visible_modules,
)
from papaia_kit.errors import class_for_code
from tests.conftest import REPO_ROOT
from tests.schema_helpers import EXAMPLES, load_json

VECTORS: dict[str, Any] = load_json(REPO_ROOT / "contract" / "vectors" / "visible_modules.json")
CATALOG = parse_services(json.dumps(VECTORS["catalog"]).encode())
EXAMPLE = parse_services((EXAMPLES / "platform-services.example.json").read_bytes())


def test_vectors_format() -> None:
    assert VECTORS["format"] == "papaia.vectors.visible-modules/1"
    names = [c["name"] for c in VECTORS["visible"] + VECTORS["links"]]
    assert len(names) == len(set(names))
    assert "stopped entry yields locked link" in names


@pytest.mark.parametrize("case", VECTORS["visible"], ids=lambda c: c["name"])
def test_visible_vectors(case: dict[str, Any]) -> None:
    assert [s.id for s in visible_modules(CATALOG, case["roles"])] == case["expect"]


@pytest.mark.parametrize("case", VECTORS["links"], ids=lambda c: c["name"])
def test_link_vectors(case: dict[str, Any]) -> None:
    state = link_state(CATALOG, case["surface"], case["roles"])
    assert state is LinkState(case["expect"])


def test_visible_surfaces_carry_display_fields() -> None:
    (chat, *_) = visible_modules(CATALOG, [])
    assert chat.id == "chat"
    assert chat.title["en"] == "Chat"
    assert chat.opens_in == "new_tab"
    assert chat.public_url == "https://chat.example.org/"
    assert chat.running


def test_example_catalog_visibility() -> None:
    shown = [s.id for s in visible_modules(EXAMPLE, ["data-member", "studio-member"])]
    assert shown == ["studio", "me", "knowledge-map"]
    assert link_state(EXAMPLE, "data", ["data-member"]) is LinkState.LOCKED


@pytest.mark.parametrize("roles", ["flow-member", b"flow-member", [1], ["ok", None]])
def test_roles_must_be_a_collection_of_strings(roles: Any) -> None:
    with pytest.raises(TypeError):
        visible_modules(CATALOG, roles)
    with pytest.raises(TypeError):
        link_state(CATALOG, "flow", roles)


def test_roles_accept_any_iterable() -> None:
    expect = [s.id for s in visible_modules(CATALOG, ["flow-member"])]
    assert [s.id for s in visible_modules(CATALOG, iter(["flow-member"]))] == expect
    assert [s.id for s in visible_modules(CATALOG, frozenset({"flow-member"}))] == expect


def test_approval_states() -> None:
    entry = EXAMPLE.entries["paperless.documents"]
    assert approval_state(EXAMPLE, entry.id, None) is ApprovalState.OFFERED
    assert approval_state(EXAMPLE, entry.id, entry.content_hash) is ApprovalState.ACTIVE
    assert approval_state(EXAMPLE, entry.id, "sha256:" + "0" * 64) is ApprovalState.SUSPENDED
    assert approval_state(EXAMPLE, "gone", entry.content_hash) is ApprovalState.REMOVED
    assert approval_state(EXAMPLE, "gone", None) is ApprovalState.REMOVED


def test_removed_entry_maps_to_upstream_unavailable() -> None:
    assert require_entry(EXAMPLE, "probe.echo").id == "probe.echo"
    with pytest.raises(EntryRemovedError) as caught:
        require_entry(EXAMPLE, "gone")
    assert caught.value.error_class == REMOVED_ERROR_CLASS == "upstream_unavailable"
    assert caught.value.code == REMOVED_ERROR_CODE
    assert class_for_code(REMOVED_ERROR_CODE) is REMOVED_ERROR_CLASS
    assert caught.value.cause["de"] == "Anbindung entfernt"
    assert caught.value.entry_id == "gone"
