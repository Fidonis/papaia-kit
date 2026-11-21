"""Module context assertion (architecture V-11; STU-06): signing, verification, server modes."""

from __future__ import annotations

import base64
import json
import logging
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

import papaia_kit
from papaia_kit import cli
from papaia_kit.assertion import (
    ASSERTION_TYPE,
    DENIED_CODE,
    HEADER,
    MAX_LIFETIME_SECONDS,
    MODE_VARIABLE,
    Code,
    ContextDenied,
    ContextGuard,
    ContextInvalid,
    Kind,
    LruReplayCache,
    Mode,
    ModuleContextSigner,
    ModuleContextVerifier,
    access_token_hash,
    vectors_path,
)
from papaia_kit.audit import validate_event
from papaia_kit.authz import (
    AzpAllowList,
    Effect,
    IdentityKind,
    KeySet,
    Principal,
    Request,
    ServerConfig,
)
from tests import assertion_vectors as av
from tests.authz_issuer import TestIssuer

VECTORS: dict[str, Any] = json.loads(vectors_path().read_text(encoding="utf-8"))
CASES: list[dict[str, Any]] = VECTORS["cases"]
NOW = av.NOW
STUDIO = av.ISSUER
AUDIENCE = av.AUDIENCE


@pytest.fixture(scope="module")
def key() -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(ec.SECP256R1())


def make_signer(key: ec.EllipticCurvePrivateKey, **kwargs: Any) -> ModuleContextSigner:
    values: dict[str, Any] = {
        "issuer": STUDIO,
        "key": key,
        "kid": "studio-1",
        "module": "studio",
        "clock": lambda: NOW,
    }
    values.update(kwargs)
    return ModuleContextSigner(**values)


def modules_for(key: ec.EllipticCurvePrivateKey) -> dict[str, KeySet]:
    signer = make_signer(key)
    return {STUDIO: KeySet.from_jwks({"keys": [signer.public_jwk()]})}


def make_verifier(key: ec.EllipticCurvePrivateKey, now: float = NOW) -> ModuleContextVerifier:
    return ModuleContextVerifier(modules_for(key), audience=AUDIENCE, clock=lambda: now)


def sign(signer: ModuleContextSigner, **kwargs: Any) -> str:
    values: dict[str, Any] = {
        "token": av.TOKEN,
        "audience": AUDIENCE,
        "subject": av.SUBJECT,
        "kind": Kind.APP,
        "context_id": "belege",
        "version": "7",
    }
    values.update(kwargs)
    return signer.sign(**values)


# --- format and signer ---------------------------------------------------------------


def av_b64decode(segment: str) -> bytes:
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


def test_ath_matches_rfc_9449_example() -> None:
    assert access_token_hash(av.TOKEN) == "fUHyO2r2Z3DZ53EsNrWBb0xWXoaNy59IiKCAqksmQEo"


def test_signer_output_has_the_contract_shape(key: ec.EllipticCurvePrivateKey) -> None:
    assertion = sign(make_signer(key))
    header = json.loads(av_b64decode(assertion.split(".")[0]))
    claims = json.loads(av_b64decode(assertion.split(".")[1]))
    assert header == {"alg": "ES256", "kid": "studio-1", "typ": ASSERTION_TYPE}
    assert set(claims) == {"iss", "sub", "aud", "ctx", "ath", "iat", "exp", "jti"}
    assert claims["ctx"] == {"module": "studio", "kind": "app", "id": "belege", "version": "7"}
    assert claims["exp"] - claims["iat"] == MAX_LIFETIME_SECONDS
    assert claims["ath"] == access_token_hash(av.TOKEN)
    assert HEADER == "X-Papaia-Module-Context"


def test_signer_new_jti_per_call(key: ec.EllipticCurvePrivateKey) -> None:
    signer = make_signer(key)
    first = json.loads(av_b64decode(sign(signer).split(".")[1]))["jti"]
    second = json.loads(av_b64decode(sign(signer).split(".")[1]))["jti"]
    assert first != second


def test_signed_assertion_verifies(key: ec.EllipticCurvePrivateKey) -> None:
    context = make_verifier(key).verify(sign(make_signer(key)), token=av.TOKEN, subject=av.SUBJECT)
    assert (context.issuer, context.module, context.kind) == (STUDIO, "studio", Kind.APP)
    assert (context.context_id, context.version) == ("belege", "7")


@pytest.mark.parametrize("lifetime", [0, 61, -1])
def test_signer_refuses_lifetime_outside_one_to_sixty(
    key: ec.EllipticCurvePrivateKey, lifetime: int
) -> None:
    with pytest.raises(ValueError, match="lifetime"):
        make_signer(key, lifetime_seconds=lifetime)


def test_signer_refuses_other_keys() -> None:
    with pytest.raises(ValueError, match="P-256"):
        make_signer(ec.generate_private_key(ec.SECP384R1()))
    with pytest.raises(ValueError, match="P-256"):
        make_signer(rsa.generate_private_key(public_exponent=65537, key_size=2048))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("issuer", "not a client"),
        ("module", "Studio"),
        ("kid", ""),
    ],
)
def test_signer_validates_its_configuration(
    key: ec.EllipticCurvePrivateKey, field: str, value: str
) -> None:
    with pytest.raises(ValueError, match=field):
        make_signer(key, **{field: value})


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("audience", "Paperless"),
        ("subject", ""),
        ("context_id", "a:b"),
        ("version", ""),
        ("kind", "tool"),
        ("token", ""),
    ],
)
def test_signer_validates_each_call(
    key: ec.EllipticCurvePrivateKey, field: str, value: str
) -> None:
    with pytest.raises(ValueError, match=field):
        sign(make_signer(key), **{field: value})


def test_signer_loads_a_pem_file(tmp_path: Path, key: ec.EllipticCurvePrivateKey) -> None:
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    path = tmp_path / "module-context.pem"
    path.write_bytes(pem)
    signer = ModuleContextSigner.from_pem_file(
        path, issuer=STUDIO, kid="studio-1", module="studio", clock=lambda: NOW
    )
    assert signer.public_jwk() == make_signer(key).public_jwk()
    assert "d" not in signer.public_jwk()


# --- verifier: shared vectors ----------------------------------------------------------


def vector_verifier() -> ModuleContextVerifier:
    modules = {iss: KeySet.from_jwks(jwks) for iss, jwks in VECTORS["modules"].items()}
    return ModuleContextVerifier(
        modules,
        audience=VECTORS["audience"],
        leeway_seconds=VECTORS["leeway_seconds"],
        clock=lambda: VECTORS["now"],
    )


def test_vector_file_is_shipped_and_public_only() -> None:
    assert vectors_path() == papaia_kit.vectors_dir() / "module-context.v1.json"
    assert VECTORS["header"] == HEADER
    assert VECTORS["type"] == ASSERTION_TYPE
    assert VECTORS["max_lifetime_seconds"] == MAX_LIFETIME_SECONDS
    for jwks in VECTORS["modules"].values():
        assert all("d" not in jwk for jwk in jwks["keys"])
    assert {case["expect"] for case in CASES} == {"ok", *(code.value for code in Code)}


def test_vector_file_matches_the_builder() -> None:
    built = av.build()
    assert [(c["name"], c["expect"]) for c in built["cases"]] == [
        (c["name"], c["expect"]) for c in CASES
    ]


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_vector(case: dict[str, Any]) -> None:
    verifier = vector_verifier()
    args = {"token": case["token"], "subject": case["subject"]}
    if case.get("seen_before"):
        verifier.verify(case["assertion"], **args)
    if case["expect"] == "ok":
        context = verifier.verify(case["assertion"], **args)
        expected = case.get("context")
        if expected is not None:
            assert {
                "module": context.module,
                "kind": context.kind.value,
                "id": context.context_id,
                "version": context.version,
                "issuer": context.issuer,
                "jti": context.jti,
            } == expected
    else:
        with pytest.raises(ContextInvalid) as caught:
            verifier.verify(case["assertion"], **args)
        assert caught.value.code.value == case["expect"]


def test_refused_assertion_does_not_burn_its_jti(key: ec.EllipticCurvePrivateKey) -> None:
    verifier = make_verifier(key)
    assertion = sign(make_signer(key))
    with pytest.raises(ContextInvalid):
        verifier.verify(assertion, token="other-token", subject=av.SUBJECT)
    verifier.verify(assertion, token=av.TOKEN, subject=av.SUBJECT)


def test_replay_cache_claims_once_and_forgets_after_its_time() -> None:
    cache = LruReplayCache(ttl_seconds=10, max_entries=2)
    assert cache.claim("a", 0)
    assert not cache.claim("a", 9)
    assert cache.claim("a", 10)
    assert len(cache) == 1


def test_full_replay_cache_refuses_instead_of_evicting(
    caplog: pytest.LogCaptureFixture,
) -> None:
    cache = LruReplayCache(ttl_seconds=10, max_entries=2)
    assert cache.claim("a", 0)
    assert cache.claim("b", 1)
    with caplog.at_level(logging.WARNING, logger="papaia_kit.assertion"):
        assert not cache.claim("c", 2)
    assert "full" in caplog.text
    assert not cache.claim("a", 9), "an unexpired id was evicted"
    assert cache.claim("c", 10), "expired ids free their slot"
    assert len(cache) == 2


def test_concurrent_verification_accepts_an_assertion_once(
    key: ec.EllipticCurvePrivateKey,
) -> None:
    verifier = make_verifier(key)
    assertion = sign(make_signer(key))
    workers = 8
    barrier = threading.Barrier(workers)
    accepted: list[str] = []
    refused: list[Code] = []

    def call() -> None:
        barrier.wait()
        try:
            verifier.verify(assertion, token=av.TOKEN, subject=av.SUBJECT)
        except ContextInvalid as error:
            refused.append(error.code)
        else:
            accepted.append("ok")

    threads = [threading.Thread(target=call) for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(accepted) == 1
    assert refused == [Code.REPLAY] * (workers - 1)


class _SlowCache:
    """Shared store stand-in: a claim is atomic, but slow; the verifier must not race it."""

    def __init__(self) -> None:
        self._inner = LruReplayCache()
        self.calls = 0

    def claim(self, key: str, now: float) -> bool:
        self.calls += 1
        time.sleep(0.01)
        return self._inner.claim(key, now)


def test_verifier_uses_one_atomic_claim_per_accepted_assertion(
    key: ec.EllipticCurvePrivateKey,
) -> None:
    cache = _SlowCache()
    verifier = ModuleContextVerifier(
        modules_for(key), audience=AUDIENCE, replay=cache, clock=lambda: NOW
    )
    assertion = sign(make_signer(key))
    with pytest.raises(ContextInvalid):
        verifier.verify(assertion, token="other-token", subject=av.SUBJECT)
    assert cache.calls == 0, "a refused assertion must not reach the replay store"
    verifier.verify(assertion, token=av.TOKEN, subject=av.SUBJECT)
    with pytest.raises(ContextInvalid) as caught:
        verifier.verify(assertion, token=av.TOKEN, subject=av.SUBJECT)
    assert caught.value.code is Code.REPLAY
    assert cache.calls == 2


def unsigned_with(**changes: Any) -> str:
    """Header and payload only: the parse step must refuse before any key is used."""
    header = av.b64(json.dumps({"alg": "ES256", "kid": "studio-1", "typ": ASSERTION_TYPE}).encode())
    payload = av.b64(json.dumps(av.claims(90, **changes)).encode())
    return f"{header}.{payload}."


@pytest.mark.parametrize(
    "changes",
    [
        {"ctx": {**av.CONTEXT, "kind": []}},
        {"ctx": {**av.CONTEXT, "kind": {"a": 1}}},
        {"ctx": {**av.CONTEXT, "kind": 1}},
        {"sub": "\ud800"},
        {"sub": "a\udfffb"},
    ],
    ids=["kind array", "kind object", "kind number", "lone high surrogate", "lone low surrogate"],
)
def test_unauthenticated_odd_types_are_malformed(
    key: ec.EllipticCurvePrivateKey, changes: dict[str, Any]
) -> None:
    with pytest.raises(ContextInvalid) as caught:
        make_verifier(key).verify(unsigned_with(**changes), token=av.TOKEN, subject=av.SUBJECT)
    assert caught.value.code is Code.MALFORMED


def test_presented_subject_with_a_surrogate_is_a_subject_refusal(
    key: ec.EllipticCurvePrivateKey,
) -> None:
    with pytest.raises(ContextInvalid) as caught:
        make_verifier(key).verify(sign(make_signer(key)), token=av.TOKEN, subject="\ud800")
    assert caught.value.code is Code.SUBJECT


@pytest.mark.parametrize("kind", [[], {}, 1, None])
def test_signer_refuses_kind_of_another_type(key: ec.EllipticCurvePrivateKey, kind: Any) -> None:
    with pytest.raises(ValueError, match="kind"):
        sign(make_signer(key), kind=kind)


def test_signer_refuses_a_subject_with_a_surrogate(key: ec.EllipticCurvePrivateKey) -> None:
    with pytest.raises(ValueError, match="subject"):
        sign(make_signer(key), subject="\ud800")


def test_oversized_assertion_is_malformed(key: ec.EllipticCurvePrivateKey) -> None:
    with pytest.raises(ContextInvalid) as caught:
        make_verifier(key).verify("a" * 9000, token=av.TOKEN, subject=av.SUBJECT)
    assert caught.value.code is Code.MALFORMED


def test_rs256_key_of_the_module_is_not_used(key: ec.EllipticCurvePrivateKey) -> None:
    rsa_keys = KeySet.from_jwks(TestIssuer().jwks())
    verifier = ModuleContextVerifier({STUDIO: rsa_keys}, audience=AUDIENCE, clock=lambda: NOW)
    with pytest.raises(ContextInvalid) as caught:
        verifier.verify(sign(make_signer(key)), token=av.TOKEN, subject=av.SUBJECT)
    assert caught.value.code is Code.SIGNATURE


# --- server modes ------------------------------------------------------------------------


class Audit:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def __call__(self, row: dict[str, Any]) -> None:
        self.rows.append(row)


def server_config() -> ServerConfig:
    return ServerConfig(
        audience=AUDIENCE,
        issuer="https://login.example.test/realms/papaia",
        trust="addon",
        writer="mcp-paperless",
        allowlist=AzpAllowList.from_dict(
            {"version": 1, "audiences": {AUDIENCE: {STUDIO: ["read", "write"]}}}
        ),
    )


def principal() -> Principal:
    return Principal(
        sub=av.SUBJECT,
        person_id=av.SUBJECT,
        identity_kind=IdentityKind.PERSON,
        azp=STUDIO,
        audience=AUDIENCE,
        roles=frozenset({"paperless-user"}),
        issued_at=NOW - 30,
        expires_at=NOW + 270,
        origin_azp=STUDIO,
        origin_source="azp",
        origin_asserted_by=None,
        correlation_id="c0a8-4e2f-91",
        auth_time=NOW - 600,
        checked_at=NOW,
    )


def server_request() -> Request:
    return Request(
        catalog_id="paperless.documents",
        operation="add_note",
        effect=Effect.WRITE,
        roles=frozenset({"paperless-user"}),
        correlation_id="c0a8-4e2f-91",
    )


def make_guard(
    key: ec.EllipticCurvePrivateKey, mode: Mode, now: float = NOW
) -> tuple[ContextGuard, Audit]:
    audit = Audit()
    guard = ContextGuard(
        server_config(), modules_for(key), mode=mode, audit=audit, clock=lambda: now
    )
    return guard, audit


def guarded(guard: ContextGuard, header: str | None, token: str = av.TOKEN) -> Any:
    return guard.check(header, token=token, principal=principal(), request=server_request())


def assert_denied(
    guard: ContextGuard, audit: Audit, header: str | None, code: Code, **kw: Any
) -> None:
    with pytest.raises(ContextDenied) as caught:
        guarded(guard, header, **kw)
    denied = caught.value
    assert denied.code is code
    assert denied.status == 403
    assert denied.envelope.code == DENIED_CODE
    assert audit.rows == [denied.audit_row]
    row = denied.audit_row
    validate_event({**row, "source_seq": 1})  # the writer adds source_seq
    assert (row["result"], row["event"], row["role"]) == ("denied", "operation", "server")
    assert row["error_code"] == DENIED_CODE
    assert row["correlation_id"] == "c0a8-4e2f-91"
    assert row["sub"] == av.SUBJECT
    assert row["operation"] == "add_note"
    assert av.TOKEN not in json.dumps(row)
    if header:
        assert header not in json.dumps(row)


def test_enforce_refuses_a_replayed_assertion(key: ec.EllipticCurvePrivateKey) -> None:
    guard, audit = make_guard(key, Mode.ENFORCE)
    assertion = sign(make_signer(key))
    assert guarded(guard, assertion).context is not None
    audit.rows.clear()
    assert_denied(guard, audit, assertion, Code.REPLAY)


def test_enforce_refuses_a_wrong_ath(key: ec.EllipticCurvePrivateKey) -> None:
    guard, audit = make_guard(key, Mode.ENFORCE)
    assertion = sign(make_signer(key), token=av.TOKEN + "x")
    assert_denied(guard, audit, assertion, Code.TOKEN_BINDING)


def test_enforce_refuses_an_expired_assertion(key: ec.EllipticCurvePrivateKey) -> None:
    guard, audit = make_guard(key, Mode.ENFORCE, now=NOW + MAX_LIFETIME_SECONDS + 11)
    assert_denied(guard, audit, sign(make_signer(key)), Code.EXPIRED)


def test_enforce_refuses_a_call_without_assertion(key: ec.EllipticCurvePrivateKey) -> None:
    # STU-06-A1: an exchanged person token presented directly, without assertion.
    guard, audit = make_guard(key, Mode.ENFORCE)
    assert_denied(guard, audit, None, Code.MISSING)


def test_enforce_passes_a_valid_assertion_without_audit_row(
    key: ec.EllipticCurvePrivateKey,
) -> None:
    guard, audit = make_guard(key, Mode.ENFORCE)
    outcome = guarded(guard, sign(make_signer(key)))
    assert outcome.mode is Mode.ENFORCE
    assert outcome.code is None
    assert outcome.context is not None
    assert audit.rows == []
    # The server's own row of the operation names the app and its version.
    row = {
        "format": "papaia.audit/1",
        "time": "2026-01-01T00:00:00.000Z",
        "writer": "mcp-paperless",
        "result": "allowed",
        "event": "operation",
        **principal().audit_fields(),
        "catalog_id": "paperless.documents",
        "operation": "add_note",
        "effect": "write",
        **outcome.context.audit_fields(),
        "source_seq": 1,
    }
    validate_event(row)
    assert row["context"] == {"app": "belege:7"}


def test_log_mode_never_refuses_and_logs_the_code(
    key: ec.EllipticCurvePrivateKey, caplog: pytest.LogCaptureFixture
) -> None:
    guard, audit = make_guard(key, Mode.LOG)
    assertion = sign(make_signer(key), token=av.TOKEN + "x")
    with caplog.at_level(logging.INFO, logger="papaia_kit.assertion"):
        outcome = guarded(guard, assertion)
        missing = guarded(guard, None)
    assert (outcome.code, outcome.context) == (Code.TOKEN_BINDING, None)
    assert missing.code is Code.MISSING
    assert audit.rows == []
    text = caplog.text
    assert "token_binding" in text
    assert "missing" in text
    assert assertion not in text
    assert av.TOKEN not in text


def test_log_mode_names_app_and_version(
    key: ec.EllipticCurvePrivateKey, caplog: pytest.LogCaptureFixture
) -> None:
    # STU-06-A2: the server log names app and version.
    guard, _ = make_guard(key, Mode.LOG)
    with caplog.at_level(logging.INFO, logger="papaia_kit.assertion"):
        outcome = guarded(guard, sign(make_signer(key)))
    assert outcome.context is not None
    assert "module=studio" in caplog.text
    assert "app=belege" in caplog.text
    assert "version=7" in caplog.text
    assert "c0a8-4e2f-91" in caplog.text


def test_log_mode_reports_a_non_string_kind_as_malformed(
    key: ec.EllipticCurvePrivateKey,
) -> None:
    guard, audit = make_guard(key, Mode.LOG)
    outcome = guarded(guard, unsigned_with(ctx={**av.CONTEXT, "kind": []}))
    assert (outcome.mode, outcome.code, outcome.context) == (Mode.LOG, Code.MALFORMED, None)
    assert audit.rows == []


def test_enforce_refuses_a_non_string_kind_with_one_audit_row(
    key: ec.EllipticCurvePrivateKey,
) -> None:
    guard, audit = make_guard(key, Mode.ENFORCE)
    assert_denied(guard, audit, unsigned_with(ctx={**av.CONTEXT, "kind": {}}), Code.MALFORMED)


def test_off_mode_ignores_the_header(key: ec.EllipticCurvePrivateKey) -> None:
    guard, audit = make_guard(key, Mode.OFF)
    outcome = guarded(guard, "garbage")
    assert (outcome.mode, outcome.code, outcome.context) == (Mode.OFF, None, None)
    assert audit.rows == []


def test_guard_refuses_a_foreign_principal(key: ec.EllipticCurvePrivateKey) -> None:
    guard, _ = make_guard(key, Mode.ENFORCE)
    other = Principal(**{**principal().__dict__, "audience": "mcp-qdrant"})
    with pytest.raises(ValueError, match="audience"):
        guard.check(
            sign(make_signer(key)), token=av.TOKEN, principal=other, request=server_request()
        )


@pytest.mark.parametrize(
    ("environ", "mode"),
    [
        ({}, Mode.OFF),
        ({MODE_VARIABLE: "log"}, Mode.LOG),
        ({MODE_VARIABLE: "enforce"}, Mode.ENFORCE),
    ],
)
def test_mode_from_environment(environ: dict[str, str], mode: Mode) -> None:
    assert Mode.from_env(environ) is mode


def test_unknown_mode_fails_at_start() -> None:
    with pytest.raises(ValueError, match=MODE_VARIABLE):
        Mode.from_env({MODE_VARIABLE: "strict"})


# --- byte comparison of copied vectors (STU-06-A3) ---------------------------------------


def test_cli_compares_copied_vectors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    copy = tmp_path / "v1.json"
    copy.write_bytes(vectors_path().read_bytes())
    assert cli.main(["assertion", "vectors", "--compare", str(copy)]) == 0
    copy.write_bytes(vectors_path().read_bytes().replace(b"\n", b"\r\n", 1))
    assert cli.main(["assertion", "vectors", "--compare", str(copy)]) == 1
    assert "differs" in capsys.readouterr().err
    assert cli.main(["assertion", "vectors", "--compare", str(tmp_path / "absent.json")]) == 2


def test_cli_prints_the_vector_path(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["assertion", "vectors"]) == 0
    assert capsys.readouterr().out.strip() == str(vectors_path())
