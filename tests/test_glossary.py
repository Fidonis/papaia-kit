"""Glossary file, its schema and the pattern rules (interface spec 4.1, 4.2; PLT-27-A1)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import jsonschema
import pytest
import yaml

import papaia_kit
from papaia_kit.ui.glossary import (
    MANDATORY_MODULE_TITLE,
    GlossaryError,
    load_glossary,
    role_display,
)
from papaia_kit.ui.shell import shell_texts
from tests.conftest import REPO_ROOT

GLOSSARY = REPO_ROOT / "glossary" / "glossary.yaml"
SCHEMA = REPO_ROOT / "glossary" / "glossary.schema.json"


def _document() -> dict[str, Any]:
    data = yaml.safe_load(GLOSSARY.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _write(tmp_path: Path, data: dict[str, Any]) -> Path:
    path = tmp_path / "glossary.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def _entry(data: dict[str, Any], entry_id: str) -> dict[str, Any]:
    for entry in data["entries"]:
        if entry["id"] == entry_id:
            assert isinstance(entry, dict)
            return entry
    raise AssertionError(entry_id)


def test_glossary_file_is_valid_against_its_schema() -> None:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.Draft202012Validator(schema).validate(_document())
    glossary = load_glossary()
    assert len(glossary.entries) == 68


def test_glossary_holds_every_row_of_the_binding_table() -> None:
    glossary = load_glossary()
    assert sorted(entry.nr for entry in glossary.entries) == list(range(1, 69))
    ids = [entry.id for entry in glossary.entries]
    assert len(ids) == len(set(ids))
    for entry in glossary.entries:
        assert re.fullmatch(r"[a-z][a-z0-9_]*", entry.id)
        assert entry.scope <= {"ui", "admin", "doc"} and entry.scope
        for lang in ("de", "en"):
            part = entry.lang(lang)
            assert part.term and part.definition
    # Spot checks against the table: wording of the manager where it has one.
    by_id = glossary.by_id
    assert by_id["anbindung"].de.term == "Anbindung"
    assert by_id["anbindung"].en.plural == "Integrations"
    assert by_id["ki_landkarte"].de.term == "KI-Landkarte"
    assert by_id["ki_landkarte"].en.term == "AI Map"
    assert by_id["audit_log"].de.term == "Audit-Log"
    assert by_id["not_aus"].en.term == "Emergency stop"
    assert by_id["mein_bereich"].en.term == "My area"
    assert "Meine Aufgaben" in by_id["aufgabe"].de.forms
    restricted = {entry.nr for entry in glossary.entries if entry.restricted}
    assert restricted == {1, 4, 7, 22, 28, 35, 39, 43, 44, 53}
    assert glossary.by_id["add_on_katalog"].de.restricted_words == ("Katalog", "Kataloge")


def test_glossary_is_shipped_with_the_package() -> None:
    directory = papaia_kit.glossary_dir()
    assert (directory / "glossary.yaml").is_file()
    assert (directory / "glossary.schema.json").is_file()


def test_fixed_section_holds_address_module_names_and_roles() -> None:
    fixed = load_glossary().fixed
    assert fixed.address == "Sie"
    assert {module: (names["de"], names["en"]) for module, names in fixed.modules.items()} == {
        "chat": ("Chat", "Chat"),
        "work": ("Arbeitsplatz", "Workplace"),
        "studio": ("Studio", "Studio"),
        "data": ("Data", "Data"),
        "flow": ("Flow", "Flow"),
        "assist": ("Assistant", "Assistant"),
        "me": ("Mein Bereich", "My area"),
        "manager": ("Manager", "Manager"),
    }
    assert fixed.mandatory == (
        MANDATORY_MODULE_TITLE,
        "mein_bereich",
        "sprache",
        "erscheinungsbild",
        "hilfe",
        "abmelden",
        "uebersicht",
        "verwaltung",
        "einstellungen",
        "aufgabe",
        "audit_log",
        "not_aus",
        "anbindung",
        "benachrichtigung",
    )


@pytest.mark.parametrize(
    ("module", "level", "lang", "shown"),
    [
        ("studio", "member", "de", "Studio-Anwender"),
        ("flow", "author", "de", "Flow-Autor"),
        ("data", "reviewer", "de", "Data-Prüfer"),
        ("assist", "administrator", "de", "Assistant-Verwalter"),
        ("studio", "member", "en", "Studio Member"),
        ("flow", "author", "en", "Flow Author"),
        ("data", "reviewer", "en", "Data Reviewer"),
        ("assist", "administrator", "en", "Assistant Administrator"),
    ],
)
def test_role_display_names(module: str, level: str, lang: str, shown: str) -> None:
    assert role_display(module, level, lang) == shown


def test_role_display_rejects_unknown_values() -> None:
    with pytest.raises(ValueError, match="module"):
        role_display("nowhere", "member", "de")
    with pytest.raises(ValueError, match="level"):
        role_display("studio", "owner", "de")
    with pytest.raises(ValueError, match="language"):
        role_display("studio", "member", "fr")


def test_word_boundary_follows_python_re_on_str() -> None:
    # RE-72: the boundary (?<!\w)...(?!\w) with \w of the re module (Unicode on str).
    source = load_glossary().by_id["anbindung"].de.replaces[0].source
    assert source == r"(?<!\w)(Verfügbare\s+)?Quellen?(?!\w)"
    pattern = re.compile(source, re.IGNORECASE)
    assert pattern.search("Verfügbare Quellen")
    assert pattern.fullmatch("Verfügbare Quellen")
    assert pattern.search("Datenquellen") is None


def test_address_pattern_matches_the_informal_form_only() -> None:
    pattern = load_glossary().fixed.address_forbidden_de
    for text in ("du", "Hast du Zeit?", "Prüfe deine Eingabe.", "Dein Konto", "für dich"):
        assert pattern.search(text), text
    for text in ("Dunkel", "während", "Sie", "Dunkler Modus", "Industrie", "Direkt"):
        assert pattern.search(text) is None, text


def test_compound_mode_head_and_any() -> None:
    glossary = load_glossary()
    # any: a hit anywhere inside a compound is an error
    not_aus = glossary.by_id["not_aus"].de
    assert not_aus.compound == "any"
    assert any(r.regex.search("Notabschaltungsseite") for r in not_aus.replaces)
    # head (default): only a hit at the end of a compound is an error
    assistenz = glossary.by_id["assistenz"].de
    assert assistenz.compound == "head"
    assert any(r.regex.search("Sprachassistent") for r in assistenz.replaces)
    assert not any(r.regex.search("Assistentenliste") for r in assistenz.replaces)


def test_no_term_of_the_glossary_matches_a_replaced_pattern() -> None:
    glossary = load_glossary()
    for lang in ("de", "en"):
        forms = [form for entry in glossary.entries for form in entry.lang(lang).forms]
        for entry in glossary.entries:
            for replaced in entry.lang(lang).replaces:
                for form in forms:
                    assert not replaced.regex.search(form), (entry.id, replaced.source, form)


@pytest.mark.parametrize(
    "bad", [r"(?<!\w)\bQuelle(?!\w)", r"(?<!\w)\p{L}+(?!\w)", r"(?<!\w)\P{L}(?!\w)"]
)
def test_schema_rejects_word_boundary_and_property_escapes(tmp_path: Path, bad: str) -> None:
    data = _document()
    _entry(data, "anbindung")["de"]["replaces"].append(bad)
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.Draft202012Validator(schema).validate(data)
    with pytest.raises(GlossaryError, match=r"glossary\.yaml:\d+:"):
        load_glossary(_write(tmp_path, data))


def test_pattern_without_boundaries_is_rejected(tmp_path: Path) -> None:
    data = _document()
    _entry(data, "anbindung")["de"]["replaces"].append("Quelle")
    with pytest.raises(GlossaryError, match="boundary"):
        load_glossary(_write(tmp_path, data))


def test_broken_pattern_aborts_with_its_line(tmp_path: Path) -> None:
    data = _document()
    _entry(data, "anbindung")["de"]["replaces"].append(r"(?<!\w)(Quelle(?!\w)")
    path = _write(tmp_path, data)
    lines = path.read_text(encoding="utf-8").splitlines()
    line = next(n for n, text in enumerate(lines, 1) if "(Quelle(?!" in text)
    with pytest.raises(GlossaryError, match=rf"glossary\.yaml:{line}: "):
        load_glossary(path)


def test_unknown_field_is_rejected(tmp_path: Path) -> None:
    data = _document()
    _entry(data, "anbindung")["de"]["synonyms"] = ["Quelle"]
    with pytest.raises(GlossaryError, match="synonyms"):
        load_glossary(_write(tmp_path, data))


def test_term_matching_a_replaced_pattern_is_rejected(tmp_path: Path) -> None:
    data = _document()
    _entry(data, "app")["de"]["replaces"].append(r"(?<!\w)Apps?(?!\w)")
    with pytest.raises(GlossaryError, match="matches its own term|matches the term"):
        load_glossary(_write(tmp_path, data))


def test_duplicate_id_is_rejected(tmp_path: Path) -> None:
    data = _document()
    data["entries"][1]["id"] = data["entries"][0]["id"]
    with pytest.raises(GlossaryError, match="duplicate id"):
        load_glossary(_write(tmp_path, data))


def test_not_a_mapping_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "glossary.yaml"
    path.write_text("- just a list\n", encoding="utf-8")
    with pytest.raises(GlossaryError):
        load_glossary(path)


def test_fixed_shell_control_labels_equal_the_shell_messages() -> None:
    # The menu button reads "Menü"/"Menu"; the appearance labels name the action
    # (entry 24): the appearance the switch turns on.
    controls = load_glossary().fixed.controls
    assert set(controls) == {"menu_button", "appearance_dark", "appearance_light"}
    assert controls["menu_button"] == {"de": "Menü", "en": "Menu"}
    for lang in ("de", "en"):
        texts = shell_texts(lang)
        for key, labels in controls.items():
            assert labels[lang] == texts[key], (lang, key)
    note = load_glossary().by_id["erscheinungsbild"].note or ""
    assert "turns on" in note
