"""handover suite (V-09, DAT-17-A3, RE-28): Data's schema, Studio's pin, bill of materials."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET  # noqa: S405 - parses the suite's own output
from pathlib import Path

import pytest

from papaia_kit.cli import main
from papaia_kit.conformance import (
    HANDOVER_CHECKS,
    HANDOVER_CONTRACT,
    HandoverError,
    handover_digest,
    load_pin_file,
    run_handover_suite,
)

FIXTURE = Path(__file__).parent / "fixtures" / "handover" / "data-handover-1.json"
OTHER = "sha256:" + "0f" * 32


def digest() -> str:
    return handover_digest(json.loads(FIXTURE.read_text(encoding="utf-8")))


def bom(tmp_path: Path, value: str, *, name: str = HANDOVER_CONTRACT, extra: str = "") -> Path:
    path = tmp_path / "suite-1.10.0.yaml"
    path.write_text(
        "suite: 1.10.0\n"
        "repos: {papaia-data: {version: 0.1.0}}\n"
        "contracts:\n"
        f"  - name: {name}\n"
        "    repo: papaia-data\n"
        "    path: schemas/data-handover-1.json\n"
        f"    digest: '{value}'\n{extra}",
        encoding="utf-8",
    )
    return path


def failed(result: object) -> dict[str, tuple[str, ...]]:
    return {c.name: c.failures for c in result.failed}  # type: ignore[attr-defined]


def test_digest_is_independent_of_formatting(tmp_path: Path) -> None:
    compact = tmp_path / "data-handover-1.json"
    compact.write_text(
        json.dumps(json.loads(FIXTURE.read_text(encoding="utf-8")), separators=(",", ":")),
        encoding="utf-8",
    )
    result = run_handover_suite(compact, pins=[("--pin", digest())])
    assert failed(result) == {}
    assert digest().startswith("sha256:") and len(digest()) == 71


def test_matching_pin_and_bill_of_materials_pass(tmp_path: Path) -> None:
    result = run_handover_suite(FIXTURE, pins=[("--pin", digest())], bom=bom(tmp_path, digest()))
    assert failed(result) == {}
    assert result.name == "handover"
    assert [c.name for c in result.cases] == list(HANDOVER_CHECKS)
    assert {c.group for c in result.cases} == {"data-handover-1.json"}
    assert dict(result.properties) == {"digest": digest()}


def test_studio_copy_that_differs_fails_the_pin(tmp_path: Path) -> None:
    # DAT-17-A3: Studio's copy and Data's file must have the same digest.
    altered = json.loads(FIXTURE.read_text(encoding="utf-8"))
    altered["properties"]["title"]["maxLength"] = 200
    copy_path = tmp_path / "data-handover-1.json"
    copy_path.write_text(json.dumps(altered), encoding="utf-8")
    result = run_handover_suite(copy_path, pins=[("--pin", digest())], bom=bom(tmp_path, digest()))
    failures = failed(result)
    assert set(failures) == {"pin", "bom"}
    assert "does not match --pin" in failures["pin"][0]


def test_every_pin_is_compared(tmp_path: Path) -> None:
    pin_file = tmp_path / "data-handover-1.sha256"
    pin_file.write_text(OTHER + "\n", encoding="utf-8")
    result = run_handover_suite(
        FIXTURE, pins=[("--pin", digest()), (str(pin_file), load_pin_file(pin_file))]
    )
    assert failed(result) == {"pin": (f"digest {digest()} does not match {pin_file} {OTHER}",)}


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("contracts: []\n", "no entry"),
        ("suite: 1.10.0\n", "contracts"),
        ("- a\n", "mapping"),
        ("contracts: {a: 1}\n", "list"),
        ("contracts: [{name: papaia.data-handover/1}]\n", "digest"),
        ("contracts: [{name: papaia.data-handover/1, digest: md5}]\n", "digest"),
        (
            "contracts: [{name: papaia.data-handover/1, digest: 'sha256:"
            + "a" * 64
            + "', x: 1}]\n",
            "unknown",
        ),
        (
            "contracts:\n  - {name: papaia.data-handover/1, digest: 'sha256:" + "a" * 64 + "'}\n"
            "  - {name: papaia.data-handover/1, digest: 'sha256:" + "a" * 64 + "'}\n",
            "more than one",
        ),
        ("contracts: [}\n", "YAML"),
        ("a: &x 1\nb: *x\n", "anchors"),
    ],
)
def test_bill_of_materials_is_read_strictly(tmp_path: Path, content: str, message: str) -> None:
    path = tmp_path / "suite.yaml"
    path.write_text(content, encoding="utf-8")
    result = run_handover_suite(FIXTURE, bom=path)
    failures = failed(result)
    assert set(failures) == {"bom"}
    assert message in failures["bom"][0]


def test_other_contract_entries_are_ignored(tmp_path: Path) -> None:
    extra = "  - {name: papaia.other/1, digest: 'sha256:" + "b" * 64 + "'}\n"
    result = run_handover_suite(FIXTURE, bom=bom(tmp_path, digest(), extra=extra))
    assert failed(result) == {}


def test_bill_of_materials_with_another_digest_fails(tmp_path: Path) -> None:
    result = run_handover_suite(FIXTURE, bom=bom(tmp_path, OTHER))
    assert failed(result) == {
        "bom": (f"digest {digest()} does not match the bill of materials {OTHER}",)
    }


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"{", "not JSON"),
        (b"\xff", "not UTF-8"),
        (b'{"a": 1, "a": 2}', "duplicate"),
        (b"[]", "object"),
        (b'{"type": 5}', "not a JSON Schema"),
        (b'{"type": "object", "additionalProperties": false}', "contract_version"),
        (
            b'{"type": "object", "properties": {"contract_version": '
            b'{"const": "papaia.data-handover/1"}}}',
            "additionalProperties",
        ),
        (b" " * (1024 * 1024 + 1), "larger"),
    ],
)
def test_schema_file_is_checked(tmp_path: Path, content: bytes, message: str) -> None:
    path = tmp_path / "data-handover-1.json"
    path.write_bytes(content)
    result = run_handover_suite(path, pins=[("--pin", digest())])
    failures = failed(result)
    assert message in failures["schema"][0]
    assert failures["pin"] == ("not run: the schema file fails its check",)


def test_missing_schema_file_fails(tmp_path: Path) -> None:
    result = run_handover_suite(tmp_path / "missing.json", pins=[("--pin", digest())])
    assert "cannot read" in failed(result)["schema"][0]


def test_suite_needs_something_to_compare() -> None:
    with pytest.raises(HandoverError, match="--pin"):
        run_handover_suite(FIXTURE)


@pytest.mark.parametrize(
    "content", ["", "sha256:abc\n", OTHER + "\n" + OTHER + "\n", "x" * 2000, OTHER.upper()]
)
def test_pin_file_is_strict(tmp_path: Path, content: str) -> None:
    path = tmp_path / "pin"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(HandoverError):
        load_pin_file(path)


def test_pin_file_missing(tmp_path: Path) -> None:
    with pytest.raises(HandoverError, match="cannot read"):
        load_pin_file(tmp_path / "missing")


def test_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    pin_file = tmp_path / "data-handover-1.sha256"
    pin_file.write_text(digest() + "\n", encoding="utf-8")
    junit = tmp_path / "handover.xml"
    code = main(
        [
            "conformance",
            "handover",
            str(FIXTURE),
            "--pin",
            digest(),
            "--pin-file",
            str(pin_file),
            "--bom",
            str(bom(tmp_path, digest())),
            "--junit",
            str(junit),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert f"handover digest: {FIXTURE.name} {digest()}" in out
    assert "conformance handover: 3 checks, 0 failed" in out
    root = ET.parse(junit).getroot()  # noqa: S314 - the suite's own output
    assert root.get("tests") == "3"
    assert main(["conformance", "handover", str(FIXTURE), "--pin", OTHER]) == 1


def test_cli_usage_errors(tmp_path: Path) -> None:
    assert main(["conformance", "handover", str(FIXTURE)]) == 2
    assert main(["conformance", "handover", str(FIXTURE), "--pin-file", str(tmp_path / "x")]) == 2
    with pytest.raises(SystemExit) as exit_info:
        main(["conformance", "handover", str(FIXTURE), "--pin", "sha256:short"])
    assert exit_info.value.code == 2
