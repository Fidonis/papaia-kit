"""Word check over the texts of a module (interface spec 4.3, W1...W5; PLT-27-A2...A5)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from papaia_kit.cli import main, words_main
from papaia_kit.ui.words import SOURCES, InputError, WordFinding, check_module
from tests.conftest import GitRun

# Texts of a module that passes every stage: each mandatory place mapped and
# character-identical with the glossary, de and en with the same keys.
CLEAN_DE = {
    "nav.module": ("Studio", "nav"),
    "nav.me": ("Mein Bereich", "nav"),
    "nav.language": ("Sprache", "nav"),
    "nav.appearance": ("Erscheinungsbild", "nav"),
    "nav.help": ("Hilfe", "nav"),
    "btn.signout": ("Abmelden", "button"),
    "nav.overview": ("Übersicht", "nav"),
    "nav.admin": ("Verwaltung", "nav"),
    "nav.settings": ("Einstellungen", "nav"),
    "nav.tasks": ("Meine Aufgaben", "nav"),
    "nav.audit": ("Audit-Log", "nav"),
    "btn.stop": ("Not-Aus", "button"),
    "nav.integrations": ("Anbindungen", "nav"),
    "title.apps": ("App-Katalog", "title"),
    "text.welcome": ("Hier sehen Sie Ihre Apps.", "text"),
    "msg.saved": ("Gespeichert. Es wurden {count} Einträge geändert.", "message"),
}
CLEAN_EN = {
    "nav.module": ("Studio", "nav"),
    "nav.me": ("My area", "nav"),
    "nav.language": ("Language", "nav"),
    "nav.appearance": ("Appearance", "nav"),
    "nav.help": ("Help", "nav"),
    "btn.signout": ("Sign out", "button"),
    "nav.overview": ("Overview", "nav"),
    "nav.admin": ("Administration", "nav"),
    "nav.settings": ("Settings", "nav"),
    "nav.tasks": ("My tasks", "nav"),
    "nav.audit": ("Audit log", "nav"),
    "btn.stop": ("Emergency stop", "button"),
    "nav.integrations": ("Integrations", "nav"),
    "title.apps": ("App catalog", "title"),
    "text.welcome": ("Here you see your apps.", "text"),
    "msg.saved": ("Saved. {count} entries were changed.", "message"),
}
CLEAN_MAP: dict[str, Any] = {
    "module_title": "nav.module",
    "mein_bereich": "nav.me",
    "sprache": "nav.language",
    "erscheinungsbild": "nav.appearance",
    "hilfe": "nav.help",
    "abmelden": "btn.signout",
    "uebersicht": "nav.overview",
    "verwaltung": "nav.admin",
    "einstellungen": "nav.settings",
    "aufgabe": "nav.tasks",
    "audit_log": "nav.audit",
    "not_aus": "btn.stop",
    "anbindung": "nav.integrations",
    "benachrichtigung": "nicht vorhanden",
    "app_katalog": "title.apps",
}
SEED_DE = "Verfügbare Quellen"


def _export(texts: dict[str, tuple[str, str]]) -> list[dict[str, Any]]:
    return [{"key": key, "text": text, "kind": kind} for key, (text, kind) in texts.items()]


def _module(
    root: Path,
    *,
    de: dict[str, tuple[str, str]] | None = None,
    en: dict[str, tuple[str, str]] | None = None,
    mapping: dict[str, Any] | None = None,
    files: dict[str, str] | None = None,
    raw_de: list[dict[str, Any]] | None = None,
) -> Path:
    export = root / "i18n" / "export"
    export.mkdir(parents=True)
    de_entries = raw_de if raw_de is not None else _export(CLEAN_DE if de is None else de)
    (export / "de.json").write_text(json.dumps(de_entries, ensure_ascii=False), encoding="utf-8")
    (export / "en.json").write_text(
        json.dumps(_export(CLEAN_EN if en is None else en)), encoding="utf-8"
    )
    document = {"version": 1, "module": "studio", "map": CLEAN_MAP if mapping is None else mapping}
    (root / "i18n" / "glossary-map.yaml").write_text(
        yaml.safe_dump(document, allow_unicode=True), encoding="utf-8"
    )
    clean_files = {
        "templates/start.de.html": "<h1>Übersicht</h1>\n<p>Willkommen in Studio.</p>\n",
        "docs/help/de/start.md": "# Hilfe\n\nHier finden Sie Ihre Apps.\n",
        "mail/notification.de.txt.j2": "Aus {{ module }}\n\nSie haben eine neue Aufgabe.\n",
        "messages/codes.de.yaml": "version: 1\ncodes:\n  X-1:\n    part1: Nichts wurde geändert.\n",
    }
    for rel, text in {**clean_files, **(files or {})}.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _errors(findings: list[WordFinding]) -> list[WordFinding]:
    return [finding for finding in findings if finding.severity == "error"]


def test_clean_module_passes_every_stage(tmp_path: Path) -> None:
    findings = check_module(_module(tmp_path))
    assert _errors(findings) == []


def test_sources_are_the_five_ci_stages() -> None:
    assert SOURCES == ("ui", "templates", "docs", "mails", "messages")


SEEDED = {
    "ui": None,
    "templates": ("templates/start.de.html", f"<h1>{SEED_DE}</h1>\n"),
    "docs": ("docs/help/de/start.md", f"# Hilfe\n\nUnter {SEED_DE} steht alles.\n"),
    "mails": ("mail/notification.de.txt.j2", f"Aus {{{{ module }}}}\n\nNeu in {SEED_DE}.\n"),
    "messages": (
        "messages/codes.de.yaml",
        f"version: 1\ncodes:\n  X-1:\n    part1: Die {SEED_DE} fehlen.\n",
    ),
}


@pytest.mark.parametrize("source", SOURCES)
def test_seeded_outdated_term_is_reported_with_replacement(tmp_path: Path, source: str) -> None:
    seed = SEEDED[source]
    if seed is None:
        de = {**CLEAN_DE, "nav.sources": (SEED_DE, "nav")}
        en = {**CLEAN_EN, "nav.sources": ("Integrations", "nav")}
        root = _module(tmp_path, de=de, en=en)
        location = "i18n/export/de.json#nav.sources"
    else:
        rel, text = seed
        root = _module(tmp_path, files={rel: text})
        line = next(n for n, row in enumerate(text.splitlines(), 1) if SEED_DE in row)
        location = f"{rel}:{line}"
    errors = _errors(check_module(root))
    assert len(errors) == 1, errors
    finding = errors[0]
    assert finding.check == "W1"
    assert finding.source == source
    assert finding.location == location
    assert finding.lang == "de"
    assert finding.match == SEED_DE
    assert finding.entry == "anbindung"
    assert "Anbindungen" in finding.replacement
    assert "Anbindungen" in finding.message


def test_english_outdated_term_names_the_english_replacement(tmp_path: Path) -> None:
    en = {**CLEAN_EN, "text.welcome": ("Open the tool servers.", "text")}
    errors = _errors(check_module(_module(tmp_path, en=en)))
    assert [(e.check, e.lang, e.match, e.entry) for e in errors] == [
        ("W1", "en", "tool servers", "anbindung")
    ]
    assert "Integrations" in errors[0].replacement


def test_role_word_is_allowed_in_a_sentence_but_not_as_a_title(tmp_path: Path) -> None:
    de = {
        **CLEAN_DE,
        "text.source": ("Die Quelle dieser Zahl ist Data.", "text"),
        "title.source": ("Quelle", "title"),
    }
    en = {
        **CLEAN_EN,
        "text.source": ("Data is the source.", "text"),
        "title.source": ("x", "title"),
    }
    errors = _errors(check_module(_module(tmp_path, de=de, en=en)))
    assert [(e.check, e.location) for e in errors] == [("W1", "i18n/export/de.json#title.source")]


def test_informal_address_is_reported_with_the_formal_one(tmp_path: Path) -> None:
    de = {**CLEAN_DE, "text.welcome": ("Hier siehst du deine Apps.", "text")}
    errors = _errors(check_module(_module(tmp_path, de=de)))
    assert [(e.check, e.match, e.entry) for e in errors] == [
        ("W1", "du", "address"),
        ("W1", "deine", "address"),
    ]
    assert errors[0].replacement == ("Sie",)


def test_mandatory_place_must_match_the_glossary(tmp_path: Path) -> None:
    de = {**CLEAN_DE, "btn.stop": ("Not-Stopp", "button")}
    errors = _errors(check_module(_module(tmp_path, de=de)))
    assert [(e.check, e.location, e.entry) for e in errors] == [
        ("W2", "i18n/export/de.json#btn.stop", "not_aus")
    ]
    assert "Not-Aus" in errors[0].replacement


def test_module_title_must_match_the_display_name(tmp_path: Path) -> None:
    en = {**CLEAN_EN, "nav.module": ("Studio Builder", "nav")}
    errors = _errors(check_module(_module(tmp_path, en=en)))
    assert [(e.check, e.lang, e.entry, e.replacement) for e in errors] == [
        ("W2", "en", "module_title", ("Studio",))
    ]


def test_mandatory_place_without_mapping_fails(tmp_path: Path) -> None:
    mapping = {k: v for k, v in CLEAN_MAP.items() if k != "audit_log"}
    errors = _errors(check_module(_module(tmp_path, mapping=mapping)))
    assert [(e.check, e.entry) for e in errors] == [("W2", "audit_log")]


def test_mapped_key_missing_from_the_catalog_fails(tmp_path: Path) -> None:
    mapping = {**CLEAN_MAP, "benachrichtigung": "nav.notifications"}
    errors = _errors(check_module(_module(tmp_path, mapping=mapping)))
    assert {(e.check, e.entry, e.lang) for e in errors} == {
        ("W2", "benachrichtigung", "de"),
        ("W2", "benachrichtigung", "en"),
    }


def test_long_navigation_text_is_a_warning_only(tmp_path: Path) -> None:
    de = {**CLEAN_DE, "nav.long": ("Sehr lange Navigationszeile", "nav")}
    en = {**CLEAN_EN, "nav.long": ("Short", "nav")}
    findings = check_module(_module(tmp_path, de=de, en=en))
    assert _errors(findings) == []
    warnings = [f for f in findings if f.severity == "warning"]
    assert [(w.check, w.location) for w in warnings] == [("W2", "i18n/export/de.json#nav.long")]


def test_restricted_word_only_in_keys_mapped_to_its_entry(tmp_path: Path) -> None:
    de = {**CLEAN_DE, "nav.catalog": ("Katalog", "nav")}
    en = {**CLEAN_EN, "nav.catalog": ("Add-on catalog", "nav")}
    errors = _errors(check_module(_module(tmp_path, de=de, en=en)))
    assert [(e.check, e.lang, e.location, e.entry) for e in errors] == [
        ("W3", "de", "i18n/export/de.json#nav.catalog", "add_on_katalog"),
        ("W3", "en", "i18n/export/en.json#nav.catalog", "add_on_katalog"),
    ]
    mapping = {**CLEAN_MAP, "add_on_katalog": "nav.catalog"}
    assert _errors(check_module(_module(tmp_path / "mapped", de=de, en=en, mapping=mapping))) == []


def test_restricted_word_in_running_text_is_not_checked(tmp_path: Path) -> None:
    de = {**CLEAN_DE, "text.catalog": ("Der Katalog zeigt alle Add-ons.", "text")}
    en = {**CLEAN_EN, "text.catalog": ("The catalog shows every add-on.", "text")}
    assert _errors(check_module(_module(tmp_path, de=de, en=en))) == []


def test_key_mapped_to_two_entries_fails(tmp_path: Path) -> None:
    mapping = {**CLEAN_MAP, "app": "title.apps"}
    errors = _errors(check_module(_module(tmp_path, mapping=mapping)))
    assert [(e.check, e.location) for e in errors] == [("W3", "i18n/glossary-map.yaml#title.apps")]


def test_completeness_of_both_catalogs(tmp_path: Path) -> None:
    de = {**CLEAN_DE, "text.only_de": ("Nur deutsch.", "text"), "text.empty": (" ", "text")}
    en = {**CLEAN_EN, "text.empty": ("Empty", "text")}
    raw = [*_export(de), {"key": "text.fuzzy", "text": "Unsicher.", "kind": "text", "fuzzy": True}]
    en["text.fuzzy"] = ("Unsure.", "text")
    errors = _errors(check_module(_module(tmp_path, raw_de=raw, en=en)))
    assert sorted((e.check, e.location) for e in errors) == [
        ("W4", "i18n/export/de.json#text.empty"),
        ("W4", "i18n/export/de.json#text.fuzzy"),
        ("W4", "i18n/export/en.json#text.only_de"),
    ]


def test_forbidden_pattern_in_a_message(tmp_path: Path) -> None:
    de = {**CLEAN_DE, "msg.failed": ("Fehler: undefined", "message")}
    en = {**CLEAN_EN, "msg.failed": ("Could not save.", "message")}
    errors = _errors(check_module(_module(tmp_path, de=de, en=en)))
    assert [(e.check, e.location) for e in errors] == [("W5", "i18n/export/de.json#msg.failed")]


def test_template_kind_follows_the_element(tmp_path: Path) -> None:
    files = {
        "templates/page.de.html": (
            "{% block body %}\n<h2>Quelle</h2>\n<p>Die Quelle ist {{ name }}.</p>\n"
            '<button title="Werkzeugserver">x</button>\n<script>var Quelle = 1;</script>\n'
            "{% endblock %}\n"
        )
    }
    errors = _errors(check_module(_module(tmp_path, files=files)))
    assert [(e.location, e.match) for e in errors] == [
        ("templates/page.de.html:2", "Quelle"),
        ("templates/page.de.html:4", "Werkzeugserver"),
    ]


def test_template_of_unknown_language_uses_both_lists(tmp_path: Path) -> None:
    files = {
        "templates/page.html": "<p>Assistant</p>\n<p>Tool servers</p>\n<p>Konnektoren</p>\n",
        "ui/view.tsx": "export const V = () => <button>Werkzeugserver</button>;\n",
    }
    errors = _errors(check_module(_module(tmp_path, files=files)))
    assert [(e.location, e.lang, e.match) for e in errors] == [
        ("templates/page.html:2", "en", "Tool servers"),
        ("templates/page.html:3", "de", "Konnektoren"),
        ("ui/view.tsx:1", "de", "Werkzeugserver"),
    ]


def test_markdown_code_is_not_text(tmp_path: Path) -> None:
    files = {
        "docs/help/de/admin.md": (
            "# Hilfe\n\n```\nquelle = 1\n```\n\nSetzen Sie `quellen` in der Datei.\n"
        )
    }
    assert _errors(check_module(_module(tmp_path, files=files))) == []


def test_only_selected_sources_are_checked(tmp_path: Path) -> None:
    root = _module(tmp_path, files={"templates/start.de.html": f"<h1>{SEED_DE}</h1>\n"})
    assert _errors(check_module(root, sources=("docs",))) == []
    assert len(_errors(check_module(root, sources=("templates",)))) == 1


@pytest.mark.parametrize(
    "raw",
    [
        [{"key": "a", "text": "x", "kind": "nav", "extra": 1}],
        [{"key": "a", "text": "x", "kind": "headline"}],
        [{"key": "a", "text": 3, "kind": "nav"}],
        [{"key": "a b", "text": "x", "kind": "nav"}],
        [{"key": "a", "text": "x", "kind": "nav"}, {"key": "a", "text": "y", "kind": "nav"}],
        {"key": "a"},
    ],
)
def test_malformed_catalog_export_is_an_input_error(tmp_path: Path, raw: Any) -> None:
    root = _module(tmp_path)
    (root / "i18n" / "export" / "de.json").write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(InputError, match="de.json"):
        check_module(root)


@pytest.mark.parametrize(
    "document",
    [
        {"version": 1, "module": "studio", "map": {"no_such_id": "nav.me"}},
        {"version": 1, "module": "elsewhere", "map": {}},
        {"version": 1, "module": "studio", "map": {}, "extra": True},
        {"version": 2, "module": "studio", "map": {}},
        {"version": 1, "module": "studio", "map": {"sprache": []}},
    ],
)
def test_malformed_map_is_an_input_error(tmp_path: Path, document: dict[str, Any]) -> None:
    root = _module(tmp_path)
    (root / "i18n" / "glossary-map.yaml").write_text(yaml.safe_dump(document), encoding="utf-8")
    with pytest.raises(InputError, match="glossary-map.yaml"):
        check_module(root)


def test_cli_exit_codes_and_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    clean = _module(tmp_path / "clean")
    assert main(["words", "check", "--root", str(clean)]) == 0
    assert "words check: no findings" in capsys.readouterr().out

    seeded = _module(tmp_path / "seeded", files={"templates/start.de.html": f"<h1>{SEED_DE}</h1>"})
    report = tmp_path / "report.json"
    assert main(["words", "check", "--root", str(seeded), "--report", str(report)]) == 1
    err = capsys.readouterr().err
    assert "W1 templates templates/start.de.html:1" in err
    assert '"Anbindungen"' in err
    rows = json.loads(report.read_text(encoding="utf-8"))
    assert rows[0]["check"] == "W1" and rows[0]["entry"] == "anbindung"

    assert main(["words", "check", "--root", str(seeded), "--source", "docs"]) == 0
    capsys.readouterr()

    (clean / "i18n" / "export" / "de.json").write_text("{", encoding="utf-8")
    assert main(["words", "check", "--root", str(clean)]) == 2
    assert "de.json" in capsys.readouterr().err


def test_cli_validates_the_glossary(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["words", "glossary"]) == 0
    assert "68 entries" in capsys.readouterr().out
    broken = tmp_path / "glossary.yaml"
    broken.write_text("version: 1\nentries: []\n", encoding="utf-8")
    assert main(["words", "glossary", "--file", str(broken)]) == 2
    assert "glossary.yaml" in capsys.readouterr().err


def test_in_a_git_work_tree_only_versionable_files_are_read(
    git_repo: tuple[Path, GitRun],
) -> None:
    root, run = git_repo
    files = {
        ".gitignore": "build/\n",
        "build/page.de.html": f"<h1>{SEED_DE}</h1>\n",
        "templates/new.de.html": f"<h1>{SEED_DE}</h1>\n",
    }
    _module(root, files=files)
    run("add", ".gitignore")
    errors = _errors(check_module(root, sources=("templates",)))
    assert [e.location for e in errors] == ["templates/new.de.html:1"]


def test_pk_words_entry_point_is_the_words_group(capsys: pytest.CaptureFixture[str]) -> None:
    assert words_main(["glossary"]) == 0
    assert "words glossary: valid" in capsys.readouterr().out
