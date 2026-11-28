"""Debian packages of the kit's images: fixed zstd and zlib, and the package check.

The three images (probe add-on, test issuer, test model) build on ``python:3.12-slim``.
While the pinned base digest still carries a Debian package with a known HIGH or CRITICAL
finding, the final stage upgrades exactly that package to the fixed version from the
Debian archive. ``testing/image_packages.py`` reads the installed versions in a built
image and compares them with the minimum versions; CI runs it after every image build.
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
from collections.abc import Sequence
from types import ModuleType
from typing import Any

import pytest
import yaml

from tests.conftest import REPO_ROOT

SCRIPT = REPO_ROOT / "testing" / "image_packages.py"
DOCKERFILES = {
    "probe-addon/Dockerfile": REPO_ROOT / "probe-addon" / "Dockerfile",
    "testing/issuer/Dockerfile": REPO_ROOT / "testing" / "issuer" / "Dockerfile",
    "testing/pruefmodell/Dockerfile": REPO_ROOT / "testing" / "pruefmodell" / "Dockerfile",
}
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"

# CVE-2026-124851 (libzstd1) and CVE-2026-85091 (zlib1g), Debian 13 (trixie).
FIXED = {
    "libzstd1": "1.5.7+dfsg-1+deb13u1",
    "zlib1g": "1:1.3.dfsg+really1.3.1-1+deb13u1",
}
# The base digest that carried both old packages (Debian 13.7).
OLD_BASE = "sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b"
FROM_LINE = re.compile(r"^FROM python:3\.12-slim@(sha256:[0-9a-f]{64})$", re.M)


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("kit_image_packages", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _text(name: str) -> str:
    return DOCKERFILES[name].read_text(encoding="utf-8")


def _upgrade_run(text: str) -> str:
    """The joined ``RUN`` instruction that upgrades Debian packages (continuations folded)."""
    folded = re.sub(r"\\\n\s*", " ", text)
    runs = [line for line in folded.splitlines() if line.startswith("RUN ") and "apt-get" in line]
    assert len(runs) == 1, runs
    return runs[0]


# --- Dockerfiles ------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(DOCKERFILES))
def test_base_is_pinned_by_tag_and_digest_and_not_the_old_digest(name: str) -> None:
    digests = FROM_LINE.findall(_text(name))
    assert len(digests) == 1, name
    assert digests[0] != OLD_BASE, name


def test_all_images_share_one_base_digest() -> None:
    digests = {name: FROM_LINE.findall(_text(name)) for name in DOCKERFILES}
    assert len({d for found in digests.values() for d in found}) == 1, digests


@pytest.mark.parametrize("name", sorted(DOCKERFILES))
def test_libzstd1_is_upgraded_to_the_exact_fixed_version(name: str) -> None:
    run = _upgrade_run(_text(name))
    assert "apt-get update" in run
    assert "apt-get install --yes --no-install-recommends --only-upgrade" in run
    assert f"libzstd1={FIXED['libzstd1']}" in run
    assert "rm -rf /var/lib/apt/lists/*" in run
    # Only the affected package, from the archive with the signature checks on.
    assert re.findall(r"\b([a-z0-9.+-]+)=\S+", run) == [("libzstd1")]
    assert "--allow-unauthenticated" not in run
    assert "AllowInsecureRepositories" not in run
    assert "--force-yes" not in run


@pytest.mark.parametrize("name", sorted(DOCKERFILES))
def test_upgrade_step_names_the_cve_and_when_it_goes(name: str) -> None:
    text = _text(name)
    assert "CVE-2026-124851" in text
    assert "base digest carries" in text


@pytest.mark.parametrize("name", sorted(DOCKERFILES))
def test_upgrade_runs_as_root_before_the_unprivileged_user(name: str) -> None:
    text = _text(name)
    assert text.index("apt-get") < text.index("\nUSER 65534:65534")
    assert re.findall(r"^USER (.+)$", text, re.M) == ["65534:65534"]


def test_minimum_versions_cover_the_pinned_upgrades() -> None:
    module = load_script()
    assert module.MINIMUM == FIXED
    for name in DOCKERFILES:
        for package, version in re.findall(r"\b(libzstd1|zlib1g)=(\S+)", _text(name)):
            assert module.MINIMUM[package] == version, name


# --- testing/image_packages.py ----------------------------------------------------


class FakeDocker:
    """Records the docker argument list and returns a canned result."""

    def __init__(self, stdout: str = "", returncode: int = 0, stderr: str = "") -> None:
        self.stdout = stdout
        self.returncode = returncode
        self.stderr = stderr
        self.calls: list[list[str]] = []

    def __call__(self, args: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(args))
        assert kwargs.get("check") is False
        assert "shell" not in kwargs
        return subprocess.CompletedProcess(list(args), self.returncode, self.stdout, self.stderr)


def _report(*rows: tuple[str, str, str, str]) -> str:
    return "".join(f"{state} {pkg} {have} {minimum}\n" for state, pkg, have, minimum in rows)


IMAGE = "papaia-kit-test-issuer:ci"


def test_fixed_versions_pass(capsys: pytest.CaptureFixture[str]) -> None:
    module = load_script()
    fake = FakeDocker(
        _report(
            ("ok", "libzstd1", FIXED["libzstd1"], FIXED["libzstd1"]),
            ("ok", "zlib1g", FIXED["zlib1g"], FIXED["zlib1g"]),
        )
    )
    assert module.main(["--image", IMAGE], run=fake) == 0
    out = capsys.readouterr().out
    assert f"[ok] libzstd1 {FIXED['libzstd1']}" in out
    assert f"[ok] zlib1g {FIXED['zlib1g']}" in out


def test_old_version_fails(capsys: pytest.CaptureFixture[str]) -> None:
    module = load_script()
    fake = FakeDocker(
        _report(
            ("old", "libzstd1", "1.5.7+dfsg-1", FIXED["libzstd1"]),
            ("ok", "zlib1g", FIXED["zlib1g"], FIXED["zlib1g"]),
        ),
        returncode=1,
    )
    assert module.main(["--image", IMAGE], run=fake) == 1
    out = capsys.readouterr().out
    assert f"[FAIL] libzstd1 1.5.7+dfsg-1 is older than {FIXED['libzstd1']}" in out


def test_missing_row_fails(capsys: pytest.CaptureFixture[str]) -> None:
    # A package the image does not report is never taken as fixed.
    module = load_script()
    fake = FakeDocker(_report(("ok", "zlib1g", FIXED["zlib1g"], FIXED["zlib1g"])))
    assert module.main(["--image", IMAGE], run=fake) == 1
    assert "[FAIL] libzstd1 not reported" in capsys.readouterr().out


def test_unexpected_output_fails() -> None:
    module = load_script()
    fake = FakeDocker("ok libzstd1\nsomething else entirely\n")
    assert module.main(["--image", IMAGE], run=fake) == 1


def test_docker_error_fails(capsys: pytest.CaptureFixture[str]) -> None:
    module = load_script()
    fake = FakeDocker("", returncode=125, stderr="Unable to find image")
    assert module.main(["--image", IMAGE], run=fake) == 1
    assert "Unable to find image" in capsys.readouterr().err


def test_command_is_isolated_and_passes_packages_as_arguments() -> None:
    module = load_script()
    fake = FakeDocker(
        _report(*(("ok", p, v, v) for p, v in FIXED.items())),
    )
    code = module.main(
        ["--image", IMAGE, "--platform", "linux/arm64", "--name", "itk-kit-067-pkg"], run=fake
    )
    assert code == 0
    (call,) = fake.calls
    assert call[:2] == ["docker", "run"]
    assert "--rm" in call
    assert call[call.index("--network") + 1] == "none"
    assert call[call.index("--platform") + 1] == "linux/arm64"
    assert call[call.index("--name") + 1] == "itk-kit-067-pkg"
    assert call[call.index("--entrypoint") + 1] == "sh"
    tail = call[call.index(IMAGE) + 1 :]
    assert tail[0] == "-c"
    # Package names and versions are positional arguments, never part of the script text.
    assert tail[2:] == ["sh", *[x for p, v in FIXED.items() for x in (p, v)]]
    assert "libzstd1" not in tail[1]


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["--image", ""],
        ["--image", "img; rm -rf /"],
        ["--image", "-v/:/host"],
        ["--image", "x" * 300],
        ["--image", IMAGE, "--platform", "windows/amd64"],
        ["--image", IMAGE, "--platform", "linux/amd64 --privileged"],
        ["--image", IMAGE, "--name", "other-name"],
        ["--image", IMAGE, "--name", "itk-"],
        ["--image", IMAGE, "--unknown", "x"],
    ],
)
def test_invalid_input_is_refused_before_docker_runs(args: list[str]) -> None:
    module = load_script()
    fake = FakeDocker()
    with pytest.raises(SystemExit) as stop:
        module.main(args, run=fake)
    assert stop.value.code == 2
    assert fake.calls == []


@pytest.mark.parametrize(
    "image",
    [
        "papaia-kit-test-model:ci",
        "python:3.12-slim@sha256:" + "a" * 64,
        "registry.example.org:5000/team/probe-mcp:0.1.0",
    ],
)
def test_valid_image_references_are_accepted(image: str) -> None:
    module = load_script()
    fake = FakeDocker(_report(*(("ok", p, v, v) for p, v in FIXED.items())))
    assert module.main(["--image", image], run=fake) == 0
    assert image in fake.calls[0]


# --- CI ---------------------------------------------------------------------------


def _jobs() -> dict[str, Any]:
    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    jobs = data["jobs"]
    assert isinstance(jobs, dict)
    return jobs


def _runs(job: dict[str, Any]) -> str:
    return "\n".join(str(step["run"]) for step in job["steps"] if "run" in step)


@pytest.mark.parametrize(
    ("job", "dockerfile", "tag"),
    [
        ("issuer-image", "testing/issuer/Dockerfile", "papaia-kit-test-issuer:ci"),
        ("test-model-image", "testing/pruefmodell/Dockerfile", "papaia-kit-test-model:ci"),
        ("probe-image", "probe-addon/Dockerfile", "papaia-probe-mcp:ci"),
    ],
)
def test_ci_builds_each_image_and_checks_its_packages(job: str, dockerfile: str, tag: str) -> None:
    jobs = _jobs()
    assert job in jobs, f"ci.yml has no job {job!r}"
    runs = _runs(jobs[job])
    assert f"-t {tag}" in runs
    assert "--pull" in runs
    assert f"python3 -I testing/image_packages.py --image {tag}" in runs
    hadolint = "\n".join(str(step.get("run", "")) for step in jobs[job]["steps"])
    assert f"< {dockerfile}" in hadolint
