"""resolve_from against the shared vectors ``contract/vectors/from.json``."""

from __future__ import annotations

import json
from typing import Any

import pytest

from papaia_kit.catalog import MAX_FROM_LENGTH, ReturnTarget, parse_services, resolve_from
from tests.conftest import REPO_ROOT
from tests.schema_helpers import load_json

VECTORS: dict[str, Any] = load_json(REPO_ROOT / "contract" / "vectors" / "from.json")
CATALOG = parse_services(json.dumps(VECTORS["catalog"]).encode())


def _as_vector(target: ReturnTarget | None) -> dict[str, Any] | None:
    if target is None:
        return None
    return {
        "module": target.module,
        "target": target.target,
        "url": target.url,
        "after_done": target.after_done,
        "running": target.running,
    }


def test_vectors_format() -> None:
    assert VECTORS["format"] == "papaia.vectors.from/1"
    names = [c["name"] for c in VECTORS["cases"]]
    assert len(names) == len(set(names))
    # The three foreign values of PLT-60-A3 are part of the shared vectors.
    values = {c["from"]: c["expect"] for c in VECTORS["cases"]}
    for foreign in ("https://example.org", "//example.org", "unbekannt:x:1"):
        assert values[foreign] is None


@pytest.mark.parametrize("case", VECTORS["cases"], ids=lambda c: c["name"])
def test_from_vectors(case: dict[str, Any]) -> None:
    assert _as_vector(resolve_from(CATALOG, case["from"])) == case["expect"]


def test_resolved_target_carries_the_module_title() -> None:
    target = resolve_from(CATALOG, "assistant:conversation:abc")
    assert target is not None
    assert target.title == {"de": "Assistant", "en": "Assistant"}


def test_every_resolved_address_stays_on_the_module_host() -> None:
    for case in VECTORS["cases"]:
        target = resolve_from(CATALOG, case["from"])
        if target is None:
            continue
        surface = CATALOG.surface(target.module)
        assert surface is not None
        assert target.url.startswith(surface.public_url.rstrip("/") + "/")


def test_missing_value_is_no_return_target() -> None:
    assert resolve_from(CATALOG, None) is None


def test_value_longer_than_the_bound_is_discarded_before_parsing() -> None:
    value = "flow:task:" + "a" * (MAX_FROM_LENGTH - len("flow:task:") + 1)
    assert resolve_from(CATALOG, value) is None


@pytest.mark.parametrize("value", [b"flow:task:abc", 1, ["flow:task:abc"]])
def test_value_must_be_text(value: Any) -> None:
    with pytest.raises(TypeError):
        resolve_from(CATALOG, value)


def test_stopped_module_resolves_as_a_locked_link() -> None:
    # Interface spec 2.4: the link stays visible, locked, with the module title.
    target = resolve_from(CATALOG, "knowledge-map:topic:abc")
    assert target is not None
    assert target.running is False
    assert target.label("de") == "Wissenslandkarte"
    assert target.label("en") == "Knowledge map"


def test_label_falls_back_to_german() -> None:
    target = resolve_from(CATALOG, "me:memory:-")
    assert target is not None
    assert target.label("en") == "My area"
    assert target.label("fr") == "Mein Bereich"
