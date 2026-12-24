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
    assert may_declare("espocrm-mcp-rbac", PERSONAL, kind)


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
