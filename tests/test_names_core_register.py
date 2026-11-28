"""The kit register against the register snapshot the core carries.

`fixtures/names/core-register.json` is a copy of the core's
`tools/lib/names_register.json` (format `papaia.names-register-snapshot/1`).
The core added the audience and client `papaia-people` (core person search)
on its own; the kit register must carry every name of the snapshot, and the
two must agree on every entry both carry.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from papaia_kit.names import BUILTIN, REGISTER, REMOVED, Kind, exchange_scope, lookup, validate
from tests.conftest import REPO_ROOT

SNAPSHOT_PATH = REPO_ROOT / "tests" / "fixtures" / "names" / "core-register.json"


def _snapshot() -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    assert loaded["format"] == "papaia.names-register-snapshot/1"
    return loaded


# (name, kind) -> (owner, token exchange, test profile only)
Rows = dict[tuple[str, str], tuple[str, bool, bool]]


def _kit_entries() -> Rows:
    return {
        (e.name, e.kind.value): (e.owner, e.token_exchange, e.test_profile_only) for e in REGISTER
    }


def _core_entries() -> Rows:
    return {
        (e["name"], e["kind"]): (
            e["owner"],
            e.get("token_exchange", False),
            e.get("test_profile_only", False),
        )
        for e in _snapshot()["entries"]
    }


@pytest.mark.parametrize("kind", [Kind.AUDIENCE, Kind.CLIENT])
def test_papaia_people_resolves_as_audience_and_client(kind: Kind) -> None:
    entry = lookup("papaia-people", kind)
    assert entry is not None
    assert entry.owner == "papaia"
    assert not entry.token_exchange
    assert not entry.test_profile_only
    validate("papaia-people", kind)


def test_papaia_people_has_its_exchange_scope_and_keeps_its_service_account() -> None:
    assert exchange_scope("papaia-people") == "aud-papaia-people"
    scope = lookup("aud-papaia-people", Kind.SCOPE)
    assert scope is not None
    assert scope.owner == "papaia"
    assert lookup("svc-papaia-people", Kind.SERVICE_ACCOUNT) is not None


def test_kit_register_carries_every_name_of_the_core_snapshot() -> None:
    missing = sorted(set(_core_entries()) - set(_kit_entries()))
    assert missing == []


def test_kit_register_equals_the_core_snapshot_on_every_shared_entry() -> None:
    kit, core = _kit_entries(), _core_entries()
    differing = sorted(k for k in set(kit) & set(core) if kit[k] != core[k])
    assert differing == []


def test_builtin_objects_agree_with_the_core_snapshot() -> None:
    kit = {(e.name, e.kind.value) for e in BUILTIN}
    core = {(e["name"], e["kind"]) for e in _snapshot()["builtin"]}
    assert kit == core


def test_removed_names_agree_with_the_core_snapshot() -> None:
    kit = {r.name: r for r in REMOVED}
    for row in _snapshot()["removed"]:
        removed = kit.get(row["name"])
        assert removed is not None, row["name"]
        assert removed.successor == row["successor"]
        assert removed.until_stage == row.get("until_stage")
        kinds = None if removed.kinds is None else sorted(k.value for k in removed.kinds)
        assert kinds == row.get("kinds")


def test_exchange_scopes_agree_with_the_core_snapshot() -> None:
    rows = _snapshot()["exchange_scopes"]
    assert rows["prefix"] == "aud-"
    for row in rows["scopes"]:
        assert exchange_scope(row["audience"]) == row["scope"]
