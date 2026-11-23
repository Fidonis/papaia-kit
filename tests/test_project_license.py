"""The kit's own license: MIT in the license text, the package metadata and the policy.

Versions released before 0.2.4 keep the license they were published under; the
bundled fonts and icons keep their own licenses.
"""

from __future__ import annotations

import json
import re
import subprocess
import tomllib
from pathlib import Path

import pytest

from papaia_kit.licenses import PolicyError, load_policy
from tests.conftest import REPO_ROOT

PROJECT_LICENSE = "MIT"
COPYRIGHT = "Copyright (c) 2026 Fidonis GmbH and contributors"
# Built from parts so that this file does not carry the header it looks for.
APACHE_SPDX_HEADER = "SPDX-License-" + "Identifier: Apache-2.0"
APACHE_AS_PROJECT = re.compile(r"Apache(-2\.0| License|\s+2\.0)", re.I)

POLICY_HEAD = "version = 1\n"
POLICY_CLASSES = """
[classes]
permissive = ["MIT"]
strong = ["GPL-3.0-only"]
"""


def _tracked() -> list[str]:
    out = subprocess.run(
        [
            "git",
            "-C",
            str(REPO_ROOT),
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
        ],
        check=True,
        capture_output=True,
    ).stdout
    return [p.decode() for p in out.split(b"\0") if p]


def _pyproject() -> dict[str, object]:
    return tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))


# --- license text -------------------------------------------------------------------


def test_license_file_is_the_mit_text() -> None:
    text = (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
    assert text.startswith("MIT License\n")
    assert COPYRIGHT in text
    assert "Permission is hereby granted, free of charge" in text
    assert not APACHE_AS_PROJECT.search(text)


def test_there_is_no_project_notice() -> None:
    # MIT has no NOTICE; third-party notices live in THIRD_PARTY_LICENSES.md.
    assert not (REPO_ROOT / "NOTICE").exists()
    assert "NOTICE" not in _tracked()


# --- package metadata ---------------------------------------------------------------


def test_python_package_declares_mit() -> None:
    project = _pyproject()["project"]
    assert isinstance(project, dict)
    assert project["license"] == PROJECT_LICENSE
    assert project["license-files"] == ["LICENSE", "THIRD_PARTY_LICENSES.md"]
    classifiers = project.get("classifiers", [])
    assert not [c for c in classifiers if "Apache" in c]


def test_sdist_includes_the_license_files() -> None:
    build = _pyproject()["tool"]["hatch"]["build"]["targets"]["sdist"]  # type: ignore[index]
    assert {"LICENSE", "THIRD_PARTY_LICENSES.md"} <= set(build["include"])
    assert "NOTICE" not in build["include"]


def test_npm_package_and_lock_declare_mit() -> None:
    package = json.loads((REPO_ROOT / "js" / "package.json").read_text(encoding="utf-8"))
    assert package["license"] == PROJECT_LICENSE
    lock = json.loads((REPO_ROOT / "js" / "package-lock.json").read_text(encoding="utf-8"))
    assert lock["packages"][""]["license"] == PROJECT_LICENSE


def test_image_license_labels_name_mit() -> None:
    dockerfiles = [p for p in _tracked() if Path(p).name == "Dockerfile"]
    assert dockerfiles
    for rel in dockerfiles:
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        for value in re.findall(r'org\.opencontainers\.image\.licenses="([^"]*)"', text):
            assert value == PROJECT_LICENSE, rel
    probe = (REPO_ROOT / "probe-addon" / "Dockerfile").read_text(encoding="utf-8")
    assert f'org.opencontainers.image.licenses="{PROJECT_LICENSE}"' in probe


# --- license policy -----------------------------------------------------------------


def test_policy_names_mit_as_the_project_license() -> None:
    policy = load_policy(REPO_ROOT / "policy" / "license-policy.toml")
    assert policy.project_license == PROJECT_LICENSE
    assert policy.class_of(PROJECT_LICENSE) == "permissive"
    assert load_policy().project_license == PROJECT_LICENSE


def test_policy_without_project_table_still_loads(tmp_path: Path) -> None:
    path = tmp_path / "policy.toml"
    path.write_text(POLICY_HEAD + POLICY_CLASSES, encoding="utf-8")
    assert load_policy(path).project_license is None


@pytest.mark.parametrize(
    ("table", "message"),
    [
        ('[project]\nlicense = "GPL-3.0-only"\n', "must be a permissive license"),
        ('[project]\nlicense = "Foo-1.0"\n', "must be a permissive license"),
        ('[project]\nlicense = "MIT OR GPL-3.0-only"\n', "must be a permissive license"),
        ("[project]\nlicense = 3\n", "must be a non-empty string"),
        ('[project]\nlicense = ""\n', "must be a non-empty string"),
        ('[project]\nlicense = "MIT"\nholder = "x"\n', "unknown key(s) holder"),
        ('project = "MIT"\n', "[project] must be a table"),
    ],
)
def test_policy_rejects_a_bad_project_license(tmp_path: Path, table: str, message: str) -> None:
    path = tmp_path / "policy.toml"
    path.write_text(POLICY_HEAD + table + POLICY_CLASSES, encoding="utf-8")
    with pytest.raises(PolicyError) as caught:
        load_policy(path)
    assert message in str(caught.value)


def test_bundled_assets_keep_their_own_licenses() -> None:
    fonts = REPO_ROOT / "dist" / "fonts"
    for name in (
        "LICENSE-OFL-1.1-IBM-Plex-Mono.txt",
        "LICENSE-OFL-1.1-IBM-Plex-Sans.txt",
        "LICENSE-OFL-1.1-Manrope.txt",
    ):
        assert "SIL OPEN FONT LICENSE" in (fonts / name).read_text(encoding="utf-8").upper(), name
    icons = (REPO_ROOT / "dist" / "icons" / "NOTICE.txt").read_text(encoding="utf-8")
    assert "ISC" in icons
    assert (REPO_ROOT / "dist" / "icons" / "LICENSE-ISC-Lucide.txt").is_file()


# --- word check ---------------------------------------------------------------------


def test_readme_license_section_names_mit_only() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    section = readme.split("\n## License\n", 1)[1].split("\n## ", 1)[0]
    assert section.lstrip().startswith("MIT, see [LICENSE](LICENSE).")
    assert not APACHE_AS_PROJECT.search(section)
    badge = readme.split("\n## ", 1)[0]
    assert "license-MIT" in badge


def test_contributing_and_changelog_state_the_license() -> None:
    contributing = (REPO_ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    # Apache-2.0 may appear there as a compatible license of third-party code only.
    assert "This project is published under the [MIT license](LICENSE)." in contributing
    assert "licensed under the same\nMIT license" in contributing
    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    unreleased = changelog.split("## [Unreleased]", 1)[1].split("\n## [", 1)[0]
    assert "MIT" in unreleased
    assert "keep the license they were published under" in " ".join(unreleased.split())


def test_no_project_file_carries_an_apache_spdx_header() -> None:
    found = []
    for rel in _tracked():
        path = REPO_ROOT / rel
        if not path.is_file() or path.is_symlink():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if APACHE_SPDX_HEADER in text:
            found.append(rel)
    assert found == []


@pytest.mark.parametrize("rel", ["pyproject.toml", "js/package.json", "SECURITY.md"])
def test_metadata_and_docs_do_not_name_apache_as_project_license(rel: str) -> None:
    text = (REPO_ROOT / rel).read_text(encoding="utf-8")
    assert not APACHE_AS_PROJECT.search(text), rel
