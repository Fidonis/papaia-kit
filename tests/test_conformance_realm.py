"""Realm suite: exchange clients versus audiences (separation rule, security 1.2)."""

from __future__ import annotations

import copy
import http.server
import json
import threading
import xml.etree.ElementTree as ET  # noqa: S405 - parses the suite's own output
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from papaia_kit.cli import main
from papaia_kit.conformance import (
    CHAIN_HOLDER,
    CHAT_RELAY,
    EXCHANGE_AUDIENCES,
    REALM_CHECKS,
    RealmError,
    UrllibFetch,
    audiences,
    check_realm,
    check_realm_export_file,
    exchange_clients,
    load_realm_export,
    read_realm_admin,
    realm_from_export,
)
from papaia_kit.conformance.result import SuiteResult
from tests.conftest import FIXTURES
from tests.realm_admin import FakeAdmin

REALM_OK = FIXTURES / "realm" / "realm-ok.json"
TE = "standard.token.exchange.enabled"
# Stands in for a client secret or a token in the realm; never committed as a real value.
SENTINEL = "sentinel-" + "x" * 24
BASE = "https://id.example.org"

Export = dict[str, Any]


def base() -> Export:
    document: Export = json.loads(REALM_OK.read_text(encoding="utf-8"))
    return document


def client(document: Export, cid: str) -> dict[str, Any]:
    return next(c for c in document["clients"] if c["clientId"] == cid)


def failures(result: SuiteResult, check: str) -> tuple[str, ...]:
    (item,) = [c for c in result.cases if c.name == check]
    return item.failures


def run(document: Export) -> SuiteResult:
    return check_realm(realm_from_export(document), source="papaia")


# -- named fixtures of the ticket ---------------------------------------------


def flow_with_exchange() -> Export:
    """ISB-T19: the resource server ``flow`` holds the exchange right."""
    document = base()
    client(document, "flow")["attributes"][TE] = "true"
    return document


def chain_holder_on_second_client() -> Export:
    document = base()
    client(document, "flow-console")["attributes"]["papaia.chain-holder"] = "true"
    return document


def aud_default_scope_on_exchange_client() -> Export:
    document = base()
    client(document, "flow-console")["defaultClientScopes"].append("aud-flow")
    return document


def role_audience_on_exchange_client() -> Export:
    """``flow-engine`` owns a client role that is in the scope of ``librechat``, whose
    default scope ``roles`` carries the audience resolve mapper."""
    document = base()
    document["roles"]["client"]["flow-engine"] = [{"name": "runner"}]
    document["clientScopeMappings"]["flow-engine"] = [{"client": "librechat", "roles": ["runner"]}]
    return document


# -- the correct realm ----------------------------------------------------------


def test_correct_realm_passes_every_check() -> None:
    result = run(base())
    assert result.ok, [c.failures for c in result.failed]
    assert result.name == "realm"
    assert tuple(c.name for c in result.cases) == REALM_CHECKS[1:]
    assert {c.group for c in result.cases} == {"papaia"}


def test_intersection_of_exchange_clients_and_audiences_is_the_chain_holder() -> None:
    realm = realm_from_export(base())
    found = audiences(realm)
    assert exchange_clients(realm) & found.keys() == {CHAIN_HOLDER}
    assert CHAIN_HOLDER == "papaia-data"
    assert {"flow", "papaia-data", "mcp-paperless", "papaia-audit"} <= found.keys()
    # librechat has the client role of mcp-qdrant in scope and the audience resolve mapper
    assert any("audience resolve" in source for source in found["mcp-qdrant"])
    assert "flow-engine" not in found
    assert "librechat" not in exchange_clients(realm)


def with_chat_relay() -> Export:
    """The core chat relay as the core sets it up (core ADR 0029): the chat token carries
    the relay's audience through a scope on ``librechat``, and the relay's client
    exchanges for one add-on audience."""
    document = base()
    document["clientScopes"].append(
        {
            "name": "aud-papaia-chat-relay",
            "protocol": "openid-connect",
            "attributes": {"include.in.token.scope": "true"},
            "protocolMappers": [
                {
                    "name": "audience papaia-chat-relay",
                    "protocol": "openid-connect",
                    "protocolMapper": "oidc-audience-mapper",
                    "config": {
                        "included.client.audience": CHAT_RELAY,
                        "access.token.claim": "true",
                        "id.token.claim": "false",
                    },
                }
            ],
        }
    )
    client(document, "librechat")["defaultClientScopes"].append("aud-papaia-chat-relay")
    relay = copy.deepcopy(client(document, "papaia-data"))
    relay["clientId"] = CHAT_RELAY
    relay["attributes"] = {TE: "true"}
    relay["optionalClientScopes"] = ["aud-mcp-paperless"]
    document["clients"].append(relay)
    return document


def test_the_chat_relay_is_the_second_named_exception() -> None:
    document = with_chat_relay()
    realm = realm_from_export(document)
    assert exchange_clients(realm) & audiences(realm).keys() == {CHAIN_HOLDER, CHAT_RELAY}
    assert {"papaia-data", "papaia-chat-relay"} == EXCHANGE_AUDIENCES
    result = run(document)
    assert result.ok, [c.failures for c in result.failed]


def test_another_exchange_client_next_to_the_relay_still_fails() -> None:
    document = with_chat_relay()
    client(document, "librechat")["defaultClientScopes"].append("aud-papaia-studio-gateway")
    document["clientScopes"].append(
        {
            "name": "aud-papaia-studio-gateway",
            "protocol": "openid-connect",
            "attributes": {"include.in.token.scope": "true"},
            "protocolMappers": [
                {
                    "name": "audience papaia-studio-gateway",
                    "protocol": "openid-connect",
                    "protocolMapper": "oidc-audience-mapper",
                    "config": {
                        "included.client.audience": "papaia-studio-gateway",
                        "access.token.claim": "true",
                        "id.token.claim": "false",
                    },
                }
            ],
        }
    )
    (message,) = failures(run(document), "separation")
    assert "'papaia-studio-gateway'" in message


# -- preferences readers (core ADR 0046) ------------------------------------------

READER = "mcp-paperless"
READER_POLICY = f"prefs-read-{READER}"


def with_prefs_reader(cid: str = READER) -> Export:
    """A tool server as the core sets it up once its pairing with prefs is confirmed."""
    document = base()
    server = client(document, cid)
    server["attributes"].update({TE: "true", "papaia.prefs-reader": "true"})
    server.update(
        bearerOnly=False,
        clientAuthenticatorType="client-jwt",
        standardFlowEnabled=False,
        implicitFlowEnabled=False,
        directAccessGrantsEnabled=False,
        serviceAccountsEnabled=False,
        publicClient=False,
        fullScopeAllowed=False,
        defaultClientScopes=[],
        optionalClientScopes=["aud-papaia-prefs"],
    )
    document["clientScopes"].append(
        {
            "name": "aud-papaia-prefs",
            "protocol": "openid-connect",
            "attributes": {"include.in.token.scope": "true"},
            "protocolMappers": [
                {
                    "name": "audience papaia-prefs",
                    "protocol": "openid-connect",
                    "protocolMapper": "oidc-audience-mapper",
                    "config": {
                        "included.client.audience": "papaia-prefs",
                        "access.token.claim": "true",
                        "id.token.claim": "false",
                    },
                }
            ],
        }
    )
    attributes = json.dumps([{"key": "papaia.prefs-reader", "value": "true"}])
    document["clientPolicies"]["policies"].append(
        {
            "name": f"prefs-read-{cid}",
            "enabled": True,
            "conditions": [
                {"condition": "client-attributes", "configuration": {"attributes": attributes}}
            ],
        }
    )
    return document


def test_a_preferences_reader_may_exchange_and_be_an_audience() -> None:
    document = with_prefs_reader()
    realm = realm_from_export(document)
    assert exchange_clients(realm) & audiences(realm).keys() == {CHAIN_HOLDER, READER}
    result = run(document)
    assert result.ok, [c.failures for c in result.failed]


def test_a_reader_that_is_not_set_up_for_the_exchange_passes() -> None:
    """Without the pairing the tool server stays the bearer-only client it was."""
    result = run(base())
    assert failures(result, "prefs-reader") == ()


def _other_audience_scope(server: dict[str, Any], document: Export) -> None:
    server["optionalClientScopes"].append("aud-mcp-qdrant")


def _no_scope(server: dict[str, Any], document: Export) -> None:
    server["optionalClientScopes"] = []


def _no_attribute(server: dict[str, Any], document: Export) -> None:
    del server["attributes"]["papaia.prefs-reader"]


def _client_secret(server: dict[str, Any], document: Export) -> None:
    server["clientAuthenticatorType"] = "client-secret"


def _service_account(server: dict[str, Any], document: Export) -> None:
    server["serviceAccountsEnabled"] = True


def _flag_missing(server: dict[str, Any], document: Export) -> None:
    del server["standardFlowEnabled"]


def _offline_access(server: dict[str, Any], document: Export) -> None:
    server["optionalClientScopes"].append("offline_access")


def _no_policy(server: dict[str, Any], document: Export) -> None:
    document["clientPolicies"]["policies"].pop()


def _disabled_policy(server: dict[str, Any], document: Export) -> None:
    document["clientPolicies"]["policies"][-1]["enabled"] = False


def _audience_mapper(audience: str) -> dict[str, Any]:
    return {
        "name": f"audience {audience}",
        "protocol": "openid-connect",
        "protocolMapper": "oidc-audience-mapper",
        "config": {"included.client.audience": audience, "access.token.claim": "true"},
    }


def _optional_scope_with_an_audience(server: dict[str, Any], document: Export) -> None:
    document["clientScopes"].append(
        {
            "name": "extra",
            "protocol": "openid-connect",
            "attributes": {},
            "protocolMappers": [_audience_mapper("mcp-qdrant")],
        }
    )
    server["optionalClientScopes"].append("extra")


def _second_audience_of_the_scope(server: dict[str, Any], document: Export) -> None:
    scope = next(s for s in document["clientScopes"] if s["name"] == "aud-papaia-prefs")
    scope["protocolMappers"].append(_audience_mapper("mcp-qdrant"))


def _public_client(server: dict[str, Any], document: Export) -> None:
    server["publicClient"] = True


def _device_grant(server: dict[str, Any], document: Export) -> None:
    server["attributes"]["oauth2.device.authorization.grant.enabled"] = "true"


def _ciba_grant(server: dict[str, Any], document: Export) -> None:
    server["attributes"]["oidc.ciba.grant.enabled"] = "true"


@pytest.mark.parametrize(
    ("deviation", "problem"),
    [
        (_other_audience_scope, "as its only optional aud-* scope"),
        (_optional_scope_with_an_audience, "can get a token with the audience 'mcp-qdrant'"),
        (_second_audience_of_the_scope, "can get a token with the audience 'mcp-qdrant'"),
        (_public_client, "has publicClient on"),
        (_device_grant, "has oauth2.device.authorization.grant.enabled on"),
        (_ciba_grant, "has oidc.ciba.grant.enabled on"),
        (_no_scope, "has none"),
        (_no_attribute, "does not carry papaia.prefs-reader=true"),
        (_client_secret, "does not authenticate with private_key_jwt"),
        (_service_account, "has serviceAccountsEnabled on"),
        (_flag_missing, "has standardFlowEnabled on"),
        (_offline_access, "has the scope 'offline_access'"),
        (_no_policy, f"has no enabled client policy '{READER_POLICY}'"),
        (_disabled_policy, f"has no enabled client policy '{READER_POLICY}'"),
    ],
)
def test_a_reader_set_up_differently_is_no_exception(
    deviation: Callable[[dict[str, Any], Export], None], problem: str
) -> None:
    document = with_prefs_reader()
    deviation(client(document, READER), document)
    result = run(document)
    assert any(problem in m for m in failures(result, "prefs-reader")), failures(
        result, "prefs-reader"
    )
    assert any(repr(READER) in m for m in failures(result, "separation"))


def test_an_unregistered_reader_is_no_exception() -> None:
    """The attribute alone admits nobody: the naming register names the readers."""
    document = with_prefs_reader("mcp-qdrant")
    result = run(document)
    (message,) = failures(result, "prefs-reader")
    assert "'mcp-qdrant' carries papaia.prefs-reader" in message
    assert any("'mcp-qdrant'" in m for m in failures(result, "separation"))


def test_the_attribute_off_is_no_claim() -> None:
    document = base()
    client(document, "librechat")["attributes"]["papaia.prefs-reader"] = "false"
    assert failures(run(document), "prefs-reader") == ()


def test_a_reader_with_an_audience_in_its_default_token_still_fails() -> None:
    document = with_prefs_reader()
    client(document, READER)["defaultClientScopes"].append("aud-flow")
    result = run(document)
    assert any(repr(READER) in m for m in failures(result, "exchange-default-scopes"))


# -- failing fixtures -------------------------------------------------------------


def test_flow_with_exchange_right_fails_with_the_offending_pair() -> None:
    result = run(flow_with_exchange())
    assert not result.ok
    messages = failures(result, "separation")
    assert any("'flow'" in m and "'aud-flow'" in m for m in messages)
    assert [c.name for c in result.failed] == ["separation"]


def test_flow_with_exchange_right_fails_even_without_being_an_audience() -> None:
    """Ä-37: Flow's only exchange client is ``flow-engine``, never ``flow``."""
    document = flow_with_exchange()
    document["clientScopes"] = [s for s in document["clientScopes"] if s["name"] != "aud-flow"]
    client(document, "flow-console")["optionalClientScopes"].remove("aud-flow")
    assert "flow" not in audiences(realm_from_export(document))
    (message,) = failures(run(document), "separation")
    assert "'flow'" in message
    assert "'flow-engine'" in message


def test_chain_holder_attribute_on_a_second_client_fails() -> None:
    result = run(chain_holder_on_second_client())
    (message,) = failures(result, "chain-holder")
    assert "'flow-console'" in message
    assert [c.name for c in result.failed] == ["chain-holder"]


def test_aud_default_scope_on_an_exchange_client_fails() -> None:
    result = run(aud_default_scope_on_exchange_client())
    (message,) = failures(result, "exchange-default-scopes")
    assert "'flow-console'" in message
    assert "'aud-flow'" in message
    assert [c.name for c in result.failed] == ["exchange-default-scopes"]


def test_client_role_audience_of_an_exchange_client_fails() -> None:
    result = run(role_audience_on_exchange_client())
    (message,) = failures(result, "separation")
    assert "'flow-engine'" in message
    assert "audience resolve" in message
    assert "'librechat'" in message
    assert failures(result, "never-audience")


def test_client_role_reached_through_a_composite_realm_role_is_an_audience() -> None:
    document = base()
    document["roles"]["client"]["papaia-me"] = [{"name": "reader"}]
    document["roles"]["realm"].append(
        {
            "name": "me-bundle",
            "composite": True,
            "composites": {"client": {"papaia-me": ["reader"]}},
        }
    )
    document["scopeMappings"].append({"client": "librechat", "roles": ["me-bundle"]})
    (message,) = failures(run(document), "separation")
    assert "'papaia-me'" in message


def test_client_role_in_the_scope_of_a_client_scope_is_an_audience() -> None:
    document = base()
    document["roles"]["client"]["assist-gate"] = [{"name": "holder"}]
    document["clientScopeMappings"]["assist-gate"] = [{"clientScope": "roles", "roles": ["holder"]}]
    (message,) = failures(run(document), "separation")
    assert "'assist-gate'" in message


def test_full_scope_brings_every_client_role_into_scope() -> None:
    document = base()
    document["roles"]["client"]["papaia-manager"] = [{"name": "operator"}]
    client(document, "librechat")["fullScopeAllowed"] = True
    (message,) = failures(run(document), "separation")
    assert "'papaia-manager'" in message


def test_missing_full_scope_flag_counts_as_full_scope() -> None:
    document = base()
    document["roles"]["client"]["papaia-manager"] = [{"name": "operator"}]
    del client(document, "librechat")["fullScopeAllowed"]
    assert failures(run(document), "separation")


def test_client_role_without_reachable_audience_resolve_mapper_is_no_audience() -> None:
    document = base()
    document["roles"]["client"]["flow-engine"] = [{"name": "runner"}]
    # mcp-paperless has the role in scope but no scope with the audience resolve mapper
    document["clientScopeMappings"]["flow-engine"] = [
        {"client": "mcp-paperless", "roles": ["runner"]}
    ]
    result = run(document)
    assert result.ok, [c.failures for c in result.failed]


def test_audience_resolve_mapper_directly_on_a_client_counts() -> None:
    document = base()
    document["roles"]["client"]["flow-engine"] = [{"name": "runner"}]
    document["clientScopeMappings"]["flow-engine"] = [
        {"client": "mcp-paperless", "roles": ["runner"]}
    ]
    client(document, "mcp-paperless")["protocolMappers"] = [
        {"name": "resolve", "protocolMapper": "oidc-audience-resolve-mapper", "config": {}}
    ]
    assert failures(run(document), "separation")


def test_chain_holder_without_exchange_right_fails_the_expected_intersection() -> None:
    document = base()
    del client(document, "papaia-data")["attributes"][TE]
    (message,) = failures(run(document), "separation")
    assert "'papaia-data'" in message


def test_custom_audience_on_a_client_counts() -> None:
    document = base()
    client(document, "librechat")["protocolMappers"] = [
        {
            "name": "custom",
            "protocolMapper": "oidc-audience-mapper",
            "config": {"included.custom.audience": "papaia-me"},
        }
    ]
    (message,) = failures(run(document), "separation")
    assert "'papaia-me'" in message
    assert "'custom'" in message


def test_never_audience_clients_fail_even_without_exchange_right() -> None:
    document = base()
    del client(document, "papaia-data-ui")["attributes"][TE]
    scope = copy.deepcopy(
        next(s for s in document["clientScopes"] if s["name"] == "aud-papaia-data")
    )
    scope["name"] = "aud-papaia-data-ui"
    scope["protocolMappers"][0]["config"]["included.client.audience"] = "papaia-data-ui"
    document["clientScopes"].append(scope)
    result = run(document)
    assert failures(result, "separation") == ()
    (message,) = failures(result, "never-audience")
    assert "'papaia-data-ui'" in message


def test_fixed_audience_mapper_on_an_exchange_client_fails() -> None:
    document = base()
    client(document, "papaia-studio-gateway")["protocolMappers"] = [
        {
            "name": "studio audience",
            "protocolMapper": "oidc-audience-mapper",
            "config": {"included.client.audience": "papaia-studio"},
        }
    ]
    (message,) = failures(run(document), "exchange-default-scopes")
    assert "'papaia-studio-gateway'" in message


def test_default_scope_with_an_audience_mapper_on_an_exchange_client_fails() -> None:
    document = base()
    scope = copy.deepcopy(next(s for s in document["clientScopes"] if s["name"] == "aud-flow"))
    scope["name"] = "flow-extra"
    document["clientScopes"].append(scope)
    client(document, "papaia-me")["defaultClientScopes"].append("flow-extra")
    (message,) = failures(run(document), "exchange-default-scopes")
    assert "'flow-extra'" in message


def test_client_policy_limited_only_by_grant_type_fails() -> None:
    document = base()
    document["clientPolicies"]["policies"].append(
        {
            "name": "flow-downscope",
            "enabled": True,
            "conditions": [{"condition": "grant-type", "configuration": {}}],
        }
    )
    document["clientPolicies"]["policies"].append({"name": "empty", "conditions": []})
    messages = failures(run(document), "client-policies")
    assert len(messages) == 2
    assert "'flow-downscope'" in messages[0]
    assert "'empty'" in messages[1]


def test_realm_without_client_policies_passes_that_check() -> None:
    document = base()
    del document["clientPolicies"]
    assert failures(run(document), "client-policies") == ()


# -- own client roles -----------------------------------------------------------------


def chain_holder_audience_only_through_own_roles() -> Export:
    """``papaia-data`` has no audience mapper anywhere; it has full scope, own roles
    and the default scope ``roles`` with the audience resolve mapper."""
    document = base()
    for scope in document["clientScopes"]:
        if scope["name"] == "aud-papaia-data":
            scope["protocolMappers"] = []
    document["roles"]["client"]["papaia-data"] = [{"name": "steward"}]
    client(document, "papaia-data")["fullScopeAllowed"] = True
    return document


def test_own_client_roles_never_make_a_client_its_own_audience() -> None:
    document = chain_holder_audience_only_through_own_roles()
    assert "papaia-data" not in audiences(realm_from_export(document))
    (message,) = failures(run(document), "separation")
    assert "'papaia-data'" in message
    assert "is no audience" in message


def test_own_client_roles_in_scope_mappings_are_no_audience_either() -> None:
    document = base()
    document["roles"]["client"]["librechat"] = [{"name": "chat"}]
    document["clientScopeMappings"]["librechat"] = [{"client": "librechat", "roles": ["chat"]}]
    assert "librechat" not in audiences(realm_from_export(document))


# -- other mappers that write the aud claim ------------------------------------------------


def _with_default_scope_mapper(mapper: dict[str, Any]) -> Export:
    document = base()
    for scope in document["clientScopes"]:
        if scope["name"] == "papaia-person":
            scope["protocolMappers"].append(mapper)
    return document


def test_hardcoded_aud_claim_counts_as_an_audience() -> None:
    document = _with_default_scope_mapper(
        {
            "name": "sneaky",
            "protocolMapper": "oidc-hardcoded-claim-mapper",
            "config": {"claim.name": "aud", "claim.value": "flow-engine"},
        }
    )
    assert "flow-engine" in audiences(realm_from_export(document))
    result = run(document)
    assert any("'flow-engine'" in m and "'sneaky'" in m for m in failures(result, "separation"))
    assert any("'flow-engine'" in m for m in failures(result, "never-audience"))
    assert any("'sneaky'" in m for m in failures(result, "exchange-default-scopes"))


def test_hardcoded_aud_claim_with_a_list_counts_every_value() -> None:
    document = _with_default_scope_mapper(
        {
            "name": "sneaky",
            "protocolMapper": "oidc-hardcoded-claim-mapper",
            "config": {"claim.name": "AUD", "claim.value": '["papaia-me", "flow-console"]'},
        }
    )
    found = audiences(realm_from_export(document))
    assert {"papaia-me", "flow-console"} <= found.keys()


@pytest.mark.parametrize(
    "mapper",
    [
        {
            "name": "sneaky",
            "protocolMapper": "oidc-usermodel-attribute-mapper",
            "config": {"user.attribute": "target", "claim.name": "aud"},
        },
        {
            "name": "sneaky",
            "protocolMapper": "oidc-hardcoded-claim-mapper",
            "config": {"claim.name": "aud.extra", "claim.value": "x"},
        },
        {
            "name": "sneaky",
            "protocolMapper": "oidc-hardcoded-claim-mapper",
            "config": {"claim.name": "aud", "claim.value": "{not a name}"},
        },
        {
            "name": "sneaky",
            "protocolMapper": "oidc-script-based-protocol-mapper",
            "config": {"claim.name": "anything"},
        },
        {"name": "sneaky", "protocolMapper": "script-audience.js", "config": {}},
    ],
    ids=["attribute", "nested", "unreadable-value", "script", "script-provider"],
)
def test_mapper_that_writes_aud_with_unknown_values_fails(mapper: dict[str, Any]) -> None:
    result = run(_with_default_scope_mapper(mapper))
    for check in ("separation", "never-audience", "exchange-default-scopes"):
        assert any("'sneaky'" in m for m in failures(result, check)), check


def test_mapper_writing_another_claim_is_no_audience() -> None:
    document = base()
    result = run(document)
    assert result.ok
    # the fixture's person id mapper writes claim person_id; the role mappers write roles
    assert "person_id" not in audiences(realm_from_export(document))


# -- default audiences of exchange clients ---------------------------------------------------


@pytest.mark.parametrize("change", ["true", "missing"])
def test_exchange_client_with_full_scope_fails(change: str) -> None:
    """(A) ``assist-gate`` with full scope has every client role, here the role of
    ``mcp-qdrant``, in scope of the audience resolve mapper of its default scope."""
    document = base()
    if change == "true":
        client(document, "assist-gate")["fullScopeAllowed"] = True
    else:
        del client(document, "assist-gate")["fullScopeAllowed"]
    messages = failures(run(document), "exchange-default-scopes")
    assert any("'assist-gate'" in m and "fullScopeAllowed" in m for m in messages)
    assert any("'assist-gate'" in m and "'mcp-qdrant'" in m for m in messages)


def test_client_role_in_a_default_scope_is_a_default_audience_of_exchange_clients() -> None:
    """(E) A default scope with a client-role scope mapping puts that client into the
    default token of every exchange client that also reaches the resolve mapper."""
    document = base()
    document["roles"]["client"]["papaia-studio"] = [{"name": "editor"}]
    document["clientScopeMappings"]["papaia-studio"] = [
        {"clientScope": "papaia-person", "roles": ["editor"]}
    ]
    messages = failures(run(document), "exchange-default-scopes")
    offenders = {
        cid
        for cid in ("papaia-me", "assist-gate", "papaia-manager")
        for m in messages
        if f"'{cid}'" in m
    }
    assert offenders == {"papaia-me", "assist-gate", "papaia-manager"}
    assert all("'papaia-studio'" in m for m in messages)
    # flow-engine has papaia-person but no audience resolve mapper by default
    assert not any("'flow-engine'" in m for m in messages)


def test_client_role_reached_only_through_an_optional_scope_is_no_default_audience() -> None:
    document = base()
    document["roles"]["client"]["papaia-studio"] = [{"name": "editor"}]
    document["clientScopeMappings"]["papaia-studio"] = [
        {"clientScope": "aud-mcp-paperless", "roles": ["editor"]}
    ]
    assert failures(run(document), "exchange-default-scopes") == ()


def test_client_role_scope_mapping_of_an_exchange_client_is_a_default_audience() -> None:
    document = base()
    document["roles"]["client"]["papaia-studio"] = [{"name": "editor"}]
    document["clientScopeMappings"]["papaia-studio"] = [
        {"client": "papaia-me", "roles": ["editor"]}
    ]
    (message,) = failures(run(document), "exchange-default-scopes")
    assert "'papaia-me'" in message
    assert "'papaia-studio'" in message


# -- own composite roles ---------------------------------------------------------------------


def own_composite_role(cid: str, target: str, role: str) -> Export:
    """``cid`` owns the composite role ``own-comp`` holding ``target/role``; with
    ``fullScopeAllowed`` false a client's own roles are always in scope, with their
    composites expanded."""
    document = base()
    document["roles"]["client"].setdefault(target, []).append({"name": role})
    document["roles"]["client"].setdefault(cid, []).append(
        {"name": "own-comp", "composite": True, "composites": {"client": {target: [role]}}}
    )
    return document


def test_own_composite_role_makes_the_other_client_an_audience() -> None:
    document = own_composite_role("librechat", "flow-engine", "run")
    found = audiences(realm_from_export(document))
    assert any("'librechat'" in s for s in found["flow-engine"])
    result = run(document)
    assert any("'flow-engine'" in m for m in failures(result, "separation"))
    assert any("'flow-engine'" in m for m in failures(result, "never-audience"))


def test_own_composite_role_is_in_the_default_token_of_an_exchange_client() -> None:
    document = own_composite_role("papaia-me", "papaia-studio", "editor")
    (message,) = failures(run(document), "exchange-default-scopes")
    assert "'papaia-me'" in message
    assert "'papaia-studio'" in message


def test_own_composite_role_of_only_own_roles_is_no_audience() -> None:
    document = own_composite_role("librechat", "librechat", "chat")
    assert "librechat" not in audiences(realm_from_export(document))
    assert run(document).ok


# -- mappers that add roles -------------------------------------------------------------------

HARDCODED_ROLE = "oidc-hardcoded-role-mapper"
ROLE_NAME = "oidc-role-name-mapper"


def _role_mapper(kind: str, value: str | None) -> dict[str, Any]:
    key = "role" if kind == HARDCODED_ROLE else "new.role.name"
    config = {"role": "user"} if kind == ROLE_NAME else {}
    if value is not None:
        config[key] = value
    return {"name": "injector", "protocolMapper": kind, "config": config}


@pytest.mark.parametrize("kind", [HARDCODED_ROLE, ROLE_NAME])
def test_role_mapper_on_a_client_with_the_resolve_mapper_makes_an_audience(kind: str) -> None:
    document = base()
    client(document, "librechat")["protocolMappers"] = [_role_mapper(kind, "flow-engine.run")]
    found = audiences(realm_from_export(document))
    assert any("'injector'" in s for s in found["flow-engine"])
    result = run(document)
    assert any("'flow-engine'" in m for m in failures(result, "separation"))
    assert any("'flow-engine'" in m for m in failures(result, "never-audience"))


@pytest.mark.parametrize("kind", [HARDCODED_ROLE, ROLE_NAME])
def test_role_mapper_in_a_default_scope_is_in_the_default_token(kind: str) -> None:
    document = _with_default_scope_mapper(_role_mapper(kind, "papaia-studio.editor"))
    messages = failures(run(document), "exchange-default-scopes")
    offenders = {
        cid
        for cid in ("papaia-me", "assist-gate", "papaia-manager", "flow-engine")
        for m in messages
        if f"'{cid}'" in m
    }
    # flow-engine reaches the mapper but no audience resolve mapper
    assert offenders == {"papaia-me", "assist-gate", "papaia-manager"}
    assert all("'papaia-studio'" in m and "'injector'" in m for m in messages)


@pytest.mark.parametrize("kind", [HARDCODED_ROLE, ROLE_NAME])
def test_role_mapper_without_a_reachable_resolve_mapper_is_no_audience(kind: str) -> None:
    document = base()
    client(document, "mcp-paperless")["protocolMappers"] = [_role_mapper(kind, "flow-engine.run")]
    assert run(document).ok


@pytest.mark.parametrize("kind", [HARDCODED_ROLE, ROLE_NAME])
@pytest.mark.parametrize("value", ["user", "offline_access", "librechat.own"])
def test_role_mapper_naming_a_realm_role_or_an_own_role_is_no_audience(
    kind: str, value: str
) -> None:
    document = base()
    client(document, "librechat")["protocolMappers"] = [_role_mapper(kind, value)]
    assert run(document).ok


@pytest.mark.parametrize("kind", [HARDCODED_ROLE, ROLE_NAME])
def test_role_mapper_naming_a_composite_realm_role_expands_it(kind: str) -> None:
    document = base()
    document["roles"]["client"]["flow-engine"] = [{"name": "run"}]
    document["roles"]["realm"].append(
        {"name": "bundle", "composite": True, "composites": {"client": {"flow-engine": ["run"]}}}
    )
    client(document, "librechat")["protocolMappers"] = [_role_mapper(kind, "bundle")]
    assert any("'injector'" in s for s in audiences(realm_from_export(document))["flow-engine"])


@pytest.mark.parametrize("kind", [HARDCODED_ROLE, ROLE_NAME])
@pytest.mark.parametrize(
    "value", [None, "", "no-such-client.run"], ids=["missing", "empty", "dotted"]
)
def test_role_mapper_with_a_role_that_cannot_be_resolved_fails(
    kind: str, value: str | None
) -> None:
    result = run(_with_default_scope_mapper(_role_mapper(kind, value)))
    for check in ("separation", "never-audience", "exchange-default-scopes"):
        assert any("'injector'" in m for m in failures(result, check)), check


# -- mapper types the suite does not know --------------------------------------------------------


def test_unknown_mapper_type_on_an_exchange_client_fails() -> None:
    document = base()
    client(document, "flow-engine")["protocolMappers"] = [
        {"name": "custom", "protocolMapper": "custom-aud-mapper", "config": {}}
    ]
    result = run(document)
    for check in ("separation", "never-audience", "exchange-default-scopes"):
        assert any("'custom-aud-mapper'" in m for m in failures(result, check)), check


def test_unknown_mapper_type_out_of_reach_of_exchange_clients_fails_separation() -> None:
    document = base()
    client(document, "mcp-paperless")["protocolMappers"] = [
        {"name": "custom", "protocolMapper": "custom-aud-mapper"}
    ]
    result = run(document)
    assert any("'custom'" in m for m in failures(result, "separation"))
    assert any("'custom'" in m for m in failures(result, "never-audience"))
    assert failures(result, "exchange-default-scopes") == ()


def test_mappers_of_another_protocol_are_ignored() -> None:
    document = base()
    document["clientScopes"].append(
        {
            "name": "role_list",
            "protocol": "saml",
            "protocolMappers": [
                {"name": "role list", "protocol": "saml", "protocolMapper": "saml-role-list-mapper"}
            ],
        }
    )
    client(document, "papaia-me")["defaultClientScopes"].append("role_list")
    assert run(document).ok


def test_known_built_in_mapper_types_pass() -> None:
    document = base()
    kinds = [
        "oidc-sub-mapper",
        "oidc-usersessionmodel-note-mapper",
        "oidc-acr-mapper",
        "oidc-allowed-origins-mapper",
        "oidc-full-name-mapper",
        "oidc-usermodel-property-mapper",
        "oidc-address-mapper",
        "oidc-group-membership-mapper",
        "oidc-organization-membership-mapper",
    ]
    client(document, "librechat")["protocolMappers"] = [
        {"name": kind, "protocolMapper": kind, "protocol": "openid-connect", "config": {}}
        for kind in kinds
    ]
    assert run(document).ok


# -- client policies: configuration of the limiting conditions ------------------------------


def _policy(*conditions: dict[str, Any], name: str = "probe") -> Export:
    document = base()
    document["clientPolicies"]["policies"].append(
        {"name": name, "enabled": True, "conditions": list(conditions)}
    )
    return document


GRANT = {"condition": "grant-type", "configuration": {"type": ["refresh_token"]}}


@pytest.mark.parametrize(
    "condition",
    [
        {
            "condition": "client-scopes",
            "configuration": {"scopes": ["aud-flow"], "is-negative-logic": True},
        },
        {
            "condition": "client-scopes",
            "configuration": {"scopes": ["aud-flow"], "is-negative-logic": "true"},
        },
        {"condition": "client-roles", "configuration": {"roles": []}},
        {"condition": "client-roles", "configuration": {}},
        {"condition": "client-roles"},
        {"condition": "client-attributes", "configuration": {"attributes": "[]"}},
        {"condition": "client-attributes", "configuration": {"attributes": []}},
    ],
    ids=[
        "negated",
        "negated-string",
        "empty-roles",
        "no-roles",
        "no-configuration",
        "empty-attributes-text",
        "empty-attributes",
    ],
)
def test_unlimited_limiting_condition_fails(condition: dict[str, Any]) -> None:
    (message,) = failures(run(_policy(condition, GRANT)), "client-policies")
    assert "'probe'" in message


@pytest.mark.parametrize(
    "condition",
    [
        {"condition": "client-roles", "configuration": {"roles": ["flow-runner"]}},
        {
            "condition": "client-scopes",
            "configuration": {"scopes": ["aud-flow"], "type": "Optional"},
        },
        {
            "condition": "client-attributes",
            "configuration": {"attributes": [{"key": "papaia.module", "value": "flow"}]},
        },
    ],
    ids=["roles", "scopes", "attributes"],
)
def test_limiting_condition_with_named_values_passes(condition: dict[str, Any]) -> None:
    assert failures(run(_policy(condition, GRANT)), "client-policies") == ()


def test_one_valid_limiting_condition_is_enough() -> None:
    negated = {
        "condition": "client-scopes",
        "configuration": {"scopes": ["aud-flow"], "is-negative-logic": True},
    }
    roles = {"condition": "client-roles", "configuration": {"roles": ["flow-runner"]}}
    assert failures(run(_policy(negated, roles, GRANT)), "client-policies") == ()


def test_disabled_and_global_policies_are_checked_as_well() -> None:
    document = _policy(GRANT, name="disabled")
    document["clientPolicies"]["policies"][-1]["enabled"] = False
    document["clientPolicies"]["globalPolicies"] = [
        {"name": "global", "enabled": True, "conditions": [GRANT]}
    ]
    messages = failures(run(document), "client-policies")
    assert len(messages) == 2
    assert "'disabled'" in messages[0]
    assert "'global'" in messages[1]


@pytest.mark.parametrize(
    ("condition", "configuration"),
    [
        ("client-roles", []),
        ("client-roles", {"roles": "flow-runner"}),
        ("client-roles", {"roles": [7]}),
        ("client-scopes", {"is-negative-logic": 1, "scopes": ["a"]}),
        ("client-attributes", {"attributes": "{"}),
        ("client-attributes", {"attributes": 7}),
    ],
)
def test_malformed_condition_configuration_is_rejected(
    condition: str, configuration: object
) -> None:
    document = _policy({"condition": condition, "configuration": configuration})
    with pytest.raises(RealmError, match="probe"):
        realm_from_export(document)


# -- input at the boundary ----------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda d: d.update(realm=7), "realm"),
        (lambda d: d.update(clients={}), "clients"),
        (lambda d: client(d, "flow").update(clientId="bad\nname"), "clientId"),
        (lambda d: client(d, "flow").update(clientId="x" * 256), "clientId"),
        (lambda d: d["clients"].append(copy.deepcopy(client(d, "flow"))), "duplicate"),
        (lambda d: client(d, "flow").update(attributes={TE: True}), "attributes"),
        (lambda d: client(d, "flow").update(defaultClientScopes="aud-flow"), "defaultClientScopes"),
        (lambda d: client(d, "flow").update(fullScopeAllowed="no"), "fullScopeAllowed"),
        (lambda d: d["clientScopes"][0].update(protocolMappers=[{"name": 1}]), "protocolMappers"),
        (lambda d: d["scopeMappings"].append({"roles": ["user"]}), "scopeMappings"),
        (lambda d: d["roles"]["realm"].append({"name": ""}), "roles"),
        (lambda d: d["clientPolicies"].update(policies={}), "clientPolicies"),
    ],
)
def test_malformed_export_is_rejected_with_the_place(
    change: Callable[[Export], None], expected: str
) -> None:
    document = base()
    change(document)
    with pytest.raises(RealmError, match=expected):
        realm_from_export(document)


def test_export_that_is_not_an_object_is_rejected() -> None:
    with pytest.raises(RealmError):
        realm_from_export([])


@pytest.mark.parametrize(
    "raw",
    [
        b'{"realm": "papaia", "realm": "other"}',
        b'{"realm": "papaia", "x": NaN}',
        b"\xff\xfe",
        b"[]",
        b"",
    ],
)
def test_export_file_must_be_strict_json(tmp_path: Path, raw: bytes) -> None:
    path = tmp_path / "realm.json"
    path.write_bytes(raw)
    with pytest.raises(RealmError):
        load_realm_export(path)
    result = check_realm_export_file(path)
    assert [c.name for c in result.cases] == ["load"]
    assert not result.ok


def test_export_file_size_is_bounded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("papaia_kit.conformance.realm.MAX_EXPORT_BYTES", 100)
    path = tmp_path / "realm.json"
    path.write_text(json.dumps(base()), encoding="utf-8")
    with pytest.raises(RealmError, match="larger"):
        load_realm_export(path)


def test_messages_never_carry_secrets_of_the_export(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    document = role_audience_on_exchange_client()
    client(document, "flow")["attributes"][TE] = "true"
    client(document, "librechat")["secret"] = SENTINEL
    client(document, "flow")["attributes"]["client.secret.rotated"] = SENTINEL
    document["users"] = [{"username": "anna", "credentials": [{"value": SENTINEL}]}]
    document["clientScopes"][0]["protocolMappers"][0]["config"]["note"] = SENTINEL
    path = tmp_path / "realm.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    junit = tmp_path / "junit.xml"
    assert main(["conformance", "realm", "--export", str(path), "--junit", str(junit)]) == 1
    captured = capsys.readouterr()
    assert SENTINEL not in captured.out + captured.err
    assert SENTINEL.encode() not in junit.read_bytes()


# -- command line ---------------------------------------------------------------------


def test_cli_passes_for_the_correct_realm(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    junit = tmp_path / "junit.xml"
    assert main(["conformance", "realm", "--export", str(REALM_OK), "--junit", str(junit)]) == 0
    out = capsys.readouterr().out
    assert "exchange clients and audiences intersect in {papaia-data}" in out
    assert f"conformance realm: {len(REALM_CHECKS) - 1} checks, 0 failed" in out
    root = ET.fromstring(junit.read_bytes())  # noqa: S314 - the suite's own output
    (suite,) = root
    assert suite.get("name") == "realm"
    assert {c.get("classname") for c in suite} == {"realm.papaia"}


@pytest.mark.parametrize(
    "variant",
    [
        flow_with_exchange,
        chain_holder_on_second_client,
        aud_default_scope_on_exchange_client,
        role_audience_on_exchange_client,
    ],
)
def test_cli_fails_for_each_broken_fixture(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], variant: Callable[[], Export]
) -> None:
    path = tmp_path / "realm.json"
    path.write_text(json.dumps(variant()), encoding="utf-8")
    assert main(["conformance", "realm", "--export", str(path)]) == 1
    assert "FAIL papaia " in capsys.readouterr().err


def test_cli_reports_an_unreadable_export_as_a_failed_load(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "realm.json"
    path.write_text("{", encoding="utf-8")
    assert main(["conformance", "realm", "--export", str(path)]) == 1
    assert "FAIL realm.json load" in capsys.readouterr().err


def test_cli_needs_exactly_one_source(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["conformance", "realm"])
    assert exc.value.code == 2
    with pytest.raises(SystemExit) as exc:
        main(["conformance", "realm", "--export", "a.json", "--admin-url", BASE])
    assert exc.value.code == 2


def test_cli_admin_mode_needs_a_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("PAPAIA_KIT_ADMIN_TOKEN", raising=False)
    assert main(["conformance", "realm", "--admin-url", BASE]) == 2
    assert "token" in capsys.readouterr().err


def test_cli_admin_mode_reads_the_token_file_and_never_prints_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeAdmin(flow_with_exchange())
    monkeypatch.setattr("papaia_kit.cli.UrllibFetch", lambda: fake)
    token = tmp_path / "token"
    token.write_text(SENTINEL + "\n", encoding="utf-8")
    code = main(["conformance", "realm", "--admin-url", BASE, "--token-file", str(token)])
    assert code == 1
    captured = capsys.readouterr()
    assert SENTINEL not in captured.out + captured.err
    assert all(h["Authorization"] == f"Bearer {SENTINEL}" for _, h in fake.requests)


def test_cli_admin_mode_reads_the_token_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeAdmin(base())
    monkeypatch.setattr("papaia_kit.cli.UrllibFetch", lambda: fake)
    monkeypatch.setenv("PAPAIA_KIT_ADMIN_TOKEN", SENTINEL)
    assert main(["conformance", "realm", "--admin-url", BASE, "--realm", "papaia"]) == 0
    assert SENTINEL not in capsys.readouterr().out


@pytest.mark.parametrize("timeout", ["nan", "inf", "-1", "0", "301", "soon"])
def test_cli_rejects_a_timeout_out_of_range(
    timeout: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PAPAIA_KIT_ADMIN_TOKEN", SENTINEL)
    with pytest.raises(SystemExit) as exc:
        main(["conformance", "realm", "--admin-url", BASE, "--timeout", timeout])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "--timeout" in err
    assert "Traceback" not in err


def test_cli_accepts_a_timeout_in_range(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeAdmin(base())
    monkeypatch.setattr("papaia_kit.cli.UrllibFetch", lambda: fake)
    monkeypatch.setenv("PAPAIA_KIT_ADMIN_TOKEN", SENTINEL)
    assert main(["conformance", "realm", "--admin-url", BASE, "--timeout", "300"]) == 0
    capsys.readouterr()


def test_cli_admin_mode_reports_an_unreachable_admin_api(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeAdmin(base(), base="https://other.example.org")
    monkeypatch.setattr("papaia_kit.cli.UrllibFetch", lambda: fake)
    monkeypatch.setenv("PAPAIA_KIT_ADMIN_TOKEN", SENTINEL)
    assert main(["conformance", "realm", "--admin-url", BASE]) == 2
    err = capsys.readouterr().err
    assert "404" in err
    assert SENTINEL not in err


# -- admin API reader ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "variant",
    [
        base,
        flow_with_exchange,
        chain_holder_on_second_client,
        aud_default_scope_on_exchange_client,
        role_audience_on_exchange_client,
        lambda: own_composite_role("librechat", "flow-engine", "run"),
        lambda: own_composite_role("papaia-me", "papaia-studio", "editor"),
    ],
)
def test_admin_reader_sees_the_same_realm_as_the_export(variant: Callable[[], Export]) -> None:
    document = variant()
    fake = FakeAdmin(document)
    from_admin = read_realm_admin(BASE, "papaia", SENTINEL, fetch=fake)
    from_export = realm_from_export(document)
    assert audiences(from_admin) == audiences(from_export)
    assert exchange_clients(from_admin) == exchange_clients(from_export)
    left = check_realm(from_admin, source="papaia")
    right = check_realm(from_export, source="papaia")
    assert left.cases == right.cases


def test_admin_reader_only_reads_with_the_bearer_token() -> None:
    fake = FakeAdmin(base())
    read_realm_admin(BASE + "/", "papaia", SENTINEL, fetch=fake)
    assert fake.requests
    for url, headers in fake.requests:
        assert url.startswith(f"{BASE}/admin/realms/papaia/")
        assert headers == {"Authorization": f"Bearer {SENTINEL}", "Accept": "application/json"}


def test_admin_reader_reads_global_client_policies_too() -> None:
    document = base()
    document["clientPolicies"]["globalPolicies"] = [
        {"name": "global", "enabled": True, "conditions": [GRANT]}
    ]
    fake = FakeAdmin(document)
    realm = read_realm_admin(BASE, "papaia", SENTINEL, fetch=fake)
    assert any(
        u.endswith("/client-policies/policies?include-global-policies=true")
        for u, _ in fake.requests
    )
    (message,) = failures(check_realm(realm, source="papaia"), "client-policies")
    assert "'global'" in message


def test_admin_reader_pages_through_clients(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("papaia_kit.conformance.realm.PAGE_SIZE", 4)
    fake = FakeAdmin(base())
    realm = read_realm_admin(BASE, "papaia", SENTINEL, fetch=fake)
    assert len(realm.clients) == len(base()["clients"])
    pages = [u for u, _ in fake.requests if "/clients?" in u]
    assert len(pages) == len(base()["clients"]) // 4 + 1


def test_admin_reader_reports_status_without_the_token() -> None:
    fake = FakeAdmin(base())
    fake.overrides[f"{BASE}/admin/realms/papaia/client-scopes"] = (403, b'{"error":"forbidden"}')
    with pytest.raises(RealmError, match="403") as exc:
        read_realm_admin(BASE, "papaia", SENTINEL, fetch=fake)
    assert SENTINEL not in str(exc.value)


def test_admin_reader_rejects_a_malformed_answer() -> None:
    fake = FakeAdmin(base())
    fake.overrides[f"{BASE}/admin/realms/papaia/client-scopes"] = (200, b'{"a": 1, "a": 2}')
    with pytest.raises(RealmError):
        read_realm_admin(BASE, "papaia", SENTINEL, fetch=fake)


@pytest.mark.parametrize(
    "url",
    [
        "http://id.example.org",
        "ftp://id.example.org",
        "https://user:pw@id.example.org",
        "https://id.example.org?x=1",
        "https://id.example.org#f",
        "https://",
        "id.example.org",
        "http://localhost:8080",
        "http://LOCALHOST",
        "http://localhost.",
        "http://127.0.0.1.example.org",
    ],
)
def test_admin_url_is_checked(url: str) -> None:
    with pytest.raises(RealmError, match="admin URL"):
        read_realm_admin(url, "papaia", SENTINEL, fetch=FakeAdmin(base()))


@pytest.mark.parametrize("realm", ["", "a/b", "..", "x" * 256, "pa paia"])
def test_realm_name_is_checked(realm: str) -> None:
    with pytest.raises(RealmError, match="realm name"):
        read_realm_admin(BASE, realm, SENTINEL, fetch=FakeAdmin(base()))


@pytest.mark.parametrize("token", ["", "q7 z9", "x" * 20000, "q7z9\n"])
def test_token_is_checked_and_never_echoed(token: str) -> None:
    with pytest.raises(RealmError, match="token") as exc:
        read_realm_admin(BASE, "papaia", token, fetch=FakeAdmin(base()))
    if token.strip():
        assert token.strip() not in str(exc.value)


# -- standard library transport against a loopback server -------------------------------


class _Handler(http.server.BaseHTTPRequestHandler):
    routes: dict[str, tuple[int, dict[str, str], bytes]] = {}

    def do_GET(self) -> None:  # noqa: N802 - name required by the base class
        status, headers, body = self.routes.get(self.path, (404, {}, b"{}"))
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        return


@pytest.fixture
def loopback() -> Iterator[str]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def test_urllib_fetch_reads_a_loopback_answer(loopback: str) -> None:
    _Handler.routes = {"/ok": (200, {}, b"[]")}
    assert UrllibFetch().get(f"{loopback}/ok", {}, 5.0) == (200, b"[]")


def test_urllib_fetch_follows_no_redirect(loopback: str) -> None:
    _Handler.routes = {"/moved": (302, {"Location": "/ok"}, b""), "/ok": (200, {}, b"[]")}
    status, _ = UrllibFetch().get(f"{loopback}/moved", {}, 5.0)
    assert status == 302


def test_urllib_fetch_bounds_the_answer(loopback: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(UrllibFetch, "MAX_RESPONSE", 10)
    _Handler.routes = {"/big": (200, {}, b"[" + b"1," * 20 + b"1]")}
    with pytest.raises(OSError, match="larger"):
        UrllibFetch().get(f"{loopback}/big", {}, 5.0)


def test_plain_http_is_allowed_only_on_loopback(loopback: str) -> None:
    _Handler.routes = {}
    with pytest.raises(RealmError, match="404"):
        read_realm_admin(loopback, "papaia", SENTINEL, fetch=UrllibFetch())


@pytest.mark.parametrize("url", ["http://127.0.0.1:8080", "http://127.0.0.2", "http://[::1]:8080"])
def test_plain_http_is_accepted_on_a_literal_loopback_address(url: str) -> None:
    fake = FakeAdmin(base(), base=url.rstrip("/"))
    read_realm_admin(url, "papaia", SENTINEL, fetch=fake)
    assert fake.requests
