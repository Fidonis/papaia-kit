"""The personal area of an add-on has an audience of its own (core ADR 0045)."""

from __future__ import annotations

from typing import Any

import pytest

from papaia_kit.conformance import check_manifest_documents
from papaia_kit.names import Kind, exchange_scope, lookup, may_declare
from tests.test_schema_exposes import mcp_entry, me_entry, text

TOOLS = "mcp-espocrm"
PERSONAL = "mcp-espocrm-me"


@pytest.mark.parametrize("kind", [Kind.AUDIENCE, Kind.CLIENT])
def test_the_personal_area_of_espocrm_is_a_bearer_only_resource_server(kind: Kind) -> None:
    entry = lookup(PERSONAL, kind)
    assert entry is not None
    assert entry.owner == "espocrm-mcp-rbac"
    assert not entry.token_exchange
    assert not entry.test_profile_only


@pytest.mark.parametrize(
    ("kind", "name"), [(Kind.AUDIENCE, PERSONAL), (Kind.SCOPE, "aud-mcp-espocrm-me")]
)
def test_only_the_add_on_espocrm_declares_the_audience(kind: Kind, name: str) -> None:
    assert may_declare("espocrm", name, kind)
    assert not may_declare("espocrm-mcp-rbac", name, kind)
    assert not may_declare("acme", name, kind)


def test_the_client_names_no_declaring_module() -> None:
    # The core manages every client of a declaring module once that module is
    # installed; the client follows the declaration of its audience instead.
    entry = lookup(PERSONAL, Kind.CLIENT)
    assert entry is not None
    assert not entry.modules


def test_the_personal_area_of_espocrm_has_its_exchange_scope() -> None:
    assert exchange_scope(PERSONAL) == "aud-mcp-espocrm-me"
    scope = lookup("aud-mcp-espocrm-me", Kind.SCOPE)
    assert scope is not None
    assert scope.owner == "espocrm-mcp-rbac"


def _manifest() -> dict[str, Any]:
    tools = mcp_entry()
    tools.update(id="espocrm.crm", title=text("CRM", "CRM"), audience=TOOLS)
    tools["address"] = {"service": "espocrm-mcp", "port": 8000, "path": "/mcp"}
    personal = me_entry()
    personal.update(id="espocrm.me", title=text("CRM", "CRM"), audience=PERSONAL)
    personal["address"] = {"service": "espocrm-mcp", "port": 8001, "path": "/api/me"}
    return {"name": "espocrm", "exposes": [tools, personal]}


def test_a_manifest_keeps_service_accounts_on_the_tools_beside_a_personal_area() -> None:
    result = check_manifest_documents([("papaia-app.yaml", _manifest())])
    assert result.ok, [(c.name, c.failures) for c in result.cases if not c.ok]


def test_a_manifest_of_another_add_on_cannot_take_the_personal_area() -> None:
    manifest = _manifest()
    manifest["name"] = "acme"
    manifest["exposes"] = [manifest["exposes"][1] | {"id": "acme.me"}]
    result = check_manifest_documents([("papaia-app.yaml", manifest)])
    failures = [f for c in result.cases if not c.ok for f in c.failures]
    assert failures == [
        "exposes/0/audience: 'mcp-espocrm-me' belongs to espocrm-mcp-rbac and may be "
        "declared only by espocrm, not by module 'acme'"
    ]
