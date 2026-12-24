"""Types shared by the rules and the register."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

# A module name as a manifest's `name` carries it (`paperless`, `papaia-flow`).
MODULE_NAME = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")


class Kind(StrEnum):
    """Kind of a named object. A name is only valid together with its kind."""

    AUDIENCE = "audience"
    CLIENT = "client"
    SCOPE = "scope"
    ROLE = "role"
    SERVICE_ACCOUNT = "service-account"
    SERVICE = "service"
    NETWORK = "network"

    @property
    def label(self) -> str:
        return self.value.replace("-", " ")


@dataclass(frozen=True, slots=True)
class Entry:
    """One registered name with the repository that owns it."""

    name: str
    kind: Kind
    owner: str
    purpose: str
    # Only for clients: standard token exchange enabled. A client with token
    # exchange is never an audience, except the chain holder and the chat relay
    # (security 1.2).
    token_exchange: bool = False
    # Exists only in the realm of the test profile, never in a product realm
    # (security 1.2, PLT-21-A5).
    test_profile_only: bool = False
    # The modules that may declare this name in their manifest, by module name.
    # Empty: only the module named like `owner`. `owner` stays the accountable
    # repository either way.
    modules: frozenset[str] = frozenset()
    # Only for a resource client ``mcp-<system>``: it may exchange a token it
    # received for reading the person's preferences, and for nothing else (core
    # ADR 0046). It is no exchange client and stays an audience.
    prefs_reader: bool = False

    def __post_init__(self) -> None:
        reader: object = self.prefs_reader
        if not isinstance(reader, bool) or (
            reader and (self.kind is not Kind.CLIENT or not self.name.startswith("mcp-"))
        ):
            raise ValueError(f"{self.name}: prefs_reader belongs to a resource client mcp-<system>")
        if reader and self.token_exchange:
            raise ValueError(f"{self.name}: prefs_reader and token_exchange exclude each other")
        modules: object = self.modules  # checked at run time: data may come from anywhere
        if not isinstance(modules, frozenset) or not all(
            isinstance(m, str) and MODULE_NAME.fullmatch(m) for m in modules
        ):
            raise ValueError(f"{self.name}: modules must be a frozenset of module names")

    @property
    def declarers(self) -> tuple[str, ...]:
        """The module names that may declare this name: ``modules`` sorted, or
        ``(owner,)`` without them."""
        return tuple(sorted(self.modules)) if self.modules else (self.owner,)


@dataclass(frozen=True, slots=True)
class Removed:
    """A name that is no longer allowed, with the name that replaces it."""

    name: str
    successor: str
    reason: str
    # None: removed for every kind
    kinds: frozenset[Kind] | None = None
    # Last stage in which the realm sync may still create the old name next to
    # its successor; None: no transition. Validation rejects the name anyway.
    until_stage: int | None = None


class InvalidName(ValueError):  # noqa: N818 - reads as "raise InvalidName"
    """A name breaks the naming rule of its kind or was removed."""

    def __init__(self, name: str, kind: Kind, reason: str, successor: str | None = None) -> None:
        self.name = name
        self.kind = kind
        self.reason = reason
        self.successor = successor
        message = f"{name!r} is not a valid {kind.label} name: {reason}"
        if successor:
            message += f"; use {successor!r}"
        super().__init__(message)
