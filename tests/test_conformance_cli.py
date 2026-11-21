"""``papaia-kit conformance <suite>`` with exit codes and JUnit XML output."""

from __future__ import annotations

import json
import shlex
import sys
import xml.etree.ElementTree as ET  # noqa: S405 - parses the suite's own output
from pathlib import Path

import pytest
import yaml

from papaia_kit.cli import main
from papaia_kit.conformance import Case, SuiteResult, dump_recording, junit_xml, recording_digest
from tests.conftest import FIXTURES
from tests.schema_helpers import EXAMPLES
from tests.test_conformance_recording import recording

PROBE = EXAMPLES / "probe.papaia-app.yaml"
DRIVER = FIXTURES / "conformance" / "reader_driver.py"


def parse(path: Path) -> ET.Element:
    return ET.fromstring(path.read_bytes())  # noqa: S314 - the suite's own output


def removed_name_manifest(tmp_path: Path) -> Path:
    document = yaml.safe_load(PROBE.read_text(encoding="utf-8"))
    document["exposes"][0]["audience"] = "papaia-flow-console"
    path = tmp_path / "probe.papaia-app.yaml"
    path.write_text(yaml.safe_dump(document, allow_unicode=True), encoding="utf-8")
    return path


def test_manifest_suite_passes_for_the_probe(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    junit = tmp_path / "junit.xml"
    assert main(["conformance", "manifest", str(PROBE), "--junit", str(junit)]) == 0
    assert "conformance manifest: 10 checks, 0 failed" in capsys.readouterr().out
    root = parse(junit)
    assert root.tag == "testsuites"
    (suite,) = root
    assert suite.get("name") == "manifest"
    assert suite.get("tests") == "10"
    assert suite.get("failures") == "0"
    assert suite.get("skipped") == "0"
    names = {case.get("name") for case in suite}
    assert {"schema", "names", "patterns", "delegation"} <= names
    assert {case.get("classname") for case in suite} == {"manifest.probe.papaia-app.yaml"}


def test_manifest_with_removed_name_fails_with_a_clear_message(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    junit = tmp_path / "junit.xml"
    path = removed_name_manifest(tmp_path)
    assert main(["conformance", "manifest", str(path), "--junit", str(junit)]) == 1
    err = capsys.readouterr().err
    assert "FAIL probe.papaia-app.yaml names: exposes/0/audience: 'papaia-flow-console'" in err
    assert "use 'flow-console'" in err
    (suite,) = parse(junit)
    assert suite.get("failures") == "1"
    (failure,) = suite.iter("failure")
    assert "removed name" in (failure.get("message") or "")
    assert "use 'flow-console'" in (failure.text or "")


def test_core_profile_option(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    document = yaml.safe_load(PROBE.read_text(encoding="utf-8"))
    del document["name"]
    path = tmp_path / "exposes.yaml"
    path.write_text(yaml.safe_dump(document, allow_unicode=True), encoding="utf-8")
    assert main(["conformance", "manifest", str(path)]) == 1
    assert "name: missing; an add-on manifest names its module" in capsys.readouterr().err
    assert main(["conformance", "manifest", "--core-profile", str(path)]) == 0


def test_deeply_nested_manifest_is_a_load_failure(tmp_path: Path) -> None:
    path = tmp_path / "deep.papaia-app.yaml"
    path.write_text("exposes: " + "[" * 20000 + "]" * 20000 + "\n", encoding="utf-8")
    junit = tmp_path / "junit.xml"
    assert main(["conformance", "manifest", str(path), "--junit", str(junit)]) == 1
    (suite,) = parse(junit)
    (case,) = suite
    assert case.get("name") == "load"
    (failure,) = case.iter("failure")
    assert "nested too deeply" in (failure.text or "")


def test_compose_needs_exactly_one_manifest(capsys: pytest.CaptureFixture[str]) -> None:
    args = ["conformance", "manifest", str(PROBE), str(PROBE), "--compose", str(PROBE)]
    assert main(args) == 2
    assert "--compose takes exactly one manifest" in capsys.readouterr().err


def test_catalog_consumer_suite_with_the_kit_reader(tmp_path: Path) -> None:
    junit = tmp_path / "junit.xml"
    assert main(["conformance", "catalog-consumer", "--junit", str(junit)]) == 0
    (suite,) = parse(junit)
    assert suite.get("name") == "catalog-consumer"
    assert int(suite.get("tests") or 0) > 20
    assert suite.get("failures") == "0"


def test_catalog_consumer_suite_with_a_driver_command(tmp_path: Path) -> None:
    driver = shlex.join([sys.executable, str(DRIVER)])
    assert main(["conformance", "catalog-consumer", "--driver", driver]) == 0
    broken = shlex.join([sys.executable, str(DRIVER), "--mode", "no-changes"])
    assert main(["conformance", "catalog-consumer", "--driver", broken]) == 1


def test_recording_check_with_pin(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "probe.recording.json"
    path.write_bytes(dump_recording(recording()))
    pin = recording_digest(recording())
    assert main(["conformance", "recording", str(path), "--pin", pin]) == 0
    altered = recording()
    altered["exchanges"][1]["response"]["status"] = 500
    path.write_bytes(json.dumps(altered).encode())
    assert main(["conformance", "recording", str(path), "--pin", pin]) == 1
    assert "does not match the pin" in capsys.readouterr().err
    assert main(["conformance", "recording", str(path), "--pin", "sha1:x"]) == 2


def test_junit_xml_escapes_and_counts() -> None:
    result = SuiteResult(
        "manifest",
        (
            Case("manifest", "a.yaml", "schema", ()),
            Case("manifest", "a.yaml", "names", ('<x> & "y"', "second")),
        ),
        duration=0.5,
    )
    root = ET.fromstring(junit_xml([result]))  # noqa: S314 - built in this test
    assert root.get("tests") == "2"
    assert root.get("failures") == "1"
    (failure,) = root.iter("failure")
    assert failure.get("message") == '<x> & "y"'
    assert failure.text == '<x> & "y"\nsecond'


def test_manifest_suite_reports_header_identity(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    document = yaml.safe_load(PROBE.read_text(encoding="utf-8"))
    document["exposes"][0]["header_identity"] = True
    path = tmp_path / "probe.papaia-app.yaml"
    path.write_text(yaml.safe_dump(document, allow_unicode=True), encoding="utf-8")
    junit = tmp_path / "manifest.xml"
    assert main(["conformance", "manifest", str(path), "--junit", str(junit)]) == 0
    out = capsys.readouterr().out
    assert "header identity: probe.papaia-app.yaml: probe.notes" in out
    (prop,) = parse(junit).iter("property")
    assert prop.get("name") == "header_identity.probe.papaia-app.yaml"
    assert prop.get("value") == "probe.notes"


def test_manifest_suite_without_header_identity_prints_no_marker(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["conformance", "manifest", str(PROBE)]) == 0
    assert "header identity" not in capsys.readouterr().out
