"""Shared vectors of the error envelope (contract/vectors/errors.json) and the TS data file.

The vectors hold the TypeScript binding (js/src/errors.ts) to the results of
papaia_kit.errors; js/src/errors-data.ts carries the catalogue it reads. Both
files are generated and must be current.
"""

from __future__ import annotations

import importlib.util
import json
from types import ModuleType

from papaia_kit.errors import load_catalog
from tests.conftest import REPO_ROOT


def _tool(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / "tools" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_vectors_are_current() -> None:
    assert _tool("error_vectors").main(["--root", str(REPO_ROOT), "--check"]) == 0


def test_the_typescript_data_is_current() -> None:
    assert _tool("ts_errors").main(["--root", str(REPO_ROOT), "--check"]) == 0


def test_the_vectors_cover_parse_and_display() -> None:
    data = json.loads((REPO_ROOT / "contract" / "vectors" / "errors.json").read_text("utf-8"))
    assert {c["ok"] for c in data["parse"]} == {True, False}
    codes = {c["code"] for c in data["display"]}
    assert {"WORK-MAIL-002", "WORK-MCP-101", "WORK-FOO-001"} <= codes


def test_the_typescript_data_carries_every_code_and_text() -> None:
    text = (REPO_ROOT / "js" / "src" / "errors-data.ts").read_text(encoding="utf-8")
    payload = json.loads(
        text.split("export const ERROR_DATA: ErrorData = ", 1)[1].rstrip().removesuffix(";")
    )
    catalog = load_catalog()
    assert set(payload["codes"]) == set(catalog.classes)
    assert set(payload["aliases"]) == set(catalog.aliases)
    for lang in ("de", "en"):
        assert set(payload["texts"][lang]) == set(catalog.texts[lang])


def test_the_inline_ignore_case_group_is_written_with_case_pairs() -> None:
    fold = _tool("ts_errors")._ecma
    assert fold("t", r"(?i:\bhttps?://)|x") == r"(?:\b[hH][tT][tT][pP][sS]?://)|x"
