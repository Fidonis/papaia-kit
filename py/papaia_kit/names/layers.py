"""Names outside the platform register: catalog registers and the installation register.

The platform register (``lookup``, ``validate``) lists the names of the core, the
platform modules and the first-party add-ons. Add-ons from other catalogs bring
their own names in two further layers (ADR 0049 of the core):

- a **catalog register** ships with a catalog (``names.yaml`` at its root): the
  publisher, the namespaces it claims and the names of its add-ons;
- the **installation register** holds the names an installation confirmed for
  its installed add-ons (``names-installation.json``, written by the core).

Neither layer can grant what only the platform register grants: token exchange,
chain-holder status, platform roles or names of the platform. ``lookup`` and
``validate`` never read them; a consumer that needs a layer reads it with the
functions of this module and merges it on its own.

Every name of an installed add-on carries a namespace ``<ns>``, a module name:

- role ``<ns>-<role>``
- service account ``svc-<ns>-<purpose>``
- audience ``mcp-<ns>`` or ``mcp-<ns>-<surface>``, its exchange scope ``aud-<audience>``

Namespaces never overlap at a hyphen boundary: ``acme`` and ``acme-crm`` cannot
belong to different owners, and no namespace overlaps a module of the platform.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal, TypeGuard

from papaia_kit.names._data import BASE, BUILTIN, OWNERS, ROLE_MODULES
from papaia_kit.names._model import MODULE_NAME, Entry, InvalidName, Kind
from papaia_kit.names.register import REGISTER
from papaia_kit.names.rules import (
    MAX_AUDIENCE_LENGTH,
    MAX_NAME_LENGTH,
    _check_syntax,
    _kind,
    _removed,
    exchange_scope,
)

CATALOG_FORMAT: Final = "papaia.catalog-names/1"
INSTALLATION_FORMAT: Final = "papaia.names-installation/1"

# First segments no namespace may take: the platform's own namespace and the
# prefixes of clients, service accounts, audiences and exchange scopes.
RESERVED_PREFIXES: Final = frozenset({"papaia", "svc", "mcp", "aud"})
# A namespace leaves room for ``svc-<ns>-<purpose>`` within the name limit.
MAX_NAMESPACE_LENGTH: Final = 40
# The only kinds a layer outside the platform register names. Clients other than
# the bearer-only client of an audience, scopes other than exchange scopes,
# services and networks stay with the platform.
INSTALLABLE_KINDS: Final = (Kind.ROLE, Kind.SERVICE_ACCOUNT, Kind.AUDIENCE)
# Roles of another module a service account of any module may hold.
SHARED_SERVICE_ACCOUNT_ROLES: Final = frozenset({"prefs-read"})
# A catalog register names at most this many namespaces and entries.
MAX_NAMESPACES: Final = 20
MAX_ENTRIES: Final = 500
# Installation layers: the names of an add-on from a catalog with a register, or
# of an add-on whose own module name is its namespace.
Layer = Literal["catalog", "addon"]
LAYERS: Final = frozenset({"catalog", "addon"})

_SEG = r"[a-z0-9]+"
_TAIL = re.compile(rf"{_SEG}(?:-{_SEG})*")
# Names of the platform register and Keycloak's built-in objects, of any kind.
_PLATFORM_NAMES: Final = frozenset(e.name for e in (*REGISTER, *BUILTIN))
# Unicode categories a text shown to the operator never carries: control,
# format (bidirectional and zero-width marks), surrogates, private use.
_HIDDEN_CATEGORIES: Final = frozenset({"Cc", "Cf", "Cs", "Co"})


class InvalidRegister(ValueError):  # noqa: N818 - reads as "raise InvalidRegister"
    """A catalog register or an installation register is not acceptable as a whole."""


def platform_modules() -> frozenset[str]:
    """Module names the platform holds: every owner, every module an entry lets
    declare it, the platform modules with and without ``papaia-``, and the system
    an audience or client of the platform names (``wiki`` for ``mcp-wiki``,
    ``librechat``, ``assist-api``), so no namespace poses as one of them."""
    names = set(OWNERS)
    for entry in BASE:
        names.update(entry.declarers)
        if entry.kind in (Kind.AUDIENCE, Kind.CLIENT) and not entry.name.startswith("svc-"):
            names.add(entry.name.removeprefix("mcp-"))
    for entry in BUILTIN:
        if entry.kind is Kind.CLIENT:
            names.add(entry.name)
    names.update(ROLE_MODULES)
    names.update(f"papaia-{m}" for m in ROLE_MODULES)
    return frozenset(n for n in names if MODULE_NAME.fullmatch(n))


_PLATFORM_MODULES: Final = platform_modules()


def overlaps(a: str, b: str) -> bool:
    """Whether two module names overlap at a hyphen boundary: equal, or one is the
    other followed by ``-``."""
    return a == b or a.startswith(f"{b}-") or b.startswith(f"{a}-")


def within(module: str, namespace: str) -> bool:
    """Whether ``module`` lies in ``namespace``: equal to it or ``<namespace>-…``."""
    return module == namespace or module.startswith(f"{namespace}-")


def namespace_failure(namespace: object, reserved: Iterable[str] = ()) -> str | None:
    """Why ``namespace`` cannot be a namespace outside the platform, or None.

    ``reserved`` adds module names the caller knows and the platform register does
    not: the components of the compatibility matrix, the core's profile modules,
    the namespaces of other catalogs and of other installed add-ons, tombstones.
    """
    if (
        not isinstance(namespace, str)
        or len(namespace) > MAX_NAMESPACE_LENGTH
        or not MODULE_NAME.fullmatch(namespace)
    ):
        return (
            f"{namespace!r} is not a module name (lower-case ASCII letters and digits in "
            f"segments joined by '-', at most {MAX_NAMESPACE_LENGTH} characters)"
        )
    first = namespace.split("-", 1)[0]
    if first in RESERVED_PREFIXES:
        return f"{namespace!r} falls into the reserved namespace {first!r}"
    for module in sorted(_PLATFORM_MODULES):
        if overlaps(namespace, module):
            return f"{namespace!r} overlaps the platform module {module!r}"
    for module in sorted(set(reserved)):
        if overlaps(namespace, module):
            return f"{namespace!r} overlaps {module!r}, which is taken"
    return None


def _rule(kind: Kind, namespace: str) -> str:
    if kind is Kind.ROLE:
        return f"{namespace}-<role>"
    if kind is Kind.SERVICE_ACCOUNT:
        return f"svc-{namespace}-<purpose>"
    return f"mcp-{namespace} or mcp-{namespace}-<surface>"


def _follows(name: str, kind: Kind, namespace: str) -> bool:
    if kind is Kind.AUDIENCE:
        if name == f"mcp-{namespace}":
            return True
        start = f"mcp-{namespace}-"
    elif kind is Kind.ROLE:
        start = f"{namespace}-"
    else:
        start = f"svc-{namespace}-"
    return name.startswith(start) and bool(_TAIL.fullmatch(name[len(start) :]))


def validate_installation(
    name: str, kind: Kind | str, namespace: str, reserved: Iterable[str] = ()
) -> str:
    """Return ``name`` if a module in ``namespace`` may name it outside the platform
    register; raise ``InvalidName`` otherwise.

    The name must be of an installable kind, carry the namespace, not be a name of
    the platform register (of any kind) and not be a removed name; the namespace
    must pass ``namespace_failure`` against ``reserved``.
    """
    kind = _kind(kind)
    _check_syntax(name, kind)
    if kind not in INSTALLABLE_KINDS:
        raise InvalidName(
            name,
            kind,
            "outside the platform register only roles, service accounts and audiences can be named",
        )
    limit = MAX_AUDIENCE_LENGTH if kind is Kind.AUDIENCE else MAX_NAME_LENGTH
    if len(name) > limit:
        raise InvalidName(name, kind, f"longer than {limit} characters")
    problem = namespace_failure(namespace, reserved)
    if problem is not None:
        raise InvalidName(name, kind, f"namespace {problem}")
    if name in _PLATFORM_NAMES:
        raise InvalidName(name, kind, "a name of the platform register")
    removed = _removed(name, kind)
    if removed is not None:
        raise InvalidName(name, kind, f"removed name ({removed.reason})", removed.successor)
    if not _follows(name, kind, namespace):
        raise InvalidName(name, kind, f"does not follow {_rule(kind, namespace)}")
    return name


def may_hold(account_module: str, role: str, role_owner: str | None) -> bool:
    """Whether a service account of ``account_module`` may hold ``role``, whose
    module in its layer is ``role_owner`` (None: not known in any layer)."""
    return role in SHARED_SERVICE_ACCOUNT_ROLES or role_owner == account_module


# ─── catalog registers ───────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class CatalogRegister:
    """The names a catalog's publisher ships for the add-ons of the catalog.

    ``entries`` use the platform register's ``Entry``: ``owner`` is a module in one
    of the ``namespaces``, ``modules`` the modules of the catalog that may declare
    it. ``token_exchange``, ``test_profile_only`` and ``prefs_reader`` are always False.
    """

    publisher: str
    contact: str
    serial: int
    namespaces: frozenset[str]
    entries: tuple[Entry, ...]

    def lookup(self, name: str, kind: Kind | str) -> Entry | None:
        kind = _kind(kind)
        for entry in self.entries:
            if entry.name == name and entry.kind is kind:
                return entry
        return None

    def namespace_of(self, module: str) -> str | None:
        """The namespace of this register ``module`` lies in, or None."""
        for namespace in self.namespaces:
            if within(module, namespace):
                return namespace
        return None


_CATALOG_KEYS = frozenset({"format", "publisher", "contact", "serial", "namespaces", "entries"})
_CATALOG_ENTRY_KEYS = frozenset({"name", "kind", "owner", "purpose", "modules"})


def _is_module_name(value: object) -> TypeGuard[str]:
    return (
        isinstance(value, str)
        and len(value) <= MAX_NAME_LENGTH
        and bool(MODULE_NAME.fullmatch(value))
    )


def _text(value: object, where: str, limit: int = 200) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise InvalidRegister(f"{where}: a text of 1 to {limit} characters")
    if any(unicodedata.category(c) in _HIDDEN_CATEGORIES for c in value):
        raise InvalidRegister(f"{where}: no control, format or private-use characters")
    return value


def _keys(data: Mapping[str, Any], allowed: frozenset[str], where: str) -> None:
    unknown = sorted(str(k) for k in set(data) - allowed)
    if unknown:
        raise InvalidRegister(f"{where}: unknown field {', '.join(unknown)}")
    missing = sorted(allowed - set(data) - {"modules", "purpose"})
    if missing:
        raise InvalidRegister(f"{where}: missing field {', '.join(missing)}")


def _serial(value: object, where: str) -> int:
    if type(value) is not int or value < 1:  # bool is no serial
        raise InvalidRegister(f"{where}: a positive integer")
    return value


def load_catalog_register(data: object, reserved: Iterable[str] = ()) -> CatalogRegister:
    """The catalog register in ``data`` (parsed ``names.yaml``); raise
    ``InvalidRegister`` if any part of it is not acceptable.

    ``reserved``: module names taken outside this catalog (see ``namespace_failure``).
    Every entry lies in the register's own namespaces: its owner, every module that
    may declare it and its name. A register that names anything else is refused as
    a whole, so a catalog cannot reach into another catalog's namespace.
    """
    if not isinstance(data, Mapping):
        raise InvalidRegister("catalog register: a mapping")
    _keys(data, _CATALOG_KEYS, "catalog register")
    if data["format"] != CATALOG_FORMAT:
        raise InvalidRegister(f"catalog register: format is not {CATALOG_FORMAT}")
    publisher = _text(data["publisher"], "catalog register: publisher")
    contact = _text(data["contact"], "catalog register: contact")
    serial = _serial(data["serial"], "catalog register: serial")
    raw = data["namespaces"]
    if not isinstance(raw, list) or not raw or len(raw) > MAX_NAMESPACES:
        raise InvalidRegister(f"catalog register: namespaces: a list of 1 to {MAX_NAMESPACES}")
    reserved = frozenset(reserved)
    namespaces: list[str] = []
    for namespace in raw:
        problem = namespace_failure(namespace, reserved)
        if problem is not None:
            raise InvalidRegister(f"catalog register: namespace {problem}")
        for other in namespaces:
            if overlaps(namespace, other):
                raise InvalidRegister(
                    f"catalog register: namespaces {other!r} and {namespace!r} overlap; "
                    f"claim {min(other, namespace, key=len)!r} only"
                )
        namespaces.append(namespace)
    rows = data["entries"]
    if not isinstance(rows, list) or len(rows) > MAX_ENTRIES:
        raise InvalidRegister(f"catalog register: entries: a list of at most {MAX_ENTRIES}")
    register = CatalogRegister(publisher, contact, serial, frozenset(namespaces), ())
    entries: list[Entry] = []
    seen: set[tuple[str, Kind]] = set()
    for number, row in enumerate(rows):
        entry = _catalog_entry(row, f"catalog register: entries/{number}", register, reserved)
        if (entry.name, entry.kind) in seen:
            raise InvalidRegister(
                f"catalog register: entries/{number}: {entry.name!r} is listed twice"
            )
        seen.add((entry.name, entry.kind))
        entries.append(entry)
    return CatalogRegister(publisher, contact, serial, frozenset(namespaces), tuple(entries))


def _catalog_entry(
    row: object, where: str, register: CatalogRegister, reserved: frozenset[str]
) -> Entry:
    if not isinstance(row, Mapping):
        raise InvalidRegister(f"{where}: a mapping")
    _keys(row, _CATALOG_ENTRY_KEYS, where)
    try:
        kind = _kind(row["kind"])
    except (TypeError, ValueError):
        raise InvalidRegister(f"{where}: kind: unknown kind {row['kind']!r}") from None
    owner = row["owner"]
    if not _is_module_name(owner) or register.namespace_of(owner) is None:
        raise InvalidRegister(
            f"{where}: owner {owner!r} is no module in the namespaces of this register"
        )
    modules = row.get("modules", [])
    if not isinstance(modules, list) or not all(isinstance(m, str) for m in modules):
        raise InvalidRegister(f"{where}: modules: a list of module names")
    for module in modules:
        if not _is_module_name(module) or register.namespace_of(module) is None:
            raise InvalidRegister(
                f"{where}: modules: {module!r} is no module in the namespaces of this register"
            )
    namespace = register.namespace_of(owner)
    if namespace is None:  # pragma: no cover - checked above
        raise InvalidRegister(f"{where}: owner {owner!r} has no namespace")
    try:
        name = validate_installation(row["name"], kind, namespace, reserved)
    except (InvalidName, TypeError) as exc:
        raise InvalidRegister(f"{where}: {exc}") from None
    purpose = _text(row.get("purpose", name), f"{where}: purpose")
    return Entry(name, kind, owner, purpose, modules=frozenset(modules))


def accepts_update(current: CatalogRegister | None, update: CatalogRegister) -> str | None:
    """Why a new state of a catalog register may not replace ``current``, or None.

    The serial never goes back, a changed register carries a higher serial, and a
    change of the claimed namespaces, the publisher or the contact needs a new
    confirmation by the operator (the caller asks for it; this only reports it).
    """
    if current is None:
        return None
    if update.serial < current.serial:
        return f"serial {update.serial} is lower than the accepted serial {current.serial}"
    if update.serial == current.serial and update != current:
        return f"the register changed but kept serial {current.serial}"
    if update.namespaces != current.namespaces:
        return "the claimed namespaces changed; the operator has to confirm them again"
    if (update.publisher, update.contact) != (current.publisher, current.contact):
        return "the publisher or contact changed; the operator has to confirm them again"
    return None


# ─── installation register ───────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class InstalledName:
    """One name an installation confirmed for an installed add-on."""

    name: str
    kind: Kind
    # The module of the add-on that declares the name.
    owner: str
    # The namespace the name lies in: the owner's own module name in layer
    # ``addon``, a namespace of the catalog register in layer ``catalog``.
    namespace: str
    layer: Layer
    # Identity of the catalog (normalised URL and key fingerprint), the ref, the
    # commit or content hash the add-on was installed from, and the hash the
    # operator confirmed.
    catalog: str
    ref: str
    content: str
    confirmation: str

    @property
    def exchange_scope(self) -> str | None:
        """``aud-<audience>`` for an audience, None for other kinds."""
        return exchange_scope(self.name) if self.kind is Kind.AUDIENCE else None


@dataclass(frozen=True, slots=True)
class InstallationRegister:
    """The names an installation confirmed for its installed add-ons.

    The core is the only writer of the file and checks a catalog's namespaces when
    the operator confirms them; this reader checks every entry on its own and the
    entries against each other, not against the catalog registers.
    """

    entries: tuple[InstalledName, ...]

    def lookup(self, name: str, kind: Kind | str) -> InstalledName | None:
        kind = _kind(kind)
        for entry in self.entries:
            if entry.name == name and entry.kind is kind:
                return entry
        return None

    def of(self, module: str) -> tuple[InstalledName, ...]:
        """The names the add-on ``module`` declares."""
        return tuple(e for e in self.entries if e.owner == module)

    def modules(self) -> frozenset[str]:
        return frozenset(e.owner for e in self.entries)

    def namespaces(self) -> frozenset[str]:
        return frozenset(e.namespace for e in self.entries)

    def exchange_scopes(self) -> dict[str, str]:
        """Audience -> its exchange scope, for every installed audience."""
        return {e.name: scope for e in self.entries if (scope := e.exchange_scope)}

    def may_hold(self, account_module: str, role: str) -> bool:
        """Whether a service account of ``account_module`` may hold the installed or
        shared ``role``."""
        entry = self.lookup(role, Kind.ROLE)
        return may_hold(account_module, role, None if entry is None else entry.owner)


_INSTALLED_KEYS = frozenset(
    {"name", "kind", "owner", "namespace", "layer", "catalog", "ref", "content", "confirmation"}
)
_CONTENT = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64}|sha256:[0-9a-f]{64})")
_CONFIRMATION = re.compile(r"sha256:[0-9a-f]{64}")


def load_installation_register(data: object, reserved: Iterable[str] = ()) -> InstallationRegister:
    """The installation register in ``data`` (parsed ``names-installation.json``);
    raise ``InvalidRegister`` if any entry is not acceptable.

    ``reserved``: module names taken outside the installed add-ons (the components
    of the compatibility matrix, the core's profile modules). The namespaces of the
    entries must not overlap each other unless they are the same namespace of the
    same catalog.
    """
    if not isinstance(data, Mapping):
        raise InvalidRegister("installation register: a mapping")
    unknown = sorted(str(k) for k in set(data) - {"format", "entries"})
    if unknown:
        raise InvalidRegister(f"installation register: unknown field {', '.join(unknown)}")
    if data.get("format") != INSTALLATION_FORMAT:
        raise InvalidRegister(f"installation register: format is not {INSTALLATION_FORMAT}")
    rows = data.get("entries")
    if not isinstance(rows, list):
        raise InvalidRegister("installation register: entries: a list")
    reserved = frozenset(reserved)
    entries: list[InstalledName] = []
    seen: dict[tuple[str, Kind], InstalledName] = {}
    claims: dict[str, str] = {}  # namespace -> catalog
    for number, row in enumerate(rows):
        where = f"installation register: entries/{number}"
        entry = _installed(row, where, reserved)
        if (entry.name, entry.kind) in seen:
            raise InvalidRegister(f"{where}: {entry.name!r} is listed twice")
        for namespace, catalog in claims.items():
            if namespace == entry.namespace:
                if catalog != entry.catalog:
                    raise InvalidRegister(
                        f"{where}: namespace {namespace!r} belongs to another catalog"
                    )
            elif overlaps(namespace, entry.namespace):
                raise InvalidRegister(
                    f"{where}: namespace {entry.namespace!r} overlaps {namespace!r}"
                )
        seen[(entry.name, entry.kind)] = entry
        claims[entry.namespace] = entry.catalog
        entries.append(entry)
    return InstallationRegister(tuple(entries))


def _layer(value: object, where: str) -> Layer:
    if value == "catalog":
        return "catalog"
    if value == "addon":
        return "addon"
    raise InvalidRegister(f"{where}: layer: one of {', '.join(sorted(LAYERS))}")


def _installed(row: object, where: str, reserved: frozenset[str]) -> InstalledName:
    if not isinstance(row, Mapping):
        raise InvalidRegister(f"{where}: a mapping")
    unknown = sorted(str(k) for k in set(row) - _INSTALLED_KEYS)
    if unknown:
        raise InvalidRegister(f"{where}: unknown field {', '.join(unknown)}")
    missing = sorted(_INSTALLED_KEYS - set(row))
    if missing:
        raise InvalidRegister(f"{where}: missing field {', '.join(missing)}")
    values = {key: row[key] for key in _INSTALLED_KEYS}
    for key in ("name", "kind", "owner", "namespace", "layer", "catalog", "ref"):
        _text(values[key], f"{where}: {key}", 512)
    try:
        kind = _kind(values["kind"])
    except ValueError:
        raise InvalidRegister(f"{where}: kind: unknown kind {values['kind']!r}") from None
    layer = _layer(values["layer"], where)
    owner, namespace = values["owner"], values["namespace"]
    if not _is_module_name(owner) or not within(owner, namespace):
        raise InvalidRegister(f"{where}: owner {owner!r} does not lie in namespace {namespace!r}")
    if layer == "addon" and owner != namespace:
        raise InvalidRegister(f"{where}: in layer addon the namespace is the owner's module name")
    if not isinstance(values["content"], str) or not _CONTENT.fullmatch(values["content"]):
        raise InvalidRegister(f"{where}: content: a commit or sha256 content hash")
    confirmation = values["confirmation"]
    if not isinstance(confirmation, str) or not _CONFIRMATION.fullmatch(confirmation):
        raise InvalidRegister(f"{where}: confirmation: sha256:<64 hex digits>")
    try:
        name = validate_installation(values["name"], kind, namespace, reserved)
    except InvalidName as exc:
        raise InvalidRegister(f"{where}: {exc}") from None
    return InstalledName(
        name,
        kind,
        owner,
        namespace,
        layer,
        values["catalog"],
        values["ref"],
        values["content"],
        confirmation,
    )


__all__ = [
    "CATALOG_FORMAT",
    "INSTALLABLE_KINDS",
    "INSTALLATION_FORMAT",
    "LAYERS",
    "RESERVED_PREFIXES",
    "SHARED_SERVICE_ACCOUNT_ROLES",
    "CatalogRegister",
    "InstallationRegister",
    "InstalledName",
    "InvalidRegister",
    "Layer",
    "accepts_update",
    "load_catalog_register",
    "load_installation_register",
    "may_hold",
    "namespace_failure",
    "overlaps",
    "platform_modules",
    "validate_installation",
    "within",
]
