"""Layout fixes: description lists in narrow containers, the unavailable card,
the welcome target, the sidebar column and the page column (oberflaeche 2.6,
3.5, 3.8).

The browser half (computed widths at 1440 and 390 px, the design checks
``narrow-text`` and ``outline``) lives in ``js/test-browser/design.browser.ts``.
"""

from __future__ import annotations

import re

from jinja2 import Template

from papaia_kit.ui.composed import composed_page
from papaia_kit.ui.specimen import REFERENCE_CSRF, reference_environment
from tests.conftest import REPO_ROOT
from tests.shell_dom import Element, parse

PATTERNS = (REPO_ROOT / "dist" / "css" / "patterns.css").read_text(encoding="utf-8")
SHELL = (REPO_ROOT / "dist" / "css" / "shell.css").read_text(encoding="utf-8")


def _render(source: str, **context: object) -> Element:
    env = reference_environment()
    template: Template = env.from_string(
        '{% import "pk/components.html" as pk with context %}' + source
    )
    return parse(template.render(pk_lang="de", pk_csrf=REFERENCE_CSRF, **context))


def _blocks(css: str, selector: str) -> list[str]:
    """Every declaration block whose selector list contains ``selector`` exactly."""
    found = []
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        selectors = [s.strip() for s in match.group(1).split(",")]
        if selector in selectors:
            found.append(match.group(2))
    return found


def _classes(element: Element) -> set[str]:
    return set((element.attrs.get("class") or "").split())


# --- description list -------------------------------------------------------------------


def test_description_list_layout_follows_its_own_width_not_the_viewport() -> None:
    """A dl in a 300 px card stacks even on a 1440 px screen (MEB-028 "Meine Daten")."""
    (dl,) = _blocks(PATTERNS, ".pk-dl")
    assert "container-type: inline-size" in dl
    # No viewport query decides the columns of a description list any more.
    for media in re.finditer(r"@media[^{]*\{((?:[^{}]*\{[^{}]*\})*)\s*\}", PATTERNS):
        assert ".pk-dl" not in media.group(1), media.group(0)[:80]
    container = PATTERNS[PATTERNS.index("@container") :]
    assert re.match(r"@container \(min-width: 32rem\)", container)
    wide = container[: container.index("\n}\n")]
    assert ".pk-dl > dt" in wide and ".pk-dl > dd" in wide


def test_description_list_stacks_term_above_value_by_default() -> None:
    (items,) = _blocks(PATTERNS, ".pk-dl > *")
    assert "grid-column: 1 / -1" in items


# --- card ---------------------------------------------------------------------------------


def test_unavailable_card_states_its_state_before_the_body() -> None:
    root = _render(
        '{% call pk.card("Dokumente", "c-docs", unavailable=true) %}<p>Folge.</p>{% endcall %}'
    )
    (card,) = root.find_all(lambda e: "pk-card" in _classes(e))
    parts = {"pk-card-head", "pk-card-status", "pk-card-body"}
    order = [c for c in card.children if isinstance(c, Element) and _classes(c) & parts]
    assert [sorted(_classes(c))[0] for c in order] == [
        "pk-card-head",
        "pk-card-status",
        "pk-card-body",
    ]


# --- welcome target -----------------------------------------------------------------------


def test_welcome_target_has_the_head_of_a_section_and_an_optional_count() -> None:
    root = _render(
        '{% call pk.welcome_target("Meine Aufgaben", "tasks", count=2) %}<p>x</p>{% endcall %}'
    )
    (section,) = root.find_all(lambda e: "data-pk-welcome-target" in e.attrs)
    head = section.find(lambda e: "pk-section-head" in _classes(e))
    assert head.find(lambda e: e.tag == "h2").attrs["id"] == "tasks"
    assert len(head.find_all(lambda e: "pk-section-count" in _classes(e))) == 1
    plain = _render('{% call pk.welcome_target("Module", "modules") %}<p>x</p>{% endcall %}')
    assert plain.find_all(lambda e: "pk-section-head" in _classes(e))
    assert not plain.find_all(lambda e: "pk-section-count" in _classes(e))


def test_welcome_target_has_no_outline_at_rest_only_on_keyboard_focus() -> None:
    for block in _blocks(PATTERNS, "[data-pk-welcome-target]"):
        assert "outline" not in block
    (focus,) = _blocks(PATTERNS, "[data-pk-welcome-target]:focus-visible")
    assert "outline: var(--pk-focus-ring)" in focus
    (focus_off,) = _blocks(PATTERNS, "[data-pk-welcome-target]:focus:not(:focus-visible)")
    assert "outline: none" in focus_off


# --- sidebar column -----------------------------------------------------------------------


def test_sidebar_surface_spans_the_whole_page_height() -> None:
    """The sidebar is sticky and as tall as the viewport; its column carries the surface."""
    wide = SHELL[SHELL.index("@media (min-width: 1024px)") :]
    (column,) = _blocks(wide, ".pk-shell::before")
    for declaration in (
        "grid-column: 1",
        "grid-row: 1",
        "background: var(--pk-color-surface-raised)",
        "border-right: 1px solid var(--pk-color-border)",
    ):
        assert declaration in column, declaration
    sidebar = "".join(_blocks(wide, ".pk-sidebar"))
    assert "grid-column: 1" in sidebar and "grid-row: 1" in sidebar
    content = "".join(_blocks(wide, ".pk-content"))
    assert "grid-column: 2" in content and "grid-row: 1" in content


# --- page column -------------------------------------------------------------------------


def test_page_column_is_centred_above_the_width_cap() -> None:
    """Above the cap the page header row, the notice and main stand in one centred column.

    The header pads its inner row from outside, main pads inside its border box: the
    row is narrower by the padding of main, so both start and end at the same place.
    """
    (inner,) = [b for b in _blocks(SHELL, ".pk-page-header-inner") if "margin-inline" in b]
    assert "max-width: calc(var(--pk-content-max) - 2 * var(--pk-space-4))" in inner
    assert "margin-inline: auto" in inner
    for selector in ("#pk-main", ".pk-notice"):
        (block,) = [b for b in _blocks(SHELL, selector) if "max-width" in b]
        for declaration in (
            "box-sizing: border-box",
            "max-width: var(--pk-content-max)",
            "margin-inline: auto",
        ):
            assert declaration in block, (selector, declaration)
    wide = SHELL[SHELL.index("@media (min-width: 1024px)") :]
    (wide_inner,) = _blocks(wide, ".pk-page-header-inner")
    assert "max-width: calc(var(--pk-content-max) - 2 * var(--pk-space-8))" in wide_inner
    # The paddings the calculation relies on.
    header = "".join(_blocks(wide, ".pk-page-header"))
    assert "padding: var(--pk-space-5) var(--pk-space-8)" in header
    assert "padding: var(--pk-space-6) var(--pk-space-8)" in "".join(_blocks(wide, "#pk-main"))


# --- composed page "data" -----------------------------------------------------------------


def test_composed_data_page_has_module_cards_with_category_lists() -> None:
    page = composed_page("data", lang="de", theme="light")
    main = parse(page.split("\n", 1)[1]).find(lambda e: e.tag == "main")
    cards = main.find_all(lambda e: "pk-card" in _classes(e))
    assert len(cards) >= 3  # noqa: PLR2004
    assert any(c.attrs.get("data-pk-state") == "unavailable" for c in cards)
    lists = main.find_all(lambda e: "pk-dl" in _classes(e))
    assert len(lists) >= 3  # noqa: PLR2004
    # Realistic values: whole sentences, not single words.
    values = [
        " ".join(dd.text().split()) for dl in lists for dd in dl.find_all(lambda e: e.tag == "dd")
    ]
    assert max(len(v) for v in values) > 60  # noqa: PLR2004
