"""List rows, badges, counts, description lists, the actions menu and the welcome (KIT-050).

Interface spec 2.1 (page header: one primary button, the rest in "Weitere
Aktionen"), 2.6 and 3.5 (``pk-welcome``), pattern 1 (row menu) and pattern 9
(due dates with the weekday element). The browser half (keyboard, no script,
accessibility with the menu open, reduced motion) lives in
``js/test-browser/menu-welcome.browser.ts``.
"""

from __future__ import annotations

import copy
import json
import re
from datetime import datetime
from typing import Any

import pytest

from papaia_kit import contract_dir
from papaia_kit.errors import find_forbidden_patterns
from papaia_kit.ui import messages, patterns
from papaia_kit.ui.components import components_page
from papaia_kit.ui.formats import format_moment, moment_html
from papaia_kit.ui.shell import ShellInputError, parse_shell_input, render_shell
from papaia_kit.ui.tokens import check_contrast, load_pairs, load_tokens
from tests.conftest import REPO_ROOT
from tests.shell_dom import attr, parse, zone

NEW = ("list", "badge", "dl", "menu", "welcome")
TONES = ("neutral", "info", "success", "warning", "error")
FORMATS = json.loads((contract_dir() / "vectors" / "formats.json").read_text(encoding="utf-8"))
CSS = (REPO_ROOT / "dist" / "css" / "patterns.css").read_text(encoding="utf-8")
SHELL_JS = (REPO_ROOT / "dist" / "js" / "shell.js").read_text(encoding="utf-8")
SYMBOL = '<svg class="pk-icon" aria-hidden="true"><use href="#pk-icon-{}"></use></svg>'
PANEL = '<ul class="pk-menu-panel"><li><a class="pk-menu-item" href="/x">Export</a></li></ul>'
FOCUSABLE = {"a", "button", "input", "select", "textarea", "summary"}

WELCOME = {
    "de": {
        "progress": "Schritt 2 von 3",
        "next": "Weiter",
        "skip": "Überspringen",
        "restart": "Begrüßung erneut zeigen",
        "steps": (
            "Das sind Ihre Module",
            "Hier finden Sie Ihre Aufgaben",
            "Hier stellen Sie Sprache und Benachrichtigungen ein",
        ),
    },
    "en": {
        "progress": "Step 2 of 3",
        "next": "Next",
        "skip": "Skip",
        "restart": "Show the welcome again",
        "steps": (
            "These are your modules",
            "Here you find your tasks",
            "Here you set language and notifications",
        ),
    },
}


def _component(component_id: str) -> patterns.Component:
    return next(c for c in patterns.load_components() if c.id == component_id)


def _check(component_id: str, state: str, markup: str, lang: str = "de") -> list[str]:
    example = patterns.parse_example(f'<section data-pk-example="{state}">{markup}</section>')
    return patterns.check_example(example[state], _component(component_id).states[state], lang)


def _example_file(component_id: str, lang: str) -> str:
    path = contract_dir() / "patterns" / "examples" / f"{component_id}.{lang}.html"
    return path.read_text(encoding="utf-8")


# --- contract -----------------------------------------------------------------------------


def test_the_new_components_are_described() -> None:
    ids = [c.id for c in patterns.load_components()]
    for component_id in NEW:
        assert component_id in ids
    readme = (contract_dir() / "patterns" / "README.md").read_text(encoding="utf-8")
    for component_id in NEW:
        assert f"## Component: {component_id}" in readme, component_id


def test_states_of_the_new_components() -> None:
    assert set(_component("list").states) == {"linked", "action", "compact"}
    assert set(_component("badge").states) == {"tones", "count"}
    assert set(_component("dl").states) == {"default"}
    assert set(_component("menu").states) == {"default", "header"}
    assert set(_component("welcome").states) == {"step_1", "step_2", "step_3", "target", "restart"}


@pytest.mark.parametrize("lang", messages.LANGUAGES)
def test_every_new_example_passes_the_checker(lang: str) -> None:
    for component_id in NEW:
        component = _component(component_id)
        examples = patterns.load_examples(component_id, lang)
        assert set(examples) == set(component.states), (component_id, lang)
        for state in component.states.values():
            problems = patterns.check_example(examples[state.id], state, lang)
            assert problems == [], (component_id, state.id, lang, problems)
            for text in examples[state.id].texts:
                assert find_forbidden_patterns(text, "text") == [], (component_id, text)


# --- fixed texts ----------------------------------------------------------------------------


@pytest.mark.parametrize("lang", messages.LANGUAGES)
def test_fixed_texts_of_the_welcome(lang: str) -> None:
    want = WELCOME[lang]
    assert messages.text("welcome", lang, "progress", step="2", total="3") == want["progress"]
    assert messages.text("welcome", lang, "next") == want["next"]
    assert messages.text("welcome", lang, "skip") == want["skip"]
    assert messages.text("welcome", lang, "restart") == want["restart"]
    for key, title in zip(("modules", "tasks", "settings"), want["steps"], strict=True):
        assert messages.text("welcome", lang, f"landing.{key}") == title


def test_fixed_texts_of_menu_and_count() -> None:
    assert messages.text("patterns", "de", "row_actions") == "Weitere Aktionen"
    assert messages.text("patterns", "en", "row_actions") == "More actions"
    assert messages.text("patterns", "de", "count_open", count="3") == "3 offen"
    assert messages.text("patterns", "en", "count_open", count="3") == "3 open"


def test_welcome_message_files_pass_the_message_check() -> None:
    findings = [f for f in messages.check_message_dir() if f.location.startswith("welcome")]
    assert findings == []


@pytest.mark.parametrize("lang", messages.LANGUAGES)
def test_three_welcome_steps_render_with_progress_title_and_two_forms(lang: str) -> None:
    want = WELCOME[lang]
    examples = patterns.load_examples("welcome", lang)
    for number, title in enumerate(want["steps"], 1):
        example = examples[f"step_{number}"]
        progress = messages.text("welcome", lang, "progress", step=str(number), total="3")
        assert progress in example.visible_text
        assert title in example.visible_text
        forms = [a for t, a in example.elements if t == "form"]
        assert len(forms) == 2
        assert all(
            a.get("method") == "post" and (a.get("action") or "").startswith("/") for a in forms
        )
        buttons = [a for t, a in example.elements if t == "button"]
        assert [b.get("data-pk-variant") for b in buttons] == ["primary", "ghost"]
        assert all(b.get("type") == "submit" for b in buttons)
        assert sum(1 for t, a in example.elements if a.get("name") == "pk_csrf") == 2
    restart = want["restart"]
    assert isinstance(restart, str)
    assert restart in examples["restart"].visible_text


def test_welcome_target_has_the_hook_and_a_focus_ring_only_on_keyboard_focus() -> None:
    for lang in messages.LANGUAGES:
        target = patterns.load_examples("welcome", lang)["target"]
        assert any("data-pk-welcome-target" in a for _, a in target.elements)
    rule = CSS[CSS.index("\n[data-pk-welcome-target]:focus-visible {") :]
    rule = rule[: rule.index("}")]
    assert "outline: var(--pk-focus-ring)" in rule
    assert "outline-offset" in rule


# --- checker ------------------------------------------------------------------------------


def test_checker_rejects_a_badge_without_text() -> None:
    problems = _check(
        "badge",
        "tones",
        "".join(
            f'<span class="pk-badge" data-pk-tone="{t}">{SYMBOL.format("info")}</span>'
            for t in TONES
        ),
    )
    assert any("pk-badge" in p and "text" in p for p in problems), problems


def test_checker_rejects_a_badge_with_an_unknown_tone() -> None:
    problems = _check(
        "badge",
        "tones",
        "".join(f'<span class="pk-badge" data-pk-tone="{t}">Offen</span>' for t in TONES)
        + '<span class="pk-badge" data-pk-tone="pink">Offen</span>',
    )
    assert any("pk-badge" in p and "tone" in p for p in problems), problems


def test_checker_rejects_a_menu_without_a_name() -> None:
    menu = (
        '<details class="pk-menu"><summary class="pk-btn" data-pk-variant="ghost">'
        f"{SYMBOL.format('ellipsis')}</summary>"
        f"{PANEL}</details>"
    )
    problems = _check("menu", "default", menu)
    assert any("pk-menu" in p and "name" in p for p in problems), problems


def test_checker_accepts_a_menu_named_by_aria_label_or_text() -> None:
    for summary in (
        '<summary class="pk-btn" data-pk-icon-only aria-label="Weitere Aktionen">',
        '<summary class="pk-btn">Weitere Aktionen',
    ):
        menu = (
            f'<details class="pk-menu">{summary}{SYMBOL.format("ellipsis")}</summary>'
            f"{PANEL}</details>"
        )
        problems = [p for p in _check("menu", "default", menu) if "pk-menu" in p and "name" in p]
        assert problems == [], summary


@pytest.mark.parametrize("lang", messages.LANGUAGES)
def test_menu_examples_are_named_with_the_fixed_text(lang: str) -> None:
    name = messages.text("patterns", lang, "row_actions")
    for state in ("default", "header"):
        example = patterns.load_examples("menu", lang)[state]
        summaries = [a for t, a in example.elements if t == "summary"]
        assert summaries
        assert all(a.get("aria-label") == name for a in summaries)
        assert ("svg", "data-pk-symbol", "ellipsis") in example.attributes
    default = patterns.load_examples("menu", lang)["default"]
    assert any("data-pk-destructive" in a for t, a in default.elements if t == "button")
    assert any(t == "form" and a.get("method") == "post" for t, a in default.elements)


def test_header_menu_example_has_one_primary_button_beside_the_menu() -> None:
    for lang in messages.LANGUAGES:
        header = patterns.load_examples("menu", lang)["header"]
        primary = [a for t, a in header.elements if a.get("data-pk-variant") == "primary"]
        assert len(primary) == 1


# --- list rows and pattern 9 ------------------------------------------------------------


def _linked_rows(markup: str) -> list[list[tuple[str, dict[str, str | None]]]]:
    rows: list[list[tuple[str, dict[str, str | None]]]] = []
    for chunk in re.split(r'<li class="pk-list-row" data-pk-linked>', markup)[1:]:
        body = chunk.split("</li>", 1)[0]
        rows.append(
            [
                (m.group(1), dict(re.findall(r'\s([a-z-]+)(?:="([^"]*)")?', m.group(2))))
                for m in re.finditer(r"<([a-z0-9]+)([^>]*)>", body)
            ]
        )
    return rows


@pytest.mark.parametrize("lang", messages.LANGUAGES)
def test_a_linked_list_row_has_exactly_one_tab_stop(lang: str) -> None:
    rows = _linked_rows(_example_file("list", lang))
    assert len(rows) >= 2
    for elements in rows:
        focusable = [(t, a) for t, a in elements if t in FOCUSABLE or "tabindex" in a]
        assert len(focusable) == 1, focusable
        assert focusable[0][0] == "a"


@pytest.mark.parametrize("lang", messages.LANGUAGES)
def test_due_dates_in_the_list_show_the_weekday_element_and_equal_the_vectors(lang: str) -> None:
    markup = _example_file("list", lang)
    vector = next(
        v
        for v in FORMATS["vectors"]["moments"]
        if v["kind"] == "due" and v["name"] == f"a8-{lang}-due"
    )
    moment = format_moment(
        datetime.fromisoformat(vector["value"]),
        kind="due",
        lang=lang,
        time_zone=vector["time_zone"],
    )
    assert moment.text == vector["text"]
    assert moment_html(moment) in markup
    due = re.findall(
        r"<span data-pk-weekday>[^<]+</span>,? <time datetime=\"[^\"]+\">[^<]+</time>", markup
    )
    assert due, "no due date with a weekday element in the list example"
    for html in due:
        stamp = re.search(r'datetime="([^"]+)"', html)
        assert stamp is not None
        expected = format_moment(
            datetime.fromisoformat(stamp.group(1)), kind="due", lang=lang, time_zone="Europe/Berlin"
        )
        assert html == moment_html(expected)


def test_list_density_and_hover_rules() -> None:
    for selector in (
        ".pk-list",
        ".pk-list-row",
        ".pk-list-symbol",
        ".pk-list-primary",
        ".pk-list-meta",
        ".pk-list-trail",
        ".pk-badge",
        ".pk-count",
        ".pk-dl",
        ".pk-menu",
        ".pk-menu-panel",
        ".pk-menu-item",
        ".pk-welcome",
    ):
        assert f"\n{selector} {{" in CSS, selector
    assert '.pk-list[data-pk-density="compact"]' in CSS
    assert "var(--pk-color-surface-hover)" in CSS[CSS.index("\n.pk-list-row") :]
    primary = CSS[CSS.index("\n.pk-list-primary {") :]
    assert "font-weight: 600" in primary[: primary.index("}")]
    count = CSS[CSS.index("\n.pk-count {") :]
    assert "tabular-nums" in count[: count.index("}")]
    panel = CSS[CSS.index("\n.pk-menu-panel {") :]
    panel = panel[: panel.index("}")]
    for declaration in (
        "background: var(--pk-color-surface-raised)",
        "box-shadow: var(--pk-shadow-md)",
        "border-radius: var(--pk-radius-box)",
        "min-width: 12rem",
    ):
        assert declaration in panel, declaration
    destructive = CSS[CSS.index("\n.pk-menu-item[data-pk-destructive] {") :]
    assert "var(--pk-color-error)" in destructive[: destructive.index("}")]
    dl = CSS[CSS.index("@container (min-width: 32rem)") :]
    assert ".pk-dl" in dl


def test_badge_tones_use_the_subtle_surfaces() -> None:
    for tone in ("info", "success", "warning", "error"):
        rule = CSS[CSS.index(f'\n.pk-badge[data-pk-tone="{tone}"] {{') :]
        assert f"var(--pk-color-{tone}-subtle)" in rule[: rule.index("}")], tone


def test_reduced_motion_covers_the_new_moving_rules() -> None:
    reduced = CSS[CSS.rindex("@media (prefers-reduced-motion: reduce)") :]
    for selector in (".pk-list-row", ".pk-menu-item", "[data-pk-welcome-target]"):
        assert selector in reduced, selector


def test_contrast_of_the_new_pairs_passes() -> None:
    pairs = load_pairs(REPO_ROOT / "tokens" / "contrast-pairs.yaml")
    covered = {(p.fg, p.bg, p.kind) for p in pairs}
    for pair in (
        ("text-muted", "surface-hover", "text"),
        ("error", "surface-raised", "text"),
        ("text", "nav-active-bg", "text"),
    ):
        assert pair in covered, pair
    failed = [
        r
        for r in check_contrast(load_tokens(REPO_ROOT / "tokens" / "papaia.tokens.json"), pairs)
        if not r.ok
    ]
    assert failed == []


# --- shell.js -----------------------------------------------------------------------------


def test_shell_js_enhances_the_actions_menu() -> None:
    assert "details.pk-menu" in SHELL_JS


# --- page header: one primary button, the rest in "Weitere Aktionen" (oberfl 2.1) -----------


def _reference() -> dict[str, Any]:
    path = contract_dir() / "shell" / "inputs" / "rs-anna-de-light.json"
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def test_page_header_offers_one_primary_button_and_the_rest_in_the_menu() -> None:
    header = parse(render_shell(parse_shell_input(_reference()))).find(zone("page-header"))
    actions = header.find(attr("class", "pk-actions"))
    assert len(actions.find_all(attr("data-pk-variant", "primary"))) == 1
    menu = actions.find(attr("class", "pk-menu"))
    assert menu.tag == "details"
    summary = menu.find(attr("aria-label", "Weitere Aktionen"))
    assert summary.tag == "summary"
    items = menu.find_all(attr("class", "pk-menu-item"))
    assert len(items) == len(_reference()["page"]["more_actions"])
    forms = menu.find_all(attr("method", "post"))
    assert forms
    for form in forms:
        assert form.find(attr("name", "pk_csrf")).attrs["value"] == "csrf-reference-input-0001"
    assert menu.find_all(attr("data-pk-destructive"))


def test_page_header_menu_is_rendered_in_english() -> None:
    doc = _reference()
    doc["locale"] = "en"
    header = parse(render_shell(parse_shell_input(doc))).find(zone("page-header"))
    assert (
        header.find(attr("class", "pk-menu")).find(attr("aria-label", "More actions")).tag
        == "summary"
    )


def test_page_header_without_more_actions_has_no_menu() -> None:
    doc = _reference()
    del doc["page"]["more_actions"]
    html = render_shell(parse_shell_input(doc))
    assert 'class="pk-menu"' not in html


@pytest.mark.parametrize(
    "items",
    [
        [],
        [{"label": "Export", "href": "javascript:alert(1)"}],
        [{"label": "Export", "href": "//evil.example/x"}],
        [{"label": "Export", "href": "/export", "colour": "red"}],
        [{"label": "", "href": "/export"}],
        [{"label": "Export", "href": "/export", "post": "yes"}],
        [{"label": "Export", "href": "/export"}] * 9,
    ],
)
def test_more_actions_are_validated(items: list[dict[str, Any]]) -> None:
    doc = copy.deepcopy(_reference())
    doc["page"]["more_actions"] = items
    with pytest.raises(ShellInputError):
        parse_shell_input(doc)


# --- fixture page ---------------------------------------------------------------------------


@pytest.mark.parametrize("lang", messages.LANGUAGES)
def test_components_page_holds_the_new_examples(lang: str) -> None:
    page = components_page(lang=lang, theme="light")
    for component_id in NEW:
        assert f'data-pk-component="{component_id}"' in page
    ids = re.findall(r'\sid="([^"]+)"', page)
    assert len(set(ids)) == len(ids)
