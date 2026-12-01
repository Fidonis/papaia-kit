"""Specimen page contract, expected computed styles and reference page (oberflaeche 3.5, 3.8)."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from papaia_kit import __version__, contract_dir, tokens_dir
from papaia_kit.cli import main
from papaia_kit.ui.shell import parse_shell_input
from papaia_kit.ui.specimen import (
    PANEL_MODULES,
    SpecimenError,
    check_specimen_markup,
    expected_values,
    load_specimen,
    normalize_value,
    parse_specimen,
    specimen_body,
    specimen_page,
    specimen_panel,
)
from papaia_kit.ui.tokens import load_tokens
from tests.shell_dom import parse

CONTRACT = contract_dir()
SPEC = CONTRACT / "specimen.yaml"


def _doc() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(SPEC.read_text(encoding="utf-8"))
    return data


def test_contract_lists_the_required_elements() -> None:
    spec = load_specimen()
    names = [e.name for e in spec.elements]
    assert len(names) == len(set(names))
    required = {
        "button-primary",
        "button-primary-focus",
        "button-primary-disabled",
        "button-secondary",
        "button-danger",
        "input",
        "input-focus",
        "input-error",
        "select",
        "checkbox",
        "table-head",
        "table-cell",
        "dialog",
        "toast-success",
        "toast-info",
        "toast-warning",
        "toast-error",
        "empty",
        "loading",
        "error",
        "heading-1",
        "heading-2",
        "heading-3",
        "body-text",
        "link",
        "datetime",
        "number",
    }
    # Ticket KIT-052: base elements, layout, components, states and every control in every state.
    required |= {
        "bullet-list",
        "code",
        "layout",
        "cards",
        "card",
        "card-linked",
        "tiles",
        "tile-open",
        "tile-no-access",
        "tile-stopped",
        "list",
        "list-row",
        "badges",
        "badge",
        "badge-error",
        "count",
        "description-list",
        "menu-open",
        "menu-item",
        "toast-undo",
        "alerts",
        "alert-info",
        "alert-warning",
        "skeleton",
        "dialog-confirm",
        "dialog-destructive",
        "welcome",
        "button-ghost",
        "button-small",
        "button-icon-only",
        "button-primary-hover",
        "button-secondary-hover",
        "button-danger-hover",
        "button-secondary-disabled",
    }
    for control in ("input", "select", "textarea", "checkbox", "radio"):
        for state in ("hover", "focus", "disabled", "invalid"):
            required.add(f"{control}-{state}")
        required.add(control)
    required = (required - {"input-invalid"}) | {"input-error"}
    assert set(names) == required
    assert spec.tools == {"playwright": "1.65.1", "axe_core": "4.14.1"}


def test_typescript_pins_equal_the_contract() -> None:
    package = json.loads((Path(__file__).parent.parent / "js" / "package.json").read_text("utf-8"))
    spec = load_specimen()
    assert package["devDependencies"]["playwright-core"] == spec.tools["playwright"]
    assert package["devDependencies"]["axe-core"] == spec.tools["axe_core"]
    assert package["peerDependencies"]["playwright-core"] == spec.tools["playwright"]
    assert package["peerDependencies"]["axe-core"] == spec.tools["axe_core"]


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d.update(extra=1), "unknown field"),
        (lambda d: d["elements"][0].update(colour="x"), "unknown field"),
        (lambda d: d["elements"][0].update(name="Bad Name"), "name"),
        (lambda d: d["elements"][0].update(state="pressed"), "state"),
        (lambda d: d["elements"][0].update(selector="a:has(script)"), "selector"),
        (lambda d: d["elements"][0]["expect"].update({"margin-top": "1px"}), "property"),
        (lambda d: d["elements"][0]["expect"].update(color="var(--pk-nope)"), "variable"),
        (lambda d: d["elements"].append(dict(d["elements"][0])), "duplicate"),
        (lambda d: d.update(format="papaia.specimen/2"), "format"),
    ],
)
def test_contract_is_read_strictly(mutate: Any, message: str) -> None:
    doc = _doc()
    mutate(doc)
    with pytest.raises(SpecimenError, match=message):
        parse_specimen(doc, load_tokens(tokens_dir() / "papaia.tokens.json"))


@pytest.mark.parametrize(
    ("prop", "raw", "value"),
    [
        ("color", "#0A2F4D", "rgba(10,47,77,1)"),
        ("background-color", "transparent", "rgba(0,0,0,0)"),
        ("font-size", "0.875rem", "14px"),
        ("padding-top", "0.3rem", "5px"),
        ("line-height", "1.25rem", "20px"),
        ("font-family", '"IBM Plex Sans", sans-serif', "ibm plex sans"),
        ("font-weight", "600", "600"),
        ("outline-style", "solid", "solid"),
        ("opacity", "0.6", "0.6"),
    ],
)
def test_normalize_value_follows_the_comparison_rule(prop: str, raw: str, value: str) -> None:
    assert normalize_value(prop, raw) == value


def test_expected_values_follow_the_tokens_in_both_themes() -> None:
    tokens = load_tokens(tokens_dir() / "papaia.tokens.json")
    for theme in ("light", "dark"):
        got = expected_values(load_specimen(), tokens, theme)
        primary = tokens.themes[theme].colors["primary"]
        assert got["elements"]["button-primary"]["background-color"] == (
            f"rgba({primary.r},{primary.g},{primary.b},1)"
        )
        assert got["elements"]["button-primary"]["font-size"] == "14px"
        assert got["elements"]["heading-1"]["font-family"] == "manrope"
        assert got["tokens"]["--pk-color-primary"] == f"rgba({primary.r},{primary.g},{primary.b},1)"
        assert got["tokens"]["--pk-text-sm"] == "14px"
        assert got["theme"] == theme
        assert "kit" not in got


def test_expected_files_do_not_carry_the_kit_version() -> None:
    """A release cut must not stale the expected files.

    pk-conform takes the kit version from its own package instead.
    """
    for theme in ("light", "dark"):
        data = json.loads((CONTRACT / f"specimen-expected.{theme}.json").read_text("utf-8"))
        assert "kit" not in data
        assert __version__ not in json.dumps(data)


def test_expected_files_are_current() -> None:
    assert main(["specimen", "expected", "--check"]) == 0


def test_expected_check_fails_on_a_seeded_change(tmp_path: Path) -> None:
    for theme in ("light", "dark"):
        name = f"specimen-expected.{theme}.json"
        (tmp_path / name).write_text((CONTRACT / name).read_text("utf-8"), "utf-8")
    seeded = json.loads((tmp_path / "specimen-expected.light.json").read_text("utf-8"))
    seeded["elements"]["button-primary"]["background-color"] = "rgba(255,0,0,1)"
    (tmp_path / "specimen-expected.light.json").write_text(json.dumps(seeded), "utf-8")
    assert main(["specimen", "expected", "--check", "--out", str(tmp_path)]) == 1


@pytest.mark.parametrize("lang", ["de", "en"])
def test_reference_body_carries_every_element_once(lang: str) -> None:
    body = str(specimen_body(lang))
    assert check_specimen_markup(body, load_specimen()) == []


def test_every_control_is_shown_in_every_state() -> None:
    spec = load_specimen()
    states = {e.name: e.state for e in spec.elements}
    for control in ("input", "select", "textarea", "checkbox", "radio"):
        assert states[control] == "rest"
        assert states[f"{control}-hover"] == "hover"
        assert states[f"{control}-focus"] == "focus"
        assert states[f"{control}-disabled"] == "disabled"
        assert states["input-error" if control == "input" else f"{control}-invalid"] == "invalid"


def test_sub_elements_are_found_through_their_section_hook() -> None:
    spec = {e.name: e for e in load_specimen().elements}
    assert spec["tile-no-access"].selector == (
        '[data-pk-specimen="tiles"] [data-pk-state="no_access"]'
    )
    assert spec["count"].selector == '[data-pk-specimen="count"] .pk-count'


def test_reference_body_shows_menu_and_dialogs_open() -> None:
    root = parse(str(specimen_body("de")))
    hooks = {
        str(e.attrs["data-pk-specimen"]): e
        for e in root.find_all(lambda e: "data-pk-specimen" in e.attrs)
    }
    assert "open" in hooks["menu-open"].find(lambda e: e.tag == "details").attrs
    for name in ("dialog-confirm", "dialog-destructive"):
        assert "open" in hooks[name].find(lambda e: e.tag == "dialog").attrs
    invalid = root.find_all(lambda e: e.attrs.get("aria-invalid") == "true")
    assert len(invalid) >= 5


def test_markup_check_names_a_missing_and_a_doubled_element() -> None:
    body = str(specimen_body("de"))
    missing = body.replace('data-pk-specimen="link"', 'data-x="link"')
    hook = 'data-pk-specimen="number"'
    doubled = body.replace(hook, f"{hook}></span><span {hook}")
    assert check_specimen_markup(missing, load_specimen()) == ["missing: link"]
    assert check_specimen_markup(doubled, load_specimen()) == ["more than once: number"]


@pytest.mark.parametrize(("lang", "theme"), [("de", "light"), ("en", "dark")])
def test_reference_page_has_the_landmarks(lang: str, theme: str) -> None:
    page = specimen_page(module="flow", lang=lang, theme=theme)
    root = parse(page.split("\n", 1)[1] if page.startswith("<!doctype") else page)
    html = root.find(lambda e: e.tag == "html")
    assert html.attrs["lang"] == lang
    assert html.attrs["data-theme"] == theme
    assert len(root.find_all(lambda e: e.tag == "main")) == 1
    assert len(root.find_all(lambda e: e.tag == "h1")) == 1
    meta = root.find(lambda e: e.tag == "meta" and e.attrs.get("name") == "papaia-kit")
    assert meta.attrs["content"] == __version__
    title = root.find(lambda e: e.tag == "title").text()
    assert title.split(" – ") == [
        "Musterseite" if lang == "de" else "Specimen",
        "Flow",
        "Musterfirma",
    ]
    first = next(e for e in root.iter() if e.tag in {"a", "button", "input", "summary"})
    assert first.attrs.get("class") == "pk-skip"


def test_reference_page_rejects_an_unknown_module() -> None:
    with pytest.raises(SpecimenError, match="module"):
        specimen_page(module="nope", lang="de", theme="light")


def test_page_command_prints_the_document(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["specimen", "page", "--module", "me", "--lang", "en", "--theme", "dark"]) == 0
    out = capsys.readouterr().out
    assert 'data-pk-specimen="button-primary"' in out
    assert "<title>Specimen – My area – Musterfirma</title>" in out


_DOUBLED_WORD = re.compile(r"(?<![\w-])(\w+)\s+\1(?![\w-])", re.IGNORECASE)


def _visible_text(page: str) -> str:
    body = re.sub(r"<(script|style)\b.*?</\1>", " ", page, flags=re.DOTALL)
    return html.unescape(re.sub(r"<[^>]+>", " ", body))


@pytest.mark.parametrize(
    ("lang", "sentence"),
    [
        ("en", "“Report” will be deleted and can be restored for 30 days."),
        ("de", "„Bericht“ wird gelöscht und kann 30 Tage lang wiederhergestellt werden."),
    ],
)
def test_specimen_restore_period_reads_as_one_sentence(lang: str, sentence: str) -> None:
    text = " ".join(_visible_text(specimen_page(module="flow", lang=lang, theme="light")).split())
    assert sentence in text


@pytest.mark.parametrize("lang", ["de", "en"])
def test_specimen_text_has_no_doubled_word(lang: str) -> None:
    page = specimen_page(module="flow", lang=lang, theme="light")
    texts = [html.unescape(t) for t in re.findall(r">([^<]+)<", page)]
    assert [m.group(0) for t in texts for m in _DOUBLED_WORD.finditer(t)] == []


def test_the_specimen_page_of_a_module_with_a_panel_shows_the_reference_panel() -> None:
    assert "work" in PANEL_MODULES
    work = specimen_page(module="work", lang="de", theme="light")
    assert work.count('data-pk-zone="panel"') == 1
    assert "Angebot Musterfirma" in work
    flow = specimen_page(module="flow", lang="de", theme="light")
    assert 'data-pk-zone="panel"' not in flow
    for lang in ("de", "en"):
        panel = specimen_panel(lang)
        base = json.loads(
            (contract_dir() / "shell" / "inputs" / "rs-anna-de-light.json").read_text("utf-8")
        )
        parse_shell_input({**base, "panel": panel})
