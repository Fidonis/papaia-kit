"""Release of the kit: version, changelog, dependency range and the release build.

The release build exports a tag, builds the wheel, the source tarball and the
npm package with SOURCE_DATE_EPOCH set to the tag's commit time, packs the
reference images made for that tag and writes them, their sha256 and a
``kit.lock`` into a local registry directory. Consumers vendor the kit by
version and hash, so the same version must always yield the same bytes and a
version already in the registry is never replaced by other content.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tomllib
import zipfile
import zlib
from email.parser import HeaderParser
from pathlib import Path
from typing import Any

import pytest
import yaml
from packaging.requirements import Requirement

import papaia_kit
from tests.conftest import REPO_ROOT

SCRIPT = REPO_ROOT / "release" / "kit_release.py"
VERSION = papaia_kit.__version__
TAG = f"v{VERSION}"
WHEEL = f"papaia_kit-{VERSION}-py3-none-any.whl"
SDIST = f"papaia_kit-{VERSION}.tar.gz"
NPM = f"papaia-kit-{VERSION}.tgz"
REFIMG = f"papaia-kit-refimg-{VERSION}.tar.gz"
ARTEFACTS = sorted([WHEEL, SDIST, NPM, REFIMG])
PLATFORMS = ("linux-amd64", "linux-arm64")
PLAYWRIGHT = json.loads(
    (REPO_ROOT / "contract" / "specimen-expected.light.json").read_text(encoding="utf-8")
)["tools"]["playwright"]
GIT_ENV = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Jane Doe",
    "GIT_AUTHOR_EMAIL": "jane.doe@fidonis.de",
    "GIT_COMMITTER_NAME": "Jane Doe",
    "GIT_COMMITTER_EMAIL": "jane.doe@fidonis.de",
    "GIT_AUTHOR_DATE": "2026-11-21T09:00:00Z",
    "GIT_COMMITTER_DATE": "2026-11-21T09:00:00Z",
}


def _git(repo: Path, *args: str) -> str:
    env = {**os.environ, **GIT_ENV}
    return subprocess.run(
        ["git", "-C", str(repo), *args], env=env, check=True, capture_output=True, text=True
    ).stdout.strip()


def _snapshot(target: Path, *, edit: dict[str, str] | None = None, tag: str = TAG) -> Path:
    """A repository holding the current tree of the kit as one commit, tagged."""
    listed = subprocess.run(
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
    ).stdout.split(b"\0")
    for raw in listed:
        if not raw:
            continue
        rel = raw.decode()
        source = REPO_ROOT / rel
        if not source.is_file() or source.is_symlink():
            continue
        dest = target / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, dest)
    for rel, text in (edit or {}).items():
        (target / rel).write_text(text, encoding="utf-8")
    _git(target, "init", "-q", "-b", "main")
    _git(target, "add", "-A")
    _git(target, "commit", "-q", "-m", "chore(release): snapshot")
    _git(target, "tag", tag)
    return target


def _expected_refimg() -> list[str]:
    """Every reference image path of the release, from the layout of the TypeScript package."""
    script = """
import { REFIMG_MODULES, REFIMG_SHOTS, PAGE_SHOTS, PAGE_SHOT_VIEWPORTS, refimgPath, pageShotPath }
  from "./js/src/conform/refimg.ts";
const [playwright, ...platforms] = process.argv.slice(1);
const out = [];
for (const platform of platforms) {
  for (const theme of ["light", "dark"]) {
    for (const module of REFIMG_MODULES) for (const shot of REFIMG_SHOTS)
      out.push(refimgPath({ playwright, platform, module, shot: shot.name, theme }));
    for (const page of PAGE_SHOTS) for (const viewport of Object.keys(PAGE_SHOT_VIEWPORTS))
      out.push(pageShotPath({ playwright, platform, page, viewport, theme }));
  }
}
console.log(JSON.stringify(out));
"""
    node = shutil.which("node")
    assert node is not None, "node is required for the release build (make bootstrap)"
    completed = subprocess.run(  # noqa: S603 - fixed script, no shell
        [node, "--input-type=module", "-e", script, PLAYWRIGHT, *PLATFORMS],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    paths: list[str] = json.loads(completed.stdout)
    return sorted(paths)


def _png(text: str) -> bytes:
    """A valid 1 x 1 PNG that carries ``text`` so that every image differs."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(kind + data).to_bytes(4, "big")
        return len(data).to_bytes(4, "big") + kind + data + crc

    header = (1).to_bytes(4, "big") * 2 + bytes([8, 2, 0, 0, 0])
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"tEXt", b"Comment\0" + text.encode())
        + chunk(b"IDAT", zlib.compress(b"\0\xff\xff\xff"))
        + chunk(b"IEND", b"")
    )


def _make_refimg(target: Path) -> Path:
    """A complete reference image set as ``make refimg`` leaves it, in ``target``/refimg."""
    for rel in _expected_refimg():
        path = target / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_png(rel))
    return target / "refimg"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPT), *args], capture_output=True, text=True, check=False
    )


def _refused(result: subprocess.CompletedProcess[str], code: int) -> None:
    """The tool itself refused (not the interpreter failing to start it)."""
    assert result.returncode == code, result.stderr
    assert result.stderr.startswith("kit-release: "), result.stderr


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sums(directory: Path) -> dict[str, str]:
    lines = (directory / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    return {name: digest for digest, name in (line.split("  ", 1) for line in lines)}


@pytest.fixture(scope="module")
def tagged(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _snapshot(tmp_path_factory.mktemp("kit-a"))


@pytest.fixture(scope="module")
def refimg(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _make_refimg(tmp_path_factory.mktemp("refimg-run"))


@pytest.fixture(scope="module")
def registry(tmp_path_factory: pytest.TempPathFactory, tagged: Path, refimg: Path) -> Path:
    root = tmp_path_factory.mktemp("registry") / "kit-registry"
    result = _run(
        "build", "--repo", str(tagged), "--tag", TAG, "--registry", str(root),
        "--refimg", str(refimg),
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    return root


# --- version, changelog, dependency range -----------------------------------------


def test_changelog_names_the_current_version_first() -> None:
    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    entries = re.findall(r"^## \[(\d+\.\d+\.\d+)\] - (\d{4}-\d{2}-\d{2})$", changelog, re.M)
    assert entries, "CHANGELOG.md has dated release entries"
    assert entries[0][0] == VERSION
    assert "0.1.0" in [version for version, _ in entries]


def test_version_is_the_patch_release_after_the_design_layer() -> None:
    # 0.1.2 shipped the me contract v2; 0.1.3 is the test issuer release
    # (KIT-046); 0.1.4 the four-eyes setting; 0.1.5 the page list, the
    # addresses and the consequence sentences; 0.1.6 preference-aware
    # rendering and the edge pages. The design layer adds variables, patterns
    # and macros and changes how plain elements render: minor version 0.2.0.
    # 0.2.1 fixes layout defects of 0.2.0 patterns and adds two design checks;
    # 0.2.2 puts the visible brand text into the brand link's accessible name;
    # 0.2.3 lets catalog create operations leave out resource.id_field.
    assert VERSION == "0.2.3"


# --- the 0.2.0 changelog entry ----------------------------------------------------

_BLOCK = re.compile(r"^\s*(:root[^{]*?)\s*\{\s*$")
_DECL = re.compile(r"^\s*(--pk-[a-z0-9-]+):\s*(.+?);\s*$")


def _custom_properties(css: str) -> dict[str, dict[str, str]]:
    """``--pk-*`` declarations of dist/css/tokens.css per ``:root`` block."""
    blocks: dict[str, dict[str, str]] = {}
    current: str | None = None
    for line in css.splitlines():
        if found := _BLOCK.match(line):
            current = found.group(1)
            blocks.setdefault(current, {})
        elif line.strip() == "}":
            current = None
        elif (found := _DECL.match(line)) and current is not None:
            blocks[current][found.group(1)] = found.group(2)
    return blocks


def _entry(version: str) -> str:
    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    parts = re.split(r"^## \[(\d+\.\d+\.\d+)\] - \d{4}-\d{2}-\d{2}$", changelog, flags=re.M)
    return dict(zip(parts[1::2], parts[2::2], strict=True))[version]


def _bullets(entry: str) -> list[str]:
    return [" ".join(b.split()) for b in re.split(r"^- ", entry, flags=re.M)[1:]]


FROZEN = json.loads(
    (REPO_ROOT / "tests" / "fixtures" / "release" / "tokens-0.1.6.json").read_text("utf-8")
)
CURRENT = _custom_properties(
    (REPO_ROOT / "dist" / "css" / "tokens.css").read_text(encoding="utf-8")
)


def test_no_existing_variable_changes_its_value() -> None:
    assert FROZEN["release"] == "0.1.6"
    assert set(FROZEN["blocks"]) == set(CURRENT)
    for block, values in FROZEN["blocks"].items():
        for name, value in values.items():
            assert CURRENT[block].get(name) == value, f"{block} {name}"


def test_changelog_names_every_new_variable() -> None:
    entry = _entry("0.2.0")
    new = {n for block, vs in CURRENT.items() for n in vs if n not in FROZEN["blocks"][block]}
    assert new, "the design layer adds variables"
    assert sorted(n for n in new if f"`{n}`" not in entry) == []


def test_changelog_names_every_macro_and_component() -> None:
    entry = _entry("0.2.0")
    template = REPO_ROOT / "py" / "papaia_kit" / "ui" / "templates" / "pk" / "components.html"
    macros = re.findall(r"\{%-? *macro ([a-z][a-z_]*)", template.read_text(encoding="utf-8"))
    assert len(macros) > 30
    assert sorted(m for m in macros if f"`{m}`" not in entry) == []
    patterns = yaml.safe_load(
        (REPO_ROOT / "contract" / "patterns" / "patterns.yaml").read_text(encoding="utf-8")
    )
    components = [c["id"] for c in patterns["components"]]
    examples = re.findall(r"`contract/patterns/examples/\{([a-z,]+)\}", entry)
    named = {name for group in examples for name in group.split(",")}
    assert sorted(set(components) - named) == []


def test_changelog_marks_the_base_layer_and_the_button_states_visual() -> None:
    bullets = _bullets(_entry("0.2.0"))
    (base,) = [b for b in bullets if "Base layer `pk.base`" in b]
    assert re.search(r"\bvisual\b", base)
    (buttons,) = [b for b in bullets if "buttons have hover, pressed and disabled states" in b]
    assert buttons.startswith("visual:")


def test_changelog_states_the_compatibility_rule() -> None:
    entry = _entry("0.2.0")
    assert "pk-check bom" in entry
    assert "0.1.x" in entry


def test_issuer_image_tag_follows_the_version() -> None:
    readme = (REPO_ROOT / "testing" / "issuer" / "README.md").read_text(encoding="utf-8")
    tags = re.findall(r"papaia-kit-test-issuer:(\S+)", readme)
    assert tags
    assert set(tags) == {VERSION}


def test_release_examples_follow_the_version() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    examples = re.findall(r"make release(?:-verify|-dry-run)? TAG=(v\d+\.\d+\.\d+)", readme)
    assert set(examples) == {TAG}
    assert set(re.findall(r"papaia_kit-(\d+\.\d+\.\d+)-py3", readme)) == {VERSION}
    assert set(re.findall(r"papaia-kit(?:-refimg)?-(\d+\.\d+\.\d+)\.t", readme)) == {VERSION}
    lock = (REPO_ROOT / "release" / "kit.lock.example").read_text(encoding="utf-8")
    assert set(re.findall(r"(\d+\.\d+\.\d+)", lock)) == {VERSION}


def test_readme_has_an_install_section_for_public_users() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    sections = re.split(r"^## ", readme, flags=re.M)
    (install,) = [s for s in sections if s.startswith("Install\n")]
    for name in (WHEEL, NPM, REFIMG, "SHA256SUMS", "kit.lock"):
        assert name in install, name
    assert "sha256sum -c" in install or "shasum -a 256 -c" in install
    assert "[tool.uv.sources]" in install


# --- version labels of images and examples ----------------------------------------


def test_probe_image_label_is_the_kit_version() -> None:
    dockerfile = (REPO_ROOT / "probe-addon" / "Dockerfile").read_text(encoding="utf-8")
    assert re.findall(r'^LABEL de\.fidonis\.platform-kit="([^"]*)"$', dockerfile, re.M) == [VERSION]


def test_every_image_with_the_kit_label_names_the_kit_version() -> None:
    listed = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "ls-files", "*Dockerfile"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    labels = {
        rel: re.findall(r"de\.fidonis\.platform-kit=\"?([^\"\s]*)", (REPO_ROOT / rel).read_text())
        for rel in listed
    }
    assert labels["probe-addon/Dockerfile"]
    assert {rel: [v for v in found if v != VERSION] for rel, found in labels.items()} == {
        rel: [] for rel in labels
    }


def test_test_model_image_tag_follows_the_version() -> None:
    readme = (REPO_ROOT / "testing" / "pruefmodell" / "README.md").read_text(encoding="utf-8")
    tags = re.findall(r"papaia-kit-test-model:(\S+)", readme)
    assert tags
    assert set(tags) == {VERSION}


def test_cryptography_range_is_not_capped_below_the_consumers_release() -> None:
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    requirements = [Requirement(item) for item in pyproject["project"]["dependencies"]]
    (crypto,) = [r for r in requirements if r.name == "cryptography"]
    assert not [s for s in crypto.specifier if s.operator in ("<", "<=", "==", "~=")]
    assert crypto.specifier.contains("50.0.2")
    assert not crypto.specifier.contains("46.0.6")


def test_build_backend_is_pinned_with_hashes() -> None:
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    (backend,) = pyproject["build-system"]["requires"]
    text = (REPO_ROOT / "release" / "build-constraints.txt").read_text(encoding="utf-8")
    pins = dict(re.findall(r"^([a-z0-9-]+)==(\S+) \\$", text, re.M))
    assert backend == f"hatchling=={pins['hatchling']}"
    assert set(pins) >= {"hatchling", "packaging", "pathspec", "pluggy", "trove-classifiers"}
    for name in pins:
        hashed = rf"^{name}==\S+ \\\n(\s+--hash=sha256:[0-9a-f]{{64}}.*\n)+"
        assert re.search(hashed, text, re.M), f"{name} carries sha256 hashes"
    requirement_lines = [line for line in text.splitlines() if re.match(r"^[a-z0-9]", line)]
    assert len(requirement_lines) == len(pins)


def test_kit_lock_example_has_the_released_shape() -> None:
    example = tomllib.loads((REPO_ROOT / "release" / "kit.lock.example").read_text("utf-8"))
    assert set(example) == {"version", "commit", "source_date_epoch", "files"}
    assert example["version"] == VERSION
    assert sorted(f["name"] for f in example["files"]) == ARTEFACTS
    for entry in example["files"]:
        assert set(entry) == {"name", "path", "sha256"}
        assert entry["path"] == f"vendor/papaia-kit/{VERSION}/{entry['name']}"


def test_typescript_lock_carries_the_version() -> None:
    lock = json.loads((REPO_ROOT / "js" / "package-lock.json").read_text(encoding="utf-8"))
    assert lock["version"] == VERSION
    assert lock["packages"][""]["version"] == VERSION


# --- release build ----------------------------------------------------------------


def test_build_writes_the_full_artefact_set(tagged: Path, registry: Path) -> None:
    folder = registry / "papaia-kit" / VERSION
    assert sorted(p.name for p in folder.iterdir()) == sorted(
        ["SHA256SUMS", "kit.lock", *ARTEFACTS]
    )
    sums = _sums(folder)
    assert sums == {name: _sha256(folder / name) for name in ARTEFACTS}
    lock = tomllib.loads((folder / "kit.lock").read_text(encoding="utf-8"))
    assert lock["version"] == VERSION
    assert lock["commit"] == _git(tagged, "rev-parse", f"{TAG}^{{commit}}")
    assert lock["source_date_epoch"] == int(_git(tagged, "show", "-s", "--format=%ct", TAG))
    assert {f["name"]: f["sha256"] for f in lock["files"]} == sums
    for entry in lock["files"]:
        assert entry["path"] == f"vendor/papaia-kit/{VERSION}/{entry['name']}"


def _members(path: Path) -> list[tarfile.TarInfo]:
    with tarfile.open(path, "r:gz") as tar:
        return tar.getmembers()


def test_npm_package_is_the_js_folder_with_license(tagged: Path, registry: Path) -> None:
    tgz = registry / "papaia-kit" / VERSION / NPM
    members = _members(tgz)
    names = [m.name for m in members]
    assert names == sorted(names)
    tracked = _git(tagged, "ls-files", "js/src", "js/bin").split()
    expected = {f"package/{rel[3:]}" for rel in tracked}
    expected |= {"package/package.json", "package/LICENSE", "package/THIRD_PARTY_LICENSES.md"}
    assert set(names) == expected
    epoch = int(_git(tagged, "show", "-s", "--format=%ct", TAG))
    for member in members:
        assert member.isfile()
        assert (member.mtime, member.uid, member.gid, member.mode) == (epoch, 0, 0, 0o644)
        assert (member.uname, member.gname) == ("", "")
    with tarfile.open(tgz, "r:gz") as tar:
        package = tar.extractfile("package/package.json")
        license_file = tar.extractfile("package/LICENSE")
        assert package is not None and license_file is not None
        assert json.loads(package.read())["version"] == VERSION
        assert license_file.read() == (tagged / "LICENSE").read_bytes()


def test_refimg_archive_holds_exactly_the_reference_images(
    tagged: Path, registry: Path, refimg: Path
) -> None:
    archive = registry / "papaia-kit" / VERSION / REFIMG
    members = _members(archive)
    expected = _expected_refimg()
    assert len(expected) == len(PLATFORMS) * 2 * (6 * 5 + 6 * 2)
    assert [m.name for m in members] == expected
    epoch = int(_git(tagged, "show", "-s", "--format=%ct", TAG))
    with tarfile.open(archive, "r:gz") as tar:
        for member in members:
            assert (member.mtime, member.uid, member.gid, member.mode) == (epoch, 0, 0, 0o644)
            handle = tar.extractfile(member)
            assert handle is not None
            assert handle.read() == (refimg.parent / member.name).read_bytes()


def test_dry_run_builds_the_full_set_and_writes_nothing(
    tagged: Path, registry: Path, refimg: Path, tmp_path: Path
) -> None:
    target = tmp_path / "r"
    result = _run(
        "build", "--repo", str(tagged), "--tag", TAG, "--registry", str(target),
        "--refimg", str(refimg), "--dry-run",
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    assert not target.exists()
    assert "dry run" in result.stdout
    listed = dict(
        (name, digest)
        for digest, name in re.findall(r"^([0-9a-f]{64})  (\S+)$", result.stdout, re.M)
    )
    assert listed == _sums(registry / "papaia-kit" / VERSION)


# --- license in the release artefacts ------------------------------------------------

LICENSE_FILES = ("LICENSE", "THIRD_PARTY_LICENSES.md")


def _license_headers(raw: str) -> tuple[str | None, list[str], list[str]]:
    headers = HeaderParser().parsestr(raw, headersonly=True)
    classifiers = [c for c in headers.get_all("Classifier", []) if c.startswith("License ::")]
    return headers.get("License-Expression"), headers.get_all("License-File", []), classifiers


def test_wheel_declares_mit_and_carries_the_license_files(registry: Path) -> None:
    with zipfile.ZipFile(registry / "papaia-kit" / VERSION / WHEEL) as wheel:
        names = set(wheel.namelist())
        info = f"papaia_kit-{VERSION}.dist-info"
        expression, files, classifiers = _license_headers(
            wheel.read(f"{info}/METADATA").decode("utf-8")
        )
        for name in LICENSE_FILES:
            assert f"{info}/licenses/{name}" in names, name
        license_text = wheel.read(f"{info}/licenses/LICENSE").decode("utf-8")
    assert expression == "MIT"
    assert sorted(files) == sorted(LICENSE_FILES)
    assert not [c for c in classifiers if "Apache" in c]
    assert license_text.startswith("MIT License\n")
    assert not [n for n in names if n.endswith("/NOTICE")]


def test_sdist_declares_mit_and_carries_the_license_files(registry: Path) -> None:
    root = f"papaia_kit-{VERSION}"
    with tarfile.open(registry / "papaia-kit" / VERSION / SDIST) as sdist:
        names = set(sdist.getnames())
        member = sdist.extractfile(f"{root}/PKG-INFO")
        assert member is not None
        expression, files, _ = _license_headers(member.read().decode("utf-8"))
    assert expression == "MIT"
    assert sorted(files) == sorted(LICENSE_FILES)
    for name in LICENSE_FILES:
        assert f"{root}/{name}" in names, name
    assert f"{root}/NOTICE" not in names


def test_npm_tarball_declares_mit_and_carries_the_license_files(registry: Path) -> None:
    with tarfile.open(registry / "papaia-kit" / VERSION / NPM, "r:gz") as tarball:
        names = set(tarball.getnames())
        for name in LICENSE_FILES:
            member = tarball.extractfile(f"package/{name}")
            assert member is not None, name
            assert member.read() == (REPO_ROOT / name).read_bytes(), name
        manifest = tarball.extractfile("package/package.json")
        assert manifest is not None
        assert json.loads(manifest.read())["license"] == "MIT"
    assert "package/NOTICE" not in names


def test_every_artefact_builds_reproducibly_from_the_tag(
    tmp_path: Path, tagged: Path, registry: Path, refimg: Path
) -> None:
    # A second clone has other file times and another path; the bytes must not change.
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(tagged), str(clone)], check=True)
    images = tmp_path / "images" / "refimg"
    shutil.copytree(refimg, images, copy_function=shutil.copyfile)
    other = tmp_path / "other-registry"
    result = _run(
        "build", "--repo", str(clone), "--tag", TAG, "--registry", str(other),
        "--refimg", str(images),
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    folder = other / "papaia-kit" / VERSION
    assert _sums(folder) == _sums(registry / "papaia-kit" / VERSION)
    for name in ARTEFACTS:
        assert (folder / name).read_bytes() == (
            registry / "papaia-kit" / VERSION / name
        ).read_bytes()
    # The checksum in the registry equals a local build from the tag.
    verified = _run("verify", "--repo", str(clone), "--tag", TAG, "--registry", str(registry))
    assert verified.returncode == 0, verified.stderr
    assert "matches" in verified.stdout


def test_build_again_with_identical_content_changes_nothing(
    tagged: Path, registry: Path, refimg: Path
) -> None:
    folder = registry / "papaia-kit" / VERSION
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    result = _run(
        "build", "--repo", str(tagged), "--tag", TAG, "--registry", str(registry),
        "--refimg", str(refimg),
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    assert "already in the registry" in result.stdout
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before


def test_same_version_with_other_content_is_refused(
    tmp_path: Path, tmp_path_factory: pytest.TempPathFactory, registry: Path, refimg: Path
) -> None:
    changed = _snapshot(
        tmp_path_factory.mktemp("kit-b"),
        edit={"LICENSE": (REPO_ROOT / "LICENSE").read_text(encoding="utf-8") + "\nchanged\n"},
    )
    target = tmp_path / "registry"
    shutil.copytree(registry, target)
    folder = target / "papaia-kit" / VERSION
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    result = _run(
        "build", "--repo", str(changed), "--tag", TAG, "--registry", str(target),
        "--refimg", str(refimg),
    )  # fmt: skip
    _refused(result, 1)
    assert "other content" in result.stderr
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before
    verified = _run("verify", "--repo", str(changed), "--tag", TAG, "--registry", str(target))
    _refused(verified, 1)
    assert "differs" in verified.stderr


def test_verify_detects_a_replaced_wheel(tmp_path: Path, tagged: Path, registry: Path) -> None:
    target = tmp_path / "registry"
    shutil.copytree(registry, target)
    wheel = target / "papaia-kit" / VERSION / WHEEL
    wheel.write_bytes(wheel.read_bytes() + b"\0")
    result = _run("verify", "--repo", str(tagged), "--tag", TAG, "--registry", str(target))
    _refused(result, 1)
    assert "SHA256SUMS" in result.stderr


def test_verify_detects_a_refimg_archive_with_another_layout(
    tmp_path: Path, tagged: Path, registry: Path
) -> None:
    target = tmp_path / "registry"
    shutil.copytree(registry, target)
    folder = target / "papaia-kit" / VERSION
    with tarfile.open(folder / REFIMG, "r:gz") as tar:
        kept = [(m, tar.extractfile(m)) for m in tar.getmembers()[1:]]
        with tarfile.open(folder / f"{REFIMG}.new", "w:gz") as out:
            for member, handle in kept:
                out.addfile(member, handle)
    (folder / f"{REFIMG}.new").replace(folder / REFIMG)
    sums = _sums(folder) | {REFIMG: _sha256(folder / REFIMG)}
    (folder / "SHA256SUMS").write_text(
        "".join(f"{sums[n]}  {n}\n" for n in sorted(sums)), encoding="utf-8"
    )
    result = _run("verify", "--repo", str(tagged), "--tag", TAG, "--registry", str(target))
    _refused(result, 1)
    assert REFIMG in result.stderr


def test_verify_detects_replaced_wheel_and_sums(
    tmp_path: Path, tagged: Path, registry: Path
) -> None:
    target = tmp_path / "registry"
    shutil.copytree(registry, target)
    folder = target / "papaia-kit" / VERSION
    wheel = folder / WHEEL
    wheel.write_bytes(wheel.read_bytes() + b"\0")
    sums = _sums(folder) | {WHEEL: _sha256(wheel)}
    (folder / "SHA256SUMS").write_text(
        "".join(f"{sums[n]}  {n}\n" for n in sorted(sums)), encoding="utf-8"
    )
    result = _run("verify", "--repo", str(tagged), "--tag", TAG, "--registry", str(target))
    _refused(result, 1)
    assert "differs" in result.stderr


def test_version_of_the_tag_must_match_the_package(
    tmp_path_factory: pytest.TempPathFactory, tmp_path: Path, refimg: Path
) -> None:
    repo = _snapshot(tmp_path_factory.mktemp("kit-c"), tag="v9.9.9")
    result = _run(
        "build", "--repo", str(repo), "--tag", "v9.9.9", "--registry", str(tmp_path / "r"),
        "--refimg", str(refimg),
    )  # fmt: skip
    _refused(result, 1)
    assert "9.9.9" in result.stderr
    assert not (tmp_path / "r").exists()


def test_changelog_entry_is_required(
    tmp_path_factory: pytest.TempPathFactory, tmp_path: Path, refimg: Path
) -> None:
    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    repo = _snapshot(
        tmp_path_factory.mktemp("kit-d"),
        edit={"CHANGELOG.md": changelog.replace(f"## [{VERSION}]", "## [0.0.9]")},
    )
    result = _run(
        "build", "--repo", str(repo), "--tag", TAG, "--registry", str(tmp_path / "r"),
        "--refimg", str(refimg),
    )  # fmt: skip
    _refused(result, 1)
    assert "CHANGELOG.md" in result.stderr
    assert not (tmp_path / "r").exists()


@pytest.mark.parametrize(
    ("tag", "registry_rel"),
    [
        ("0.1.1", "abs"),
        ("v0.1", "abs"),
        ("v0.1.1;true", "abs"),
        ("v01.1.1", "abs"),
        ("-v0.1.1", "abs"),
        ("v9.9.9", "abs"),  # well formed, but no such tag
        (TAG, "relative"),
        (TAG, "inside"),
        (TAG, "dotdot"),
    ],
)
def test_invalid_input_is_rejected_before_any_write(
    tagged: Path, tmp_path: Path, refimg: Path, tag: str, registry_rel: str
) -> None:
    registry_arg = {
        "abs": str(tmp_path / "r"),
        "relative": "r",
        "inside": str(tagged / "dist-registry"),
        "dotdot": str(tmp_path / "x" / ".." / "r"),
    }[registry_rel]
    result = _run(
        "build", "--repo", str(tagged), "--tag", tag, "--registry", registry_arg,
        "--refimg", str(refimg),
    )  # fmt: skip
    _refused(result, 2)
    assert not (tmp_path / "r").exists()
    assert not (tagged / "dist-registry").exists()


def _break_missing(root: Path) -> None:
    next(iter(sorted(root.rglob("*.png")))).unlink()


def _break_extra(root: Path) -> None:
    (root / PLAYWRIGHT / "linux-amd64" / "me" / "extra-light.png").write_bytes(_png("extra"))


def _break_not_png(root: Path) -> None:
    next(iter(sorted(root.rglob("*.png")))).write_bytes(b"GIF89a")


def _break_symlink(root: Path) -> None:
    first = next(iter(sorted(root.rglob("*.png"))))
    first.unlink()
    first.symlink_to(root.parent / "elsewhere.png")
    (root.parent / "elsewhere.png").write_bytes(_png("elsewhere"))


def _break_platform(root: Path) -> None:
    shutil.rmtree(root / PLAYWRIGHT / "linux-arm64")


def _break_playwright(root: Path) -> None:
    (root / PLAYWRIGHT).rename(root / "1.0.0")


@pytest.mark.parametrize(
    "breaker",
    [
        _break_missing,
        _break_extra,
        _break_not_png,
        _break_symlink,
        _break_platform,
        _break_playwright,
    ],
)
def test_incomplete_or_foreign_reference_images_are_rejected(
    tagged: Path, tmp_path: Path, breaker: Any
) -> None:
    images = _make_refimg(tmp_path / "run")
    breaker(images)
    result = _run(
        "build", "--repo", str(tagged), "--tag", TAG, "--registry", str(tmp_path / "r"),
        "--refimg", str(images),
    )  # fmt: skip
    _refused(result, 2)
    assert "refimg" in result.stderr
    assert not (tmp_path / "r").exists()


@pytest.mark.parametrize("variant", ["missing", "relative", "file", "symlink"])
def test_refimg_argument_is_checked(
    tagged: Path, tmp_path: Path, refimg: Path, variant: str
) -> None:
    link = tmp_path / "link"
    link.symlink_to(refimg)
    plain = tmp_path / "file"
    plain.write_text("x", encoding="utf-8")
    args = {
        "missing": [],
        "relative": ["--refimg", "refimg"],
        "file": ["--refimg", str(plain)],
        "symlink": ["--refimg", str(link)],
    }[variant]
    result = _run(
        "build", "--repo", str(tagged), "--tag", TAG, "--registry", str(tmp_path / "r"), *args
    )
    _refused(result, 2)
    assert not (tmp_path / "r").exists()


def test_symlinked_registry_folder_is_refused(tagged: Path, tmp_path: Path, refimg: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    root = tmp_path / "r"
    root.mkdir()
    (root / "papaia-kit").symlink_to(elsewhere)
    result = _run(
        "build", "--repo", str(tagged), "--tag", TAG, "--registry", str(root),
        "--refimg", str(refimg),
    )  # fmt: skip
    _refused(result, 2)
    assert list(elsewhere.iterdir()) == []


def test_unknown_option_is_rejected(tagged: Path, tmp_path: Path, refimg: Path) -> None:
    result = _run(
        "build", "--repo", str(tagged), "--tag", TAG, "--registry", str(tmp_path / "r"),
        "--refimg", str(refimg), "--force",
    )  # fmt: skip
    _refused(result, 2)


# --- the consequence list grows only with a kit minor version ---------------------

REGISTER_REL = "contract/messages/consequences.register.json"


def _release_module() -> Any:
    spec = importlib.util.spec_from_file_location("kit_release_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _register_with(**minors: list[str]) -> str:
    current = json.loads((REPO_ROOT / REGISTER_REL).read_text(encoding="utf-8"))
    current["minors"].update({k.replace("_", "."): v for k, v in minors.items()})
    return json.dumps(current, indent=2, ensure_ascii=False) + "\n"


def _next_tag(repo: Path, tag: str, register: str) -> None:
    (repo / REGISTER_REL).write_text(register, encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "feat(messages): change the consequence list")
    _git(repo, "tag", tag)


BASE = {"0.1": ["kept", "not_saved"]}


@pytest.mark.parametrize(
    ("previous", "current", "old", "new"),
    [
        (BASE, BASE, "0.1.2", "0.1.3"),
        (BASE, {**BASE, "0.2": ["nothing_shown"]}, "0.1.3", "0.2.0"),
        (BASE, {"1.0": ["kept"]}, "0.9.0", "1.0.0"),  # a major version may change the list
    ],
)
def test_consequence_growth_allowed(
    previous: dict[str, list[str]], current: dict[str, list[str]], old: str, new: str
) -> None:
    _release_module().check_consequence_growth(previous, current, old, new)


@pytest.mark.parametrize(
    ("current", "old", "new", "match"),
    [
        ({"0.1": ["kept", "not_saved", "nothing_shown"]}, "0.1.2", "0.1.3", "kit 0.1 changed"),
        ({**BASE, "0.1x": ["nothing_shown"]}, "0.1.2", "0.1.3", "need a kit minor version"),
        ({**BASE, "0.2": ["nothing_shown"]}, "0.1.2", "0.1.3", "need a kit minor version"),
        ({**BASE, "0.3": ["nothing_shown"]}, "0.1.2", "0.2.0", "only under 0.2"),
        ({"0.1": ["kept"]}, "0.1.2", "0.2.0", "kit 0.1 changed"),
        ({"0.1": ["not_saved", "kept"]}, "0.1.2", "0.1.3", "kit 0.1 changed"),
    ],
)
def test_consequence_growth_refused(
    current: dict[str, list[str]], old: str, new: str, match: str
) -> None:
    module = _release_module()
    with pytest.raises(module.RefusedError, match=match):
        module.check_consequence_growth(BASE, current, old, new)


def test_patch_tag_that_adds_a_consequence_is_refused(
    tmp_path_factory: pytest.TempPathFactory, tmp_path: Path, refimg: Path
) -> None:
    repo = _snapshot(tmp_path_factory.mktemp("kit-e"))
    current = json.loads((REPO_ROOT / REGISTER_REL).read_text(encoding="utf-8"))["minors"]
    later = "v" + ".".join([*VERSION.split(".")[:2], str(int(VERSION.split(".")[2]) + 1)])
    minor = ".".join(VERSION.split(".")[:2])
    grown = [*current.get(minor, []), "x_y"]
    _next_tag(repo, later, _register_with(**{minor.replace(".", "_"): grown}))
    result = _run(
        "build", "--repo", str(repo), "--tag", later, "--registry", str(tmp_path / "r"),
        "--refimg", str(refimg),
    )  # fmt: skip
    _refused(result, 1)
    assert "consequence" in result.stderr
    assert not (tmp_path / "r").exists()


def test_minor_tag_may_add_a_consequence_under_its_minor(
    tmp_path_factory: pytest.TempPathFactory, tmp_path: Path, refimg: Path
) -> None:
    repo = _snapshot(tmp_path_factory.mktemp("kit-f"))
    major, minor = VERSION.split(".")[:2]
    next_minor = f"{major}.{int(minor) + 1}"
    _next_tag(repo, f"v{next_minor}.0", _register_with(**{next_minor.replace(".", "_"): ["x_y"]}))
    result = _run(
        "build", "--repo", str(repo), "--tag", f"v{next_minor}.0",
        "--registry", str(tmp_path / "r"), "--refimg", str(refimg),
    )  # fmt: skip
    # Past the consequence check; refused later because the package keeps its version.
    _refused(result, 1)
    assert "consequence" not in result.stderr
    assert "differs from the package version" in result.stderr
