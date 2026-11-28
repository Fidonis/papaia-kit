"""target_url and delegation_url against the shared vectors contract/vectors/from.json."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlsplit

import pytest

import papaia_kit.ui
from papaia_kit.catalog import parse_services, resolve_from
from papaia_kit.ui.address import delegation_url, target_url
from tests.conftest import REPO_ROOT
from tests.schema_helpers import load_json

VECTORS: dict[str, Any] = load_json(REPO_ROOT / "contract" / "vectors" / "from.json")
CATALOG = parse_services(json.dumps(VECTORS["catalog"]).encode())
HOSTS = {urlsplit(s.public_url).netloc for s in CATALOG.surfaces}


def test_delegation_vectors_have_unique_names() -> None:
    names = [c["name"] for c in VECTORS["delegation"]]
    assert len(names) == len(set(names))


@pytest.mark.parametrize("case", VECTORS["delegation"], ids=lambda c: c["name"])
def test_delegation_vectors(case: dict[str, Any]) -> None:
    assert delegation_url(CATALOG, case["holder"], case["return_to"]) == case["expect"]


def test_every_delegation_address_stays_on_a_catalog_host() -> None:
    for case in VECTORS["delegation"]:
        url = delegation_url(CATALOG, case["holder"], case["return_to"])
        if url is not None:
            parts = urlsplit(url)
            assert parts.scheme == "https"
            assert parts.netloc in HOSTS
            assert not parts.fragment


@pytest.mark.parametrize("value", [None, 1, b"me:delegations:-", ["me", "delegations", "-"]])
def test_non_string_return_to_is_discarded(value: object) -> None:
    assert delegation_url(CATALOG, "flow", value) is None


def test_target_url_resolves_like_the_return_path() -> None:
    # target_url builds the same address resolve_from returns for the same value.
    for case in VECTORS["cases"]:
        module, _, rest = case["from"].partition(":")
        target, _, key = rest.partition(":")
        url = target_url(CATALOG, module, target, key)
        expect = case["expect"]
        if expect is None:
            assert url is None, case["name"]
        else:
            assert url == expect["url"], case["name"]


def test_target_url_builds_a_link_with_from() -> None:
    url = target_url(CATALOG, "studio", "handover", "h1", from_value="data:analysis:a1~2")
    assert url == "https://studio.example.org/handover/h1?from=data:analysis:a1~2"
    assert target_url(CATALOG, "studio", "handover", "h1", from_value="//evil") is None
    assert target_url(CATALOG, "studio", "nothing", "h1") is None
    assert target_url(CATALOG, "flow", "tasks") == "https://flow.example.org/tasks"


def test_target_url_of_a_stopped_module_is_built_for_the_locked_link() -> None:
    assert target_url(CATALOG, "knowledge-map", "topic", "t1") == (
        "https://knowledge-map.example.org/topics/t1"
    )
    back = resolve_from(CATALOG, "knowledge-map:topic:t1")
    assert back is not None
    assert back.running is False


def test_the_kit_has_one_return_path_resolver() -> None:
    # The return parameter is resolved in papaia_kit.catalog only.
    assert not hasattr(papaia_kit.ui, "resolve_from")
    assert not hasattr(papaia_kit.ui.address, "resolve_from") or (
        papaia_kit.ui.address.resolve_from is resolve_from
    )
