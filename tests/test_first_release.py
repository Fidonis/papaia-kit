"""Kit 0.1.0, the first public release, and the releases after it.

Before 0.1.0 the kit had only internal milestones that were never tagged or
published. Every release carries one version in every version source, one
dated changelog section per release, a compatibility matrix with exactly the
releases, and no file of the repository names an internal milestone number,
so nothing can be mistaken for an installable earlier release.
"""

from __future__ import annotations

import json
import re
import subprocess
import tomllib
from pathlib import Path

import pytest
import yaml

import papaia_kit
from tests.conftest import REPO_ROOT
from tests.test_release import _make_refimg, _run, _snapshot

FIRST = "0.1.0"
# The current release and every release in ascending order. 0.1.1 and 0.1.2 were
# cut locally, never tagged or published, and folded into 0.1.0 by owner decision
# of 25.11.2026: until the first release the kit keeps one version. This is a
# one-time step back of the version; the matrix, the release scripts and the
# cache key of the editable package accept it (no tag exists to compare with).
RELEASE = "0.7.0"
RELEASES = (FIRST, "0.1.1", "0.2.0", "0.3.0", "0.3.1", "0.4.0", "0.4.1", "0.5.0", "0.6.0", RELEASE)

# The internal milestone numbers that were never released, and the series that
# consisted only of them. A later release that takes one of these numbers
# removes it here in the same change. 0.1.1 and 0.1.2: folded into 0.1.0 (above);
# 0.1.1 is taken again by the release after 0.1.0, and 0.2.0 by the release for
# the workplace, so the 0.2 series has a release and is no longer only internal.
INTERNAL = frozenset({"0.1.2", "0.1.3", "0.1.4", "0.1.5", "0.1.6", "0.2.1", "0.2.2", "0.2.3"})
INTERNAL_SERIES: frozenset[str] = frozenset()
VERSION = re.compile(r"(?<![\d.])(\d+)\.(\d+)\.(x|\d+)(?!\.?\d)")
# This file names the internal numbers on purpose. Versions of third-party
# dependencies live only in the lock files and the generated license files.
SKIPPED = frozenset(
    {
        "tests/test_first_release.py",
        "uv.lock",
        "js/package-lock.json",
        "licenses-report.json",
        "THIRD_PARTY_LICENSES.md",
    }
)
# Numbers that are not kit versions: (path, exact line).
NOT_KIT = frozenset(
    {
        # The version of the paperless server in the example catalog.
        ("contract/examples/platform-services.example.json", '      "version": "0.2.0",'),
    }
)


def _internal(text: str) -> list[str]:
    """Internal milestone numbers and series (``0.2.x``) in ``text``."""
    hits = []
    for match in VERSION.finditer(text):
        major, minor, patch = match.groups()
        if patch == "x":
            internal = f"{major}.{minor}" in INTERNAL_SERIES
        else:
            internal = match.group(0) in INTERNAL
        if internal:
            hits.append(match.group(0))
    return hits


def _tracked() -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "ls-files", "-z"], check=True, capture_output=True
    ).stdout
    return [raw.decode() for raw in out.split(b"\0") if raw]


def _text(rel: str) -> str | None:
    data = (REPO_ROOT / rel).read_bytes()
    if b"\0" in data[:8192]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


# --- one version in every version source ---------------------------------------------


def test_the_package_version_is_the_current_release() -> None:
    assert papaia_kit.__version__ == RELEASE


def test_pyproject_reads_the_version_from_the_package() -> None:
    project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["dynamic"] == ["version"]
    assert "version" not in project["project"]
    assert project["tool"]["hatch"]["version"]["path"] == "py/papaia_kit/__init__.py"


def test_every_version_source_names_the_release() -> None:
    package = json.loads((REPO_ROOT / "js" / "package.json").read_text(encoding="utf-8"))
    lock = json.loads((REPO_ROOT / "js" / "package-lock.json").read_text(encoding="utf-8"))
    index = (REPO_ROOT / "js" / "src" / "index.ts").read_text(encoding="utf-8")
    (ts_version,) = re.findall(r'^export const KIT_VERSION = "([^"]+)";$', index, re.M)
    sources = {
        "py/papaia_kit/__init__.py": papaia_kit.__version__,
        "js/package.json": package["version"],
        "js/package-lock.json": lock["version"],
        "js/package-lock.json packages['']": lock["packages"][""]["version"],
        "js/src/index.ts": ts_version,
    }
    assert sources == dict.fromkeys(sources, RELEASE)


def test_the_compatibility_matrix_holds_only_the_releases() -> None:
    matrix = yaml.safe_load((REPO_ROOT / "contract" / "versions.yaml").read_text("utf-8"))
    assert [str(r["version"]) for r in matrix["releases"]] == list(RELEASES)
    assert matrix["releases"][0] == {"version": FIRST, "visual": False}


def test_images_examples_and_pages_name_the_release() -> None:
    found: dict[str, set[str]] = {
        "probe label": set(
            re.findall(
                r'de\.fidonis\.platform-kit="([^"]+)"',
                (REPO_ROOT / "probe-addon" / "Dockerfile").read_text("utf-8"),
            )
        ),
        "issuer image": set(
            re.findall(
                r"papaia-kit-test-issuer:(\S+)",
                (REPO_ROOT / "testing" / "issuer" / "README.md").read_text("utf-8"),
            )
        ),
        "test model image": set(
            re.findall(
                r"papaia-kit-test-model:(\S+)",
                (REPO_ROOT / "testing" / "pruefmodell" / "README.md").read_text("utf-8"),
            )
        ),
        "kit.lock example": set(
            re.findall(
                r"\d+\.\d+\.\d+", (REPO_ROOT / "release" / "kit.lock.example").read_text("utf-8")
            )
        ),
    }
    pages = sorted((REPO_ROOT / "contract" / "examples" / "pages").glob("*.html"))
    assert pages
    for page in pages:
        html = page.read_text(encoding="utf-8")
        found[page.name] = set(re.findall(r'name="papaia-kit" content="([^"]+)"', html)) | set(
            re.findall(r"/_kit/(\d+\.\d+\.\d+)/", html)
        )
    assert found == dict.fromkeys(found, {RELEASE})


def test_readme_install_and_pinning_examples_name_the_release() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    pins = re.findall(r"papaia-kit==(\S+?)[\"'\s]", readme)
    paths = re.findall(r"vendor/papaia-kit/(\d+\.\d+\.\d+)/", readme)
    tags = re.findall(r"TAG=v(\d+\.\d+\.\d+)", readme)
    assert pins
    assert paths
    assert tags
    assert set(pins) | set(paths) | set(tags) == {RELEASE}


# --- the changelog -------------------------------------------------------------------


def _changelog() -> str:
    return (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")


def test_changelog_has_one_section_per_release() -> None:
    entries = re.findall(r"^## \[([^\]]+)\]", _changelog(), re.M)
    dated = re.findall(r"^## \[(\d+\.\d+\.\d+)\] - \d{4}-\d{2}-\d{2}$", _changelog(), re.M)
    assert dated == list(reversed(RELEASES))
    assert [e for e in entries if e != "Unreleased"] == list(reversed(RELEASES))


def test_release_section_names_the_license_and_no_upgrade_path() -> None:
    section = _changelog().split(f"## [{FIRST}] - ", 1)[1]
    assert re.search(r"\bMIT\b", section)
    assert not re.search(r"(?i)\bupgrad", _changelog())
    assert not re.search(r"(?i)\bmigrat", section)


# --- no internal milestone number anywhere in the tree -------------------------------


@pytest.mark.parametrize(
    ("text", "hit"),
    [
        ("kit 0.1.4 and 0.2.2", True),
        ("the 0.2.x series", False),
        ("papaia-kit==0.2.3", True),
        ("/_kit/0.1.3/css", True),
        ("variables-0.1.5.json", True),
        ("make release TAG=v0.2.3.", True),
        ("kit 0.1.0", False),
        ("kit 0.1.1", False),
        ("kit 0.2.0", False),
        ("/_kit/0.1.2/css", True),
        ("papaia-kit==0.1.2", True),
        ("the 0.1.x series", False),
        ("kit 0.3.0", False),
        ("exposes.v1 1.2.0", False),
        ("playwright 1.65.1", False),
        ("node 22.20.5", False),
        ("10.2.3.4", False),
        ("0.2.3.4", False),
    ],
)
def test_internal_version_pattern(text: str, hit: bool) -> None:
    assert bool(_internal(text)) is hit


def test_internal_numbers_are_not_in_the_matrix() -> None:
    matrix = yaml.safe_load((REPO_ROOT / "contract" / "versions.yaml").read_text("utf-8"))
    assert not {str(release["version"]) for release in matrix["releases"]} & INTERNAL


def test_no_tracked_file_names_an_internal_version() -> None:
    found: list[str] = []
    for rel in _tracked():
        found.extend(f"{rel}: file name {hit}" for hit in _internal(rel))
        if rel in SKIPPED or not (REPO_ROOT / rel).is_file():
            continue
        text = _text(rel)
        if text is None:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if (rel, line) in NOT_KIT:
                continue
            found.extend(f"{rel}:{number}: {hit}" for hit in _internal(line))
    assert found == []


# --- release dry run of the first release --------------------------------------------


def test_release_dry_run_lists_the_full_artefact_set_of_the_release(tmp_path: Path) -> None:
    repo = _snapshot(tmp_path / "repo", tag=f"v{RELEASE}")
    refimg = _make_refimg(tmp_path / "images")
    target = tmp_path / "registry"
    result = _run(
        "build", "--repo", str(repo), "--tag", f"v{RELEASE}", "--registry", str(target),
        "--refimg", str(refimg), "--dry-run",
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    assert not target.exists()
    listed = sorted(re.findall(r"^[0-9a-f]{64}  (\S+)$", result.stdout, re.M))
    assert listed == sorted(
        [
            f"papaia_kit-{RELEASE}-py3-none-any.whl",
            f"papaia_kit-{RELEASE}.tar.gz",
            f"papaia-kit-{RELEASE}.tgz",
            f"papaia-kit-refimg-{RELEASE}.tar.gz",
        ]
    )
    assert f'version = "{RELEASE}"' in result.stdout
