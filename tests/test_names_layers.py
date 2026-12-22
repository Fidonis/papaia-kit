"""Names outside the platform register: catalog registers and the installation register."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from papaia_kit.names import (
    REGISTER,
    InvalidName,
    InvalidRegister,
    Kind,
    accepts_update,
    load_catalog_register,
    load_installation_register,
    lookup,
    namespace_failure,
    validate,
    validate_installation,
)
from papaia_kit.names.layers import (
    SHARED_SERVICE_ACCOUNT_ROLES,
    overlaps,
    platform_modules,
    within,
)

COMMIT = "a" * 40
CONFIRMED = "sha256:" + "b" * 64


# --- namespaces ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("acme", "acme", True),
        ("acme", "acme-crm", True),
        ("acme-crm", "acme", True),
        ("acme", "acmecrm", False),
        ("acme-crm", "acme-erp", False),
        ("billing-read", "billing-write", False),
    ],
)
def test_overlap_is_decided_at_a_hyphen_boundary(a: str, b: str, expected: bool) -> None:
    assert overlaps(a, b) is expected
    assert overlaps(b, a) is expected


def test_within_needs_the_namespace_or_its_hyphen_extension() -> None:
    assert within("acme", "acme")
    assert within("acme-crm", "acme")
    assert not within("acmecrm", "acme")
    assert not within("acme", "acme-crm")


@pytest.mark.parametrize("namespace", ["acme", "acme-crm", "billing", "ledger", "media"])
def test_a_free_namespace_passes(namespace: str) -> None:
    assert namespace_failure(namespace) is None


@pytest.mark.parametrize(
    ("namespace", "reason"),
    [
        ("papaia", "reserved namespace 'papaia'"),
        ("papaia-acme", "reserved namespace 'papaia'"),
        ("svc", "reserved namespace 'svc'"),
        ("mcp-acme", "reserved namespace 'mcp'"),
        ("aud-x", "reserved namespace 'aud'"),
        ("flow", "platform module 'flow'"),
        ("flow-extra", "platform module 'flow'"),
        ("me", "platform module 'me'"),
        ("paperless", "platform module"),
        ("paperless-connect", "platform module"),
        ("qdrant", "platform module"),
        ("espocrm", "platform module 'espocrm'"),
        ("probe", "platform module 'probe'"),
        ("Acme", "is not a module name"),
        ("acme_crm", "is not a module name"),
        ("a" * 41, "is not a module name"),
    ],
)
def test_a_taken_or_malformed_namespace_fails(namespace: str, reason: str) -> None:
    problem = namespace_failure(namespace)
    assert problem is not None
    assert reason in problem


def test_reserved_names_of_the_caller_count_in_both_directions() -> None:
    assert namespace_failure("acme", ["acme-crm"]) is not None
    assert namespace_failure("acme-crm", ["acme"]) is not None
    assert namespace_failure("acme", ["acmecrm"]) is None


def test_every_declarer_and_owner_of_the_platform_is_a_platform_module() -> None:
    modules = platform_modules()
    for entry in REGISTER:
        assert entry.owner in modules
        assert set(entry.declarers) <= modules


# --- names of an installed add-on ----------------------------------------------


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("acme-user", Kind.ROLE),
        ("acme-admin", Kind.ROLE),
        ("acme-crm-user", Kind.ROLE),
        ("svc-acme-sync", Kind.SERVICE_ACCOUNT),
        ("svc-acme-mail-in", Kind.SERVICE_ACCOUNT),
        ("mcp-acme", Kind.AUDIENCE),
        ("mcp-acme-ingest", Kind.AUDIENCE),
    ],
)
def test_names_in_the_own_namespace_pass(name: str, kind: Kind) -> None:
    assert validate_installation(name, kind, "acme") == name


@pytest.mark.parametrize(
    ("name", "kind", "reason"),
    [
        ("acme", Kind.ROLE, "does not follow acme-<role>"),
        ("acmecrm-user", Kind.ROLE, "does not follow"),
        ("flow-admin", Kind.ROLE, "platform register"),
        ("papaia-x", Kind.ROLE, "does not follow"),
        ("svc-flow-x", Kind.SERVICE_ACCOUNT, "does not follow svc-acme-<purpose>"),
        ("svc-acme", Kind.SERVICE_ACCOUNT, "does not follow"),
        ("mcp-paperless", Kind.AUDIENCE, "platform register"),
        ("mcp-acmex", Kind.AUDIENCE, "does not follow mcp-acme"),
        ("acme-ui", Kind.CLIENT, "only roles, service accounts and audiences"),
        ("aud-mcp-acme", Kind.SCOPE, "only roles, service accounts and audiences"),
        ("papaia-acme", Kind.SERVICE, "only roles, service accounts and audiences"),
        ("mcp-acme-" + "x" * 60, Kind.AUDIENCE, "longer than"),
    ],
)
def test_names_outside_the_own_namespace_fail(name: str, kind: Kind, reason: str) -> None:
    with pytest.raises(InvalidName, match=reason):
        validate_installation(name, kind, "acme")


@pytest.mark.parametrize("namespace", ["flow", "paperless", "qdrant", "papaia-acme"])
def test_a_namespace_of_the_platform_never_names_anything(namespace: str) -> None:
    with pytest.raises(InvalidName, match="namespace"):
        validate_installation(f"{namespace}-reader", Kind.ROLE, namespace)


def test_a_reserved_namespace_of_the_caller_fails() -> None:
    with pytest.raises(InvalidName, match="overlaps 'acme', which is taken"):
        validate_installation("acme-crm-user", Kind.ROLE, "acme-crm", reserved=["acme"])


def test_lookup_and_validate_stay_with_the_platform() -> None:
    validate_installation("acme-user", Kind.ROLE, "acme")
    assert lookup("acme-user", Kind.ROLE) is None
    with pytest.raises(InvalidName):
        validate("acme-user", Kind.ROLE)


def test_the_exchange_scope_of_an_installed_audience_is_built_by_the_kit() -> None:
    data = installation(entry("mcp-acme", "audience"))
    register = load_installation_register(data)
    assert register.exchange_scopes() == {"mcp-acme": "aud-mcp-acme"}


# --- catalog registers ----------------------------------------------------------


def catalog(**changes: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "format": "papaia.catalog-names/1",
        "publisher": "Acme Software",
        "contact": "security@acme.example",
        "serial": 3,
        "namespaces": ["acme"],
        "entries": [
            {"name": "acme-user", "kind": "role", "owner": "acme", "purpose": "use the CRM"},
            {"name": "acme-crm-admin", "kind": "role", "owner": "acme-crm"},
            {"name": "svc-acme-sync", "kind": "service-account", "owner": "acme"},
            {"name": "mcp-acme", "kind": "audience", "owner": "acme", "modules": ["acme"]},
            {
                "name": "mcp-acme-crm",
                "kind": "audience",
                "owner": "acme-crm",
                "modules": ["acme-crm", "acme-crm-lite"],
            },
        ],
    }
    data.update(changes)
    return data


def test_a_catalog_register_loads() -> None:
    register = load_catalog_register(catalog())
    assert register.namespaces == frozenset({"acme"})
    assert register.serial == 3
    assert register.namespace_of("acme-crm") == "acme"
    entry = register.lookup("mcp-acme-crm", "audience")
    assert entry is not None
    assert entry.declarers == ("acme-crm", "acme-crm-lite")
    assert not any(e.token_exchange or e.test_profile_only for e in register.entries)


def test_one_catalog_may_own_modules_that_overlap_in_its_namespace() -> None:
    register = load_catalog_register(catalog())
    assert register.lookup("acme-crm-admin", "role") is not None


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"format": "x"}, "format"),
        ({"token_exchange": True}, "unknown field token_exchange"),
        ({"serial": 0}, "serial"),
        ({"serial": True}, "serial"),
        ({"namespaces": []}, "namespaces"),
        ({"namespaces": ["flow"]}, "platform module 'flow'"),
        ({"namespaces": ["acme", "acme-crm"]}, "overlap"),
        ({"publisher": ""}, "publisher"),
        ({"contact": "a\nb"}, "no control, format"),
    ],
)
def test_a_malformed_catalog_register_is_refused(change: dict[str, Any], reason: str) -> None:
    with pytest.raises(InvalidRegister, match=reason):
        load_catalog_register(catalog(**change))


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        ({"name": "beta-user", "kind": "role", "owner": "beta"}, "owner 'beta' is no module"),
        (
            {"name": "acme-user2", "kind": "role", "owner": "acme", "modules": ["beta"]},
            "modules: 'beta' is no module",
        ),
        ({"name": "flow-member", "kind": "role", "owner": "acme"}, "platform register"),
        ({"name": "beta-user", "kind": "role", "owner": "acme"}, "does not follow acme-<role>"),
        ({"name": "acme-ui", "kind": "client", "owner": "acme"}, "only roles"),
        (
            {"name": "acme-x", "kind": "role", "owner": "acme", "token_exchange": True},
            "unknown field token_exchange",
        ),
        ({"name": "acme-x", "kind": "role", "owner": "acme", "test_profile_only": True}, "unknown"),
        ({"name": "acme-x", "kind": "nope", "owner": "acme"}, "unknown kind"),
        ({"name": "acme-x", "owner": "acme"}, "missing field kind"),
    ],
)
def test_an_entry_outside_the_own_namespaces_refuses_the_register(
    row: dict[str, Any], reason: str
) -> None:
    data = catalog()
    data["entries"].append(row)
    with pytest.raises(InvalidRegister, match=reason):
        load_catalog_register(data)


def test_a_namespace_another_catalog_holds_is_refused() -> None:
    with pytest.raises(InvalidRegister, match="overlaps 'acme', which is taken"):
        load_catalog_register(catalog(namespaces=["acme-crm"], entries=[]), reserved=["acme"])


def test_a_name_listed_twice_is_refused() -> None:
    data = catalog()
    data["entries"].append(copy.deepcopy(data["entries"][0]))
    with pytest.raises(InvalidRegister, match="listed twice"):
        load_catalog_register(data)


def test_an_update_never_goes_back() -> None:
    current = load_catalog_register(catalog())
    assert accepts_update(None, current) is None
    assert accepts_update(current, load_catalog_register(catalog())) is None
    older = load_catalog_register(catalog(serial=2))
    assert "lower than the accepted serial 3" in (accepts_update(current, older) or "")
    changed = catalog()
    changed["entries"] = changed["entries"][:2]
    same_serial = load_catalog_register(changed)
    assert "kept serial 3" in (accepts_update(current, same_serial) or "")
    wider = load_catalog_register(catalog(serial=4, namespaces=["acme", "beta"]))
    assert "confirm them again" in (accepts_update(current, wider) or "")


# --- installation register ------------------------------------------------------


def entry(name: str, kind: str, **changes: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "name": name,
        "kind": kind,
        "owner": "acme",
        "namespace": "acme",
        "layer": "addon",
        "catalog": "https://git.example/acme/catalog.git",
        "ref": "v1.0.0",
        "content": COMMIT,
        "confirmation": CONFIRMED,
    }
    row.update(changes)
    return row


def installation(*rows: dict[str, Any]) -> dict[str, Any]:
    return {"format": "papaia.names-installation/1", "entries": list(rows)}


def test_an_installation_register_loads() -> None:
    register = load_installation_register(
        installation(
            entry("acme-user", "role"),
            entry("svc-acme-sync", "service-account"),
            entry("mcp-acme", "audience"),
            entry(
                "acme-crm-admin",
                "role",
                owner="acme-crm",
                namespace="acme",
                layer="catalog",
                content="sha256:" + "c" * 64,
            ),
        )
    )
    assert register.modules() == frozenset({"acme", "acme-crm"})
    assert register.namespaces() == frozenset({"acme"})
    assert [e.name for e in register.of("acme")] == ["acme-user", "svc-acme-sync", "mcp-acme"]
    found = register.lookup("acme-user", "role")
    assert found is not None
    assert found.exchange_scope is None


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        (entry("acme-x", "role", token_exchange=True), "unknown field token_exchange"),
        (entry("acme-x", "role", chain_holder=True), "unknown field chain_holder"),
        (entry("flow-admin", "role"), "platform register"),
        (entry("acme-x", "role", layer="platform"), "layer"),
        (entry("acme-x", "role", owner="beta"), "does not lie in namespace"),
        (entry("acme-crm-x", "role", owner="acme-crm"), "in layer addon"),
        (entry("acme-x", "role", content="local"), "content"),
        (entry("acme-x", "role", confirmation="b" * 64), "confirmation"),
        (entry("qdrant-x", "role", owner="qdrant", namespace="qdrant"), "platform module"),
        (entry("acme-x", "client"), "only roles"),
    ],
)
def test_a_bad_installation_entry_is_refused(row: dict[str, Any], reason: str) -> None:
    with pytest.raises(InvalidRegister, match=reason):
        load_installation_register(installation(row))


def test_overlapping_namespaces_of_installed_add_ons_are_refused() -> None:
    rows = (
        entry("acme-user", "role"),
        entry("acme-crm-user", "role", owner="acme-crm", namespace="acme-crm"),
    )
    with pytest.raises(InvalidRegister, match="overlaps"):
        load_installation_register(installation(*rows))


def test_one_namespace_of_two_catalogs_is_refused() -> None:
    rows = (
        entry("acme-user", "role"),
        entry("acme-admin", "role", catalog="https://git.example/other.git"),
    )
    with pytest.raises(InvalidRegister, match="belongs to another catalog"):
        load_installation_register(installation(*rows))


def test_the_installation_register_refuses_reserved_modules_of_the_caller() -> None:
    with pytest.raises(InvalidRegister, match="which is taken"):
        load_installation_register(installation(entry("acme-user", "role")), reserved=["acme"])


@pytest.mark.parametrize("data", [[], {"format": "x", "entries": []}, {"entries": "x"}])
def test_a_malformed_installation_register_is_refused(data: Any) -> None:
    with pytest.raises(InvalidRegister):
        load_installation_register(data)


def test_service_accounts_hold_own_or_shared_roles_only() -> None:
    register = load_installation_register(
        installation(
            entry("acme-user", "role"),
            entry("beta-user", "role", owner="beta", namespace="beta"),
        )
    )
    assert frozenset({"prefs-read"}) == SHARED_SERVICE_ACCOUNT_ROLES
    assert register.may_hold("acme", "acme-user")
    assert register.may_hold("acme", "prefs-read")
    assert not register.may_hold("acme", "beta-user")
    assert not register.may_hold("acme", "flow-member")


# --- review follow-ups ----------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "kind", "namespace"),
    [
        ("default-roles-papaia", Kind.ROLE, "default"),
        ("realm-management-x", Kind.ROLE, "realm"),
        ("account-console-x", Kind.ROLE, "account"),
    ],
)
def test_keycloak_built_ins_are_platform_names(name: str, kind: Kind, namespace: str) -> None:
    with pytest.raises(InvalidName):
        validate_installation(name, kind, namespace)


def test_a_built_in_object_name_is_refused_as_such() -> None:
    with pytest.raises(InvalidName, match="platform register"):
        validate_installation("default-roles-papaia", Kind.ROLE, "default")


@pytest.mark.parametrize(
    "namespace", ["wiki", "wiki-write", "knowledge-map", "librechat", "assist-api", "mssql"]
)
def test_systems_of_platform_audiences_and_clients_are_taken(namespace: str) -> None:
    assert namespace_failure(namespace) is not None


@pytest.mark.parametrize(
    ("name", "namespace"), [("svc-acme-prefs", "acme"), ("connections-admin", "connections")]
)
def test_removed_names_stay_removed(name: str, namespace: str) -> None:
    kind = Kind.SERVICE_ACCOUNT if name.startswith("svc-") else Kind.ROLE
    with pytest.raises(InvalidName, match="removed name"):
        validate_installation(name, kind, namespace)


@pytest.mark.parametrize(
    "publisher", ["Acme\u202eHbmG", "Acme\u200bSoftware", "Acme\x7f", "Acme\u0085"]
)
def test_hidden_characters_in_texts_are_refused(publisher: str) -> None:
    with pytest.raises(InvalidRegister, match="no control, format or private-use"):
        load_catalog_register(catalog(publisher=publisher))


def test_a_changed_publisher_needs_a_new_confirmation() -> None:
    current = load_catalog_register(catalog())
    taken_over = load_catalog_register(catalog(serial=4, publisher="Someone Else"))
    assert "publisher or contact changed" in (accepts_update(current, taken_over) or "")


def test_an_owner_that_is_no_module_name_is_refused() -> None:
    data = catalog()
    data["entries"].append({"name": "acme-x", "kind": "role", "owner": "acme-Foo bar"})
    with pytest.raises(InvalidRegister, match="is no module"):
        load_catalog_register(data)


# --- length of module names -----------------------------------------------------


def test_owner_and_modules_are_module_names_within_the_name_limit() -> None:
    long = "acme-" + "a" * 60
    for change in ({"owner": long}, {"modules": [long]}):
        row = {"name": "acme-user", "kind": "role", "owner": "acme", **change}
        with pytest.raises(InvalidRegister, match="no module in the namespaces"):
            load_catalog_register(catalog(entries=[row]))
    with pytest.raises(InvalidRegister, match="does not lie in namespace"):
        load_installation_register(
            installation(entry("acme-user", "role", owner=long, layer="catalog"))
        )
