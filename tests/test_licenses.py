"""License policy, expression evaluation, lock readers and the CLI."""

from __future__ import annotations

import json
import shutil
import sys
from datetime import date
from importlib import metadata
from pathlib import Path
from typing import Any

import pytest
import yaml

from papaia_kit.cli import main
from papaia_kit.licenses import (
    Exceptions,
    LicenseExpressionError,
    PolicyError,
    Record,
    evaluate,
    json_records,
    load_exceptions,
    load_policy,
    npm_records,
    parse_expression,
    render_markdown,
    sources,
)
from papaia_kit.licenses.media import load_register
from tests.conftest import FIXTURES, REPO_ROOT

LICENSES = FIXTURES / "licenses"
TODAY = date(2026, 11, 20)
NO_EXCEPTIONS = Exceptions(exceptions=(), verified=())


def _check(record: Record, exceptions: Exceptions = NO_EXCEPTIONS) -> str | None:
    return evaluate(record, load_policy(), exceptions, today=TODAY)


def _exceptions(tmp_path: Path, body: str) -> Exceptions:
    path = tmp_path / "license-exceptions.toml"
    path.write_text("version = 1\n" + body, encoding="utf-8")
    return load_exceptions(path)


MPL_EXCEPTION = """
[[exception]]
package = "certifi"
version = "2026.1.4"
license = "MPL-2.0"
scope = "runtime"
reason = "Mozilla CA bundle shipped as data, unmodified."
adr = "0019"
expires = {expires}
approved_by = "Platform PO"
"""


# --- policy ---------------------------------------------------------------


def test_shipped_policy_matches_the_specified_classes() -> None:
    policy = load_policy()
    assert policy.class_of("MIT") == "permissive"
    assert policy.class_of("Apache-2.0 WITH LLVM-exception") == "permissive"
    assert policy.class_of("OFL-1.1") == "fonts"
    assert policy.class_of("MPL-2.0") == "weak"
    assert policy.class_of("GPL-3.0-only") == "strong"
    assert policy.class_of("AGPL-3.0-or-later") == "network"
    assert policy.class_of("BUSL-1.1") == "restricted"
    assert policy.class_of("LicenseRef-Proprietary") == "proprietary"
    assert policy.class_of("WTFPL") == "unknown"
    runtime = policy.scopes["runtime"]
    assert {"strong", "network", "restricted", "proprietary", "unknown"} <= runtime.deny
    assert runtime.conditional == frozenset({"weak"})
    assert set(policy.scopes) == {"runtime", "build", "test", "service"}
    assert "flow" in policy.editions


@pytest.mark.parametrize(
    ("snippet", "message"),
    [
        ("version = 2\n", "version"),
        ('version = 1\nsurprise = "x"\n', "unknown key"),
        (
            'version = 1\n[classes]\npermissive = ["MIT"]\n[scope.runtime]\nallow = ["nonsense"]\n',
            "unknown class",
        ),
        (
            'version = 1\n[classes]\npermissive = ["MIT"]\nstrong = ["MIT"]\n',
            "more than one class",
        ),
    ],
)
def test_invalid_policy_is_rejected(tmp_path: Path, snippet: str, message: str) -> None:
    path = tmp_path / "policy.toml"
    path.write_text(snippet, encoding="utf-8")
    with pytest.raises(PolicyError, match=message):
        load_policy(path)


# --- expressions ------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["MIT", "MIT OR GPL-3.0-only", "(Apache-2.0 OR BSD-3-Clause)", "MIT AND (ISC OR 0BSD)"],
)
def test_parse_accepts_valid_expressions(text: str) -> None:
    parse_expression(text)


@pytest.mark.parametrize("text", ["", "MIT OR", "(MIT", "MIT)", "AND MIT", "MIT WITH", "a b"])
def test_parse_rejects_malformed_expressions(text: str) -> None:
    with pytest.raises(LicenseExpressionError):
        parse_expression(text)


@pytest.mark.parametrize(
    ("license_text", "scope", "passes"),
    [
        ("MIT", "runtime", True),
        ("MIT License", "runtime", True),
        ("Apache Software License", "runtime", False),
        ("Apache Software License 2.0", "runtime", True),
        ("mit or gpl-3.0-only", "runtime", True),
        ("MIT AND GPL-3.0-only", "runtime", False),
        ("Apache-2.0 WITH LLVM-exception", "runtime", True),
        ("GPL-2.0-only WITH Classpath-exception-2.0", "runtime", False),
        ("GPL-3.0-only", "runtime", False),
        ("GPL-3.0-only", "build", True),
        ("AGPL-3.0-only", "test", True),
        ("SSPL-1.0", "build", False),
        ("BSD License", "runtime", False),
        ("", "runtime", False),
        ("MIT OR", "runtime", False),
        ("MPL-2.0", "runtime", False),
        ("MPL-2.0", "build", True),
    ],
)
def test_evaluate(license_text: str, scope: str, passes: bool) -> None:
    reason = _check(Record("pkg", "1.0", license_text, scope))
    assert (reason is None) is passes, reason


@pytest.mark.parametrize("scope", ["build", "test"])
@pytest.mark.parametrize("license_text", ["CC-BY-4.0", "OFL-1.1", "MIT AND CC-BY-4.0"])
def test_fonts_and_attribution_licenses_pass_in_build_and_test_scope(
    license_text: str, scope: str
) -> None:
    # Build and test tools may carry any free license (caniuse-lite is CC-BY-4.0, build only).
    assert _check(Record("caniuse-lite", "1.0.30001700", license_text, scope)) is None


def test_build_and_test_scope_allow_every_free_class() -> None:
    free = {"permissive", "fonts", "attribution", "weak", "strong", "network"}
    scopes = load_policy().scopes
    for scope in ("build", "test"):
        assert scopes[scope].allow == free, scope


def test_attribution_license_in_runtime_scope_follows_the_runtime_rule() -> None:
    runtime = load_policy().scopes["runtime"]
    assert runtime.allow == frozenset({"permissive", "fonts", "attribution"})
    assert runtime.conditional == frozenset({"weak"})
    assert _check(Record("caniuse-lite", "1.0.30001700", "CC-BY-4.0", "runtime")) is None
    reason = _check(Record("caniuse-lite", "1.0.30001700", "CC-BY-4.0 AND GPL-3.0-only", "runtime"))
    assert reason is not None
    assert "not allowed in scope runtime" in reason


@pytest.mark.parametrize("license_text", ["SSPL-1.0", "CC-BY-NC-4.0", "CC-BY-4.0 AND BUSL-1.1"])
def test_restricted_license_in_build_scope_still_fails(license_text: str) -> None:
    reason = _check(Record("buildtool", "1.0", license_text, "build"))
    assert reason is not None
    assert "not allowed in scope build" in reason


def test_cli_passes_build_scope_attribution_records(tmp_path: Path) -> None:
    records = tmp_path / "records.json"
    records.write_text(
        json.dumps(
            [
                {
                    "name": "caniuse-lite",
                    "version": "1.0.30001700",
                    "license": "CC-BY-4.0",
                    "scope": "build",
                },
                {"name": "font-pack", "version": "5.2.0", "license": "OFL-1.1", "scope": "test"},
            ]
        ),
        encoding="utf-8",
    )
    assert main(["licenses", "check", "--records", str(records)]) == 0


def test_unknown_scope_is_rejected() -> None:
    with pytest.raises(PolicyError, match="scope"):
        _check(Record("pkg", "1.0", "MIT", "production"))


# --- exceptions and verified entries ----------------------------------------


def test_weak_copyleft_passes_with_a_matching_exception(tmp_path: Path) -> None:
    exceptions = _exceptions(tmp_path, MPL_EXCEPTION.format(expires="2027-06-30"))
    assert _check(Record("certifi", "2026.1.4", "MPL-2.0", "runtime"), exceptions) is None


def test_exception_does_not_cover_another_version(tmp_path: Path) -> None:
    exceptions = _exceptions(tmp_path, MPL_EXCEPTION.format(expires="2027-06-30"))
    reason = _check(Record("certifi", "2026.2.0", "MPL-2.0", "runtime"), exceptions)
    assert reason is not None
    assert "exception" in reason


def test_expired_exception_fails(tmp_path: Path) -> None:
    exceptions = _exceptions(tmp_path, MPL_EXCEPTION.format(expires="2026-01-31"))
    reason = _check(Record("certifi", "2026.1.4", "MPL-2.0", "runtime"), exceptions)
    assert reason is not None
    assert "expired" in reason


def test_exception_never_lifts_a_denied_class(tmp_path: Path) -> None:
    body = MPL_EXCEPTION.format(expires="2027-06-30").replace("MPL-2.0", "GPL-3.0-only")
    exceptions = _exceptions(tmp_path, body)
    assert _check(Record("certifi", "2026.1.4", "GPL-3.0-only", "runtime"), exceptions)


def test_verified_entry_replaces_ambiguous_metadata(tmp_path: Path) -> None:
    exceptions = _exceptions(
        tmp_path,
        '[[verified]]\npackage = "oldlib"\nversion = "2.0"\nlicense = "BSD-3-Clause"\n'
        'source = "https://example.org/oldlib/LICENSE"\n',
    )
    assert _check(Record("oldlib", "2.0", "BSD License", "runtime"), exceptions) is None
    assert _check(Record("oldlib", "2.1", "BSD License", "runtime"), exceptions)


@pytest.mark.parametrize(
    "body",
    [
        '[[exception]]\npackage = "x"\n',
        MPL_EXCEPTION.format(expires="2027-06-30") + 'extra = "field"\n',
        MPL_EXCEPTION.format(expires='"someday"'),
        MPL_EXCEPTION.format(expires="2027-06-30").replace('"runtime"', '"prod"'),
        '[[verified]]\npackage = "x"\nversion = "1"\nlicense = "MIT"\nsource = "notes"\n',
        '[unexpected]\nkey = "value"\n',
    ],
)
def test_invalid_exceptions_file_is_rejected(tmp_path: Path, body: str) -> None:
    with pytest.raises(PolicyError):
        _exceptions(tmp_path, body)


# --- lock readers -------------------------------------------------------------


def test_npm_lock_reader_maps_dev_to_build_and_skips_own_packages() -> None:
    records = {r.name: r for r in npm_records(LICENSES / "package-lock.json")}
    assert set(records) == {"left-pad", "@scope/ui", "nested", "gpl-build-tool"}
    assert records["gpl-build-tool"].scope == "build"
    assert records["@scope/ui"].scope == "runtime"
    assert records["nested"].license == "ISC"
    assert records["left-pad"].version == "1.3.0"


def test_npm_lock_reader_rejects_old_lockfile_versions() -> None:
    with pytest.raises(PolicyError, match="lockfileVersion"):
        npm_records(LICENSES / "package-lock-v2.json")


def test_json_records_reject_unknown_fields(tmp_path: Path) -> None:
    path = tmp_path / "records.json"
    path.write_text(json.dumps([{"name": "a", "license": "MIT", "colour": "red"}]))
    with pytest.raises(PolicyError, match="unknown"):
        json_records(path)


# --- CLI ----------------------------------------------------------------------


def test_cli_passes_on_allowed_licenses(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["licenses", "check", "--records", str(LICENSES / "clean.json")]) == 0
    assert "3 packages" in capsys.readouterr().out


def test_cli_fails_on_a_seeded_forbidden_license(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["licenses", "check", "--records", str(LICENSES / "seeded-gpl.json")]) == 1
    err = capsys.readouterr().err
    assert "seeded-copyleft-lib" in err
    assert "GPL-3.0-only" in err


def test_cli_fails_on_a_runtime_network_copyleft_npm_package() -> None:
    assert main(["licenses", "check", "--npm-lock", str(LICENSES / "package-lock-agpl.json")]) == 1


def test_cli_passes_npm_lock_with_dev_only_copyleft() -> None:
    assert main(["licenses", "check", "--npm-lock", str(LICENSES / "package-lock.json")]) == 0


def test_cli_writes_a_json_report(tmp_path: Path) -> None:
    report = tmp_path / "report.json"
    args = ["licenses", "check", "--records", str(LICENSES / "seeded-gpl.json")]
    assert main([*args, "--report", str(report)]) == 1
    data = json.loads(report.read_text(encoding="utf-8"))
    failed = [r for r in data["packages"] if r["violation"]]
    assert [r["name"] for r in failed] == ["seeded-copyleft-lib"]


def test_render_lists_packages_by_section_and_check_detects_drift(tmp_path: Path) -> None:
    records = json_records(LICENSES / "clean.json")
    text = render_markdown(records, NO_EXCEPTIONS, load_policy())
    assert text.index("## Runtime") < text.index("| attrs | 25.4.0 | MIT | permissive | runtime |")
    assert text.index("## Build and test") < text.index("| yamllint |")
    target = tmp_path / "THIRD_PARTY_LICENSES.md"
    args = ["licenses", "render", "--records", str(LICENSES / "clean.json")]
    assert main([*args, "--output", str(target)]) == 0
    assert target.read_text(encoding="utf-8") == text
    assert main([*args, "--output", str(target), "--check"]) == 0
    target.write_text(text + "drift\n", encoding="utf-8")
    assert main([*args, "--output", str(target), "--check"]) == 1


def test_render_names_class_and_scope_per_row() -> None:
    records = [
        Record("attrs", "25.4.0", "MIT", "runtime"),
        Record("dual", "1.0", "MIT OR GPL-3.0-only", "runtime"),
        Record("oldlib", "2.0", "BSD License", "runtime"),
        Record("pytest", "9.2.0", "MIT", "test"),
        Record("yamllint", "1.38.0", "GPL-3.0-or-later", "build"),
    ]
    text = render_markdown(records, NO_EXCEPTIONS, load_policy())
    header = "| Package | Version | License | Class | Scope | Ecosystem | Source |"
    assert header in text
    assert "| dual | 1.0 | MIT OR GPL-3.0-only | permissive OR strong | runtime |" in text
    assert "| oldlib | 2.0 | BSD License | unknown | runtime |" in text
    assert "| pytest | 9.2.0 | MIT | permissive | test |" in text
    assert "| yamllint | 1.38.0 | GPL-3.0-or-later | strong | build |" in text


def test_render_uses_the_verified_license(tmp_path: Path) -> None:
    exceptions = _exceptions(
        tmp_path,
        '[[verified]]\npackage = "oldlib"\nversion = "2.0"\nlicense = "BSD-3-Clause"\n'
        'source = "https://example.org/oldlib/LICENSE"\n',
    )
    text = render_markdown(
        [Record("oldlib", "2.0", "BSD License", "runtime")], exceptions, load_policy()
    )
    assert "| oldlib | 2.0 | BSD-3-Clause | permissive | runtime |" in text
    assert "verified: https://example.org/oldlib/LICENSE" in text


# --- installed Python metadata -----------------------------------------------

MIT_TEXT = "MIT License\n\nPermission is hereby granted, free of charge, to any person\n"
GPL_TEXT = "                    GNU GENERAL PUBLIC LICENSE\n                       Version 3\n"


def _dist(
    site: Path,
    name: str,
    version: str,
    headers: list[tuple[str, str]],
    license_files: dict[str, str] | None = None,
) -> metadata.Distribution:
    """A dist-info directory as an installer writes it."""
    info = site / f"{name.replace('-', '_')}-{version}.dist-info"
    info.mkdir(parents=True)
    lines = ["Metadata-Version: 2.4", f"Name: {name}", f"Version: {version}"]
    for key, value in headers:
        lines.append(f"{key}: " + value.replace("\n", "\n        "))
    for rel, text in (license_files or {}).items():
        lines.append(f"License-File: {rel}")
        target = info / "licenses" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    (info / "METADATA").write_text("\n".join(lines) + "\n\n", encoding="utf-8")
    return metadata.PathDistribution(info)


def _classifier(tail: str) -> tuple[str, str]:
    return ("Classifier", f"License :: OSI Approved :: {tail}")


@pytest.mark.parametrize(
    ("headers", "expected", "origin"),
    [
        ([("License-Expression", "MIT OR Apache-2.0")], "MIT OR Apache-2.0", "License-Expression"),
        ([("License", "BSD-3-Clause"), _classifier("MIT License")], "BSD-3-Clause", "License"),
        ([("License", "Apache 2.0")], "Apache-2.0", "License"),
        (
            [("License", "Licensed under the BSD, see LICENSE"), _classifier("MIT License")],
            "MIT AND LicenseRef-unparsed-license-field",
            "Classifier",
        ),
        ([("License", "UNKNOWN"), _classifier("MIT License")], "MIT", "Classifier"),
        ([("License", "see LICENSE"), _classifier("MIT License")], "MIT", "Classifier"),
        (
            [("License", "See the LICENSE.txt file."), _classifier("MIT License")],
            "MIT",
            "Classifier",
        ),
        (
            [("License", "x" * 120), _classifier("MIT License")],
            "MIT AND LicenseRef-unparsed-license-field",
            "Classifier",
        ),
        ([_classifier("Mozilla Public License 2.0 (MPL 2.0)")], "MPL-2.0", "Classifier"),
        (
            [_classifier("MIT License"), _classifier("GNU General Public License v3 (GPLv3)")],
            "MIT AND GPL-3.0-only",
            "Classifier",
        ),
        ([_classifier("Apache Software License")], "Apache Software License", "Classifier"),
        ([("License", "Copyright (c) 2026 Somebody\n\nPermission is hereby granted")], "", "none"),
        ([("License", "x" * 120)], "", "none"),
        ([], "", "none"),
    ],
)
def test_metadata_license_follows_the_specified_order(
    tmp_path: Path, headers: list[tuple[str, str]], expected: str, origin: str
) -> None:
    dist = _dist(tmp_path, "pkg", "1.0", headers, {"LICENSE": MIT_TEXT})
    text, source = sources.metadata_license(dist)
    assert text == expected
    assert source.startswith(origin)
    assert "LICENSE" in source


def test_several_classifiers_fail_in_runtime_scope(tmp_path: Path) -> None:
    dist = _dist(
        tmp_path,
        "pkg",
        "1.0",
        [_classifier("MIT License"), _classifier("GNU Affero General Public License v3")],
    )
    text, _ = sources.metadata_license(dist)
    assert _check(Record("pkg", "1.0", text, "runtime"))


def test_copyleft_text_in_license_files_needs_a_verified_entry(tmp_path: Path) -> None:
    dist = _dist(
        tmp_path,
        "bundler",
        "1.0",
        [("License-Expression", "MIT")],
        {"LICENSE": MIT_TEXT, "vendor/LICENSE.gpl": GPL_TEXT},
    )
    text, source = sources.metadata_license(dist)
    assert text.startswith("MIT AND LicenseRef-")
    assert "vendor/LICENSE.gpl" in source
    assert _check(Record("bundler", "1.0", text, "runtime"))
    gpl_only = _dist(
        tmp_path,
        "gpltool",
        "1.0",
        [("License-Expression", "GPL-3.0-or-later")],
        {"COPYING": GPL_TEXT},
    )
    assert sources.metadata_license(gpl_only)[0] == "GPL-3.0-or-later"


@pytest.mark.parametrize(
    "prose",
    ["GNU GPL v3", "Proprietary, all rights reserved", "Commercial license, see LICENSE"],
)
def test_prose_license_field_is_not_dropped_for_a_classifier(tmp_path: Path, prose: str) -> None:
    dist = _dist(tmp_path, "pkg", "1.0", [("License", prose), _classifier("MIT License")])
    text, _ = sources.metadata_license(dist)
    assert text == "MIT AND LicenseRef-unparsed-license-field"
    assert _check(Record("pkg", "1.0", text, "runtime"))


def test_pasted_copyleft_text_in_the_license_field_needs_a_verified_entry(tmp_path: Path) -> None:
    dist = _dist(
        tmp_path, "pkg", "1.0", [("License", GPL_TEXT.strip()), _classifier("MIT License")]
    )
    text, _ = sources.metadata_license(dist)
    assert text == f"MIT AND {sources.COPYLEFT_FILE_REF}"
    assert _check(Record("pkg", "1.0", text, "runtime"))


@pytest.mark.parametrize(
    "notice",
    [
        "This library is free software; you can redistribute it under the terms of the\n"
        "GNU Lesser General Public License as published by the Free Software Foundation.\n",
        "Licensed under the GNU General Public License version 2.\n",
        "Released under the gnu affero general public license.\n",
    ],
)
def test_copyleft_notice_in_any_case_needs_a_verified_entry(tmp_path: Path, notice: str) -> None:
    dist = _dist(tmp_path, "pkg", "1.0", [("License-Expression", "MIT")], {"vendor/NOTICE": notice})
    text, _ = sources.metadata_license(dist)
    assert text == f"MIT AND {sources.COPYLEFT_FILE_REF}"
    assert _check(Record("pkg", "1.0", text, "runtime"))


_REF = sources.COPYLEFT_FILE_REF
# Fixed passages of permissive and weak-copyleft license texts that name the
# GPL family without placing the package under it.
PSF_PASSAGE = (
    "Notwithstanding the foregoing, with regard to derivative works based\n"
    "on Python 1.6.1 that incorporate non-separable material that was\n"
    "previously distributed under the GNU General Public License (GPL), the\n"
    "law of the Commonwealth of Virginia shall govern this License\n"
)
MPL_PASSAGE = (
    '1.12. "Secondary License"\n'
    "    means either the GNU General Public License, Version 2.0, the GNU\n"
    "    Lesser General Public License, Version 2.1, the GNU Affero General\n"
    "    Public License, Version 3.0, or any later versions of those\n"
    "    licenses.\n"
)


@pytest.mark.parametrize(
    ("expression", "body"), [("PSF-2.0", PSF_PASSAGE), ("MPL-2.0", MPL_PASSAGE)]
)
def test_standard_passages_naming_the_gpl_family_pass(
    tmp_path: Path, expression: str, body: str
) -> None:
    dist = _dist(tmp_path, "pkg", "1.0", [("License-Expression", expression)], {"LICENSE": body})
    assert sources.metadata_license(dist)[0] == expression
    extra = _dist(
        tmp_path / "extra",
        "pkg",
        "1.0",
        [("License-Expression", expression)],
        {"LICENSE": body + "\nParts are licensed under the GNU LGPL.\n"},
    )
    assert sources.metadata_license(extra)[0] == f"{expression} AND {_REF}"


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("MIT OR LGPL-2.1-only", f"(MIT OR LGPL-2.1-only) AND {_REF}"),
        (
            "Apache-2.0 OR (MIT AND LGPL-2.1-only)",
            f"(Apache-2.0 OR (MIT AND LGPL-2.1-only)) AND {_REF}",
        ),
        ("(MIT OR Apache-2.0) AND GPL-2.0-only", "(MIT OR Apache-2.0) AND GPL-2.0-only"),
        ("GPL-2.0-only OR LGPL-3.0-or-later", "GPL-2.0-only OR LGPL-3.0-or-later"),
    ],
)
def test_copyleft_files_are_ignored_only_when_every_choice_is_gpl_family(
    tmp_path: Path, expression: str, expected: str
) -> None:
    dist = _dist(
        tmp_path, "pkg", "1.0", [("License-Expression", expression)], {"COPYING": GPL_TEXT}
    )
    text, _ = sources.metadata_license(dist)
    assert text == expected
    if _REF in expected:
        assert _check(Record("pkg", "1.0", text, "runtime"))


# --- Python projects (uv.lock) --------------------------------------------------

UV_FIXTURE = LICENSES / "uvproject"
LOCKED = {
    "iniconfig": ("2.3.1", "MIT"),
    "pygments": ("2.21.0", "BSD-2-Clause"),
    "pluggy": ("1.7.0", "MIT"),
    "packaging": ("26.3", "Apache-2.0 OR BSD-2-Clause"),
}


@pytest.fixture
def uv_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """A copy of the fixture project, its environment as the running interpreter."""
    project = tmp_path / "project"
    project.mkdir()
    for name in ("pyproject.toml", "uv.lock"):
        shutil.copy(UV_FIXTURE / name, project / name)
    site = tmp_path / "site"
    site.mkdir()
    monkeypatch.delenv("UV_PROJECT_ENVIRONMENT", raising=False)
    monkeypatch.setattr(sys, "prefix", str(project / ".venv"))
    monkeypatch.setattr(
        sources, "installed_distributions", lambda: metadata.distributions(path=[str(site)])
    )
    return project, site


def _install(site: Path, skip: str = "", **override: tuple[str, str]) -> None:
    for name, (version, expression) in {**LOCKED, **override}.items():
        if name != skip:
            _dist(site, name, version, [("License-Expression", expression)])


def _cli_check(project: Path, *extra: str) -> int:
    return main(["licenses", "check", "--python-project", str(project), *extra])


def test_python_project_scopes_runtime_extras_and_groups(uv_project: tuple[Path, Path]) -> None:
    project, site = uv_project
    _install(site)
    _dist(site, "stray", "1.0", [("License-Expression", "MIT")])
    records = {r.name: r for r in sources.python_records(project)}
    assert {name: r.scope for name, r in records.items()} == {
        "iniconfig": "runtime",
        "pygments": "runtime",
        "pluggy": "build",
        "packaging": "test",
    }
    assert records["iniconfig"].version == "2.3.1"
    assert records["iniconfig"].license == "MIT"
    assert not any(r.problem for r in records.values())


def test_python_project_passes_with_allowed_licenses(
    uv_project: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    project, site = uv_project
    _install(site)
    assert _cli_check(project) == 0
    assert "4 packages" in capsys.readouterr().out


def test_python_project_fails_on_a_runtime_copyleft_license(
    uv_project: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    project, site = uv_project
    _install(site, iniconfig=("2.3.1", "GPL-3.0-only"))
    assert _cli_check(project) == 1
    assert "iniconfig 2.3.1 (python, runtime)" in capsys.readouterr().err


def test_python_project_fails_on_a_locked_package_that_is_not_installed(
    uv_project: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    project, site = uv_project
    _install(site, skip="pluggy")
    assert _cli_check(project) == 1
    assert "pluggy 1.7.0" in (err := capsys.readouterr().err)
    assert "not installed" in err


def test_python_project_fails_on_a_version_other_than_locked(
    uv_project: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    project, site = uv_project
    _install(site, iniconfig=("2.3.0", "MIT"))
    assert _cli_check(project) == 1
    err = capsys.readouterr().err
    assert "iniconfig 2.3.1" in err
    assert "2.3.0 is installed" in err


def test_python_project_accepts_a_verified_entry_for_a_package_not_installed(
    uv_project: tuple[Path, Path], tmp_path: Path
) -> None:
    project, site = uv_project
    _install(site, skip="pygments")
    exceptions = tmp_path / "license-exceptions.toml"
    exceptions.write_text(
        'version = 1\n[[verified]]\npackage = "pygments"\nversion = "2.21.0"\n'
        'license = "BSD-2-Clause"\nsource = "https://example.org/pygments/LICENSE"\n',
        encoding="utf-8",
    )
    assert _cli_check(project, "--exceptions", str(exceptions)) == 0


def test_python_project_fails_when_the_interpreter_is_not_the_project_environment(
    uv_project: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project, site = uv_project
    _install(site)
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "kit-venv"))
    assert _cli_check(project) == 1
    assert "environment" in capsys.readouterr().err


def test_python_project_honours_uv_project_environment(
    uv_project: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    project, site = uv_project
    _install(site)
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", str(tmp_path / "ci-env"))
    assert _cli_check(project) == 1
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "ci-env"))
    assert _cli_check(project) == 0


def test_render_fails_on_an_incomplete_environment(
    uv_project: tuple[Path, Path], tmp_path: Path
) -> None:
    project, site = uv_project
    _install(site, skip="iniconfig")
    target = tmp_path / "THIRD_PARTY_LICENSES.md"
    args = ["licenses", "render", "--python-project", str(project), "--output", str(target)]
    assert main(args) == 1
    assert not target.exists()


# --- bundled assets (fonts and icons shipped under dist/) -----------------------------


def _assets_section(text: str) -> str:
    assert "\n## Bundled assets\n" in text, "no section 'Bundled assets'"
    return text.split("\n## Bundled assets\n", 1)[1].split("\n## ", 1)[0]


def test_shipped_license_list_names_every_bundled_font_and_icon_file() -> None:
    section = _assets_section((REPO_ROOT / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8"))
    for folder in ("fonts", "icons"):
        files = sorted(p.name for p in (REPO_ROOT / "dist" / folder).iterdir())
        assert files, folder
        for name in files:
            assert f"`dist/{folder}/{name}`" in section, f"dist/{folder}/{name} not listed"


def test_assets_section_names_license_and_holder_of_every_registered_file() -> None:
    licenses, media = load_register(REPO_ROOT / "tokens")
    text = render_markdown([], NO_EXCEPTIONS, load_policy(), media=(licenses, media))
    section = _assets_section(text)
    assert text.index("## Runtime: JavaScript") < text.index("## Bundled assets")
    assert text.index("## Bundled assets") < text.index("## Third-party services")
    fonts = [m for m in media if m.kind == "font"]
    icons = [m for m in media if m.kind == "icon"]
    assert fonts and icons
    for font in fonts:
        spdx = licenses[font.license].spdx
        name = f"`dist/fonts/{Path(font.file).name}`"
        row = next(line for line in section.splitlines() if name in line)
        assert f"| {spdx} |" in row and font.holder in row and font.release in row
    for icon in icons:
        spdx = licenses[icon.license].spdx
        row = next(line for line in section.splitlines() if f"| `pk-icon-{icon.symbol}` |" in line)
        assert f"| {spdx} |" in row and icon.holder in row and icon.release in row


def test_render_without_media_has_no_assets_section() -> None:
    text = render_markdown([], NO_EXCEPTIONS, load_policy())
    assert "Bundled assets" not in text


def test_cli_render_with_media_writes_and_checks_the_assets_section(tmp_path: Path) -> None:
    target = tmp_path / "THIRD_PARTY_LICENSES.md"
    args = ["licenses", "render", "--records", str(LICENSES / "clean.json")]
    args += ["--output", str(target)]
    media = ["--media", str(REPO_ROOT / "tokens" / "media.yaml")]
    assert main([*args, *media]) == 0
    section = _assets_section(target.read_text(encoding="utf-8"))
    assert "`dist/fonts/manrope-latin-700-normal.woff2`" in section
    assert main([*args, *media, "--check"]) == 0
    assert main([*args, "--check"]) == 1


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d["media"][0].update(note="x"), "note"),
        (lambda d: d["media"][0].update(license="unknown-license"), "unknown-license"),
        (lambda d: d["media"][0].update(sha256="0" * 64), "sha256"),
        (lambda d: d.update(version=2), "version"),
    ],
)
def test_cli_render_refuses_an_invalid_media_register(
    tmp_path: Path, change: Any, message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    tokens = tmp_path / "tokens"
    shutil.copytree(REPO_ROOT / "tokens", tokens)
    doc = yaml.safe_load((tokens / "media.yaml").read_text(encoding="utf-8"))
    change(doc)
    (tokens / "media.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    target = tmp_path / "out.md"
    args = ["licenses", "render", "--records", str(LICENSES / "clean.json")]
    assert main([*args, "--media", str(tokens / "media.yaml"), "--output", str(target)]) == 2
    assert message in capsys.readouterr().err
    assert not target.exists()
