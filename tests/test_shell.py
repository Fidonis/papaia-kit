"""Shell markup contract and server-side renderer (oberflaeche 2.1-2.3, 3.4; PLT-25, PLT-26)."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
import yaml
from markupsafe import Markup

from papaia_kit import __version__, contract_dir, ui_dist_dir
from papaia_kit.catalog.canonical import content_hash
from papaia_kit.cli import main
from papaia_kit.ui.shell import (
    INPUT_FORMAT,
    MAX_PANEL_ROWS,
    PANEL_PERIODS,
    ShellInputError,
    panel_period,
    parse_shell_input,
    render_shell,
    shell_environment,
    shell_texts,
)
from papaia_kit.ui.shell_normalize import normalize_shell
from tests.conftest import REPO_ROOT
from tests.shell_dom import Element, attr, parse, tag, zone

SHELL = contract_dir() / "shell"
INPUTS = SHELL / "inputs"
EXPECTED = SHELL / "expected"
VECTORS = contract_dir() / "vectors" / "visible_modules.json"
INPUT_NAMES = sorted(p.stem for p in INPUTS.glob("*.json"))
ZONES = ["brand", "switcher", "nav", "footer", "page-header"]


def _input(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((INPUTS / f"{name}.json").read_text(encoding="utf-8"))
    return data


def _render(document: dict[str, Any], content: str | Markup = "") -> str:
    return render_shell(parse_shell_input(document), content)


def _dom(document: dict[str, Any]) -> Element:
    return parse(_render(document))


def _as_module(document: dict[str, Any], module_id: str) -> dict[str, Any]:
    """The same input, rendered by another module of the catalog."""
    changed = copy.deepcopy(document)
    service = next(s for s in changed["catalog"]["services"] if s["id"] == module_id)
    ui = service["ui"][0]
    changed["module"] = {"id": ui["id"], "title": ui["title"], "icon": ui["icon"]}
    return changed


def _switcher_ids(dom: Element, catalog: dict[str, Any]) -> list[str]:
    by_url = {s["ui"][0]["public_url"]: s["ui"][0]["id"] for s in catalog["services"] if "ui" in s}
    switcher = dom.find(zone("switcher"))
    links = switcher.find(tag("ul")).find_all(tag("a"))
    return [by_url[str(a.attrs["href"])] for a in links]


# --- reference inputs and golden HTML (PLT-83-A3) -------------------------------------


def test_reference_inputs_cover_the_required_cases() -> None:
    assert len(INPUT_NAMES) >= 9
    docs = [_input(n) for n in INPUT_NAMES]
    persons = {d["person"]["display_name"].split()[0] for d in docs}
    assert {"Anna", "Carla", "Dora"} <= persons
    assert {d["locale"] for d in docs} == {"de", "en"}
    assert {d["theme"] for d in docs} == {"light", "dark", "system"}
    catalogs = [d["catalog"] for d in docs if d["catalog"] is not None]
    ids = [{s["id"] for s in c["services"]} for c in catalogs]
    assert any("data" not in i for i in ids)
    assert any("me" not in i for i in ids)
    assert any(c.get("platform_notices") for c in catalogs)
    assert any(d["catalog"] is None for d in docs)
    panels = [d for d in docs if "panel" in d]
    assert {d["sidebar"] for d in panels} == {"pinned", "collapsed"}
    assert {d["locale"] for d in panels} == {"de", "en"}


@pytest.mark.parametrize("name", INPUT_NAMES)
def test_reference_input_is_valid(name: str) -> None:
    parsed = parse_shell_input(_input(name))
    assert parsed.document["format"] == INPUT_FORMAT


def test_test_branding_matches_the_reference_catalogs() -> None:
    """Ä-33: the reference images and the RS use the test branding of the kit."""
    branding = json.loads((INPUTS / "branding" / "branding.json").read_text(encoding="utf-8"))
    logo = hashlib.sha256((INPUTS / "branding" / "logo.svg").read_bytes()).hexdigest()
    for name in INPUT_NAMES:
        doc = _input(name)
        found = doc["catalog"]["branding"] if doc["catalog"] else doc["branding"]
        assert found["name"] == branding["name"], name
        assert found["suffix"] == branding["suffix"], name
        if doc["catalog"]:
            assert found["logo_sha256"] == logo, name


@pytest.mark.parametrize("name", INPUT_NAMES)
def test_golden_html_per_input(name: str) -> None:
    expected = (EXPECTED / f"{name}.html").read_text(encoding="utf-8")
    assert normalize_shell(_render(_input(name))) == expected


def test_every_expected_file_has_an_input() -> None:
    assert sorted(p.stem for p in EXPECTED.glob("*.html")) == INPUT_NAMES


@pytest.mark.parametrize("name", [n for n in INPUT_NAMES if not n.startswith("standalone")])
def test_golden_html_is_the_same_for_every_rendering_module(name: str) -> None:
    """3.4: the module of an input is always the checking one; normalisation hides it."""
    doc = _input(name)
    expected = (EXPECTED / f"{name}.html").read_text(encoding="utf-8")
    for service in doc["catalog"]["services"]:
        assert normalize_shell(_render(_as_module(doc, service["id"]))) == expected, service["id"]


# --- zones and document structure (2.1, 3.4) ----------------------------------------------


def test_zones_appear_once_in_contract_order() -> None:
    dom = _dom(_input("rs-anna-de-light"))
    found = [e.attrs["data-pk-zone"] for e in dom.iter() if "data-pk-zone" in e.attrs]
    assert found == ZONES
    assert len(dom.find_all(tag("main"))) == 1
    assert dom.find(tag("main")).attrs["id"] == "pk-main"
    assert len(dom.find_all(tag("h1"))) == 1


def test_skip_link_is_the_first_focusable_element() -> None:
    dom = _dom(_input("rs-anna-de-light"))
    focusable = [e for e in dom.iter() if e.tag in {"a", "button", "summary"}]
    first = focusable[0]
    assert first.attrs == {"class": "pk-skip", "href": "#pk-main"}
    assert first.text() == "Zum Inhalt springen"


def test_head_carries_kit_version_title_and_assets() -> None:
    dom = _dom(_input("rs-anna-de-light"))
    html = dom.find(tag("html"))
    assert html.attrs["lang"] == "de"
    assert html.attrs["data-theme"] == "light"
    assert dom.find(attr("name", "papaia-kit")).attrs["content"] == __version__
    assert dom.find(tag("title")).text() == "Meine Aufgaben – Flow – Musterfirma"
    stylesheet = dom.find(tag("link")).attrs["href"]
    assert stylesheet == f"/_kit/{__version__}/css/papaia-kit.css"
    script = dom.find(tag("script"))
    assert script.attrs == {"src": f"/_kit/{__version__}/js/shell.js", "defer": None}
    assert script.children == []


def test_system_theme_omits_data_theme() -> None:
    dom = _dom(_input("rs-anna-de-system-collapsed"))
    assert "data-theme" not in dom.find(tag("html")).attrs
    assert dom.find(attr("class", "pk-shell")).attrs["data-pk-sidebar"] == "collapsed"


def test_content_lands_in_main_and_is_escaped_unless_marked_safe() -> None:
    doc = _input("rs-anna-de-light")
    plain = parse(_render(doc, "<b>x</b>")).find(tag("main"))
    assert plain.children == ["<b>x</b>"]
    marked = parse(_render(doc, Markup("<p>ok</p>"))).find(tag("main"))
    assert marked.find(tag("p")).text() == "ok"


def test_text_from_the_input_is_escaped() -> None:
    doc = _input("rs-anna-de-light")
    doc["page"]["title"] = '<script>alert("x")</script>'
    html = _render(doc)
    assert "<script>alert" not in html
    assert "&lt;script&gt;" in html


# --- brand (Ä-30) ----------------------------------------------------------------------------


def test_brand_links_to_the_start_page_of_the_current_module_with_its_accessible_name() -> None:
    brand = _dom(_input("rs-anna-de-light")).find(zone("brand"))
    link = brand.find(tag("a"))
    assert link.attrs["href"] == "/"
    assert link.attrs["aria-label"] == "Musterfirma Testinstallation, Übersicht"
    logo = link.find(tag("img"))
    assert logo.attrs["alt"] == ""
    assert str(logo.attrs["src"]).startswith("/_kit/brand/logo?v=")
    assert "Testinstallation" in link.text()


def test_brand_without_me_links_to_the_own_module_root() -> None:
    brand = _dom(_input("no-me-anna-de-light")).find(zone("brand"))
    assert brand.find(tag("a")).attrs["href"] == "/"


def test_brand_label_in_english() -> None:
    brand = _dom(_input("rs-anna-en-dark")).find(zone("brand"))
    assert brand.find(tag("a")).attrs["aria-label"] == "Musterfirma Testinstallation, overview"


@pytest.mark.parametrize("name", INPUT_NAMES)
def test_brand_label_starts_with_the_visible_text(name: str) -> None:
    """WCAG 2.5.3 (label in name): the accessible name contains the visible words first."""
    link = _dom(_input(name)).find(zone("brand")).find(tag("a"))
    visible = " ".join(link.text().split())
    assert visible == "Musterfirma Testinstallation"
    assert str(link.attrs["aria-label"]).startswith(f"{visible}, ")


def test_brand_label_without_suffix_is_the_name() -> None:
    doc = _input("rs-anna-de-light")
    doc["catalog"]["branding"].pop("suffix")
    link = _dom(doc).find(zone("brand")).find(tag("a"))
    assert " ".join(link.text().split()) == "Musterfirma"
    assert link.attrs["aria-label"] == "Musterfirma, Übersicht"


# --- switcher (2.2, PLT-25-A1) --------------------------------------------------------------


def test_switcher_order_follows_the_shared_vectors() -> None:
    vectors = json.loads(VECTORS.read_text(encoding="utf-8"))
    base = _input("rs-anna-de-light")
    base["page"].pop("back")
    base["nav"]["groups"] = base["nav"]["groups"][:1]
    base["module"] = {"id": "chat", "title": {"de": "Chat", "en": "Chat"}, "icon": "chat"}
    for case in vectors["visible"]:
        doc = copy.deepcopy(base)
        doc["catalog"] = vectors["catalog"]
        doc["branding"] = {"name": "Musterfirma"}
        doc["person"]["roles"] = case["roles"]
        assert _switcher_ids(_dom(doc), vectors["catalog"]) == case["expect"], case["name"]


def test_switcher_marks_the_current_module_not_by_colour_alone() -> None:
    switcher = _dom(_input("rs-anna-de-light")).find(zone("switcher"))
    assert switcher.tag == "details"
    assert switcher.find(tag("summary")).attrs["aria-label"] == "Modul wechseln, aktuell: Flow"
    current = switcher.find_all(attr("aria-current", "page"))
    assert len(current) == 1
    assert current[0].attrs["href"] == "https://flow.example.test/"
    assert current[0].find_all(attr("data-pk-current-mark"))


def test_switcher_shows_the_catalog_display_names() -> None:
    doc = _input("rs-anna-de-light")
    ids = _switcher_ids(_dom(doc), doc["catalog"])
    assert ids == ["chat", "work", "studio", "data", "flow", "assistant", "me", "manager"]
    switcher = _dom(_input("rs-anna-en-dark")).find(zone("switcher"))
    names = [a.text() for a in switcher.find(tag("ul")).find_all(tag("a"))]
    assert names[1] == "Workplace"
    assert names[5] == "Assistant"
    assert names[6] == "My area"


def test_new_tab_entry_says_so_in_text_and_name() -> None:
    switcher = _dom(_input("rs-anna-de-light")).find(zone("switcher"))
    chat = switcher.find(attr("href", "https://chat.example.test/"))
    assert chat.attrs["target"] == "_blank"
    assert chat.attrs["rel"] == "noopener"
    assert chat.text() == "Chat (öffnet in neuem Tab)"


def test_persons_see_only_their_modules() -> None:
    carla = _input("rs-carla-de-light")
    assert _switcher_ids(_dom(carla), carla["catalog"]) == ["chat", "me"]
    dora = _input("rs-dora-en-light")
    assert _switcher_ids(_dom(dora), dora["catalog"]) == ["chat", "me", "manager"]


def test_standalone_flow_shows_its_name_without_a_list() -> None:
    dom = _dom(_input("standalone-flow-de-light"))
    switcher = dom.find(zone("switcher"))
    assert switcher.tag == "div"
    assert switcher.text() == "Flow"
    assert not switcher.find_all(tag("a"))
    assert dom.find(zone("brand")).find(tag("a")).attrs["href"] == "/"


# --- nav ---------------------------------------------------------------------------------------


def test_nav_starts_with_the_overview_and_marks_the_current_row() -> None:
    nav = _dom(_input("rs-anna-de-light")).find(zone("nav"))
    assert nav.tag == "nav"
    assert nav.attrs["aria-label"] == "Flow"
    first = nav.find_all(tag("a"))[0]
    assert (first.attrs["href"], first.text()) == ("/", "Übersicht")
    current = nav.find(attr("aria-current", "page"))
    assert current.attrs["href"] == "/tasks"
    heading = nav.find(attr("id", "pk-nav-g1"))
    assert (heading.tag, heading.attrs["class"]) == ("h2", "pk-nav-group")
    assert nav.find(attr("aria-labelledby", "pk-nav-g1")).tag == "ul"


def test_nav_row_into_another_module_names_it() -> None:
    nav = _dom(_input("rs-anna-de-light")).find(zone("nav"))
    row = nav.find(attr("href", "https://me.example.test/reminders"))
    assert row.find(attr("class", "pk-label")).text() == "Erinnerungen (in Mein Bereich)"
    assert row.find_all(tag("use"))[0].attrs["href"] == (
        f"/_kit/{__version__}/icons/sprite.svg#pk-icon-me"
    )


# --- footer and account menu (2.3, PLT-25-A4, Ä-36) -----------------------------------------


def _account(document: dict[str, Any]) -> Element:
    return _dom(document).find(attr("class", "pk-account"))


def _top_items(account: Element) -> list[Element]:
    """Entries of the top level of the account menu (Ä-36: the language submenu is one)."""
    lists = [c for c in account.children if isinstance(c, Element) and c.tag == "ul"]
    assert len(lists) == 1
    return lists[0].own_items()


@pytest.mark.parametrize(
    ("name", "labels"),
    [
        ("rs-anna-de-light", ["Sprache", "Mein Bereich", "Hilfe", "Abmelden"]),
        ("rs-anna-en-dark", ["Language", "My area", "Help", "Sign out"]),
    ],
)
def test_account_menu_has_exactly_four_entries_in_order(name: str, labels: list[str]) -> None:
    account = _account(_input(name))
    assert account.tag == "details"
    items = _top_items(account)
    assert len(items) == 4
    firsts = []
    for item in items:
        first = next(c for c in item.children if isinstance(c, Element))
        firsts.append(first.find(tag("summary")).text() if first.tag == "details" else first.text())
    assert firsts == labels


def test_account_menu_targets() -> None:
    account = _account(_input("rs-anna-de-light"))
    summary = account.children[1]
    assert isinstance(summary, Element)
    assert summary.attrs["aria-label"] == "Kontomenü für Anna Beispiel"
    items = _top_items(account)
    language = items[0].find(tag("details"))
    forms = language.find_all(tag("form"))
    assert [f.attrs["action"] for f in forms] == ["/_kit/language"] * 3
    assert [f.find(tag("button")).attrs["value"] for f in forms] == ["browser", "de", "en"]
    assert [f.find(tag("button")).text() for f in forms] == [
        "Automatisch (Deutsch)",
        "Deutsch",
        "English",
    ]
    assert items[1].find(tag("a")).attrs["href"] == "https://me.example.test/"
    assert items[2].find(tag("a")).attrs["href"] == "/help"
    logout = items[3].find(tag("form"))
    assert (logout.attrs["method"], logout.attrs["action"]) == ("post", "/auth/logout")
    assert logout.find(attr("name", "pk_csrf")).attrs["value"] == "csrf-reference-input-0001"


def test_language_menu_marks_the_stored_setting() -> None:
    account = _account(_input("rs-dora-en-light"))
    current = account.find(attr("aria-current", "true"))
    assert current.attrs["value"] == "de"


def test_account_menu_without_me_omits_my_area() -> None:
    items = _top_items(_account(_input("no-me-anna-de-light")))
    assert len(items) == 3
    assert "Mein Bereich" not in " ".join(i.text() for i in items)


def test_standalone_flow_links_my_area_to_its_own_page() -> None:
    items = _top_items(_account(_input("standalone-flow-de-light")))
    assert len(items) == 4
    assert items[1].find(tag("a")).attrs["href"] == "/me"


def test_footer_order_sidebar_appearance_account_version() -> None:
    footer = _dom(_input("rs-anna-de-light")).find(zone("footer"))
    children = [c for c in footer.children if isinstance(c, Element)]
    assert [c.attrs.get("action") or c.attrs.get("class") for c in children] == [
        "/_kit/sidebar",
        "/_kit/appearance",
        "pk-account",
        "pk-version",
    ]
    appearance = children[1].find(tag("button"))
    assert (appearance.attrs["value"], appearance.text()) == ("dark", "Dunkler Modus")
    for form in footer.find_all(tag("form")):
        assert form.attrs["method"] == "post"
        assert form.find(attr("name", "pk_csrf")).attrs["type"] == "hidden"


def test_dark_theme_offers_the_light_mode() -> None:
    footer = _dom(_input("rs-anna-en-dark")).find(zone("footer"))
    button = footer.find(attr("name", "appearance"))
    assert (button.attrs["value"], button.text()) == ("light", "Light mode")


# The switch names the action: the appearance it turns on, never the one that shows.
# The server knows the shown appearance only from a stored choice; for "system" it
# renders the light case and shell.js corrects label, symbol and value from
# prefers-color-scheme (browser test js/test-browser/shell.browser.ts).
@pytest.mark.parametrize(
    ("theme", "lang", "value", "label", "icon"),
    [
        ("light", "de", "dark", "Dunkler Modus", "moon"),
        ("dark", "de", "light", "Heller Modus", "sun"),
        ("system", "de", "dark", "Dunkler Modus", "moon"),
        ("light", "en", "dark", "Dark mode", "moon"),
        ("dark", "en", "light", "Light mode", "sun"),
        ("system", "en", "dark", "Dark mode", "moon"),
    ],
)
def test_appearance_switch_names_the_appearance_it_turns_on(
    theme: str, lang: str, value: str, label: str, icon: str
) -> None:
    document = _input("rs-anna-de-light")
    document["theme"], document["locale"] = theme, lang
    button = _dom(document).find(zone("footer")).find(attr("name", "appearance"))
    assert (button.attrs["value"], button.text()) == (value, label)
    use = button.find(tag("use"))
    assert str(use.attrs["href"]).endswith(f"#pk-icon-{icon}")
    # Accessible name is the visible label: no aria-label, no aria-pressed state.
    assert "aria-label" not in button.attrs
    assert "aria-pressed" not in button.attrs
    texts = shell_texts(lang)
    assert button.attrs["data-pk-label-dark"] == texts["appearance_dark"]
    assert button.attrs["data-pk-label-light"] == texts["appearance_light"]


def test_appearance_labels_name_the_action() -> None:
    assert shell_texts("de")["appearance_dark"] == "Dunkler Modus"
    assert shell_texts("de")["appearance_light"] == "Heller Modus"
    assert shell_texts("en")["appearance_dark"] == "Dark mode"
    assert shell_texts("en")["appearance_light"] == "Light mode"


# --- module panel (WORK-P27) ---------------------------------------------------------------


def _panel_dom(name: str = "panel-anna-de-light") -> Element:
    return _dom(_input(name)).find(zone("panel"))


def test_panel_zone_sits_between_nav_and_footer() -> None:
    dom = _dom(_input("panel-anna-de-light"))
    found = [e.attrs["data-pk-zone"] for e in dom.iter() if "data-pk-zone" in e.attrs]
    assert found == ["brand", "switcher", "nav", "panel", "footer", "page-header"]
    panel = dom.find(zone("panel"))
    assert panel.tag == "section"
    assert panel.attrs["aria-labelledby"] == "pk-panel-title"
    title = panel.find(attr("id", "pk-panel-title"))
    assert (title.tag, title.text()) == ("h2", "Gespräche")
    use = title.find(tag("use"))
    assert str(use.attrs["href"]).endswith("#pk-icon-messages-square")


def test_page_without_panel_has_no_panel_zone() -> None:
    dom = _dom(_input("rs-anna-de-light"))
    assert dom.find_all(zone("panel")) == []
    assert dom.find_all(attr("data-pk-panel-body")) == []


@pytest.mark.parametrize(
    ("name", "labels"),
    [
        ("panel-anna-de-light", ["Heute", "Gestern", "Letzte 7 Tage", "Älter", "Angeheftet"]),
        ("panel-anna-en-dark-collapsed", ["Today", "Older"]),
    ],
)
def test_panel_groups_take_the_fixed_day_texts(name: str, labels: list[str]) -> None:
    body = _panel_dom(name).find(attr("data-pk-panel-body"))
    headings = body.find_all(tag("h3"))
    assert [h.text() for h in headings] == labels
    for index, heading in enumerate(headings, start=1):
        assert heading.attrs["id"] == f"pk-panel-g{index}"
        assert heading.attrs["class"] == "pk-nav-group"
        assert body.find(attr("aria-labelledby", f"pk-panel-g{index}")).tag == "ul"


def test_panel_period_texts_exist_in_both_languages() -> None:
    for lang in ("de", "en"):
        texts = shell_texts(lang)
        assert all(f"panel_{period}" in texts for period in PANEL_PERIODS)
        assert "{label}" in texts["panel_row_actions"]


def test_panel_rows_mark_the_current_one_and_carry_their_actions() -> None:
    panel = _panel_dom()
    rows = panel.find_all(attr("class", "pk-panel-row"))
    assert len(rows) == 6
    current = panel.find_all(attr("aria-current", "page"))
    assert [a.attrs["href"] for a in current] == ["/c/k3w9"]
    first = rows[0]
    summary = first.find(tag("summary"))
    assert summary.attrs["aria-label"] == "Weitere Aktionen für Angebot Musterfirma"
    assert summary.attrs["data-pk-icon-only"] is None
    rename = first.find(attr("href", "/c/k3w9/rename"))
    assert (rename.tag, rename.attrs["class"], rename.text()) == ("a", "pk-menu-item", "Umbenennen")
    form = first.find(attr("action", "/c/k3w9/delete"))
    assert (form.tag, form.attrs["method"]) == ("form", "post")
    assert form.find(attr("name", "pk_csrf")).attrs["value"] == "csrf-reference-input-0001"
    button = form.find(tag("button"))
    assert "data-pk-destructive" in button.attrs
    assert rows[3].find_all(tag("details")) == []


def test_panel_more_link_and_english_actions_label() -> None:
    more = _panel_dom().find(attr("class", "pk-btn pk-panel-more"))
    assert (more.tag, more.attrs["href"], more.text()) == ("a", "/c", "Alle")
    panel = _panel_dom("panel-anna-en-dark-collapsed")
    assert panel.find_all(attr("class", "pk-btn pk-panel-more")) == []
    summary = panel.find(tag("summary"))
    assert summary.attrs["aria-label"] == "More actions for Quote for Example Ltd"


def test_panel_rows_are_escaped() -> None:
    doc = _input("panel-anna-de-light")
    doc["panel"]["groups"][0]["items"][0]["label"] = "<b>Fett</b> & mehr"
    html = _render(doc)
    assert "&lt;b&gt;Fett&lt;/b&gt; &amp; mehr" in html
    assert "<b>Fett</b>" not in html


def test_panel_rejects_too_many_rows_and_two_current_rows() -> None:
    doc = _input("panel-anna-de-light")
    doc["panel"]["groups"] = [
        {
            "label": f"Gruppe {g}",
            "items": [{"label": f"Zeile {i}", "href": f"/c/{g}-{i}"} for i in range(26)],
        }
        for g in range(2)
    ]
    _rejects(doc, f"52 rows, at most {MAX_PANEL_ROWS}")
    doc = _input("panel-anna-de-light")
    doc["panel"]["groups"][1]["items"][0]["current"] = True
    _rejects(doc, "panel/groups/1/items/0/current")


@pytest.mark.parametrize(
    ("change", "fragment"),
    [
        (lambda p: p["groups"][0].update(label="Heute frei"), "panel/groups/0"),
        (lambda p: p["groups"][4].pop("label"), "panel/groups/4"),
        (lambda p: p["groups"][0].update(period="tomorrow"), "panel/groups/0"),
        (lambda p: p["groups"][0]["items"][0].update(href="javascript:alert(1)"), "href"),
        (lambda p: p["groups"][0]["items"][0]["actions"][0].update(href="//evil.example/"), "href"),
        (lambda p: p.pop("icon"), "icon"),
        (lambda p: p.update(extra=1), "extra"),
    ],
)
def test_panel_input_is_checked(change: Any, fragment: str) -> None:
    doc = _input("panel-anna-de-light")
    change(doc["panel"])
    _rejects(doc, fragment)


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (datetime(2026, 12, 1, 0, 5, tzinfo=UTC), "today"),
        (datetime(2026, 12, 1, 23, 0, tzinfo=UTC), "today"),
        (datetime(2026, 11, 30, 23, 30, tzinfo=UTC), "today"),
        (datetime(2026, 11, 30, 22, 30, tzinfo=UTC), "yesterday"),
        (datetime(2026, 11, 29, 12, 0, tzinfo=UTC), "week"),
        (datetime(2026, 11, 24, 0, 0, tzinfo=timezone(timedelta(hours=1))), "week"),
        (datetime(2026, 11, 23, 22, 0, tzinfo=UTC), "older"),
        (datetime(2025, 1, 1, tzinfo=UTC), "older"),
    ],
)
def test_panel_period_counts_calendar_days_in_the_zone_of_now(
    moment: datetime, expected: str
) -> None:
    now = datetime(2026, 12, 1, 10, 0, tzinfo=timezone(timedelta(hours=1)))
    assert panel_period(moment, now) == expected


def test_panel_period_needs_time_zones() -> None:
    with pytest.raises(ValueError, match="time zone"):
        panel_period(datetime(2026, 12, 1), datetime(2026, 12, 1, tzinfo=UTC))


def test_normalize_drops_the_panel_rows_but_keeps_the_zone() -> None:
    normalized = normalize_shell(_render(_input("panel-anna-de-light")))
    assert "Angebot Musterfirma" not in normalized
    assert '<div class="pk-panel-body" data-pk-panel-body>\n</div>' in normalized
    assert "Gespräche" in normalized


# --- page header, notice, toasts ------------------------------------------------------------


def test_page_header_has_menu_button_back_link_title_and_one_primary_action() -> None:
    header = _dom(_input("rs-anna-de-light")).find(zone("page-header"))
    assert header.tag == "header"
    menu = header.find(attr("class", "pk-menu-button"))
    assert (menu.attrs["href"], menu.attrs["aria-controls"]) == ("#pk-sidebar", "pk-sidebar")
    assert menu.text() == "Menü"
    crumb = header.find(attr("class", "pk-breadcrumb"))
    assert crumb.attrs["aria-label"] == "Brotkrume"
    back = crumb.find(tag("a"))
    assert (back.attrs["href"], back.text()) == (
        "https://studio.example.test/tasks",
        "Zurück zu Studio",
    )
    assert header.find(tag("h1")).text() == "Meine Aufgaben"
    primary = header.find_all(attr("data-pk-variant", "primary"))
    assert len(primary) == 1
    assert primary[0].attrs["href"] == "/tasks/new"


@pytest.mark.parametrize(("lang", "label"), [("de", "Menü"), ("en", "Menu")])
def test_menu_button_reads_menu_and_shows_the_menu_symbol(lang: str, label: str) -> None:
    document = _input("rs-anna-de-light")
    document["locale"] = lang
    assert shell_texts(lang)["menu_button"] == label
    menu = _dom(document).find(zone("page-header")).find(attr("class", "pk-menu-button"))
    assert menu.text() == label
    assert "aria-label" not in menu.attrs
    (symbol,) = menu.find_all(tag("svg"))
    assert (symbol.attrs["aria-hidden"], symbol.attrs["focusable"]) == ("true", "false")
    href = str(symbol.find(tag("use")).attrs["href"])
    assert href == f"/_kit/{__version__}/icons/sprite.svg#pk-icon-menu"
    sprite = (ui_dist_dir() / "icons" / "sprite.svg").read_text(encoding="utf-8")
    assert 'id="pk-icon-menu"' in sprite


def test_notice_zone_only_with_platform_notices() -> None:
    assert not _dom(_input("rs-anna-de-light")).find_all(zone("notice"))
    dom = _dom(_input("notice-anna-de-dark"))
    notice = dom.find(zone("notice"))
    assert notice.attrs["role"] == "status"
    assert "Testbetrieb mit externem Modell." in notice.text()
    found = [e.attrs["data-pk-zone"] for e in dom.iter() if "data-pk-zone" in e.attrs]
    assert found == [*ZONES, "notice"]


def test_toast_regions() -> None:
    toasts = _dom(_input("rs-anna-de-light")).find(attr("id", "pk-toasts"))
    roles = [c.attrs.get("role") for c in toasts.children if isinstance(c, Element)]
    assert roles == ["status", "alert"]


# --- input checks at the boundary ------------------------------------------------------------


def _rejects(document: Any, fragment: str) -> None:
    with pytest.raises(ShellInputError) as caught:
        parse_shell_input(document)
    assert any(fragment in p for p in caught.value.problems), caught.value.problems


def test_rejects_unknown_fields() -> None:
    doc = _input("rs-anna-de-light")
    doc["extra"] = 1
    _rejects(doc, "extra")
    doc = _input("rs-anna-de-light")
    doc["page"]["subtitle"] = "x"
    _rejects(doc, "subtitle")


@pytest.mark.parametrize(
    "href",
    [
        "javascript:alert(1)",
        "//evil.example/",
        "/\\evil.example",
        "http://flow.example.test/",
        "data:text/html,x",
        "/tasks with space",
        "/" + "a" * 2048,
    ],
)
def test_rejects_unsafe_links(href: str) -> None:
    doc = _input("rs-anna-de-light")
    doc["nav"]["groups"][0]["items"][0]["href"] = href
    _rejects(doc, "nav/groups/0/items/0/href")


def test_back_link_must_stay_in_the_named_module() -> None:
    doc = _input("rs-anna-de-light")
    doc["page"]["back"]["href"] = "https://studio.example.test.evil.example/tasks"
    _rejects(doc, "page/back/href")
    doc = _input("rs-anna-de-light")
    doc["page"]["back"]["module"] = "unknown"
    _rejects(doc, "page/back/module")


def test_nav_row_must_name_a_catalog_module() -> None:
    doc = _input("rs-anna-de-light")
    doc["nav"]["groups"][1]["items"][0]["module"] = "unknown"
    _rejects(doc, "nav/groups/1/items/0/module")


def test_rejects_an_invalid_catalog() -> None:
    doc = _input("rs-anna-de-light")
    doc["catalog"]["services"][0]["content_hash"] = "sha256:" + "0" * 64
    _rejects(doc, "catalog/")


def test_branding_is_required_without_catalog_branding() -> None:
    doc = _input("standalone-flow-de-light")
    del doc["branding"]
    _rejects(doc, "branding")


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("locale",), "fr"),
        (("theme",), "blue"),
        (("csrf_token",), "short"),
        (("page", "title"), ""),
        (("page", "title"), "x" * 201),
        (("person", "display_name"), "a\nb"),
        (("person", "roles"), ["r" * 129]),
    ],
)
def test_rejects_out_of_range_values(path: tuple[str, ...], value: Any) -> None:
    doc = _input("rs-anna-de-light")
    target = doc
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    _rejects(doc, "/".join(path))


def test_rejects_non_object_and_oversized_bytes() -> None:
    _rejects([], "object")
    _rejects(b"{" + b" " * (1024 * 1024) + b"}", "too large")
    _rejects(b'{"format": 1, "format": 2}', "duplicate")


def test_parses_bytes() -> None:
    raw = (INPUTS / "rs-anna-de-light.json").read_bytes()
    assert parse_shell_input(raw).document == _input("rs-anna-de-light")


# --- texts -------------------------------------------------------------------------------------


def test_both_languages_carry_the_same_texts() -> None:
    de, en = shell_texts("de"), shell_texts("en")
    assert set(de) == set(en)
    for lang in ("de", "en"):
        raw = yaml.safe_load(
            (contract_dir() / "messages" / f"shell.{lang}.yaml").read_text(encoding="utf-8")
        )
        assert raw["lang"] == lang
        assert raw["texts"] == shell_texts(lang)


def test_kit_templates_are_importable_by_modules() -> None:
    env = shell_environment()
    template = env.from_string('{% from "pk/shell.html" import shell %}{{ shell is defined }}')
    assert template.render() == "True"


# --- normalisation (normalize.md) ------------------------------------------------------------


def test_normalize_rules() -> None:
    html = (
        '<!DOCTYPE html><html lang="de"><head><meta name="papaia-kit" content="9.8.7">'
        "<title>Seite – Flow – Musterfirma</title>"
        '<link rel="stylesheet" href="/_kit/9.8.7/css/papaia-kit.css"></head>'
        '<body><img src="/_kit/brand/logo?v=abcdef0123" alt="">'
        '<details data-pk-zone="switcher"><summary aria-label="Modul wechseln, aktuell: Flow">'
        '<svg><use href="/_kit/9.8.7/icons/sprite.svg#pk-icon-flow"></use></svg>  Flow </summary>'
        '<ul><li><a aria-current="page" href="https://flow.example.test/">'
        '<svg data-pk-current-mark=""><use href="#x"></use></svg>Flow</a></li></ul></details>'
        '<nav data-pk-zone="nav" aria-label="Flow"><ul><li>x</li></ul></nav>'
        '<form><input value="secret-token" name="pk_csrf" type="hidden"></form>'
        '<script nonce="n0nce" src="/a.js"></script>'
        '<main id="pk-main"><p>module content</p></main><!-- comment --></body></html>'
    )
    assert normalize_shell(html).splitlines() == [
        "<!doctype html>",
        '<html lang="de">',
        "<head>",
        '<meta content="{kit}" name="papaia-kit">',
        "<title>",
        "Seite – {module} – Musterfirma",
        "</title>",
        '<link href="/_kit/{kit}/css/papaia-kit.css" rel="stylesheet">',
        "</head>",
        "<body>",
        '<img alt="" src="/_kit/brand/logo?v={hash}">',
        '<details data-pk-zone="switcher">',
        '<summary aria-label="Modul wechseln, aktuell: {module}">',
        "<svg>",
        '<use href="/_kit/{kit}/icons/sprite.svg#pk-icon-{module}">',
        "</use>",
        "</svg>",
        "{module}",
        "</summary>",
        "<ul>",
        "<li>",
        '<a href="https://flow.example.test/">',
        "Flow",
        "</a>",
        "</li>",
        "</ul>",
        "</details>",
        '<nav aria-label="{module}" data-pk-zone="nav">',
        "</nav>",
        "<form>",
        '<input name="pk_csrf" type="hidden" value="{csrf}">',
        "</form>",
        '<script nonce="{nonce}" src="/a.js">',
        "</script>",
        '<main id="pk-main">',
        "</main>",
        "</body>",
        "</html>",
    ]


def test_normalize_is_idempotent() -> None:
    once = normalize_shell(_render(_input("notice-anna-de-dark")))
    assert normalize_shell(once) == once


# --- shipped assets: shell.css and shell.js ---------------------------------------------------


def test_shell_stylesheet_is_shipped_and_layered() -> None:
    dist = ui_dist_dir()
    shell_css = (dist / "css" / "shell.css").read_text(encoding="utf-8")
    combined = (dist / "css" / "papaia-kit.css").read_text(encoding="utf-8")
    assert "@layer pk.shell {" in combined
    assert ".pk-sidebar" in shell_css
    assert "#pk-sidebar:target" in shell_css
    assert "prefers-reduced-motion" in shell_css
    assert "text-overflow" not in shell_css
    # K2: colours, radii and fonts only through var(--pk-*).
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?|oklch)\(", shell_css)
    assert not re.search(r"font-family:(?!\s*var\()|border-radius:\s*[0-9]", shell_css)


def test_shell_script_has_no_dependencies_and_parses() -> None:
    script = ui_dist_dir() / "js" / "shell.js"
    text = script.read_text(encoding="utf-8")
    for forbidden in ("import ", "require(", "eval(", "new Function", "innerHTML", "localStorage"):
        assert forbidden not in text, forbidden
    assert "window.pkShell" in text
    node = shutil.which("node")
    assert node is not None, "node is part of the tool chain (make bootstrap)"
    subprocess.run([node, "--check", str(script)], check=True, capture_output=True)


# --- command line -----------------------------------------------------------------------------


def test_cli_render_prints_the_document(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["shell", "render", "--input", str(INPUTS / "rs-anna-de-light.json")]) == 0
    out = capsys.readouterr().out
    assert normalize_shell(out) == (EXPECTED / "rs-anna-de-light.html").read_text(encoding="utf-8")


def test_cli_render_rejects_a_bad_input(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text('{"format": "papaia.shell-input/1"}', encoding="utf-8")
    assert main(["shell", "render", "--input", str(bad)]) == 1
    assert "required" in capsys.readouterr().err


def test_cli_expected_check_passes_on_the_contract() -> None:
    assert main(["shell", "expected", "--check"]) == 0


def test_cli_expected_check_names_a_stale_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    shutil.copytree(SHELL, tmp_path / "shell")
    stale = tmp_path / "shell" / "expected" / "rs-anna-de-light.html"
    stale.write_text("stale\n", encoding="utf-8")
    assert main(["shell", "expected", "--check", "--contract", str(tmp_path / "shell")]) == 1
    assert "rs-anna-de-light.html" in capsys.readouterr().err
    assert main(["shell", "expected", "--contract", str(tmp_path / "shell")]) == 0
    assert stale.read_text(encoding="utf-8") == (EXPECTED / "rs-anna-de-light.html").read_text(
        encoding="utf-8"
    )


def test_cli_normalize(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    page = tmp_path / "page.html"
    page.write_text(_render(_input("rs-carla-de-light")), encoding="utf-8")
    assert main(["shell", "normalize", str(page)]) == 0
    assert capsys.readouterr().out == (EXPECTED / "rs-carla-de-light.html").read_text(
        encoding="utf-8"
    )


# --- module assets in the head (assets) ---------------------------------------------------


def test_module_assets_follow_the_kit_assets_in_the_head() -> None:
    doc = _input("rs-anna-de-light")
    doc["assets"] = {
        "styles": ["/assets/index-a1.css"],
        "scripts": ["/assets/index-a1.js"],
        "theme_sync": True,
    }
    head = _dom(doc).find(tag("head"))
    tags = [
        (e.tag, e.attrs.get("href") or e.attrs.get("src"))
        for e in head.iter()
        if e.tag in ("link", "script")
    ]
    assert tags == [
        ("link", f"/_kit/{__version__}/css/papaia-kit.css"),
        ("script", f"/_kit/{__version__}/js/shell.js"),
        ("script", f"/_kit/{__version__}/js/theme-sync.js"),
        ("link", "/assets/index-a1.css"),
        ("script", "/assets/index-a1.js"),
    ]
    module = head.find(attr("src", "/assets/index-a1.js"))
    assert module.attrs["type"] == "module"


def test_side_panel_script_follows_theme_sync_and_precedes_module_assets() -> None:
    doc = _input("rs-anna-de-light")
    doc["assets"] = {"scripts": ["/assets/index-a1.js"], "theme_sync": True, "side_panel": True}
    head = _dom(doc).find(tag("head"))
    scripts = [e.attrs.get("src") for e in head.iter() if e.tag == "script"]
    assert scripts == [
        f"/_kit/{__version__}/js/shell.js",
        f"/_kit/{__version__}/js/theme-sync.js",
        f"/_kit/{__version__}/js/side-panel.js",
        "/assets/index-a1.js",
    ]
    side = head.find(attr("src", f"/_kit/{__version__}/js/side-panel.js"))
    assert "defer" in side.attrs
    alone = dict(_input("rs-anna-de-light"), assets={"side_panel": True})
    head = _dom(alone).find(tag("head"))
    assert [e.attrs.get("src") for e in head.iter() if e.tag == "script"] == [
        f"/_kit/{__version__}/js/shell.js",
        f"/_kit/{__version__}/js/side-panel.js",
    ]


def test_without_assets_the_head_is_unchanged() -> None:
    head = _dom(_input("rs-anna-de-light")).find(tag("head"))
    assert len([e for e in head.iter() if e.tag in ("link", "script")]) == 2  # noqa: PLR2004


@pytest.mark.parametrize(
    "value",
    [
        {"styles": ["https://cdn.example.org/x.css"]},
        {"scripts": ["//evil.example/x.js"]},
        {"scripts": ["/x.js?v=1"]},
        {"styles": ["/a.css"] * 2},
        {"styles": [f"/{i}.css" for i in range(5)]},
        {"inline": "alert(1)"},
    ],
)
def test_module_assets_are_own_paths_only(value: dict[str, Any]) -> None:
    doc = _input("rs-anna-de-light")
    doc["assets"] = value
    _rejects(doc, "assets")


def test_generated_shell_texts_for_typescript_are_current() -> None:
    spec = importlib.util.spec_from_file_location("ts_shell", REPO_ROOT / "tools" / "ts_shell.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.main(["--root", str(REPO_ROOT), "--check"]) == 0


# --- version line (section 13) ---------------------------------------------------------------


def _version_line(document: dict[str, Any]) -> str | None:
    found = _dom(document).find(zone("footer")).find_all(attr("class", "pk-version"))
    return found[0].text() if found else None


def _with_core_version(document: dict[str, Any], service_id: str, version: str) -> dict[str, Any]:
    changed = copy.deepcopy(document)
    service = next(s for s in changed["catalog"]["services"] if s["id"] == service_id)
    service["version"] = version
    service["content_hash"] = content_hash(service)
    return changed


def test_version_line_names_platform_and_module() -> None:
    assert _version_line(_input("rs-anna-de-light")) == "papAIa 1.0.0 · Flow 0.4.0"


def test_version_line_without_a_module_version_names_the_platform() -> None:
    assert _version_line(_input("rs-carla-de-light")) == "papAIa 1.0.0"


def test_version_line_without_a_catalog_names_the_module() -> None:
    assert _version_line(_input("standalone-flow-de-light")) == "Flow 0.4.0"


def test_version_line_leaves_out_a_platform_without_one_release() -> None:
    doc = copy.deepcopy(_input("rs-anna-de-light"))
    other = next(s for s in doc["catalog"]["services"] if not s["provider"].startswith("core:"))
    other["provider"] = "core:other"
    other["version"] = "9.9.9"
    other["content_hash"] = content_hash(other)
    assert _version_line(doc) == "Flow 0.4.0"


def test_version_line_leaves_out_unversioned_entries_and_is_absent_without_parts() -> None:
    doc = _input("rs-carla-de-light")
    for service in [s for s in doc["catalog"]["services"] if s["provider"].startswith("core:")]:
        doc = _with_core_version(doc, service["id"], "unversioned")
    assert _version_line(doc) is None


def test_rejects_a_module_version_that_is_not_a_release() -> None:
    doc = _input("rs-anna-de-light")
    doc["module"]["version"] = "latest"
    _rejects(doc, "version")


# --- product name in the brand zone (section 14) ------------------------------------------


def _with_product_branding(document: dict[str, Any], module_id: str) -> dict[str, Any]:
    changed = copy.deepcopy(document)
    changed["catalog"]["branding"] = {"name": "papAIa", "suffix": "by Fidonis GmbH"}
    changed["module"]["id"] = module_id
    return changed


@pytest.mark.parametrize(("module_id", "shown"), [("work", "papAIa Work"), ("me", "papAIa Me")])
def test_brand_names_the_product_while_the_installation_keeps_the_product_name(
    module_id: str, shown: str
) -> None:
    link = _dom(_with_product_branding(_input("rs-anna-de-light"), module_id)).find(zone("brand"))
    a = link.find(tag("a"))
    assert a.find(attr("class", "pk-brand-name")).text() == shown
    assert a.find(attr("class", "pk-brand-product")).text() == shown.rsplit(maxsplit=1)[-1]
    assert a.attrs["aria-label"] == f"{shown} by Fidonis GmbH, Übersicht"


def test_brand_keeps_an_installation_name_of_its_own_alone() -> None:
    brand = _dom(_input("rs-anna-de-light")).find(zone("brand"))
    assert brand.find(attr("class", "pk-brand-name")).text() == "Musterfirma"


def test_brand_leaves_out_modules_without_a_product_name() -> None:
    doc = _with_product_branding(_input("rs-anna-de-light"), "crm")
    assert _dom(doc).find(zone("brand")).find(attr("class", "pk-brand-name")).text() == "papAIa"


def test_switcher_entry_with_an_unknown_symbol_shows_the_fallback() -> None:
    doc = copy.deepcopy(_input("rs-anna-de-light"))
    service = next(s for s in doc["catalog"]["services"] if s.get("ui"))
    service["ui"][0]["icon"] = "briefcase-unknown"
    service["content_hash"] = content_hash(service)
    switcher = _dom(doc).find(zone("switcher"))
    hrefs = [str(u.attrs["href"]) for u in switcher.find(tag("ul")).find_all(tag("use"))]
    assert not any(h.endswith("#pk-icon-briefcase-unknown") for h in hrefs)
    assert any(h.endswith("#pk-icon-layout-grid") for h in hrefs)


# --- row symbols and the rail (section 15) ---------------------------------------------------


def test_overview_row_starts_with_the_house_symbol() -> None:
    nav = _dom(_input("rs-anna-de-light")).find(zone("nav"))
    first = nav.find_all(tag("a"))[0]
    lead = first.find(attr("data-pk-nav-symbol"))
    assert str(lead.find(tag("use")).attrs["href"]).endswith("#pk-icon-house")


def test_row_without_a_symbol_carries_its_letter_hidden_from_assistive_technology() -> None:
    nav = _dom(_input("rs-anna-de-light")).find(zone("nav"))
    row = nav.find(attr("href", "https://me.example.test/reminders"))
    mark = row.find(attr("class", "pk-nav-mark"))
    assert (mark.text(), mark.attrs["aria-hidden"]) == ("E", "true")


@pytest.mark.parametrize(("symbol", "shown"), [("mail", "mail"), ("not-a-symbol", None)])
def test_row_symbol_from_the_input_and_unknown_ones_fall_back_to_the_letter(
    symbol: str, shown: str | None
) -> None:
    doc = copy.deepcopy(_input("rs-anna-de-light"))
    item = doc["nav"]["groups"][0]["items"][0]
    item["symbol"] = symbol
    row = _dom(doc).find(zone("nav")).find(attr("href", item["href"]))
    leads = row.find_all(attr("data-pk-nav-symbol"))
    if shown:
        assert str(leads[0].find(tag("use")).attrs["href"]).endswith(f"#pk-icon-{shown}")
    else:
        assert not leads
        assert row.find(attr("class", "pk-nav-mark")).text()


def test_version_line_names_a_platform_module_by_its_product_name() -> None:
    doc = copy.deepcopy(_input("rs-anna-de-light"))
    doc["module"] = {
        **doc["module"],
        "id": "work",
        "title": {"de": "Arbeitsplatz", "en": "Workplace"},
    }
    assert _version_line(doc) == "papAIa 1.0.0 · Work 0.4.0"
