"""Administration map (contract/admin-map.yaml) and dependent places (contract/depends-on.yaml)."""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator

from papaia_kit.catalog import Catalog, parse_services
from papaia_kit.ui.admin_map import (
    AdminMapError,
    entry_url,
    load_admin_map,
    load_depends_on,
    unmapped_admin_pages,
)
from papaia_kit.ui.pages import load_part, union
from tests.conftest import FIXTURES, REPO_ROOT
from tests.schema_helpers import load_json

CONTRACT = REPO_ROOT / "contract"
VECTORS: dict[str, Any] = load_json(CONTRACT / "vectors" / "from.json")
CATALOG = parse_services(json.dumps(VECTORS["catalog"]).encode())


def _catalog_without(module: str) -> Catalog:
    document = copy.deepcopy(VECTORS["catalog"])
    document["services"] = [s for s in document["services"] if s["id"] != module]
    return parse_services(json.dumps(document).encode())


@pytest.mark.parametrize("name", ["admin-map", "depends-on"])
def test_files_match_their_schema(name: str) -> None:
    schema = json.loads((CONTRACT / f"{name}.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    document = yaml.safe_load((CONTRACT / f"{name}.yaml").read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(document)


def test_entries_are_the_same_in_every_module() -> None:
    admin = load_admin_map()
    assert admin.group_title == {"de": "Verwaltung", "en": "Administration"}
    for module in ("studio", "flow", "assistant"):
        ids = [e.id for e in admin.entries_for(module)]
        assert ids == ["emergency_stop", "integrations", "settings", "audit_log", "roles"]
        first = admin.entries_for(module)[0]
        assert (first.title["de"], first.path) == ("Not-Aus", "/admin/emergency-stop")
    assert [e.id for e in admin.entries_for("data")] == [
        "integrations",
        "settings",
        "audit_log",
        "roles",
    ]
    assert admin.entries_for("me") == ()
    assert admin.entries_for("manager") == ()


def test_fixed_paths_and_review_group() -> None:
    admin = load_admin_map()
    paths = {e.id: e.path for e in admin.entries}
    assert paths["integrations"] == "/admin/integrations"
    assert paths["settings"] == "/admin/settings"
    assert paths["audit_log"] is None
    assert admin.review_path == "/reviews"
    assert admin.review_title["de"] == "Prüfen"


def test_audit_log_row_points_to_the_manager() -> None:
    admin = load_admin_map()
    (audit,) = [e for e in admin.entries if e.id == "audit_log"]
    assert audit.title["de"] == "Audit-Log (in Manager)"
    assert entry_url(CATALOG, "flow", audit) == "https://manager.example.org/audit?module=flow"
    assert entry_url(_catalog_without("manager"), "flow", audit) is None
    (settings,) = [e for e in admin.entries if e.id == "settings"]
    assert entry_url(CATALOG, "flow", settings) == "https://flow.example.org/admin/settings"


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("/admin/halt", "https://flow.example.org/admin/emergency-stop"),
        ("/admin/stop", "https://flow.example.org/admin/emergency-stop"),
        ("/admin/connections", "https://flow.example.org/admin/integrations"),
        ("/admin/audit", "https://manager.example.org/audit?module=flow"),
        ("/review", "https://flow.example.org/reviews"),
        ("/admin/settings", None),
        ("/tasks", None),
    ],
)
def test_old_paths_redirect_permanently(old: str, new: str | None) -> None:
    admin = load_admin_map()
    assert admin.redirect_status == 308
    assert admin.redirect(CATALOG, "flow", old) == new


def test_every_task_has_exactly_one_place() -> None:
    admin = load_admin_map()
    ids = [t.id for t in admin.tasks]
    assert len(ids) == len(set(ids))
    assert {t.place for t in admin.tasks} == {"manager", "me", "module"}
    roles = {t.id: t.role for t in admin.tasks}
    assert roles["users_and_roles"] == "papaia-admin"
    assert roles["studio_build_level"] == "papaia-admin"


def test_admin_map_rejects_unknown_fields_and_duplicates(tmp_path: Any) -> None:
    document = yaml.safe_load((CONTRACT / "admin-map.yaml").read_text(encoding="utf-8"))
    broken = copy.deepcopy(document)
    broken["entries"][0]["colour"] = "red"
    path = tmp_path / "admin-map.yaml"
    path.write_text(yaml.safe_dump(broken), encoding="utf-8")
    with pytest.raises(AdminMapError, match="colour"):
        load_admin_map(path)
    twice = copy.deepcopy(document)
    twice["tasks"].append(dict(twice["tasks"][0]))
    path.write_text(yaml.safe_dump(twice), encoding="utf-8")
    with pytest.raises(AdminMapError, match="install_module"):
        load_admin_map(path)
    late = copy.deepcopy(document)
    late["entries"].insert(0, late["entries"].pop(0 + 1))
    path.write_text(yaml.safe_dump(late), encoding="utf-8")
    with pytest.raises(AdminMapError, match="first"):
        load_admin_map(path)


def test_admin_pages_without_a_row_are_reported() -> None:
    admin = load_admin_map()
    part = load_part((FIXTURES / "pages" / "studio.yaml").read_bytes())
    assert unmapped_admin_pages(admin, union([part]), CATALOG) == ()
    part["pages"].append(
        {
            "module": "studio",
            "path": "/admin/people",
            "title_key": "admin.people",
            "nav_group": "nav.admin",
            "kinds": ["tabelle"],
            "needs_neighbours": False,
            "person": "dora",
        }
    )
    assert unmapped_admin_pages(admin, union([part]), CATALOG) == (("studio", "/admin/people"),)


def test_places_of_a_missing_module() -> None:
    depends = load_depends_on()
    without_data = _catalog_without("data")
    places = depends.missing(without_data, "studio")
    assert {p.place for p in places} == {"data_handover", "data_sources", "my_tasks_data"}
    assert all(p.needs == "data" for p in places)
    # Data is stopped in the vector catalog: a locked link, not the "not set up" sentence.
    assert depends.missing(CATALOG, "studio") == ()
    assert depends.sentence("de", "Data") == "Data ist in dieser Installation nicht eingerichtet."
    assert depends.sentence("en", "Data") == "Data is not set up in this installation."
    with pytest.raises(ValueError, match="language"):
        depends.sentence("fr", "Data")


def test_every_place_names_two_different_modules() -> None:
    for place in load_depends_on().places:
        assert place.module != place.needs


def _admin_row(path: str) -> dict[str, Any]:
    return {
        "module": "studio",
        "path": path,
        "title_key": "admin.extra",
        "nav_group": "nav.admin",
        "kinds": ["tabelle"],
        "needs_neighbours": False,
        "person": "dora",
    }


def test_admin_overview_at_admin_url_is_mapped() -> None:
    admin = load_admin_map()
    part = load_part((FIXTURES / "pages" / "studio.yaml").read_bytes())
    part["pages"].append(_admin_row("/admin"))
    assert unmapped_admin_pages(admin, union([part]), CATALOG) == ()
    # Without the module in the catalog its admin_url is unknown.
    assert unmapped_admin_pages(admin, union([part]), _catalog_without("studio")) == (
        ("studio", "/admin"),
    )


def test_domain_page_of_one_module_counts_only_for_that_module(tmp_path: Any) -> None:
    document = yaml.safe_load((CONTRACT / "admin-map.yaml").read_text(encoding="utf-8"))
    document["tasks"].append(
        {
            "id": "assistant_models",
            "place": "module",
            "module": "assistant",
            "path": "/admin/models",
            "role": "module:admin",
        }
    )
    path = tmp_path / "admin-map.yaml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    admin = load_admin_map(path)
    part = load_part((FIXTURES / "pages" / "studio.yaml").read_bytes())
    part["pages"].append(_admin_row("/admin/models"))
    assert unmapped_admin_pages(admin, union([part]), CATALOG) == (("studio", "/admin/models"),)


def test_module_field_only_for_module_tasks(tmp_path: Any) -> None:
    document = yaml.safe_load((CONTRACT / "admin-map.yaml").read_text(encoding="utf-8"))
    document["tasks"].append(
        {
            "id": "x_backup",
            "place": "manager",
            "module": "flow",
            "path": "/backup",
            "role": "papaia-operator",
        }
    )
    path = tmp_path / "admin-map.yaml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    with pytest.raises(AdminMapError, match="x_backup"):
        load_admin_map(path)


@pytest.mark.parametrize("module", ["Studio", "studio&x=1", "../studio", "studio\n", ""])
def test_manager_link_rejects_a_bad_module_id(module: str) -> None:
    admin = load_admin_map()
    audit = next(e for e in admin.entries if e.target is not None and e.filter_module)
    with pytest.raises(ValueError, match="module id"):
        entry_url(CATALOG, module, audit)
