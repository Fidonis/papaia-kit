"""Static suite: generated code execution, built queries, built scopes, model names."""

from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET  # noqa: S405 - parses the suite's own output
from datetime import date
from pathlib import Path

import pytest

from papaia_kit.cli import main
from papaia_kit.conformance import (
    STATIC_RULES,
    StaticExceptionError,
    load_static_exceptions,
    run_static,
    scan_source,
)
from tests.conftest import FIXTURES, REPO_ROOT

SEEDED = FIXTURES / "static" / "seeded"
CLEAN = FIXTURES / "static" / "clean"
TODAY = date(2026, 11, 20)
_EXPECT = re.compile(r"(?:#|//|/\*) expect: ([a-z-]+)")


def expected(path: Path) -> set[tuple[int, str]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return {(n, m.group(1)) for n, line in enumerate(lines, 1) if (m := _EXPECT.search(line))}


def reported(path: Path) -> set[tuple[int, str]]:
    return {(f.line, f.rule) for f in scan_source(path.read_text(encoding="utf-8"), path.name)}


def exceptions_file(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "static-exceptions.toml"
    path.write_text("version = 1\n" + body, encoding="utf-8")
    return path


ENTRY = """
[[exception]]
rule = "code-exec"
path = "server.py"
within = "run"
subject = "subprocess.run"
input = "fixed"
reason = "Runs the fixed git binary with arguments checked against an allow list."
expires = {expires}
approved_by = "security officer"
"""


def test_rules_are_the_four_documented_rules() -> None:
    assert STATIC_RULES == ("code-exec", "query-build", "scope-build", "model-name")


@pytest.mark.parametrize("name", ["server.py", "handler.ts"])
def test_every_seeded_violation_is_reported_and_nothing_else(name: str) -> None:
    path = SEEDED / name
    want = expected(path)
    assert {rule for _, rule in want} == set(STATIC_RULES)
    assert reported(path) == want


def test_seeded_tree_fails_every_rule_of_both_files() -> None:
    result = run_static([SEEDED], root=SEEDED, today=TODAY)
    assert not result.ok
    failed = {(c.group, c.name) for c in result.failed}
    assert failed == {(f, r) for f in ("server.py", "handler.ts") for r in STATIC_RULES}


def test_clean_tree_passes_and_skips_tests_and_examples() -> None:
    result = run_static([CLEAN], root=CLEAN, today=TODAY)
    assert result.ok, [c.failures for c in result.failed]
    assert {c.group for c in result.cases} == {"server.py", "handler.ts"}
    assert len(result.cases) == 2 * len(STATIC_RULES)


def test_messages_name_place_and_subject() -> None:
    result = run_static([SEEDED / "server.py"], root=SEEDED, today=TODAY)
    messages = [m for c in result.failed for m in c.failures]
    assert any(m.startswith("server.py:25: ") and "eval" in m for m in messages)
    assert any("subprocess.run" in m for m in messages)
    assert any("'gpt-4o-mini'" in m for m in messages)


def test_python_file_that_does_not_parse_fails_load(tmp_path: Path) -> None:
    (tmp_path / "broken.py").write_text("def broken(:\n", encoding="utf-8")
    result = run_static([tmp_path], root=tmp_path, today=TODAY)
    (only,) = result.cases
    assert (only.group, only.name, only.ok) == ("broken.py", "load", False)


def test_no_source_files_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("nothing to check\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no source files"):
        run_static([tmp_path], root=tmp_path, today=TODAY)


def test_symlinks_are_not_followed(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("X = 1\n", encoding="utf-8")
    (tmp_path / "linked.py").symlink_to(SEEDED / "server.py")
    result = run_static([tmp_path], root=tmp_path, today=TODAY)
    assert result.ok
    assert {c.group for c in result.cases} == {"app.py"}


def test_exception_suppresses_exactly_its_place(tmp_path: Path) -> None:
    src = tmp_path / "server.py"
    src.write_text(
        "import subprocess\n\ndef run(args):\n    return subprocess.run(['git', *args])\n",
        encoding="utf-8",
    )
    assert not run_static([tmp_path], root=tmp_path, today=TODAY).ok
    allowed = load_static_exceptions(exceptions_file(tmp_path, ENTRY.format(expires="2027-05-20")))
    result = run_static([tmp_path], root=tmp_path, exceptions=allowed, today=TODAY)
    assert result.ok, [c.failures for c in result.failed]
    assert ("static-exceptions", "code-exec server.py run subprocess.run") in {
        (c.group, c.name) for c in result.cases
    }


def test_expired_exception_no_longer_applies(tmp_path: Path) -> None:
    (tmp_path / "server.py").write_text(
        "import subprocess\n\ndef run(args):\n    return subprocess.run(['git', *args])\n",
        encoding="utf-8",
    )
    allowed = load_static_exceptions(exceptions_file(tmp_path, ENTRY.format(expires="2026-11-19")))
    result = run_static([tmp_path], root=tmp_path, exceptions=allowed, today=TODAY)
    failures = [m for c in result.failed for m in c.failures]
    assert any("expired on 2026-11-19" in m for m in failures)
    assert any("subprocess.run" in m and m.startswith("server.py:4") for m in failures)


def test_unused_exception_fails(tmp_path: Path) -> None:
    (tmp_path / "server.py").write_text("X = 1\n", encoding="utf-8")
    allowed = load_static_exceptions(exceptions_file(tmp_path, ENTRY.format(expires="2027-05-20")))
    result = run_static([tmp_path], root=tmp_path, exceptions=allowed, today=TODAY)
    (failed,) = result.failed
    assert failed.group == "static-exceptions"
    assert "matches no finding" in failed.failures[0]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (('input = "fixed"', 'input = "model"'), "input"),
        (('input = "fixed"', 'input = "person"'), "input"),
        (('rule = "code-exec"', 'rule = "anything"'), "rule"),
        (('path = "server.py"', 'path = "../server.py"'), "path"),
        (('path = "server.py"', 'path = "/srv/server.py"'), "path"),
        (("expires = 2027-05-20", 'expires = "2027-05-20"'), "expires"),
        (('approved_by = "security officer"', ""), "approved_by"),
        (('reason = "Runs', 'reason = "x"\n# '), "reason"),
        (('subject = "subprocess.run"', 'subject = "subprocess.run"\nline = 4'), "unknown field"),
        (('within = "run"\n', ""), "within"),
        (('within = "run"', 'within = "run()"'), "within"),
        (('input = "fixed"', 'input = "fixed"\ncount = 0'), "count"),
        (('input = "fixed"', 'input = "fixed"\ncount = "1"'), "count"),
        (('input = "fixed"', 'input = "fixed"\ncount = 51'), "count"),
    ],
)
def test_invalid_exception_entries_are_rejected(
    tmp_path: Path, change: tuple[str, str], message: str
) -> None:
    body = ENTRY.format(expires="2027-05-20").replace(*change)
    with pytest.raises(StaticExceptionError, match=message):
        load_static_exceptions(exceptions_file(tmp_path, body))


@pytest.mark.parametrize(
    "text", ["version = 2\n", "version = 1\nother = 1\n", "version = 1\n[[exception]\n"]
)
def test_invalid_exception_files_are_rejected(tmp_path: Path, text: str) -> None:
    path = tmp_path / "static-exceptions.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(StaticExceptionError):
        load_static_exceptions(path)


def test_cli_fails_on_seeded_tree_and_writes_junit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(SEEDED)
    junit = tmp_path / "junit.xml"
    assert main(["conformance", "static", ".", "--junit", str(junit)]) == 1
    captured = capsys.readouterr()
    assert "conformance static: 8 checks, 8 failed" in captured.out
    assert "FAIL server.py code-exec" in captured.err
    root = ET.fromstring(junit.read_bytes())  # noqa: S314 - the suite's own output
    (suite,) = root
    assert (suite.get("name"), suite.get("tests"), suite.get("failures")) == ("static", "8", "8")


def test_cli_passes_on_clean_tree(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(CLEAN)
    assert main(["conformance", "static", "."]) == 0
    assert "conformance static: 8 checks, 0 failed" in capsys.readouterr().out


def test_cli_rejects_a_broken_exception_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "server.py").write_text("X = 1\n", encoding="utf-8")
    exceptions_file(tmp_path, '[[exception]]\nrule = "code-exec"\n')
    monkeypatch.chdir(tmp_path)
    assert main(["conformance", "static", "."]) == 2
    assert "static-exceptions.toml" in capsys.readouterr().err


def test_the_kit_package_passes_its_own_static_suite(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(REPO_ROOT)
    allowed = load_static_exceptions(REPO_ROOT / "static-exceptions.toml")
    result = run_static([Path("py/papaia_kit")], root=Path(), exceptions=allowed)
    assert result.ok, [(c.group, c.name, c.failures) for c in result.failed]


RUN_TWICE = """import subprocess


def run(args):
    return subprocess.run(['git', *args])


def other(args):
    return subprocess.run(['git', *args])
"""


def test_findings_name_the_enclosing_function_or_class() -> None:
    python = (
        "import subprocess\n\nclass Repo:\n    def run(self, a):\n"
        "        return subprocess.run(a)\n\nsubprocess.run(X)\n"
    )
    found = {(f.line, f.within) for f in scan_source(python, "repo.py")}
    assert found == {(5, "Repo.run"), (7, "<module>")}
    script = (
        "class Repo {\n  run(a: string): void {\n    eval(a);\n  }\n}\n"
        "export const handler = async (x: string): Promise<void> => {\n  eval(x);\n};\n"
        "export function outer(y: string) {\n  function inner() {\n    eval(y);\n  }\n}\n"
        "eval(z);\n"
    )
    found = {(f.line, f.within) for f in scan_source(script, "repo.ts")}
    assert found == {(3, "Repo.run"), (7, "handler"), (11, "outer.inner"), (14, "<module>")}


def test_exception_does_not_cover_a_new_finding_in_another_function(tmp_path: Path) -> None:
    (tmp_path / "server.py").write_text(RUN_TWICE, encoding="utf-8")
    allowed = load_static_exceptions(exceptions_file(tmp_path, ENTRY.format(expires="2027-05-20")))
    result = run_static([tmp_path], root=tmp_path, exceptions=allowed, today=TODAY)
    failures = [m for c in result.failed for m in c.failures]
    assert failures == ["server.py:9: subprocess.run() runs a command built at runtime"]


def test_exception_does_not_cover_a_second_finding_in_the_same_function(tmp_path: Path) -> None:
    (tmp_path / "server.py").write_text(
        "import subprocess\n\ndef run(args):\n    subprocess.run(['git', *args])\n"
        "    return subprocess.run(['git', 'status', *args])\n",
        encoding="utf-8",
    )
    entry = ENTRY.format(expires="2027-05-20")
    allowed = load_static_exceptions(exceptions_file(tmp_path, entry))
    result = run_static([tmp_path], root=tmp_path, exceptions=allowed, today=TODAY)
    failures = [m for c in result.failed for m in c.failures]
    assert any(m.startswith("server.py:4: ") and "2 found, 1 excepted" in m for m in failures)
    assert any(m.startswith("server.py:5: ") for m in failures)
    counted = entry.replace('input = "fixed"', 'input = "fixed"\ncount = 2')
    allowed = load_static_exceptions(exceptions_file(tmp_path, counted))
    assert run_static([tmp_path], root=tmp_path, exceptions=allowed, today=TODAY).ok


def test_exception_with_a_count_above_the_findings_fails(tmp_path: Path) -> None:
    (tmp_path / "server.py").write_text(
        RUN_TWICE.split("\n\ndef other", maxsplit=1)[0], encoding="utf-8"
    )
    entry = ENTRY.format(expires="2027-05-20").replace(
        'input = "fixed"', 'input = "fixed"\ncount = 2'
    )
    allowed = load_static_exceptions(exceptions_file(tmp_path, entry))
    result = run_static([tmp_path], root=tmp_path, exceptions=allowed, today=TODAY)
    (failed,) = result.failed
    assert failed.group == "static-exceptions"
    assert "covers 2 places but matches 1" in failed.failures[0]


def test_exception_in_typescript_covers_only_its_function(tmp_path: Path) -> None:
    (tmp_path / "handler.ts").write_text(
        "export function load(name: string) {\n  return require(name);\n}\n"
        "export function other(name: string) {\n  return require(name);\n}\n",
        encoding="utf-8",
    )
    entry = (
        ENTRY.format(expires="2027-05-20")
        .replace('path = "server.py"', 'path = "handler.ts"')
        .replace('within = "run"', 'within = "load"')
        .replace('subject = "subprocess.run"', 'subject = "require()"')
    )
    allowed = load_static_exceptions(exceptions_file(tmp_path, entry))
    result = run_static([tmp_path], root=tmp_path, exceptions=allowed, today=TODAY)
    failures = [m for c in result.failed for m in c.failures]
    assert len(failures) == 1
    assert failures[0].startswith("handler.ts:5: ")


@pytest.mark.parametrize(
    "script",
    [
        "const q = `\n  SELECT * FROM t WHERE a = ${v}`;\n",
        "/* c */ eval(x);\n",
        "const u = 'a//b'; eval(x);\n",
        "const n = 2\n  * eval(x);\n",
        "const q = `${pick('a')} ${`\n  SELECT * FROM notes WHERE id = ${v}`}`;\n",
        "const q = cond ? `x` : `\n  DELETE FROM notes WHERE id = ${v}`;\n",
    ],
)
def test_script_scanner_sees_through_comments_strings_and_lines(script: str) -> None:
    assert scan_source(script, "probe.ts"), script


def test_script_comment_and_string_text_is_not_code() -> None:
    script = (
        "/*\n * eval(x)\n */\n// eval(y)\nconst a = 'eval(z)';\n"
        "const r = /['\"`]/g;\nconst t = `text ${a.replace(r, '')} more`;\n"
    )
    assert scan_source(script, "probe.ts") == []


def test_build_output_is_skipped_only_at_the_root_and_counted(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("X = 1\n", encoding="utf-8")
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "bundle.py").write_text("eval(x)\n", encoding="utf-8")
    (tmp_path / "build" / "notes.txt").write_text("not source\n", encoding="utf-8")
    (tmp_path / "pkg" / "build").mkdir(parents=True)
    (tmp_path / "pkg" / "build" / "steps.py").write_text("eval(x)\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "probe.py").write_text("eval(x)\n", encoding="utf-8")
    (tmp_path / "test_app.py").write_text("eval(x)\n", encoding="utf-8")
    result = run_static([tmp_path], root=tmp_path, today=TODAY)
    assert {c.group for c in result.failed} == {"pkg/build/steps.py"}
    skipped = dict(result.properties)
    assert skipped["skipped.build-output"] == "1"
    assert skipped["skipped.tests"] == "2"
    assert skipped["skipped.dependencies"] == "0"


def test_dependencies_are_scanned_when_named_or_included(tmp_path: Path) -> None:
    packages = tmp_path / "lib" / "site-packages"
    (packages / "module").mkdir(parents=True)
    (packages / "module" / "app.py").write_text("eval(x)\n", encoding="utf-8")
    (tmp_path / "lib" / "app.py").write_text("X = 1\n", encoding="utf-8")
    result = run_static([tmp_path / "lib"], root=tmp_path, today=TODAY)
    assert result.ok
    assert dict(result.properties)["skipped.dependencies"] == "1"
    assert not run_static([packages], root=tmp_path, today=TODAY).ok
    included = run_static(
        [tmp_path / "lib"], root=tmp_path, today=TODAY, include_dirs=("site-packages",)
    )
    assert {c.group for c in included.failed} == {"lib/site-packages/module/app.py"}


def test_cli_reports_skipped_files_and_writes_them_to_junit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(CLEAN)
    junit = tmp_path / "junit.xml"
    assert main(["conformance", "static", ".", "--junit", str(junit)]) == 0
    assert "skipped: tests 3" in capsys.readouterr().err
    root = ET.fromstring(junit.read_bytes())  # noqa: S314 - the suite's own output
    names = {p.get("name"): p.get("value") for p in root.iter("property")}
    assert names["skipped.tests"] == "3"


def test_cli_includes_a_skipped_directory_on_request(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "app.py").write_text("X = 1\n", encoding="utf-8")
    (tmp_path / "examples").mkdir()
    (tmp_path / "examples" / "demo.py").write_text("eval(x)\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert main(["conformance", "static", "."]) == 0
    assert main(["conformance", "static", ".", "--include-dir", "examples"]) == 1
    assert "FAIL examples/demo.py code-exec" in capsys.readouterr().err


def test_two_findings_on_one_line_are_two_places(tmp_path: Path) -> None:
    (tmp_path / "server.py").write_text(
        "import subprocess\n\ndef run(a, b):\n    subprocess.run(a); subprocess.run(b)\n",
        encoding="utf-8",
    )
    assert len(scan_source((tmp_path / "server.py").read_text(encoding="utf-8"), "server.py")) == 2
    allowed = load_static_exceptions(exceptions_file(tmp_path, ENTRY.format(expires="2027-05-20")))
    result = run_static([tmp_path], root=tmp_path, exceptions=allowed, today=TODAY)
    failures = [m for c in result.failed for m in c.failures]
    assert failures
    assert all("2 found, 1 excepted in run" in m for m in failures)
    assert len(scan_source("eval(a); eval(b);\n", "probe.ts")) == 2


PREFIX_ENTRY = """
[[exception]]
rule = "scope-build"
path = "{path}"
within = "<module>"
subject = "aud-"
input = "fixed"
reason = "The module defines the scope prefix once as a constant at module level."
expires = 2027-05-20
approved_by = "security officer"
"""


@pytest.mark.parametrize(
    ("name", "source", "line"),
    [
        ("server.py", 'PREFIX = "aud-"\n\n\ndef build(x):\n    return f"{PREFIX}{x}"\n', 5),
        ("server.py", 'PREFIX = "aud-"\n\n\ndef build(x):\n    return PREFIX + x\n', 5),
        (
            "server.py",
            'PREFIX = "aud-"\n\n\ndef build(x):\n    return "{}{}".format(PREFIX, x)\n',
            5,
        ),
        (
            "handler.ts",
            'const PREFIX = "aud-";\nfunction build(x) {\n  return `${PREFIX}${x}`;\n}\n',
            3,
        ),
        ("handler.ts", 'const PREFIX = "aud-";\nfunction build(x) {\n  return PREFIX + x;\n}\n', 3),
        (
            "handler.ts",
            'const PREFIX = "aud-" as const;\nfunction build(x) {\n  return PREFIX + x;\n}\n',
            3,
        ),
        (
            "handler.ts",
            'const PREFIX: Scope = "aud-";\nfunction build(x) {\n  return `${PREFIX}${x}`;\n}\n',
            3,
        ),
        (
            "handler.ts",
            'const PREFIX = "aud-" satisfies string;\n'
            "function build(x) {\n  return PREFIX + x;\n}\n",
            3,
        ),
        (
            "handler.ts",
            'const PREFIX = "aud-", LIMIT = 1;\nfunction build(x) {\n  return PREFIX + x;\n}\n',
            3,
        ),
        (
            "handler.ts",
            'const PREFIX = "aud-"; const other = 1;\nfunction build(x) {\n'
            "  return PREFIX.concat(x);\n}\n",
            3,
        ),
    ],
)
def test_excepted_prefix_constant_does_not_cover_a_builder_elsewhere(
    tmp_path: Path, name: str, source: str, line: int
) -> None:
    (tmp_path / name).write_text(source, encoding="utf-8")
    allowed = load_static_exceptions(exceptions_file(tmp_path, PREFIX_ENTRY.format(path=name)))
    result = run_static([tmp_path], root=tmp_path, exceptions=allowed, today=TODAY)
    failures = [m for c in result.failed for m in c.failures]
    assert failures == [f"{name}:{line}: scope built from strings"]


@pytest.mark.parametrize(
    "source",
    [
        "from papaia_kit.names.rules import AUD_PREFIX\n",
        "from papaia_kit.names.rules import AUD_PREFIX as P\n",
        "import papaia_kit.names.rules as r\n\n\ndef build(x):\n    return r.AUD_PREFIX + x\n",
        "import papaia_kit.names.rules\n\n\ndef f():\n"
        "    return papaia_kit.names.rules.AUD_PREFIX\n",
    ],
)
def test_the_kit_prefix_constant_is_reported_outside_the_register(source: str) -> None:
    assert {f.rule for f in scan_source(source, "server.py")} == {"scope-build"}


@pytest.mark.parametrize(
    "source",
    [
        'class K:\n    Q = "SELECT * FROM t WHERE id = %s"\n\n    def m(self, x):\n'
        "        return self.Q % x\n",
        'class K:\n    Q = "SELECT * FROM t WHERE id = {}"\n\n    def m(self, x):\n'
        "        return K.Q.format(x)\n",
        'class K:\n    P = "aud-"\n\n    def m(self, x):\n        return f"{self.P}{x}"\n',
    ],
)
def test_class_constants_count_as_literal_text_inside_methods(source: str) -> None:
    rules = {f.rule for f in scan_source(source, "server.py") if f.within == "K.m"}
    assert rules & {"query-build", "scope-build"}


def test_class_constant_of_another_class_is_not_resolved_through_self() -> None:
    source = (
        'class A:\n    Q = "SELECT * FROM t WHERE id = %s"\n\n'
        "class B:\n    def m(self, x):\n        return self.Q % x\n"
    )
    assert scan_source(source, "server.py") == []


@pytest.mark.parametrize(
    "script",
    [
        "globalThis.eval(x);\n",
        "window.eval(x);\n",
        "self.eval(x);\n",
        "global.eval(x);\n",
        "(0, eval)(x);\n",
        "eval?.(x);\n",
        "const e = eval;\n",
        "call(eval);\n",
        "globalThis.Function(x);\n",
        "new globalThis.Function(x);\n",
        "(0, Function)(x);\n",
        "Function?.(x);\n",
    ],
)
def test_script_eval_forms_are_reported(script: str) -> None:
    assert {f.rule for f in scan_source(script, "probe.ts")} == {"code-exec"}, script


@pytest.mark.parametrize(
    "script",
    [
        "type E = { eval: (t: string) => number };\n",
        "const o = { eval: 1, other: 2 };\n",
        "settings.eval(x);\n",
        "function f(cb: Function): void {}\n",
        "if (x instanceof Function) {}\n",
    ],
)
def test_script_eval_names_that_run_nothing_stay_silent(script: str) -> None:
    assert scan_source(script, "probe.ts") == [], script


@pytest.mark.parametrize(
    "script",
    [
        'const s = ["aud", x].join("-");\n',
        "const s = ['aud', x].join('-');\n",
        'const P = "aud";\nfunction f(x) {\n  return [P, x].join("-");\n}\n',
    ],
)
def test_script_joined_scope_is_reported(script: str) -> None:
    assert {f.rule for f in scan_source(script, "probe.ts")} == {"scope-build"}, script


def test_pending_approvals_are_rejected_on_request(tmp_path: Path) -> None:
    pending = ENTRY.format(expires="2027-05-20").replace(
        'approved_by = "security officer"',
        'approved_by = "kit maintainers (security officer countersignature pending)"',
    )
    path = exceptions_file(tmp_path, pending)
    assert load_static_exceptions(path)
    with pytest.raises(StaticExceptionError, match="pending"):
        load_static_exceptions(path, require_approved=True)
    approved = exceptions_file(tmp_path, ENTRY.format(expires="2027-05-20"))
    assert load_static_exceptions(approved, require_approved=True)


def test_cli_require_approved_rejects_pending_entries(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "server.py").write_text(
        "import subprocess\n\ndef run(args):\n    return subprocess.run(['git', *args])\n",
        encoding="utf-8",
    )
    exceptions_file(
        tmp_path,
        ENTRY.format(expires="2027-05-20").replace(
            'approved_by = "security officer"', 'approved_by = "maintainers (pending)"'
        ),
    )
    monkeypatch.chdir(tmp_path)
    assert main(["conformance", "static", "."]) == 0
    assert main(["conformance", "static", ".", "--require-approved"]) == 2
    assert "pending" in capsys.readouterr().err


@pytest.mark.parametrize(
    "script",
    [
        'const s = "aud" + "-" + x;\n',
        'const A = "aud";\nconst D = "-";\nfunction f(x) {\n  return A + D + x;\n}\n',
        'const A = "aud";\nfunction f(x) {\n  return A + "-" + x;\n}\n',
        'const LATER = 1, A = "aud";\nfunction f(x) {\n  return A + "-" + x;\n}\n',
        'const id: (a: string) => string = (a) => a, A = "aud";\n'
        'function f(x) {\n  return A + "-" + x;\n}\n',
        'const s = "aud".concat("-", x);\n',
        'const P = "aud-";\nfunction f(x) {\n  return P.concat(x);\n}\n',
    ],
)
def test_script_plus_chains_and_concat_build_scopes(script: str) -> None:
    built = [f for f in scan_source(script, "probe.ts") if f.message == "scope built from strings"]
    assert built, script
    assert {f.within for f in built} == ({"f"} if "function f" in script else {"<module>"})


@pytest.mark.parametrize(
    "script",
    [
        'const q = "SELECT * " + "FROM t " + "WHERE id = " + id;\n',
        'const B = "SELECT * FROM t";\nfunction f(id) {\n  return B + " WHERE id = " + id;\n}\n',
    ],
)
def test_script_plus_chains_of_query_text_are_reported(script: str) -> None:
    assert "query-build" in {f.rule for f in scan_source(script, "probe.ts")}, script


@pytest.mark.parametrize(
    "script",
    [
        'const s = "a" + "b";\n',
        'let n = 0;\nn += 1;\nconst t = "x" + n;\n',
    ],
)
def test_script_plus_chains_without_scope_or_query_stay_quiet(script: str) -> None:
    assert scan_source(script, "probe.ts") == [], script


def test_script_constant_built_at_runtime_is_no_constant() -> None:
    script = 'const P = "aud-" + suffix;\nfunction f(x) {\n  return P + x;\n}\n'
    assert [f.within for f in scan_source(script, "probe.ts")] == ["<module>"]


def test_script_static_prefix_chain_is_a_bare_prefix() -> None:
    findings = scan_source('const P = "aud" + "-";\n', "probe.ts")
    assert [f.message for f in findings] == ["bare scope prefix; use exchangeScope()"]


def test_script_constant_not_joined_with_plus_is_not_a_finding() -> None:
    script = 'const P = "aud-";\nfunction f() {\n  return exchangeScope(P);\n}\n'
    assert [f.within for f in scan_source(script, "probe.ts")] == ["<module>"]


def test_script_nested_array_joins_are_scanned_in_linear_time() -> None:
    depth = 20_000
    script = "const s = " + "[" * depth + "x" + '].join("")' * depth + ";\n"
    started = time.monotonic()
    scan_source(script, "probe.ts")
    assert time.monotonic() - started < 5


@pytest.mark.parametrize(
    "source",
    [
        'def f(x):\n    return "%(a)s-%(b)s" % {"a": "aud", "b": x}\n',
        "from papaia_kit.names import rules\n\n\ndef f(x):\n"
        '    return getattr(rules, "AUD_PREFIX") + x\n',
        "from papaia_kit.names.rules import *\n\n\ndef f(x):\n    return AUD_PREFIX + x\n",
        'def f(x):\n    return "-".join(["aud"] + [x])\n',
    ],
)
def test_python_scope_builder_forms_are_reported_in_the_function(source: str) -> None:
    rules = {f.rule for f in scan_source(source, "server.py") if f.within == "f"}
    assert rules == {"scope-build"}, source


def test_python_star_import_of_the_kit_prefix_is_reported() -> None:
    findings = scan_source("from papaia_kit.names.rules import *\n", "server.py")
    assert [(f.rule, f.within) for f in findings] == [("scope-build", "<module>")]


@pytest.mark.parametrize(
    "source",
    [
        'import builtins\n\n\ndef f(x):\n    return builtins.__dict__.get("eval")(x)\n',
        'def f(x):\n    return __builtins__.get("exec")(x)\n',
        'import builtins\n\n\ndef f(x):\n    return vars(builtins).get("compile")(x)\n',
    ],
)
def test_python_builtins_lookup_with_get_is_reported(source: str) -> None:
    assert {f.rule for f in scan_source(source, "server.py")} == {"code-exec"}, source


def test_python_get_of_another_name_on_builtins_is_quiet() -> None:
    source = 'import builtins\n\n\ndef f():\n    return builtins.__dict__.get("len")\n'
    assert scan_source(source, "server.py") == []


@pytest.mark.parametrize(
    "approver",
    ["kit maintainers", "maintainers (countersignature outstanding)"],
)
def test_require_approved_needs_the_security_officer(tmp_path: Path, approver: str) -> None:
    entry = ENTRY.format(expires="2027-05-20").replace(
        'approved_by = "security officer"', f'approved_by = "{approver}"'
    )
    path = exceptions_file(tmp_path, entry)
    assert load_static_exceptions(path)
    with pytest.raises(StaticExceptionError, match="security officer"):
        load_static_exceptions(path, require_approved=True)


@pytest.mark.parametrize(
    ("name", "script"),
    [
        ("top-level constants on one line", "const a = 1 " * 20_000),
        ("unbalanced declarators", "".join(f"const C{i} = foo(\n" for i in range(20_000))),
        ("template escapes", "const t = `" + "\\n" * 400_000 + "`;\n"),
        ("deep braces", "{" * 40_000 + "}" * 40_000),
        ("deep named functions", "function a() {" * 10_000 + "eval(x);" + "}" * 10_000),
        ("typed member headers", "a:b" * 20_000 + "{}\n"),
        ("method headers with types", "a(): b " * 20_000 + "= {}\n"),
        ("chained concat calls", 'const s = "a"' + ".concat(x)" * 20_000 + ";\n"),
        ("grouping parentheses", 'const s = "aud" + ' + "(" * 50_000 + "x" + ")" * 50_000 + ";\n"),
    ],
)
def test_script_scan_stays_linear_on_adversarial_input(name: str, script: str) -> None:
    started = time.monotonic()
    scan_source(script, "probe.ts")
    assert time.monotonic() - started < 5, name


@pytest.mark.parametrize(
    "script",
    [
        'const s = "aud" + ("-" + x);\n',
        'const s = "aud" + ("-") + x;\n',
        'const s = ("aud" + "-") + x;\n',
        'const S = "-";\nfunction f(x) {\n  return ["aud", x].join(S);\n}\n',
        'const s = "aud".concat("-") + x;\n',
        'const s = "aud" + "-".concat(x);\n',
        'const s = ["aud", "-"].join("") + x;\n',
        'const s = `${"aud"}-${x}`;\n',
        "const s = `${'aud'}${'-'}${x}`;\n",
    ],
)
def test_script_split_prefix_forms_build_scopes(script: str) -> None:
    built = [f for f in scan_source(script, "probe.ts") if f.message == "scope built from strings"]
    assert len(built) == 1, script


@pytest.mark.parametrize(
    "script",
    [
        'const s = f("aud") + "-" + x;\n',
        'const s = ["aud", x].join();\n',
        'const s = "aud" + y("-" + x);\n',
    ],
)
def test_script_calls_are_not_read_as_grouping(script: str) -> None:
    assert scan_source(script, "probe.ts") == [], script


def test_script_query_in_a_parenthesised_operand_is_one_place() -> None:
    script = 'const q = "SELECT * FROM t" + (" WHERE id = " + x);\n'
    findings = scan_source(script, "probe.ts")
    assert [f.rule for f in findings] == ["query-build"]


@pytest.mark.parametrize(
    "source",
    [
        'def f(x):\n    return "{a}-{b}".format_map({"a": "aud", "b": x})\n',
        'def f(x):\n    return "{a}-{b}".format(**{"a": "aud", "b": x})\n',
        "from papaia_kit.names import rules\n\n\ndef f(x):\n"
        '    return getattr(rules, "AUD_" + "PREFIX") + x\n',
    ],
)
def test_python_mapping_format_and_built_getattr_names_are_reported(source: str) -> None:
    rules = {f.rule for f in scan_source(source, "server.py") if f.within == "f"}
    assert rules == {"scope-build"}, source


@pytest.mark.parametrize(
    ("name", "source"),
    [
        (
            "app.ts",
            'const A0 = "xx";\n'
            + "".join(f"const A{i} = A{i - 1} + A{i - 1};\n" for i in range(1, 26)),
        ),
        ("app.ts", f'const A = "{"x" * 100_000}";\n' + "A + y;\n" * 400),
        ("app.py", f'A = "{"x" * 100_000}"\n' + "A + y\n" * 400),
    ],
)
def test_constants_pasted_beyond_the_text_bound_fail_load(
    tmp_path: Path, name: str, source: str
) -> None:
    (tmp_path / name).write_text(source, encoding="utf-8")
    result = run_static([tmp_path], root=tmp_path, today=TODAY)
    (only,) = result.cases
    assert (only.group, only.name, only.ok) == (name, "load", False)
    assert "MiB of text" in only.failures[0]


def test_python_long_plus_chain_is_read_once() -> None:
    source = "y = 'a'" + " + x" * 3_000 + "\n"
    started = time.monotonic()
    scan_source(source, "server.py")
    assert time.monotonic() - started < 2


@pytest.mark.parametrize(
    ("script", "column"),
    [
        ('q(a + ("aud-" + b));\n', 7),
        ("q(prefix + (`aud-${b}`));\n", 12),
        ('q(a + "aud-".concat(b));\n', 6),
        ("q(a + `aud-${b}`);\n", 6),
        ('q(a + ("x" + ("aud-" + b)));\n', 14),
        # The bare prefix literal inside a chain, as the Python scanner reports it.
        ('const s = "x" + "aud-" + y;\n', 16),
    ],
)
def test_script_scope_built_in_an_operand_after_a_runtime_value_is_reported(
    script: str, column: int
) -> None:
    findings = scan_source(script, "probe.ts")
    assert [(f.rule, f.column) for f in findings] == [("scope-build", column)], script


@pytest.mark.parametrize(
    "script",
    [
        'q(["aud-", x].join(""));\n',
        'const S = "";\nq(["aud-", x].join(S));\n',
        'q(["aud-", x].join());\n',
    ],
)
def test_script_joined_scope_is_one_place(script: str) -> None:
    findings = scan_source(script, "probe.ts")
    assert [(f.rule, f.subject) for f in findings] == [("scope-build", "aud-")], script


# Query text from a constant, read only if the bound was not swallowed earlier.
QUERY_CONSTANT = 'S = "SELECT * FROM t WHERE id = "\n'


@pytest.mark.parametrize(
    "spend",
    [
        'a{i} = "{{}}{{}}".format(x, BIG)\n',
        'a{i} = "%(b)s%(a)s" % {{"b": x, "a": BIG}}\n',
    ],
)
def test_text_bound_overflow_inside_format_fails_load(tmp_path: Path, spend: str) -> None:
    # A runtime value first, then the large constant: the bound runs out while
    # the values are filled in, and the overflow must not pass as a format error.
    source = (
        f'BIG = "{"x" * 1_500_000}"\n'
        + QUERY_CONSTANT
        + "".join(spend.format(i=i) for i in range(30))
        + 'q = "{1}{0}".format(x, S)\n'
    )
    (tmp_path / "app.py").write_text(source, encoding="utf-8")
    result = run_static([tmp_path], root=tmp_path, today=TODAY)
    (only,) = result.cases
    assert (only.group, only.name, only.ok) == ("app.py", "load", False)
    assert "MiB of text" in only.failures[0]


@pytest.mark.parametrize("operator", ["-", "1 ** ", "not "])
def test_python_nested_too_deeply_for_the_parser_fails_load(tmp_path: Path, operator: str) -> None:
    (tmp_path / "deep.py").write_text("x = " + operator * 20_000 + "1\n", encoding="utf-8")
    result = run_static([tmp_path], root=tmp_path, today=TODAY)
    (only,) = result.cases
    assert (only.group, only.name, only.ok) == ("deep.py", "load", False)
    assert "too complex" in only.failures[0]


ISOLATED = """
[[exception]]
rule = "code-exec"
path = "runner.py"
within = "run"
subject = "exec"
input = "isolated-execution"
isolated_service = "sandbox-executor"
reason = "Runs the submitted code; that is the purpose of the isolated service."
expires = 2027-05-20
approved_by = "security officer"
"""
RUNNER = "def run(source):\n    exec(source, {})\n"


def test_isolated_execution_excepts_running_submitted_code(tmp_path: Path) -> None:
    (tmp_path / "runner.py").write_text(RUNNER, encoding="utf-8")
    assert not run_static([tmp_path], root=tmp_path, today=TODAY).ok
    (entry,) = load_static_exceptions(exceptions_file(tmp_path, ISOLATED))
    assert (entry.input, entry.isolated_service) == ("isolated-execution", "sandbox-executor")
    result = run_static([tmp_path], root=tmp_path, exceptions=(entry,), today=TODAY)
    assert result.ok, [c.failures for c in result.failed]


@pytest.mark.parametrize("rule", [r for r in STATIC_RULES if r != "code-exec"])
def test_isolated_execution_is_refused_for_every_other_rule(tmp_path: Path, rule: str) -> None:
    body = ISOLATED.replace('rule = "code-exec"', f'rule = "{rule}"')
    with pytest.raises(StaticExceptionError, match="only valid for rule code-exec"):
        load_static_exceptions(exceptions_file(tmp_path, body))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (('isolated_service = "sandbox-executor"\n', ""), "needs the field isolated_service"),
        (('"sandbox-executor"', '""'), "isolated_service"),
        (('"sandbox-executor"', '"Sandbox Executor"'), "no service name"),
        (('"sandbox-executor"', '"../executor"'), "no service name"),
        (('"sandbox-executor"', f'"{"a" * 64}"'), "isolated_service"),
        (('"sandbox-executor"', "7"), "isolated_service"),
        (('input = "isolated-execution"', 'input = "fixed"'), "only valid with input"),
        (('input = "isolated-execution"', 'input = "operator-config"'), "only valid with input"),
        (('input = "isolated-execution"', 'input = "isolated"'), "is not one of"),
    ],
)
def test_isolated_execution_entry_needs_its_service(
    tmp_path: Path, change: tuple[str, str], message: str
) -> None:
    body = ISOLATED.replace(*change)
    assert body != ISOLATED
    with pytest.raises(StaticExceptionError, match=message):
        load_static_exceptions(exceptions_file(tmp_path, body))


@pytest.mark.parametrize(
    "approver",
    [
        "core maintainers (security officer countersignature pending)",
        "security officer, PENDING",
        "core maintainers",
    ],
)
@pytest.mark.parametrize("require_approved", [False, True])
def test_isolated_execution_never_passes_unapproved(
    tmp_path: Path, approver: str, require_approved: bool
) -> None:
    body = ISOLATED.replace('approved_by = "security officer"', f'approved_by = "{approver}"')
    path = exceptions_file(tmp_path, body)
    with pytest.raises(StaticExceptionError, match="security officer"):
        load_static_exceptions(path, require_approved=require_approved)


def test_isolated_execution_leaves_other_pending_entries_as_they_were(tmp_path: Path) -> None:
    pending = ENTRY.format(expires="2027-05-20").replace(
        'approved_by = "security officer"', 'approved_by = "maintainers (pending)"'
    )
    loaded = load_static_exceptions(exceptions_file(tmp_path, pending + ISOLATED))
    assert [e.input for e in loaded] == ["fixed", "isolated-execution"]
    assert loaded[0].isolated_service is None


def test_cli_rejects_a_pending_isolated_execution_entry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "runner.py").write_text(RUNNER, encoding="utf-8")
    exceptions_file(
        tmp_path,
        ISOLATED.replace('approved_by = "security officer"', 'approved_by = "pending"'),
    )
    monkeypatch.chdir(tmp_path)
    assert main(["conformance", "static", "."]) == 2
    assert "isolated-execution" in capsys.readouterr().err
    exceptions_file(tmp_path, ISOLATED)
    assert main(["conformance", "static", "."]) == 0


@pytest.mark.parametrize(
    "subject",
    [
        "pickle.loads",
        "marshal.load",
        "yaml.load",
        "yaml.unsafe_load",
        "importlib.import_module",
        "__import__",
        "getattr(os)",
        "code.interact",
        "import()",
        "require()",
        "timer with text",
    ],
)
def test_isolated_execution_covers_only_running_code_and_processes(
    tmp_path: Path, subject: str
) -> None:
    body = ISOLATED.replace('subject = "exec"', f'subject = "{subject}"')
    with pytest.raises(StaticExceptionError, match="covers running the submitted code"):
        load_static_exceptions(exceptions_file(tmp_path, body))


@pytest.mark.parametrize(
    ("name", "source", "subject"),
    [
        ("runner.py", "def run(code):\n    compile(code, '<c>', 'exec')\n", "compile"),
        (
            "runner.py",
            "import subprocess\n\n\ndef run(argv):\n    subprocess.Popen(argv)\n",
            "subprocess.Popen",
        ),
        (
            "runner.py",
            "import runpy\n\n\ndef run(path):\n    runpy.run_path(path)\n",
            "runpy.run_path",
        ),
        ("runner.js", "function run(code) {\n  return new Function(code)()\n}\n", "Function"),
        (
            "runner.py",
            'import subprocess\n\n\ndef run(argv):\n    getattr(subprocess, "Popen")(argv)\n',
            "subprocess.Popen",
        ),
    ],
)
def test_isolated_execution_covers_the_calls_of_an_executor(
    tmp_path: Path, name: str, source: str, subject: str
) -> None:
    (tmp_path / name).write_text(source, encoding="utf-8")
    body = ISOLATED.replace("runner.py", name).replace('subject = "exec"', f'subject = "{subject}"')
    entries = load_static_exceptions(exceptions_file(tmp_path, body))
    result = run_static([tmp_path], root=tmp_path, exceptions=entries, today=TODAY)
    assert result.ok, [c.failures for c in result.failed]


def test_approval_message_names_isolated_execution_only_when_it_is_concerned(
    tmp_path: Path,
) -> None:
    pending = ENTRY.format(expires="2027-05-20").replace(
        'approved_by = "security officer"', 'approved_by = "maintainers (pending)"'
    )
    with pytest.raises(StaticExceptionError) as refused:
        load_static_exceptions(exceptions_file(tmp_path, pending), require_approved=True)
    assert "approval pending" in str(refused.value)
    assert "isolated-execution" not in str(refused.value)
