"""Display name of the assistant module is "Assistant" in German and English (E-14, Ä-51).

Covers PLT-25-A1 (switcher entry in the catalog example and the shared vectors)
and PLT-27-A1...A3 (glossary entry 45, the replaced German name and the
definitions that name the module). Technical identifiers stay unchanged.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from papaia_kit.catalog import parse_services, visible_modules
from papaia_kit.ui.glossary import load_glossary, role_display
from papaia_kit.ui.words import Hit, find_replaced
from tests.conftest import REPO_ROOT
from tests.schema_helpers import EXAMPLES, load_json

DISPLAY = {"de": "Assistant", "en": "Assistant"}
EXAMPLE = EXAMPLES / "platform-services.example.json"
VECTORS = REPO_ROOT / "contract" / "vectors"


def _catalogs() -> list[tuple[str, dict[str, Any]]]:
    """Every catalog document of the example and the shared vectors, with a label.

    Reader steps that are invalid on purpose (unknown field, wrong hash, ...)
    still carry the entry and must show the new title, but only the valid ones
    are read.
    """
    found: list[tuple[str, dict[str, Any]]] = [("example", load_json(EXAMPLE))]
    reader = load_json(VECTORS / "catalog_reader.json")
    for step in reader["steps"]:
        file = step["file"]
        if file is not None and "json" in file and isinstance(file["json"], dict):
            valid = "valid" if step["expect"]["valid"] else "invalid"
            found.append((f"catalog_reader ({valid}): {step['name']}", file["json"]))
    found.append(("visible_modules", load_json(VECTORS / "visible_modules.json")["catalog"]))
    return found


def _assistant(document: dict[str, Any]) -> dict[str, Any] | None:
    return next((entry for entry in document["services"] if entry["id"] == "assistant"), None)


# Only the catalogs that carry the assistant module; the others have nothing to check.
CATALOGS = [(label, doc) for label, doc in _catalogs() if _assistant(doc) is not None]
IDS = [label for label, _ in CATALOGS]


def test_every_kind_of_catalog_fixture_carries_the_assistant_entry() -> None:
    assert "example" in IDS
    assert "visible_modules" in IDS
    assert sum(label.startswith("catalog_reader") for label in IDS) >= 1


@pytest.mark.parametrize(("label", "document"), CATALOGS, ids=IDS)
def test_switcher_entry_is_assistant_in_both_languages(
    label: str, document: dict[str, Any]
) -> None:
    entry = _assistant(document)
    assert entry is not None
    assert entry["title"] == DISPLAY, label
    assert [ui["title"] for ui in entry["ui"]] == [DISPLAY], label
    # Technical identifiers are not display names and stay unchanged.
    assert entry["ui"][0]["id"] == "assistant", label
    assert entry["provider"].startswith("papaia-assist"), label
    assert all(role.startswith("assist-") for role in entry["ui"][0]["visible_for_roles"]), label


READABLE = [(label, doc) for label, doc in CATALOGS if "(invalid)" not in label]


@pytest.mark.parametrize(("label", "document"), READABLE, ids=[label for label, _ in READABLE])
def test_catalog_fixtures_read_with_valid_entry_hashes(
    label: str, document: dict[str, Any]
) -> None:
    # parse_services rejects an entry whose content_hash does not match it.
    catalog = parse_services(json.dumps(document, ensure_ascii=False).encode("utf-8"))
    entry = catalog.entry("assistant")
    assert entry is not None, label
    assert dict(entry.data["title"]) == DISPLAY, label
    surface = catalog.surface("assistant")
    assert surface is not None
    assert dict(surface.title) == DISPLAY


def test_reader_shows_the_assistant_switcher_entry_with_the_new_title() -> None:
    document = load_json(VECTORS / "visible_modules.json")["catalog"]
    catalog = parse_services(json.dumps(document, ensure_ascii=False).encode("utf-8"))
    shown = {s.id: dict(s.title) for s in visible_modules(catalog, ["assist-member"])}
    assert shown["assistant"] == DISPLAY


def test_no_contract_file_ships_the_replaced_german_name() -> None:
    hits = [
        str(path.relative_to(REPO_ROOT))
        for path in sorted((REPO_ROOT / "contract").rglob("*"))
        if path.is_file()
        and path.suffix in {".json", ".md", ".yaml"}
        and "Assistenz" in path.read_text(encoding="utf-8")
    ]
    assert hits == []


def test_glossary_entry_45_names_the_module_assistant() -> None:
    glossary = load_glossary()
    entry = glossary.by_id["assistenz"]
    assert entry.nr == 45
    assert (entry.de.term, entry.de.plural) == ("Assistant", "Assistants")
    assert (entry.en.term, entry.en.plural) == ("Assistant", "Assistants")
    sources = [replaced.source for replaced in entry.de.replaces]
    assert r"(?<!\w)Assistenz(en)?(?!\w)" in sources
    assert glossary.fixed.modules["assist"] == DISPLAY


@pytest.mark.parametrize("nr", [1, 44, 45, 46, 48])
def test_definitions_name_the_module_assistant(nr: int) -> None:
    entry = next(e for e in load_glossary().entries if e.nr == nr)
    for lang in ("de", "en"):
        text = " ".join(filter(None, (entry.lang(lang).definition, entry.note)))
        assert "Assistenz" not in text, (nr, lang)
    assert "Assistant" in entry.de.definition + (entry.note or ""), nr


def test_role_display_uses_the_new_module_name() -> None:
    assert role_display("assist", "administrator", "de") == "Assistant-Verwalter"
    assert role_display("assist", "administrator", "en") == "Assistant Administrator"


def _hits(text: str, lang: str) -> list[Hit]:
    return find_replaced(text, "text", [lang], address=lang == "de")


@pytest.mark.parametrize(
    "text",
    [
        "Öffnen Sie die Assistenz.",
        "Die Assistenz antwortet nicht.",
        "Gespräch mit der Assistenz",
        "Alle Assistenzen",
    ],
)
def test_word_check_reports_the_replaced_german_name(text: str) -> None:
    hits = _hits(text, "de")
    assert [h.entry for h in hits] == ["assistenz"], hits
    assert "Assistant" in hits[0].replacement


@pytest.mark.parametrize(
    "text",
    [
        "Öffnen Sie Assistant.",
        "Assistant antwortet nicht.",
        "Gespräch mit Assistant",
        "Zurück zu Assistant",
        "Ihr persönlicher Assistant mit Gedächtnis, Erinnerungen und Zugriff in Ihrem Namen.",
        "Assistant-Verwalter",
        "Alle Assistants",
    ],
)
def test_word_check_accepts_the_new_german_name(text: str) -> None:
    assert _hits(text, "de") == []


def test_word_check_accepts_the_english_name() -> None:
    assert _hits("Assistant does not answer.", "en") == []


def test_word_check_still_reports_the_other_replaced_german_names() -> None:
    for text, match in (
        ("Der Assistent antwortet.", "Assistent"),
        ("Öffnen Sie Assist.", "Assist"),
    ):
        hits = _hits(text, "de")
        assert [(h.entry, h.match) for h in hits] == [("assistenz", match)], text
