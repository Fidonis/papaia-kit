"""Names of the core chat relay (core ADR 0029, E-78).

The chat reaches a tool server outside the suite only through the core relay
`papaia-chat-relay`: the chat token carries its audience, and the relay's
client exchanges that token for exactly the add-on's audience. Client,
audience and the exchange scope built by `exchange_scope` stand in the
register with owner `papaia` before the core uses them (PLT-12-A1). The
register only names them; it grants nothing.
"""

from __future__ import annotations

import json

import pytest

from papaia_kit.cli import main
from papaia_kit.names import (
    REGISTER,
    InvalidName,
    Kind,
    entries,
    exchange_scope,
    is_valid,
    lookup,
    validate,
)

RELAY = "papaia-chat-relay"
RELAY_SCOPE = "aud-papaia-chat-relay"
OWNER = "papaia"


def _listed(capsys: pytest.CaptureFixture[str], kind: Kind) -> dict[str, dict[str, object]]:
    assert main(["names", "list", "--kind", kind.value]) == 0
    rows: list[dict[str, object]] = json.loads(capsys.readouterr().out)
    return {str(row["name"]): row for row in rows}


def test_relay_audience_is_registered_with_owner_papaia() -> None:
    entry = lookup(RELAY, Kind.AUDIENCE)
    assert entry is not None
    assert entry.owner == OWNER
    assert not entry.test_profile_only
    assert validate(RELAY, Kind.AUDIENCE) == RELAY


def test_relay_client_is_registered_with_token_exchange_and_owner_papaia() -> None:
    entry = lookup(RELAY, Kind.CLIENT)
    assert entry is not None
    assert entry.owner == OWNER
    assert entry.token_exchange
    assert not entry.test_profile_only
    assert validate(RELAY, Kind.CLIENT) == RELAY


def test_exchange_scope_builds_the_scope_of_the_relay_audience() -> None:
    assert exchange_scope(RELAY) == RELAY_SCOPE
    entry = lookup(RELAY_SCOPE, Kind.SCOPE)
    assert entry is not None
    assert entry.owner == OWNER
    assert validate(RELAY_SCOPE, Kind.SCOPE) == RELAY_SCOPE


def test_relay_is_registered_once_per_kind_and_no_other_kind() -> None:
    kinds = sorted(e.kind.value for e in REGISTER if e.name == RELAY)
    assert kinds == ["audience", "client"]
    assert [e.kind for e in REGISTER if e.name == RELAY_SCOPE] == [Kind.SCOPE]


def test_relay_is_the_second_named_exception_to_the_exchange_client_rule() -> None:
    # A client with token exchange is never an audience, except the chain
    # holder papaia-data and the core chat relay (core ADR 0029, decision 2).
    exchanging = {e.name for e in entries(Kind.CLIENT) if e.token_exchange}
    audiences = {e.name for e in entries(Kind.AUDIENCE)}
    assert exchanging & audiences == {"papaia-data", RELAY}


def test_cli_check_accepts_the_relay_names(capsys: pytest.CaptureFixture[str]) -> None:
    for kind, name in (("audience", RELAY), ("client", RELAY), ("scope", RELAY_SCOPE)):
        assert main(["names", "check", "--kind", kind, name]) == 0
        assert "1 name(s) valid" in capsys.readouterr().out


def test_cli_scope_prints_the_relay_scope(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["names", "scope", RELAY]) == 0
    assert capsys.readouterr().out.strip() == RELAY_SCOPE


@pytest.mark.parametrize(
    ("kind", "name", "registered"),
    [
        (Kind.AUDIENCE, RELAY, False),
        (Kind.CLIENT, RELAY, True),
        (Kind.SCOPE, RELAY_SCOPE, False),
    ],
)
def test_cli_list_shows_kind_owner_and_exchange_flag(
    capsys: pytest.CaptureFixture[str], kind: Kind, name: str, registered: bool
) -> None:
    row = _listed(capsys, kind)[name]
    assert row["kind"] == kind.value
    assert row["owner"] == OWNER
    assert row["token_exchange"] is registered
    assert row["test_profile_only"] is False
    assert str(row["purpose"]).strip()


@pytest.mark.parametrize(
    ("kind", "name"),
    [
        ("audience", "chat-relay"),
        ("client", "chat-relay"),
        ("scope", "chat-relay"),
        ("scope", RELAY),
        ("scope", "aud-chat-relay"),
    ],
)
def test_cli_check_refuses_variants_without_the_prefix(
    capsys: pytest.CaptureFixture[str], kind: str, name: str
) -> None:
    assert main(["names", "check", "--kind", kind, name]) == 1
    err = capsys.readouterr().err
    assert repr(name) in err
    assert "1 of 1 name(s) invalid" in err


def test_unprefixed_variants_are_not_registered() -> None:
    for kind in (Kind.AUDIENCE, Kind.CLIENT):
        assert lookup("chat-relay", kind) is None
        assert not is_valid("chat-relay", kind)
    with pytest.raises(InvalidName):
        exchange_scope("chat-relay")
