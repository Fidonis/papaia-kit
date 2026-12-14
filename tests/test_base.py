"""Base layer for content elements and form controls (KIT-047, oberflaeche 3.1, 3.2, 3.5, 5).

The browser half (computed styles of the fixture page in both themes, no
browser default left, button rows, 390 px) lives in
``js/test-browser/base.browser.ts``; this file covers the contract, the
generated files and the token side.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

from papaia_kit import contract_dir, tokens_dir
from papaia_kit.cli import main
from papaia_kit.ui.base import (
    BASE_INPUT_TYPES,
    BaseError,
    base_body,
    base_page,
    check_base_markup,
    expected_values,
    load_base,
    parse_base,
)
from papaia_kit.ui.tokens import (
    DERIVED_ROLES,
    TokenError,
    check_contrast,
    load_pairs,
    load_tokens,
    oklch,
    parse_tokens,
)
from tests.conftest import REPO_ROOT

TOKENS = tokens_dir() / "papaia.tokens.json"
PAIRS = tokens_dir() / "contrast-pairs.yaml"
CONTRACT = contract_dir()
DIST = REPO_ROOT / "dist"
SNAPSHOT = REPO_ROOT / "tests" / "fixtures" / "tokens" / "variables-manager.json"
SCOPE = ":where(.pk-body #pk-main, dialog.pk-dialog)"
DIALOG_SCOPE = ":where(dialog.pk-dialog)"
MEASURED = ":is(p, dl, blockquote, ul:not([class]), ol:not([class]))"
NEW_VARIABLES = {
    "--pk-color-primary-hover",
    "--pk-color-primary-active",
    "--pk-color-error-hover",
    "--pk-color-surface-hover",
    "--pk-color-disabled-bg",
    "--pk-color-disabled-fg",
    "--pk-color-surface-sunken",  # KIT-048
    "--pk-measure",
    "--pk-field-max",
    "--pk-field-max-wide",
}


def _load_build() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "kit_build_base", REPO_ROOT / "tools" / "build.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["kit_build_base"] = module
    spec.loader.exec_module(module)
    return module


# --- layer order and scope ----------------------------------------------------------


def test_layer_order_puts_base_between_tokens_and_shell() -> None:
    css = (DIST / "css" / "papaia-kit.css").read_text(encoding="utf-8")
    body = [line for line in css.splitlines() if line and not line.startswith(("/*", " *"))]
    assert body[0] == "@layer pk.tokens, pk.base, pk.shell, pk.patterns;"
    base = (DIST / "css" / "base.css").read_text(encoding="utf-8").split("\n", 1)[1]
    assert f"@layer pk.base {{\n{base}}}\n" in css
    assert css.index("@layer pk.base {") < css.index("@layer pk.shell {")


def _top_level_split(selectors: str) -> list[str]:
    parts, depth, current = [], 0, ""
    for char in selectors:
        depth += {"(": 1, ")": -1}.get(char, 0)
        if char == "," and depth == 0:
            parts.append(current.strip())
            current = ""
        else:
            current += char
    parts.append(current.strip())
    return parts


def _selectors(css: str) -> list[str]:
    text = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    found = []
    for match in re.finditer(r"([^{}]+)\{", text):
        head = match.group(1).strip()
        if head.startswith("@media"):
            continue
        found.extend(_top_level_split(head))
    return found


def test_every_base_rule_is_scoped_to_the_content_area() -> None:
    """The shell and a module's own classes are never touched."""
    selectors = _selectors((REPO_ROOT / "ui" / "base.css").read_text(encoding="utf-8"))
    assert len(selectors) > 30
    outside = [s for s in selectors if not s.startswith((SCOPE, DIALOG_SCOPE))]
    assert outside == []


def test_base_uses_kit_variables_only() -> None:
    build = _load_build()
    text = build.kit_only_css(REPO_ROOT / "ui" / "base.css")
    assert "var(--pk-measure)" in text
    assert "var(--pk-field-max)" in text


def _rules(css: str) -> list[tuple[list[str], str]]:
    text = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    return [
        (_top_level_split(m.group(1).strip()), m.group(2))
        for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", text)
        if not m.group(1).strip().startswith("@")
    ]


def test_running_text_takes_the_full_width_of_the_content_area() -> None:
    """Text in #pk-main has no measure; only a dialog keeps the narrow column."""
    rules = _rules((REPO_ROOT / "ui" / "base.css").read_text(encoding="utf-8"))
    measured = [
        sel for sels, body in rules if "max-width: var(--pk-measure)" in body for sel in sels
    ]
    assert measured == [f"{DIALOG_SCOPE} {MEASURED}"]
    # Field widths are the one cap left in the content area.
    capped_in_main = [
        sel
        for sels, body in rules
        if "max-width" in body
        for sel in sels
        if sel.startswith(SCOPE) and not re.search(r"\b(input|select|textarea)\b", sel)
    ]
    assert capped_in_main == []
    patterns = _rules((REPO_ROOT / "tokens" / "patterns.css").read_text(encoding="utf-8"))
    for name in (".pk-lead", ".pk-section-description"):
        bodies = [body for sels, body in patterns if name in sels]
        assert bodies, name
        assert all("max-width" not in body for body in bodies), name


def test_base_refuses_a_literal_colour(tmp_path: Path) -> None:
    build = _load_build()
    bad = tmp_path / "base.css"
    bad.write_text(f"{SCOPE} p {{ color: #ff0000; }}\n", encoding="utf-8")
    with pytest.raises(build.BuildError, match=r"base\.css"):
        build.kit_only_css(bad)


# --- variables: new ones derived, existing ones unchanged -----------------------------


def test_no_existing_variable_changes_its_value() -> None:
    """PLT-24-A1 against the manager stays equal: every shared variable keeps its value."""
    snapshot: dict[str, Any] = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    tokens = load_tokens(TOKENS)
    assert {k: tokens.shared[k] for k in snapshot["shared"]} == snapshot["shared"]
    for theme in ("light", "dark"):
        variables = tokens.themes[theme].variables
        assert {k: variables[k] for k in snapshot[theme]} == snapshot[theme], theme


def test_new_variables_exist_in_both_themes_and_in_tokens_css() -> None:
    tokens = load_tokens(TOKENS)
    css = (DIST / "css" / "tokens.css").read_text(encoding="utf-8")
    for name in NEW_VARIABLES:
        if name.startswith("--pk-color-"):
            assert name in tokens.themes["light"].variables
            assert name in tokens.themes["dark"].variables
        else:
            assert name in tokens.shared
        assert f"  {name}: " in css, name
    assert tokens.shared["--pk-measure"] == "72ch"
    assert tokens.shared["--pk-field-max"] == "32rem"
    assert tokens.shared["--pk-field-max-wide"] == "40rem"


def test_every_new_variable_is_in_the_changelog() -> None:
    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    entry = changelog.split("## [0.1.0] - ", 1)[1].split("\n## [", 1)[0]
    missing = sorted(n for n in NEW_VARIABLES if f"`{n}`" not in entry)
    assert missing == []


def test_derived_roles_are_written_as_hex_and_stay_out_of_the_manager_roles() -> None:
    tokens = load_tokens(TOKENS)
    assert set(DERIVED_ROLES) == {
        n.removeprefix("--pk-color-") for n in NEW_VARIABLES if "color" in n
    }
    for theme in ("light", "dark"):
        derived = tokens.themes[theme].derived
        assert set(derived) == set(DERIVED_ROLES)
        assert not set(derived) & set(tokens.themes[theme].colors)
        for role, color in derived.items():
            assert re.fullmatch(
                r"#[0-9a-f]{6}", tokens.themes[theme].variables[f"--pk-color-{role}"]
            )
            assert color.alpha == 1


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_hover_and_pressed_are_lightness_steps_of_their_base(theme: str) -> None:
    tokens = load_tokens(TOKENS).themes[theme]
    base_l, base_c, _ = oklch(tokens.colors["primary"])
    hover_l, hover_c, _ = oklch(tokens.derived["primary-hover"])
    active_l, _, _ = oklch(tokens.derived["primary-active"])
    assert abs(abs(hover_l - base_l) - 0.06) < 0.01
    assert abs(abs(active_l - base_l) - 0.12) < 0.01
    assert abs(hover_c - base_c) < 0.03
    error_l = oklch(tokens.colors["error"])[0]
    assert abs(abs(oklch(tokens.derived["error-hover"])[0] - error_l) - 0.06) < 0.01
    assert tokens.derived["primary-hover"] != tokens.colors["primary"]
    assert tokens.derived["surface-hover"] != tokens.colors["surface-raised"]


def test_derived_values_are_stable() -> None:
    tokens = load_tokens(TOKENS)
    assert {r: c.hex for r, c in tokens.themes["light"].derived.items()} == {
        "primary-hover": "#1b3f5e",
        "primary-active": "#2c4f6f",
        "error-hover": "#b0262b",
        "surface-hover": "#eeeeee",
        "disabled-bg": "#e2e4e6",
        "disabled-fg": "#636363",
        "surface-sunken": "#e9ebed",
    }
    assert {r: c.hex for r, c in tokens.themes["dark"].derived.items()} == {
        "primary-hover": "#155d95",
        "primary-active": "#004c82",
        "error-hover": "#da5758",
        "surface-hover": "#232528",
        "disabled-bg": "#1b1d1f",
        "disabled-fg": "#acacac",
        "surface-sunken": "#0a0c0d",
    }


def test_contrast_pairs_list_every_new_colour() -> None:
    pairs = load_pairs(PAIRS)
    named = {p.fg for p in pairs} | {p.bg for p in pairs}
    assert set(DERIVED_ROLES) <= named
    covered = {(p.fg, p.bg, p.kind) for p in pairs}
    assert ("on-primary", "primary-hover", "text") in covered
    assert ("on-primary", "primary-active", "text") in covered
    assert ("on-error", "error-hover", "text") in covered
    assert ("text", "surface-hover", "text") in covered
    assert ("disabled-fg", "disabled-bg", "text") in covered


def test_contrast_of_the_new_colours_passes_in_both_themes() -> None:
    results = check_contrast(load_tokens(TOKENS), load_pairs(PAIRS))
    derived = [r for r in results if {r.pair.fg, r.pair.bg} & set(DERIVED_ROLES)]
    assert {r.theme for r in derived} == {"light", "dark"}
    assert [r for r in derived if not r.ok] == []


def test_build_is_reproducible_with_the_base_layer() -> None:
    build = _load_build()
    first, second = build.generate(REPO_ROOT), build.generate(REPO_ROOT)
    assert first == second
    assert "css/base.css" in first


def test_measure_accepts_ch_only_in_its_own_group() -> None:
    doc = json.loads(TOKENS.read_text(encoding="utf-8"))
    doc["radius"]["box"]["$value"] = {"value": 12, "unit": "ch"}
    with pytest.raises(TokenError, match="radius.box"):
        parse_tokens(doc)


# --- contract and fixture page ---------------------------------------------------------


def test_contract_names_every_element_of_the_ticket() -> None:
    base = load_base()
    names = {e.name for e in base.elements}
    required = {"heading-2", "heading-3", "heading-4", "paragraph", "list-unordered"}
    required |= {"list-ordered", "list-item", "link", "fieldset", "legend", "label"}
    required |= {f"input-{t}" for t in BASE_INPUT_TYPES}
    required |= {"select", "textarea", "checkbox", "radio", "button-link", "button-native"}
    required |= {"blockquote", "blockquote-nested"}
    assert required <= names
    assert BASE_INPUT_TYPES == (
        "text",
        "email",
        "search",
        "number",
        "date",
        "time",
        "url",
        "password",
    )


def test_every_element_lists_properties_that_leave_the_browser_default() -> None:
    base = load_base()
    for element in base.elements:
        assert element.not_default, element.name
        assert set(element.not_default) <= set(base.default_props), element.name


def test_expected_files_are_current() -> None:
    assert main(["base", "expected", "--check"]) == 0


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_expected_values_resolve_the_tokens(theme: str) -> None:
    tokens = load_tokens(TOKENS)
    values = expected_values(load_base(), tokens, theme)
    hover = tokens.themes[theme].variables["--pk-color-secondary"]
    assert values["elements"]["link"]["color"] == _rgba(hover)
    assert values["elements"]["input-text"]["height"] == "40px"
    assert values["elements"]["input-text"]["max-width"] == "512px"
    assert values["elements"]["textarea"]["max-width"] == "640px"
    assert values["elements"]["checkbox"]["width"] == "18px"
    assert values["elements"]["heading-4"]["font-size"] == "16px"
    written = json.loads((CONTRACT / f"base-expected.{theme}.json").read_text(encoding="utf-8"))
    assert written == values


def _rgba(hex_value: str) -> str:
    r, g, b = (int(hex_value[i : i + 2], 16) for i in (1, 3, 5))
    return f"rgba({r},{g},{b},1)"


@pytest.mark.parametrize("lang", ["de", "en"])
def test_fixture_body_carries_every_hook_once(lang: str) -> None:
    html = str(base_body(lang))
    assert check_base_markup(html, load_base()) == []
    for kind in BASE_INPUT_TYPES:
        assert f'type="{kind}"' in html
    assert '<a class="pk-btn"' in html
    assert '<button type="button" class="pk-btn"' in html
    assert "<script" not in html


def test_markup_check_reports_missing_and_unknown_hooks() -> None:
    base = load_base()
    html = str(base_body("de")).replace('data-pk-base="heading-4"', 'data-pk-base="heading-9"')
    problems = check_base_markup(html, base)
    assert "missing: heading-4" in problems
    assert "unknown: heading-9" in problems


def test_fixture_page_is_plain_semantic_html_in_the_shell() -> None:
    page = base_page(lang="de", theme="dark")
    assert '<html lang="de" data-theme="dark"' in page
    assert "<h1>Benachrichtigungen</h1>" in page
    main_part = page.split('<main id="pk-main"', 1)[1].split("</main>", 1)[0]
    # Only the two buttons and the inline row carry kit classes inside the fixture content.
    classes = set(re.findall(r'class="([^"]+)"', main_part))
    assert classes <= {"pk-btn", "pk-inline", "pk-form-actions"}


def test_cli_page_prints_the_fixture(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["base", "page", "--lang", "en", "--theme", "light"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("<!doctype html>")
    assert 'data-pk-base="input-password"' in out


def _contract() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load((CONTRACT / "base.yaml").read_text(encoding="utf-8"))
    return data


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d.update({"format": "papaia.base/2"}), "format"),
        (lambda d: d["elements"][0].update({"extra": 1}), "unknown field"),
        (lambda d: d["elements"][0]["expect"].update({"cursor": "pointer"}), "not read"),
        (lambda d: d["elements"][0]["expect"].update({"color": "var(--pk-nope)"}), "unknown"),
        (lambda d: d["elements"][0].update({"not_default": ["cursor"]}), "not_default"),
        (lambda d: d["elements"][0].update({"selector": "body * { }"}), "selector"),
        (lambda d: d["elements"].append(dict(d["elements"][0])), "duplicate"),
    ],
)
def test_invalid_contracts_are_refused(mutate: Any, message: str) -> None:
    doc = _contract()
    mutate(doc)
    with pytest.raises(BaseError, match=message):
        parse_base(doc, load_tokens(TOKENS))
