"""Parity of the Python and the TypeScript binding over every shared vector.

Both bindings test themselves against ``contract/vectors/*.json``. This test
additionally runs the TypeScript package with Node and compares its output with
what the Python package computes for the same input, field by field, so a
vector that both sides misread the same way still shows up as a difference to
the expected values and a divergence shows up here.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime
from typing import Any

import pytest

from papaia_kit.catalog import link_state, parse_services, resolve_from, visible_modules
from papaia_kit.ui import formats
from tests.conftest import REPO_ROOT
from tests.schema_helpers import load_json

VECTORS = REPO_ROOT / "contract" / "vectors"
SCRIPT = REPO_ROOT / "js" / "tools" / "vector-results.ts"


def _python_results() -> dict[str, Any]:
    visible = load_json(VECTORS / "visible_modules.json")
    catalog = parse_services(json.dumps(visible["catalog"]).encode())
    from_doc = load_json(VECTORS / "from.json")
    from_catalog = parse_services(json.dumps(from_doc["catalog"]).encode())

    def returned(value: str) -> dict[str, Any] | None:
        target = resolve_from(from_catalog, value)
        if target is None:
            return None
        return {
            "module": target.module,
            "target": target.target,
            "title": dict(target.title),
            "url": target.url,
            "after_done": target.after_done,
            "running": target.running,
        }

    def moment(vector: dict[str, Any]) -> dict[str, Any]:
        m = formats.format_moment(
            datetime.fromisoformat(vector["value"]),
            kind=vector["kind"],
            lang=vector["lang"],
            time_zone=vector["time_zone"],
        )
        return {
            "weekday": m.weekday,
            "date": m.date,
            "time": m.time,
            "iso": m.iso,
            "text": m.text,
            "html": formats.moment_html(m),
        }

    format_doc = load_json(VECTORS / "formats.json")["vectors"]

    return {
        "visible": {
            c["name"]: [s.id for s in visible_modules(catalog, c["roles"])]
            for c in visible["visible"]
        },
        "links": {
            c["name"]: str(link_state(catalog, c["surface"], c["roles"])) for c in visible["links"]
        },
        "from": {c["name"]: returned(c["from"]) for c in from_doc["cases"]},
        "moments": {v["name"]: moment(v) for v in format_doc["moments"]},
        "numbers": {
            v["name"]: formats.format_number(v["value"], v["lang"], v["decimals"])
            for v in format_doc["numbers"]
        },
    }


@pytest.fixture(scope="module")
def typescript_results() -> dict[str, Any]:
    node = shutil.which("node")
    assert node is not None, "node is required for the parity check (make bootstrap)"
    completed = subprocess.run(  # noqa: S603 - fixed script path, no shell
        [node, str(SCRIPT)],
        cwd=REPO_ROOT / "js",
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    result: dict[str, Any] = json.loads(completed.stdout)
    return result


@pytest.mark.parametrize("part", ["visible", "links", "from", "moments", "numbers"])
def test_python_and_typescript_agree(typescript_results: dict[str, Any], part: str) -> None:
    python = _python_results()[part]
    typescript = typescript_results[part]
    assert typescript.keys() == python.keys()
    for name, value in python.items():
        assert typescript[name] == value, name
