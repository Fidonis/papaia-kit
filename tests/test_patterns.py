"""Nine patterns: description, example markup per state, fixed texts, ``patterns.css``."""

from __future__ import annotations

import re

import pytest

from papaia_kit._resources import contract_dir
from papaia_kit.errors import find_forbidden_patterns
from papaia_kit.ui import messages, patterns
from tests.conftest import REPO_ROOT

DIST = REPO_ROOT / "dist" / "css"


def test_the_nine_patterns_are_described() -> None:
    """PLT-62-A1: the description holds the nine patterns."""
    catalog = patterns.load_patterns()
    assert [p.number for p in catalog] == list(range(1, 10))
    assert [p.id for p in catalog] == [
        "table",
        "form",
        "saved",
        "confirm",
        "destructive",
        "empty",
        "loading",
        "error",
        "datetime",
    ]
    readme = (contract_dir() / "patterns" / "README.md").read_text(encoding="utf-8")
    for pattern in catalog:
        assert f"## Pattern {pattern.number}:" in readme


@pytest.mark.parametrize("lang", messages.LANGUAGES)
def test_every_state_has_example_markup_with_the_mandatory_hooks(lang: str) -> None:
    for pattern in patterns.load_patterns():
        examples = patterns.load_examples(pattern.id, lang)
        assert set(examples) == set(pattern.states), (pattern.id, lang)
        for state in pattern.states.values():
            problems = patterns.check_example(examples[state.id], state, lang)
            assert problems == [], (pattern.id, state.id, lang, problems)


@pytest.mark.parametrize("lang", messages.LANGUAGES)
def test_example_texts_are_free_of_forbidden_patterns(lang: str) -> None:
    for pattern in patterns.load_patterns():
        for state, example in patterns.load_examples(pattern.id, lang).items():
            for text in example.texts:
                assert find_forbidden_patterns(text, "text") == [], (pattern.id, state, text)


def test_check_example_reports_a_missing_hook_and_text() -> None:
    pattern = next(p for p in patterns.load_patterns() if p.id == "destructive")
    state = pattern.states["final"]
    broken = patterns.parse_example(
        '<section data-pk-example="final"><dialog><button>Abbrechen</button></dialog></section>'
    )["final"]
    problems = patterns.check_example(broken, state, "de")
    assert any("autofocus" in p for p in problems)
    assert any("destructive_final" in p for p in problems)


def test_undo_window_is_shared_by_patterns_four_and_five() -> None:
    """RE-73: the undo window of pattern 4 and 5 is the kit's one value."""
    for pattern_id in ("confirm", "destructive"):
        pattern = next(p for p in patterns.load_patterns() if p.id == pattern_id)
        assert "undo" in pattern.states
        for lang in messages.LANGUAGES:
            example = patterns.load_examples(pattern_id, lang)["undo"]
            assert ("div", "data-pk-undo-ms", "15000") in example.attributes


def test_patterns_file_is_validated() -> None:
    with pytest.raises(patterns.PatternError):
        patterns.parse_patterns({"version": 1, "timing": {}, "patterns": []})
    with pytest.raises(patterns.PatternError):
        patterns.parse_patterns({"version": 2})


# --- patterns.css ---------------------------------------------------------------


def _defined_variables() -> set[str]:
    tokens = (DIST / "tokens.css").read_text(encoding="utf-8")
    return set(re.findall(r"(--pk-[a-z0-9-]+):", tokens))


def test_patterns_css_uses_only_kit_variables() -> None:
    css = (DIST / "patterns.css").read_text(encoding="utf-8")
    used = set(re.findall(r"var\((--[a-z0-9-]+)\)", css))
    assert used
    assert used <= _defined_variables()
    assert re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", css) is None


def test_papaia_kit_css_carries_the_patterns_layer() -> None:
    css = (DIST / "papaia-kit.css").read_text(encoding="utf-8")
    patterns_css = (DIST / "patterns.css").read_text(encoding="utf-8")
    assert "@layer pk.patterns {" in css
    assert css.index("@layer pk.tokens {") < css.index("@layer pk.patterns {")
    first_rule = next(line for line in patterns_css.splitlines() if line.startswith(".pk-"))
    assert first_rule in css


def test_primary_button_matches_the_specification() -> None:
    css = (DIST / "patterns.css").read_text(encoding="utf-8")
    block = css[css.index(".pk-btn {") :]
    block = block[: block.index("}")]
    for declaration in (
        "font-size: var(--pk-text-sm);",
        "font-weight: 600;",
        "padding: var(--pk-space-2) var(--pk-space-4);",
        "min-height: var(--pk-space-10);",
        "border-radius: var(--pk-radius-btn);",
    ):
        assert declaration in block
