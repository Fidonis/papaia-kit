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
    SUITE_BOM_FORMAT,
    BomError,
    Release,
    check_bom,
    load_bom,
    load_matrix,
)
from papaia_kit.cli import check_main, main
from tests.conftest import REPO_ROOT

SCHEMA = json.loads((REPO_ROOT / "contract" / "kit-bom.schema.json").read_text("utf-8"))
SUITE_SCHEMA_PATH = REPO_ROOT / "contract" / "suite-bom-kit.schema.json"
MATRIX = REPO_ROOT / "contract" / "versions.yaml"
SUITE_EXAMPLE = REPO_ROOT / "contract" / "examples" / "suite-bom-kit.yaml"
SUITE_GOLDEN = REPO_ROOT / "tests" / "fixtures" / "bom" / "suite-bom-kit.out"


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


def test_the_releases_are_the_rows_and_those_since_0_3_0_are_visual() -> None:
    # The two local patch cuts after 0.1.0 were folded into it by owner decision of
    # 25.11.2026 (tests/test_first_release.py); 0.1.1 is the first release after it,
    # 0.2.0 the release for the workplace, 0.3.0 the release for the side panel
    # (visual: the centred page column), 0.3.1 its fix (visual: the launcher's row),
    # 0.4.0 the release that brings the shell back to the look of the manager (visual),
    # 0.4.1 the schemas' wider model names (not visual: modules on 0.4.0 stay valid),
    # 0.5.0 names in the register and layers beyond it (not visual),
    # 0.6.0 the cue of a scrolling sidebar (visual),
    # 0.7.0 names, schemas, the catalog reader and the static suite (not visual).
    assert load_matrix() == (
        Release.parse("0.1.0", visual=False),
        Release.parse("0.1.1", visual=False),
        Release.parse("0.2.0", visual=False),
        Release.parse("0.3.0", visual=True),
        Release.parse("0.3.1", visual=True),
        Release.parse("0.4.0", visual=True),
        Release.parse("0.4.1", visual=False),
        Release.parse("0.5.0", visual=False),
        Release.parse("0.6.0", visual=True),
        Release.parse("0.7.0", visual=False),
    )


def test_matrix_ships_in_the_package() -> None:
    assert load_matrix() == load_matrix(MATRIX.read_bytes())


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ("format: papaia.kit-versions/2\nreleases: []\n", "format"),
        ("format: papaia.kit-versions/1\nreleases: []\n", "at least one"),
        (
            "format: papaia.kit-versions/1\nreleases:\n  - {version: 1.0.1, visual: false}\n"
            "  - {version: 1.0.0, visual: false}\n",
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
#
# The shipped matrix holds one release. The rule is tested on a matrix of
# later releases as a future changelog would mark them.

_SMALL = (
    Release.parse("1.0.0", visual=False),
    Release.parse("1.1.0", visual=True),
    Release.parse("1.1.1", visual=False),
    Release.parse("1.2.0", visual=True),
    Release.parse("1.2.1", visual=False),
    Release.parse("2.0.0", visual=False),
)


@pytest.fixture
def small_matrix(monkeypatch: pytest.MonkeyPatch) -> None:
    """``pk-check bom`` reads the hypothetical matrix instead of the shipped one."""
    monkeypatch.setattr("papaia_kit.bom_cli.load_matrix", lambda: _SMALL)


@pytest.mark.parametrize(
    "kits",
    [
        ["1.2.0"],
        ["1.2.0", "1.2.0", "1.2.0"],
        ["1.1.0", "1.1.1"],
        ["1.2.0", "1.2.1"],
    ],
)
def test_combinations_without_a_visual_release_between_them_pass(kits: list[str]) -> None:
    entries = [(f"module-{i}", kit) for i, kit in enumerate(kits)]
    assert check_bom(entries, _SMALL) == []


@pytest.mark.parametrize(
    ("kits", "match"),
    [
        (["1.1.1", "1.2.0"], r"1\.2\.0 is visual"),
        (["1.0.0", "1.1.0"], r"1\.1\.0 is visual"),
        (["1.0.0", "1.2.1"], r"visual"),
        (["1.2.1", "2.0.0"], r"major"),
        (["1.2.0", "1.2.2"], r"1\.2\.2 is not in the compatibility matrix"),
    ],
)
def test_combinations_across_a_visual_release_are_refused(kits: list[str], match: str) -> None:
    entries = [(f"module-{i}", kit) for i, kit in enumerate(kits)]
    problems = check_bom(entries, _SMALL)
    assert problems
    assert re.search(match, "; ".join(problems))


def test_refusal_names_the_modules_on_each_side() -> None:
    entries = [("papaia-me", "1.2.0"), ("papaia-flow", "1.1.1"), ("papaia-data", "1.1.1")]
    (problem,) = check_bom(entries, _SMALL)
    assert "papaia-flow, papaia-data" in problem or "papaia-data, papaia-flow" in problem
    assert "papaia-me" in problem


def test_the_shipped_matrix_passes_a_suite_on_the_first_release() -> None:
    entries: list[tuple[str, str] | tuple[str, str, bool]] = [
        ("papaia", "0.1.0", False),
        ("papaia-me", "0.1.0", True),
        ("papaia-flow", "0.1.0"),
    ]
    assert check_bom(entries, load_matrix()) == []


@pytest.mark.parametrize("other", ["0.0.9", "0.8.0", "1.0.0"])
def test_the_shipped_matrix_refuses_every_version_it_does_not_know(other: str) -> None:
    for renders_ui in (True, False):
        (problem,) = check_bom([("a", "0.1.0", True), ("b", other, renders_ui)], load_matrix())
        assert f"kit {other} is not in the compatibility matrix (b)" in problem


def test_the_shipped_matrix_keeps_kit_ui_on_one_side_of_0_3_0() -> None:
    # 0.3.0 centres the page column: a module that renders kit UI on 0.2.0 does
    # not combine with one on 0.3.0, a module without kit UI does.
    (problem,) = check_bom([("a", "0.2.0", True), ("b", "0.3.0", True)], load_matrix())
    assert "0.3.0 is visual" in problem
    assert "move a to kit 0.3.0" in problem
    assert check_bom([("a", "0.2.0", False), ("b", "0.3.0", True)], load_matrix()) == []
    assert check_bom([("a", "0.1.0", True), ("b", "0.2.0", True)], load_matrix()) == []


def test_the_shipped_matrix_keeps_kit_ui_on_one_side_of_0_3_1() -> None:
    # 0.3.1 moves the side panel's launcher below the view: a module that renders kit
    # UI on 0.3.0 does not combine with one on 0.3.1, a module without kit UI does.
    (problem,) = check_bom([("a", "0.3.0", True), ("b", "0.3.1", True)], load_matrix())
    assert "0.3.1 is visual" in problem
    assert "move a to kit 0.3.1" in problem
    assert check_bom([("a", "0.3.0", False), ("b", "0.3.1", True)], load_matrix()) == []


def test_the_shipped_matrix_keeps_kit_ui_on_one_side_of_0_4_0() -> None:
    # 0.4.0 changes the shell every module renders: no module that renders kit UI stays
    # on 0.3.1 next to one on 0.4.0, a module without kit UI (an MCP server) does.
    (problem,) = check_bom([("a", "0.3.1", True), ("b", "0.4.0", True)], load_matrix())
    assert "0.4.0 is visual" in problem
    assert "move a to kit 0.4.0" in problem
    assert check_bom([("a", "0.3.1", False), ("b", "0.4.0", True)], load_matrix()) == []


def test_the_shipped_matrix_keeps_kit_ui_on_one_side_of_0_6_0() -> None:
    # 0.6.0 is visual: kit UI on 0.5.0 next to 0.6.0 is refused, a repo without kit UI
    # (core, connection register) may stay behind.
    (problem,) = check_bom([("a", "0.5.0", True), ("b", "0.6.0", True)], load_matrix())
    assert "0.6.0 is visual" in problem
    assert check_bom([("a", "0.5.0", False), ("b", "0.6.0", True)], load_matrix()) == []


def test_the_shipped_matrix_lets_kit_ui_on_0_6_0_and_0_7_0_combine() -> None:
    # 0.7.0 changes no markup; next to 0.5.0 it still crosses the visual 0.6.0.
    assert check_bom([("a", "0.6.0", True), ("b", "0.7.0", True)], load_matrix()) == []
    (problem,) = check_bom([("a", "0.5.0", True), ("b", "0.7.0", True)], load_matrix())
    assert "0.6.0 is visual" in problem


def test_the_shipped_matrix_lets_kit_ui_on_0_4_0_to_0_5_0_combine() -> None:
    # 0.4.1 and 0.5.0 change no markup and no variable: modules on 0.4.0, 0.4.1 and
    # 0.5.0 pass, but 0.3.1 next to 0.4.1 still crosses the visual 0.4.0.
    assert check_bom([("a", "0.4.0", True), ("b", "0.4.1", True)], load_matrix()) == []
    assert check_bom([("a", "0.4.0", True), ("b", "0.5.0", True)], load_matrix()) == []
    (problem,) = check_bom([("a", "0.3.1", True), ("b", "0.4.1", True)], load_matrix())
    assert "0.4.0 is visual" in problem


# --- the input --------------------------------------------------------------------


def test_schema_is_valid_and_accepts_the_example() -> None:
    Draft202012Validator.check_schema(SCHEMA)
    example = yaml.safe_load(
        (REPO_ROOT / "contract" / "examples" / "kit-bom.yaml").read_text(encoding="utf-8")
    )
    Draft202012Validator(SCHEMA).validate(example)
    assert load_bom(_bytes(example)) == [
        (m["name"], m["kit"], m.get("renders_ui", True)) for m in example["modules"]
    ]


def test_json_input_is_read_as_well() -> None:
    document = _bom(("papaia-me", "0.1.0"))
    assert load_bom(json.dumps(document).encode()) == [("papaia-me", "0.1.0", True)]


@pytest.mark.parametrize(
    ("document", "match"),
    [
        (_bom(("papaia-me", "0.1.0"), extra=1), "extra"),
        ({"modules": [{"name": "papaia-me", "kit": "0.1.0"}]}, "format"),
        ({**_bom(("papaia-me", "0.1.0")), "format": "papaia.kit-bom/2"}, "format"),
        (_bom(), "modules"),
        (_bom(("papaia-me", "v0.1.0")), "kit"),
        (_bom(("papaia-me", "0.1")), "kit"),
        (_bom(("papaia-me", "00.1.0")), "kit"),
        (_bom(("Papaia Me", "0.1.0")), "name"),
        (_bom(("papaia-me", "0.1.0"), ("papaia-me", "0.1.0")), "twice"),
        (
            {"format": BOM_FORMAT, "modules": [{"name": "a", "kit": "0.1.0", "sha": "x"}]},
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
    document = _bom(*[(f"m{i}", "0.1.0") for i in range(MAX_MODULES + 1)])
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


@pytest.mark.usefixtures("small_matrix")
def test_pk_check_bom_refuses_a_visual_release_between_two_versions(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, _bom(("papaia-me", "1.2.0"), ("papaia-flow", "1.1.0")))
    assert check_main(["bom", str(path)]) == 1
    err = capsys.readouterr().err
    assert "1.2.0 is visual" in err
    assert "bill of materials refused" in err


def test_pk_check_bom_passes_one_version(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, _bom(("papaia-me", "0.1.0"), ("papaia-flow", "0.1.0")))
    assert check_main(["bom", str(path)]) == 0
    assert "2 modules" in capsys.readouterr().out


def test_papaia_kit_bom_check_is_the_same_command(tmp_path: Path) -> None:
    refused = _write(tmp_path, _bom(("a", "0.1.0"), ("b", "0.5.0")), "refused.yaml")
    passed = _write(tmp_path, _bom(("a", "0.1.0")), "passed.yaml")
    assert main(["bom", "check", str(refused)]) == 1
    assert main(["bom", "check", str(passed)]) == 0


def test_malformed_input_is_a_failure_not_a_pass(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, _bom(("a", "0.1.0"), extra=True))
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


# --- modules without kit UI (renders_ui) ------------------------------------------
#
# The visual rule protects modules that render the kit frame; a module without
# kit UI (core tools, connect, MCP servers) only needs the contract rule:
# a version the matrix knows, with the major version of the suite.

_UI, _NO_UI = True, False


def _flagged(*rows: tuple[str, str, bool | None]) -> dict[str, Any]:
    modules = []
    for name, kit, ui in rows:
        entry: dict[str, Any] = {"name": name, "kit": kit}
        if ui is not None:
            entry["renders_ui"] = ui
        modules.append(entry)
    return {"format": BOM_FORMAT, "modules": modules}


# A suite of a later kit: core and connect stay on 1.0.0, the UI modules
# move to 1.2.1, across the visual releases 1.1.0 and 1.2.0.
_LATER_SUITE = (
    ("papaia", "1.0.0", _NO_UI),
    ("papaia-connect", "1.0.0", _NO_UI),
    ("papaia-manager", "1.2.1", _UI),
    ("papaia-me", "1.2.1", _UI),
    ("papaia-flow", "1.2.1", _UI),
    ("papaia-assistant", "1.2.1", _UI),
)


def test_non_ui_modules_on_an_older_version_combine_with_ui_modules() -> None:
    entries = load_bom(_bytes(_flagged(*_LATER_SUITE)))
    assert check_bom(entries, _SMALL) == []


def test_entries_carry_the_flag_in_file_order() -> None:
    entries = load_bom(_bytes(_flagged(("a", "1.0.0", _NO_UI), ("b", "1.2.1", None))))
    assert [(e.name, e.kit, e.renders_ui) for e in entries] == [
        ("a", "1.0.0", False),
        ("b", "1.2.1", True),
    ]


def test_ui_module_before_a_visual_release_is_refused_naming_module_and_target() -> None:
    rows = (*_LATER_SUITE[:3], ("papaia-me", "1.0.0", _UI), *_LATER_SUITE[4:])
    (problem,) = check_bom(load_bom(_bytes(_flagged(*rows))), _SMALL)
    assert "1.1.0 is visual" in problem
    assert "move papaia-me to kit 1.2.1" in problem
    assert "papaia-connect" not in problem


def test_module_without_the_flag_counts_as_rendering_ui() -> None:
    rows = (("papaia-connect", "1.0.0", None), ("papaia-me", "1.2.1", _UI))
    (problem,) = check_bom(load_bom(_bytes(_flagged(*rows))), _SMALL)
    assert "move papaia-connect to kit 1.2.1" in problem


def test_two_tuples_count_as_rendering_ui() -> None:
    assert check_bom([("a", "1.0.0"), ("b", "1.2.1")], _SMALL)


@pytest.mark.parametrize(
    ("rows", "match"),
    [
        ((("core", "2.0.0", _NO_UI), ("papaia-me", "1.2.1", _UI)), r"major.*move core to kit"),
        ((("core", "1.0.3", _NO_UI), ("papaia-me", "1.2.0", _UI)), r"1\.0\.3 is not in"),
        ((("core", "1.2.2", _NO_UI), ("papaia-me", "1.2.0", _UI)), r"1\.2\.2 is not in"),
    ],
)
def test_the_flag_does_not_lower_the_contract_check(
    rows: tuple[tuple[str, str, bool], ...], match: str
) -> None:
    problems = check_bom([(n, k, u) for n, k, u in rows], _SMALL)
    assert re.search(match, "; ".join(problems))


def test_only_non_ui_modules_skip_the_visual_rule_between_each_other() -> None:
    entries = [("core", "1.0.0", False), ("connect", "1.1.1", False)]
    assert check_bom(entries, _SMALL) == []


def test_ui_modules_in_three_groups_each_name_the_newest_version() -> None:
    entries = [("a", "1.0.0", True), ("b", "1.1.1", True), ("c", "1.2.1", True)]
    problems = check_bom(entries, _SMALL)
    assert len(problems) == 2
    assert "move a to kit 1.2.1" in problems[0]
    assert "move b to kit 1.2.1" in problems[1]


def test_schema_accepts_the_flag_and_the_example_uses_it() -> None:
    example = yaml.safe_load(
        (REPO_ROOT / "contract" / "examples" / "kit-bom.yaml").read_text(encoding="utf-8")
    )
    flags = {m.get("renders_ui", True) for m in example["modules"]}
    assert flags == {True, False}
    item = SCHEMA["properties"]["modules"]["items"]
    assert item["properties"]["renders_ui"]["type"] == "boolean"
    assert "renders_ui" not in item["required"]


@pytest.mark.parametrize("value", ["no", 0, None, [True]])
def test_flag_must_be_a_boolean(value: Any) -> None:
    module: dict[str, Any] = {"name": "a", "kit": "1.2.0", "renders_ui": value}
    document = {"format": BOM_FORMAT, "modules": [module]}
    assert "renders_ui" in _rejected(document)


# --- the suite bill of materials (papaia.suite-bom/1, repos[].kit) -----------------


def _suite(*repos: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"schema": SUITE_BOM_FORMAT, "suite": "1.10.0", "repos": list(repos), **extra}


def _repo(name: str, kit: Any = None, **extra: Any) -> dict[str, Any]:
    repo: dict[str, Any] = {"name": name, "role": "module", **extra}
    if kit is not None:
        repo["kit"] = kit
    return repo


def test_suite_schema_is_valid_and_accepts_the_example() -> None:
    schema = json.loads(SUITE_SCHEMA_PATH.read_text("utf-8"))
    Draft202012Validator.check_schema(schema)
    example = yaml.safe_load(SUITE_EXAMPLE.read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(example)
    module_kit = schema["$defs"]["module_kit"]
    assert module_kit["additionalProperties"] is False
    assert module_kit["required"] == ["version"]
    assert module_kit["properties"]["renders_ui"]["type"] == "boolean"


def test_suite_example_reads_per_module_kit_versions() -> None:
    entries = load_bom(SUITE_EXAMPLE.read_bytes())
    example = yaml.safe_load(SUITE_EXAMPLE.read_text(encoding="utf-8"))
    expected = [
        (r["name"], r["kit"]["version"], r["kit"].get("renders_ui", True))
        for r in example["repos"]
        if "kit" in r
    ]
    assert [(e.name, e.kit, e.renders_ui) for e in entries] == expected
    assert any(not e.renders_ui for e in entries)
    assert check_bom(entries, load_matrix()) == []


def test_suite_bom_skips_repos_without_a_kit_entry() -> None:
    document = _suite(
        _repo("papaia-kit", role="kit", version="0.1.0"),
        _repo("papaia-me", {"version": "0.1.0", "renders_ui": True}),
        _repo("papaia", {"version": "0.1.0", "renders_ui": False}, role="core"),
    )
    entries = load_bom(_bytes(document))
    assert [(e.name, e.kit, e.renders_ui) for e in entries] == [
        ("papaia-me", "0.1.0", True),
        ("papaia", "0.1.0", False),
    ]


@pytest.mark.parametrize(
    ("document", "match"),
    [
        (_suite(_repo("papaia-me")), r"no repo names its kit version"),
        (_suite(_repo("papaia-me", {"version": "0.1.0", "extra": 1})), r"repos/0/kit.*extra"),
        (_suite(_repo("papaia-me", {"version": "v0.1.0"})), r"repos/0/kit/version"),
        (_suite(_repo("papaia-me", {"renders_ui": True})), r"repos/0/kit.*version"),
        (_suite(_repo("papaia-me", {"version": "0.1.0", "renders_ui": "yes"})), "renders_ui"),
        (_suite(_repo("papaia-me", "0.1.0")), r"repos/0/kit"),
        (_suite(_repo("Papaia Me", {"version": "0.1.0"})), r"repos/0/name"),
        (
            _suite(
                _repo("papaia-me", {"version": "0.1.0"}), _repo("papaia-me", {"version": "0.1.0"})
            ),
            "twice",
        ),
        ({**_suite(_repo("a", {"version": "0.1.0"})), "schema": "papaia.suite-bom/2"}, "schema"),
        (_suite(), "repos"),
        ({"schema": SUITE_BOM_FORMAT}, "repos"),
        (_suite(*[_repo(f"m{i}", {"version": "0.1.0"}) for i in range(MAX_MODULES + 1)]), "repos"),
        ({"modules": []}, "format papaia.kit-bom/1 or schema papaia.suite-bom/1"),
        ({**_bom(("a", "0.1.0")), "schema": SUITE_BOM_FORMAT}, "schema"),
    ],
)
def test_malformed_suite_bom_is_rejected(document: Any, match: str) -> None:
    assert re.search(match, _rejected(document))


def test_suite_bom_messages_do_not_quote_free_text() -> None:
    marker = "secret-looking-free-text"
    text = _rejected(_suite(_repo("a", {"version": marker})))
    assert marker not in text


def test_pk_check_bom_on_the_suite_example_matches_the_golden_output(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert check_main(["bom", str(SUITE_EXAMPLE)]) == 0
    out = capsys.readouterr().out
    assert out == SUITE_GOLDEN.read_text(encoding="utf-8")


@pytest.mark.usefixtures("small_matrix")
def test_pk_check_bom_refuses_a_ui_module_across_a_visual_release_in_a_suite_bom(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    document = _suite(
        _repo("papaia", {"version": "1.0.0", "renders_ui": False}, role="core"),
        _repo("papaia-me", {"version": "1.0.0"}),
        _repo("papaia-flow", {"version": "1.2.1", "renders_ui": True}),
    )
    path = _write(tmp_path, document, "suite-1.10.0.yaml")
    assert check_main(["bom", str(path)]) == 1
    err = capsys.readouterr().err
    assert "move papaia-me to kit 1.2.1" in err
    assert "bill of materials refused" in err


@pytest.mark.usefixtures("small_matrix")
def test_pk_check_bom_passes_the_suite_with_flags(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, _flagged(*_LATER_SUITE))
    assert check_main(["bom", str(path)]) == 0
    out = capsys.readouterr().out
    assert "6 modules (4 render kit UI)" in out
    assert "1.0.0, 1.2.1 may be combined" in out
