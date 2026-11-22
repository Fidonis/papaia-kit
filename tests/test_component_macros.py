"""Jinja2 macros of the patterns and components (KIT-051).

``pk/components.html`` renders every pattern of ``contract/patterns/README.md``
and every component of KIT-047 to KIT-050. Golden test: the calls in
``tests/fixtures/macros/<id>.html`` (one macro per state) render, after the
normalisation of ``contract/shell/normalize.md``, exactly the state's section
of ``contract/patterns/examples/<id>.<lang>.html``.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from typing import Any

import jinja2
import pytest
from markupsafe import Markup

from papaia_kit import contract_dir
from papaia_kit.ui import extend_environment
from papaia_kit.ui import macros as ui_macros
from papaia_kit.ui.messages import LANGUAGES
from papaia_kit.ui.patterns import load_components, load_examples, load_patterns
from papaia_kit.ui.shell_normalize import normalize_shell
from tests.conftest import REPO_ROOT

FIXTURES = Path(__file__).parent / "fixtures" / "macros"
EXAMPLES = contract_dir() / "patterns" / "examples"
PATTERNS_CSS = REPO_ROOT / "tokens" / "patterns.css"
CLASSES_TS = REPO_ROOT / "js" / "src" / "classes.ts"
TS_CLASSES_TOOL = REPO_ROOT / "tools" / "ts_classes.py"
KIT_SPRITE = "/_kit/{kit}/icons/sprite.svg"
SCRIPT = "<script>alert(1)</script>"
FIELD_TYPES = ("text", "email", "search", "number", "date", "time", "select", "textarea")
OPTIONS = [{"value": "a", "label": "A"}, {"value": "b", "label": "B"}]


@jinja2.pass_context
def _pick(context: Any, de: str, en: str) -> str:
    return de if context["pk_lang"] == "de" else en


def _env(sprite: str | None = None) -> jinja2.Environment:
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(FIXTURES),
        autoescape=True,
        undefined=jinja2.StrictUndefined,
    )
    if sprite is None:
        extend_environment(env)
    else:
        extend_environment(env, sprite=sprite)
    env.globals["L"] = _pick
    return env


def _render(source: str, lang: str = "de", env: jinja2.Environment | None = None,
            **values: Any) -> str:  # fmt: skip
    env = env or _env()
    head = '{% import "pk/components.html" as pk with context %}'
    return env.from_string(head + source).render(pk_lang=lang, pk_csrf="t0ken", **values)


def _sections(path: Path) -> dict[str, str]:
    """Normalised inner markup of every ``section[data-pk-example]`` of an example file."""
    lines = normalize_shell(path.read_text(encoding="utf-8")).splitlines()
    found: dict[str, str] = {}
    state: str | None = None
    depth = 0
    body: list[str] = []
    for line in lines:
        if state is None:
            match = re.fullmatch(r'<section data-pk-example="([a-z_0-9]+)">', line)
            if match:
                state, depth, body = match.group(1), 1, []
            continue
        if line.startswith("<section"):
            depth += 1
        elif line == "</section>":
            depth -= 1
            if depth == 0:
                found[state] = "\n".join(body) + "\n"
                state = None
                continue
        body.append(line)
    return found


def _cases() -> list[tuple[str, str, str]]:
    ids = [p.id for p in load_patterns()] + [c.id for c in load_components()]
    return [
        (example_id, state, lang)
        for example_id in ids
        for lang in LANGUAGES
        for state in load_examples(example_id, lang)
    ]


def _golden(example_id: str, state: str, lang: str) -> str:
    example = EXAMPLES / f"{example_id}.{lang}.html"
    sprite = None if KIT_SPRITE in example.read_text(encoding="utf-8") else ""
    env = _env(sprite)
    module = env.get_template(f"{example_id}.html").make_module(
        {"pk_lang": lang, "pk_csrf": "t0ken"}
    )
    return str(getattr(module, state)())


# --- golden output ---------------------------------------------------------------------


def test_every_pattern_and_component_has_a_fixture() -> None:
    ids = {p.id for p in load_patterns()} | {c.id for c in load_components()}
    assert {p.stem for p in FIXTURES.glob("*.html")} == ids


@pytest.mark.parametrize(("example_id", "state", "lang"), _cases())
def test_macro_output_equals_the_contract_example(example_id: str, state: str, lang: str) -> None:
    expected = _sections(EXAMPLES / f"{example_id}.{lang}.html")[state]
    assert normalize_shell(_golden(example_id, state, lang)) == expected


@pytest.mark.parametrize(("example_id", "state", "lang"), _cases())
def test_no_inline_script_or_style(example_id: str, state: str, lang: str) -> None:
    html = _golden(example_id, state, lang)
    assert not re.search(r"<script|<style|\sstyle=|\son[a-z]+=|javascript:", html, re.I)


# --- arguments --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "call",
    [
        'pk.button("Save", colour="red")',
        'pk.field("text", "title", "Title", placeholder="x")',
        'pk.badge("Draft", shade="neutral")',
        'pk.card("Sales", "c1", style="x")',
        'pk.menu([], onclick="x")',
        'pk.list_row("Row", script="x")',
        'pk.toast("Saved", colour="x")',
        'pk.datetime("2026-03-07T14:05:00+01:00", kind="due", time_zone="UTC", fmt="x")',
    ],
)
def test_unknown_argument_raises(call: str) -> None:
    with pytest.raises(TypeError):
        _render("{{ " + call + " }}")


@pytest.mark.parametrize(
    "call",
    [
        'pk.button("Save", variant="loud")',
        'pk.button("Save", href="javascript:alert(1)")',
        'pk.button("Save", disabled=true)',
        'pk.field("password", "secret", "Secret")',
        'pk.field("select", "s", "S")',
        'pk.field("text", "bad name!", "Title")',
        'pk.badge("Draft", tone="purple")',
        'pk.badge("")',
        'pk.icon("no-such-symbol")',
        'pk.tiles([{"state": "gone", "name": "Data", "symbol": "data"}])',
        'pk.error_message("not a reference!")',
        'pk.error_message("c7a1e2", text={"what": "W.", "todo": "T.", "consequence": "free text"})',
        'pk.datetime("2026-03-07T14:05:00", kind="due", time_zone="UTC")',
        'pk.datetime("2026-03-07T14:05:00+01:00", kind="birthday", time_zone="UTC")',
        'pk.loading("sleepy")',
        'pk.section("T", "1 bad id")',
    ],
)
def test_invalid_value_raises(call: str) -> None:
    with pytest.raises(ui_macros.MacroError):
        _render("{{ " + call + " }}")


def test_language_comes_from_the_page() -> None:
    assert "Abbrechen" in _render("{{ pk.form_actions('Speichern', cancel_href='..') }}", "de")
    assert "Cancel" in _render("{{ pk.form_actions('Save', cancel_href='..') }}", "en")
    with pytest.raises(ui_macros.MacroError):
        _render("{{ pk.form_actions('Save', cancel_href='..') }}", "fr")


def test_missing_page_language_raises() -> None:
    env = _env()
    template = env.from_string(
        '{% import "pk/components.html" as pk %}{{ pk.form_actions("Save", cancel_href="..") }}'
    )
    with pytest.raises((ui_macros.MacroError, jinja2.UndefinedError)):
        template.render()


# --- escaping ---------------------------------------------------------------------------


@pytest.mark.parametrize("field_type", FIELD_TYPES)
def test_script_in_label_value_hint_and_error_is_escaped(field_type: str) -> None:
    html = _render(
        "{{ pk.field(t, 'f', s, value=s, hint=s, error=s, options=o) }}",
        t=field_type,
        s=SCRIPT,
        o=[{"value": SCRIPT, "label": SCRIPT}] if field_type == "select" else None,
    )
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_script_in_texts_of_other_macros_is_escaped() -> None:
    calls = [
        "pk.button(s)",
        "pk.badge(s)",
        "pk.alert(s)",
        "pk.toast(s)",
        "pk.empty(s)",
        "pk.lead(s)",
        "pk.dl([(s, s)])",
        "pk.card(s, 'c1', foot=s)",
        "pk.section(s, 's1', description=s)",
        "pk.list_row(s, meta=s)",
        "pk.confirm_dialog(s, s, s)",
        "pk.destructive_dialog(object=s)",
        "pk.menu([{'label': s, 'href': '/x'}])",
        "pk.welcome(1, 2, s, s, 'w1')",
        "pk.tiles([{'state': 'stopped', 'name': s, 'symbol': 'data'}])",
    ]
    for call in calls:
        html = _render("{{ " + call + " }}", s=SCRIPT)
        assert "<script>" not in html, call
        assert "&lt;script&gt;" in html, call


# --- forms (PLT-61-A9) ------------------------------------------------------------------


def _attrs(html: str, tag: str) -> list[str]:
    return re.findall(rf"<{tag}\b[^>]*>", html)


@pytest.mark.parametrize("field_type", FIELD_TYPES)
@pytest.mark.parametrize("lang", LANGUAGES)
def test_required_field_is_marked_three_ways(field_type: str, lang: str) -> None:
    html = _render(
        "{{ pk.field(t, 'f', 'Name', required=true, options=o) }}",
        lang,
        t=field_type,
        o=OPTIONS if field_type == "select" else None,
    )
    control = {"select": "select", "textarea": "textarea"}.get(field_type, "input")
    (tag,) = _attrs(html, control)
    assert " required" in tag
    assert 'aria-required="true"' in tag
    assert ("Name (Pflicht)" if lang == "de" else "Name (required)") in html
    assert '<label for="f">' in html


@pytest.mark.parametrize("field_type", (*FIELD_TYPES, "checkbox"))
def test_error_is_linked_by_aria_describedby(field_type: str) -> None:
    html = _render(
        "{{ pk.field(t, 'f', 'Name', hint='Hint', error='Wrong.', options=o) }}",
        t=field_type,
        o=OPTIONS if field_type == "select" else None,
    )
    control = {"select": "select", "textarea": "textarea"}.get(field_type, "input")
    (tag,) = _attrs(html, control)
    assert 'aria-invalid="true"' in tag
    described = re.search(r'aria-describedby="([^"]+)"', tag)
    assert described is not None
    assert described.group(1).split() == ["f-error", "f-hint"]
    assert '<p id="f-error" class="pk-field-error">Wrong.</p>' in html
    assert '<p id="f-hint">Hint</p>' in html


@pytest.mark.parametrize(
    ("group", "control"), [("checkbox_group", "checkbox"), ("radio_group", "radio")]
)
def test_groups_sit_in_a_fieldset_with_legend(group: str, control: str) -> None:
    html = _render(
        "{{ pk.field(t, 'g', 'Channel', options=o, value=['b'], required=true,"
        " error='Pick one.') }}",
        t=group,
        o=OPTIONS,
    )
    assert html.count("<fieldset") == 1
    assert "<legend>Channel (Pflicht)</legend>" in html
    fieldset = _attrs(html, "fieldset")[0]
    assert 'aria-describedby="g-error"' in fieldset
    inputs = _attrs(html, "input")
    assert len(inputs) == len(OPTIONS)
    assert all(f'type="{control}"' in i and 'name="g"' in i for i in inputs)
    assert sum(" checked" in i for i in inputs) == 1
    assert '<label for="g-1">' in html and '<label for="g-2">' in html
    if control == "radio":
        assert 'role="radiogroup"' in fieldset and 'aria-required="true"' in fieldset
        assert all(" required" in i for i in inputs)


def test_single_checkbox_and_radio() -> None:
    html = _render("{{ pk.field('checkbox', 'agree', 'I agree', required=true, checked=true) }}")
    (tag,) = _attrs(html, "input")
    assert 'type="checkbox"' in tag and " checked" in tag and " required" in tag
    assert "I agree (Pflicht)" in html
    html = _render("{{ pk.field('radio', 'pick', 'Pick', value='x') }}")
    assert 'type="radio"' in _attrs(html, "input")[0]


def test_select_marks_the_chosen_option() -> None:
    html = _render("{{ pk.field('select', 's', 'S', options=o, value='b') }}", o=OPTIONS)
    assert '<option value="b" selected>B</option>' in html
    assert '<option value="a">A</option>' in html


def test_disabled_button_says_why() -> None:
    html = _render("{{ pk.button('Send', id='send', disabled=true, reason='Nothing to send.') }}")
    (tag,) = _attrs(html, "button")
    assert 'aria-disabled="true"' in tag and 'aria-describedby="send-reason"' in tag
    assert '<span id="send-reason">Nothing to send.</span>' in html


# --- environment ------------------------------------------------------------------------


def test_extend_environment_keeps_the_module_loader_first() -> None:
    env = jinja2.Environment(
        loader=jinja2.DictLoader({"pk/components.html": "own"}), autoescape=True
    )
    extend_environment(env)
    assert env.get_template("pk/components.html").render() == "own"
    assert "pk_text" in env.globals


def test_extend_environment_requires_autoescape() -> None:
    with pytest.raises(ui_macros.MacroError):
        extend_environment(jinja2.Environment(autoescape=False))  # noqa: S701 - the case under test


def test_pk_text_is_a_fixed_text_of_the_page_language() -> None:
    html = _render('{{ pk_text("patterns", "count_open", count="3") }}', "en")
    assert html == "3 open"
    assert isinstance(Markup.escape(html), Markup)


# --- class contract for the React consoles ----------------------------------------------


def _css_classes() -> set[str]:
    return set(re.findall(r"\.(pk-[a-z0-9-]+)", PATTERNS_CSS.read_text(encoding="utf-8")))


def _ts_classes() -> set[str]:
    return set(re.findall(r':\s*"(pk-[a-z0-9-]+)"', CLASSES_TS.read_text(encoding="utf-8")))


def test_every_pattern_class_is_in_the_typescript_constants_and_vice_versa() -> None:
    assert _css_classes() == _ts_classes()


def test_typescript_constants_are_generated_from_the_stylesheet() -> None:
    spec = importlib.util.spec_from_file_location("kit_ts_classes", TS_CLASSES_TOOL)
    assert spec is not None and spec.loader is not None
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    expected = tool.render_classes(PATTERNS_CSS.read_text(encoding="utf-8"))
    assert CLASSES_TS.read_text(encoding="utf-8") == expected


def test_readme_maps_every_pattern_and_component_to_its_macro() -> None:
    readme = (contract_dir() / "patterns" / "README.md").read_text(encoding="utf-8")
    table = readme.split("## Macros", 1)[1]
    for pattern in load_patterns():
        assert f"| {pattern.number} {pattern.id} |" in table
    for component in load_components():
        assert f"| {component.id} |" in table
