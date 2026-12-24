"""Register entries that name the modules allowed to declare them (``Entry.modules``).

``owner`` is the accountable repository; ``modules`` lists the module names that
may declare the entry in a manifest. Without the field only the module named like
the owner may (the core's realm sync) and the manifest check keeps the prefix rule.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest
import yaml

from papaia_kit.cli import main
from papaia_kit.conformance import SuiteResult, check_manifest_documents
from papaia_kit.names import (
    REGISTER,
    ROLE_MODULES,
    Entry,
    Kind,
    declarers,
    exchange_scope,
    lookup,
    may_declare,
    validate,
)
from papaia_kit.names._model import MODULE_NAME
from tests.conftest import REPO_ROOT
from tests.schema_helpers import EXAMPLES

PAPERLESS_ROLES = ("paperless-user", "paperless-admin")
PAPERLESS_ADDONS = ("paperless", "paperless-connect")
ROLE_NAME = json.loads(
    (REPO_ROOT / "schemas" / "exposes.v1.schema.json").read_text(encoding="utf-8")
)["$defs"]["RoleName"]["pattern"]

Json = dict[str, Any]


# --- the register ------------------------------------------------------------


@pytest.mark.parametrize("name", PAPERLESS_ROLES)
def test_paperless_roles_are_registered_for_both_add_ons(name: str) -> None:
    entry = lookup(name, Kind.ROLE)
    assert entry is not None
    assert entry.owner == "paperless-mcp-rbac"
    assert entry.modules == frozenset(PAPERLESS_ADDONS)
    assert entry.declarers == PAPERLESS_ADDONS
    assert re.search(ROLE_NAME, name)
    assert validate(name, Kind.ROLE) == name


def test_paperless_is_no_platform_module_prefix() -> None:
    # A prefix in ROLE_MODULES belongs to papaia-<module> only; the add-ons
    # `paperless` and `paperless-connect` would lose their own names.
    assert "paperless" not in ROLE_MODULES


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("mcp-paperless", Kind.AUDIENCE),
        ("mcp-paperless", Kind.CLIENT),
        ("aud-mcp-paperless", Kind.SCOPE),
    ],
)
def test_the_paperless_audience_keeps_its_owner_alone(name: str, kind: Kind) -> None:
    assert declarers(name, kind) == ("paperless-mcp-rbac",)


def test_only_names_of_component_repositories_name_modules() -> None:
    named = {(e.name, e.kind) for e in REGISTER if e.modules}
    assert named == {(n, Kind.ROLE) for n in PAPERLESS_ROLES} | {
        ("mcp-espocrm-me", Kind.AUDIENCE),
        ("aud-mcp-espocrm-me", Kind.SCOPE),
    }


def test_every_listed_module_is_a_module_name() -> None:
    for entry in REGISTER:
        assert all(MODULE_NAME.fullmatch(m) for m in entry.modules), entry.name


def test_an_exchange_scope_follows_the_modules_of_its_audience() -> None:
    for entry in REGISTER:
        if entry.kind is Kind.AUDIENCE:
            scope = lookup(exchange_scope(entry.name), Kind.SCOPE)
            assert scope is not None
            assert scope.modules == entry.modules


# --- the API -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "kind", "expected"),
    [
        ("paperless-user", Kind.ROLE, PAPERLESS_ADDONS),
        ("flow-admin", Kind.ROLE, ("papaia-flow",)),
        ("svc-flow-events", Kind.SERVICE_ACCOUNT, ("papaia-flow",)),
        ("mcp-wiki", Kind.AUDIENCE, ("mediawiki-mcp-rbac",)),
        ("papaia-studio", "audience", ("papaia-studio",)),
    ],
)
def test_declarers_name_the_modules_or_the_owner(
    name: str, kind: Kind | str, expected: tuple[str, ...]
) -> None:
    assert declarers(name, kind) == expected


def test_declarers_of_an_unregistered_name_are_none() -> None:
    assert declarers("probe-reader", Kind.ROLE) is None
    assert declarers("paperless-user", Kind.SERVICE_ACCOUNT) is None
    assert may_declare("probe", "probe-reader", Kind.ROLE) is False


@pytest.mark.parametrize(
    ("module", "name", "allowed"),
    [
        ("paperless", "paperless-user", True),
        ("paperless-connect", "paperless-admin", True),
        ("paperless-mcp-rbac", "paperless-user", False),
        ("papaia-flow", "paperless-user", False),
        ("papaia-flow", "flow-admin", True),
        ("papaia-studio", "flow-admin", False),
    ],
)
def test_may_declare(module: str, name: str, allowed: bool) -> None:
    assert may_declare(module, name, Kind.ROLE) is allowed


@pytest.mark.parametrize(
    "modules",
    [
        {"paperless"},
        ("paperless",),
        frozenset({"Paperless"}),
        frozenset({"paperless-"}),
        frozenset({"paperless connect"}),
        frozenset({7}),
    ],
)
def test_an_entry_refuses_modules_that_are_no_module_names(modules: Any) -> None:
    with pytest.raises(ValueError, match="modules must be a frozenset of module names"):
        Entry("x-member", Kind.ROLE, "papaia", "test", modules=modules)


def test_cli_lists_the_modules(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["names", "list", "--kind", "role"]) == 0
    rows = {row["name"]: row for row in json.loads(capsys.readouterr().out)}
    assert rows["paperless-user"]["modules"] == list(PAPERLESS_ADDONS)
    assert rows["flow-admin"]["modules"] == []


# --- the manifest check --------------------------------------------------------


def manifest(module: str, *roles: str) -> Json:
    document: Json = yaml.safe_load(
        (EXAMPLES / "probe.papaia-app.yaml").read_text(encoding="utf-8")
    )
    document["name"] = module
    entry = document["exposes"][0]
    entry["roles"] = [{"name": n, "title": {"de": "Rolle", "en": "Role"}} for n in roles]
    entry.pop("service_accounts", None)
    return document


def names_failures(result: SuiteResult) -> list[str]:
    return [m for case in result.cases if case.name == "names" for m in case.failures]


def check(document: Json) -> SuiteResult:
    return check_manifest_documents([("m.yaml", document)])


@pytest.mark.parametrize("module", PAPERLESS_ADDONS)
def test_a_listed_module_declares_the_role(module: str) -> None:
    assert names_failures(check(manifest(module, *PAPERLESS_ROLES))) == []


@pytest.mark.parametrize("module", ["paperless-mcp-rbac", "paperless-archive", "probe"])
def test_another_module_is_refused_with_the_listed_modules(module: str) -> None:
    (message,) = names_failures(check(manifest(module, "paperless-user")))
    assert message == (
        "exposes/0/roles/0/name: 'paperless-user' belongs to paperless-mcp-rbac and may be "
        f"declared only by paperless, paperless-connect, not by module {module!r}"
    )


def test_an_entry_without_modules_keeps_the_prefix_rule() -> None:
    assert names_failures(check(manifest("papaia-flow", "flow-admin"))) == []
    (message,) = names_failures(check(manifest("papaia-studio", "flow-admin")))
    assert message == (
        "exposes/0/roles/0/name: 'flow-admin' does not belong to module 'papaia-studio' "
        "(expected prefix 'studio-')"
    )


def test_a_service_account_of_a_listed_module_holds_the_role() -> None:
    document = manifest("paperless-connect")
    del document["exposes"][0]["roles"]
    document["exposes"][0]["service_accounts"] = [
        {
            "id": "svc-paperless-connect-sync",
            "title": {"de": "Abgleich", "en": "Sync"},
            "purpose": {"de": "Abgleich", "en": "Sync"},
            "roles": ["paperless-user"],
        }
    ]
    failures = names_failures(check(document))
    assert not [f for f in failures if "paperless-user" in f], failures
