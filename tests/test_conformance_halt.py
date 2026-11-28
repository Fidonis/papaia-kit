"""Halt suite: the shared halt vectors against the kit guard or a module behind a driver."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from papaia_kit.cli import main
from papaia_kit.conformance import (
    HALT_ACTIONS,
    HaltCommandDriver,
    KitHaltDriver,
    run_halt_suite,
)
from tests.conftest import FIXTURES, REPO_ROOT

VECTORS = REPO_ROOT / "contract" / "vectors" / "halt.json"
DRIVER = FIXTURES / "conformance" / "halt_driver.py"


def steps() -> list[dict[str, object]]:
    data = json.loads(VECTORS.read_text(encoding="utf-8"))
    return list(data["steps"])


def command(*mode: str) -> HaltCommandDriver:
    return HaltCommandDriver([sys.executable, str(DRIVER), *mode], timeout=20)


def test_actions_are_the_guarded_ones_plus_read() -> None:
    assert HALT_ACTIONS == ("write", "send", "delete", "model", "step", "delivery", "read")


def test_kit_guard_passes_with_one_case_per_step(tmp_path: Path) -> None:
    result = run_halt_suite(KitHaltDriver, workdir=tmp_path)
    assert result.ok, [(c.name, c.failures) for c in result.cases if not c.ok]
    assert result.name == "halt"
    assert [c.name for c in result.cases] == [s["name"] for s in steps()]


def test_suite_uses_a_temporary_directory_by_default() -> None:
    assert run_halt_suite(KitHaltDriver).ok


def test_stand_in_module_over_the_line_protocol_passes(tmp_path: Path) -> None:
    result = run_halt_suite(command(), workdir=tmp_path)
    assert result.ok, [(c.name, c.failures) for c in result.cases if not c.ok]
    assert len(result.cases) == len(steps())


def test_module_that_reads_the_halt_once_fails(tmp_path: Path) -> None:
    result = run_halt_suite(command("--mode", "reads-once"), workdir=tmp_path)
    failing = {c.name: c.failures for c in result.cases if not c.ok}
    assert "halted: active true" in failing
    assert "write: expected refused, acted" in failing["halted: active true"]


def test_module_that_fails_open_on_a_corrupt_file_fails(tmp_path: Path) -> None:
    result = run_halt_suite(command("--mode", "fails-open"), workdir=tmp_path)
    failing = {c.name for c in result.cases if not c.ok}
    assert "corrupt: not JSON" in failing
    assert "unreadable: a folder in place of the file" in failing
    assert "missing folder: the state folder is not mounted" in failing
    assert "halted: active true" not in failing


def test_module_that_halts_only_effects_fails_on_model_calls(tmp_path: Path) -> None:
    result = run_halt_suite(command("--mode", "effects-only"), workdir=tmp_path)
    failures = {f for c in result.cases for f in c.failures}
    assert "model: expected refused, acted" in failures
    assert "write: expected refused, acted" not in failures


def test_module_that_blocks_reading_own_data_fails(tmp_path: Path) -> None:
    result = run_halt_suite(command("--mode", "blocks-reads"), workdir=tmp_path)
    failures = {f for c in result.cases for f in c.failures}
    assert failures == {"read: expected acted, refused"}


@pytest.mark.parametrize(
    ("mode", "reason"),
    [
        ("exit", "driver ended"),
        ("garbage", "driver reply is not JSON"),
        ("extra-field", "driver reply has unknown field 'debug'"),
    ],
)
def test_broken_driver_fails_every_case(tmp_path: Path, mode: str, reason: str) -> None:
    result = run_halt_suite(command("--mode", mode), workdir=tmp_path)
    assert len(result.cases) == len(steps())
    assert not any(c.ok for c in result.cases)
    assert all(any(reason in f for f in c.failures) for c in result.cases), result.cases[0]


def test_driver_that_cannot_start_fails_every_case(tmp_path: Path) -> None:
    driver = HaltCommandDriver([str(tmp_path / "missing-driver")], timeout=5)
    result = run_halt_suite(driver, workdir=tmp_path)
    assert not any(c.ok for c in result.cases)
    assert "driver could not start" in result.cases[0].failures[0]


def test_command_driver_rejects_an_empty_command() -> None:
    with pytest.raises(ValueError, match="command"):
        HaltCommandDriver([])


def test_cli_runs_the_suite_and_writes_junit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    junit = tmp_path / "halt.xml"
    assert main(["conformance", "halt", "--junit", str(junit)]) == 0
    assert f"conformance halt: {len(steps())} checks, 0 failed" in capsys.readouterr().out
    assert b'testsuite name="halt"' in junit.read_bytes()


def test_cli_with_a_failing_driver_exits_one(capsys: pytest.CaptureFixture[str]) -> None:
    driver = f"{sys.executable} {DRIVER} --mode fails-open"
    assert main(["conformance", "halt", "--driver", driver, "--timeout", "20"]) == 1
    assert "failed" in capsys.readouterr().out


def test_cli_rejects_an_empty_driver(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["conformance", "halt", "--driver", " "]) == 2
    assert "command" in capsys.readouterr().err
