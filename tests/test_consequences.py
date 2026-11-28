"""Closed list of consequence sentences and the self-review code (pattern 8, RE-70).

Part 1 of a message is one sentence on what happened plus, where the person
entered or triggered something, one sentence from the closed consequence list,
referred to by its id. Part 2 is exactly one action. Free consequence text is
rejected. The list grows only with a kit minor version; the register records
the minor in which each id was added.
"""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest

import papaia_kit
from papaia_kit.errors import (
    CatalogError,
    CodeText,
    check_code_text,
    check_consequence_register,
    display_text,
    load_catalog,
)

LANGUAGES = ("de", "en")
CORRELATION_ID = "c0a8-4e2f-91"
REGISTER_PATH = papaia_kit.contract_dir() / "messages" / "consequences.register.json"

# The list as the interface spec names it (oberflaeche 3.5, pattern 8).
SPECIFIED_IDS = (
    "kept",
    "not_saved",
    "not_changed",
    "not_sent",
    "not_executed",
    "change_kept",
    "no_values",
    "run_waits",
    "draft_not_submittable",
    "not_submitted",
    "submit_blocked",
    "run_paused_after_retries",
    "step_failed_nothing_written",
    "run_ended_nothing_written",
    "run_paused_no_other_identity",
    "run_paused",
    "run_waits_before_step",
    "run_waits_before_step_unnamed",
    "no_new_runs",
    "run_waits_no_retry",
    "nothing_starts_kept",
    "last_change_not_saved",
    "read_only",
    "nothing_started_kept",
    "block_locked",
)

VALID_ENTRY = {
    "what": "Die Auswertung konnte nicht an Studio übergeben werden.",
    "consequence": "kept",
    "todo": "Versuchen Sie es in einigen Minuten erneut.",
}


def _register() -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(REGISTER_PATH.read_text(encoding="utf-8"))
    return loaded


# --- the closed list --------------------------------------------------------------


@pytest.mark.parametrize("lang", LANGUAGES)
def test_closed_list_holds_exactly_the_specified_ids(lang: str) -> None:
    assert tuple(load_catalog().consequences[lang]) == SPECIFIED_IDS


def test_lists_have_the_same_ids_in_both_languages() -> None:
    catalog = load_catalog()
    assert list(catalog.consequences["de"]) == list(catalog.consequences["en"])


@pytest.mark.parametrize("lang", LANGUAGES)
def test_every_consequence_is_one_sentence(lang: str) -> None:
    for key, sentence in load_catalog().consequences[lang].items():
        # A sentence from the list is itself a valid part 1 sentence.
        filled = sentence.replace("{n}", "3").replace("{step}", "Freigabe")
        entry = {"what": filled, "todo": VALID_ENTRY["todo"]}
        check_code_text(entry, lang=lang)
        assert sentence.rstrip("“”").endswith((".", "!", "?")), (lang, key)


def test_spec_wording_of_selected_sentences() -> None:
    catalog = load_catalog()
    assert catalog.consequences["de"]["not_changed"] == "Es wurde nichts geändert."
    assert catalog.consequences["en"]["not_changed"] == "Nothing was changed."
    assert catalog.consequences["de"]["run_waits_before_step"] == (
        "Der Lauf wartet vor dem Schritt „{step}“."
    )
    assert catalog.consequences["en"]["run_paused_after_retries"] == (
        "The run was paused after {n} attempts."
    )


# --- message schema: part 1 = one sentence + consequence id, part 2 = one action --


@pytest.mark.parametrize("lang", LANGUAGES)
def test_valid_entry_passes(lang: str) -> None:
    assert check_code_text(VALID_ENTRY, lang=lang) == CodeText(
        what=VALID_ENTRY["what"], todo=VALID_ENTRY["todo"], consequence="kept"
    )
    without = {"what": VALID_ENTRY["what"], "todo": VALID_ENTRY["todo"]}
    assert check_code_text(without, lang=lang).consequence is None


def test_message_with_an_unknown_consequence_id_fails_validation() -> None:
    entry = {**VALID_ENTRY, "consequence": "nothing_happened"}
    with pytest.raises(CatalogError, match="unknown consequence 'nothing_happened'"):
        check_code_text(entry)


@pytest.mark.parametrize(
    "free_text",
    ["Es wurde nichts geändert.", "Ihre Eingaben sind erhalten.", "Nothing was changed."],
)
def test_free_consequence_text_is_rejected(free_text: str) -> None:
    with pytest.raises(CatalogError, match="unknown consequence"):
        check_code_text({**VALID_ENTRY, "consequence": free_text})


@pytest.mark.parametrize("value", [None, 3, ["kept"], {"id": "kept"}, ""])
def test_consequence_must_be_an_id_string(value: object) -> None:
    with pytest.raises(CatalogError, match="consequence"):
        check_code_text({**VALID_ENTRY, "consequence": value})


def test_consequence_sentence_appended_to_part_1_is_rejected() -> None:
    # The consequence may only come from the list by id, not as a second sentence in part 1.
    entry = {**VALID_ENTRY, "what": f"{VALID_ENTRY['what']} Ihre Eingaben sind erhalten."}
    with pytest.raises(CatalogError, match="part 1 must be exactly one sentence"):
        check_code_text(entry)


@pytest.mark.parametrize(
    "todo",
    [
        "Laden Sie die Seite neu. Fragen Sie dann {contact}.",
        "Laden Sie die Seite neu! Versuchen Sie es erneut.",
        "Laden Sie die Seite neu",
    ],
)
def test_part_2_must_be_exactly_one_action(todo: str) -> None:
    with pytest.raises(CatalogError, match="part 2 must be exactly one sentence"):
        check_code_text({**VALID_ENTRY, "todo": todo})


@pytest.mark.parametrize(
    ("entry", "match"),
    [
        ({"what": VALID_ENTRY["what"]}, "missing"),
        ({"todo": VALID_ENTRY["todo"]}, "missing"),
        ({**VALID_ENTRY, "consequence_text": "Es wurde nichts geändert."}, "unknown"),
        ({**VALID_ENTRY, "hint": "Mehr dazu im Handbuch."}, "unknown"),
        ("Die Auswertung fehlt.", "expected a mapping"),
        ({**VALID_ENTRY, "what": ""}, "non-empty text"),
        ({**VALID_ENTRY, "what": "Schritt {step} fehlt."}, "placeholders"),
        ({**VALID_ENTRY, "todo": "Fragen Sie\u202e {contact}."}, "control or format"),
    ],
)
def test_entry_shape_is_strict(entry: object, match: str) -> None:
    with pytest.raises(CatalogError, match=match):
        check_code_text(entry)


def test_unsupported_language_is_rejected() -> None:
    with pytest.raises(ValueError, match="unsupported language"):
        check_code_text(VALID_ENTRY, lang="fr")


@pytest.mark.parametrize("lang", LANGUAGES)
def test_every_shipped_code_passes_the_message_schema(lang: str) -> None:
    catalog = load_catalog()
    for code, entry in catalog.texts[lang].items():
        raw = {"what": entry.what, "todo": entry.todo}
        if entry.consequence is not None:
            raw["consequence"] = entry.consequence
        assert check_code_text(raw, lang=lang) == entry, code


# --- self-review code and its aliases ---------------------------------------------


def _review_aliases() -> list[str]:
    return sorted(a for a, t in load_catalog().aliases.items() if t == "PK-REVIEW-SELF")


def test_review_self_aliases_cover_the_modules_with_review() -> None:
    assert set(_review_aliases()) >= {"STUDIO-REVIEW-001", "FLOW-REVIEW-SELF", "DATA-REVIEW-SELF"}


def test_kit_code_has_the_specified_text() -> None:
    de = display_text("PK-REVIEW-SELF", correlation_id=CORRELATION_ID, params={"role": "X-Prüfer"})
    assert de.part1 == "Sie können Ihre eigene Version nicht prüfen. Es wurde nichts geändert."
    assert de.todo == "Bitten Sie eine zweite Person mit der Rolle X-Prüfer um die Prüfung."
    en = display_text("PK-REVIEW-SELF", correlation_id=CORRELATION_ID, lang="en")
    assert en.part1 == "You cannot review your own version. Nothing was changed."


@pytest.mark.parametrize("lang", LANGUAGES)
@pytest.mark.parametrize("role", ["Studio-Prüfer", "Flow Reviewer", "Data-Prüfer"])
def test_every_alias_renders_character_identical_to_the_kit_code(lang: str, role: str) -> None:
    kit = display_text(
        "PK-REVIEW-SELF", correlation_id=CORRELATION_ID, lang=lang, params={"role": role}
    )
    for alias in _review_aliases():
        shown = display_text(alias, correlation_id=CORRELATION_ID, lang=lang, params={"role": role})
        assert shown.parts() == kit.parts(), alias
        assert shown.code == alias


@pytest.mark.parametrize(
    ("alias", "de_role", "en_role"),
    [
        ("STUDIO-REVIEW-001", "Studio-Prüfer", "Studio Reviewer"),
        ("FLOW-REVIEW-SELF", "Flow-Prüfer", "Flow Reviewer"),
        ("DATA-REVIEW-SELF", "Data-Prüfer", "Data Reviewer"),
    ],
)
def test_alias_without_role_names_its_module_reviewer(
    alias: str, de_role: str, en_role: str
) -> None:
    de = display_text(alias, correlation_id=CORRELATION_ID)
    assert de.parts() == (
        "Sie können Ihre eigene Version nicht prüfen. Es wurde nichts geändert.",
        f"Bitten Sie eine zweite Person mit der Rolle {de_role} um die Prüfung.",
        f"Kennung: {CORRELATION_ID}",
    )
    en = display_text(alias, correlation_id=CORRELATION_ID, lang="en")
    assert en.todo == f"Ask a second person with the role {en_role} to review it."


def test_every_alias_module_has_a_reviewer_role() -> None:
    catalog = load_catalog()
    for alias in _review_aliases():
        module = alias.split("-", 1)[0]
        for lang in LANGUAGES:
            assert module in catalog.review_roles[lang], (lang, alias)


# --- growth only with a kit minor version ------------------------------------------


def test_register_names_every_id_once_under_a_kit_minor() -> None:
    register = _register()
    assert register["version"] == 1
    listed = [i for ids in register["minors"].values() for i in ids]
    assert sorted(listed) == sorted(SPECIFIED_IDS)
    assert len(listed) == len(set(listed))
    assert register["minors"]["0.1"] == list(SPECIFIED_IDS)


def test_shipped_register_passes_the_check() -> None:
    minors = check_consequence_register(_register(), SPECIFIED_IDS, papaia_kit.__version__)
    assert minors == {"0.1": SPECIFIED_IDS}


def _mutated(change: dict[str, Any]) -> dict[str, Any]:
    data = copy.deepcopy(_register())
    data.update(change)
    return data


@pytest.mark.parametrize(
    ("data", "ids", "version", "match"),
    [
        # An id in the language files that the register does not name.
        (_register(), (*SPECIFIED_IDS, "nothing_shown"), "0.1.0", "not in the register"),
        # An id in the register that the language files lack.
        (
            _mutated({"minors": {"0.1": [*SPECIFIED_IDS, "nothing_shown"]}}),
            SPECIFIED_IDS,
            "0.1.0",
            "not in the language files",
        ),
        # Added under a kit minor that is not released with this version.
        (
            _mutated({"minors": {"0.1": list(SPECIFIED_IDS), "0.2": ["nothing_shown"]}}),
            (*SPECIFIED_IDS, "nothing_shown"),
            "0.1.0",
            "later than the kit version",
        ),
        (
            _mutated({"minors": {"0.1": [*SPECIFIED_IDS], "0.2": ["kept"]}}),
            SPECIFIED_IDS,
            "0.3.0",
            "more than once",
        ),
        (_mutated({"minors": {"v0.1": list(SPECIFIED_IDS)}}), SPECIFIED_IDS, "0.1.0", "minor"),
        (_mutated({"minors": {"0.1": ["Kept!"]}}), ("Kept!",), "0.1.0", "malformed id"),
        (_mutated({"minors": []}), SPECIFIED_IDS, "0.1.0", "minors"),
        (_mutated({"version": 2}), SPECIFIED_IDS, "0.1.0", "version"),
        (_mutated({"extra": True}), SPECIFIED_IDS, "0.1.0", "unknown"),
    ],
)
def test_register_check_rejects(
    data: object, ids: tuple[str, ...], version: str, match: str
) -> None:
    with pytest.raises(CatalogError, match=match):
        check_consequence_register(data, ids, version)


def test_new_id_under_the_current_minor_is_accepted() -> None:
    data = _mutated({"minors": {"0.1": list(SPECIFIED_IDS), "0.3": ["nothing_shown"]}})
    minors = check_consequence_register(data, (*SPECIFIED_IDS, "nothing_shown"), "0.3.0")
    assert minors["0.3"] == ("nothing_shown",)
