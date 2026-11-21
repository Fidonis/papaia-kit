"""Runtime hooks of the word check: rendered text nodes (L2) and the check locale (L1)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from papaia_kit.cli import main
from papaia_kit.ui.runtime import (
    PSEUDO_LOCALE,
    RenderedNode,
    check_pseudo,
    check_rendered,
    parse_nodes,
    pseudo_entries,
)
from papaia_kit.ui.words import InputError


def test_rendered_text_nodes_are_checked_with_the_same_patterns() -> None:
    nodes = [
        RenderedNode("Verfügbare Quellen"),
        RenderedNode("Not-Aus", glossary_id="not_aus"),
        RenderedNode("Notaus", glossary_id="not_aus"),
        RenderedNode("Studio", glossary_id="module_title"),
    ]
    findings = check_rendered(nodes, "de", module="studio")
    assert [(f.check, f.location, f.entry) for f in findings] == [
        ("W1", "node 1", "anbindung"),
        ("W2", "node 3", "not_aus"),
    ]
    assert "Anbindungen" in findings[0].replacement
    assert findings[1].replacement == ("Not-Aus",)


def test_rendered_english_nodes() -> None:
    nodes = [RenderedNode("Sign out", glossary_id="abmelden"), RenderedNode("Log out")]
    findings = check_rendered(nodes, "en")
    assert [(f.check, f.match, f.entry) for f in findings] == [("W1", "Log out", "abmelden")]


def test_rendered_check_rejects_unknown_language_and_ids() -> None:
    with pytest.raises(InputError, match="language"):
        check_rendered([RenderedNode("x")], "fr")
    with pytest.raises(InputError, match="glossary id"):
        check_rendered([RenderedNode("x", glossary_id="nope")], "de")
    with pytest.raises(InputError, match="module"):
        check_rendered([RenderedNode("Studio", glossary_id="module_title")], "de")


def test_pseudo_catalog_marks_every_text() -> None:
    entries = [{"key": "nav.me", "text": "My area", "kind": "nav"}]
    assert PSEUDO_LOCALE == "x-pk"
    assert pseudo_entries(entries) == [{"key": "nav.me", "text": "⟦My area⟧", "kind": "nav"}]


def test_pseudo_check_finds_unmarked_text_and_visible_keys() -> None:
    nodes = [
        RenderedNode("⟦My area⟧"),
        RenderedNode("⟦Hello⟧, Anna", exempt="person"),
        RenderedNode("42 %"),
        RenderedNode("Paperless", exempt="catalog_name"),
        RenderedNode("Sign out"),
        RenderedNode("⟦Open⟧ nav.me"),
        RenderedNode("   "),
    ]
    findings = check_pseudo(nodes, keys={"nav.me", "btn.open"})
    assert [(f.check, f.location) for f in findings] == [("L1", "node 5"), ("L1", "node 6")]
    assert "not marked" in findings[0].message
    assert "key name" in findings[1].message


@pytest.mark.parametrize(
    "raw",
    [
        {"text": "x"},
        [{"text": 1}],
        [{"text": "x", "colour": "red"}],
        [{"text": "x", "exempt": "secret"}],
        [{"text": "x", "kind": "headline"}],
        ["x" * 20_001],
    ],
)
def test_malformed_nodes_are_rejected(raw: object) -> None:
    with pytest.raises(InputError):
        parse_nodes(raw, "nodes.json")


def test_parse_nodes_accepts_strings_and_objects() -> None:
    nodes = parse_nodes(["A", {"text": "B", "glossary_id": "hilfe", "kind": "nav"}], "n")
    assert nodes == [RenderedNode("A"), RenderedNode("B", glossary_id="hilfe", kind="nav")]


def test_cli_rendered_and_pseudo(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    nodes = tmp_path / "nodes.json"
    nodes.write_text(json.dumps(["Übersicht", "Dashboard"]), encoding="utf-8")
    assert main(["words", "rendered", "--lang", "de", str(nodes)]) == 0
    capsys.readouterr()
    nodes.write_text(json.dumps(["Prüfspur"]), encoding="utf-8")
    assert main(["words", "rendered", "--lang", "de", str(nodes)]) == 1
    assert "Audit-Log" in capsys.readouterr().err

    export = tmp_path / "en.json"
    export.write_text(json.dumps([{"key": "nav.me", "text": "My area", "kind": "nav"}]))
    pseudo = tmp_path / "x-pk.json"
    assert main(["words", "pseudo", str(export), "--output", str(pseudo)]) == 0
    assert json.loads(pseudo.read_text(encoding="utf-8"))[0]["text"] == "⟦My area⟧"
    capsys.readouterr()

    nodes.write_text(json.dumps(["⟦My area⟧", "nav.me"]), encoding="utf-8")
    assert main(["words", "rendered", "--pseudo", "--keys", str(export), str(nodes)]) == 1
    assert "node 2" in capsys.readouterr().err
    assert main(["words", "rendered", "--pseudo", str(nodes)]) == 2
    assert "--keys" in capsys.readouterr().err
