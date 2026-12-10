"""Layout primitives, section head, card and module tile (KIT-048).

Markup contract in ``contract/patterns/`` (``patterns.yaml``, ``components``),
recommended classes in ``tokens/patterns.css``, the new token variables and
their contrast pairs, and the fixture page of the browser test.
"""

from __future__ import annotations

import copy
import re
from html.parser import HTMLParser
from typing import Any

import pytest
import yaml

from papaia_kit import contract_dir, tokens_dir
from papaia_kit.cli import main
from papaia_kit.errors import find_forbidden_patterns
from papaia_kit.ui import messages, patterns
from papaia_kit.ui.components import components_page
from papaia_kit.ui.tokens import (
    DERIVED_ROLES,
    check_contrast,
    load_pairs,
    load_tokens,
    oklch,
)
from tests.conftest import REPO_ROOT

TOKENS = tokens_dir() / "papaia.tokens.json"
PAIRS = tokens_dir() / "contrast-pairs.yaml"
PATTERNS_YAML = contract_dir() / "patterns" / "patterns.yaml"
DIST = REPO_ROOT / "dist" / "css"
COMPONENTS = (
    "layout",
    "section",
    "card",
    "tile",
    "list",
    "badge",
    "dl",
    "menu",
    "welcome",
    "side_panel",
    "composer",
)
FOCUSABLE = {"a", "button", "input", "select", "textarea", "summary"}


def _component(component_id: str) -> patterns.Component:
    return next(c for c in patterns.load_components() if c.id == component_id)


def _raw() -> dict[str, Any]:
    data = yaml.safe_load(PATTERNS_YAML.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


# --- contract -----------------------------------------------------------------------


def test_the_four_components_are_described() -> None:
    assert [c.id for c in patterns.load_components()] == list(COMPONENTS)
    readme = (contract_dir() / "patterns" / "README.md").read_text(encoding="utf-8")
    for component_id in COMPONENTS:
        assert f"## Component: {component_id}" in readme


def test_the_nine_patterns_stay_nine() -> None:
    assert len(patterns.load_patterns()) == patterns.PATTERN_COUNT
    pattern_ids = {p.id for p in patterns.load_patterns()}
    assert not pattern_ids & set(COMPONENTS)


def test_component_states() -> None:
    assert set(_component("layout").states) == {"stack", "cluster", "grid", "lead"}
    assert set(_component("section").states) == {"default", "described"}
    assert set(_component("card").states) == {"default", "linked", "unavailable", "highlight"}
    assert set(_component("tile").states) == {"open", "no_access", "stopped"}


@pytest.mark.parametrize("lang", messages.LANGUAGES)
def test_every_component_state_has_example_markup_with_the_mandatory_hooks(lang: str) -> None:
    for component in patterns.load_components():
        examples = patterns.load_examples(component.id, lang)
        assert set(examples) == set(component.states), (component.id, lang)
        for state in component.states.values():
            problems = patterns.check_example(examples[state.id], state, lang)
            assert problems == [], (component.id, state.id, lang, problems)


@pytest.mark.parametrize("lang", messages.LANGUAGES)
def test_component_example_texts_are_free_of_forbidden_patterns(lang: str) -> None:
    for component in patterns.load_components():
        for state, example in patterns.load_examples(component.id, lang).items():
            for text in example.texts:
                assert find_forbidden_patterns(text, "text") == [], (component.id, state, text)


TILE_TEXTS = {
    "de": (
        "Beispiel:",
        "(öffnet in neuem Tab)",
        "Kein Zugang",
        "Zugang erhalten Sie über IT-Service.",
        "Data ist gerade nicht erreichbar.",
    ),
    "en": (
        "Example:",
        "(opens in new tab)",
        "No access",
        "You can get access through IT Service.",
        "Data is currently not reachable.",
    ),
}


@pytest.mark.parametrize("lang", messages.LANGUAGES)
def test_fixed_texts_of_the_tile(lang: str) -> None:
    example, new_tab, no_access, contact, stopped = TILE_TEXTS[lang]
    assert messages.text("patterns", lang, "tile_example") == example
    assert messages.text("patterns", lang, "new_tab") == new_tab
    examples = patterns.load_examples("tile", lang)
    assert example in examples["open"].visible_text
    assert new_tab in examples["open"].visible_text
    assert no_access in examples["no_access"].visible_text
    assert contact in examples["no_access"].visible_text
    assert stopped in examples["stopped"].visible_text


def test_tile_example_shows_six_modules_with_name_symbol_purpose_and_example() -> None:
    for lang in messages.LANGUAGES:
        example = patterns.load_examples("tile", lang)["open"]
        tiles = [
            a for t, a in example.elements if t == "li" and "pk-tile" in (a.get("class") or "")
        ]
        assert len(tiles) == 6
        symbols = [a for t, a in example.elements if t == "svg" and "data-pk-symbol" in a]
        assert len({a["data-pk-symbol"] for a in symbols if a.get("class") == "pk-icon"}) >= 6
        assert (
            sum(1 for t, a in example.elements if t == "p" and a.get("class") == "pk-tile-purpose")
            == 6
        )
        assert (
            sum(1 for t, a in example.elements if t == "p" and a.get("class") == "pk-tile-example")
            == 6
        )


def test_purpose_sentences_have_at_most_fifteen_words() -> None:
    """PLT-58-A1: one sentence of at most 15 words "Wofür"."""
    for lang in messages.LANGUAGES:
        markup = (contract_dir() / "patterns" / "examples" / f"tile.{lang}.html").read_text(
            encoding="utf-8"
        )
        sentences = re.findall(r'<p class="pk-tile-purpose">([^<]+)</p>', markup)
        assert sentences
        for sentence in sentences:
            assert len(sentence.split()) <= 15, sentence


def test_chat_and_assistant_differ_in_sentence_and_symbol() -> None:
    """PLT-58-A3, wording of interface spec 2.6."""
    markup = (contract_dir() / "patterns" / "examples" / "tile.de.html").read_text(encoding="utf-8")
    assert (
        "Freies Gespräch mit dem Modell, ohne Gedächtnis und ohne Zugriff in Ihrem Namen." in markup
    )
    assert (
        "Ihr persönlicher Assistant mit Gedächtnis, Erinnerungen und Zugriff in Ihrem Namen."
        in markup
    )
    assert 'data-pk-symbol="chat"' in markup
    assert 'data-pk-symbol="assistant"' in markup


def _linked_blocks(markup: str, block: str) -> list[list[tuple[str, dict[str, str | None]]]]:
    """The elements of every linked card or open tile in ``markup``, in document order."""

    class Collect(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.blocks: list[list[tuple[str, dict[str, str | None]]]] = []
            self.depth = 0
            self.tag = ""

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            values = dict(attrs)
            classes = (values.get("class") or "").split()
            linked = block in classes and (
                "data-pk-linked" in values or values.get("data-pk-state") == "open"
            )
            if self.depth == 0 and linked:
                self.blocks.append([])
                self.depth, self.tag = 1, tag
                return
            if self.depth:
                self.blocks[-1].append((tag, values))
                if tag == self.tag:
                    self.depth += 1

        def handle_endtag(self, tag: str) -> None:
            if self.depth and tag == self.tag:
                self.depth -= 1

    parser = Collect()
    parser.feed(markup)
    return parser.blocks


@pytest.mark.parametrize("lang", messages.LANGUAGES)
def test_a_linked_card_or_tile_has_exactly_one_focusable_element(lang: str) -> None:
    folder = contract_dir() / "patterns" / "examples"
    for name, block in (("card", "pk-card"), ("tile", "pk-tile")):
        blocks = _linked_blocks((folder / f"{name}.{lang}.html").read_text(encoding="utf-8"), block)
        assert blocks, name
        for elements in blocks:
            focusable = [(t, a) for t, a in elements if t in FOCUSABLE or "tabindex" in a]
            assert len(focusable) == 1, (name, focusable)
            tag, attrs = focusable[0]
            assert tag == "a"
            assert attrs.get("href")


def test_new_tab_link_names_the_new_tab_and_drops_the_opener() -> None:
    for lang in messages.LANGUAGES:
        example = patterns.load_examples("tile", lang)["open"]
        blank = [a for t, a in example.elements if t == "a" and a.get("target") == "_blank"]
        assert blank
        for attrs in blank:
            assert attrs.get("rel") == "noopener noreferrer"
        assert any(
            t == "svg" and a.get("data-pk-symbol") == "external-link" for t, a in example.elements
        )


def test_no_access_tile_carries_lock_word_and_contact_never_colour_alone() -> None:
    for lang in messages.LANGUAGES:
        example = patterns.load_examples("tile", lang)["no_access"]
        assert ("svg", "data-pk-symbol", "lock") in example.attributes
        assert not any(t == "a" for t, _ in example.elements)
        title = messages.text("states", lang, "no_access.title")
        assert title in example.visible_text
    stopped = patterns.load_examples("tile", "de")["stopped"]
    assert ("svg", "data-pk-symbol", "warning") in stopped.attributes


def test_unavailable_card_has_symbol_and_fixed_sentence() -> None:
    for lang in messages.LANGUAGES:
        example = patterns.load_examples("card", lang)["unavailable"]
        assert ("svg", "data-pk-symbol", "warning") in example.attributes
        sentence = messages.text("states", lang, "stopped.text", module="Paperless")
        assert sentence in example.visible_text


def test_card_carries_title_summary_and_one_action() -> None:
    """MF-06: a card shows a title, one summary sentence and one action."""
    for lang in messages.LANGUAGES:
        example = patterns.load_examples("card", lang)["default"]
        tags = [t for t, _ in example.elements]
        assert "h3" in tags
        actions = [
            a
            for t, a in example.elements
            if t in {"a", "button"} and "pk-btn" in (a.get("class") or "")
        ]
        assert len(actions) == 1


def test_components_file_is_validated() -> None:
    raw = _raw()
    broken = copy.deepcopy(raw)
    broken["components"][0]["colour"] = "red"
    with pytest.raises(patterns.PatternError, match="unknown"):
        patterns.parse_components(broken)
    clash = copy.deepcopy(raw)
    clash["components"][0]["id"] = "table"
    with pytest.raises(patterns.PatternError, match="pattern"):
        patterns.parse_components(clash)
    twice = copy.deepcopy(raw)
    twice["components"].append(twice["components"][0])
    with pytest.raises(patterns.PatternError, match="unique"):
        patterns.parse_components(twice)
    empty = copy.deepcopy(raw)
    empty["components"][0]["states"] = {}
    with pytest.raises(patterns.PatternError):
        patterns.parse_components(empty)
    unknown_text = copy.deepcopy(raw)
    unknown_text["components"][3]["states"]["open"]["texts"] = ["no_such_text"]
    with pytest.raises(patterns.PatternError, match="unknown text key"):
        patterns.parse_components(unknown_text)


def test_load_examples_refuses_unknown_names() -> None:
    with pytest.raises(patterns.PatternError):
        patterns.load_examples("../tile", "de")
    with pytest.raises(patterns.PatternError):
        patterns.load_examples("tile", "fr")


# --- tokens and contrast --------------------------------------------------------------


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_new_variables_exist_in_both_themes(theme: str) -> None:
    variables = load_tokens(TOKENS).themes[theme].variables
    for name in ("--pk-shadow-sm", "--pk-shadow-md", "--pk-color-surface-sunken"):
        assert name in variables, name
    assert re.fullmatch(r"#[0-9a-f]{6}", variables["--pk-color-surface-sunken"])
    css = (DIST / "tokens.css").read_text(encoding="utf-8")
    for name in ("--pk-shadow-sm", "--pk-shadow-md", "--pk-color-surface-sunken"):
        assert css.count(f"{name}:") >= 2, name


def test_surface_sunken_lies_below_the_page_ground() -> None:
    tokens = load_tokens(TOKENS)
    assert "surface-sunken" in DERIVED_ROLES
    for theme in ("light", "dark"):
        t = tokens.themes[theme]
        sunken = oklch(t.derived["surface-sunken"])[0]
        page = oklch(t.colors["surface-page"])[0]
        raised = oklch(t.colors["surface-raised"])[0]
        assert abs(sunken - page) > 0.02
        assert abs(sunken - raised) > abs(page - raised)
        assert t.derived["surface-sunken"] not in (
            t.derived["disabled-bg"],
            t.derived["surface-hover"],
        )


def test_new_variables_are_in_the_changelog() -> None:
    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    entry = changelog.split("## [0.1.0] - ", 1)[1].split("\n## [", 1)[0]
    for name in ("--pk-shadow-sm", "--pk-shadow-md", "--pk-color-surface-sunken"):
        assert f"`{name}`" in entry, name


def test_shadow_md_is_stronger_than_shadow_sm() -> None:
    for theme in ("light", "dark"):
        variables = load_tokens(TOKENS).themes[theme].variables

        def blur(value: str) -> float:
            return max(float(m) for m in re.findall(r"\s(\d+(?:\.\d+)?)px\s", f" {value} "))

        assert blur(variables["--pk-shadow-md"]) > blur(variables["--pk-shadow-sm"])


def test_contrast_pairs_cover_text_on_the_new_surface() -> None:
    covered = {(p.fg, p.bg, p.kind) for p in load_pairs(PAIRS)}
    for fg in ("text", "text-muted", "warning", "secondary"):
        assert (fg, "surface-sunken", "text") in covered, fg
    assert ("secondary", "nav-active-bg", "ui") in covered
    assert ("text-muted", "surface-page", "ui") in covered


def test_contrast_of_the_new_pairs_passes_in_both_themes() -> None:
    results = check_contrast(load_tokens(TOKENS), load_pairs(PAIRS))
    new = [r for r in results if "surface-sunken" in {r.pair.fg, r.pair.bg}]
    assert len(new) >= 8
    failed = [(r.theme, r.pair.fg, r.pair.bg, round(r.ratio, 2)) for r in results if not r.ok]
    assert failed == []


# --- recommended classes ---------------------------------------------------------------


def _rule(css: str, selector: str) -> str:
    start = css.index(f"\n{selector} {{") + 1
    return css[start : css.index("}", start)]


def test_patterns_css_has_the_layout_and_component_classes() -> None:
    css = (DIST / "patterns.css").read_text(encoding="utf-8")
    for selector in (
        ".pk-stack",
        ".pk-cluster",
        ".pk-grid",
        ".pk-lead",
        ".pk-section-head",
        ".pk-card",
        ".pk-card-head",
        ".pk-card-body",
        ".pk-card-foot",
        ".pk-tiles",
        ".pk-tile",
    ):
        assert f"\n{selector} {{" in css, selector
    assert "gap: var(--pk-space-2)" in _rule(css, '.pk-stack[data-pk-gap="sm"]')
    assert "gap: var(--pk-space-4)" in _rule(css, ".pk-stack")
    assert "gap: var(--pk-space-8)" in _rule(css, '.pk-stack[data-pk-gap="lg"]')
    assert "minmax(min(100%, 12rem), 1fr)" in _rule(css, '.pk-grid[data-pk-min="sm"]')
    assert "minmax(min(100%, 16rem), 1fr)" in _rule(css, ".pk-grid")
    assert "minmax(min(100%, 22rem), 1fr)" in _rule(css, '.pk-grid[data-pk-min="lg"]')
    card = _rule(css, ".pk-card")
    for declaration in (
        "background: var(--pk-color-surface-raised)",
        "border: 1px solid var(--pk-color-border)",
        "border-radius: var(--pk-radius-box)",
        "padding: var(--pk-space-5)",
    ):
        assert declaration in card, declaration
    highlight = _rule(css, ".pk-card[data-pk-highlight]")
    assert "var(--pk-color-secondary)" in highlight
    assert "2px" in highlight
    assert "dashed" in _rule(css, '.pk-card[data-pk-state="unavailable"]')
    symbol = _rule(css, ".pk-tile-symbol")
    assert "var(--pk-space-10)" in symbol
    assert "var(--pk-color-nav-active-bg)" in symbol
    assert "var(--pk-shadow-sm)" in css[css.index(".pk-tile:has(") :]


def test_no_component_rule_lowers_opacity() -> None:
    """oberfl 2.6: an unavailable tile keeps its text colour, no opacity."""
    css = (DIST / "patterns.css").read_text(encoding="utf-8")
    start = css.index("/* Layout primitives")
    assert "opacity" not in css[start:]


# --- fixture page ------------------------------------------------------------------------


@pytest.mark.parametrize("lang", messages.LANGUAGES)
def test_components_page_holds_every_example_in_the_shell(lang: str) -> None:
    page = components_page(lang=lang, theme="light")
    assert page.startswith("<!doctype html>")
    assert 'id="pk-main"' in page
    for component in patterns.load_components():
        for state in component.states:
            assert f'data-pk-example="{state}"' in page
            assert f'data-pk-component="{component.id}"' in page
    assert 'href="#pk-icon-' not in page
    assert "/icons/sprite.svg#pk-icon-lock" in page
    assert len(set(re.findall(r'\sid="([^"]+)"', page))) == len(re.findall(r'\sid="([^"]+)"', page))


def test_components_page_cli(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["components", "page", "--lang", "en", "--theme", "dark"]) == 0
    out = capsys.readouterr().out
    assert 'data-theme="dark"' in out
    assert 'lang="en"' in out


def test_examples_are_small_files() -> None:
    for component_id in COMPONENTS:
        for lang in messages.LANGUAGES:
            path = contract_dir() / "patterns" / "examples" / f"{component_id}.{lang}.html"
            assert path.stat().st_size < patterns.MAX_EXAMPLE_BYTES
