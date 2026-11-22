"""Kit versions in a suite bill of materials (interface spec 3.6, UXB-P13).

A suite may combine kit versions only when no release between them carries a
``visual`` change. The compatibility matrix ``contract/versions.yaml`` lists
every release with that marking; ``pk-check bom`` (also ``papaia-kit bom
check``) refuses a bill of materials that combines versions across a
``visual`` release, across major versions, or with a version the matrix does
not know.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator

import papaia_kit
from papaia_kit.bom import (
    BOM_FORMAT,
    MAX_BOM_BYTES,
    MAX_MODULES,
    BomError,
    Release,
    check_bom,
    load_bom,
    load_matrix,
)
from papaia_kit.cli import check_main, main
from tests.conftest import REPO_ROOT

SCHEMA = json.loads((REPO_ROOT / "contract" / "kit-bom.schema.json").read_text("utf-8"))
MATRIX = REPO_ROOT / "contract" / "versions.yaml"


def _bom(*pairs: tuple[str, str], **extra: Any) -> dict[str, Any]:
    return {
        "format": BOM_FORMAT,
        "modules": [{"name": name, "kit": kit} for name, kit in pairs],
        **extra,
    }


def _bytes(document: Any) -> bytes:
    return yaml.safe_dump(document, sort_keys=False).encode()


def _write(tmp_path: Path, document: Any, name: str = "bom.yaml") -> Path:
    path = tmp_path / name
    path.write_bytes(_bytes(document) if not isinstance(document, bytes) else document)
    return path


def _rejected(document: Any) -> str:
    with pytest.raises(BomError) as caught:
        load_bom(_bytes(document) if not isinstance(document, bytes) else document, source="bom")
    return "; ".join(caught.value.problems)


# --- compatibility matrix -----------------------------------------------------------


def _changelog_entries() -> dict[str, str]:
    text = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    parts = re.split(r"^## \[(\d+\.\d+\.\d+)\] - \d{4}-\d{2}-\d{2}$", text, flags=re.M)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def test_matrix_lists_every_release_of_the_changelog_in_order() -> None:
    matrix = load_matrix()
    versions = [release.text for release in matrix]
    assert versions == sorted(versions, key=lambda v: tuple(int(p) for p in v.split(".")))
    assert set(versions) == set(_changelog_entries())
    assert versions[-1] == papaia_kit.__version__


def test_matrix_marks_exactly_the_releases_with_a_visual_changelog_entry() -> None:
    entries = _changelog_entries()
    for release in load_matrix():
        marked = re.search(r"\bvisual\b", entries[release.text]) is not None
        assert release.visual is marked, release.text


def test_release_0_2_0_is_visual_and_0_1_6_is_not() -> None:
    flags = {release.text: release.visual for release in load_matrix()}
    assert flags["0.2.0"] is True
    assert flags["0.1.6"] is False


def test_matrix_ships_in_the_package() -> None:
    assert load_matrix() == load_matrix(MATRIX.read_bytes())


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ("format: papaia.kit-versions/2\nreleases: []\n", "format"),
        ("format: papaia.kit-versions/1\nreleases: []\n", "at least one"),
        (
            "format: papaia.kit-versions/1\nreleases:\n  - {version: 0.1.1, visual: false}\n"
            "  - {version: 0.1.0, visual: false}\n",
            "ascending",
        ),
        (
            "format: papaia.kit-versions/1\nreleases:\n  - {version: 0.1.0, visual: false}\n"
            "  - {version: 0.1.0, visual: true}\n",
            "ascending",
        ),
        ("format: papaia.kit-versions/1\nreleases:\n  - {version: 0.1.0}\n", "visual"),
        (
            "format: papaia.kit-versions/1\nreleases:\n  - {version: 0.1.0, visual: 'no'}\n",
            "visual",
        ),
        (
            "format: papaia.kit-versions/1\nreleases:\n  - {version: v0.1.0, visual: false}\n",
            "version",
        ),
        (
            "format: papaia.kit-versions/1\nreleases:\n"
            "  - {version: 0.1.0, visual: false, note: x}\n",
            "unknown",
        ),
        ("format: papaia.kit-versions/1\nformat: x\nreleases: []\n", "duplicate"),
    ],
)
def test_malformed_matrix_is_refused(text: str, match: str) -> None:
    with pytest.raises(BomError, match=match):
        load_matrix(text.encode())


# --- the rule ---------------------------------------------------------------------

_SMALL = (
    Release.parse("0.1.4", visual=False),
    Release.parse("0.1.5", visual=True),
    Release.parse("0.1.6", visual=False),
    Release.parse("0.2.0", visual=True),
    Release.parse("0.2.1", visual=False),
    Release.parse("1.0.0", visual=False),
)


@pytest.mark.parametrize(
    "kits",
    [
        ["0.2.0"],
        ["0.2.0", "0.2.0", "0.2.0"],
        ["0.1.5", "0.1.6"],
        ["0.2.0", "0.2.1"],
    ],
)
def test_combinations_without_a_visual_release_between_them_pass(kits: list[str]) -> None:
    entries = [(f"module-{i}", kit) for i, kit in enumerate(kits)]
    assert check_bom(entries, _SMALL) == []


@pytest.mark.parametrize(
    ("kits", "match"),
    [
        (["0.1.6", "0.2.0"], r"0\.2\.0 is visual"),
        (["0.1.4", "0.1.5"], r"0\.1\.5 is visual"),
        (["0.1.4", "0.2.1"], r"visual"),
        (["0.2.1", "1.0.0"], r"major"),
        (["0.2.0", "0.2.2"], r"0\.2\.2 is not in the compatibility matrix"),
    ],
)
def test_combinations_across_a_visual_release_are_refused(kits: list[str], match: str) -> None:
    entries = [(f"module-{i}", kit) for i, kit in enumerate(kits)]
    problems = check_bom(entries, _SMALL)
    assert problems
    assert re.search(match, "; ".join(problems))


def test_refusal_names_the_modules_on_each_side() -> None:
    entries = [("papaia-me", "0.2.0"), ("papaia-flow", "0.1.6"), ("papaia-data", "0.1.6")]
    (problem,) = check_bom(entries, _SMALL)
    assert "papaia-flow, papaia-data" in problem or "papaia-data, papaia-flow" in problem
    assert "papaia-me" in problem


def test_bom_combining_0_1_5_and_0_2_0_is_refused_by_the_shipped_matrix() -> None:
    entries = [("papaia-me", "0.2.0"), ("papaia-flow", "0.1.5")]
    problems = check_bom(entries, load_matrix())
    assert problems
    assert "0.2.0 is visual" in problems[0]


@pytest.mark.parametrize("old", ["0.1.0", "0.1.1", "0.1.2", "0.1.3", "0.1.4", "0.1.5", "0.1.6"])
def test_no_0_1_release_combines_with_0_2_0(old: str) -> None:
    assert check_bom([("a", old), ("b", "0.2.0")], load_matrix())


# --- the input --------------------------------------------------------------------


def test_schema_is_valid_and_accepts_the_example() -> None:
    Draft202012Validator.check_schema(SCHEMA)
    example = yaml.safe_load(
        (REPO_ROOT / "contract" / "examples" / "kit-bom.yaml").read_text(encoding="utf-8")
    )
    Draft202012Validator(SCHEMA).validate(example)
    assert load_bom(_bytes(example)) == [(m["name"], m["kit"]) for m in example["modules"]]


def test_json_input_is_read_as_well() -> None:
    document = _bom(("papaia-me", "0.2.0"))
    assert load_bom(json.dumps(document).encode()) == [("papaia-me", "0.2.0")]


@pytest.mark.parametrize(
    ("document", "match"),
    [
        (_bom(("papaia-me", "0.2.0"), extra=1), "extra"),
        ({"modules": [{"name": "papaia-me", "kit": "0.2.0"}]}, "format"),
        ({**_bom(("papaia-me", "0.2.0")), "format": "papaia.kit-bom/2"}, "format"),
        (_bom(), "modules"),
        (_bom(("papaia-me", "v0.2.0")), "kit"),
        (_bom(("papaia-me", "0.2")), "kit"),
        (_bom(("papaia-me", "00.2.0")), "kit"),
        (_bom(("Papaia Me", "0.2.0")), "name"),
        (_bom(("papaia-me", "0.2.0"), ("papaia-me", "0.2.0")), "twice"),
        (
            {"format": BOM_FORMAT, "modules": [{"name": "a", "kit": "0.2.0", "sha": "x"}]},
            "sha",
        ),
        ({"format": BOM_FORMAT, "modules": [{"name": "a"}]}, "kit"),
        ({"format": BOM_FORMAT, "modules": "papaia-me"}, "modules"),
        (["papaia-me"], "mapping"),
    ],
)
def test_malformed_bom_is_rejected(document: Any, match: str) -> None:
    assert re.search(match, _rejected(document))


def test_too_many_modules_are_rejected() -> None:
    document = _bom(*[(f"m{i}", "0.2.0") for i in range(MAX_MODULES + 1)])
    assert "modules" in _rejected(document)


def test_duplicate_key_and_non_utf8_are_rejected() -> None:
    assert "duplicate" in _rejected(b"format: papaia.kit-bom/1\nformat: x\nmodules: []\n")
    assert "UTF-8" in _rejected(b"format: \xff\n")
    assert "YAML" in _rejected(b"format: [\n")


def test_messages_do_not_quote_free_text() -> None:
    marker = "secret-looking-free-text"
    text = _rejected({"format": BOM_FORMAT, "modules": [{"name": "a", "kit": marker}]})
    assert marker not in text


# --- command line -----------------------------------------------------------------


def test_pk_check_bom_refuses_0_1_5_with_0_2_0(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, _bom(("papaia-me", "0.2.0"), ("papaia-flow", "0.1.5")))
    assert check_main(["bom", str(path)]) == 1
    err = capsys.readouterr().err
    assert "0.2.0 is visual" in err
    assert "bill of materials refused" in err


def test_pk_check_bom_passes_one_version(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, _bom(("papaia-me", "0.2.0"), ("papaia-flow", "0.2.0")))
    assert check_main(["bom", str(path)]) == 0
    assert "2 modules" in capsys.readouterr().out


def test_papaia_kit_bom_check_is_the_same_command(tmp_path: Path) -> None:
    refused = _write(tmp_path, _bom(("a", "0.1.6"), ("b", "0.2.0")), "refused.yaml")
    passed = _write(tmp_path, _bom(("a", "0.2.0")), "passed.yaml")
    assert main(["bom", "check", str(refused)]) == 1
    assert main(["bom", "check", str(passed)]) == 0


def test_malformed_input_is_a_failure_not_a_pass(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, _bom(("a", "0.2.0"), extra=True))
    assert check_main(["bom", str(path)]) == 1
    assert "extra" in capsys.readouterr().err


def test_missing_and_oversized_files_are_usage_errors(tmp_path: Path) -> None:
    assert check_main(["bom", str(tmp_path / "missing.yaml")]) == 2
    big = tmp_path / "big.yaml"
    big.write_bytes(b"#" * (MAX_BOM_BYTES + 1))
    assert check_main(["bom", str(big)]) == 2


def test_unknown_pk_check_command_is_a_usage_error() -> None:
    with pytest.raises(SystemExit) as caught:
        check_main(["files"])
    assert caught.value.code == 2
