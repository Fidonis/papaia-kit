"""Response of ``GET /healthz`` (schema ``healthz.v1``)."""

from __future__ import annotations

import json
import re
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from tests.conftest import REPO_ROOT

SCHEMA_PATH = REPO_ROOT / "schemas" / "healthz.v1.schema.json"


def _validator() -> Draft202012Validator:
    doc: dict[str, Any] = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(doc)
    return Draft202012Validator(doc)


def test_schema_names_its_file_and_has_a_changelog_entry() -> None:
    doc = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert doc["$id"].endswith("/" + SCHEMA_PATH.name)
    changelog = (REPO_ROOT / "schemas" / "CHANGELOG.md").read_text(encoding="utf-8")
    version = re.escape(doc["x-papaia-schema-version"])
    assert re.search(rf"^## healthz\.v1 {version} ", changelog, re.MULTILINE)


@pytest.mark.parametrize("status", ["ok", "degraded", "down"])
def test_status_values_are_valid(status: str) -> None:
    assert _validator().is_valid({"status": status})


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"status": "unhealthy"},
        {"status": "ok", "version": "1.2.3"},
        {"status": "degraded", "reason": "database unreachable"},
        {"status": "ok", "modules": {"flow": "ok"}},
    ],
)
def test_anything_beyond_the_state_is_rejected(body: dict[str, Any]) -> None:
    assert not _validator().is_valid(body)
