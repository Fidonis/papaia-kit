"""Error envelope, class mapping and display texts (architecture V-06, pattern 8)."""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker

import papaia_kit
from papaia_kit import errors
from papaia_kit.errors import (
    CLASSES,
    GENERIC_CODE,
    ErrorClass,
    ErrorEnvelope,
    build_envelope,
    check_params,
    class_for_code,
    consequence_text,
    display_text,
    display_text_for,
    find_forbidden_patterns,
    load_catalog,
    parse_envelope,
)

SCHEMA_PATH = papaia_kit.schemas_dir() / "error.v1.schema.json"
LANGUAGES = ("de", "en")
CORRELATION_ID = "c0a8-4e2f-91"

REQUIRED_CLASSES = {
    "unauthenticated",
    "forbidden_or_not_found",
    "invalid_input",
    "conflict",
    "rate_limited",
    "upstream_unavailable",
    "identity_revoked",
    "class_exceeded",
    "contract_mismatch",
    "budget_exceeded",
}

# Values for every placeholder a code text may use, chosen to pass the checks.
SAMPLE_PARAMS = {"contact": "die Verwaltung", "role": "Studio-Prüfer", "n": "3", "step": "Freigabe"}


def _schema() -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return loaded


def _validator() -> Draft202012Validator:
    return Draft202012Validator(_schema(), format_checker=FormatChecker())


def _codes_by_class() -> dict[ErrorClass, str]:
    catalog = load_catalog()
    out: dict[ErrorClass, str] = {}
    for code, cls in sorted(catalog.classes.items()):
        out.setdefault(cls, code)
    return out


# --- schema -----------------------------------------------------------------


def test_schema_is_valid_draft_2020_12_and_named_after_its_file() -> None:
    schema = _schema()
    Draft202012Validator.check_schema(schema)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"].endswith("/error.v1.schema.json")
    assert schema["additionalProperties"] is False


def test_schema_lists_exactly_the_kit_classes() -> None:
    assert set(_schema()["properties"]["class"]["enum"]) == {c.value for c in ErrorClass}


def test_kit_has_at_least_the_required_classes() -> None:
    assert {c.value for c in ErrorClass} >= REQUIRED_CLASSES
    assert set(CLASSES) == set(ErrorClass)


@pytest.mark.parametrize("cls", list(ErrorClass), ids=lambda c: c.value)
@pytest.mark.parametrize("lang", LANGUAGES)
def test_every_class_serialises_to_the_schema(cls: ErrorClass, lang: str) -> None:
    code = _codes_by_class()[cls]
    for status in CLASSES[cls].statuses:
        envelope = build_envelope(
            code, correlation_id=CORRELATION_ID, lang=lang, status=status, params=SAMPLE_PARAMS
        )
        body = envelope.to_dict()
        assert list(_validator().iter_errors(body)) == []
        assert body["class"] == cls.value
        assert body["status"] == status
        assert body["retryable"] is CLASSES[cls].retryable
        assert body["type"] == f"https://schemas.papaia.dev/errors/{cls.value}"
        assert parse_envelope(body) == envelope


def test_every_class_has_a_kit_code() -> None:
    assert set(_codes_by_class()) == set(ErrorClass)


def test_class_table_matches_the_specification() -> None:
    expected = {
        "unauthenticated": ({401}, False),
        "forbidden_or_not_found": ({403, 404}, False),
        "invalid_input": ({400, 422}, False),
        "conflict": ({409, 412}, False),
        "rate_limited": ({429}, True),
        "upstream_unavailable": ({502, 503, 504}, True),
        "identity_revoked": ({401}, False),
        "class_exceeded": ({403}, False),
        "contract_mismatch": ({409}, False),
        "budget_exceeded": ({429}, False),
    }
    for name, (statuses, retryable) in expected.items():
        spec = CLASSES[ErrorClass(name)]
        assert set(spec.statuses) == statuses, name
        assert spec.retryable is retryable, name


def _valid_body() -> dict[str, Any]:
    return build_envelope("PK-ACCESS-001", correlation_id=CORRELATION_ID).to_dict()


INVALID_BODIES: dict[str, dict[str, Any]] = {
    "unknown field": {"detail": "x"},
    "class not in list": {"class": "teapot"},
    "type does not match class": {"type": "https://schemas.papaia.dev/errors/conflict"},
    "status not allowed for class": {"status": 500},
    "retryable wrong for class": {"retryable": True},
    "retry hint on a final error": {"retry_after": 30},
    "correlation id too long": {"correlation_id": "a" * 65},
    "correlation id with spaces": {"correlation_id": "a b"},
    "code without module": {"code": "STEP-403"},
    "code in lower case": {"code": "flow-step-403"},
    "empty message": {"message": ""},
    "message too long": {"message": "x" * 401},
    "status as string": {"status": "404"},
    "missing hint": {"hint": None},
}


@pytest.mark.parametrize("change", INVALID_BODIES.values(), ids=list(INVALID_BODIES))
def test_schema_and_parser_reject_invalid_envelopes(change: dict[str, Any]) -> None:
    body = {**_valid_body(), **change}
    body = {k: v for k, v in body.items() if v is not None}
    assert list(_validator().iter_errors(body)), "schema accepts it"
    with pytest.raises(ValueError):
        parse_envelope(body)


def test_rate_limited_requires_a_retry_hint() -> None:
    body = build_envelope("PK-RATE-001", correlation_id=CORRELATION_ID).to_dict()
    assert body["retry_after"] == errors.DEFAULT_RETRY_AFTER
    del body["retry_after"]
    assert list(_validator().iter_errors(body))
    with pytest.raises(ValueError):
        parse_envelope(body)


def test_retry_hint_and_headers() -> None:
    envelope = build_envelope("PK-RATE-001", correlation_id=CORRELATION_ID, retry_after=17)
    assert envelope.retry_after == 17
    assert envelope.http_headers() == {
        "Content-Type": "application/problem+json",
        "Retry-After": "17",
    }
    final = build_envelope("PK-ACCESS-001", correlation_id=CORRELATION_ID)
    assert final.http_headers() == {"Content-Type": "application/problem+json"}
    with pytest.raises(ValueError):
        build_envelope("PK-ACCESS-001", correlation_id=CORRELATION_ID, retry_after=5)


def test_parser_rejects_non_objects() -> None:
    values: tuple[object, ...] = (None, [], "x", 3)
    for value in values:
        with pytest.raises(ValueError):
            parse_envelope(value)


# --- mapping of module codes ------------------------------------------------


def test_every_mapped_code_belongs_to_exactly_one_class_and_has_texts() -> None:
    catalog = load_catalog()
    assert catalog.classes, "mapping is empty"
    for code, cls in catalog.classes.items():
        assert isinstance(cls, ErrorClass)
        assert re.fullmatch(errors.CODE_PATTERN, code), code
        for lang in LANGUAGES:
            assert code in catalog.texts[lang], (lang, code)
    for lang in LANGUAGES:
        assert set(catalog.texts[lang]) == set(catalog.classes), lang


@pytest.mark.parametrize(
    "code", ["FLOW-NOPE-999", "DATA-UNKNOWN", "CONNECT-X-1", "WORK-CHAT-1", "MCP-NEW-CODE-7"]
)
def test_unknown_module_code_maps_to_the_generic_class(code: str) -> None:
    assert class_for_code(code) is ErrorClass.INTERNAL_ERROR
    envelope = build_envelope(code, correlation_id=CORRELATION_ID)
    generic = build_envelope(GENERIC_CODE, correlation_id=CORRELATION_ID)
    assert envelope.code == code
    assert envelope.error_class is ErrorClass.INTERNAL_ERROR
    assert (envelope.message, envelope.hint, envelope.status) == (
        generic.message,
        generic.hint,
        generic.status,
    )
    assert list(_validator().iter_errors(envelope.to_dict())) == []


@pytest.mark.parametrize(
    "code",
    [
        "",
        "drop table",
        "flow-step-1",
        "X" * 80,
        "FOO-BAR-1",
        "FLOW-",
        "FLOW-a\nb",
        "CONNECTIONS-X-1",
    ],
)
def test_malformed_code_is_replaced_by_the_generic_code(code: str) -> None:
    assert class_for_code(code) is ErrorClass.INTERNAL_ERROR
    envelope = build_envelope(code, correlation_id=CORRELATION_ID)
    assert envelope.code == GENERIC_CODE


@pytest.mark.parametrize("alias", ["STUDIO-REVIEW-001", "FLOW-REVIEW-SELF", "DATA-REVIEW-SELF"])
def test_review_self_aliases_share_the_kit_text(alias: str) -> None:
    catalog = load_catalog()
    assert catalog.aliases[alias] == "PK-REVIEW-SELF"
    assert class_for_code(alias) is ErrorClass.FORBIDDEN_OR_NOT_FOUND
    for lang in LANGUAGES:
        a = display_text(alias, correlation_id=CORRELATION_ID, lang=lang, params=SAMPLE_PARAMS)
        k = display_text(
            "PK-REVIEW-SELF", correlation_id=CORRELATION_ID, lang=lang, params=SAMPLE_PARAMS
        )
        assert (a.what, a.consequence, a.todo) == (k.what, k.consequence, k.todo)
    de = display_text(alias, correlation_id=CORRELATION_ID, params={"role": "Studio-Prüfer"})
    assert de.what == "Sie können Ihre eigene Version nicht prüfen."
    assert de.consequence == "Es wurde nichts geändert."
    assert de.todo == "Bitten Sie eine zweite Person mit der Rolle Studio-Prüfer um die Prüfung."


def test_forbidden_or_not_found_defaults_to_404_and_one_text() -> None:
    # The kit offers one code for "not found or not permitted"; its texts do not
    # tell the two cases apart and do not depend on the status the target picks.
    # PLT-07-A2 itself (two real reads) is proven by the joint test ticket.
    catalog = load_catalog()
    assert catalog.class_codes[ErrorClass.FORBIDDEN_OR_NOT_FOUND] == "PK-ACCESS-001"
    default = build_envelope("PK-ACCESS-001", correlation_id=CORRELATION_ID)
    assert default.status == 404
    assert default.error_class is ErrorClass.FORBIDDEN_OR_NOT_FOUND
    as_403 = build_envelope("PK-ACCESS-001", correlation_id=CORRELATION_ID, status=403)
    assert (as_403.title, as_403.message, as_403.hint) == (
        default.title,
        default.message,
        default.hint,
    )
    assert "nicht vorhanden oder nicht" in default.message
    en = build_envelope("PK-ACCESS-001", correlation_id=CORRELATION_ID, lang="en")
    assert "does not exist or is not shared" in en.message


# --- correlation id ---------------------------------------------------------


def test_valid_correlation_id_is_kept() -> None:
    assert build_envelope("PK-ACCESS-001", correlation_id="abc-123").correlation_id == "abc-123"


@pytest.mark.parametrize("value", [None, "", "a b", "x" * 65, "ä", "id;drop"])
def test_missing_or_invalid_correlation_id_is_replaced_by_uuid7(value: str | None) -> None:
    cid = build_envelope("PK-ACCESS-001", correlation_id=value).correlation_id
    assert re.fullmatch(
        r"[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", cid
    ), cid


# --- display text (pattern 8) -----------------------------------------------


def test_display_text_has_three_parts() -> None:
    text = display_text(
        "PK-INPUT-001", correlation_id=CORRELATION_ID, lang="de", params=SAMPLE_PARAMS
    )
    assert text.consequence == "Es wurde nichts gespeichert."
    assert text.parts() == (f"{text.what} {text.consequence}", text.todo, "Kennung: c0a8-4e2f-91")
    en = display_text("PK-INPUT-001", correlation_id=CORRELATION_ID, lang="en")
    assert en.consequence == "Nothing was saved."
    assert en.reference == "Reference: c0a8-4e2f-91"


def test_display_text_can_name_the_code_before_the_reference() -> None:
    text = display_text("PK-ACCESS-001", correlation_id=CORRELATION_ID, with_code=True)
    assert text.reference == "PK-ACCESS-001 · Kennung: c0a8-4e2f-91"


def test_envelope_message_and_hint_come_from_the_catalog() -> None:
    envelope = build_envelope("PK-INPUT-001", correlation_id=CORRELATION_ID, lang="en")
    text = display_text("PK-INPUT-001", correlation_id=CORRELATION_ID, lang="en")
    assert envelope.message == f"{text.what} {text.consequence}"
    assert envelope.hint == text.todo
    assert envelope.title == load_catalog().titles["en"][ErrorClass.INVALID_INPUT]


def test_ask_contact_uses_default_and_given_contact() -> None:
    default = display_text("PK-IDENTITY-001", correlation_id=CORRELATION_ID)
    assert "{" not in default.todo
    given = display_text(
        "PK-IDENTITY-001", correlation_id=CORRELATION_ID, params={"contact": "die IT-Abteilung"}
    )
    assert given.todo == "Fragen Sie die IT-Abteilung."


BAD_PLACEHOLDER_VALUES: dict[str, dict[str, Any]] = {
    "placeholder in value": {"contact": "{role}"},
    "identifier": {"contact": "admin_team"},
    "identifier with capital": {"contact": "IT_Service"},
    "too long": {"contact": "x" * 121},
    "technical word": {"contact": "Token abgelaufen"},
    "unknown key": {"unknown": "x"},
    "not a string": {"contact": 3},
    "line feed": {"contact": "IT\nAbteilung"},
    "delete": {"contact": "IT\x7fAbteilung"},
    "c1 control": {"contact": "IT\x85Abteilung"},
    "ansi escape": {"contact": "\x1b[31mIT"},
    "bidi override": {"contact": "IT\u202eevil"},
    "zero width space": {"contact": "IT\u200bAbteilung"},
    "zero width joiner in step": {"step": "Frei\u200dgabe"},
    "byte order mark": {"role": "\ufeffPrüfer"},
    "private use": {"role": "Prüfer\ue000"},
    "line separator": {"step": "Frei\u2028gabe"},
    "paragraph separator": {"step": "Frei\u2029gabe"},
    "n not a number": {"n": "drei"},
}


@pytest.mark.parametrize(
    "params", BAD_PLACEHOLDER_VALUES.values(), ids=list(BAD_PLACEHOLDER_VALUES)
)
def test_check_params_rejects_bad_placeholder_values(params: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        check_params(params)


def test_check_params_accepts_names_people_may_see() -> None:
    assert check_params(SAMPLE_PARAMS) == SAMPLE_PARAMS
    assert check_params(None) == {}


@pytest.mark.parametrize(
    "params",
    [p for p in BAD_PLACEHOLDER_VALUES.values() if "contact" in p or "unknown" in p],
    ids=[k for k, p in BAD_PLACEHOLDER_VALUES.items() if "contact" in p or "unknown" in p],
)
def test_bad_contact_falls_back_to_the_default_contact(params: dict[str, Any]) -> None:
    # The error path never fails: a bad branding.contact gives the default text.
    text = display_text("PK-IDENTITY-001", correlation_id=CORRELATION_ID, params=params)
    assert text.todo == "Fragen Sie Ihre Ansprechstelle."
    envelope = build_envelope("PK-IDENTITY-001", correlation_id=CORRELATION_ID, params=params)
    assert envelope.hint == "Fragen Sie Ihre Ansprechstelle."
    assert list(_validator().iter_errors(envelope.to_dict())) == []


@pytest.mark.parametrize(
    ("code", "de", "en"),
    [
        ("STUDIO-REVIEW-001", "Studio-Prüfer", "Studio Reviewer"),
        ("FLOW-REVIEW-SELF", "Flow-Prüfer", "Flow Reviewer"),
        ("DATA-REVIEW-SELF", "Data-Prüfer", "Data Reviewer"),
        ("PK-REVIEW-SELF", "Prüfer", "Reviewer"),
    ],
)
def test_review_role_comes_from_the_module_without_params(code: str, de: str, en: str) -> None:
    envelope = build_envelope(code, correlation_id=CORRELATION_ID)
    assert envelope.hint == f"Bitten Sie eine zweite Person mit der Rolle {de} um die Prüfung."
    english = build_envelope(code, correlation_id=CORRELATION_ID, lang="en")
    assert english.hint == f"Ask a second person with the role {en} to review it."
    bad_role = build_envelope(code, correlation_id=CORRELATION_ID, params={"role": "x\u202ey"})
    assert bad_role.hint == envelope.hint


def test_code_texts_use_only_placeholders_with_a_default() -> None:
    catalog = load_catalog()
    for lang in LANGUAGES:
        for code, entry in catalog.texts[lang].items():
            used = set(re.findall(r"\{([a-z]+)\}", entry.what + entry.todo))
            assert used <= {"contact", "role"}, (lang, code, used)


def test_consequence_without_its_value_is_left_out_or_unnamed() -> None:
    assert consequence_text("de", "run_waits_before_step", {"step": "Freigabe"}) == (
        "Der Lauf wartet vor dem Schritt „Freigabe“."
    )
    assert consequence_text("de", "run_waits_before_step", {}) == (
        "Der Lauf wartet vor dem Schritt."
    )
    assert consequence_text("en", "run_paused_after_retries", {}) is None
    assert consequence_text("en", "run_paused_after_retries", {"n": "3"}) == (
        "The run was paused after 3 attempts."
    )


def test_unknown_language_is_rejected() -> None:
    with pytest.raises(ValueError):
        display_text("PK-ACCESS-001", correlation_id=CORRELATION_ID, lang="fr")


# --- catalog rules and forbidden patterns -----------------------------------


@pytest.mark.parametrize("lang", LANGUAGES)
def test_every_code_text_is_free_of_forbidden_patterns(lang: str) -> None:
    catalog = load_catalog()
    for code in catalog.classes:
        text = display_text(code, correlation_id=CORRELATION_ID, lang=lang, params=SAMPLE_PARAMS)
        for part in (text.what, text.consequence or "", text.todo):
            assert find_forbidden_patterns(part) == [], (lang, code, part)
        assert find_forbidden_patterns(catalog.titles[lang][catalog.classes[code]]) == []


@pytest.mark.parametrize("lang", LANGUAGES)
def test_code_texts_follow_pattern_8(lang: str) -> None:
    catalog = load_catalog()
    sentence_end = re.compile(r"[.!?](?:\s|$)")
    for code, entry in catalog.texts[lang].items():
        assert len(sentence_end.findall(entry.what)) == 1, (code, entry.what)
        assert len(sentence_end.findall(entry.todo)) == 1, (code, entry.todo)
        if entry.consequence is not None:
            assert entry.consequence in catalog.consequences[lang], (code, entry.consequence)


def test_consequence_lists_match_across_languages() -> None:
    catalog = load_catalog()
    assert set(catalog.consequences["de"]) == set(catalog.consequences["en"])
    assert catalog.consequences["de"]["kept"] == "Ihre Eingaben sind erhalten."
    assert catalog.consequences["en"]["not_executed"] == "Nothing was carried out."
    for lang in LANGUAGES:
        for key, sentence in catalog.consequences[lang].items():
            filled = sentence.replace("{n}", "3").replace("{step}", "Freigabe")
            assert find_forbidden_patterns(filled) == [], (lang, key)


SEEDED_BAD_MESSAGES = (
    "403",
    "Fehler 404",
    "Der Server meldet 500.",
    "FLOW-STEP-403 ist aufgetreten.",
    "Das Feld user_id fehlt.",
    "Die Datei config.yaml fehlt.",
    "Traceback (most recent call last):",
    "NullPointerException in Zeile 3",
    "Wert ist undefined.",
    "Wert ist null.",
    "Ihr Token ist abgelaufen.",
    "Der Scope fehlt.",
    "An error occurred.",
    '{"detail": "boom"}',
    "Bearer eyJhbGciOiJIUzI1NiJ9",
    "Kennung 3f2a9c4e5b6d7e8f9a0b1c2d3e4f5a6b",
    "at handler (server.js:12:5)",
    "Wert: {contact}",
)


@pytest.mark.parametrize("message", SEEDED_BAD_MESSAGES)
def test_forbidden_pattern_check_flags_seeded_bad_messages(message: str) -> None:
    assert find_forbidden_patterns(message), message


@pytest.mark.parametrize(
    "message",
    [
        "Die Auswertung konnte nicht an Studio übergeben werden.",
        "Versuchen Sie es in einigen Minuten erneut.",
        "Es wurden 3 Zeilen gelesen.",
        "The run was paused after 3 attempts.",
        "Fragen Sie die IT-Abteilung.",
    ],
)
def test_forbidden_pattern_check_passes_plain_sentences(message: str) -> None:
    assert find_forbidden_patterns(message) == []


def test_forbidden_patterns_live_in_the_contract() -> None:
    path = papaia_kit.contract_dir() / "forbidden-patterns.yaml"
    assert path.is_file()
    assert errors.load_forbidden_patterns()


# --- receiving side ---------------------------------------------------------

RAW_SERVER_TEXTS = {
    "bearer and stack trace": "Bearer eyJhbGciOiJIUzI1NiJ9.x.y Traceback raw server text",
    "python stack trace": 'Traceback (most recent call last): File "/srv/app.py", line 3',
    "file path": "Lesen fehlgeschlagen: /etc/papaia/secrets",
    "status code alone": "Der Server meldet 500.",
    "json": '{"detail": "boom"}',
    "technical word": "Ihr Token ist abgelaufen.",
}


@pytest.mark.parametrize("field", ["title", "message", "hint"])
@pytest.mark.parametrize("text", RAW_SERVER_TEXTS.values(), ids=list(RAW_SERVER_TEXTS))
def test_parser_rejects_raw_server_text(field: str, text: str) -> None:
    body = {**_valid_body(), field: text}
    with pytest.raises(ValueError, match="forbidden pattern"):
        parse_envelope(body)


CONTROL_TEXTS = {
    "ansi escape": "Nicht gefunden \x1b[31mjetzt",
    "bidi override": "Nicht gefunden \u202eevil",
    "bidi isolate": "Nicht gefunden \u2066evil\u2069",
    "zero width space": "Nicht\u200bgefunden",
    "c1 control": "Nicht\x85gefunden",
    "delete": "Nicht\x7fgefunden",
    "line separator": "Nicht\u2028gefunden",
    "byte order mark": "\ufeffNicht gefunden",
    "private use": "Nicht gefunden\ue000",
    "line feed": "Nicht\ngefunden",
}


@pytest.mark.parametrize("field", ["title", "message", "hint"])
@pytest.mark.parametrize("text", CONTROL_TEXTS.values(), ids=list(CONTROL_TEXTS))
def test_schema_and_parser_reject_control_and_format_characters(field: str, text: str) -> None:
    body = {**_valid_body(), field: text}
    assert list(_validator().iter_errors(body)), "schema accepts it"
    with pytest.raises(ValueError):
        parse_envelope(body)


def test_schema_text_pattern_covers_every_control_and_format_character() -> None:
    props = _schema()["properties"]
    patterns = {props[f]["pattern"] for f in ("title", "message", "hint")}
    assert len(patterns) == 1
    pattern = re.compile(patterns.pop())
    bad = {"Cc", "Cf", "Co", "Cs", "Zl", "Zp"}
    for cp in range(0x10000):
        ch = chr(cp)
        if unicodedata.category(ch) in bad:
            assert not pattern.search(f"a{ch}b"), hex(cp)
    assert pattern.search("Der Lauf wartet vor dem Schritt „Freigabe“. Äöü ß €")


def _body_for(code: str, cls: ErrorClass) -> dict[str, Any]:
    body = _valid_body()
    spec = CLASSES[cls]
    body.update(
        code=code,
        **{"class": cls.value},
        type=cls.type_uri,
        status=spec.default_status,
        retryable=spec.retryable,
    )
    if cls is ErrorClass.RATE_LIMITED:
        body["retry_after"] = 30
    return body


@pytest.mark.parametrize(
    ("code", "cls"),
    [
        ("PK-AUTH-001", ErrorClass.FORBIDDEN_OR_NOT_FOUND),
        ("PK-ACCESS-001", ErrorClass.CONFLICT),
        ("FLOW-REVIEW-SELF", ErrorClass.CONFLICT),
        ("PK-INTERNAL-001", ErrorClass.RATE_LIMITED),
    ],
)
def test_parser_rejects_a_known_code_with_another_class(code: str, cls: ErrorClass) -> None:
    with pytest.raises(ValueError, match="class does not match code"):
        parse_envelope(_body_for(code, cls))


def test_parser_accepts_an_unknown_well_formed_code_with_any_class() -> None:
    envelope = parse_envelope(_body_for("FLOW-NEW-001", ErrorClass.CONFLICT))
    assert envelope.error_class is ErrorClass.CONFLICT
    assert envelope.code == "FLOW-NEW-001"


def test_display_text_for_rebuilds_texts_from_code_and_ignores_received_text() -> None:
    received = ErrorEnvelope(
        type=ErrorClass.FORBIDDEN_OR_NOT_FOUND.type_uri,
        title="Bearer eyJhbGciOiJIUzI1NiJ9.x.y",
        status=404,
        code="PK-ACCESS-001",
        error_class=ErrorClass.FORBIDDEN_OR_NOT_FOUND,
        message="Traceback raw server text",
        hint="Ben D1 Gehaltsliste 2026",
        correlation_id=CORRELATION_ID,
        retryable=False,
    )
    for lang in LANGUAGES:
        shown = display_text_for(received, lang=lang)
        expected = display_text("PK-ACCESS-001", correlation_id=CORRELATION_ID, lang=lang)
        assert shown == expected
        assert all(
            "Bearer" not in part and "Traceback" not in part and "Gehaltsliste" not in part
            for part in shown.parts()
        )


def test_display_text_for_unknown_code_uses_the_text_of_its_class() -> None:
    received = parse_envelope(_body_for("FLOW-NEW-001", ErrorClass.CONFLICT))
    shown = display_text_for(received, with_code=True)
    expected = display_text("PK-CONFLICT-001", correlation_id=CORRELATION_ID)
    assert (shown.what, shown.consequence, shown.todo) == (
        expected.what,
        expected.consequence,
        expected.todo,
    )
    assert shown.code == "FLOW-NEW-001"
    assert shown.reference == "FLOW-NEW-001 · Kennung: c0a8-4e2f-91"


def test_display_text_for_review_alias_names_the_module_role() -> None:
    received = parse_envelope(build_envelope("DATA-REVIEW-SELF", correlation_id="x-1").to_dict())
    assert display_text_for(received).todo == (
        "Bitten Sie eine zweite Person mit der Rolle Data-Prüfer um die Prüfung."
    )
