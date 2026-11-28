"""Proxy error pages and the signed-out page (oberflaeche 2.3, 2.4; PLT-29, PLT-73)."""

from __future__ import annotations

import base64
import hashlib
import re

import pytest

from papaia_kit import contract_dir, ui_dist_dir
from papaia_kit.ui.edge import (
    BRAND_SLOT,
    EDGE_PAGES,
    MY_AREA_SLOT,
    EdgePageError,
    csp_style_source,
    fill_edge_page,
)
from papaia_kit.ui.messages import load_texts
from tests.shell_dom import Element, parse, tag

DIST = ui_dist_dir()
EDGE = contract_dir() / "edge"
BRANDING = contract_dir() / "shell" / "inputs" / "branding"
LOGO = (BRANDING / "logo.svg").read_bytes()
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
MY_AREA = "https://me.example.test/"
FILES = [f"{page}.{lang}.html" for page in EDGE_PAGES for lang in ("de", "en")]
# Texts a proxy product would show on its own error pages (PLT-59-A2).
PROXY_TEXT = re.compile(
    r"nginx|haproxy|traefik|caddy|envoy|apache|openresty|service unavailable|not found</|"
    r"bad gateway|gateway time-?out",
    re.IGNORECASE,
)


def _page(name: str) -> str:
    return (DIST / name).read_text(encoding="utf-8")


def _all(root: Element, name: str) -> list[Element]:
    return root.find_all(tag(name))


def _lang(name: str) -> str:
    return name.rsplit(".", 2)[1]


def _filled(page: str, **extra: object) -> str:
    my_area = MY_AREA if page.startswith("proxy/503") else None
    values: dict[str, object] = {"name": "Musterfirma", "logo": LOGO, "my_area_url": my_area}
    values.update(extra)
    return fill_edge_page(_page(page), **values)  # type: ignore[arg-type]


def test_the_six_pages_are_generated() -> None:
    assert EDGE_PAGES == ("proxy/404", "proxy/503", "signed-out")
    for name in FILES:
        assert (DIST / name).is_file(), name


@pytest.mark.parametrize("name", FILES)
def test_page_is_self_contained(name: str) -> None:
    """PLT-24-A4: nothing from another host, no script, one embedded stylesheet."""
    html = _page(name)
    assert html.startswith("<!doctype html>\n")
    assert f'<html lang="{_lang(name)}">' in html
    assert "<script" not in html.lower()
    assert "<link" not in html.lower()
    assert "@import" not in html and "url(" not in html
    assert not re.search(r"https?:|//[a-z]", html.split("<style>")[0] + html.split("</style>")[1])
    assert html.count("<style>") == 1
    assert "var(--pk-color-surface-page)" in html
    assert "--pk-color-primary: #0a2f4d;" in html
    assert html.count(BRAND_SLOT) == 1


@pytest.mark.parametrize("name", FILES)
def test_page_shows_only_kit_texts(name: str) -> None:
    html = _page(name)
    assert not PROXY_TEXT.search(html)
    texts = load_texts("edge", _lang(name))
    key = {"proxy/404": "not_installed", "proxy/503": "unavailable", "signed-out": "signed_out"}
    prefix = key[name.rsplit(".", 2)[0]]
    shown = [v for k, v in texts.items() if k.startswith(prefix + ".") and k != f"{prefix}.my_area"]
    assert shown
    for value in shown:
        assert value in html, (name, value)
    dom = parse(html)
    assert [e.text() for e in _all(dom, "h1")] == [texts[f"{prefix}.title"]]
    assert [e.text() for e in _all(dom, "title")] == [texts[f"{prefix}.title"]]


def test_only_the_503_page_offers_my_area() -> None:
    for name in FILES:
        assert (MY_AREA_SLOT in _page(name)) == name.startswith("proxy/503"), name


def test_signed_out_page_has_the_fixed_sentence_and_sign_in_again() -> None:
    """Interface spec 2.3 (UXA-P13): no frame, no data, one link to sign in again."""
    html = _page("signed-out.de.html")
    assert (
        "Sie sind abgemeldet. Schließen Sie das Browserfenster, wenn andere diesen Rechner nutzen."
        in html
    )
    links = _all(parse(html), "a")
    assert [(a.attrs.get("href"), a.text()) for a in links] == [("/", "Erneut anmelden")]
    assert 'class="pk-shell"' not in html and "data-pk-zone" not in html
    english = _all(parse(_page("signed-out.en.html")), "a")
    assert [(a.attrs.get("href"), a.text()) for a in english] == [("/", "Sign in again")]


# --- golden rendering with name and logo of the installation (PLT-59-A2) -----------------


GOLDEN = sorted(p.name for p in (EDGE / "expected").glob("*.html"))


def test_golden_files_cover_every_page() -> None:
    assert sorted(n.replace("/", "-") for n in FILES) == GOLDEN


@pytest.mark.parametrize("golden", GOLDEN)
def test_filled_page_matches_the_golden_file(golden: str) -> None:
    name = golden.replace("proxy-", "proxy/", 1)
    expected = (EDGE / "expected" / golden).read_text(encoding="utf-8")
    assert _filled(name) == expected


def test_filled_503_shows_name_logo_and_my_area_without_proxy_text() -> None:
    html = _filled("proxy/503.de.html")
    dom = parse(html)
    images = _all(dom, "img")
    assert len(images) == 1
    src = images[0].attrs["src"] or ""
    assert src.startswith("data:image/svg+xml;base64,")
    assert base64.b64decode(src.split(",", 1)[1]) == LOGO
    assert images[0].attrs.get("alt") == ""
    assert "Musterfirma" in [e.text() for e in _all(dom, "span")]
    links = [(a.attrs.get("href"), a.text()) for a in _all(dom, "a")]
    assert links == [(MY_AREA, "Zu Mein Bereich")]
    assert BRAND_SLOT not in html and MY_AREA_SLOT not in html
    assert not PROXY_TEXT.search(html)


def test_png_logo_and_no_logo() -> None:
    html = _filled("proxy/404.en.html", logo=PNG)
    assert 'src="data:image/png;base64,' in html
    assert "<img" not in _filled("proxy/404.en.html", logo=None)


def test_name_is_escaped() -> None:
    html = _filled("signed-out.en.html", name='A & "B" <i>')
    assert "A &amp; &#34;B&#34; &lt;i&gt;" in html
    assert "<i>" not in html


def test_503_without_my_area_drops_the_slot() -> None:
    html = _filled("proxy/503.en.html", my_area_url=None)
    assert MY_AREA_SLOT not in html
    assert "<a " not in html


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"name": ""}, "name"),
        ({"name": "x" * 61}, "name"),
        ({"name": "Muster\nfirma"}, "name"),
        ({"name": "Muster\u200bfirma"}, "name"),
        ({"logo": b"GIF89a"}, "logo"),
        ({"logo": b"<svg><script>alert(1)</script></svg>"}, "logo"),
        ({"logo": b"<svg" + b" " * (256 * 1024) + b"/>"}, "logo"),
        ({"my_area_url": "http://me.example.test/"}, "my_area_url"),
        ({"my_area_url": "javascript:alert(1)"}, "my_area_url"),
        ({"my_area_url": "https://user:pw@me.example.test/"}, "my_area_url"),
        ({"my_area_url": "https://me.example.test/a b"}, "my_area_url"),
        ({"my_area_url": "https:///path"}, "my_area_url"),
    ],
)
def test_fill_rejects_bad_values(values: dict[str, object], message: str) -> None:
    with pytest.raises(EdgePageError, match=message):
        _filled("proxy/503.de.html", **values)


def test_my_area_on_a_page_without_the_slot_is_refused() -> None:
    with pytest.raises(EdgePageError, match="my_area_url"):
        _filled("proxy/404.de.html", my_area_url=MY_AREA)


def test_fill_refuses_a_page_that_is_not_an_edge_page() -> None:
    with pytest.raises(EdgePageError, match="slot"):
        fill_edge_page('<!doctype html><html lang="de"></html>', name="Musterfirma")
    with pytest.raises(EdgePageError, match="lang"):
        fill_edge_page(BRAND_SLOT, name="Musterfirma")


def test_csp_style_source_matches_the_embedded_stylesheet() -> None:
    """A module serving the signed-out page allows exactly this stylesheet (no unsafe-inline)."""
    html = _filled("signed-out.de.html")
    style = html.split("<style>", 1)[1].split("</style>", 1)[0]
    digest = base64.b64encode(hashlib.sha256(style.encode("utf-8")).digest()).decode("ascii")
    assert csp_style_source(html) == f"'sha256-{digest}'"
    assert csp_style_source(_page("signed-out.de.html")) == csp_style_source(html)
    with pytest.raises(EdgePageError, match="style"):
        csp_style_source("<html></html>")
