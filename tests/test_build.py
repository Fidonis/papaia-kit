"""Build pipeline ``tools/build.py``: generated files in ``dist/`` from ``tokens/``."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

from tests.conftest import REPO_ROOT

DIST = REPO_ROOT / "dist"
TOKENS = REPO_ROOT / "tokens"


def _load_build() -> ModuleType:
    spec = importlib.util.spec_from_file_location("kit_build", REPO_ROOT / "tools" / "build.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["kit_build"] = module
    spec.loader.exec_module(module)
    return module


build = _load_build()

MODULE_SYMBOLS = {"chat", "studio", "data", "flow", "assistant", "me", "manager", "work"}
# Symbols of the workplace (WORK-P26), drawn by lucide-static 1.69.0. settings, database,
# sparkles and layout-dashboard share their drawing with a module symbol.
WORKPLACE_SYMBOLS = {
    "mail",
    "mail-open",
    "send",
    "paperclip",
    "forward",
    "reply-all",
    "undo-2",
    "upload",
    "file-text",
    "file-spreadsheet",
    "folder",
    "archive",
    "table",
    "chart-column",
    "chart-line",
    "presentation",
    "layout-dashboard",
    "layout-grid",
    "list",
    "funnel",
    "pin",
    "flag",
    "history",
    "rotate-ccw",
    "house",
    "settings",
    "key",
    "shield-check",
    "server",
    "plug",
    "plug-zap",
    "unplug",
    "cloud",
    "code",
    "database",
    "sparkles",
    "sticky-note",
    "message-square-plus",
    "messages-square",
    "square-pen",
    "square",
    "grip-vertical",
    "chevron-left",
    "chevron-up",
    "arrow-left",
    "arrow-up-right",
    "arrow-down-right",
    "arrow-up-to-line",
    "octagon-alert",
}
SHELL_SYMBOLS = {
    "check",
    "chevron-down",
    "lock",
    "info",
    "warning",
    "external-link",
    "close",
    "copy",
    "language",
    "sign-out",
    "help",
    "menu",
    "sidebar-collapse",
    "sidebar-expand",
    "sun",
    "moon",
}
# States and common actions (KIT-049), Lucide names.
STATE_SYMBOLS = {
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
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _tree(root: Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): _sha256(p) for p in sorted(root.rglob("*")) if p.is_file()
    }


@pytest.fixture
def source(tmp_path: Path) -> Path:
    """A copy of the build inputs with a freshly built ``dist/``."""
    root = tmp_path / "kit"
    shutil.copytree(TOKENS, root / "tokens")
    shutil.copytree(REPO_ROOT / "ui", root / "ui")
    build.build(root, root / "dist")
    return root


# --- PLT-83-A1: generation equals the checked-in files ------------------------


def test_checked_in_dist_is_current() -> None:
    assert build.check(REPO_ROOT, DIST) == []


def test_build_is_reproducible(tmp_path: Path) -> None:
    first, second = tmp_path / "a", tmp_path / "b"
    build.build(REPO_ROOT, first)
    build.build(REPO_ROOT, second)
    assert _tree(first) == _tree(second)
    assert _tree(first) == _tree(DIST)
    assert (first / "SHA256SUMS").read_bytes() == (second / "SHA256SUMS").read_bytes()


def test_sha256sums_lists_every_generated_file() -> None:
    lines = (DIST / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    listed = {}
    for line in lines:
        digest, name = line.split("  ", 1)
        listed[name] = digest
    expected = {k: v for k, v in _tree(DIST).items() if k != "SHA256SUMS"}
    assert listed == expected
    assert [line.split("  ", 1)[1] for line in lines] == sorted(listed)


def test_check_reports_a_hand_edit(source: Path) -> None:
    css = source / "dist" / "css" / "tokens.css"
    css.write_text(css.read_text(encoding="utf-8").replace("#0a2f4d", "#0a2f4e"), "utf-8")
    assert build.check(source, source / "dist") == ["changed: css/tokens.css"]


def test_check_reports_stray_and_missing_files(source: Path) -> None:
    (source / "dist" / "css" / "extra.css").write_text("x", encoding="utf-8")
    (source / "dist" / "icons" / "sprite.svg").unlink()
    assert build.check(source, source / "dist") == [
        "missing: icons/sprite.svg",
        "unexpected: css/extra.css",
    ]


def test_check_reports_a_token_change_without_rebuild(source: Path) -> None:
    path = source / "tokens" / "papaia.tokens.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["radius"]["btn"]["$value"]["value"] = 0.375
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    problems = build.check(source, source / "dist")
    assert "changed: css/tokens.css" in problems
    assert "changed: tailwind/preset.cjs" in problems


def test_main_check_exit_codes(source: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert build.main(["--root", str(source), "--check"]) == 0
    (source / "dist" / "fonts" / "manrope-latin-500-normal.woff2").write_bytes(b"x")
    assert build.main(["--root", str(source), "--check"]) == 1
    assert "changed: fonts/manrope-latin-500-normal.woff2" in capsys.readouterr().err


def test_build_refuses_to_replace_a_foreign_directory(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    keep = out / "keep.txt"
    keep.write_text("not generated", encoding="utf-8")
    with pytest.raises(build.BuildError, match="SHA256SUMS"):
        build.build(REPO_ROOT, out)
    assert keep.read_text(encoding="utf-8") == "not generated"


# --- inputs are checked before anything is written ----------------------------


def _register(root: Path) -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load((root / "tokens" / "media.yaml").read_text("utf-8"))
    return data


def _save_register(root: Path, data: dict[str, Any]) -> None:
    (root / "tokens" / "media.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")


def test_unregistered_asset_is_refused(source: Path) -> None:
    (source / "tokens" / "assets" / "icons" / "extra.svg").write_text("<svg/>", "utf-8")
    with pytest.raises(build.BuildError, match="assets/icons/extra.svg"):
        build.generate(source)


def test_asset_checksum_mismatch_is_refused(source: Path) -> None:
    font = source / "tokens" / "assets" / "fonts" / "manrope-latin-700-normal.woff2"
    font.write_bytes(font.read_bytes() + b"\0")
    with pytest.raises(build.BuildError, match="manrope-latin-700-normal.woff2"):
        build.generate(source)


def test_missing_register_entry_field_is_refused(source: Path) -> None:
    data = _register(source)
    del data["media"][0]["holder"]
    _save_register(source, data)
    with pytest.raises(build.BuildError, match="holder"):
        build.generate(source)


def test_unknown_register_field_is_refused(source: Path) -> None:
    data = _register(source)
    data["media"][0]["note"] = "x"
    _save_register(source, data)
    with pytest.raises(build.BuildError, match="note"):
        build.generate(source)


def test_font_face_without_register_entry_is_refused(source: Path) -> None:
    data = _register(source)
    mono = "ibm-plex-mono-latin-400-normal.woff2"
    data["media"] = [m for m in data["media"] if not m["file"].endswith(mono)]
    del data["licenses"]["ofl-ibm-plex-mono"]
    _save_register(source, data)
    (source / "tokens" / "assets" / "fonts" / "ibm-plex-mono-latin-400-normal.woff2").unlink()
    with pytest.raises(build.BuildError, match="ibm-plex-mono-latin-400-normal.woff2"):
        build.generate(source)


@pytest.mark.parametrize(
    "svg",
    [
        '<svg viewBox="0 0 24 24"><script>alert(1)</script></svg>',
        '<svg viewBox="0 0 24 24"><path d="M0 0" onload="x()" /></svg>',
        '<svg viewBox="0 0 24 24"><use href="https://example.org/a.svg#x" /></svg>',
        '<svg viewBox="0 0 24 24"><path d="M0 0" fill="url(#g)" /></svg>',
        '<svg viewBox="0 0 24 24"><foreignObject /></svg>',
        '<!DOCTYPE svg [<!ENTITY x "y">]><svg viewBox="0 0 24 24"><path d="M0 0" /></svg>',
    ],
)
def test_unsafe_svg_is_refused(svg: str, source: Path) -> None:
    path = source / "tokens" / "assets" / "icons" / "check.svg"
    path.write_text(svg, encoding="utf-8")
    data = _register(source)
    for entry in data["media"]:
        if entry["file"] == "assets/icons/check.svg":
            entry["sha256"] = _sha256(path)
    _save_register(source, data)
    with pytest.raises(build.BuildError, match="check.svg"):
        build.generate(source)


_MARK_RECT = '  <rect x="1" y="1" width="2" height="2" rx="1" transform="rotate(1 1 1)"'
_MARK_HEAD = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 72 72" width="72" height="72">\n'


@pytest.mark.parametrize(
    "body",
    [
        "  <script>alert(1)</script>\n",
        _MARK_RECT + ' fill="url(#g)"/>\n',
        _MARK_RECT + ' fill="#c8972a" onload="x()"/>\n',
        '  <image href="https://example.org/a.png"/>\n',
        "",
    ],
)
def test_brand_mark_accepts_filled_squares_only(body: str, source: Path) -> None:
    (source / "ui" / "brand" / "mark-dark.svg").write_text(
        _MARK_HEAD + body + "</svg>\n", encoding="utf-8"
    )
    with pytest.raises(build.BuildError, match="mark-dark.svg"):
        build.generate(source)


def test_brand_marks_and_mask_symbols_ship_beside_the_sprite() -> None:
    for name in build.BRAND_MARKS:
        shipped = (DIST / "icons" / f"brand-{name}").read_bytes()
        assert shipped == (REPO_ROOT / "ui" / "brand" / name).read_bytes()
    media = {e["symbol"]: e for e in _register(REPO_ROOT)["media"] if e["kind"] == "icon"}
    for symbol in build.MASK_SYMBOLS:
        shipped = (DIST / "icons" / f"{symbol}.svg").read_bytes()
        assert shipped == (TOKENS / media[symbol]["file"]).read_bytes()
    shell = (DIST / "css" / "shell.css").read_text(encoding="utf-8")
    assert 'url("../icons/brand-mark-light.svg")' in shell
    assert 'url("../icons/brand-mark-dark.svg")' in shell
    assert 'url("../icons/me.svg")' in shell


# --- content of the generated files --------------------------------------------


def _css() -> str:
    return (DIST / "css" / "tokens.css").read_text(encoding="utf-8")


def _block(css: str, selector: str) -> str:
    start = css.index(selector + " {")
    return css[start : css.index("}", start)]


def test_tokens_css_switches_themes_without_script() -> None:
    css = _css()
    light = _block(css, ':root,\n:root[data-theme="light"]')
    dark = _block(css, ':root[data-theme="dark"]')
    system = css[css.index("@media (prefers-color-scheme: dark)") :]
    assert "--pk-color-primary: #0a2f4d;" in light
    assert "--pk-color-primary-rgb: 10 47 77;" in light
    assert "color-scheme: light;" in light
    assert "--pk-color-primary: #2b6fa8;" in dark
    assert "color-scheme: dark;" in dark
    assert ":root:not([data-theme]) {" in system
    assert "--pk-color-primary: #2b6fa8;" in system
    assert "--pk-radius-box: 0.75rem;" in css
    assert '--pk-font-body: "IBM Plex Sans", sans-serif;' in css


def test_font_faces_load_only_shipped_files() -> None:
    css = _css()
    urls = re.findall(r"url\(([^)]*)\)", css)
    assert len(urls) == 7
    for url in urls:
        name = url.strip("\"'")
        assert name.startswith("../fonts/")
        assert (DIST / "css" / name).resolve().is_file()
    assert css.count("font-display: swap;") == 7


def test_fonts_match_the_token_file() -> None:
    doc = json.loads((TOKENS / "papaia.tokens.json").read_text(encoding="utf-8"))
    shipped = {p.name for p in (DIST / "fonts").glob("*.woff2")}
    expected = set()
    for family in ("brand", "body", "mono"):
        faces = doc["font"][family]["$extensions"]["de.fidonis.papaia-kit"]["faces"]
        for face in faces:
            expected.add(face["file"])
            assert _sha256(DIST / "fonts" / face["file"]) == face["sha256"]
    assert shipped == expected


def test_layered_stylesheet_declares_the_layer_order() -> None:
    css = (DIST / "css" / "papaia-kit.css").read_text(encoding="utf-8")
    body = [line for line in css.splitlines() if line and not line.startswith(("/*", " *"))]
    assert body[0] == "@layer pk.tokens, pk.base, pk.shell, pk.patterns;"
    assert "@layer pk.tokens {" in css
    assert "--pk-color-primary: #0a2f4d;" in css


def test_nothing_is_loaded_from_another_host() -> None:
    """PLT-24-A4: no font, stylesheet or script refers to a host outside the stack."""
    for path in DIST.rglob("*"):
        if path.suffix not in {".css", ".cjs", ".svg"}:
            continue
        text = path.read_text(encoding="utf-8")
        assert "@import" not in text, path
        found = set(re.findall(r"(?:https?:)?//[^\s\"')]+", text))
        allowed = {"http://www.w3.org/2000/svg"} if path.suffix == ".svg" else set()
        assert found <= allowed, (path, found - allowed)


def test_keycloak_theme_carries_the_same_tokens_and_fonts() -> None:
    theme = DIST / "keycloak" / "papaia" / "login" / "resources"
    assert (theme / "css" / "tokens.css").read_bytes() == (DIST / "css" / "tokens.css").read_bytes()
    for font in (DIST / "fonts").iterdir():
        assert (theme / "fonts" / font.name).read_bytes() == font.read_bytes()


def test_keycloak_login_theme_maps_the_kit_tokens() -> None:
    """PLT-29-A3: the login page uses the kit values; nothing but kit variables in its rules."""
    login = DIST / "keycloak" / "papaia" / "login"
    props = dict(
        line.split("=", 1)
        for line in (login / "theme.properties").read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    )
    assert props["parent"] == "keycloak.v2"
    assert props["styles"].split() == ["css/styles.css", "css/tokens.css", "css/papaia-login.css"]
    css = (login / "resources" / "css" / "papaia-login.css").read_text(encoding="utf-8")
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(|url\(|@import", css)
    used = set(re.findall(r"var\((--[A-Za-z0-9-]+)", css))
    assert used and all(name.startswith("--pk-") for name in used)
    defined = set(re.findall(r"^\s*(--pk-[a-z0-9-]+):", _css(), re.MULTILINE))
    assert used <= defined
    for role in ("primary", "text", "surface-page", "surface-raised", "border"):
        assert f"var(--pk-color-{role})" in css


def test_mail_templates_are_copied_unchanged() -> None:
    for name in ("notification.html.j2", "notification.txt.j2"):
        source = (REPO_ROOT / "ui" / "mail" / name).read_bytes()
        assert (DIST / "mail" / name).read_bytes() == source


def test_edge_pages_embed_tokens_without_font_files() -> None:
    """Proxy pages are served without the kit's asset path: no @font-face, system fallback."""
    for path in sorted((DIST / "proxy").glob("*.html")) + sorted(DIST.glob("signed-out.*.html")):
        html = path.read_text(encoding="utf-8")
        assert "@font-face" not in html, path
        assert "--pk-font-body:" in html, path


def _preset() -> dict[str, Any]:
    text = (DIST / "tailwind" / "preset.cjs").read_text(encoding="utf-8")
    start = text.index("module.exports = ") + len("module.exports = ")
    data: dict[str, Any] = json.loads(text[start:].rstrip().removesuffix(";"))
    return data


def test_tailwind_preset_carries_literal_daisyui_themes() -> None:
    preset = _preset()
    themes = preset["daisyui"]["themes"]
    light, dark = themes[0]["fidonis-light"], themes[1]["fidonis-dark"]
    assert light["primary"] == "#0a2f4d"
    assert light["base-100"] == "#ffffff"
    assert light["base-200"] == "#f3f5f7"
    assert light["base-content"] == "#0b0e12"
    assert light["--rounded-box"] == "0.75rem"
    assert dark["primary"] == "#2b6fa8"
    assert dark["secondary-content"] == "#08161f"
    assert dark["--rounded-btn"] == "0.5rem"
    assert preset["daisyui"]["darkTheme"] == "fidonis-dark"
    assert len(light) == len(dark) == 22


def test_tailwind_preset_maps_roles_to_channel_variables() -> None:
    extend = _preset()["theme"]["extend"]
    assert extend["colors"]["pk"]["primary"] == "rgb(var(--pk-color-primary-rgb) / <alpha-value>)"
    assert extend["colors"]["pk"]["text-muted"] == (
        "rgb(var(--pk-color-text-muted-rgb) / <alpha-value>)"
    )
    assert extend["fontFamily"]["brand"] == ['"Manrope"', "sans-serif"]
    assert extend["fontFamily"]["mono"] == ['"IBM Plex Mono"', "monospace"]
    assert extend["borderRadius"] == {"box": "var(--pk-radius-box)", "btn": "var(--pk-radius-btn)"}


def test_icon_sprite_holds_module_and_shell_symbols() -> None:
    sprite = (DIST / "icons" / "sprite.svg").read_text(encoding="utf-8")
    ids = set(re.findall(r'<symbol id="pk-icon-([a-z0-9-]+)"', sprite))
    assert ids == MODULE_SYMBOLS | SHELL_SYMBOLS | STATE_SYMBOLS | WORKPLACE_SYMBOLS
    assert sprite.count('viewBox="0 0 24 24"') == len(ids)
    for forbidden in ("<script", "href", "style", "<!DOCTYPE", "<foreignObject", "url("):
        assert forbidden not in sprite
    assert not re.search(r"\son[a-z]+=", sprite)


def test_icon_symbol_keeps_line_coordinates() -> None:
    source = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor"><line x1="6" x2="6.01" y1="6" y2="6" /></svg>'
    )
    out = build.symbol(source, "dot", "dot.svg")
    assert '<line x1="6" x2="6.01" y1="6" y2="6"/>' in out


def test_licenses_of_shipped_media_travel_with_them() -> None:
    names = {p.name for p in (DIST / "fonts").glob("LICENSE-*")}
    assert names == {
        "LICENSE-OFL-1.1-Manrope.txt",
        "LICENSE-OFL-1.1-IBM-Plex-Sans.txt",
        "LICENSE-OFL-1.1-IBM-Plex-Mono.txt",
    }
    icons = {p.name for p in (DIST / "icons").glob("LICENSE-*")}
    assert icons == {"LICENSE-ISC-Lucide.txt", "LICENSE-MIT-papaia-manager.txt"}


# --- patterns.css -----------------------------------------------------------------


@pytest.mark.parametrize(
    "rule",
    [
        ".pk-x { color: #ff0000; }",
        ".pk-x { color: rgb(1 2 3); }",
        ".pk-x { color: var(--daisy-primary); }",
        '@import "https://cdn.example.test/x.css";',
        ".pk-x { background: url(x.png); }",
    ],
)
def test_patterns_css_refuses_foreign_values(rule: str, source: Path) -> None:
    css = source / "tokens" / "patterns.css"
    css.write_text(css.read_text(encoding="utf-8") + rule + "\n", encoding="utf-8")
    with pytest.raises(build.BuildError, match=r"patterns\.css"):
        build.generate(source)


def test_patterns_css_is_layered_after_the_tokens() -> None:
    css = (DIST / "css" / "papaia-kit.css").read_text(encoding="utf-8")
    patterns = (DIST / "css" / "patterns.css").read_text(encoding="utf-8")
    body = patterns.split("\n", 1)[1]
    assert f"@layer pk.patterns {{\n{body}}}\n" in css


# --- theme-sync.js for React consoles ---------------------------------------------


def test_theme_sync_script_is_generated_from_its_source() -> None:
    shipped = (DIST / "js" / "theme-sync.js").read_text(encoding="utf-8")
    source_text = (REPO_ROOT / "ui" / "theme-sync.js").read_text(encoding="utf-8")
    header, _, body = shipped.partition("\n")
    assert header.startswith("/* ") and "ui/theme-sync.js" in header
    assert body == source_text
    assert "window.pkTheme" in body
    node = shutil.which("node")
    assert node is not None, "node is part of the tool chain (make bootstrap)"
    subprocess.run(  # noqa: S603 - fixed tool and path, no shell
        [node, "--check", str(DIST / "js" / "theme-sync.js")], check=True, capture_output=True
    )


# --- side-panel.js for the split view, the side panel and the composer ---------------


def test_side_panel_script_is_generated_from_its_source() -> None:
    shipped = (DIST / "js" / "side-panel.js").read_text(encoding="utf-8")
    source_text = (REPO_ROOT / "ui" / "side-panel.js").read_text(encoding="utf-8")
    header, _, body = shipped.partition("\n")
    assert header.startswith("/* ") and "ui/side-panel.js" in header
    assert body == source_text
    assert "window.pkSidePanel" in body
    node = shutil.which("node")
    assert node is not None, "node is part of the tool chain (make bootstrap)"
    subprocess.run(  # noqa: S603 - fixed tool and path, no shell
        [node, "--check", str(DIST / "js" / "side-panel.js")], check=True, capture_output=True
    )


def test_side_panel_script_keeps_layout_only_and_writes_no_markup() -> None:
    body = (REPO_ROOT / "ui" / "side-panel.js").read_text(encoding="utf-8")
    for forbidden in (
        "import ",
        "require(",
        "eval(",
        "new Function",
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "sessionStorage",
        "document.cookie",
        "fetch(",
        "XMLHttpRequest",
        'setAttribute("style"',
    ):
        assert forbidden not in body, forbidden
    # localStorage only under the kit's own prefix, and only width and closed state.
    assert body.count("localStorage.") == 2  # noqa: PLR2004 - one read, one write
    assert 'var STORE = "pk.side-panel.";' in body
    assert "kept = { closed:" in body
    # Widths through the CSS object model only.
    assert set(re.findall(r"style\.(\w+)", body)) == {
        "getPropertyValue",
        "setProperty",
        "removeProperty",
        "height",
    }
    assert set(re.findall(r"style\.\w+\(\"([^\"]+)\"", body)) == {"--pk-side-w"}
