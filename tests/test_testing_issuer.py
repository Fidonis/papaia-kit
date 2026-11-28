"""Kit test issuer (``testing/issuer/``): OIDC discovery, JWKS and test tokens for CI only."""

from __future__ import annotations

import json
import re
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from typing import Any

import jwt
import pytest

from papaia_kit.authz import (
    AuthzDenied,
    AzpAllowList,
    CheckChain,
    JwksCache,
    Request,
    ServerConfig,
)
from tests.server_probe import ISSUER_SCRIPT, TEST_ISS, load_issuer_module, running_issuer

ISSUER_DIR = ISSUER_SCRIPT.parent


@pytest.fixture(scope="module")
def issuer() -> Iterator[str]:
    with running_issuer() as url:
        yield url


def get(url: str) -> Any:
    with urllib.request.urlopen(url, timeout=5) as response:  # noqa: S310 - loopback test
        return json.loads(response.read())


def post(url: str, body: bytes, content_type: str = "application/json") -> tuple[int, Any]:
    request = urllib.request.Request(  # noqa: S310 - loopback test
        url, data=body, method="POST", headers={"Content-Type": content_type}
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_discovery_names_issuer_jwks_and_token_endpoint(issuer: str) -> None:
    document = get(f"{issuer}/.well-known/openid-configuration")
    assert document["issuer"] == TEST_ISS
    assert document["jwks_uri"] == f"{issuer}/jwks"
    assert document["token_endpoint"] == f"{issuer}/token"
    assert document["id_token_signing_alg_values_supported"] == ["RS256"]


def test_jwks_has_one_public_rsa_key(issuer: str) -> None:
    (key,) = get(f"{issuer}/jwks")["keys"]
    assert key["kty"] == "RSA"
    assert key["alg"] == "RS256"
    assert "d" not in key and "p" not in key


def chain_for(issuer: str, allowed: str = "papaia-studio-gateway") -> CheckChain:
    config = ServerConfig(
        audience="mcp-probe-notes",
        issuer=TEST_ISS,
        trust="addon",
        writer="probe",
        allowlist=AzpAllowList.from_dict(
            {"version": 1, "audiences": {"mcp-probe-notes": {allowed: ["read"]}}}
        ),
    )
    return CheckChain(
        config, JwksCache(lambda: get(f"{issuer}/jwks")), audit=lambda _: None, revocations=None
    )


def token(issuer: str, **claims: object) -> str:
    body = {"sub": "kit-anna", "azp": "papaia-studio-gateway", "aud": "mcp-probe-notes"}
    body.update(claims)  # type: ignore[arg-type]
    status, answer = post(f"{issuer}/token", json.dumps(body).encode())
    assert status == 200, answer
    assert answer["token_type"] == "Bearer"
    assert answer["expires_in"] == 300
    value: str = answer["access_token"]
    return value


def read_request() -> Request:
    return Request(
        catalog_id="probe.notes", operation="read_note", effect="read", roles=frozenset({"r"})
    )


def test_person_token_passes_the_kit_check_chain(issuer: str) -> None:
    principal = chain_for(issuer).check(token(issuer, roles=["r"]), read_request())
    assert principal.sub == "kit-anna"
    assert principal.person_id == "kit-anna"
    assert principal.azp == "papaia-studio-gateway"
    # A person token names its sign-in time, so a server row carries auth_time (PLT-11-A2).
    assert principal.auth_time is not None
    assert principal.auth_time == principal.issued_at
    fields = principal.audit_fields()
    assert fields["token_auth_time"] == fields["token_iat"] == principal.issued_at
    assert 0 <= fields["token_remaining_s"] <= 300


def test_foreign_tokens_from_the_issuer_are_refused_by_the_chain(issuer: str) -> None:
    chain = chain_for(issuer)
    for claims in (
        {"aud": "mcp-kit-foreign"},
        {"azp": "papaia-kit-testclient"},
        {"aud": ["mcp-probe-notes", "mcp-kit-foreign"], "azp": "librechat"},
    ):
        with pytest.raises(AuthzDenied) as denied:
            chain.check(token(issuer, roles=["r"], **claims), read_request())
        assert denied.value.status == 401


def test_service_token_has_no_session(issuer: str) -> None:
    chain = chain_for(issuer, allowed="svc-probe-sync")
    service = token(issuer, sub="svc-probe-sync", azp="svc-probe-sync", kind="service")
    request = Request(
        catalog_id="probe.notes",
        operation="read_note",
        effect="read",
        identity_kinds=frozenset({"service"}),  # type: ignore[arg-type]
        roles=frozenset(),
        no_role_required=True,
    )
    principal = chain.check(service, request)
    assert principal.person_id is None
    assert principal.auth_time is None


@pytest.mark.parametrize(
    ("body", "status"),
    [
        (b"{", 400),
        (b"[]", 400),
        (json.dumps({"sub": "a", "azp": "papaia-studio-gateway"}).encode(), 400),
        (json.dumps({"sub": "a", "azp": "x", "aud": "mcp-a", "scope": "openid"}).encode(), 400),
        (json.dumps({"sub": "a b", "azp": "papaia-studio-gateway", "aud": "mcp-a"}).encode(), 400),
        (json.dumps({"sub": "a", "azp": "Bad", "aud": "mcp-a"}).encode(), 400),
        (json.dumps({"sub": "a", "azp": "x", "aud": []}).encode(), 400),
        (json.dumps({"sub": "a", "azp": "x", "aud": ["a"] * 5}).encode(), 400),
        (json.dumps({"sub": "a", "azp": "x", "aud": "a", "lifetime": 0}).encode(), 400),
        (json.dumps({"sub": "a", "azp": "x", "aud": "a", "lifetime": True}).encode(), 400),
        (json.dumps({"sub": "a", "azp": "x", "aud": "a", "kind": "robot"}).encode(), 400),
        (json.dumps({"sub": "a", "azp": "x", "aud": "a", "roles": ["r"] * 17}).encode(), 400),
        (b" " * 5000, 413),
    ],
)
def test_token_requests_are_validated(issuer: str, body: bytes, status: int) -> None:
    code, answer = post(f"{issuer}/token", body)
    assert code == status
    assert set(answer) == {"error"}
    assert "eyJ" not in json.dumps(answer)


def test_token_request_needs_json_content_type(issuer: str) -> None:
    body = json.dumps({"sub": "a", "azp": "x", "aud": "a"}).encode()
    assert post(f"{issuer}/token", body, "text/plain")[0] == 415


def test_unknown_path_is_404(issuer: str) -> None:
    with pytest.raises(urllib.error.HTTPError) as error:
        get(f"{issuer}/admin")
    assert error.value.code == 404


def test_issuer_must_be_https() -> None:
    module = load_issuer_module()
    with pytest.raises(ValueError, match="https"):
        module.build_server("127.0.0.1", 0, issuer="http://issuer.kit.test")


def test_default_bind_is_loopback() -> None:
    module = load_issuer_module()
    args = module.parse_args([])
    assert args.host == "127.0.0.1"


def test_container_pins_base_image_and_hashes() -> None:
    dockerfile = (ISSUER_DIR / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^FROM python:3\.12-slim@sha256:[0-9a-f]{64}$", dockerfile, re.M)
    assert "--require-hashes" in dockerfile
    assert re.search(r"^USER \d+", dockerfile, re.M)
    requirements = (ISSUER_DIR / "requirements.txt").read_text(encoding="utf-8")
    pins = re.findall(r"^([a-z0-9-]+)==", requirements, re.M)
    assert sorted(pins) == ["cffi", "cryptography", "pycparser", "pyjwt"]


@pytest.mark.parametrize("host", ["0.0.0.0", "10.210.13.5", "::"])  # noqa: S104 - refused
def test_non_loopback_bind_needs_public_url(host: str) -> None:
    module = load_issuer_module()
    with pytest.raises(ValueError, match="--public-url"):
        module.build_server(host, 0)
    with pytest.raises(SystemExit) as stop:
        module.main(["--host", host, "--port", "0"])
    assert stop.value.code == 2


def test_public_url_is_advertised() -> None:
    module = load_issuer_module()
    server = module.build_server("127.0.0.1", 0, public_url="http://issuer:8080")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address[:2]
        discovery = get(f"http://{host}:{port}/.well-known/openid-configuration")
    finally:
        server.shutdown()
        server.server_close()
    assert discovery["jwks_uri"] == "http://issuer:8080/jwks"
    assert discovery["token_endpoint"] == "http://issuer:8080/token"


def test_container_entrypoint_cannot_start_without_public_url() -> None:
    dockerfile = (ISSUER_DIR / "Dockerfile").read_text(encoding="utf-8")
    entrypoint = re.search(r"^ENTRYPOINT (\[.*\])$", dockerfile, re.M)
    assert entrypoint is not None
    args = json.loads(entrypoint.group(1))
    assert "--public-url" not in args  # the caller must name it
    module = load_issuer_module()
    with pytest.raises(SystemExit):
        module.main(args[args.index("--host") :])


def test_auth_age_moves_the_sign_in_into_the_past() -> None:
    # A stale sign-in lets the me-v2 suite exercise the fresh sign-in demand (ME-19).
    module = load_issuer_module()
    now = 1_800_000_000
    request = {"sub": "kit-anna", "azp": "papaia-me", "aud": "probe-me", "auth_age": 600}
    claims = module.claims_for(request, TEST_ISS, now)
    assert claims["iat"] == now
    assert claims["auth_time"] == now - 600
    fresh = module.claims_for({**request, "auth_age": 0}, TEST_ISS, now)
    assert fresh["auth_time"] == now


@pytest.mark.parametrize(
    "extra",
    [
        {"auth_age": -1},
        {"auth_age": 86_401},
        {"auth_age": True},
        {"auth_age": "600"},
        {"auth_age": 600, "kind": "service"},
    ],
)
def test_auth_age_is_validated(extra: dict[str, object]) -> None:
    module = load_issuer_module()
    request = {"sub": "kit-anna", "azp": "papaia-me", "aud": "probe-me", **extra}
    with pytest.raises(module.BadRequestError):
        module.claims_for(request, TEST_ISS, 1_800_000_000)


# --- preferred_username (persons only) ---------------------------------------------


def test_person_token_with_preferred_username_carries_the_claim(issuer: str) -> None:
    # Servers that map the person to a backend user by name read this claim.
    value = token(issuer, roles=["r"], preferred_username="anna.berger@kit")
    claims = jwt.decode(value, options={"verify_signature": False})
    assert claims["preferred_username"] == "anna.berger@kit"
    assert claims["sub"] == "kit-anna"
    principal = chain_for(issuer).check(value, read_request())
    assert principal.sub == "kit-anna"


def test_without_preferred_username_the_claim_is_absent(issuer: str) -> None:
    claims = jwt.decode(token(issuer, roles=["r"]), options={"verify_signature": False})
    assert "preferred_username" not in claims
    module = load_issuer_module()
    request = {"sub": "kit-anna", "azp": "papaia-me", "aud": "probe-me"}
    assert "preferred_username" not in module.claims_for(request, TEST_ISS, 1_800_000_000)


def test_service_token_with_preferred_username_is_refused(issuer: str) -> None:
    body = {
        "sub": "svc-probe-sync",
        "azp": "svc-probe-sync",
        "aud": "mcp-probe-notes",
        "kind": "service",
        "preferred_username": "svc-probe-sync",
    }
    status, answer = post(f"{issuer}/token", json.dumps(body).encode())
    assert status == 400
    assert answer == {"error": "preferred_username is only allowed for persons"}


@pytest.mark.parametrize(
    "value",
    [
        "",
        "anna berger",
        "-anna",
        ".anna",
        "anna/berger",
        "änna",
        "anna\nberger",
        "a" * 129,
        None,
        42,
        True,
        ["anna"],
    ],
)
def test_preferred_username_follows_the_rules_of_sub(issuer: str, value: object) -> None:
    body = {"sub": "kit-anna", "azp": "papaia-studio-gateway", "aud": "mcp-probe-notes"}
    status, answer = post(
        f"{issuer}/token", json.dumps({**body, "preferred_username": value}).encode()
    )
    assert status == 400
    # The message names the field, never the value.
    assert answer == {"error": "preferred_username is malformed"}


def test_preferred_username_accepts_every_character_of_sub() -> None:
    module = load_issuer_module()
    name = "A0._:@|+-" + "z" * 119
    request = {"sub": "kit-anna", "azp": "papaia-me", "aud": "probe-me", "preferred_username": name}
    claims = module.claims_for(request, TEST_ISS, 1_800_000_000)
    assert claims["preferred_username"] == name
