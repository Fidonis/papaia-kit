"""Composed reference pages and the generated-contract check (oberflaeche 3.5, 3.8, UXB-P12)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from papaia_kit import contract_dir
from papaia_kit.cli import main
from papaia_kit.ui.composed import PAGES, composed_page
from papaia_kit.ui.specimen import SpecimenError
from tests.shell_dom import Element, parse

CONTRACT = contract_dir()
PAGE_DIR = CONTRACT / "examples" / "pages"
ROOT = Path(__file__).parent.parent


def _root(page: str) -> Element:
    return parse(page.split("\n", 1)[1] if page.startswith("<!doctype") else page)


def _main(page: str) -> Element:
    return _root(page).find(lambda e: e.tag == "main")


def _classes(element: Element) -> set[str]:
    return set((element.attrs.get("class") or "").split())


def test_the_five_pages_are_named_in_the_contract() -> None:
    assert PAGES == ("overview", "settings", "list", "state", "data")


@pytest.mark.parametrize("name", PAGES)
@pytest.mark.parametrize("lang", ["de", "en"])
def test_committed_page_files_equal_the_rendering(name: str, lang: str) -> None:
    committed = (PAGE_DIR / f"{name}.{lang}.html").read_text("utf-8")
    assert committed == composed_page(name, lang=lang, theme="light")


def test_pages_command_checks_the_committed_files() -> None:
    assert main(["specimen", "pages", "--check"]) == 0


def test_pages_check_fails_on_a_stale_file(tmp_path: Path) -> None:
    shutil.copytree(PAGE_DIR, tmp_path / "examples" / "pages")
    stale = tmp_path / "examples" / "pages" / "list.de.html"
    stale.write_text(stale.read_text("utf-8").replace("Rechnung", "Quittung"), "utf-8")
    assert main(["specimen", "pages", "--check", "--out", str(tmp_path)]) == 1
    assert main(["specimen", "pages", "--out", str(tmp_path)]) == 0
    assert main(["specimen", "pages", "--check", "--out", str(tmp_path)]) == 0


@pytest.mark.parametrize("name", PAGES)
@pytest.mark.parametrize("lang", ["de", "en"])
def test_every_page_is_a_whole_shell_document(name: str, lang: str) -> None:
    page = composed_page(name, lang=lang, theme="dark")
    root = _root(page)
    assert root.find(lambda e: e.tag == "html").attrs["lang"] == lang
    assert root.find(lambda e: e.tag == "html").attrs["data-theme"] == "dark"
    assert len(root.find_all(lambda e: e.tag == "h1")) == 1
    assert len(root.find_all(lambda e: e.tag == "main")) == 1
    # Strict content security policy: no script element in the content, no inline style or handler.
    content = str(page).split('<main id="pk-main"', 1)[1]
    assert "<script" not in content
    assert not re.search(r"\sstyle=|\son[a-z]+=", page)
    primaries = _root(page).find_all(
        lambda e: (
            e.attrs.get("data-pk-variant") == "primary"
            and any(a.attrs.get("data-pk-zone") == "page-header" for a in _ancestors(e))
        )
    )
    assert len(primaries) <= 1


def _ancestors(element: Element) -> list[Element]:
    out: list[Element] = []
    node = element.parent
    while node is not None:
        out.append(node)
        node = node.parent
    return out


def test_overview_shows_tiles_tasks_and_group_cards() -> None:
    main_el = _main(composed_page("overview", lang="de", theme="light"))
    states = {
        t.attrs.get("data-pk-state") for t in main_el.find_all(lambda e: "pk-tile" in _classes(e))
    }
    assert states == {"open", "no_access", "stopped"}
    assert main_el.find_all(lambda e: "pk-section-count" in _classes(e))
    assert main_el.find_all(lambda e: "data-pk-weekday" in e.attrs)
    assert len(main_el.find_all(lambda e: "pk-card" in _classes(e))) >= 2


def test_settings_shows_groups_ordered_choice_actions_and_error_summary() -> None:
    main_el = _main(composed_page("settings", lang="de", theme="light"))
    assert len(main_el.find_all(lambda e: e.tag == "fieldset")) >= 3
    assert main_el.find_all(lambda e: e.tag == "input" and e.attrs.get("type") == "checkbox")
    assert main_el.find_all(lambda e: e.tag == "input" and e.attrs.get("type") == "radio")
    order = main_el.find(lambda e: "data-pk-order" in e.attrs)
    names = {b.attrs.get("name") for b in order.find_all(lambda e: e.tag == "button")}
    assert names == {"up", "down"}
    assert main_el.find_all(lambda e: "pk-form-actions" in _classes(e))
    summary = main_el.find(lambda e: "pk-error-summary" in _classes(e))
    targets = {str(a.attrs["href"])[1:] for a in summary.find_all(lambda e: e.tag == "a")}
    ids = {
        e.attrs.get("id") for e in main_el.find_all(lambda e: e.attrs.get("aria-invalid") == "true")
    }
    assert targets and targets <= ids


def test_list_shows_a_table_with_row_menus_and_a_pager() -> None:
    main_el = _main(composed_page("list", lang="en", theme="light"))
    assert main_el.find_all(lambda e: "pk-table" in _classes(e))
    assert len(main_el.find_all(lambda e: "pk-menu" in _classes(e))) >= 3
    assert main_el.find_all(lambda e: "pk-pager" in _classes(e))


def test_state_page_shows_not_found_and_empty() -> None:
    main_el = _main(composed_page("state", lang="de", theme="light"))
    assert main_el.find_all(lambda e: "pk-state-page" in _classes(e))
    assert main_el.find_all(lambda e: e.attrs.get("data-pk-state") == "empty")


def test_unknown_page_language_and_theme_are_refused() -> None:
    with pytest.raises(SpecimenError, match="page"):
        composed_page("dashboard", lang="de", theme="light")
    with pytest.raises(SpecimenError, match="lang"):
        composed_page("list", lang="fr", theme="light")
    with pytest.raises(SpecimenError, match="theme"):
        composed_page("list", lang="de", theme="sepia")


def test_page_command_prints_a_composed_page(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["specimen", "page", "--page", "settings", "--lang", "en"]) == 0
    out = capsys.readouterr().out
    assert out == composed_page("settings", lang="en", theme="light")
    with pytest.raises(SystemExit) as exit_info:
        main(["specimen", "page", "--page", "nope"])
    assert exit_info.value.code == 2


def test_page_command_needs_a_module_or_a_page(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["specimen", "page"]) == 2
    assert "--module or --page" in capsys.readouterr().err


def test_make_check_fails_on_stale_expected_values(tmp_path: Path) -> None:
    """``make check`` covers every generated contract file; CONTRACT_DIR points it at a copy."""
    for name in ("specimen-expected", "base-expected"):
        for theme in ("light", "dark"):
            shutil.copy(CONTRACT / f"{name}.{theme}.json", tmp_path)
    shutil.copytree(PAGE_DIR, tmp_path / "examples" / "pages")
    env = {k: v for k, v in os.environ.items() if not k.startswith("MAKE")}

    def make_check() -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - fixed argv
            ["make", "-s", "check", f"CONTRACT_DIR={tmp_path}"],  # noqa: S607 - make from PATH
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=300,
        )

    assert make_check().returncode == 0
    stale = tmp_path / "specimen-expected.dark.json"
    stale.write_text(stale.read_text("utf-8").replace('"light"', '"dark"', 1) + " ", "utf-8")
    result = make_check()
    assert result.returncode != 0
    assert "specimen-expected.dark.json" in result.stderr


@pytest.mark.parametrize("lang", ["de", "en"])
def test_data_page_names_the_flow_module_flow(lang: str) -> None:
    main_el = _main(composed_page("data", lang=lang, theme="light"))
    heading = main_el.find(lambda e: e.attrs.get("id") == "dt-flow")
    assert heading.text().strip() == "Flow"
