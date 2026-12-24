"""Register property ``prefs_reader``: a tool server that may read preferences (core ADR 0046)."""

from __future__ import annotations

import pytest

from papaia_kit.names import PREFERENCES_AUDIENCE, Entry, Kind, entries, lookup
from papaia_kit.ui import prefs

READERS = {"mcp-espocrm", "mcp-paperless"}


def test_the_register_names_the_readers() -> None:
    marked = {(e.name, e.kind) for e in entries() if e.prefs_reader}
    assert marked == {(name, Kind.CLIENT) for name in READERS}
    for name in READERS:
        client = lookup(name, Kind.CLIENT)
        assert client is not None
        assert not client.token_exchange
        assert "bearer-only" not in client.purpose
        assert lookup(name, Kind.AUDIENCE) is not None
    assert PREFERENCES_AUDIENCE == prefs.AUDIENCE == "papaia-prefs"


@pytest.mark.parametrize(
    "fields",
    [
        {"name": "mcp-x", "kind": Kind.AUDIENCE},
        {"name": "papaia-x", "kind": Kind.CLIENT},
        {"name": "mcp-x", "kind": Kind.CLIENT, "token_exchange": True},
    ],
)
def test_prefs_reader_belongs_to_a_resource_client_without_exchange(
    fields: dict[str, object],
) -> None:
    with pytest.raises(ValueError, match="prefs_reader"):
        Entry(owner="x", purpose="x", prefs_reader=True, **fields)  # type: ignore[arg-type]


def test_prefs_reader_is_a_boolean() -> None:
    with pytest.raises(ValueError, match="prefs_reader"):
        Entry("mcp-x", Kind.CLIENT, "x", "x", prefs_reader="true")  # type: ignore[arg-type]
