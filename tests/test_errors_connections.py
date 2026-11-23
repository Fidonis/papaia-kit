"""Codes of the connection register in the kit error model (PLT-07-A1).

The connection register answers with its own `CONNECTIONS-*` codes. Each one
it emits maps to exactly one kit class and renders a display text in both
languages, so its clients never fall back to the generic class.
"""

from __future__ import annotations

import json

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from papaia_kit.errors import (
    CLASSES,
    ErrorClass,
    build_envelope,
    class_for_code,
    display_text,
    find_forbidden_patterns,
    is_known_code,
    load_catalog,
    parse_envelope,
)
from tests.test_errors import (
    CORRELATION_ID,
    LANGUAGES,
    SAMPLE_PARAMS,
    SCHEMA_PATH,
    _body_for,
)

F = ErrorClass.FORBIDDEN_OR_NOT_FOUND

# Every code the register and its client library emit, with its class.
REGISTRY_CODES: dict[str, ErrorClass] = {
    "CONNECTIONS-UNAUTHENTICATED": ErrorClass.UNAUTHENTICATED,
    "CONNECTIONS-FORBIDDEN": F,
    "CONNECTIONS-NOT-ALLOWED": F,
    "CONNECTIONS-NOT-FOUND": F,
    "CONNECTIONS-CONSENT-MISSING": F,
    "CONNECTIONS-FOUR-EYES": F,
    "CONNECTIONS-TARGET-NOT-APPROVED": F,
    "CONNECTIONS-INVALID": ErrorClass.INVALID_INPUT,
    "CONNECTIONS-TOO-LARGE": ErrorClass.INVALID_INPUT,
    "CONNECTIONS-STATE": ErrorClass.CONFLICT,
    "CONNECTIONS-RATE": ErrorClass.RATE_LIMITED,
    "CONNECTIONS-SERVICE-HELD": ErrorClass.BUDGET_EXCEEDED,
    "CONNECTIONS-UNREACHABLE": ErrorClass.UPSTREAM_UNAVAILABLE,
    "CONNECTIONS-KEYS": ErrorClass.UPSTREAM_UNAVAILABLE,
    "CONNECTIONS-TLS": ErrorClass.UPSTREAM_UNAVAILABLE,
    "CONNECTIONS-JOURNAL": ErrorClass.UPSTREAM_UNAVAILABLE,
    "CONNECTIONS-SEALING": ErrorClass.CONTRACT_MISMATCH,
    "CONNECTIONS-ERROR": ErrorClass.INTERNAL_ERROR,
    "CONNECTIONS-CLOSED": ErrorClass.INTERNAL_ERROR,
}

# The register answers these alike so that nobody learns whether an account or
# target exists; their texts equal the kit text for "not found or not permitted".
HIDING = ("CONNECTIONS-FORBIDDEN", "CONNECTIONS-NOT-ALLOWED", "CONNECTIONS-NOT-FOUND")

# Refusals that name their reason and therefore carry an own hint.
OWN_HINT = (
    "CONNECTIONS-CONSENT-MISSING",
    "CONNECTIONS-FOUR-EYES",
    "CONNECTIONS-TARGET-NOT-APPROVED",
)


def test_the_register_emits_nineteen_codes() -> None:
    assert len(REGISTRY_CODES) == 19


@pytest.mark.parametrize(("code", "cls"), REGISTRY_CODES.items())
def test_every_register_code_is_known_with_its_class(code: str, cls: ErrorClass) -> None:
    assert is_known_code(code), code
    assert class_for_code(code) is cls


def test_the_kit_lists_no_other_connections_code() -> None:
    catalog = load_catalog()
    listed = {c for c in (*catalog.classes, *catalog.aliases) if c.startswith("CONNECTIONS-")}
    assert listed == set(REGISTRY_CODES)


@pytest.mark.parametrize("code", REGISTRY_CODES)
@pytest.mark.parametrize("lang", LANGUAGES)
def test_every_register_code_has_a_text_in_both_languages(code: str, lang: str) -> None:
    text = display_text(code, correlation_id=CORRELATION_ID, lang=lang, params=SAMPLE_PARAMS)
    generic = display_text("PK-INTERNAL-001", correlation_id=CORRELATION_ID, lang=lang)
    assert text.what
    assert text.todo
    for part in text.parts()[:2]:
        assert find_forbidden_patterns(part) == [], (code, lang, part)
    if REGISTRY_CODES[code] is not ErrorClass.INTERNAL_ERROR:
        assert (text.what, text.todo) != (generic.what, generic.todo), code


@pytest.mark.parametrize("code", REGISTRY_CODES)
@pytest.mark.parametrize("lang", LANGUAGES)
def test_every_register_code_serialises_to_the_schema(code: str, lang: str) -> None:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    cls = REGISTRY_CODES[code]
    for status in CLASSES[cls].statuses:
        envelope = build_envelope(
            code, correlation_id=CORRELATION_ID, lang=lang, status=status, params=SAMPLE_PARAMS
        )
        body = envelope.to_dict()
        assert list(validator.iter_errors(body)) == []
        assert body["code"] == code
        assert body["class"] == cls.value
        assert parse_envelope(body) == envelope


@pytest.mark.parametrize("code", HIDING)
@pytest.mark.parametrize("lang", LANGUAGES)
def test_hiding_refusals_cannot_be_told_from_not_found(code: str, lang: str) -> None:
    kit = build_envelope("PK-ACCESS-001", correlation_id=CORRELATION_ID, lang=lang)
    mod = build_envelope(code, correlation_id=CORRELATION_ID, lang=lang)
    assert mod.error_class is F
    assert (mod.status, mod.title, mod.message, mod.hint) == (
        kit.status,
        kit.title,
        kit.message,
        kit.hint,
    )


@pytest.mark.parametrize("code", OWN_HINT)
@pytest.mark.parametrize("lang", LANGUAGES)
def test_named_refusals_keep_the_class_and_carry_an_own_hint(code: str, lang: str) -> None:
    kit = display_text("PK-ACCESS-001", correlation_id=CORRELATION_ID, lang=lang)
    own = display_text(code, correlation_id=CORRELATION_ID, lang=lang)
    assert class_for_code(code) is F
    assert own.what != kit.what
    assert own.todo != kit.todo


def test_consent_missing_names_the_delegation() -> None:
    de = display_text("CONNECTIONS-CONSENT-MISSING", correlation_id=CORRELATION_ID)
    en = display_text("CONNECTIONS-CONSENT-MISSING", correlation_id=CORRELATION_ID, lang="en")
    assert "Vollmacht" in de.what
    assert "Mein Bereich" in de.todo
    assert "delegation" in en.what
    assert "My area" in en.todo


def test_four_eyes_asks_for_a_second_person() -> None:
    de = display_text("CONNECTIONS-FOUR-EYES", correlation_id=CORRELATION_ID)
    en = display_text("CONNECTIONS-FOUR-EYES", correlation_id=CORRELATION_ID, lang="en")
    assert "zweite" in de.todo
    assert "second" in en.todo


@pytest.mark.parametrize(
    ("code", "other"),
    [
        ("CONNECTIONS-NOT-FOUND", ErrorClass.CONFLICT),
        ("CONNECTIONS-CONSENT-MISSING", ErrorClass.INVALID_INPUT),
        ("CONNECTIONS-KEYS", ErrorClass.INTERNAL_ERROR),
    ],
)
def test_parser_rejects_a_register_code_with_another_class(code: str, other: ErrorClass) -> None:
    with pytest.raises(ValueError, match="class does not match code"):
        parse_envelope(_body_for(code, other))
