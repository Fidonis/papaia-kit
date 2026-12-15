"""The register: every name of the reference stack with its owner."""

from __future__ import annotations

from papaia_kit.names._data import BASE
from papaia_kit.names._model import Entry, Kind
from papaia_kit.names.rules import _kind, exchange_scope


def _exchange_scopes() -> tuple[Entry, ...]:
    return tuple(
        Entry(
            exchange_scope(e.name),
            Kind.SCOPE,
            e.owner,
            f"exchange scope of audience {e.name}",
            modules=e.modules,
        )
        for e in BASE
        if e.kind is Kind.AUDIENCE
    )


REGISTER: tuple[Entry, ...] = BASE + _exchange_scopes()

_INDEX: dict[tuple[str, Kind], Entry] = {(e.name, e.kind): e for e in REGISTER}


def entries(kind: Kind | str | None = None) -> tuple[Entry, ...]:
    """All registered entries, or those of one kind."""
    if kind is None:
        return REGISTER
    wanted = _kind(kind)
    return tuple(e for e in REGISTER if e.kind is wanted)


def lookup(name: str, kind: Kind | str) -> Entry | None:
    """The registered entry for ``name`` of ``kind``, or None."""
    return _INDEX.get((name, _kind(kind)))


def declarers(name: str, kind: Kind | str) -> tuple[str, ...] | None:
    """The module names that may declare ``name`` of ``kind`` in their manifest:
    the entry's ``modules``, or ``(owner,)`` for an entry without them; None for a
    name that is not registered."""
    entry = lookup(name, kind)
    return None if entry is None else entry.declarers


def may_declare(module: str, name: str, kind: Kind | str) -> bool:
    """Whether the module named ``module`` may declare the registered ``name`` of
    ``kind``. False for a name that is not registered."""
    allowed = declarers(name, kind)
    return allowed is not None and module in allowed
