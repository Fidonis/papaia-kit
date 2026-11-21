"""Fixed texts of states and patterns (``contract/messages/``) and their pattern check."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from papaia_kit.cli import main
from papaia_kit.ui import messages

STATES_DE = {
    "not_installed.text": "{module} ist in dieser Installation nicht eingerichtet.",
    "stopped.text": "{module} ist gerade nicht erreichbar.",
    "no_access.title": "Kein Zugang",
    "no_access.text": "Sie haben keinen Zugang zu {module}.",
    "no_access.todo": "Zugang erhalten Sie über {contact}.",
    "no_access.todo_without_contact": "Ansprechstelle nicht hinterlegt.",
    "not_found.title": "Nicht gefunden oder nicht erlaubt",
    "not_found.text": "Diese Seite gibt es nicht, oder Sie dürfen sie nicht sehen.",
    "not_found.todo": "Prüfen Sie den Verweis oder fragen Sie die Person, die ihn geschickt hat.",
    "session_expired.text": (
        "Ihre Sitzung war abgelaufen. Ihre Eingaben sind erhalten. "
        "Prüfen Sie sie und senden Sie erneut."
    ),
}

PATTERNS_DE = {
    "saved": "Gespeichert.",
    "loading_slow": "Das dauert länger als üblich.",
    "loading_failed": "Die Daten konnten nicht geladen werden.",
    "retry": "Erneut versuchen",
    "undo": "Rückgängig",
    "cancel": "Abbrechen",
    "discard_title": "Änderungen verwerfen?",
    "required": "(Pflicht)",
    "table_range": "{from}–{to} von {total}",
    "receipt": "Ausgeführt am {time}. Kennung: {id}",
}

PATTERNS_EN = {"saved": "Saved."}


@pytest.mark.parametrize(("key", "text"), sorted(STATES_DE.items()))
def test_state_texts_follow_the_specification(key: str, text: str) -> None:
    assert messages.load_texts("states", "de")[key] == text


@pytest.mark.parametrize(("key", "text"), sorted({**PATTERNS_DE}.items()))
def test_pattern_texts_follow_the_specification(key: str, text: str) -> None:
    assert messages.load_texts("patterns", "de")[key] == text


def test_english_pattern_texts() -> None:
    for key, text in PATTERNS_EN.items():
        assert messages.load_texts("patterns", "en")[key] == text


@pytest.mark.parametrize("name", messages.TEXT_FILES)
def test_both_languages_carry_the_same_keys_and_placeholders(name: str) -> None:
    de = messages.load_texts(name, "de")
    en = messages.load_texts(name, "en")
    assert set(de) == set(en)
    for key in de:
        assert messages.placeholders(de[key]) == messages.placeholders(en[key]), key


def test_text_fills_placeholders() -> None:
    assert messages.text("states", "de", "stopped.text", module="Data") == (
        "Data ist gerade nicht erreichbar."
    )
    assert messages.text("patterns", "en", "table_range", **{"from": "1", "to": "50"}, total="120")
    assert messages.text(
        "patterns", "de", "table_range", **{"from": "1", "to": "50"}, total="120"
    ) == ("1–50 von 120")


def test_no_access_without_contact_uses_the_fixed_sentence() -> None:
    assert messages.no_access_texts("de", module="Flow", contact=None) == (
        "Kein Zugang",
        "Sie haben keinen Zugang zu Flow.",
        "Ansprechstelle nicht hinterlegt.",
    )
    assert messages.no_access_texts("en", module="Flow", contact="IT-Service")[2] == (
        "You can get access through IT-Service."
    )


@pytest.mark.parametrize(
    ("key", "values"),
    [
        ("stopped.text", {}),  # missing placeholder
        ("stopped.text", {"module": "Data", "extra": "x"}),  # unknown placeholder
        ("stopped.text", {"module": "Da\u202eta"}),  # hidden character
        ("stopped.text", {"module": "Data\nFlow"}),
        ("stopped.text", {"module": "x" * 201}),
        ("stopped.text", {"module": 5}),
        ("missing.key", {}),
    ],
)
def test_text_rejects_bad_input(key: str, values: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="message"):
        messages.text("states", "de", key, **values)  # type: ignore[arg-type]


@pytest.mark.parametrize(("name", "lang"), [("states", "fr"), ("../codes", "de"), ("nope", "de")])
def test_unknown_file_or_language_is_rejected(name: str, lang: str) -> None:
    with pytest.raises(ValueError, match="message"):
        messages.load_texts(name, lang)


def test_undo_window_is_fifteen_seconds() -> None:
    """RE-73: one value in all modules, equal to the validity of ``undo_token``."""
    assert messages.UNDO_WINDOW_S == 15
    assert messages.timing()["undo_window_s"] == 15


# --- forbidden patterns over message files ------------------------------------


def test_kit_message_files_are_free_of_forbidden_patterns() -> None:
    assert messages.check_message_dir() == []


SEEDED = {
    "status_code": "Fehler 503 beim Laden.",
    "stack_trace": "Traceback (most recent call last)",
    "identifier": "Feld user_name fehlt.",
    "technical_word": "Der Wert ist null.",
    "module_code": "Code DATA-42 ist aufgetreten.",
    "path": "Siehe https://example.test/hilfe",
}


def _seed(root: Path, text: str) -> Path:
    folder = root / "messages"
    folder.mkdir(parents=True)
    for lang in ("de", "en"):
        (folder / f"states.{lang}.yaml").write_text(
            f"version: 1\nlang: {lang}\ntexts:\n  ok: Alles gut.\n  bad: {json.dumps(text)}\n",
            encoding="utf-8",
        )
    return folder


@pytest.mark.parametrize(("pattern", "text"), sorted(SEEDED.items()))
def test_seeded_bad_message_is_flagged(tmp_path: Path, pattern: str, text: str) -> None:
    findings = messages.check_message_dir(_seed(tmp_path, text))
    assert {f.pattern for f in findings} >= {pattern}
    assert {f.location for f in findings} == {"states.de.yaml:5", "states.en.yaml:5"}


def test_hidden_character_in_a_message_is_flagged(tmp_path: Path) -> None:
    findings = messages.check_message_dir(_seed(tmp_path, "Gut\u200b."))
    assert {f.pattern for f in findings} == {"hidden_character"}


def test_languages_with_different_keys_are_flagged(tmp_path: Path) -> None:
    folder = _seed(tmp_path, "Gut.")
    (folder / "states.en.yaml").write_text(
        "version: 1\nlang: en\ntexts:\n  ok: Fine.\n", encoding="utf-8"
    )
    findings = messages.check_message_dir(folder)
    assert [f.pattern for f in findings] == ["language_mismatch"]


def test_malformed_message_file_is_an_input_error(tmp_path: Path) -> None:
    folder = _seed(tmp_path, "Gut.")
    (folder / "states.de.yaml").write_text("version: 1\nlang: de\ntexts: [1\n", encoding="utf-8")
    with pytest.raises(messages.MessageError):
        messages.check_message_dir(folder)


def test_cli_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["messages", "check"]) == 0
    bad = _seed(tmp_path / "bad", "Fehler 503.")
    assert main(["messages", "check", "--dir", str(bad)]) == 1
    assert "status_code" in capsys.readouterr().out
    assert main(["messages", "check", "--dir", str(tmp_path / "missing")]) == 2
