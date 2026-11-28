"""States, messages and alerts with symbol and surface; extended icon set (KIT-049).

Oberflaeche 3.1, 3.5 and 5: a state is never told apart by colour alone. The
browser half (computed motion under reduced motion, symbols and text on the
specimen page) lives in ``js/test-browser/states.browser.ts``.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from papaia_kit import contract_dir, tokens_dir
from papaia_kit.ui import messages, patterns
from papaia_kit.ui.specimen import specimen_body
from papaia_kit.ui.tokens import (
    SUBTLE_ROLES,
    check_contrast,
    load_pairs,
    load_tokens,
)
from tests.conftest import REPO_ROOT

DIST = REPO_ROOT / "dist"
TOKENS = tokens_dir() / "papaia.tokens.json"
PAIRS = tokens_dir() / "contrast-pairs.yaml"
STATES = ("info", "success", "warning", "error")
NEW_SYMBOLS = (
    "circle-check",
    "circle-x",
    "plus",
    "pencil",
    "trash-2",
    "search",
    "chevron-right",
    "arrow-up",
    "arrow-down",
    "arrow-right",
    "calendar",
    "clock",
    "bell",
    "user",
    "inbox",
    "loader",
    "refresh-cw",
    "download",
    "eye",
    "ellipsis",
)
_REFERENCE = re.compile(r"#pk-icon-([a-z0-9]+(?:-[a-z0-9]+)*)\b")
_LITERAL_ICON = re.compile(r"""icon\(\s*[a-z_.]+\s*,\s*["']([a-z0-9-]+)["']""")


def _sprite_ids() -> set[str]:
    sprite = (DIST / "icons" / "sprite.svg").read_text(encoding="utf-8")
    return set(re.findall(r'<symbol id="pk-icon-([a-z0-9-]+)"', sprite))


def _block(css: str, selector: str) -> str:
    start = css.index(f"{selector} {{")
    return css[start : css.index("}", start)]


# --- icon set ---------------------------------------------------------------------------


def test_the_new_symbols_are_in_the_sprite() -> None:
    assert set(NEW_SYMBOLS) <= _sprite_ids()


def test_the_new_symbols_are_registered_unchanged_from_lucide() -> None:
    register = yaml.safe_load((tokens_dir() / "media.yaml").read_text(encoding="utf-8"))
    entries = {m["file"]: m for m in register["media"]}
    for name in NEW_SYMBOLS:
        entry = entries[f"assets/icons/{name}.svg"]
        assert entry["symbol"] == name
        assert entry["license"] == "isc-lucide"
        assert entry["release"] == f"lucide-static 1.69.0, icons/{name}.svg"
        assert entry["holder"] == "Lucide Contributors"
        head = (tokens_dir() / entry["file"]).read_text(encoding="utf-8").splitlines()[0]
        assert head == "<!-- @license lucide-static v1.69.0 - ISC -->"


def test_the_symbol_notice_names_every_symbol_with_its_license() -> None:
    """PLT-40-A3: the shipped icons carry a notice with source and license per symbol."""
    notice = (DIST / "icons" / "NOTICE.txt").read_text(encoding="utf-8")
    for name in (*NEW_SYMBOLS, "check", "warning"):
        line = next(x for x in notice.splitlines() if x.startswith(f"pk-icon-{name} "))
        assert "ISC" in line or "MIT" in line
    assert "lucide-static 1.69.0" in notice
    assert "LICENSE-ISC-Lucide.txt" in notice


def _referencing_files() -> list[Path]:
    roots = [
        DIST / "css",
        REPO_ROOT / "ui",
        REPO_ROOT / "tokens" / "patterns.css",
        REPO_ROOT / "py" / "papaia_kit" / "ui" / "templates",
        contract_dir() / "patterns" / "examples",
        contract_dir() / "shell" / "expected",
    ]
    files: list[Path] = []
    for root in roots:
        files += [root] if root.is_file() else sorted(p for p in root.rglob("*") if p.is_file())
    return files


def test_every_symbol_referenced_by_css_templates_or_examples_exists() -> None:
    known = _sprite_ids()
    referenced: dict[str, set[str]] = {}
    for path in _referencing_files():
        text = path.read_text(encoding="utf-8")
        for name in {*_REFERENCE.findall(text), *_LITERAL_ICON.findall(text)}:
            referenced.setdefault(name, set()).add(path.name)
    for lang in messages.LANGUAGES:
        for name in _REFERENCE.findall(str(specimen_body(lang))):
            referenced.setdefault(name, set()).add(f"specimen.{lang}")
    rules = patterns.load_symbols()
    for name in {*rules.tones.values(), *(v for v in rules.fixed.values() if v)}:
        referenced.setdefault(name, set()).add("patterns.yaml")
    assert {"circle-check", "circle-x", "inbox", "loader", "close"} <= set(referenced)
    missing = {n: sorted(f) for n, f in referenced.items() if n not in known}
    assert missing == {}


def test_symbol_sizes() -> None:
    css = (DIST / "css" / "patterns.css").read_text(encoding="utf-8")
    for size, space in (("sm", "4"), ("md", "5"), ("lg", "6")):
        block = _block(css, f'.pk-icon[data-pk-size="{size}"]')
        assert f"width: var(--pk-space-{space});" in block
        assert f"height: var(--pk-space-{space});" in block


# --- subtle surfaces and contrast -------------------------------------------------------


def test_every_state_gets_a_subtle_surface_in_both_themes() -> None:
    assert tuple(f"{s}-subtle" for s in STATES) == SUBTLE_ROLES
    tokens = load_tokens(TOKENS)
    css = (DIST / "css" / "tokens.css").read_text(encoding="utf-8")
    for theme in ("light", "dark"):
        variables = tokens.themes[theme].variables
        for role in SUBTLE_ROLES:
            assert re.fullmatch(r"#[0-9a-f]{6}", variables[f"--pk-color-{role}"])
            assert f"  --pk-color-{role}: " in css
        assert "--pk-shadow-md" in variables


def test_contrast_pairs_of_the_subtle_surfaces() -> None:
    """Text at least 4.5 : 1, state colour (symbol, accent bar) at least 3 : 1, both themes."""
    pairs = load_pairs(PAIRS)
    covered = {(p.fg, p.bg, p.kind) for p in pairs.pairs}
    for state in STATES:
        assert ("text", f"{state}-subtle", "text") in covered
        assert (state, f"{state}-subtle", "ui") in covered
        assert ("secondary", f"{state}-subtle", "text") in covered
    results = [r for r in check_contrast(load_tokens(TOKENS), pairs) if r.pair.bg in SUBTLE_ROLES]
    assert {r.theme for r in results} == {"light", "dark"}
    assert len(results) >= 2 * 3 * len(STATES)
    assert [(r.theme, r.pair.fg, r.pair.bg, round(r.ratio, 2)) for r in results if not r.ok] == []


# --- fixed texts ------------------------------------------------------------------------


def test_close_message_text_is_fixed_in_both_languages() -> None:
    assert messages.load_texts("patterns", "de")["close_message"] == "Meldung schließen"
    assert messages.load_texts("patterns", "en")["close_message"] == "Close message"
    assert messages.load_texts("patterns", "de")["undo"] == "Rückgängig"
    assert messages.load_texts("patterns", "en")["undo"] == "Undo"


# --- pattern checker: symbol and text -----------------------------------------------------

SYMBOL = '<svg class="pk-icon" aria-hidden="true"><use href="/s.svg#pk-icon-{}"></use></svg>'


def _state(pattern_id: str, state_id: str) -> patterns.State:
    return next(p for p in patterns.load_patterns() if p.id == pattern_id).states[state_id]


def _check(pattern_id: str, state_id: str, inner: str) -> list[str]:
    markup = f'<section data-pk-example="{state_id}">{inner}</section>'
    return patterns.check_example(
        patterns.parse_example(markup)[state_id], _state(pattern_id, state_id), "de"
    )


def test_checker_fails_a_toast_without_symbol() -> None:
    problems = _check(
        "saved",
        "default",
        '<div role="status"><div class="pk-toast" data-pk-tone="success">Gespeichert.</div></div>',
    )
    assert any("pk-toast" in p and "symbol" in p for p in problems), problems


def test_checker_fails_an_alert_without_symbol() -> None:
    problems = _check(
        "error",
        "unavailable",
        '<div class="pk-alert" role="status" data-pk-tone="warning">'
        "<span>Flow ist gerade nicht erreichbar.</span></div>",
    )
    assert any("pk-alert" in p and "symbol" in p for p in problems), problems


def test_checker_fails_a_wrong_symbol_a_visible_symbol_and_a_missing_text() -> None:
    wrong = _check(
        "saved",
        "default",
        '<div role="status"><div class="pk-toast" data-pk-tone="success">'
        f"{SYMBOL.format('circle-x')}<span>Gespeichert.</span></div></div>",
    )
    assert any("circle-check" in p for p in wrong), wrong
    visible = _check(
        "saved",
        "default",
        '<div role="status"><div class="pk-toast" data-pk-tone="success">'
        '<svg class="pk-icon"><use href="/s.svg#pk-icon-circle-check"></use></svg>'
        "<span>Gespeichert.</span></div></div>",
    )
    assert any("aria-hidden" in p for p in visible), visible
    mute = _check(
        "error",
        "unavailable",
        '<div class="pk-alert" role="status" data-pk-tone="warning">'
        f"{SYMBOL.format('warning')}</div>",
    )
    assert any("text" in p for p in mute), mute
    toneless = _check(
        "saved",
        "default",
        f'<div role="status"><div class="pk-toast">{SYMBOL.format("info")}'
        "<span>Gespeichert.</span></div></div>",
    )
    assert any("data-pk-tone" in p for p in toneless), toneless


def test_checker_accepts_a_toast_with_symbol_and_text() -> None:
    problems = _check(
        "saved",
        "default",
        '<div role="status"><div class="pk-toast" data-pk-tone="success">'
        f"{SYMBOL.format('circle-check')}<span>Gespeichert.</span>"
        '<button type="button" class="pk-btn" data-pk-icon-only data-pk-dismiss'
        f' aria-label="Meldung schließen">{SYMBOL.format("close")}</button></div></div>',
    )
    assert problems == []


def test_checker_fails_a_symbol_only_button_without_a_name() -> None:
    problems = _check(
        "saved",
        "default",
        '<div role="status"><div class="pk-toast" data-pk-tone="success">'
        f"{SYMBOL.format('circle-check')}<span>Gespeichert.</span>"
        '<button type="button" class="pk-btn" data-pk-icon-only>'
        f"{SYMBOL.format('close')}</button></div></div>",
    )
    assert any("data-pk-icon-only" in p for p in problems), problems


@pytest.mark.parametrize("lang", messages.LANGUAGES)
def test_every_toned_example_shows_a_hidden_symbol_and_a_text(lang: str) -> None:
    """Every tone of every example carries a symbol with aria-hidden="true" and a text."""
    rules = patterns.load_symbols()
    seen: set[str] = set()
    for pattern in patterns.load_patterns():
        for state_id, example in patterns.load_examples(pattern.id, lang).items():
            for block in example.blocks:
                assert block.symbols, (pattern.id, state_id, block.kind)
                assert block.text.strip(), (pattern.id, state_id, block.kind)
                if block.tone:
                    assert block.symbols[0] == rules.tones[block.tone]
                    seen.add(block.tone)
    # The error tone is shown on the specimen page (below); examples use the others.
    assert seen and seen <= set(STATES), seen


@pytest.mark.parametrize("lang", messages.LANGUAGES)
def test_toast_examples_carry_the_close_button_with_its_fixed_name(lang: str) -> None:
    name = messages.load_texts("patterns", lang)["close_message"]
    for pattern_id, state_id in (
        ("saved", "default"),
        ("confirm", "undo"),
        ("destructive", "undo"),
    ):
        example = patterns.load_examples(pattern_id, lang)[state_id]
        assert (
            "button",
            "aria-label",
            name,
        ) in example.attributes, (pattern_id, state_id)


@pytest.mark.parametrize("lang", messages.LANGUAGES)
def test_specimen_toasts_and_states_carry_symbols(lang: str) -> None:
    body = str(specimen_body(lang))
    for tone, symbol in patterns.load_symbols().tones.items():
        block = body[body.index(f'data-pk-specimen="toast-{tone}"') :]
        block = block[: block.index("</div>")]
        assert f"#pk-icon-{symbol}" in block
        assert 'aria-hidden="true"' in block
    for name, symbol in (("empty", "inbox"), ("loading", "loader"), ("error", "circle-x")):
        block = body[body.index(f'data-pk-specimen="{name}"') :]
        assert f"#pk-icon-{symbol}" in block[: block.index("</div>")]


# --- stylesheet: surfaces, toast, buttons, motion ---------------------------------------


def test_toast_and_alert_have_surface_accent_bar_shadow_and_width() -> None:
    css = (DIST / "css" / "patterns.css").read_text(encoding="utf-8")
    block = _block(css, ":is(.pk-toast, .pk-alert)")
    assert "border-inline-start-width: var(--pk-space-1);" in block
    assert "max-width: 28rem;" in _block(css, ".pk-toast")
    assert "box-shadow: var(--pk-shadow-md);" in _block(css, ".pk-toast")
    for state in STATES:
        tone = _block(css, f':is(.pk-toast, .pk-alert)[data-pk-tone="{state}"]')
        assert f"background: var(--pk-color-{state}-subtle);" in tone
        assert f"border-color: var(--pk-color-{state});" in tone
    shell = (DIST / "css" / "shell.css").read_text(encoding="utf-8")
    assert "gap: var(--pk-space-2);" in _block(shell, "#pk-toasts")


def test_small_and_symbol_only_buttons_keep_the_minimum_target() -> None:
    css = (DIST / "css" / "patterns.css").read_text(encoding="utf-8")
    assert "min-height: var(--pk-space-8);" in _block(css, '.pk-btn[data-pk-size="sm"]')
    only = _block(css, ".pk-btn[data-pk-icon-only]")
    assert "min-width: var(--pk-space-10);" in only
    assert "padding: 0;" in only
    small = _block(css, '.pk-btn[data-pk-icon-only][data-pk-size="sm"]')
    assert "min-width: var(--pk-space-8);" in small
    tokens = load_tokens(TOKENS)
    assert tokens.shared["--pk-space-8"] == "2rem"  # 32 px >= 24 px (WCAG 2.5.8)


def _at_blocks(css: str, prelude: str) -> list[tuple[int, int]]:
    """Spans (start, end) of every ``<prelude> { … }`` block, braces balanced."""
    spans = []
    for match in re.finditer(re.escape(prelude) + r"\s*\{", css):
        depth, i = 1, match.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(css[i], 0)
            i += 1
        spans.append((match.start(), i))
    return spans


def _rules(css: str) -> list[tuple[list[str], str]]:
    return [
        ([" ".join(s.split()) for s in m.group(1).split(",")], m.group(2))
        for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css)
    ]


def test_reduced_motion_stops_every_animation_and_transition_of_the_patterns() -> None:
    """PLT-61-A11: no transition or animation longer than 0.01 s under reduced motion."""
    css = re.sub(
        r"/\*.*?\*/", "", (DIST / "css" / "patterns.css").read_text(encoding="utf-8"), flags=re.S
    )
    reduced_spans = _at_blocks(css, "@media (prefers-reduced-motion: reduce)")
    assert len(reduced_spans) == 1
    start, end = reduced_spans[0]
    reduced = css[start:end]
    outside = css[:start] + css[end:]
    for prelude in ("@keyframes pk-spin", "@keyframes pk-pulse", "@starting-style"):
        for a, b in reversed(_at_blocks(outside, prelude)):
            outside = outside[:a] + outside[b:]
    moving = re.compile(r"^\s*(transition|animation)\s*:", re.MULTILINE)
    animated = {s for sel, body in _rules(outside) if moving.search(body) for s in sel}
    assert {".pk-btn", ".pk-toast", ".pk-icon[data-pk-spin]", ".pk-skeleton"} <= animated
    stopped: dict[str, str] = {}
    for selectors, body in _rules(reduced.split("{", 1)[1]):
        for selector in selectors:
            stopped[selector] = stopped.get(selector, "") + body
    for selector in animated:
        assert selector in stopped, selector
        body = stopped[selector]
        assert "transition: none;" in body or "animation-name: none;" in body, selector


def test_toast_enters_and_leaves_in_the_base_duration() -> None:
    css = (DIST / "css" / "patterns.css").read_text(encoding="utf-8")
    assert "var(--pk-duration-base)" in _block(css, ".pk-toast")
    assert "@starting-style" in css
    assert ".pk-toast[data-pk-leaving]" in css
    shell_js = (DIST / "js" / "shell.js").read_text(encoding="utf-8")
    assert "data-pk-dismiss" in shell_js
    assert "prefers-reduced-motion" in shell_js
