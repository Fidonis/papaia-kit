"""The one data class scale of the platform (schemas/data-classes.json) and its helper."""

from __future__ import annotations

import itertools
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import papaia_kit
from papaia_kit import data_classes
from papaia_kit.data_classes import UnknownDataClassError
from tests.conftest import REPO_ROOT

# The order is the contract (spec V-04); it is written out here on purpose so that a
# reordering of the file fails this test instead of silently changing every comparison.
EXPECTED_ORDER = (
    "public",
    "internal",
    "partner_contact",
    "personal",
    "employee",
    "confidential",
    "special",
    "professional_secret",
)
ME_CONTRACT_V1 = ("public", "internal", "confidential", "personal", "special")

PAIRS = list(itertools.product(EXPECTED_ORDER, repeat=2))
INVALID = ["", "Public", " public", "public ", "secret", "restricted", "PERSONAL", None, 3, 0.5]


def _file() -> Any:
    return json.loads((REPO_ROOT / "schemas" / "data-classes.json").read_text(encoding="utf-8"))


def _sign(value: int) -> int:
    return (value > 0) - (value < 0)


# --- the file -------------------------------------------------------------------------


def test_file_lists_exactly_eight_classes_in_order() -> None:
    document = _file()
    assert document["format"] == "papaia.data-classes/1"
    assert tuple(entry["id"] for entry in document["classes"]) == EXPECTED_ORDER


@pytest.mark.parametrize("index", range(len(EXPECTED_ORDER)))
def test_every_class_has_id_titles_and_definitions(index: int) -> None:
    entry = _file()["classes"][index]
    assert set(entry) == {"id", "title", "definition"}
    for field in ("title", "definition"):
        assert set(entry[field]) == {"de", "en"}
        for text in entry[field].values():
            assert isinstance(text, str)
            assert text == text.strip()
            assert text
    assert len(entry["title"]["de"]) <= 80
    assert len(entry["title"]["en"]) <= 80


def test_titles_are_unique_per_language() -> None:
    classes = _file()["classes"]
    for language in ("de", "en"):
        titles = [entry["title"][language] for entry in classes]
        assert len(set(titles)) == len(titles)


def test_mapping_tables_cover_the_five_level_scale_and_studio() -> None:
    mappings = {mapping["id"]: mapping for mapping in _file()["mappings"]}
    assert set(mappings) == {"me-contract-v1", "studio"}
    me = mappings["me-contract-v1"]
    assert tuple(me["source_levels"]) == ME_CONTRACT_V1
    assert tuple(mappings["studio"]["source_levels"]) == EXPECTED_ORDER


@pytest.mark.parametrize("mapping_index", [0, 1])
def test_mapping_tables_are_complete_and_point_into_the_scale(mapping_index: int) -> None:
    mapping = _file()["mappings"][mapping_index]
    assert set(mapping) == {"id", "title", "source", "source_levels", "map"}
    assert set(mapping["title"]) == {"de", "en"}
    assert mapping["source"]
    assert len(set(mapping["source_levels"])) == len(mapping["source_levels"])
    assert set(mapping["map"]) == set(mapping["source_levels"])
    assert set(mapping["map"].values()) <= set(EXPECTED_ORDER)


def test_the_file_is_reached_through_the_schema_directory() -> None:
    assert (papaia_kit.schemas_dir() / "data-classes.json").is_file()


# --- the helper -----------------------------------------------------------------------


def test_helper_reads_the_scale_from_the_file() -> None:
    scale = data_classes.scale()
    assert tuple(entry.id for entry in scale) == EXPECTED_ORDER
    assert data_classes.ids() == EXPECTED_ORDER
    assert [entry.rank for entry in scale] == list(range(len(EXPECTED_ORDER)))
    first = _file()["classes"][0]
    assert scale[0].title == first["title"]
    assert scale[0].definition == first["definition"]


def test_lowest_and_highest() -> None:
    assert data_classes.lowest().id == "public"
    assert data_classes.highest().id == "professional_secret"


@pytest.mark.parametrize(("left", "right"), PAIRS)
def test_every_pair_compares_by_position(left: str, right: str) -> None:
    expected = _sign(EXPECTED_ORDER.index(left) - EXPECTED_ORDER.index(right))
    assert data_classes.compare(left, right) == expected
    assert data_classes.compare(right, left) == -expected
    assert data_classes.at_most(left, right) is (expected <= 0)
    assert data_classes.exceeds(left, right) is (expected > 0)


@pytest.mark.parametrize(("left", "right"), PAIRS)
def test_entries_order_like_their_ids(left: str, right: str) -> None:
    a, b = data_classes.parse(left), data_classes.parse(right)
    position = EXPECTED_ORDER.index(left) - EXPECTED_ORDER.index(right)
    assert (a < b) is (position < 0)
    assert (a <= b) is (position <= 0)
    assert (a > b) is (position > 0)
    assert (a >= b) is (position >= 0)
    assert (a == b) is (position == 0)


def test_comparison_is_not_alphabetical() -> None:
    # "employee" < "internal" alphabetically, but employee data is more sensitive.
    assert data_classes.compare("employee", "internal") == 1
    assert data_classes.compare("confidential", "personal") == 1


def test_compare_accepts_parsed_entries() -> None:
    special = data_classes.parse("special")
    assert data_classes.compare(special, "personal") == 1
    assert data_classes.at_most("personal", special)


@pytest.mark.parametrize("value", INVALID)
def test_unknown_class_is_rejected(value: object) -> None:
    with pytest.raises(UnknownDataClassError):
        data_classes.parse(value)
    with pytest.raises(UnknownDataClassError):
        data_classes.compare(value, "public")
    with pytest.raises(UnknownDataClassError):
        data_classes.compare("public", value)
    with pytest.raises(UnknownDataClassError):
        data_classes.at_most(value, "professional_secret")
    with pytest.raises(UnknownDataClassError):
        data_classes.exceeds("public", value)


def test_unknown_class_error_is_a_value_error_and_short() -> None:
    long_value = "x" * 10_000
    with pytest.raises(ValueError, match="unknown data class") as exc:
        data_classes.parse(long_value)
    assert len(str(exc.value)) < 200


def test_ordering_against_other_types_is_refused() -> None:
    public = data_classes.parse("public")
    with pytest.raises(TypeError):
        _ = public < "internal"


def test_highest_of_several() -> None:
    assert data_classes.highest_of(["internal", "special", "personal"]).id == "special"
    assert data_classes.highest_of(["public"]).id == "public"
    with pytest.raises(ValueError, match="no data class"):
        data_classes.highest_of([])
    with pytest.raises(UnknownDataClassError):
        data_classes.highest_of(["internal", "top_secret"])


@pytest.mark.parametrize("level", ME_CONTRACT_V1)
def test_five_level_scale_maps_to_the_same_name(level: str) -> None:
    assert data_classes.from_scale("me-contract-v1", level).id == level


@pytest.mark.parametrize("level", EXPECTED_ORDER)
def test_studio_levels_map_to_the_same_name(level: str) -> None:
    assert data_classes.from_scale("studio", level).id == level


def test_mapping_rejects_levels_outside_the_source_scale() -> None:
    # partner_contact exists on the platform scale but never on the five-level scale.
    with pytest.raises(UnknownDataClassError):
        data_classes.from_scale("me-contract-v1", "partner_contact")
    with pytest.raises(UnknownDataClassError):
        data_classes.from_scale("me-contract-v1", "PUBLIC")


def test_mapping_rejects_unknown_scales() -> None:
    with pytest.raises(ValueError, match="unknown source scale"):
        data_classes.from_scale("legacy", "public")


def test_loader_rejects_a_malformed_file(tmp_path: Path) -> None:
    document = _file()
    document["classes"][1], document["classes"][2] = document["classes"][2], document["classes"][1]
    document["classes"].append(dict(document["classes"][0]))
    path = tmp_path / "data-classes.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate data class"):
        data_classes.load(path)


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.update(extra=True),
        lambda d: d.update(format="papaia.data-classes/2"),
        lambda d: d["classes"][0].update(rank=0),
        lambda d: d["classes"][0]["title"].pop("en"),
        lambda d: d["classes"][0]["definition"].update(de=""),
        lambda d: d["mappings"][0]["map"].update(public="top"),
        lambda d: d["mappings"][0]["map"].pop("special"),
    ],
)
def test_loader_rejects_unknown_fields_and_gaps(
    tmp_path: Path, change: Callable[[Any], object]
) -> None:
    document = _file()
    change(document)
    path = tmp_path / "data-classes.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ValueError):
        data_classes.load(path)
