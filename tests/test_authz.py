"""Server-side check chain (security 2.1, 1.5 Nr. 4, 1.12 Nr. 3; RE-03a, RE-96, RE-102, S0-12).

ISB-T01...T08 equivalents run against the in-process test issuer in
``tests/authz_issuer.py``.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jsonschema import Draft202012Validator, FormatChecker

import papaia_kit
from papaia_kit.audit import validate_event
from papaia_kit.authz import (
    ALGORITHMS,
    LEEWAY_SECONDS,
    AuthzDenied,
    AzpAllowList,
    CheckChain,
    Effect,
    IdentityKind,
    JwksCache,
    KeySet,
    Principal,
    Reason,
    Request,
    RevocationList,
    RevocationState,
    RevocationsUnavailableError,
    ServerConfig,
    bearer_token,
)
from tests.authz_issuer import NOW, TestIssuer, hmac_token, unsigned_token

AUDIENCE = "mcp-paperless"
STUDIO = "papaia-studio-gateway"
DATA = "papaia-data"
DATA_UI = "papaia-data-ui"
FOREIGN = "papaia-kit-testclient"
SERVICE = "svc-flow-ingest"

ERROR_SCHEMA = json.loads(
    (papaia_kit.schemas_dir() / "error.v1.schema.json").read_text(encoding="utf-8")
)

ALLOWLIST: dict[str, Any] = {
    "version": 1,
    "audiences": {
        AUDIENCE: {
            STUDIO: ["read", "write", "delete"],
            DATA: ["read", "write"],
            DATA_UI: ["read", "write"],
            "librechat": ["read"],
            SERVICE: ["read"],
        },
        "mcp-qdrant": {FOREIGN: ["read"]},
    },
}

AUDIT_FIELDS = {
    "format",
    "time",
    "correlation_id",
    "writer",
    "result",
    "event",
    "role",
    "sub",
    "identity_kind",
    "service_account",
    "azp",
    "aud",
    "origin_azp",
    "origin_source",
    "origin_asserted_by",
    "catalog_id",
    "operation",
    "effect",
    "error_code",
}
# Every row names every identity field, null when unknown (papaia.audit/1 has no
# "missing" for them); only error_code is left out of an allowed row.
IDENTITY_FIELDS = {
    "sub",
    "identity_kind",
    "service_account",
    "azp",
    "aud",
    "origin_azp",
    "origin_source",
    "origin_asserted_by",
}


@pytest.fixture(scope="module")
def issuer() -> TestIssuer:
    return TestIssuer()


class Audit:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def __call__(self, row: dict[str, Any]) -> None:
        self.rows.append(row)


_DEFAULT = object()


def make_config(
    *,
    allowlist: dict[str, Any] | None = None,
    trust: str = "addon",
    upstream: object = _DEFAULT,
) -> ServerConfig:
    values: dict[str, Any] = {
        "audience": AUDIENCE,
        "issuer": "https://login.example.test/realms/papaia",
        "trust": trust,
        "writer": "mcp-paperless",
        "allowlist": AzpAllowList.from_dict(allowlist if allowlist is not None else ALLOWLIST),
    }
    if upstream is _DEFAULT:
        values["upstream_origins"] = {DATA: [STUDIO]}
    elif upstream is not None:  # None: leave the parameter out (its default)
        values["upstream_origins"] = upstream
    return ServerConfig(**values)


ChainFactory = Callable[..., tuple[CheckChain, Audit]]


@pytest.fixture
def make_chain(issuer: TestIssuer) -> ChainFactory:
    def factory(
        *,
        config: ServerConfig | None = None,
        revocations: RevocationList | None = None,
        now: float = NOW + 10,
    ) -> tuple[CheckChain, Audit]:
        audit = Audit()
        chain = CheckChain(
            config or make_config(),
            KeySet.from_jwks(issuer.jwks()),
            audit=audit,
            # explicit opt-out of step 5 unless a list is given
            revocations=(lambda: revocations) if revocations is not None else None,
            clock=lambda: now,
        )
        return chain, audit

    return factory


def request(**kwargs: Any) -> Request:
    values: dict[str, Any] = {
        "catalog_id": "paperless.documents",
        "operation": "search",
        "effect": Effect.READ,
        "roles": frozenset({"paperless-user"}),
        "correlation_id": "c0a8-4e2f-91",
    }
    values.update(kwargs)
    return Request(**values)


def denied(chain: CheckChain, token: str, req: Request | None = None) -> AuthzDenied:
    with pytest.raises(AuthzDenied) as caught:
        chain.check(token, req or request())
    return caught.value


def assert_envelope(error: AuthzDenied, error_class: str, status: int) -> None:
    body = error.envelope.to_dict()
    Draft202012Validator(ERROR_SCHEMA, format_checker=FormatChecker()).validate(body)
    assert body["class"] == error_class
    assert error.status == status == body["status"]
    assert body["correlation_id"] == "c0a8-4e2f-91"


def assert_denied_row(audit: Audit, token: str, **expected: Any) -> dict[str, Any]:
    assert len(audit.rows) == 1
    row = audit.rows[0]
    assert set(row) == AUDIT_FIELDS
    assert row["format"] == "papaia.audit/1"
    assert row["result"] == "denied"
    assert row["event"] == "operation"
    assert row["role"] == "server"
    assert row["writer"] == "mcp-paperless"
    assert row["correlation_id"] == "c0a8-4e2f-91"
    assert row["catalog_id"] == "paperless.documents"
    assert row["operation"] == "search"
    assert row["effect"] == "read"
    assert row["time"].endswith("Z") and len(row["time"]) == len("2026-11-20T09:14:03.120Z")
    dumped = json.dumps(row)
    assert token not in dumped
    for part in token.split("."):
        if part:
            assert part not in dumped
    for key, value in expected.items():
        assert row.get(key) == value, key
    return row


# --- allowed path ------------------------------------------------------------


def test_valid_person_token_passes_and_carries_identity(
    issuer: TestIssuer, make_chain: ChainFactory
) -> None:
    chain, audit = make_chain()
    principal = chain.check(issuer.issue(), request())
    assert isinstance(principal, Principal)
    assert principal.sub == "f3a1c2d4-anna"
    assert principal.person_id == "f3a1c2d4-anna"
    assert principal.identity_kind is IdentityKind.PERSON
    assert principal.azp == STUDIO
    assert principal.audience == AUDIENCE
    assert principal.origin_azp == STUDIO
    assert principal.origin_source == "azp"
    assert principal.correlation_id == "c0a8-4e2f-91"
    assert audit.rows == []
    fields = principal.audit_fields()
    assert fields["sub"] == "f3a1c2d4-anna"
    assert fields["azp"] == STUDIO
    assert fields["aud"] == AUDIENCE
    assert fields["identity_kind"] == "person"
    assert fields["service_account"] is None
    assert fields["role"] == "server"


TOKEN_TIME_FIELDS = {"token_iat", "token_auth_time", "token_remaining_s"}


def _server_row(principal: Principal) -> dict[str, Any]:
    """The server's own operation row for an allowed request, as a source writes it."""
    return {
        "format": "papaia.audit/1",
        "time": "2026-11-20T09:14:03.310Z",
        "writer": "mcp-paperless",
        "catalog_id": "paperless.documents",
        "operation": "search",
        "effect": "read",
        "result": "allowed",
        "event": "operation",
        "source_seq": 1,
        **principal.audit_fields(),
    }


def test_server_row_carries_the_token_times(issuer: TestIssuer, make_chain: ChainFactory) -> None:
    # PLT-11-A2: iat, auth_time and the remaining lifetime, never the token.
    chain, _ = make_chain(now=NOW + 10.9)
    token = issuer.issue(iat=NOW, lifetime=240, auth_time=NOW - 900)
    principal = chain.check(token, request())
    assert principal.issued_at == NOW
    assert principal.auth_time == NOW - 900
    assert principal.checked_at == NOW + 10
    fields = principal.audit_fields()
    assert set(fields) >= TOKEN_TIME_FIELDS
    assert fields["token_iat"] == NOW
    assert fields["token_auth_time"] == NOW - 900
    assert fields["token_remaining_s"] == 230
    row = _server_row(principal)
    validate_event(row)
    dumped = json.dumps(row)
    for part in token.split("."):
        assert part not in dumped


def test_remaining_lifetime_is_never_negative(issuer: TestIssuer, make_chain: ChainFactory) -> None:
    # Inside the 30 s tolerance a token may be past exp; the row then says 0.
    chain, _ = make_chain(now=NOW + 240 + 29)
    principal = chain.check(issuer.issue(iat=NOW, lifetime=240), request())
    assert principal.audit_fields()["token_remaining_s"] == 0


def test_token_without_auth_time_records_null(issuer: TestIssuer, make_chain: ChainFactory) -> None:
    chain, _ = make_chain()
    token = issuer.issue(sub="svc-flow-ingest-id", azp=SERVICE, person=False)
    principal = chain.check(
        token, request(identity_kinds=frozenset({IdentityKind.PERSON, IdentityKind.SERVICE}))
    )
    assert principal.auth_time is None
    fields = principal.audit_fields()
    assert fields["token_auth_time"] is None
    assert fields["token_iat"] == NOW
    validate_event(_server_row(principal))


@pytest.mark.parametrize("value", ["1795000000", 1.5e9, True, None, -1, 2**63])
def test_auth_time_must_be_a_non_negative_integer(
    issuer: TestIssuer, make_chain: ChainFactory, value: object
) -> None:
    chain, audit = make_chain()
    token = issuer.issue(auth_time=value)
    assert denied(chain, token).reason is Reason.CLAIMS
    assert not TOKEN_TIME_FIELDS & set(audit.rows[0])


@pytest.mark.parametrize("claim", ["iat", "exp", "nbf"])
def test_time_claims_must_not_be_negative(
    issuer: TestIssuer, make_chain: ChainFactory, claim: str
) -> None:
    chain, _ = make_chain(now=5)
    claims = issuer.claims(iat=0, lifetime=240)
    claims[claim] = -1
    assert denied(chain, issuer.token(claims)).reason is Reason.CLAIMS


def test_es256_tokens_are_accepted(issuer: TestIssuer, make_chain: ChainFactory) -> None:
    chain, _ = make_chain()
    assert chain.check(issuer.issue(alg="ES256"), request()).sub == "f3a1c2d4-anna"


def test_audience_as_one_element_array_is_accepted(
    issuer: TestIssuer, make_chain: ChainFactory
) -> None:
    chain, _ = make_chain()
    assert chain.check(issuer.issue(aud=[AUDIENCE]), request()).audience == AUDIENCE


def test_tolerance_of_thirty_seconds(issuer: TestIssuer, make_chain: ChainFactory) -> None:
    assert LEEWAY_SECONDS == 30
    token = issuer.issue(iat=NOW, lifetime=240)
    chain, _ = make_chain(now=NOW + 240 + 29)
    chain.check(token, request())
    chain, _ = make_chain(now=NOW - 29)
    chain.check(token, request())


def test_service_account_token(issuer: TestIssuer, make_chain: ChainFactory) -> None:
    chain, _ = make_chain()
    token = issuer.issue(sub="svc-flow-ingest-id", azp=SERVICE, person=False)
    principal = chain.check(
        token, request(identity_kinds=frozenset({IdentityKind.PERSON, IdentityKind.SERVICE}))
    )
    assert principal.identity_kind is IdentityKind.SERVICE
    assert principal.person_id is None
    assert principal.audit_fields()["service_account"] == SERVICE


def test_bearer_token_helper() -> None:
    assert bearer_token("Bearer abc.def.ghi") == "abc.def.ghi"
    assert bearer_token("bearer abc.def.ghi") == "abc.def.ghi"
    for bad in (None, "", "Basic abc", "Bearer", "Bearer a b", "Bearer  abc"):
        assert bearer_token(bad) is None


# --- ISB-T01: token invalid, foreign realm --------------------------------------


def test_t01_wrong_issuer_is_unauthenticated_without_identity(
    issuer: TestIssuer, make_chain: ChainFactory
) -> None:
    chain, audit = make_chain()
    token = issuer.issue(iss="https://login.example.test/realms/other")
    error = denied(chain, token)
    assert error.reason is Reason.ISSUER
    assert_envelope(error, "unauthenticated", 401)
    row = assert_denied_row(audit, token, error_code="PK-AUTH-001")
    for name in IDENTITY_FIELDS:
        assert row[name] is None, name


def test_t01_token_of_foreign_key_is_rejected(make_chain: ChainFactory) -> None:
    other = TestIssuer()
    chain, audit = make_chain()
    token = other.issue()
    error = denied(chain, token)
    assert error.reason is Reason.SIGNATURE
    assert_envelope(error, "unauthenticated", 401)
    row = assert_denied_row(audit, token)
    assert row.get("sub") is None


def test_t01_unknown_key_id_is_rejected(issuer: TestIssuer, make_chain: ChainFactory) -> None:
    chain, _ = make_chain()
    token = issuer.token(issuer.claims(), kid="rsa-unknown")
    assert denied(chain, token).reason is Reason.SIGNATURE


@pytest.mark.parametrize("alg", ["none", "None", "HS256", "RS512", "PS256", "EdDSA"])
def test_t01_algorithms_outside_the_allow_list_are_rejected(
    issuer: TestIssuer, make_chain: ChainFactory, alg: str
) -> None:
    assert set(ALGORITHMS) == {"RS256", "ES256"}
    chain, _ = make_chain()
    token = unsigned_token(issuer.claims(), {"alg": alg, "typ": "JWT", "kid": issuer.rsa_kid})
    assert denied(chain, token).reason is Reason.ALGORITHM


def test_t01_hmac_with_public_key_as_secret_is_rejected(
    issuer: TestIssuer, make_chain: ChainFactory
) -> None:
    chain, _ = make_chain()
    public = json.dumps(issuer.jwks()["keys"][0]).encode()
    token = hmac_token(issuer.claims(), public, issuer.rsa_kid)
    assert denied(chain, token).reason is Reason.ALGORITHM


def test_t01_key_of_other_type_than_algorithm_is_rejected(
    issuer: TestIssuer, make_chain: ChainFactory
) -> None:
    chain, _ = make_chain()
    # ES256 header pointing at the RSA key
    token = issuer.token(issuer.claims(), alg="ES256", kid=issuer.rsa_kid)
    assert denied(chain, token).reason is Reason.SIGNATURE


@pytest.mark.parametrize(
    "token",
    ["", "abc", "a.b", "a.b.c.d", "x" * 20000, "eyJhbGciOiJSUzI1NiJ9.e30.!!"],
)
def test_t01_malformed_tokens_are_rejected(make_chain: ChainFactory, token: str) -> None:
    chain, audit = make_chain()
    error = denied(chain, token)
    assert error.reason is Reason.MALFORMED
    assert_envelope(error, "unauthenticated", 401)
    assert len(audit.rows) == 1
    assert set(audit.rows[0]) == AUDIT_FIELDS
    assert audit.rows[0]["sub"] is None


def test_t01_critical_header_is_rejected(issuer: TestIssuer, make_chain: ChainFactory) -> None:
    chain, _ = make_chain()
    token = jwt.encode(
        issuer.claims(),
        issuer.rsa_key,
        algorithm="RS256",
        headers={"kid": issuer.rsa_kid, "crit": ["exp"]},
    )
    assert denied(chain, token).reason is Reason.MALFORMED


# --- ISB-T02: other audience ---------------------------------------------------


def test_t02_foreign_audience_is_rejected(issuer: TestIssuer, make_chain: ChainFactory) -> None:
    chain, audit = make_chain()
    token = issuer.issue(aud="mcp-qdrant")
    error = denied(chain, token)
    assert error.reason is Reason.AUDIENCE
    assert_envelope(error, "unauthenticated", 401)
    assert_denied_row(
        audit,
        token,
        sub="f3a1c2d4-anna",
        azp=STUDIO,
        aud="mcp-qdrant",
        identity_kind="person",
        service_account=None,
        origin_azp=None,
        origin_source=None,
    )


@pytest.mark.parametrize("aud", [None, "", [], [""], 7, [AUDIENCE, 7]])
def test_t02_missing_or_malformed_audience_is_rejected(
    issuer: TestIssuer, make_chain: ChainFactory, aud: object
) -> None:
    chain, _ = make_chain()
    claims = issuer.claims()
    if aud is None:
        del claims["aud"]
    else:
        claims["aud"] = aud
    assert denied(chain, issuer.token(claims)).reason is Reason.AUDIENCE


def test_scope_claim_is_never_a_rights_source(issuer: TestIssuer, make_chain: ChainFactory) -> None:
    chain, _ = make_chain()
    # A scope naming the audience does not replace aud ...
    token = issuer.issue(aud="mcp-qdrant", scope="openid aud-mcp-paperless")
    assert denied(chain, token).reason is Reason.AUDIENCE
    # ... and a scope naming a role does not replace roles.
    token = issuer.issue(roles=[], scope="paperless-admin")
    error = denied(chain, token, request(roles=frozenset({"paperless-admin"})))
    assert error.reason is Reason.ROLE


# --- ISB-T03: foreign azp ------------------------------------------------------


def test_t03_foreign_azp_is_rejected_with_audit_row(
    issuer: TestIssuer, make_chain: ChainFactory
) -> None:
    chain, audit = make_chain()
    # PLT-18-A1: extra client with an audience mapper on mcp-paperless, not in the list.
    token = issuer.issue(azp=FOREIGN)
    error = denied(chain, token)
    assert error.reason is Reason.AZP_NOT_ALLOWED
    assert_envelope(error, "unauthenticated", 401)
    assert_denied_row(
        audit,
        token,
        sub="f3a1c2d4-anna",
        azp=FOREIGN,
        aud=AUDIENCE,
        identity_kind="person",
        service_account=None,
        error_code="PK-AUTH-001",
    )


def test_t03_own_audience_without_entry_refuses_an_azp_released_elsewhere(
    issuer: TestIssuer, make_chain: ChainFactory
) -> None:
    config = make_config(allowlist={"version": 1, "audiences": {"mcp-qdrant": {STUDIO: ["read"]}}})
    chain, _ = make_chain(config=config)
    error = denied(chain, issuer.issue(azp=STUDIO))
    assert error.reason is Reason.ALLOWLIST_EMPTY
    assert error.status == 401


def test_plt59_a5_azp_released_only_for_another_audience_is_rejected(
    issuer: TestIssuer, make_chain: ChainFactory
) -> None:
    # PLT-59-A5: the own audience releases other clients; the azp of a released
    # module (assist-gate) is released only for mcp-qdrant; a test client with the
    # same mapper obtains a token for mcp-paperless.
    allowlist = {
        "version": 1,
        "audiences": {
            AUDIENCE: {STUDIO: ["read"], DATA_UI: ["read"]},
            "mcp-qdrant": {"assist-gate": ["read"]},
        },
    }
    chain, audit = make_chain(config=make_config(allowlist=allowlist, upstream={}))
    token = issuer.issue(azp="assist-gate")
    error = denied(chain, token)
    assert error.reason is Reason.AZP_NOT_ALLOWED
    assert_envelope(error, "unauthenticated", 401)
    assert_denied_row(
        audit, token, sub="f3a1c2d4-anna", azp="assist-gate", aud=AUDIENCE, origin_azp=None
    )


def test_t03_missing_azp_is_rejected(issuer: TestIssuer, make_chain: ChainFactory) -> None:
    chain, _ = make_chain()
    claims = issuer.claims()
    del claims["azp"]
    assert denied(chain, issuer.token(claims)).reason is Reason.AZP_NOT_ALLOWED


def test_empty_allow_list_fails_closed(issuer: TestIssuer, make_chain: ChainFactory) -> None:
    # Seeded fault of S0-12: with an empty list every token is refused.
    for allowlist in (
        {"version": 1, "audiences": {}},
        {"version": 1, "audiences": {AUDIENCE: {}}},
    ):
        chain, audit = make_chain(config=make_config(allowlist=allowlist))
        for azp in (STUDIO, DATA, FOREIGN):
            error = denied(chain, issuer.issue(azp=azp))
            assert error.reason is Reason.ALLOWLIST_EMPTY
            assert_envelope(error, "unauthenticated", 401)
        assert len(audit.rows) == 3
        assert {row["result"] for row in audit.rows} == {"denied"}


# --- ISB-T04: several audiences ------------------------------------------------


def test_t04_two_audiences_are_rejected_without_platform_trust(
    issuer: TestIssuer, make_chain: ChainFactory
) -> None:
    chain, audit = make_chain()
    token = issuer.issue(aud=[AUDIENCE, "mcp-qdrant"], azp="librechat")
    error = denied(chain, token)
    assert error.reason is Reason.MULTIPLE_AUDIENCES
    assert_envelope(error, "unauthenticated", 401)
    row = assert_denied_row(audit, token, azp="librechat")
    assert row.get("aud") is None


def test_t04_two_audiences_need_platform_trust_and_the_chat_client(
    issuer: TestIssuer, make_chain: ChainFactory
) -> None:
    chain, _ = make_chain(config=make_config(trust="platform"))
    principal = chain.check(issuer.issue(aud=[AUDIENCE, "mcp-qdrant"], azp="librechat"), request())
    assert principal.audience == AUDIENCE
    # another client may not use several audiences, even at a platform server
    error = denied(chain, issuer.issue(aud=[AUDIENCE, "mcp-qdrant"], azp=STUDIO))
    assert error.reason is Reason.MULTIPLE_AUDIENCES
    # the own audience must be among them
    error = denied(chain, issuer.issue(aud=["mcp-qdrant", "flow"], azp="librechat"))
    assert error.reason is Reason.AUDIENCE
    # duplicates are not a way around the rule
    error = denied(chain, issuer.issue(aud=[AUDIENCE, AUDIENCE], azp=STUDIO))
    assert error.reason is Reason.MULTIPLE_AUDIENCES


# --- ISB-T05: identity kind, expiry, subject ---------------------------------


def test_t05_expired_token_is_rejected(issuer: TestIssuer, make_chain: ChainFactory) -> None:
    token = issuer.issue(iat=NOW, lifetime=240)
    chain, audit = make_chain(now=NOW + 240 + 31)
    error = denied(chain, token)
    assert error.reason is Reason.EXPIRED
    assert_envelope(error, "unauthenticated", 401)
    assert_denied_row(audit, token, sub="f3a1c2d4-anna", azp=STUDIO)


def test_t05_token_from_the_future_is_rejected(
    issuer: TestIssuer, make_chain: ChainFactory
) -> None:
    chain, _ = make_chain(now=NOW)
    assert denied(chain, issuer.issue(iat=NOW + 31)).reason is Reason.NOT_YET_VALID
    assert denied(chain, issuer.issue(nbf=NOW + 31)).reason is Reason.NOT_YET_VALID


@pytest.mark.parametrize("claim", ["exp", "iat"])
def test_t05_missing_time_claims_are_rejected(
    issuer: TestIssuer, make_chain: ChainFactory, claim: str
) -> None:
    chain, _ = make_chain()
    claims = issuer.claims()
    del claims[claim]
    assert denied(chain, issuer.token(claims)).reason is Reason.CLAIMS


@pytest.mark.parametrize("value", ["1795000000", 1.5e9, True, None])
def test_t05_time_claims_must_be_integers(
    issuer: TestIssuer, make_chain: ChainFactory, value: object
) -> None:
    chain, _ = make_chain()
    claims = issuer.claims()
    claims["exp"] = value
    assert denied(chain, issuer.token(claims)).reason is Reason.CLAIMS


def test_t05_missing_sub_is_rejected(issuer: TestIssuer, make_chain: ChainFactory) -> None:
    chain, audit = make_chain()
    token = issuer.issue(sub=None)
    error = denied(chain, token)
    assert error.reason is Reason.SUBJECT
    assert_envelope(error, "unauthenticated", 401)
    row = assert_denied_row(audit, token, azp=STUDIO)
    assert row.get("sub") is None


@pytest.mark.parametrize("sub", ["", " anna", "a" * 256, 42])
def test_t05_malformed_sub_is_rejected(
    issuer: TestIssuer, make_chain: ChainFactory, sub: object
) -> None:
    chain, _ = make_chain()
    claims = issuer.claims()
    claims["sub"] = sub
    claims.pop("person_id")
    assert denied(chain, issuer.token(claims)).reason is Reason.SUBJECT


def test_t05_person_id_must_equal_sub(issuer: TestIssuer, make_chain: ChainFactory) -> None:
    chain, _ = make_chain()
    assert denied(chain, issuer.issue(person_id="someone-else")).reason is Reason.SUBJECT


def test_t05_service_account_at_person_operation_is_forbidden(
    issuer: TestIssuer, make_chain: ChainFactory
) -> None:
    chain, audit = make_chain()
    token = issuer.issue(sub="svc-flow-ingest-id", azp=SERVICE, person=False)
    error = denied(chain, token)
    assert error.reason is Reason.IDENTITY_KIND
    assert_envelope(error, "forbidden_or_not_found", 403)
    assert_denied_row(
        audit,
        token,
        identity_kind="service",
        service_account=SERVICE,
        error_code="PK-ACCESS-001",
    )


def test_role_of_the_route_is_required(issuer: TestIssuer, make_chain: ChainFactory) -> None:
    chain, _ = make_chain()
    req = request(roles=frozenset({"paperless-admin"}))
    error = denied(chain, issuer.issue(roles=["paperless-user"]), req)
    assert error.reason is Reason.ROLE
    assert_envelope(error, "forbidden_or_not_found", 403)
    assert chain.check(issuer.issue(roles=["paperless-admin"]), req).sub == "f3a1c2d4-anna"
    assert denied(chain, issuer.issue(roles="paperless-admin"), req).reason is Reason.ROLE


def test_effect_must_be_released_for_the_azp(issuer: TestIssuer, make_chain: ChainFactory) -> None:
    chain, _ = make_chain()
    chain.check(issuer.issue(azp=STUDIO), request(effect=Effect.DELETE))
    error = denied(chain, issuer.issue(azp=DATA_UI), request(effect=Effect.DELETE))
    assert error.reason is Reason.EFFECT
    assert_envelope(error, "forbidden_or_not_found", 403)


# --- ISB-T06/T07: chain origin and header ----------------------------------------


def test_chain_origin_comes_from_upstream_origins(
    issuer: TestIssuer, make_chain: ChainFactory
) -> None:
    chain, audit = make_chain()
    principal = chain.check(issuer.issue(azp=DATA), request(origin_header=STUDIO))
    assert principal.origin_azp == STUDIO
    assert principal.origin_source == "policy"
    assert principal.origin_asserted_by == STUDIO
    assert audit.rows == []


def test_own_interface_of_data_is_its_own_origin(
    issuer: TestIssuer, make_chain: ChainFactory
) -> None:
    chain, _ = make_chain()
    principal = chain.check(issuer.issue(azp=DATA_UI), request())
    assert (principal.origin_azp, principal.origin_source) == (DATA_UI, "azp")


def test_t06_header_mismatch_is_recorded_and_changes_nothing(
    issuer: TestIssuer, make_chain: ChainFactory
) -> None:
    chain, audit = make_chain()
    token = issuer.issue(azp=DATA)
    principal = chain.check(token, request(origin_header="assist-gate"))
    assert principal.origin_azp == STUDIO
    assert principal.origin_source == "policy"
    assert principal.origin_asserted_by == "assist-gate"
    assert len(audit.rows) == 1
    row = audit.rows[0]
    assert set(row) == AUDIT_FIELDS - {"error_code"}
    assert row["event"] == "origin_header_mismatch"
    assert row["result"] == "allowed"
    assert row["azp"] == DATA
    assert row["origin_azp"] == STUDIO
    assert row["origin_source"] == "policy"
    assert row["origin_asserted_by"] == "assist-gate"
    assert row["correlation_id"] == "c0a8-4e2f-91"


def test_t06_header_never_turns_a_denial_into_access(
    issuer: TestIssuer, make_chain: ChainFactory
) -> None:
    chain, _ = make_chain()
    error = denied(chain, issuer.issue(azp=FOREIGN), request(origin_header=STUDIO))
    assert error.reason is Reason.AZP_NOT_ALLOWED


def test_t06_malformed_header_is_a_mismatch_and_not_recorded(
    issuer: TestIssuer, make_chain: ChainFactory
) -> None:
    chain, audit = make_chain()
    token = issuer.issue(azp=DATA)
    principal = chain.check(token, request(origin_header=f"Bearer {token}"))
    assert principal.origin_asserted_by is None
    assert len(audit.rows) == 1
    assert audit.rows[0]["event"] == "origin_header_mismatch"
    assert audit.rows[0].get("origin_asserted_by") is None
    assert token not in json.dumps(audit.rows)


def test_missing_header_is_no_mismatch(issuer: TestIssuer, make_chain: ChainFactory) -> None:
    chain, audit = make_chain()
    chain.check(issuer.issue(azp=DATA), request())
    assert audit.rows == []


def test_t06_person_from_token_only(issuer: TestIssuer, make_chain: ChainFactory) -> None:
    chain, _ = make_chain()
    principal = chain.check(issuer.issue(sub="f3a1c2d4-anna", preferred_username="ben"), request())
    assert principal.sub == "f3a1c2d4-anna"
    assert principal.person_id == "f3a1c2d4-anna"


# --- ISB-T08: revocation ---------------------------------------------------------


def test_t08_token_issued_before_global_since_is_revoked(
    issuer: TestIssuer, make_chain: ChainFactory
) -> None:
    revocations = RevocationList.from_dict(
        {"seq": 7, "issued_at": NOW + 5, "global_since": NOW + 1, "entries": []}
    )
    chain, audit = make_chain(revocations=revocations)
    token = issuer.issue(iat=NOW)
    error = denied(chain, token)
    assert error.reason is Reason.REVOKED
    assert_envelope(error, "identity_revoked", 401)
    assert_denied_row(audit, token, error_code="PK-IDENTITY-001")
    # a token issued after the start gate passes
    assert chain.check(issuer.issue(iat=NOW + 1), request()).sub == "f3a1c2d4-anna"


def test_t08_revoked_subject_is_refused(issuer: TestIssuer, make_chain: ChainFactory) -> None:
    revocations = RevocationList.from_dict(
        {
            "seq": 8,
            "issued_at": NOW + 5,
            "entries": [{"sub": "f3a1c2d4-anna", "since": NOW + 2, "reason": "disabled"}],
        }
    )
    chain, _ = make_chain(revocations=revocations)
    assert denied(chain, issuer.issue(iat=NOW)).reason is Reason.REVOKED
    assert chain.check(issuer.issue(iat=NOW + 3), request()).sub == "f3a1c2d4-anna"
    assert chain.check(issuer.issue(sub="b2-ben", iat=NOW), request()).sub == "b2-ben"


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"seq": 1, "issued_at": NOW, "entries": [], "extra": 1},
        {"seq": 0, "issued_at": NOW, "entries": []},
        {"seq": 1, "issued_at": "now", "entries": []},
        {"seq": 1, "issued_at": NOW, "global_since": True, "entries": []},
        {"seq": 1, "issued_at": NOW, "entries": [{"sub": "a", "since": NOW}]},
        {"seq": 1, "issued_at": NOW, "entries": [{"sub": "", "since": NOW, "reason": "x"}]},
        {"seq": 1, "issued_at": NOW, "entries": "none"},
    ],
)
def test_revocation_list_is_parsed_strictly(data: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        RevocationList.from_dict(data)


# --- configuration -------------------------------------------------------------


def test_upstream_origins_never_contain_a_data_client() -> None:
    for origins in ([DATA], [DATA_UI]):
        with pytest.raises(ValueError, match="Data client"):
            make_config(upstream={DATA: origins})


def test_one_upstream_origin_per_chain_holder() -> None:
    with pytest.raises(ValueError, match="one origin"):
        make_config(upstream={DATA: [STUDIO, "assist-gate"]})
    with pytest.raises(ValueError, match="one origin"):
        make_config(upstream={DATA: []})


def test_only_the_chain_holder_has_upstream_origins() -> None:
    with pytest.raises(ValueError, match="chain holder"):
        make_config(upstream={STUDIO: ["assist-gate"]})


@pytest.mark.parametrize(
    "data",
    [
        {"audiences": {}},
        {"version": 2, "audiences": {}},
        {"version": 1, "audiences": {}, "extra": True},
        {"version": 1, "audiences": {"Bad Audience": {}}},
        {"version": 1, "audiences": {AUDIENCE: {"bad client!": ["read"]}}},
        {"version": 1, "audiences": {AUDIENCE: {STUDIO: ["admin"]}}},
        {"version": 1, "audiences": {AUDIENCE: {STUDIO: "read"}}},
        {"version": 1, "audiences": {AUDIENCE: {STUDIO: ["read", "read"]}}},
        {"version": 1, "audiences": {"data": {STUDIO: ["read"]}}},
        {"version": 1, "audiences": []},
    ],
)
def test_allow_list_is_parsed_strictly(data: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        AzpAllowList.from_dict(data)


def test_allow_list_from_file(tmp_path: Path) -> None:
    path = tmp_path / "azp-allowlist.json"
    path.write_text(json.dumps(ALLOWLIST), encoding="utf-8")
    allowlist = AzpAllowList.from_file(path)
    assert allowlist.effects(AUDIENCE, STUDIO) == frozenset(
        {Effect.READ, Effect.WRITE, Effect.DELETE}
    )
    assert allowlist.effects(AUDIENCE, FOREIGN) is None
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError):
        AzpAllowList.from_file(path)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("audience", "Bad"),
        ("issuer", "http://login.example.test/realms/papaia"),
        ("issuer", ""),
        ("trust", "core"),
        ("writer", "Not A Source"),
    ],
)
def test_server_config_is_validated(field: str, value: str) -> None:
    values: dict[str, Any] = {
        "audience": AUDIENCE,
        "issuer": "https://login.example.test/realms/papaia",
        "trust": "addon",
        "writer": "mcp-paperless",
        "allowlist": AzpAllowList.from_dict(ALLOWLIST),
    }
    values[field] = value
    with pytest.raises(ValueError):
        ServerConfig(**values)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("catalog_id", "Paperless Documents"),
        ("operation", ""),
        ("effect", "admin"),
        ("identity_kinds", frozenset()),
    ],
)
def test_request_is_validated(field: str, value: object) -> None:
    with pytest.raises(ValueError):
        request(**{field: value})


def test_invalid_correlation_id_is_replaced(issuer: TestIssuer, make_chain: ChainFactory) -> None:
    chain, audit = make_chain()
    principal = chain.check(issuer.issue(), request(correlation_id="bad id"))
    assert principal.correlation_id != "bad id"
    assert len(principal.correlation_id) == 36
    error = denied(chain, issuer.issue(azp=FOREIGN), request(correlation_id="x" * 65))
    assert error.envelope.correlation_id == audit.rows[0]["correlation_id"]
    assert len(error.envelope.correlation_id) == 36


# --- key sets --------------------------------------------------------------------


def test_key_set_rejects_weak_and_unusable_keys(issuer: TestIssuer) -> None:
    jwks = issuer.jwks()
    with pytest.raises(ValueError):
        KeySet.from_jwks({"keys": "x"})
    with pytest.raises(ValueError):
        KeySet.from_jwks({"keys": [{**jwks["keys"][0], "kid": ""}]})
    with pytest.raises(ValueError, match="duplicate"):
        KeySet.from_jwks({"keys": [jwks["keys"][0], jwks["keys"][0]]})
    # encryption keys and keys for other algorithms are skipped, not used
    keys = KeySet.from_jwks(
        {
            "keys": [
                {**jwks["keys"][0], "use": "enc"},
                {**jwks["keys"][1], "alg": "ES384"},
                {"kty": "oct", "kid": "h", "k": "c2VjcmV0"},
            ]
        }
    )
    assert keys.key_for(issuer.rsa_kid) is None
    assert keys.key_for(issuer.ec_kid) is None
    assert keys.key_for("h") is None


def test_small_rsa_key_is_skipped() -> None:
    small = TestIssuer(rsa_key=rsa.generate_private_key(public_exponent=65537, key_size=1024))  # noqa: S505 - the weak key under test
    assert KeySet.from_jwks(small.jwks()).key_for(small.rsa_kid) is None


def test_jwks_cache_refreshes_on_unknown_kid_at_most_once_per_interval(
    issuer: TestIssuer,
) -> None:
    rotated = TestIssuer(rsa_kid="rsa-2", ec_kid="ec-2")
    sets = [issuer.jwks(), rotated.jwks()]
    calls: list[int] = []
    now = [1000.0]

    def fetch() -> dict[str, Any]:
        calls.append(1)
        return sets[min(len(calls), len(sets)) - 1]

    cache = JwksCache(fetch, min_refresh_seconds=30, clock=lambda: now[0])
    assert cache.key_for(issuer.rsa_kid) is not None
    assert len(calls) == 1
    assert cache.key_for("rsa-2") is None  # within the interval: no refetch
    assert len(calls) == 1
    now[0] += 31
    assert cache.key_for("rsa-2") is not None
    assert len(calls) == 2
    assert cache.key_for("unknown") is None
    assert len(calls) == 2


def test_jwks_cache_keeps_old_keys_when_fetch_fails(issuer: TestIssuer) -> None:
    now = [1000.0]
    state = {"fail": False}

    def fetch() -> dict[str, Any]:
        if state["fail"]:
            raise OSError("unreachable")
        return issuer.jwks()

    cache = JwksCache(fetch, min_refresh_seconds=30, clock=lambda: now[0])
    assert cache.key_for(issuer.rsa_kid) is not None
    state["fail"] = True
    now[0] += 31
    assert cache.key_for("other") is None
    assert cache.key_for(issuer.rsa_kid) is not None


# --- review round: audit rows, origin, revocation, token type, roles, keys -------


def _denial_scenarios(issuer: TestIssuer) -> list[tuple[str, Request]]:
    claims = issuer.claims()
    del claims["sub"]
    claims.pop("person_id")
    return [
        ("abc", request()),
        (TestIssuer().issue(), request()),
        (issuer.issue(iss="https://login.example.test/realms/other"), request()),
        (issuer.issue(aud="mcp-qdrant"), request(origin_header=STUDIO)),
        (issuer.issue(azp=FOREIGN), request(origin_header="assist-gate")),
        (issuer.token(claims), request()),
        (issuer.issue(sub="svc-flow-ingest-id", azp=SERVICE, person=False), request()),
        (issuer.issue(roles=[]), request()),
        (issuer.issue(azp=DATA_UI), request(effect=Effect.DELETE)),
    ]


def test_every_row_names_every_identity_field(issuer: TestIssuer, make_chain: ChainFactory) -> None:
    chain, audit = make_chain()
    for token, req in _denial_scenarios(issuer):
        denied(chain, token, req)
    chain.check(issuer.issue(azp=DATA), request(origin_header="assist-gate"))
    assert len(audit.rows) == len(_denial_scenarios(issuer)) + 1
    for row in audit.rows:
        assert set(row) >= IDENTITY_FIELDS
        assert (row["service_account"] is not None) == (row["identity_kind"] == "service")
        assert (row["origin_azp"] is None) == (row["origin_source"] is None)


def test_signed_token_rows_carry_identity_kind_before_step_four(
    issuer: TestIssuer, make_chain: ChainFactory
) -> None:
    # A signed token names its subject, azp and identity kind in every later row
    # (foreign audience, foreign azp), so the row is a complete 'operation' event.
    chain, audit = make_chain()
    denied(chain, issuer.issue(aud="mcp-qdrant"))
    denied(chain, issuer.issue(azp="svc-unlisted-reader", sub="svc-x-id", person=False))
    assert audit.rows[0]["identity_kind"] == "person"
    assert audit.rows[1]["identity_kind"] == "service"
    assert audit.rows[1]["service_account"] == "svc-unlisted-reader"


def test_denied_row_records_the_asserted_origin(
    issuer: TestIssuer, make_chain: ChainFactory
) -> None:
    # A mismatch on a denied request is visible in the one denied row; the
    # separate mismatch event is only written for allowed requests.
    chain, audit = make_chain()
    denied(
        chain, issuer.issue(azp=DATA), request(effect=Effect.DELETE, origin_header="assist-gate")
    )
    assert len(audit.rows) == 1
    row = audit.rows[0]
    assert row["event"] == "operation"
    assert row["result"] == "denied"
    assert (row["origin_azp"], row["origin_source"]) == (STUDIO, "policy")
    assert row["origin_asserted_by"] == "assist-gate"
    # before the origin is known, the asserted value is still recorded
    audit.rows.clear()
    denied(chain, issuer.issue(aud="mcp-qdrant"), request(origin_header="assist-gate"))
    assert audit.rows[0]["origin_azp"] is None
    assert audit.rows[0]["origin_asserted_by"] == "assist-gate"


def test_chain_holder_without_origin_is_refused_at_construction() -> None:
    # Default upstream_origins while the allow list releases papaia-data for the
    # own audience: the server would name a Data client as origin (RE-96).
    with pytest.raises(ValueError, match="chain holder"):
        make_config(upstream=None)
    with pytest.raises(ValueError, match="chain holder"):
        make_config(upstream={})


def test_default_upstream_origins_never_make_a_data_client_the_origin(
    issuer: TestIssuer, make_chain: ChainFactory
) -> None:
    allowlist = {"version": 1, "audiences": {AUDIENCE: {STUDIO: ["read"], DATA_UI: ["read"]}}}
    config = make_config(allowlist=allowlist, upstream=None)
    chain, audit = make_chain(config=config)
    token = issuer.issue(azp=DATA)
    error = denied(chain, token)
    assert error.reason is Reason.AZP_NOT_ALLOWED
    assert_envelope(error, "unauthenticated", 401)
    assert_denied_row(audit, token, azp=DATA, origin_azp=None)
    with pytest.raises(LookupError):
        config.origin_of(DATA)
    assert config.origin_of(DATA_UI) == (DATA_UI, "azp")


def test_revocations_argument_is_required(issuer: TestIssuer) -> None:
    with pytest.raises(TypeError):
        CheckChain(  # type: ignore[call-arg]
            make_config(), KeySet.from_jwks(issuer.jwks()), audit=Audit()
        )


def test_revocation_status_is_exposed(issuer: TestIssuer) -> None:
    keys = KeySet.from_jwks(issuer.jwks())
    disabled = CheckChain(make_config(), keys, audit=Audit(), revocations=None)
    status = disabled.revocation_status()
    assert status.state is RevocationState.DISABLED
    assert status.age_seconds is None

    not_loaded = CheckChain(make_config(), keys, audit=Audit(), revocations=lambda: None)
    status = not_loaded.revocation_status()
    assert status.state is RevocationState.NOT_LOADED
    assert status.age_seconds is None

    listed = RevocationList.from_dict({"seq": 3, "issued_at": NOW, "entries": []})
    loaded = CheckChain(
        make_config(), keys, audit=Audit(), revocations=lambda: listed, clock=lambda: NOW + 12.5
    )
    status = loaded.revocation_status()
    assert status.state is RevocationState.LOADED
    assert (status.seq, status.issued_at) == (3, NOW)
    assert status.age_seconds == 12.5


def test_a_source_without_a_usable_list_refuses_and_still_has_a_status(
    issuer: TestIssuer,
) -> None:
    def source() -> RevocationList | None:
        raise RevocationsUnavailableError("the signature does not verify")

    audit = Audit()
    keys = KeySet.from_jwks(issuer.jwks())
    chain = CheckChain(make_config(), keys, audit=audit, revocations=source, clock=lambda: NOW)
    with pytest.raises(RevocationsUnavailableError):
        chain.check(issuer.issue(iat=NOW), request())
    assert chain.revocation_status().state is RevocationState.NOT_LOADED
    assert chain.revocation_status().metrics() == ""


@pytest.mark.parametrize("typ", ["ID", "Refresh", "Logout", "bearer", None])
def test_only_access_tokens_are_accepted(
    issuer: TestIssuer, make_chain: ChainFactory, typ: str | None
) -> None:
    chain, audit = make_chain()
    claims = issuer.claims()
    if typ is None:
        del claims["typ"]
    else:
        claims["typ"] = typ
    token = issuer.token(claims)
    error = denied(chain, token)
    assert error.reason is Reason.TOKEN_TYPE
    assert_envelope(error, "unauthenticated", 401)
    assert len(audit.rows) == 1


@pytest.mark.parametrize("header_typ", ["JWT", "at+jwt", "application/at+jwt"])
def test_access_token_header_types_are_accepted(
    issuer: TestIssuer, make_chain: ChainFactory, header_typ: str
) -> None:
    chain, _ = make_chain()
    token = jwt.encode(
        issuer.claims(),
        issuer.rsa_key,
        algorithm="RS256",
        headers={"kid": issuer.rsa_kid, "typ": header_typ},
    )
    assert chain.check(token, request()).sub == "f3a1c2d4-anna"


@pytest.mark.parametrize("header_typ", ["logout+jwt", "dpop+jwt", "secevent+jwt", 7])
def test_other_header_types_are_rejected(
    issuer: TestIssuer, make_chain: ChainFactory, header_typ: object
) -> None:
    chain, _ = make_chain()
    token = jwt.encode(
        issuer.claims(),
        issuer.rsa_key,
        algorithm="RS256",
        headers={"kid": issuer.rsa_kid, "typ": header_typ},
    )
    assert denied(chain, token).reason is Reason.TOKEN_TYPE


def test_route_roles_must_be_named() -> None:
    values: dict[str, Any] = {
        "catalog_id": "paperless.documents",
        "operation": "search",
        "effect": Effect.READ,
    }
    with pytest.raises(TypeError):
        Request(**values)
    with pytest.raises(ValueError, match="no_role_required"):
        Request(**values, roles=frozenset())
    with pytest.raises(ValueError, match="no_role_required"):
        Request(**values, roles=frozenset({"paperless-user"}), no_role_required=True)


def test_route_without_role_is_an_explicit_choice(
    issuer: TestIssuer, make_chain: ChainFactory
) -> None:
    chain, _ = make_chain()
    req = request(roles=frozenset(), no_role_required=True)
    assert chain.check(issuer.issue(roles=[]), req).sub == "f3a1c2d4-anna"
    assert denied(chain, issuer.issue(roles=[])).reason is Reason.ROLE


def test_jwks_cache_exposes_the_age_of_its_keys(issuer: TestIssuer) -> None:
    now = [1000.0]
    state = {"fail": False}

    def fetch() -> dict[str, Any]:
        if state["fail"]:
            raise OSError("unreachable")
        return issuer.jwks()

    cache = JwksCache(fetch, min_refresh_seconds=30, max_age_seconds=300, clock=lambda: now[0])
    assert cache.age_seconds() is None
    assert cache.stale()
    cache.key_for(issuer.rsa_kid)
    assert cache.age_seconds() == 0
    assert not cache.stale()
    state["fail"] = True
    now[0] += 301
    assert cache.key_for(issuer.rsa_kid) is not None  # old keys kept ...
    assert cache.age_seconds() == 301
    assert cache.stale()  # ... and reported as stale for doctor
