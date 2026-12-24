"""Token exchange client: one audience per token, chain only as declared (V-13, PLT-11, PLT-59)."""

from __future__ import annotations

import base64
import http.client
import http.server
import json
import logging
import socketserver
import threading
from collections.abc import Iterator
from typing import Any

import pytest

from papaia_kit.exchange import (
    MAX_ASSERTION_LIFETIME,
    ClientSecret,
    ExchangeClient,
    ExchangedToken,
    ExchangeError,
    PrivateKeyJwt,
    UrllibTransport,
)
from tests.exchange_issuer import (
    ACCESS,
    ASSERTION_TYPE,
    GRANT,
    TOKEN_ENDPOINT,
    ClientSpec,
    IssuerDouble,
    TestSigner,
    b64,
    make_jwt,
    read_jwt,
)

ANNA = "3f6c1a52-0d1e-4a8b-9f53-6f1d8a2b7c10"
BERT = "9b2e7c41-5a3d-4c6f-8e21-0a9d4f6b3e72"
STUDIO = "papaia-studio-gateway"
DATA = "papaia-data"
KEYS = {STUDIO: b"studio-test-key", DATA: b"data-test-key", "flow-engine": b"flow-test-key"}


class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def issuer(clock: Clock) -> IssuerDouble:
    double = IssuerDouble(clock=clock)
    double.clients = {
        STUDIO: ClientSpec(
            key=KEYS[STUDIO],
            scopes=frozenset(
                {"aud-mcp-paperless", "aud-mcp-qdrant", "aud-flow", "aud-papaia-data"}
            ),
        ),
        DATA: ClientSpec(
            key=KEYS[DATA],
            scopes=frozenset({"aud-mcp-paperless", "aud-mcp-qdrant", "aud-mcp-mssql"}),
            chain_holder=True,
            upstream_origins=frozenset({STUDIO}),
        ),
        "flow-engine": ClientSpec(
            key=KEYS["flow-engine"], scopes=frozenset({"aud-mcp-paperless", "aud-mcp-qdrant"})
        ),
        "papaia-me": ClientSpec(secret="me-test-secret", scopes=frozenset({"aud-flow"})),
    }
    return double


def make_client(
    issuer: IssuerDouble, clock: Clock, client_id: str = STUDIO, **kwargs: Any
) -> ExchangeClient:
    auth = kwargs.pop("auth", None) or PrivateKeyJwt(TestSigner(KEYS[client_id]))
    return ExchangeClient(
        token_endpoint=TOKEN_ENDPOINT,
        client_id=client_id,
        auth=auth,
        transport=issuer,
        clock=clock,
        **kwargs,
    )


def studio_token(issuer: IssuerDouble, sub: str = ANNA, aud: str | list[str] = STUDIO) -> str:
    return issuer.session_token(sub, STUDIO, aud)


# --- one audience per token -------------------------------------------------


def test_requests_exactly_one_audience_and_its_scope(issuer: IssuerDouble, clock: Clock) -> None:
    client = make_client(issuer, clock)
    token = client.exchange(studio_token(issuer), "mcp-paperless", correlation_id="req-1")

    (request,) = issuer.requests
    assert request.form["grant_type"] == GRANT
    assert request.form["subject_token_type"] == ACCESS
    assert request.form["requested_token_type"] == ACCESS
    assert request.form["audience"] == "mcp-paperless"
    assert request.form["scope"] == "aud-mcp-paperless"
    assert request.headers["X-Papaia-Correlation-Id"] == "req-1"
    claims = read_jwt(token.access_token)
    assert claims["aud"] == "mcp-paperless"
    assert claims["azp"] == STUDIO
    assert token.audience == "mcp-paperless"
    assert token.origin_azp is None
    assert token.correlation_id == "req-1"


def test_keeps_sub_sid_and_auth_time(issuer: IssuerDouble, clock: Clock) -> None:
    subject = issuer.session_token(ANNA, STUDIO, STUDIO, sid="s-9", auth_time=1_799_999_000)
    token = make_client(issuer, clock).exchange(subject, "mcp-qdrant")
    claims = read_jwt(token.access_token)
    assert (claims["sub"], claims["sid"], claims["auth_time"]) == (ANNA, "s-9", 1_799_999_000)
    assert token.sub == ANNA


@pytest.mark.parametrize(
    "audience",
    [
        ["mcp-paperless", "mcp-qdrant"],
        ("mcp-paperless",),
        {"mcp-paperless", "mcp-qdrant"},
        "mcp-paperless mcp-qdrant",
        "mcp-paperless,mcp-qdrant",
        "aud-mcp-paperless",
        "",
        "flow-engine",  # a client that is never an audience
        "data",  # removed name
    ],
)
def test_second_audience_or_invalid_audience_is_refused_locally(
    issuer: IssuerDouble, clock: Clock, audience: Any
) -> None:
    client = make_client(issuer, clock)
    with pytest.raises(ExchangeError) as info:
        client.exchange(studio_token(issuer), audience)
    assert info.value.error_class == "invalid_input"
    assert issuer.requests == []


def test_issuer_refusal_of_the_pairing_is_reported(issuer: IssuerDouble, clock: Clock) -> None:
    client = make_client(issuer, clock)
    with pytest.raises(ExchangeError) as info:
        client.exchange(studio_token(issuer), "mcp-mssql")  # not paired for Studio
    assert info.value.error_class == "forbidden_or_not_found"
    assert info.value.status == 404  # default of the class: no existence hint
    assert info.value.reason == "exchange_refused"
    assert not info.value.retryable
    assert len(issuer.requests) == 1


# --- chain exchange only as declared ----------------------------------------


def test_chain_exchange_for_declared_downstream(issuer: IssuerDouble, clock: Clock) -> None:
    data = make_client(issuer, clock, DATA, downstream=("mcp-paperless", "mcp-qdrant", "mcp-mssql"))
    received = issuer.session_token(ANNA, STUDIO, DATA, auth_time=1_799_998_000)
    token = data.exchange(received, "mcp-paperless", correlation_id="chain-1")

    claims = read_jwt(token.access_token)
    assert claims["aud"] == "mcp-paperless"
    assert claims["azp"] == DATA
    assert claims["auth_time"] == 1_799_998_000
    assert token.origin_azp == STUDIO
    assert token.headers() == {
        "Authorization": f"Bearer {token.access_token}",
        "X-Papaia-Correlation-Id": "chain-1",
        "X-Papaia-Origin-Azp": STUDIO,
    }
    assert "X-Papaia-Origin-Azp" not in issuer.requests[0].headers


def test_chain_to_undeclared_audience_sends_nothing(issuer: IssuerDouble, clock: Clock) -> None:
    data = make_client(issuer, clock, DATA, downstream=("mcp-paperless",))
    received = issuer.session_token(ANNA, STUDIO, DATA)
    with pytest.raises(ExchangeError) as info:
        data.exchange(received, "mcp-qdrant")
    assert info.value.reason == "chain_not_declared"
    assert info.value.error_class == "forbidden_or_not_found"
    assert issuer.requests == []


def test_received_token_without_declaration_sends_nothing(
    issuer: IssuerDouble, clock: Clock
) -> None:
    # PLT-59-A3: a token issued for flow, exchanged by the Flow client without
    # declaration; a token issued for mcp-paperless, exchanged further.
    engine = make_client(issuer, clock, "flow-engine")
    for audience_of_token, target in (("flow", "mcp-paperless"), ("mcp-paperless", "mcp-qdrant")):
        received = issuer.session_token(ANNA, STUDIO, audience_of_token)
        with pytest.raises(ExchangeError) as info:
            engine.exchange(received, target)
        assert info.value.reason == "chain_not_declared"
    assert issuer.requests == []


@pytest.mark.parametrize(
    ("aud", "azp", "sid"),
    [
        ([DATA, "mcp-qdrant"], STUDIO, "s1"),  # multi-audience subject
        ("mcp-paperless", STUDIO, "s1"),  # not addressed to the chain holder
        (DATA, STUDIO, None),  # no person token
        (DATA, "svc-flow-events", None),  # service account
    ],
)
def test_chain_subject_must_be_a_single_audience_person_token(
    issuer: IssuerDouble, clock: Clock, aud: str | list[str], azp: str, sid: str | None
) -> None:
    data = make_client(issuer, clock, DATA, downstream=("mcp-paperless",))
    received = issuer.session_token(ANNA, azp, aud, sid=sid)
    with pytest.raises(ExchangeError) as info:
        data.exchange(received, "mcp-paperless")
    assert info.value.error_class == "forbidden_or_not_found"
    assert issuer.requests == []


def test_chain_from_unapproved_origin_is_refused_by_issuer(
    issuer: IssuerDouble, clock: Clock
) -> None:
    data = make_client(issuer, clock, DATA, downstream=("mcp-paperless",))
    received = issuer.session_token(ANNA, "assist-gate", DATA)
    with pytest.raises(ExchangeError) as info:
        data.exchange(received, "mcp-paperless")
    assert info.value.reason == "exchange_refused"


@pytest.mark.parametrize(
    "aud",
    [
        "mcp-paperless",  # a token Data already exchanged: the third hop
        DATA,  # a token Data holds for itself
    ],
)
@pytest.mark.parametrize("downstream", [("mcp-paperless", "mcp-qdrant"), ()])
def test_chain_holder_never_exchanges_its_own_token(
    issuer: IssuerDouble, clock: Clock, aud: str, downstream: tuple[str, ...]
) -> None:
    # Security 1.5 no. 2/3: the chain holder exchanges received chain tokens
    # only; a third hop over a Data-own token is refused, and no request is sent.
    data = make_client(issuer, clock, DATA, downstream=downstream)
    own = issuer.session_token(ANNA, DATA, aud)
    with pytest.raises(ExchangeError) as info:
        data.exchange(own, "mcp-qdrant")
    assert info.value.error_class == "forbidden_or_not_found"
    assert info.value.reason == "chain_holder_own_token"
    assert issuer.requests == []


def _data_request(issuer: IssuerDouble, subject: str, audience: str) -> tuple[int, bytes]:
    issuer.clients[DATA].secret = "data-test-secret"
    basic = base64.b64encode(b"papaia-data:data-test-secret").decode()
    form = {
        "grant_type": GRANT,
        "subject_token": subject,
        "subject_token_type": ACCESS,
        "requested_token_type": ACCESS,
        "audience": audience,
        "scope": f"aud-{audience}",
    }
    return issuer.post_form(TOKEN_ENDPOINT, form, {"Authorization": f"Basic {basic}"}, 5.0)


@pytest.mark.parametrize("aud", ["mcp-paperless", DATA])
def test_issuer_double_refuses_a_chain_holder_own_token(issuer: IssuerDouble, aud: str) -> None:
    # Policy data-chain applies to every exchange of the chain holder (Spike T3):
    # the double must refuse the third hop as the realm does.
    status, body = _data_request(issuer, issuer.session_token(ANNA, DATA, aud), "mcp-qdrant")
    assert status == 400
    assert json.loads(body)["error"] == "access_denied"
    received = issuer.session_token(ANNA, STUDIO, DATA)
    assert _data_request(issuer, received, "mcp-qdrant")[0] == 200


@pytest.mark.parametrize(
    ("client_id", "downstream"),
    [
        ("flow-engine", ("mcp-paperless",)),  # not an audience: cannot hold a chain
        (STUDIO, ("mcp-paperless",)),
        (DATA, ("mcp-paperless", "mcp-paperless ")),
        (DATA, ("papaia-data",)),  # chain back to itself
        (DATA, "mcp-paperless"),  # a string is not a list of audiences
    ],
)
def test_downstream_declaration_is_validated(client_id: str, downstream: Any) -> None:
    with pytest.raises((ValueError, TypeError)):
        ExchangeClient(
            token_endpoint=TOKEN_ENDPOINT,
            client_id=client_id,
            auth=PrivateKeyJwt(TestSigner(b"k")),
            downstream=downstream,
        )


@pytest.mark.parametrize("client_id", ["mcp-qdrant", "flow", "librechat", "Papaia-Data", ""])
def test_client_must_be_an_exchanging_client(client_id: str) -> None:
    with pytest.raises(ValueError):
        ExchangeClient(
            token_endpoint=TOKEN_ENDPOINT, client_id=client_id, auth=PrivateKeyJwt(TestSigner(b"k"))
        )


# --- preferences readers (core ADR 0046) --------------------------------------

READER = "mcp-paperless"
PREFS = "papaia-prefs"


def make_reader(
    issuer: IssuerDouble, clock: Clock, client_id: str = READER, **kwargs: Any
) -> ExchangeClient:
    issuer.clients[client_id] = ClientSpec(
        key=b"reader-test-key", scopes=frozenset({f"aud-{PREFS}"})
    )
    kwargs.setdefault("downstream", (PREFS,))
    return make_client(
        issuer, clock, client_id, auth=PrivateKeyJwt(TestSigner(b"reader-test-key")), **kwargs
    )


@pytest.mark.parametrize("client_id", ["mcp-paperless", "mcp-espocrm"])
def test_a_tool_server_exchanges_a_received_token_for_the_preferences(
    issuer: IssuerDouble, clock: Clock, client_id: str
) -> None:
    reader = make_reader(issuer, clock, client_id)
    received = issuer.session_token(ANNA, STUDIO, client_id)
    token = reader.exchange(received, PREFS)
    assert (token.audience, token.sub, token.origin_azp) == (PREFS, ANNA, STUDIO)
    assert issuer.requests[0].form["scope"] == "aud-papaia-prefs"


@pytest.mark.parametrize(
    "downstream", [("mcp-qdrant",), (PREFS, "mcp-qdrant"), ("papaia-data",), ("flow",)]
)
def test_a_reader_declares_the_preferences_and_nothing_else(
    issuer: IssuerDouble, clock: Clock, downstream: tuple[str, ...]
) -> None:
    with pytest.raises(ValueError, match="'papaia-prefs' only"):
        make_reader(issuer, clock, downstream=downstream)


def test_a_reader_asks_for_no_other_audience(issuer: IssuerDouble, clock: Clock) -> None:
    reader = make_reader(issuer, clock)
    received = issuer.session_token(ANNA, STUDIO, READER)
    with pytest.raises(ExchangeError) as info:
        reader.exchange(received, "mcp-qdrant")
    assert info.value.reason == "chain_not_declared"
    assert issuer.requests == []


def test_a_reader_takes_the_chat_token_with_several_audiences(
    issuer: IssuerDouble, clock: Clock
) -> None:
    reader = make_reader(issuer, clock)
    received = issuer.session_token(ANNA, "librechat", [READER, "mcp-qdrant"])
    assert reader.exchange(received, PREFS).audience == PREFS


@pytest.mark.parametrize(
    ("azp", "aud"),
    [
        (STUDIO, [READER, "mcp-qdrant"]),  # several audiences from another client than the chat
        ("librechat", ["mcp-qdrant", "flow"]),  # not among the audiences
        ("librechat", [READER, READER]),
        ("librechat", "mcp-qdrant"),
    ],
)
def test_a_reader_refuses_a_token_not_received_for_its_tools(
    issuer: IssuerDouble, clock: Clock, azp: str, aud: str | list[str]
) -> None:
    reader = make_reader(issuer, clock)
    with pytest.raises(ExchangeError) as info:
        reader.exchange(issuer.session_token(ANNA, azp, aud), PREFS)
    assert info.value.reason == "subject_audience_mismatch"
    assert issuer.requests == []


def test_the_chain_holder_takes_no_token_with_several_audiences(
    issuer: IssuerDouble, clock: Clock
) -> None:
    data = make_client(issuer, clock, DATA, downstream=("mcp-paperless",))
    received = issuer.session_token(ANNA, "librechat", [DATA, "mcp-qdrant"])
    with pytest.raises(ExchangeError) as info:
        data.exchange(received, "mcp-paperless")
    assert info.value.reason == "subject_audience_mismatch"
    assert issuer.requests == []


def test_a_reader_never_exchanges_a_token_of_its_own(issuer: IssuerDouble, clock: Clock) -> None:
    reader = make_reader(issuer, clock)
    with pytest.raises(ExchangeError) as info:
        reader.exchange(issuer.session_token(ANNA, READER, PREFS), PREFS)
    assert info.value.reason == "chain_holder_own_token"
    assert issuer.requests == []


@pytest.mark.parametrize(
    "unpaired",
    [
        ClientSpec(key=b"reader-test-key", token_exchange=False),  # no exchange on the client
        ClientSpec(key=b"reader-test-key"),  # exchange, but no scope of the preferences
        ClientSpec(),  # no key registered at the realm
    ],
)
def test_without_the_pairing_the_exchange_is_refused(
    issuer: IssuerDouble, clock: Clock, unpaired: ClientSpec
) -> None:
    reader = make_reader(issuer, clock)
    issuer.clients[READER] = unpaired
    with pytest.raises(ExchangeError) as info:
        reader.exchange(issuer.session_token(ANNA, STUDIO, READER), PREFS)
    assert info.value.error_class == "forbidden_or_not_found"
    assert info.value.reason in {"exchange_refused", "client_authentication_failed"}


@pytest.mark.parametrize("azp", ["librechat", STUDIO, "acme-app"])
def test_a_reader_refuses_a_token_without_a_session(
    issuer: IssuerDouble, clock: Clock, azp: str
) -> None:
    reader = make_reader(issuer, clock)
    with pytest.raises(ExchangeError) as info:
        reader.exchange(issuer.session_token(ANNA, azp, READER, sid=None), PREFS)
    assert info.value.reason == "not_a_person_token"
    assert issuer.requests == []


@pytest.mark.parametrize("client_id", ["mcp-paperless", "mcp-espocrm"])
def test_a_reader_authenticates_with_private_key_jwt_only(
    issuer: IssuerDouble, clock: Clock, client_id: str
) -> None:
    with pytest.raises(ValueError, match="private_key_jwt only"):
        make_client(
            issuer,
            clock,
            client_id,
            auth=ClientSecret("test-only-reader-secret"),
            downstream=(PREFS,),
        )


def test_a_reader_refuses_a_token_without_a_person(issuer: IssuerDouble, clock: Clock) -> None:
    reader = make_reader(issuer, clock)
    received = issuer.session_token(ANNA, "svc-flow-events", READER, sid=None)
    with pytest.raises(ExchangeError) as info:
        reader.exchange(received, PREFS)
    assert info.value.reason == "not_a_person_token"


# --- cache ------------------------------------------------------------------


def test_cache_hit_within_lifetime(issuer: IssuerDouble, clock: Clock) -> None:
    client = make_client(issuer, clock)
    subject = studio_token(issuer)
    first = client.exchange(subject, "mcp-paperless")
    clock.now += 100
    second = client.exchange(subject, "mcp-paperless", correlation_id="later")
    assert second.access_token == first.access_token
    assert second.correlation_id == "later"
    assert len(issuer.requests) == 1


def test_cache_never_outlives_the_token(issuer: IssuerDouble, clock: Clock) -> None:
    issuer.lifetime = 120
    issuer.expires_in = 3600  # response field longer than the token itself
    client = make_client(issuer, clock)
    subject = issuer.session_token(ANNA, STUDIO, STUDIO, lifetime=600)
    first = client.exchange(subject, "mcp-paperless")
    assert first.expires_at <= clock.now + 120
    clock.now += 120
    second = client.exchange(subject, "mcp-paperless")
    assert second.access_token != first.access_token
    assert len(issuer.requests) == 2


def test_cache_is_never_shared_across_persons(issuer: IssuerDouble, clock: Clock) -> None:
    client = make_client(issuer, clock)
    anna = client.exchange(studio_token(issuer, ANNA), "mcp-paperless")
    bert = client.exchange(studio_token(issuer, BERT), "mcp-paperless")
    assert read_jwt(anna.access_token)["sub"] == ANNA
    assert read_jwt(bert.access_token)["sub"] == BERT
    assert len(issuer.requests) == 2


def test_cache_entry_is_bound_to_the_subject_token(issuer: IssuerDouble, clock: Clock) -> None:
    # A token that merely claims Anna's sub must not read Anna's cached token.
    client = make_client(issuer, clock)
    client.exchange(studio_token(issuer, ANNA), "mcp-paperless")
    other = studio_token(issuer, ANNA)
    client.exchange(other, "mcp-paperless")
    assert len(issuer.requests) == 2


def test_cache_per_audience(issuer: IssuerDouble, clock: Clock) -> None:
    client = make_client(issuer, clock)
    subject = studio_token(issuer)
    paperless = client.exchange(subject, "mcp-paperless")
    qdrant = client.exchange(subject, "mcp-qdrant")
    assert read_jwt(paperless.access_token)["aud"] == "mcp-paperless"
    assert read_jwt(qdrant.access_token)["aud"] == "mcp-qdrant"


def test_identity_revoked_after_revocation(issuer: IssuerDouble, clock: Clock) -> None:
    client = make_client(issuer, clock)
    subject = studio_token(issuer)
    client.exchange(subject, "mcp-paperless")
    client.exchange(subject, "mcp-qdrant")
    bert_subject = studio_token(issuer, BERT)
    client.exchange(bert_subject, "mcp-paperless")
    issuer.revoked.add(ANNA)

    with pytest.raises(ExchangeError) as info:
        client.exchange(subject, "flow")
    assert info.value.error_class == "identity_revoked"
    assert info.value.status == 401
    assert not info.value.retryable
    # Every cached token of Anna is gone, Bert's stays.
    with pytest.raises(ExchangeError):
        client.exchange(subject, "mcp-paperless")
    requests = len(issuer.requests)
    client.exchange(bert_subject, "mcp-paperless")
    assert len(issuer.requests) == requests


def test_refusal_of_a_forged_token_keeps_the_person_cache(
    issuer: IssuerDouble, clock: Clock
) -> None:
    # A token with a forged signature that names Anna's sub is refused by the
    # issuer; only entries bound to that very token are dropped, not Anna's.
    client = make_client(issuer, clock)
    subject = studio_token(issuer)
    client.exchange(subject, "mcp-paperless")
    claims = read_jwt(subject) | {"jti": "forged"}
    forged = make_jwt(claims, key=b"not-the-issuer-key")
    with pytest.raises(ExchangeError) as info:
        client.exchange(forged, "mcp-paperless")
    assert info.value.error_class == "identity_revoked"
    requests = len(issuer.requests)
    client.exchange(subject, "mcp-paperless")
    assert len(issuer.requests) == requests


def test_forget_drops_every_entry_of_a_person(issuer: IssuerDouble, clock: Clock) -> None:
    client = make_client(issuer, clock)
    subject = studio_token(issuer)
    client.exchange(subject, "mcp-paperless")
    client.forget(ANNA)
    client.exchange(subject, "mcp-paperless")
    assert len(issuer.requests) == 2


def test_expired_subject_token_is_refused_locally(issuer: IssuerDouble, clock: Clock) -> None:
    client = make_client(issuer, clock)
    subject = studio_token(issuer)
    clock.now += 241
    with pytest.raises(ExchangeError) as info:
        client.exchange(subject, "mcp-paperless")
    assert info.value.error_class == "unauthenticated"
    assert issuer.requests == []


# --- client authentication --------------------------------------------------


def test_private_key_jwt_assertion(issuer: IssuerDouble, clock: Clock) -> None:
    client = make_client(issuer, clock)
    subject = studio_token(issuer)
    client.exchange(subject, "mcp-paperless")
    client.exchange(subject, "mcp-qdrant")
    first, second = (r.form for r in issuer.requests)
    assert first["client_assertion_type"] == ASSERTION_TYPE
    assert first["client_id"] == STUDIO
    assert "client_secret" not in first
    assert "Authorization" not in issuer.requests[0].headers
    header = json.loads(base64.urlsafe_b64decode(first["client_assertion"].split(".")[0] + "=="))
    assert header == {"alg": "ES256", "kid": "k1", "typ": "JWT"}
    claims = read_jwt(first["client_assertion"])
    assert claims["iss"] == claims["sub"] == STUDIO
    assert claims["aud"] == TOKEN_ENDPOINT
    assert 0 < claims["exp"] - claims["iat"] <= MAX_ASSERTION_LIFETIME  # type: ignore[operator]
    assert claims["jti"] != read_jwt(second["client_assertion"])["jti"]


@pytest.mark.parametrize("alg", ["HS256", "none", "RS512", ""])
def test_private_key_jwt_rejects_other_algorithms(alg: str) -> None:
    with pytest.raises(ValueError):
        PrivateKeyJwt(TestSigner(b"k", alg=alg))


def test_wrong_key_is_reported_as_client_authentication_failure(
    issuer: IssuerDouble, clock: Clock
) -> None:
    client = make_client(issuer, clock, auth=PrivateKeyJwt(TestSigner(b"wrong-key")))
    with pytest.raises(ExchangeError) as info:
        client.exchange(studio_token(issuer), "mcp-paperless")
    assert info.value.reason == "client_authentication_failed"
    assert info.value.error_class == "forbidden_or_not_found"


def test_client_secret_fallback(issuer: IssuerDouble, clock: Clock) -> None:
    secret = ClientSecret("me-test-secret")
    assert "me-test-secret" not in repr(secret)
    client = make_client(issuer, clock, "papaia-me", auth=secret)
    assert client.auth_method == "client_secret_basic"
    subject = issuer.session_token(ANNA, "papaia-me", "papaia-me")
    token = client.exchange(subject, "flow")
    assert read_jwt(token.access_token)["aud"] == "flow"
    assert "client_secret" not in issuer.requests[0].form


# --- boundary validation ----------------------------------------------------


@pytest.mark.parametrize(
    "subject",
    [
        None,
        b"abc.def.ghi",
        "",
        "not-a-jwt",
        "a.b",
        "a" * 20_000,
        "e30.e30.sig",  # no claims at all
        "e30.WzFd.sig",  # payload is a list
        "e30.!!!.sig",
    ],
)
def test_malformed_subject_token_is_refused_locally(
    issuer: IssuerDouble, clock: Clock, subject: Any
) -> None:
    with pytest.raises(ExchangeError) as info:
        make_client(issuer, clock).exchange(subject, "mcp-paperless")
    assert info.value.error_class in {"invalid_input", "unauthenticated"}
    assert issuer.requests == []


@pytest.mark.parametrize("given", [None, "x" * 65, "a b", "ä", "id;drop"])
def test_invalid_correlation_id_is_replaced(
    issuer: IssuerDouble, clock: Clock, given: str | None
) -> None:
    token = make_client(issuer, clock).exchange(
        studio_token(issuer), "mcp-paperless", correlation_id=given
    )
    sent = issuer.requests[0].headers["X-Papaia-Correlation-Id"]
    assert sent == token.correlation_id
    assert sent != given
    assert len(sent) == 36
    assert sent[14] == "7"  # UUIDv7


@pytest.mark.parametrize(
    "url",
    [
        "ftp://issuer.test/token",
        "https://user:pw@issuer.test/token",
        "https://issuer.test/token?x=1",
        "https://issuer.test/token#f",
        "issuer.test/token",
        "",
    ],
)
def test_token_endpoint_is_validated(url: str) -> None:
    with pytest.raises(ValueError):
        ExchangeClient(token_endpoint=url, client_id=STUDIO, auth=PrivateKeyJwt(TestSigner(b"k")))


def _break_claims(change: str) -> Any:
    def mutate(claims: dict[str, object]) -> None:
        if change == "two_aud":
            claims["aud"] = ["mcp-paperless", "mcp-qdrant"]
        elif change == "list_aud":
            claims["aud"] = ["mcp-qdrant"]
        elif change == "auth_time":
            claims["auth_time"] = 1
        elif change == "sub":
            claims["sub"] = BERT
        elif change == "azp":
            claims["azp"] = DATA
        elif change == "expired":
            claims["exp"] = claims["iat"]

    return mutate


@pytest.mark.parametrize("change", ["two_aud", "list_aud", "auth_time", "sub", "azp", "expired"])
def test_issued_token_must_match_the_request(
    issuer: IssuerDouble, clock: Clock, change: str
) -> None:
    issuer.mutate_claims = _break_claims(change)
    client = make_client(issuer, clock)
    with pytest.raises(ExchangeError) as info:
        client.exchange(studio_token(issuer), "mcp-paperless")
    assert info.value.error_class == "contract_mismatch"
    issuer.mutate_claims = None
    client.exchange(studio_token(issuer), "mcp-paperless")  # nothing was cached


@pytest.mark.parametrize(
    "access_token",
    [
        "not-a-jwt",
        "e30.!!!.sig",
        f"e30.{b64(b'{"Leaked-Member":1,"Leaked-Member":2}')}.sig",  # duplicate member
    ],
)
def test_malformed_issued_token_has_a_fixed_reason(
    issuer: IssuerDouble, clock: Clock, caplog: pytest.LogCaptureFixture, access_token: str
) -> None:
    caplog.set_level(logging.DEBUG)
    issuer.mutate_body = lambda body: body.update(access_token=access_token)
    with pytest.raises(ExchangeError) as info:
        make_client(issuer, clock).exchange(studio_token(issuer), "mcp-paperless")
    assert info.value.error_class == "contract_mismatch"
    assert info.value.reason == "malformed_access_token"
    assert "Leaked-Member" not in str(info.value)
    assert "Leaked-Member" not in caplog.text


def test_single_element_aud_list_is_accepted(issuer: IssuerDouble, clock: Clock) -> None:
    issuer.mutate_claims = lambda claims: claims.update(aud=["mcp-paperless"])
    token = make_client(issuer, clock).exchange(studio_token(issuer), "mcp-paperless")
    assert token.audience == "mcp-paperless"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda body: body.update(refresh_token="r"),
        lambda body: body.update(unexpected="x"),
        lambda body: body.update(token_type="mac"),
        lambda body: body.update(expires_in="300"),
        lambda body: body.update(expires_in=0),
        lambda body: body.pop("access_token"),
        lambda body: body.update(issued_token_type="urn:ietf:params:oauth:token-type:id_token"),
    ],
)
def test_issuer_response_is_validated(issuer: IssuerDouble, clock: Clock, mutate: Any) -> None:
    issuer.mutate_body = mutate
    with pytest.raises(ExchangeError) as info:
        make_client(issuer, clock).exchange(studio_token(issuer), "mcp-paperless")
    assert info.value.error_class == "contract_mismatch"


class _BrokenTransport:
    def __init__(self, status: int, body: bytes, raise_error: bool = False) -> None:
        self.status, self.body, self.raise_error = status, body, raise_error

    def post_form(self, url: str, form: Any, headers: Any, timeout: float) -> tuple[int, bytes]:
        if self.raise_error:
            raise OSError("connection refused")
        return self.status, self.body


@pytest.mark.parametrize(
    ("transport", "error_class", "retryable"),
    [
        (_BrokenTransport(503, b"down"), "upstream_unavailable", True),
        (_BrokenTransport(0, b"", raise_error=True), "upstream_unavailable", True),
        (_BrokenTransport(200, b"<html>"), "contract_mismatch", False),
        (_BrokenTransport(200, b"[]"), "contract_mismatch", False),
        (_BrokenTransport(400, b"not json"), "forbidden_or_not_found", False),
        (_BrokenTransport(302, b""), "contract_mismatch", False),
    ],
)
def test_transport_failures(
    issuer: IssuerDouble, clock: Clock, transport: Any, error_class: str, retryable: bool
) -> None:
    client = ExchangeClient(
        token_endpoint=TOKEN_ENDPOINT,
        client_id=STUDIO,
        auth=PrivateKeyJwt(TestSigner(KEYS[STUDIO])),
        transport=transport,
        clock=clock,
    )
    with pytest.raises(ExchangeError) as info:
        client.exchange(studio_token(issuer), "mcp-paperless")
    assert info.value.error_class == error_class
    assert info.value.retryable is retryable


# --- no token value in logs or messages ------------------------------------


def test_token_values_never_logged(
    issuer: IssuerDouble, clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    client = make_client(issuer, clock)
    subject = studio_token(issuer)
    token = client.exchange(subject, "mcp-paperless")
    client.exchange(subject, "mcp-paperless")
    issuer.revoked.add(ANNA)
    with pytest.raises(ExchangeError) as info:
        client.exchange(subject, "mcp-qdrant")
    secret_client = make_client(issuer, clock, "papaia-me", auth=ClientSecret("me-test-secret"))
    with pytest.raises(ExchangeError):
        secret_client.exchange(issuer.session_token(ANNA, "papaia-me", "papaia-me"), "flow")

    assert caplog.records, "exchanges are logged"
    secrets = [subject, token.access_token, "me-test-secret"]
    secrets += [r.form["client_assertion"] for r in issuer.requests if "client_assertion" in r.form]
    texts = [caplog.text, str(info.value), repr(info.value), repr(token), str(token)]
    for text in texts:
        for value in secrets:
            for part in value.split("."):
                assert part not in text
    assert ANNA not in caplog.text


def test_exchanged_token_is_immutable(issuer: IssuerDouble, clock: Clock) -> None:
    token = make_client(issuer, clock).exchange(studio_token(issuer), "mcp-paperless")
    assert isinstance(token, ExchangedToken)
    with pytest.raises(AttributeError):
        token.audience = "mcp-qdrant"  # type: ignore[misc]


# --- default transport ------------------------------------------------------


class _Handler(http.server.BaseHTTPRequestHandler):
    reply: tuple[int, dict[str, str], bytes] = (200, {}, b"{}")
    seen: list[tuple[str, dict[str, str], bytes]] = []  # noqa: RUF012

    def do_POST(self) -> None:
        length = int(self.headers["Content-Length"])
        type(self).seen.append((self.path, dict(self.headers), self.rfile.read(length)))
        status, headers, body = type(self).reply
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


@pytest.fixture
def http_issuer() -> Iterator[str]:
    _Handler.seen = []
    server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/token"
    finally:
        server.shutdown()
        server.server_close()


def test_urllib_transport_posts_form(http_issuer: str) -> None:
    _Handler.reply = (400, {"Content-Type": "application/json"}, b'{"error":"invalid_request"}')
    status, body = UrllibTransport().post_form(
        http_issuer, {"a": "1 2", "b": "x&y"}, {"X-Papaia-Correlation-Id": "c-1"}, 5.0
    )
    assert (status, json.loads(body)) == (400, {"error": "invalid_request"})
    path, headers, raw = _Handler.seen[0]
    assert path == "/token"
    assert headers["Content-Type"] == "application/x-www-form-urlencoded"
    assert headers["X-Papaia-Correlation-Id"] == "c-1"
    assert raw == b"a=1+2&b=x%26y"


def test_urllib_transport_does_not_follow_redirects(http_issuer: str) -> None:
    _Handler.reply = (307, {"Location": "http://127.0.0.1:9/elsewhere"}, b"")
    status, _ = UrllibTransport().post_form(http_issuer, {"a": "1"}, {}, 5.0)
    assert status == 307
    assert len(_Handler.seen) == 1


def test_urllib_transport_limits_the_response(http_issuer: str) -> None:
    _Handler.reply = (200, {}, b"x" * (UrllibTransport.MAX_RESPONSE + 1))
    with pytest.raises(OSError):
        UrllibTransport().post_form(http_issuer, {"a": "1"}, {}, 5.0)


class _RawHandler(socketserver.BaseRequestHandler):
    reply = b""

    def handle(self) -> None:
        self.request.recv(65536)
        self.request.sendall(type(self).reply)


@pytest.fixture
def raw_issuer() -> Iterator[str]:
    server = socketserver.TCPServer(("127.0.0.1", 0), _RawHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/token"
    finally:
        server.shutdown()
        server.server_close()


_PROTOCOL_ERRORS = [
    b"NOT-HTTP garbage\r\n\r\n",  # bad status line
    b"HTTP/1.1 200 OK\r\nContent-Length: 500\r\n\r\n" + b'{"access_token":',  # truncated
    b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n10\r\n{"a"',  # truncated chunk
    b"HTTP/1.1 200 OK\r\nX: " + b"y" * 70_000 + b"\r\n\r\n",  # header line too long
]


@pytest.mark.parametrize("reply", _PROTOCOL_ERRORS)
def test_urllib_transport_maps_protocol_errors_to_oserror(raw_issuer: str, reply: bytes) -> None:
    _RawHandler.reply = reply
    with pytest.raises(OSError):
        UrllibTransport().post_form(raw_issuer, {"a": "1"}, {}, 5.0)


@pytest.mark.parametrize("reply", _PROTOCOL_ERRORS)
def test_protocol_errors_are_upstream_unavailable(
    issuer: IssuerDouble, clock: Clock, raw_issuer: str, reply: bytes
) -> None:
    _RawHandler.reply = reply
    client = ExchangeClient(
        token_endpoint=raw_issuer,
        client_id=STUDIO,
        auth=PrivateKeyJwt(TestSigner(KEYS[STUDIO])),
        clock=clock,
    )
    with pytest.raises(ExchangeError) as info:
        client.exchange(studio_token(issuer), "mcp-paperless")
    assert info.value.error_class == "upstream_unavailable"
    assert info.value.reason == "issuer_unreachable"
