"""Builder of the module context assertion vectors (``testing/vectors/module-context.v1.json``).

The assertions are signed here with raw JWS code, independent of
``papaia_kit.assertion``, so the vectors check the kit instead of repeating it.
Each run creates a new P-256 key and publishes only its public half; ECDSA
signatures differ per run, so a regenerated file is a new version of the
vectors that every consumer copies again byte for byte::

    uv run --locked python -m tests.assertion_vectors > testing/vectors/module-context.v1.json
"""

from __future__ import annotations

import base64
import hashlib
import json
import sys
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

HEADER = "X-Papaia-Module-Context"
TYPE = "papaia-module-context+jwt"
NOW = 1767225600
ISSUER = "papaia-studio-gateway"
AUDIENCE = "mcp-paperless"
KID = "vectors-studio-1"
# Example access token of RFC 9449 section 4.2; its ath is given there.
TOKEN = "Kz~8mXK1EalYznwH-LC-1fBAo.4Ljp~zsPE_NeO.gxU"  # noqa: S105 - published example
SUBJECT = "4f1c2b9e-0000-4000-8000-000000000001"
CONTEXT = {"module": "studio", "kind": "app", "id": "belege", "version": "7"}


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def ath(token: str) -> str:
    return b64(hashlib.sha256(token.encode("ascii")).digest())


def raw_signature(key: ec.EllipticCurvePrivateKey, data: bytes) -> bytes:
    r, s = decode_dss_signature(key.sign(data, ec.ECDSA(hashes.SHA256())))
    return r.to_bytes(32, "big") + s.to_bytes(32, "big")


def compact(
    key: ec.EllipticCurvePrivateKey,
    header: dict[str, Any],
    claims: dict[str, Any] | str,
) -> str:
    """Compact JWS over ``header`` and ``claims`` (a dict, or raw JSON text)."""
    body = claims if isinstance(claims, str) else json.dumps(claims, separators=(",", ":"))
    signing_input = f"{b64(json.dumps(header).encode())}.{b64(body.encode())}"
    return f"{signing_input}.{b64(raw_signature(key, signing_input.encode('ascii')))}"


def public_jwk(key: ec.EllipticCurvePrivateKey, kid: str) -> dict[str, str]:
    numbers = key.public_key().public_numbers()
    return {
        "kty": "EC",
        "crv": "P-256",
        "kid": kid,
        "alg": "ES256",
        "use": "sig",
        "x": b64(numbers.x.to_bytes(32, "big")),
        "y": b64(numbers.y.to_bytes(32, "big")),
    }


def claims(number: int, **changes: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "iss": ISSUER,
        "sub": SUBJECT,
        "aud": AUDIENCE,
        "ctx": dict(CONTEXT),
        "ath": ath(TOKEN),
        "iat": NOW - 5,
        "exp": NOW + 55,
        "jti": f"0b6f7c1e-1d2a-4c3b-9e8f-{number:012d}",
    }
    for name, value in changes.items():
        if value is None:
            values.pop(name, None)
        else:
            values[name] = value
    return values


class _Cases:
    """Signs the cases with one module key; ``other`` is a key nobody trusts."""

    def __init__(self) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.other = ec.generate_private_key(ec.SECP256R1())
        self.header = {"alg": "ES256", "kid": KID, "typ": TYPE}
        self.cases: list[dict[str, Any]] = []
        self.valid = self.signed(6)

    def add(self, name: str, expect: str, assertion: str, **extra: Any) -> None:
        case: dict[str, Any] = {"name": name, "assertion": assertion}
        case.update({"token": TOKEN, "subject": SUBJECT})
        case.update(extra)
        case["expect"] = expect
        self.cases.append(case)

    def signed(self, number: int, **changes: Any) -> str:
        return compact(self.key, self.header, claims(number, **changes))

    def accepted(self) -> None:
        context = {**CONTEXT, "issuer": ISSUER, "jti": claims(1)["jti"]}
        self.add("valid app context", "ok", self.signed(1), context=context)
        for number, kind, ident in (
            (2, "run", "r-812"),
            (3, "step", "r-812.s-3"),
            (4, "analysis", "a-9"),
        ):
            ctx = {"module": "flow" if kind != "analysis" else "data", "kind": kind, "id": ident}
            ctx["version"] = "2.1.0"
            self.add(f"valid {kind} context", "ok", self.signed(number, ctx=ctx))
        self.add("valid at the end of the leeway", "ok", self.signed(5, iat=NOW - 69, exp=NOW - 10))
        self.add("missing header", "missing", "")
        self.add("blank header", "missing", "   ")

    def malformed(self) -> None:
        self.add("two segments", "malformed", self.valid.rsplit(".", 1)[0])
        self.add("four segments", "malformed", self.valid + ".e30")
        self.add("padding in a segment", "malformed", self.valid.replace(".", "=.", 1))
        self.add(
            "header not json", "malformed", b64(b"not json") + self.valid[self.valid.index(".") :]
        )
        self.add(
            "type JWT", "malformed", compact(self.key, {**self.header, "typ": "JWT"}, claims(7))
        )
        self.add(
            "type missing", "malformed", compact(self.key, {"alg": "ES256", "kid": KID}, claims(8))
        )
        self.add(
            "crit in header",
            "malformed",
            compact(self.key, {**self.header, "crit": ["exp"]}, claims(9)),
        )
        jwk_header = {**self.header, "jwk": public_jwk(self.other, "embedded")}
        self.add("embedded key in header", "malformed", compact(self.key, jwk_header, claims(10)))
        self.add("unknown claim", "malformed", self.signed(11, nbf=NOW - 5))
        self.add("claim missing", "malformed", self.signed(12, jti=None))
        self.add(
            "unknown context field", "malformed", self.signed(13, ctx={**CONTEXT, "tenant": "a"})
        )
        self.add(
            "unknown context kind", "malformed", self.signed(14, ctx={**CONTEXT, "kind": "tool"})
        )
        self.add("context kind as array", "malformed", self.signed(38, ctx={**CONTEXT, "kind": []}))
        self.add(
            "context kind as object",
            "malformed",
            self.signed(39, ctx={**CONTEXT, "kind": {"app": "belege"}}),
        )
        self.add("subject with a lone surrogate", "malformed", self.signed(40, sub="a\ud800"))
        self.add(
            "context id with a colon", "malformed", self.signed(15, ctx={**CONTEXT, "id": "a:b"})
        )
        self.add("audience list", "malformed", self.signed(16, aud=[AUDIENCE]))
        self.add("iat as text", "malformed", self.signed(17, iat=str(NOW - 5)))
        self.add("exp as boolean", "malformed", self.signed(18, exp=True))
        self.add("exp as float", "malformed", self.signed(19, exp=NOW + 55.5))
        self.add("ath of wrong length", "malformed", self.signed(20, ath="abc"))
        self.add("short jti", "malformed", self.signed(21, jti="1234"))
        duplicate = json.dumps(claims(22), separators=(",", ":"))[:-1] + f',"aud":"{AUDIENCE}"}}'
        self.add("duplicate claim", "malformed", compact(self.key, self.header, duplicate))

    def refused(self) -> None:
        self.add("unknown issuer", "issuer", self.signed(23, iss="papaia-me"))
        none_header = {"alg": "none", "kid": KID, "typ": TYPE}
        unsigned = compact(self.key, none_header, claims(24)).rsplit(".", 1)[0] + "."
        self.add("alg none", "signature", unsigned)
        self.add(
            "alg HS256", "signature", compact(self.key, {**self.header, "alg": "HS256"}, claims(25))
        )
        self.add(
            "unknown kid",
            "signature",
            compact(self.key, {**self.header, "kid": "other-key"}, claims(26)),
        )
        self.add("signed by another key", "signature", compact(self.other, self.header, claims(27)))
        tampered = self.signed(28).split(".")
        tampered[1] = b64(
            json.dumps(claims(28, sub="4f1c2b9e-0000-4000-8000-000000000002")).encode()
        )
        self.add("payload changed after signing", "signature", ".".join(tampered))
        der = self.signed(29).split(".")
        self.add("signature truncated", "signature", f"{der[0]}.{der[1]}.{der[2][:-4]}")
        self.add("other audience", "audience", self.signed(30, aud="mcp-qdrant"))
        self.add("expired", "expired", self.signed(31, iat=NOW - 75, exp=NOW - 15))
        self.add("lifetime 61 seconds", "lifetime", self.signed(32, iat=NOW - 5, exp=NOW + 56))
        self.add("exp equals iat", "lifetime", self.signed(33, iat=NOW, exp=NOW))
        self.add("issued in the future", "lifetime", self.signed(34, iat=NOW + 11, exp=NOW + 30))
        self.add("wrong ath", "token_binding", self.signed(35, ath=ath(TOKEN + "x")))
        self.add("other token", "token_binding", self.signed(36), token=TOKEN.upper())
        self.add(
            "other subject",
            "subject",
            self.signed(37),
            subject="4f1c2b9e-0000-4000-8000-000000000009",
        )
        self.add("replayed jti", "replay", self.valid, seen_before=True)


def build() -> dict[str, Any]:
    cases = _Cases()
    cases.accepted()
    cases.malformed()
    cases.refused()
    return {
        "header": HEADER,
        "type": TYPE,
        "version": 1,
        "description": (
            "Test vectors for the module context assertion (contract/assertion.md). Every case is "
            "verified with the given modules, audience, leeway and fixed 'now', against the "
            "presented 'token' and 'subject'; 'expect' is 'ok' or the refusal code. A case with "
            "'seen_before' is verified once successfully first, then again. The signing key is "
            "a test key; only its public half is published."
        ),
        "audience": AUDIENCE,
        "now": NOW,
        "leeway_seconds": 10,
        "max_lifetime_seconds": 60,
        "modules": {ISSUER: {"keys": [public_jwk(cases.key, KID)]}},
        "cases": cases.cases,
    }


def main() -> int:
    sys.stdout.write(json.dumps(build(), indent=2, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
