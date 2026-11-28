"""Design tokens: values of the manager themes, file validation and contrast pairs."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

import papaia_kit
from papaia_kit.cli import main
from papaia_kit.ui.tokens import (
    ContrastPairError,
    Rgba,
    TokenError,
    check_contrast,
    contrast_ratio,
    load_pairs,
    load_tokens,
    parse_tokens,
)

TOKENS = papaia_kit.tokens_dir() / "papaia.tokens.json"
PAIRS = papaia_kit.tokens_dir() / "contrast-pairs.yaml"

# oberflaeche 3.2: the daisyUI themes fidonis-light / fidonis-dark of the manager
# (docker/tailwind.config.js) plus the two roles the kit adds (text-muted,
# nav-active-bg). The token file must carry exactly these values.
MANAGER_COLORS: dict[str, tuple[str, str]] = {
    "primary": ("#0a2f4d", "#2b6fa8"),
    "on-primary": ("#ffffff", "#ffffff"),
    "secondary": ("#1b5e8c", "#4ba5dd"),
    "on-secondary": ("#ffffff", "#08161f"),
    "accent": ("#c8972a", "#d1a33c"),
    "on-accent": ("#07070a", "#151008"),
    "neutral": ("#2a2a35", "#2f353c"),
    "on-neutral": ("#ffffff", "#c4ccd4"),
    "surface-raised": ("#ffffff", "#17191c"),
    "surface-page": ("#f3f5f7", "#101214"),
    "border": ("#e0e5ea", "#272c32"),
    "text": ("#0b0e12", "#eef1f4"),
    "text-muted": ("#5b6470", "#a3adb8"),
    "nav-active-bg": ("#dde7ee", "#1f2e39"),
    "info": ("#1b6f9e", "#4ba5dd"),
    "on-info": ("#ffffff", "#08161f"),
    "success": ("#0d724e", "#46c98a"),
    "on-success": ("#ffffff", "#06150e"),
    "warning": ("#8a6014", "#e0a63a"),
    "on-warning": ("#ffffff", "#1a1206"),
    "error": ("#c53c3c", "#ef6a6a"),
    "on-error": ("#ffffff", "#1c0808"),
}
MANAGER_CHARTS = {
    "light": [
        "#2a78d6",
        "#eb6834",
        "#1baf7a",
        "#eda100",
        "#e87ba4",
        "#008300",
        "#6250d6",
        "#8a8f98",
    ],
    "dark": [
        "#3987e5",
        "#d95926",
        "#199e70",
        "#c98500",
        "#d55181",
        "#008300",
        "#9085e9",
        "#7b818b",
    ],
}
SHARED = {
    "--pk-radius-box": "0.75rem",
    "--pk-radius-btn": "0.5rem",
    "--pk-font-brand": '"Manrope", sans-serif',
    "--pk-font-body": '"IBM Plex Sans", sans-serif',
    "--pk-font-mono": '"IBM Plex Mono", monospace',
    "--pk-text-xs": "0.75rem",
    "--pk-text-xs-line-height": "1rem",
    "--pk-text-sm": "0.875rem",
    "--pk-text-sm-line-height": "1.25rem",
    "--pk-text-base": "1rem",
    "--pk-text-base-line-height": "1.5rem",
    "--pk-text-lg": "1.125rem",
    "--pk-text-lg-line-height": "1.75rem",
    "--pk-text-xl": "1.25rem",
    "--pk-text-xl-line-height": "1.75rem",
    "--pk-text-2xl": "1.5rem",
    "--pk-text-2xl-line-height": "2rem",
    "--pk-space-0": "0",
    "--pk-space-1": "0.25rem",
    "--pk-space-2-5": "0.625rem",
    "--pk-space-4": "1rem",
    "--pk-space-24": "6rem",
    "--pk-sidebar-w": "16rem",
    "--pk-sidebar-rail": "4rem",
    "--pk-content-max": "1680px",
    "--pk-breakpoint-drawer": "1024px",
    "--pk-focus-ring-offset": "2px",
    "--pk-focus-ring-radius": "2px",
    "--pk-duration-base": "0.2s",
}
FONT_FACES = {
    ("Manrope", 500),
    ("Manrope", 700),
    ("Manrope", 800),
    ("IBM Plex Sans", 400),
    ("IBM Plex Sans", 500),
    ("IBM Plex Sans", 600),
    ("IBM Plex Mono", 400),
}


def _doc() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(TOKENS.read_text(encoding="utf-8"))
    return data


def _write(tmp_path: Path, doc: object, name: str = "t.tokens.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


# --- values -----------------------------------------------------------------


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_colour_roles_are_the_manager_values(theme: str) -> None:
    tokens = load_tokens(TOKENS)
    index = 0 if theme == "light" else 1
    colors = tokens.themes[theme].colors
    assert set(colors) == set(MANAGER_COLORS)
    for role, values in MANAGER_COLORS.items():
        assert colors[role].hex == values[index], role
        assert colors[role].alpha == 1


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_chart_colours_are_the_manager_values(theme: str) -> None:
    variables = load_tokens(TOKENS).themes[theme].variables
    names = [f"--pk-chart-{n}" for n in ("0", "1", "2", "3", "4", "5", "6", "other")]
    assert [variables[n] for n in names] == MANAGER_CHARTS[theme]


@pytest.mark.parametrize(("name", "value"), sorted(SHARED.items()))
def test_shared_values(name: str, value: str) -> None:
    assert load_tokens(TOKENS).shared[name] == value


def test_theme_variables_for_focus_shadow_and_channels() -> None:
    themes = load_tokens(TOKENS).themes
    for theme in ("light", "dark"):
        assert themes[theme].variables["--pk-focus-ring"] == "2px solid var(--pk-color-secondary)"
    assert themes["light"].variables["--pk-shadow-peek"] == "0 0 2rem rgb(0 0 0 / 35%)"
    assert themes["dark"].variables["--pk-shadow-peek"] == (
        "0 0 0 1px rgb(255 255 255 / 10%), 0 0 2rem rgb(0 0 0 / 60%)"
    )
    assert themes["light"].variables["--pk-color-primary"] == "#0a2f4d"
    assert themes["light"].variables["--pk-color-primary-rgb"] == "10 47 77"
    assert themes["dark"].variables["--pk-color-on-secondary-rgb"] == "8 22 31"
    assert "--pk-chart-0-rgb" not in themes["light"].variables


def test_font_faces_carry_sha256() -> None:
    faces = load_tokens(TOKENS).font_faces
    assert {(f.family, f.weight) for f in faces} == FONT_FACES
    for face in faces:
        assert face.style == "normal"
        assert face.file.endswith(".woff2")
        assert len(face.sha256) == 64


def test_both_themes_define_the_same_variables() -> None:
    themes = load_tokens(TOKENS).themes
    assert set(themes["light"].variables) == set(themes["dark"].variables)


# --- validation at the boundary ---------------------------------------------


def _mutated(mutate: Any) -> dict[str, Any]:
    doc = copy.deepcopy(_doc())
    mutate(doc)
    return doc


INVALID: dict[str, Any] = {
    "unknown top-level field": lambda d: d.update({"$schema": "x"}),
    "unknown token field": lambda d: d["radius"]["box"].update({"$deprecated": True}),
    "unknown group": lambda d: d.update({"mystery": {"$type": "dimension"}}),
    "hex disagrees with components": lambda d: d["light"]["color"]["primary"]["$value"].update(
        {"hex": "#0a2f4e"}
    ),
    "colour space": lambda d: d["dark"]["color"]["text"]["$value"].update(
        {"colorSpace": "display-p3"}
    ),
    "unknown colour field": lambda d: d["dark"]["color"]["text"]["$value"].update({"name": "x"}),
    "colour as string": lambda d: d["light"]["color"]["text"].update({"$value": "#0b0e12"}),
    "missing role": lambda d: d["dark"]["color"].pop("text-muted"),
    "extra role in one theme": lambda d: d["light"]["color"].update(
        {"extra": copy.deepcopy(d["light"]["color"]["text"])}
    ),
    "unit": lambda d: d["radius"]["box"]["$value"].update({"unit": "em"}),
    "negative dimension": lambda d: d["radius"]["box"]["$value"].update({"value": -1}),
    "type": lambda d: d["radius"].update({"$type": "number"}),
    "alias outside a border": lambda d: d["light"]["color"]["text"].update(
        {"$value": "{light.color.primary}"}
    ),
    "alias into the other theme": lambda d: d["light"]["focus"]["ring"]["$root"]["$value"].update(
        {"color": "{dark.color.secondary}"}
    ),
    "font family injection": lambda d: d["font"]["brand"].update(
        {"$value": ['Manrope"; } body { color: red', "sans-serif"]}
    ),
    "font face checksum": lambda d: d["font"]["brand"]["$extensions"]["de.fidonis.papaia-kit"][
        "faces"
    ][0].update({"sha256": "abc"}),
    "font face file name": lambda d: d["font"]["brand"]["$extensions"]["de.fidonis.papaia-kit"][
        "faces"
    ][0].update({"file": "../x.woff2"}),
    "unknown extension": lambda d: d["font"]["brand"]["$extensions"].update({"com.example": {}}),
    "token name": lambda d: d["radius"].update({"Box": d["radius"]["box"]}),
    "duplicate css name": lambda d: d["text"].update(
        {"xs-line-height": {"$value": {"value": 1, "unit": "rem"}}}
    ),
}


@pytest.mark.parametrize("case", sorted(INVALID))
def test_invalid_token_files_are_refused(case: str, tmp_path: Path) -> None:
    path = _write(tmp_path, _mutated(INVALID[case]))
    with pytest.raises(TokenError):
        load_tokens(path)


def test_errors_name_the_path_not_the_value(tmp_path: Path) -> None:
    doc = _mutated(INVALID["hex disagrees with components"])
    with pytest.raises(TokenError) as exc:
        parse_tokens(doc)
    assert "light.color.primary" in str(exc.value)


def test_oversized_and_non_json_files_are_refused(tmp_path: Path) -> None:
    big = tmp_path / "big.json"
    big.write_bytes(b" " * (1024 * 1024 + 1))
    with pytest.raises(TokenError, match="larger"):
        load_tokens(big)
    bad = tmp_path / "bad.json"
    bad.write_bytes(b"{not json")
    with pytest.raises(TokenError):
        load_tokens(bad)
    with pytest.raises(TokenError):
        load_tokens(_write(tmp_path, [], "list.json"))


# --- contrast ---------------------------------------------------------------


def test_contrast_ratio_known_values() -> None:
    black = Rgba(0, 0, 0, 1.0)
    white = Rgba(255, 255, 255, 1.0)
    grey = Rgba(0x77, 0x77, 0x77, 1.0)
    assert contrast_ratio(black, white) == pytest.approx(21.0)
    assert contrast_ratio(white, black) == pytest.approx(21.0)
    assert contrast_ratio(white, white) == pytest.approx(1.0)
    assert contrast_ratio(grey, white) == pytest.approx(4.48, abs=0.01)


def test_contrast_pairs_meet_the_thresholds() -> None:
    pairs = load_pairs(PAIRS)
    results = check_contrast(load_tokens(TOKENS), pairs)
    assert len(results) == 2 * len(pairs)
    failing = [r for r in results if not r.ok]
    assert failing == []


def test_contrast_pairs_cover_the_reviewed_roles() -> None:
    covered = {(p.fg, p.bg, p.kind) for p in load_pairs(PAIRS)}
    assert ("text-muted", "surface-raised", "text") in covered
    assert ("text-muted", "surface-page", "text") in covered
    assert ("secondary", "nav-active-bg", "text") in covered
    assert ("on-primary", "primary", "text") in covered
    assert ("secondary", "surface-raised", "ui") in covered


def test_contrast_check_flags_a_weak_colour(tmp_path: Path) -> None:
    def weaken(doc: dict[str, Any]) -> None:
        value = doc["light"]["color"]["text-muted"]["$value"]
        value.update({"hex": "#9aa3ad", "components": [0.603922, 0.639216, 0.678431]})

    tokens = load_tokens(_write(tmp_path, _mutated(weaken)))
    failing = [r for r in check_contrast(tokens, load_pairs(PAIRS)) if not r.ok]
    # The disabled text is derived from text-muted, so its pairs fail with it.
    assert {(r.theme, r.pair.fg, r.pair.bg) for r in failing} == {
        ("light", "text-muted", "surface-raised"),
        ("light", "text-muted", "surface-page"),
        ("light", "text-muted", "surface-hover"),
        ("light", "text-muted", "surface-sunken"),
        ("light", "disabled-fg", "disabled-bg"),
        ("light", "disabled-fg", "surface-raised"),
        ("light", "text-muted", "info-subtle"),
        ("light", "text-muted", "success-subtle"),
        ("light", "text-muted", "warning-subtle"),
        ("light", "text-muted", "error-subtle"),
    }
    assert all(r.ratio < r.minimum for r in failing)


PAIR_HEAD = "version: 1\nthresholds: {text: 4.5, large-text: 3.0, ui: 3.0}\npairs:\n"


@pytest.mark.parametrize(
    "text",
    [
        PAIR_HEAD + "  - {fg: text, bg: surface-page, kind: text, use: x, extra: 1}\n",
        PAIR_HEAD + "  - {fg: nope, bg: surface-page, kind: text, use: x}\n",
        PAIR_HEAD + "  - {fg: text, bg: surface-page, kind: body, use: x}\n",
        PAIR_HEAD + "  - {fg: text, bg: surface-page, kind: text}\n",
        "version: 1\nthresholds: {text: 3.0, large-text: 3.0, ui: 3.0}\npairs:\n"
        "  - {fg: text, bg: surface-page, kind: text, use: x}\n",
        "version: 2\nthresholds: {text: 4.5, large-text: 3.0, ui: 3.0}\npairs: []\n",
        PAIR_HEAD + "  []\n",
        "- just a list\n",
    ],
)
def test_invalid_pair_files_are_refused(text: str, tmp_path: Path) -> None:
    path = tmp_path / "pairs.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ContrastPairError):
        check_contrast(load_tokens(TOKENS), load_pairs(path))


def test_cli_contrast(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["tokens", "contrast"]) == 0
    out = capsys.readouterr().out
    assert "light text-muted on surface-raised" in out
    assert "122 pairs, 0 failed" in out

    weak = _mutated(
        lambda d: d["dark"]["color"]["text-muted"]["$value"].update(
            {"hex": "#3a3f45", "components": [0.227451, 0.247059, 0.270588]}
        )
    )
    assert main(["tokens", "contrast", "--tokens", str(_write(tmp_path, weak))]) == 1
    assert "FAIL dark text-muted on surface-raised" in capsys.readouterr().out

    assert main(["tokens", "contrast", "--tokens", str(_write(tmp_path, {}, "e.json"))]) == 2
