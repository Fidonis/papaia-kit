"""Split view, side panel and composer (components side_panel and composer).

Markup contract in ``contract/patterns/`` (``patterns.yaml``, ``README.md``), the
classes in ``tokens/patterns.css``, the fixed texts in
``contract/messages/patterns.<lang>.yaml`` and the macros ``split``, ``split_main``,
``side_panel`` and ``composer``. The browser half (widths at 2560, 1440 and 390 px,
the composer in a narrow panel) lives in ``js/test-browser/side-panel.browser.ts``.
"""

from __future__ import annotations

import re
from typing import Any

import jinja2
import pytest

from papaia_kit import contract_dir
from papaia_kit.errors import find_forbidden_patterns
from papaia_kit.ui import extend_environment, messages, patterns
from papaia_kit.ui.macros import MacroError
from tests.conftest import REPO_ROOT
from tests.shell_dom import Element, parse

CSS = (REPO_ROOT / "dist" / "css" / "patterns.css").read_text(encoding="utf-8")
NEW = ("side_panel", "composer")


def _component(component_id: str) -> patterns.Component:
    return next(c for c in patterns.load_components() if c.id == component_id)


def _render(source: str, lang: str = "de", **values: Any) -> str:
    env = jinja2.Environment(autoescape=True, undefined=jinja2.StrictUndefined)
    extend_environment(env)
    head = '{% import "pk/components.html" as pk with context %}'
    return env.from_string(head + source).render(pk_lang=lang, pk_csrf="t0ken", **values)


def _blocks(selector: str) -> list[str]:
    """Every declaration block of patterns.css whose selector list holds ``selector``."""
    css = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    found = []
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        if selector in [s.strip() for s in match.group(1).split(",")]:
            found.append(match.group(2))
    return found


def _all(root: Element, tag: str) -> list[Element]:
    found = [root] if root.tag == tag else []
    for child in root.children:
        if isinstance(child, Element):
            found.extend(_all(child, tag))
    return found


SPLIT = """{% call pk.split(side=side, area=area) -%}
{% call pk.split_main() %}<p>View</p>{% endcall %}
{% call pk.side_panel("conv", title, symbol="messages-square", foot=foot) %}<p>Body</p>{% endcall %}
{%- endcall %}"""


# --- contract -------------------------------------------------------------------------------


def test_both_components_are_described() -> None:
    ids = [c.id for c in patterns.load_components()]
    assert ids[-2:] == list(NEW)
    readme = (contract_dir() / "patterns" / "README.md").read_text(encoding="utf-8")
    for component_id in NEW:
        assert f"## Component: {component_id}" in readme


def test_states() -> None:
    assert set(_component("side_panel").states) == {"auto", "open", "closed"}
    assert set(_component("composer").states) == {"default", "busy"}


@pytest.mark.parametrize("lang", messages.LANGUAGES)
def test_every_example_passes_the_checker(lang: str) -> None:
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


def test_fixed_texts() -> None:
    want = {
        "de": ("Gespräch schließen", "Breite von Gespräch", "Senden", "Anhalten"),
        "en": ("Close Conversation", "Width of Conversation", "Send", "Stop"),
    }
    for lang, (close, resize, send, stop) in want.items():
        title = "Gespräch" if lang == "de" else "Conversation"
        assert messages.text("patterns", lang, "side_panel_close", label=title) == close
        assert messages.text("patterns", lang, "side_panel_resize", label=title) == resize
        assert messages.text("patterns", lang, "composer_send") == send
        assert messages.text("patterns", lang, "composer_stop") == stop
        assert messages.text("patterns", lang, "composer_hint")


# --- macros ---------------------------------------------------------------------------------


@pytest.mark.parametrize("lang", messages.LANGUAGES)
def test_split_holds_view_panel_and_launcher_in_this_order(lang: str) -> None:
    html = _render(SPLIT, lang, side="auto", area="analysis", title="Sales", foot=None)
    root = parse(html)
    (split,) = [e for e in _all(root, "div") if "pk-split" in (e.attrs.get("class") or "").split()]
    assert split.attrs["data-pk-side"] == "auto"
    assert split.attrs["data-pk-area"] == "analysis"
    kids = [c for c in split.children if isinstance(c, Element)]
    assert [c.tag for c in kids] == ["div", "section", "button"]
    view, panel, launcher = kids
    assert view.attrs["class"] == "pk-split-main"
    assert panel.attrs["id"] == "conv"
    assert panel.attrs["aria-labelledby"] == "conv-title"
    first = next(c for c in panel.children if isinstance(c, Element))
    assert first.attrs["role"] == "separator"
    assert first.attrs["aria-controls"] == "conv"
    assert launcher.attrs["aria-controls"] == "conv"
    assert launcher.attrs["aria-expanded"] == "false"
    assert "data-pk-side-open" in launcher.attrs
    close = messages.text("patterns", lang, "side_panel_close", label="Sales")
    assert f'aria-label="{close}"' in html
    assert "pk-side-panel-foot" not in html


def test_panel_foot_takes_a_composer() -> None:
    source = '{% set foot = pk.composer("/c/7/messages", "Message", "conv-text") %}' + SPLIT
    html = _render(source, "en", side="closed", area=None, title="Sales")
    assert '<div class="pk-side-panel-foot"><form class="pk-composer"' in html
    assert 'data-pk-side="closed"' in html
    assert "data-pk-area" not in html


@pytest.mark.parametrize(
    ("source", "values"),
    [
        (SPLIT, {"side": "half", "area": None, "title": "Sales", "foot": None}),
        (SPLIT, {"side": "auto", "area": "two words", "title": "Sales", "foot": None}),
        (SPLIT, {"side": "auto", "area": None, "title": "", "foot": None}),
        ('{{ pk.composer("javascript:alert(1)", "Message", "c1") }}', {}),
        ('{{ pk.composer("/m", "", "c1") }}', {}),
        ('{{ pk.composer("/m", "Message", "c1", busy="yes") }}', {}),
        ('{{ pk.composer("/m", "Message", "c1", name="a b") }}', {}),
    ],
)
def test_bad_arguments_raise(source: str, values: dict[str, Any]) -> None:
    with pytest.raises(MacroError):
        _render(source, **values)


def test_composer_busy_shows_stop_instead_of_send() -> None:
    idle = _render('{{ pk.composer("/m", "Message", "c1") }}', "en")
    busy = _render('{{ pk.composer("/m", "Message", "c1", busy=true) }}', "en")
    assert "data-pk-composer-send" in idle and "data-pk-composer-stop" not in idle
    assert "data-pk-composer-stop" in busy and "data-pk-composer-send" not in busy
    assert 'type="submit"' in idle
    assert '<input type="hidden" name="pk_csrf" value="t0ken">' in idle


def test_composer_without_send_on_enter_has_no_hint() -> None:
    html = _render('{{ pk.composer("/m", "Message", "c1", send_on_enter=false) }}', "en")
    assert "data-pk-send-on-enter" not in html
    assert "aria-describedby" not in html
    assert messages.text("patterns", "en", "composer_hint") not in html


# --- stylesheet -----------------------------------------------------------------------------


def test_panel_width_grows_with_the_split_within_bounds() -> None:
    wide = CSS[CSS.index("/* From 48rem both stand side by side") :]
    (columns,) = [b for b in _blocks('.pk-split:not([data-pk-side="closed"])') if "grid" in b]
    assert "min(var(--pk-side-w, clamp(26rem, 32%, 40rem)), 60%)" in columns
    assert wide.index("@media (min-width: 48rem)") < wide.index("grid-template-columns")


def test_split_fills_the_height_below_the_page_header() -> None:
    (split,) = [b for b in _blocks(".pk-split") if "display: grid" in b]
    assert "var(--pk-page-header-height, var(--pk-space-24))" in split
    for selector in (".pk-split-main", ".pk-side-panel-body"):
        assert any("overflow: auto" in b for b in _blocks(selector)), selector


def test_controls_that_need_the_script_hide_without_it() -> None:
    rule = ":root:not([data-pk-side-panel]) :is(.pk-side-launcher, [data-pk-side-close]) {\n"
    assert rule + "  display: none;\n}" in CSS


def test_composer_field_takes_the_whole_width() -> None:
    (form,) = _blocks(".pk-composer")
    assert "flex-direction: column" in form
    (field,) = _blocks(".pk-composer textarea")
    for declaration in ("inline-size: 100%", "max-inline-size: none", "resize: none"):
        assert declaration in field, declaration


def test_no_new_rule_lowers_opacity_or_uses_literal_colours() -> None:
    start = CSS.index("/* Split view, side panel and composer")
    part = CSS[start : CSS.index("/* Reduced motion")]
    assert "opacity" not in part
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?|oklch)\(", part)
    assert not re.search(r"border-radius:\s*[0-9]", part)
