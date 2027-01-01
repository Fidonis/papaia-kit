"""Naming register for clients, audiences, scopes, roles and service accounts (V-12)."""

from __future__ import annotations

import json
from collections import Counter

import pytest

from papaia_kit.cli import main
from papaia_kit.names import (
    BUILTIN,
    OWNERS,
    REGISTER,
    REMOVED,
    ROLE_MODULES,
    Entry,
    InvalidClaims,
    InvalidName,
    Kind,
    builtin,
    declarers,
    entries,
    exchange_scope,
    has_exchange_prefix,
    is_valid,
    lookup,
    may_declare,
    person_id,
    successor,
    transitional,
    validate,
)

# Names the specification fixes for the reference stack (architecture V-12,
# security 1.2, 1.3, 1.9, architecture A-02). The register must carry each one.
SPEC_AUDIENCES = (
    "flow",
    "papaia-flow-use",
    "papaia-flow-me",
    "assist-api",
    "papaia-connect",
    "papaia-data",
    "papaia-studio",
    "papaia-studio-assist",
    "papaia-studio-me",
    "papaia-studio-builder-mcp",
    "papaia-work-me",
    "papaia-prefs",
    "papaia-audit",
    "mcp-paperless",
    "mcp-qdrant",
    "mcp-qdrant-ingest",
    "mcp-knowledge-map",
    "mcp-mssql",
    "mcp-wiki",
)
SPEC_CLIENTS = (
    "papaia-studio-gateway",
    "papaia-studio-builder-mcp",
    "papaia-data",
    "papaia-data-ui",
    "papaia-me",
    "flow",
    "flow-engine",
    "flow-console",
    "flow-cli",
    "papaia-flow-mcp-chat",
    "assist-api",
    "assist-gate",
    "papaia-manager",
    "librechat",
)
SPEC_ROLES = (
    "studio-member",
    "studio-author",
    "studio-reviewer",
    "studio-admin",
    "data-member",
    "data-author",
    "data-reviewer",
    "data-admin",
    "flow-member",
    "flow-author",
    "flow-reviewer",
    "flow-admin",
    "assist-member",
    "assist-admin",
    "prefs-read",
    "user",
    "papaia-admin",
    "papaia-auditor",
    "papaia-operator",
    "papaia-confirm",
    "papaia-legal-hold",
)
SPEC_SERVICE_ACCOUNTS = (
    "svc-flow-events",
    "svc-flow-d1",
    "svc-assist-notify",
    "svc-flow-notify",
    "svc-studio-notify",
    "svc-papaia-lifecycle",
    "svc-papaia-people",
)
TICKET_ADDITIONS = (
    ("papaia-data-ui", Kind.CLIENT),
    ("papaia-replay", Kind.SERVICE),
    ("papaia-docker-gate", Kind.SERVICE),
    ("svc-studio-notify", Kind.SERVICE_ACCOUNT),
    ("papaia-sql-uplink", Kind.NETWORK),
    ("papaia-replay-net", Kind.NETWORK),
    ("papaia-replay-chat-net", Kind.NETWORK),
    ("papaia-replay-gw-net", Kind.NETWORK),
    ("papaia-docker-gate-net", Kind.NETWORK),
)

# (name, kind, successor named in the rejection)
REMOVED_CASES = (
    ("data", Kind.AUDIENCE, "papaia-data"),
    ("data", Kind.CLIENT, "papaia-data"),
    ("aud-data", Kind.SCOPE, "aud-papaia-data"),
    ("wiki-mcp", Kind.AUDIENCE, "mcp-wiki"),
    ("wiki-mcp", Kind.CLIENT, "mcp-wiki"),
    ("aud-wiki-mcp", Kind.SCOPE, "aud-mcp-wiki"),
    ("aud-studio", Kind.SCOPE, "aud-papaia-studio"),
    ("papaia-flow-console", Kind.CLIENT, "flow-console"),
    ("svc-assist-prefs", Kind.SERVICE_ACCOUNT, "svc-assist-notify"),
    ("svc-flow-prefs", Kind.SERVICE_ACCOUNT, "svc-flow-notify"),
    ("svc-studio-prefs", Kind.SERVICE_ACCOUNT, "svc-studio-notify"),
    ("svc-assist-prefs", Kind.CLIENT, "svc-assist-notify"),
    ("flow", Kind.SCOPE, "aud-flow"),
    ("papaia-connections", Kind.AUDIENCE, "papaia-connect"),
    ("papaia-connections", Kind.CLIENT, "papaia-connect"),
    ("aud-papaia-connections", Kind.SCOPE, "aud-papaia-connect"),
    ("connections-admin", Kind.ROLE, "connect-admin"),
)


def _names(kind: Kind) -> set[str]:
    return {e.name for e in entries(kind)}


# --- register: every entry validates -------------------------------------


@pytest.mark.parametrize("entry", REGISTER, ids=lambda e: f"{e.kind}:{e.name}")
def test_every_register_entry_validates(entry: Entry) -> None:
    assert validate(entry.name, entry.kind) == entry.name
    assert is_valid(entry.name, entry.kind)


@pytest.mark.parametrize("entry", REGISTER, ids=lambda e: f"{e.kind}:{e.name}")
def test_every_register_entry_names_a_known_owner(entry: Entry) -> None:
    assert entry.owner in OWNERS
    assert entry.purpose.strip()


def test_register_has_no_duplicates() -> None:
    counts = Counter((e.name, e.kind) for e in REGISTER)
    assert [key for key, n in counts.items() if n > 1] == []


@pytest.mark.parametrize("name", SPEC_AUDIENCES)
def test_specified_audience_is_registered(name: str) -> None:
    assert lookup(name, Kind.AUDIENCE) is not None


@pytest.mark.parametrize("name", SPEC_CLIENTS)
def test_specified_client_is_registered(name: str) -> None:
    assert lookup(name, Kind.CLIENT) is not None


@pytest.mark.parametrize("name", SPEC_ROLES)
def test_specified_role_is_registered(name: str) -> None:
    assert lookup(name, Kind.ROLE) is not None


@pytest.mark.parametrize("name", SPEC_SERVICE_ACCOUNTS)
def test_specified_service_account_is_registered(name: str) -> None:
    assert lookup(name, Kind.SERVICE_ACCOUNT) is not None


@pytest.mark.parametrize(("name", "kind"), TICKET_ADDITIONS)
def test_register_additions_are_present(name: str, kind: Kind) -> None:
    assert lookup(name, kind) is not None


def test_every_audience_has_exactly_its_exchange_scope() -> None:
    scopes = _names(Kind.SCOPE)
    for audience in _names(Kind.AUDIENCE):
        assert f"aud-{audience}" in scopes
    aud_scopes = {s for s in scopes if s.startswith("aud-")}
    assert aud_scopes == {exchange_scope(a) for a in _names(Kind.AUDIENCE)}


def test_flow_has_no_unprefixed_scope() -> None:
    assert "flow" not in _names(Kind.SCOPE)
    assert "aud-flow" in _names(Kind.SCOPE)


def test_only_the_named_exceptions_are_both_exchange_client_and_audience() -> None:
    # The chain holder papaia-data and the core chat relay (core ADR 0029).
    exchanging = {e.name for e in entries(Kind.CLIENT) if e.token_exchange}
    assert exchanging & _names(Kind.AUDIENCE) == {"papaia-data", "papaia-chat-relay"}


def test_token_exchange_flag_is_only_set_on_clients() -> None:
    assert all(e.kind is Kind.CLIENT for e in REGISTER if e.token_exchange)


def test_data_ui_is_a_client_and_never_an_audience() -> None:
    client = lookup("papaia-data-ui", Kind.CLIENT)
    assert client is not None
    assert client.token_exchange
    assert lookup("papaia-data-ui", Kind.AUDIENCE) is None


def test_removed_names_are_not_registered() -> None:
    registered = {(e.name, e.kind) for e in REGISTER}
    for name, kind, _ in REMOVED_CASES:
        assert (name, kind) not in registered


def test_test_client_is_registered_for_the_test_profile_only() -> None:
    client = lookup("papaia-kit-testclient", Kind.CLIENT)
    assert client is not None
    assert client.owner == "papaia-kit"
    assert client.test_profile_only
    assert client.token_exchange
    probe_user = lookup("probe-user", Kind.ROLE)
    assert probe_user is not None
    assert probe_user.owner == "probe"
    others = [e for e in REGISTER if e.test_profile_only]
    assert others == [client, probe_user]


# Keycloak objects every realm carries; listed as built-in, never managed. The
# scope offline_access is registered as a managed scope instead.
KEYCLOAK_BUILTIN_SCOPES = (
    "acr",
    "address",
    "basic",
    "email",
    "microprofile-jwt",
    "organization",
    "phone",
    "profile",
    "role_list",
    "roles",
    "service_account",
    "web-origins",
)
KEYCLOAK_BUILTIN_ROLES = ("offline_access", "uma_authorization", "default-roles-papaia")


@pytest.mark.parametrize("name", KEYCLOAK_BUILTIN_SCOPES)
def test_keycloak_builtin_scope_is_listed_as_not_managed(name: str) -> None:
    entry = builtin(name, Kind.SCOPE)
    assert entry is not None
    assert entry.owner == "papaia"
    assert "built-in, not managed" in entry.purpose


@pytest.mark.parametrize("name", KEYCLOAK_BUILTIN_ROLES)
def test_keycloak_builtin_role_is_listed_as_not_managed(name: str) -> None:
    entry = builtin(name, Kind.ROLE)
    assert entry is not None
    assert "built-in, not managed" in entry.purpose


def test_builtin_objects_are_not_names_to_create() -> None:
    assert builtin("flow-admin", Kind.ROLE) is None
    assert builtin("profile", Kind.ROLE) is None
    assert not is_valid("profile", Kind.SCOPE)
    assert not is_valid("uma_authorization", Kind.ROLE)
    assert all(e.owner in OWNERS for e in BUILTIN)
    assert {(e.name, e.kind) for e in BUILTIN}.isdisjoint((e.name, e.kind) for e in REGISTER)


def test_wiki_mcp_is_transitional_until_the_end_of_stage_one() -> None:
    for name, kind in (("wiki-mcp", Kind.AUDIENCE), ("wiki-mcp", Kind.CLIENT)):
        removed = transitional(name, kind, stage=1)
        assert removed is not None
        assert removed.until_stage == 1
        assert transitional(name, kind, stage=0) is not None
        assert transitional(name, kind, stage=2) is None
        assert not is_valid(name, kind)
    assert transitional("aud-wiki-mcp", Kind.SCOPE, stage=1) is not None
    assert transitional("aud-wiki-mcp", Kind.SCOPE, stage=2) is None


@pytest.mark.parametrize("stage", [-1, True, "1", None])
def test_transition_stage_must_be_a_non_negative_integer(stage: object) -> None:
    with pytest.raises(TypeError, match="stage"):
        transitional("wiki-mcp", Kind.AUDIENCE, stage=stage)  # type: ignore[arg-type]


def test_other_removed_names_have_no_transition() -> None:
    assert transitional("data", Kind.AUDIENCE, stage=0) is None
    assert transitional("aud-studio", Kind.SCOPE, stage=0) is None
    assert transitional("mcp-wiki", Kind.AUDIENCE, stage=0) is None


def _owner(name: str, kind: Kind) -> str:
    entry = lookup(name, kind)
    assert entry is not None, (name, kind)
    return entry.owner


def test_the_connection_register_is_papaia_connect() -> None:
    assert _owner("papaia-connect", Kind.AUDIENCE) == "papaia-connect"
    assert _owner("papaia-connect", Kind.CLIENT) == "papaia-connect"
    assert exchange_scope("papaia-connect") == "aud-papaia-connect"
    assert _owner("connect-admin", Kind.ROLE) == "papaia-connect"
    assert "connect" in ROLE_MODULES
    assert "connections" not in ROLE_MODULES
    assert "papaia-connect" in OWNERS
    assert "papaia-connections" not in OWNERS
    assert transitional("papaia-connections", Kind.AUDIENCE, stage=0) is None


def test_the_workplace_is_registered() -> None:
    # papaia-work: a BFF that exchanges the person's token per target and is never an audience; its
    # roles follow <module>-<role> with the module `work`.
    client = lookup("papaia-work", Kind.CLIENT)
    assert client is not None
    assert (client.owner, client.token_exchange) == ("papaia-work", True)
    assert lookup("papaia-work", Kind.AUDIENCE) is None
    with pytest.raises(InvalidName):
        exchange_scope("papaia-work")
    for role in ("work-user", "work-admin"):
        assert _owner(role, Kind.ROLE) == "papaia-work"
        assert validate(role, Kind.ROLE) == role
    assert "work" in ROLE_MODULES
    assert "papaia-work" in OWNERS


@pytest.mark.parametrize("kind", [Kind.AUDIENCE, Kind.CLIENT])
def test_the_espocrm_mcp_server_is_a_bearer_only_resource_server(kind: Kind) -> None:
    entry = lookup("mcp-espocrm", kind)
    assert entry is not None
    assert entry.owner == "espocrm-mcp-rbac"
    assert not entry.token_exchange
    assert not entry.test_profile_only
    assert validate("mcp-espocrm", kind) == "mcp-espocrm"


def test_the_espocrm_mcp_server_has_its_exchange_scope() -> None:
    assert exchange_scope("mcp-espocrm") == "aud-mcp-espocrm"
    assert _owner("aud-mcp-espocrm", Kind.SCOPE) == "espocrm-mcp-rbac"
    assert validate("aud-mcp-espocrm", Kind.SCOPE) == "aud-mcp-espocrm"


def test_the_espocrm_add_on_roles_are_registered() -> None:
    for role in ("espocrm-user", "espocrm-admin"):
        assert _owner(role, Kind.ROLE) == "espocrm"
        assert validate(role, Kind.ROLE) == role
    assert {"espocrm", "espocrm-mcp-rbac"} <= OWNERS
    # The roles are valid because they are registered. A prefix in ROLE_MODULES
    # belongs to papaia-<module> only, so the add-on keeps its name `espocrm`
    # and an unregistered espocrm role stays rejected.
    assert "espocrm" not in ROLE_MODULES
    assert not is_valid("espocrm-reader", Kind.ROLE)


def test_the_knowledge_service_account_of_flow_is_registered() -> None:
    # A workflow that reads the knowledge base without a person runs as this
    # account (papaia-flow#169); apart from svc-flow-events, so that runs
    # started by webhooks and schedules reach no documents.
    assert _owner("svc-flow-knowledge", Kind.SERVICE_ACCOUNT) == "papaia-flow"
    assert validate("svc-flow-knowledge", Kind.SERVICE_ACCOUNT) == "svc-flow-knowledge"
    assert declarers("svc-flow-knowledge", Kind.SERVICE_ACCOUNT) == ("papaia-flow",)
    assert may_declare("papaia-flow", "svc-flow-knowledge", Kind.SERVICE_ACCOUNT)
    assert not may_declare("papaia-studio", "svc-flow-knowledge", Kind.SERVICE_ACCOUNT)


def test_the_mail_service_account_of_flow_is_registered() -> None:
    # A workflow that works on a team mailbox through an add-on runs as this
    # account; apart from svc-flow-events and svc-flow-knowledge, so that runs
    # started by webhooks and schedules reach no mailbox.
    assert _owner("svc-flow-mail", Kind.SERVICE_ACCOUNT) == "papaia-flow"
    assert validate("svc-flow-mail", Kind.SERVICE_ACCOUNT) == "svc-flow-mail"
    assert declarers("svc-flow-mail", Kind.SERVICE_ACCOUNT) == ("papaia-flow",)
    assert may_declare("papaia-flow", "svc-flow-mail", Kind.SERVICE_ACCOUNT)
    assert not may_declare("papaia-studio", "svc-flow-mail", Kind.SERVICE_ACCOUNT)


def test_the_rag_ingester_service_account_is_registered() -> None:
    # The core profile `rag` runs the ingester as the module papaia-rag; the
    # connection register refuses a service client the register does not list.
    assert "papaia-rag" in OWNERS
    assert _owner("svc-rag-ingest", Kind.SERVICE_ACCOUNT) == "papaia-rag"
    assert validate("svc-rag-ingest", Kind.SERVICE_ACCOUNT) == "svc-rag-ingest"
    assert declarers("svc-rag-ingest", Kind.SERVICE_ACCOUNT) == ("papaia-rag",)
    assert may_declare("papaia-rag", "svc-rag-ingest", Kind.SERVICE_ACCOUNT)
    assert not may_declare("papaia-flow", "svc-rag-ingest", Kind.SERVICE_ACCOUNT)


@pytest.mark.parametrize("kind", [Kind.AUDIENCE, Kind.CLIENT])
def test_the_manager_service_api_is_a_bearer_only_resource_server(kind: Kind) -> None:
    entry = lookup("papaia-manager-api", kind)
    assert entry is not None
    assert entry.owner == "papaia-manager"
    assert not entry.token_exchange
    assert not entry.test_profile_only
    assert validate("papaia-manager-api", kind) == "papaia-manager-api"


def test_the_manager_service_api_has_its_exchange_scope() -> None:
    assert exchange_scope("papaia-manager-api") == "aud-papaia-manager-api"
    assert _owner("aud-papaia-manager-api", Kind.SCOPE) == "papaia-manager"
    # The Manager's own client exchanges tokens and stays no audience.
    assert lookup("papaia-manager", Kind.AUDIENCE) is None


def test_removed_list_names_each_successor() -> None:
    for removed in REMOVED:
        assert removed.successor
        assert removed.reason.strip()


# --- rules -----------------------------------------------------------------


@pytest.mark.parametrize(("name", "kind", "succ"), REMOVED_CASES)
def test_removed_name_is_rejected_with_hint_to_successor(name: str, kind: Kind, succ: str) -> None:
    with pytest.raises(InvalidName) as exc:
        validate(name, kind)
    assert exc.value.name == name
    assert exc.value.kind is kind
    assert exc.value.successor == succ
    assert f"use {succ!r}" in str(exc.value)
    assert not is_valid(name, kind)
    assert successor(name, kind) == succ


@pytest.mark.parametrize(("name", "kind", "succ"), REMOVED_CASES)
def test_successor_hint_is_itself_valid(name: str, kind: Kind, succ: str) -> None:
    assert is_valid(succ, kind)


def test_scope_hint_never_points_to_an_invalid_audience() -> None:
    # papaia-flow-console is replaced by the client flow-console, which is never
    # an audience, so aud-flow-console is no valid successor.
    assert not is_valid("aud-flow-console", Kind.SCOPE)
    with pytest.raises(InvalidName) as exc:
        validate("aud-papaia-flow-console", Kind.SCOPE)
    assert exc.value.successor is None
    assert "use " not in str(exc.value)
    assert successor("aud-papaia-flow-console", Kind.SCOPE) is None


def test_successor_is_none_for_a_valid_name() -> None:
    assert successor("mcp-wiki", Kind.AUDIENCE) is None
    assert successor("flow", Kind.AUDIENCE) is None


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("mcp-probe-demo", Kind.AUDIENCE),
        ("mcp-probe-demo", Kind.CLIENT),
        ("papaia-knowledge", Kind.AUDIENCE),
        ("papaia-flow-reports", Kind.CLIENT),
        ("svc-flow-invoices", Kind.SERVICE_ACCOUNT),
        ("svc-flow-invoices", Kind.CLIENT),
        ("aud-mcp-probe-demo", Kind.SCOPE),
        ("flow-viewer", Kind.ROLE),
        ("me-viewer", Kind.ROLE),
        ("manager-viewer", Kind.ROLE),
        ("prefs-write", Kind.ROLE),
        ("papaia-viewer", Kind.ROLE),
        ("papaia-example", Kind.SERVICE),
        ("papaia-example-net", Kind.NETWORK),
    ],
)
def test_unregistered_name_following_the_rule_is_valid(name: str, kind: Kind) -> None:
    assert validate(name, kind) == name


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("wiki", Kind.AUDIENCE),  # no rule prefix and not an existing name
        ("assist-gate", Kind.AUDIENCE),  # client with token exchange, never an audience
        ("papaia-data-ui", Kind.AUDIENCE),
        ("flow-console", Kind.AUDIENCE),
        ("papaia-studio-gateway", Kind.AUDIENCE),
        ("svc-flow-events", Kind.AUDIENCE),
        ("aud-flow", Kind.AUDIENCE),
        ("flow-reports", Kind.CLIENT),  # new clients follow papaia-<module>[-<surface>]
        ("aud-flow", Kind.CLIENT),
        ("aud-", Kind.SCOPE),
        ("aud-aud-flow", Kind.SCOPE),
        ("aud-assist-gate", Kind.SCOPE),
        ("profile", Kind.SCOPE),
        ("admin", Kind.ROLE),
        ("aud-flow", Kind.ROLE),
        ("svc-flow-events", Kind.ROLE),
        ("mcp-paperless", Kind.ROLE),
        ("foo-bar", Kind.ROLE),  # prefix is no module
        ("wiki-admin", Kind.ROLE),
        ("svc-flow", Kind.SERVICE_ACCOUNT),  # purpose missing
        ("flow-events", Kind.SERVICE_ACCOUNT),
        ("replay", Kind.SERVICE),
        ("replay-net", Kind.NETWORK),
    ],
)
def test_name_breaking_the_rule_is_rejected(name: str, kind: Kind) -> None:
    with pytest.raises(InvalidName):
        validate(name, kind)


@pytest.mark.parametrize(
    "name",
    ["", "Flow", "mcp_wiki", "mcp-", "-mcp", "mcp--wiki", "mcp wiki", "mcp-wiki\n", "mcp-ü"],
)
def test_malformed_name_is_rejected(name: str) -> None:
    with pytest.raises(InvalidName):
        validate(name, Kind.AUDIENCE)


def test_overlong_name_is_rejected() -> None:
    with pytest.raises(InvalidName, match="longer than"):
        validate("mcp-" + "a" * 61, Kind.AUDIENCE)


@pytest.mark.parametrize("value", [None, 7, b"mcp-wiki", ["mcp-wiki"]])
def test_non_string_name_is_a_type_error(value: object) -> None:
    with pytest.raises(TypeError):
        validate(value, Kind.AUDIENCE)  # type: ignore[arg-type]


def test_kind_is_checked() -> None:
    assert validate("mcp-wiki", "audience") == "mcp-wiki"
    with pytest.raises(ValueError, match="unknown kind"):
        validate("mcp-wiki", "bucket")


# --- exchange scope --------------------------------------------------------


@pytest.mark.parametrize("audience", SPEC_AUDIENCES)
def test_exchange_scope_builds_aud_prefix(audience: str) -> None:
    assert exchange_scope(audience) == f"aud-{audience}"


def test_exchange_scope_accepts_a_rule_conformant_add_on_audience() -> None:
    assert exchange_scope("mcp-probe-demo") == "aud-mcp-probe-demo"


@pytest.mark.parametrize(
    ("audience", "succ"),
    [("wiki-mcp", "mcp-wiki"), ("data", "papaia-data"), ("papaia-connections", "papaia-connect")],
)
def test_exchange_scope_rejects_removed_audience(audience: str, succ: str) -> None:
    with pytest.raises(InvalidName) as exc:
        exchange_scope(audience)
    assert exc.value.successor == succ


@pytest.mark.parametrize(
    "audience",
    ["aud-flow", "papaia-data-ui", "flow-console", "flow-engine", "svc-flow-events", "", "FLOW"],
)
def test_exchange_scope_rejects_non_audience(audience: str) -> None:
    with pytest.raises(InvalidName):
        exchange_scope(audience)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("aud-flow", True),
        ("aud-", True),
        ("aud-NOT_VALID", True),
        ("flow", False),
        ("Aud-flow", False),
    ],
)
def test_has_exchange_prefix_reads_the_form_only(name: str, expected: bool) -> None:
    assert has_exchange_prefix(name) is expected


def test_has_exchange_prefix_takes_a_string() -> None:
    with pytest.raises(TypeError):
        has_exchange_prefix(None)  # type: ignore[arg-type]


@pytest.mark.parametrize("value", [["flow", "mcp-wiki"], ("flow",), {"flow"}, None, 1])
def test_exchange_scope_takes_exactly_one_audience(value: object) -> None:
    with pytest.raises(TypeError, match="exactly one audience"):
        exchange_scope(value)  # type: ignore[arg-type]


# --- person identifier -----------------------------------------------------

SUB = "4b6f2d1c-7a35-4c1e-9d0a-2f3b8e6a1c55"


def test_person_id_of_a_person_token_is_sub() -> None:
    claims = {"sub": SUB, "sid": "s-1", "azp": "papaia-me", "person_id": SUB}
    assert person_id(claims) == SUB


def test_person_id_without_the_claim_falls_back_to_sub() -> None:
    assert person_id({"sub": SUB, "sid": "s-1"}) == SUB


def test_person_id_differing_from_sub_is_rejected() -> None:
    with pytest.raises(InvalidClaims, match="person_id"):
        person_id({"sub": SUB, "sid": "s-1", "person_id": "anna"})


def test_service_account_token_has_no_person_id() -> None:
    assert person_id({"sub": SUB, "azp": "svc-flow-events"}) is None


def test_service_account_token_carrying_person_id_is_rejected() -> None:
    with pytest.raises(InvalidClaims, match="service account"):
        person_id({"sub": SUB, "azp": "svc-flow-events", "person_id": SUB})


def test_service_account_with_session_is_rejected() -> None:
    with pytest.raises(InvalidClaims, match="service account"):
        person_id({"sub": SUB, "sid": "s-1", "azp": "svc-flow-events"})


@pytest.mark.parametrize(
    "claims",
    [{}, {"sub": ""}, {"sub": 7, "sid": "s"}, {"sub": "a" * 256, "sid": "s"}, {"sub": "a\nb"}],
)
def test_missing_or_malformed_sub_is_rejected(claims: dict[str, object]) -> None:
    with pytest.raises(InvalidClaims, match="sub"):
        person_id(claims)


def test_empty_session_id_is_rejected() -> None:
    with pytest.raises(InvalidClaims, match="sid"):
        person_id({"sub": SUB, "sid": ""})


@pytest.mark.parametrize("azp", ["papaia-me", "flow-console", "papaia-studio-gateway", "librechat"])
def test_person_client_token_without_session_is_rejected(azp: str) -> None:
    # A registered person client never issues a token without sid; such a token
    # points to a misconfiguration (for example lightweight tokens), not to a
    # service account.
    with pytest.raises(InvalidClaims, match="sid"):
        person_id({"sub": SUB, "azp": azp})


def test_existing_service_account_without_session_has_no_person_id() -> None:
    assert person_id({"sub": SUB, "azp": "flow-directory"}) is None
    assert person_id({"sub": SUB, "azp": "svc-papaia-people"}) is None


def test_claims_must_be_a_mapping() -> None:
    with pytest.raises(TypeError):
        person_id([("sub", SUB)])  # type: ignore[arg-type]


# --- command line ----------------------------------------------------------


def test_cli_lists_the_register_with_owners(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["names", "list"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert len(listed) == len(REGISTER)
    assert {
        "name",
        "kind",
        "owner",
        "purpose",
        "token_exchange",
        "test_profile_only",
        "modules",
        "prefs_reader",
    } == set(listed[0])
    assert all(row["owner"] for row in listed)


def test_cli_lists_one_kind(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["names", "list", "--kind", "service-account"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert {row["name"] for row in listed} == _names(Kind.SERVICE_ACCOUNT)


def test_cli_check_passes_valid_names(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["names", "check", "--kind", "audience", "mcp-wiki", "flow"]) == 0
    assert "2 name(s) valid" in capsys.readouterr().out


def test_cli_check_reports_successor(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["names", "check", "--kind", "audience", "mcp-wiki", "wiki-mcp"]) == 1
    err = capsys.readouterr().err
    assert "'wiki-mcp'" in err
    assert "use 'mcp-wiki'" in err


def test_cli_scope_prints_the_exchange_scope(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["names", "scope", "papaia-studio"]) == 0
    assert capsys.readouterr().out == "aud-papaia-studio\n"


def test_cli_scope_rejects_removed_audience(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["names", "scope", "data"]) == 1
    assert "use 'papaia-data'" in capsys.readouterr().err


@pytest.mark.parametrize("kind", [Kind.AUDIENCE, Kind.CLIENT])
def test_the_memory_is_a_bearer_only_resource_server(kind: Kind) -> None:
    entry = lookup("papaia-memory", kind)
    assert entry is not None
    assert entry.owner == "papaia-memory"
    assert not entry.token_exchange
    assert not entry.test_profile_only
    assert exchange_scope("papaia-memory") == "aud-papaia-memory"


def test_only_the_memory_declares_its_editor() -> None:
    assert _owner("memory-editor", Kind.ROLE) == "papaia-memory"
    assert validate("memory-editor", Kind.ROLE) == "memory-editor"
    assert may_declare("papaia-memory", "memory-editor", Kind.ROLE)
    assert not may_declare("papaia-work", "memory-editor", Kind.ROLE)
    # No role module: nothing else of that form is a name.
    assert "memory" not in ROLE_MODULES
    with pytest.raises(InvalidName):
        validate("memory-admin", Kind.ROLE)


@pytest.mark.parametrize("kind", [Kind.AUDIENCE, Kind.CLIENT])
def test_the_web_search_server_is_a_bearer_only_resource_server(kind: Kind) -> None:
    entry = lookup("mcp-websearch", kind)
    assert entry is not None
    assert entry.owner == "papaia-websearch"
    assert not entry.token_exchange
    assert not entry.test_profile_only
    assert exchange_scope("mcp-websearch") == "aud-mcp-websearch"


def test_the_role_of_the_knowledge_base_is_registered() -> None:
    assert _owner("rag-user", Kind.ROLE) == "papaia-rag"
    assert validate("rag-user", Kind.ROLE) == "rag-user"
    assert may_declare("papaia-rag", "rag-user", Kind.ROLE)
    assert not may_declare("papaia-work", "rag-user", Kind.ROLE)
    # No role module: nothing else of that form is a name.
    assert "rag" not in ROLE_MODULES
    with pytest.raises(InvalidName):
        validate("rag-admin", Kind.ROLE)


# The names of the messenger as the core carries them until it vendors a kit that
# lists them (Fidonis/papaia#1085).
MESSENGER = [
    ("papaia-messenger-me", Kind.AUDIENCE, False),
    ("papaia-messenger-me", Kind.CLIENT, False),
    ("papaia-messenger-gate", Kind.CLIENT, True),
    ("papaia-messenger-ui", Kind.CLIENT, False),
    ("messenger-member", Kind.ROLE, False),
    ("messenger-admin", Kind.ROLE, False),
    ("svc-messenger-connect", Kind.SERVICE_ACCOUNT, False),
    ("aud-papaia-messenger-me", Kind.SCOPE, False),
]


@pytest.mark.parametrize(("name", "kind", "exchanges"), MESSENGER)
def test_the_messenger_is_registered(name: str, kind: Kind, exchanges: bool) -> None:
    entry = lookup(name, kind)
    assert entry is not None
    assert (entry.owner, entry.token_exchange) == ("papaia-messenger", exchanges)
    assert not entry.test_profile_only
    assert validate(name, kind) == name
    assert declarers(name, kind) == ("papaia-messenger",)


def test_the_messenger_is_a_module() -> None:
    assert "messenger" in ROLE_MODULES
    assert "papaia-messenger" in OWNERS
    assert exchange_scope("papaia-messenger-me") == "aud-papaia-messenger-me"
    for holder in ("papaia-messenger-gate", "papaia-messenger-ui"):
        with pytest.raises(InvalidName):
            exchange_scope(holder)
