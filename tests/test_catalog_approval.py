"""Approval hash and approval state of a catalog entry (contract/catalog-reader.md, section 4)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest

from papaia_kit.catalog import (
    ApprovalState,
    Catalog,
    approval_hash,
    approval_state,
    content_hash,
    parse_services,
)
from tests.conftest import REPO_ROOT
from tests.schema_helpers import EXAMPLES, load_json

VECTORS: dict[str, Any] = load_json(REPO_ROOT / "contract" / "vectors" / "catalog_reader.json")
APPROVAL: dict[str, Any] = VECTORS["approval"]
SERVICES: dict[str, Any] = load_json(EXAMPLES / "platform-services.example.json")

# The values every consumer of the example catalog has to arrive at.
_PINNED = {
    "paperless.documents": "329e625b5b53a9621ba33b69a86905e6dc3cfd34295a63fd0d353739fc77f94b",
    "qdrant.collections": "fa0c65b531f74506a82f8faaaf73ebc20b3d79a01a680fbdffc2a3ad35e78171",
    "probe.echo": "bbb3006e93c00045675166be49e9d323b2fb0ad14fefbe85d4eb92910b89908d",
    "flow.console": "52b5fd4cbcf0ba22d4456f55154b521c008da2e612c68f38d988c0692f02074f",
    "studio": "0ad05b29ee28bb36ddf43114e40898cdd856cc057a76fded84b25ed8f6f21c40",
    "data": "10e25f2197ac1b36eee899cdf480a574b91b64414a7261cf37a0095cd8ce3d15",
    "assistant": "833c2d7d487207f50355dc02caf45a3e7d0bd8c6817e7b9af329c938d2f115f2",
    "me": "d61680e2f9a8768615e661628f8a1222a9c644cdc2aec9162a14f9aa422e722c",
    "knowledge-map": "ad8a6e258d8772bb39cb1c439478685e0d79e61d9386ad21d203ad4f57355e7c",
}
EXAMPLE_HASHES = {entry: f"sha256:{digest}" for entry, digest in _PINNED.items()}


def _catalog(*entries: dict[str, Any]) -> Catalog:
    document = {
        **SERVICES,
        "generated_at": datetime(2026, 11, 20, 9, 0, tzinfo=UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "services": list(entries),
    }
    return parse_services(json.dumps(document).encode())


def _sealed(entry: dict[str, Any], **changes: Any) -> dict[str, Any]:
    changed = {**entry, **changes}
    changed["content_hash"] = content_hash(changed)
    return changed


def test_the_example_catalog_has_these_approval_hashes() -> None:
    catalog = parse_services(json.dumps(SERVICES).encode())
    assert {e.id: e.approval_hash for e in catalog.entries.values()} == EXAMPLE_HASHES
    # From the file as written and from the parsed entry alike.
    assert {e["id"]: approval_hash(e) for e in SERVICES["services"]} == EXAMPLE_HASHES


def test_the_approval_hash_is_the_entry_without_state_and_callers() -> None:
    entry = SERVICES["services"][0]
    assert {"state", "azp", "content_hash"} <= set(entry)
    without = {k: v for k, v in entry.items() if k not in ("state", "azp", "content_hash")}
    assert approval_hash(entry) == content_hash(without)
    assert approval_hash(without) == approval_hash(entry)


@pytest.mark.parametrize(
    "changes",
    [{"state": "stopped"}, {"azp": ["papaia-data"]}, {"azp": []}],
)
def test_state_and_callers_change_only_the_content_hash(changes: dict[str, Any]) -> None:
    entry = SERVICES["services"][0]
    changed = _sealed(entry, **changes)
    assert changed["content_hash"] != entry["content_hash"]
    assert approval_hash(changed) == approval_hash(entry)


@pytest.mark.parametrize(
    "field",
    [
        "address",
        "audience",
        "identity",
        "operations",
        "events",
        "downstream",
        "roles",
        "title",
        "description",
        "version",
        "trust",
        "ui",
    ],
)
def test_every_change_of_what_the_entry_offers_changes_the_approval_hash(field: str) -> None:
    entry = SERVICES["services"][0]
    assert approval_hash({**entry, field: "something else"}) != approval_hash(entry)


@pytest.mark.parametrize("value", [None, [], "entry"])
def test_only_an_object_has_an_approval_hash(value: Any) -> None:
    with pytest.raises(TypeError):
        approval_hash(value)


@pytest.mark.parametrize("name", sorted(APPROVAL["entries"]))
def test_approval_hash_vectors(name: str) -> None:
    vector = APPROVAL["entries"][name]
    assert approval_hash(vector["entry"]) == vector["approval_hash"]
    assert (
        _catalog(vector["entry"]).entries[vector["entry"]["id"]].approval_hash
        == (vector["approval_hash"])
    )


@pytest.mark.parametrize("state", APPROVAL["states"], ids=lambda s: s["name"])
def test_approval_state_vectors(state: dict[str, Any]) -> None:
    entries = APPROVAL["entries"]
    entry_id = entries["approved"]["entry"]["id"]
    current = [] if state["current"] is None else [entries[state["current"]]["entry"]]
    found = approval_state(_catalog(*current), entry_id, state["approved_hash"])
    assert found is ApprovalState(state["expect"])
