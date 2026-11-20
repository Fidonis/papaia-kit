"""Catalog-consumer suite: the shared reader vectors against the kit reader or a driver."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from papaia_kit.conformance import CommandDriver, KitReaderDriver, run_catalog_consumer
from tests.conftest import FIXTURES, REPO_ROOT

VECTORS = REPO_ROOT / "contract" / "vectors"
DRIVER = FIXTURES / "conformance" / "reader_driver.py"


def vectors(name: str) -> Any:
    return json.loads((VECTORS / name).read_text(encoding="utf-8"))


def expected_case_count() -> int:
    visible = vectors("visible_modules.json")
    return (
        len(vectors("catalog_reader.json")["steps"])
        + len(visible["visible"])
        + len(visible["links"])
    )


def command(*mode: str) -> CommandDriver:
    return CommandDriver([sys.executable, str(DRIVER), *mode], timeout=20)


def test_kit_reader_passes_every_vector(tmp_path: Path) -> None:
    result = run_catalog_consumer(KitReaderDriver, workdir=tmp_path)
    assert result.ok, [(c.name, c.failures) for c in result.cases if not c.ok]
    assert result.name == "catalog-consumer"
    assert len(result.cases) == expected_case_count()
    groups = {c.group for c in result.cases}
    assert groups == {"catalog_reader", "visible_modules"}
    assert "vanished entry is removed" in {c.name for c in result.cases}


def test_suite_uses_a_temporary_directory_by_default() -> None:
    assert run_catalog_consumer(KitReaderDriver).ok


def test_driver_over_the_line_protocol_passes(tmp_path: Path) -> None:
    result = run_catalog_consumer(command(), workdir=tmp_path)
    assert result.ok, [(c.name, c.failures) for c in result.cases if not c.ok]
    assert len(result.cases) == expected_case_count()


def test_reader_that_reports_no_changes_fails_by_step(tmp_path: Path) -> None:
    result = run_catalog_consumer(command("--mode", "no-changes"), workdir=tmp_path)
    failing = {c.name: c.failures for c in result.cases if not c.ok}
    assert "first valid file: every entry is added (offered)" in failing
    assert "vanished entry is removed" in failing
    (message,) = failing["vanished entry is removed"]
    assert message.startswith("changes: expected ")
    assert "missing file before the first read: stand-alone, nothing to serve" not in failing
    assert all(c.ok for c in result.cases if c.group == "visible_modules")


@pytest.mark.parametrize(
    ("mode", "reason"),
    [
        ("exit", "driver ended"),
        ("garbage", "driver reply is not JSON"),
        ("extra-field", "driver reply has unknown field 'debug'"),
    ],
)
def test_broken_driver_fails_every_case(tmp_path: Path, mode: str, reason: str) -> None:
    result = run_catalog_consumer(command("--mode", mode), workdir=tmp_path)
    assert len(result.cases) == expected_case_count()
    assert not any(c.ok for c in result.cases)
    assert all(any(reason in f for f in c.failures) for c in result.cases), result.cases[0]


def test_driver_that_cannot_start_fails_every_case(tmp_path: Path) -> None:
    driver = CommandDriver([str(tmp_path / "missing-driver")], timeout=5)
    result = run_catalog_consumer(driver, workdir=tmp_path)
    assert not any(c.ok for c in result.cases)
    assert "driver could not start" in result.cases[0].failures[0]


def test_command_driver_rejects_an_empty_command() -> None:
    with pytest.raises(ValueError, match="command"):
        CommandDriver([])
