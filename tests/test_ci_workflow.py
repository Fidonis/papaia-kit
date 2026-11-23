"""The CI workflow runs what the Makefile promises: the full `make lint` and the browser suite.

The Makefile header says that a green `make lint test` locally means a green pipeline. These
tests hold the workflow to that claim, so that a target added to `lint` or a change to the browser
recipe cannot silently drop out of CI.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest
import yaml

from tests.conftest import REPO_ROOT

WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
MAKEFILE = REPO_ROOT / "Makefile"
SPECIMEN = REPO_ROOT / "contract" / "specimen.yaml"
PACKAGE_JSON = REPO_ROOT / "js" / "package.json"

PLAYWRIGHT_IMAGE = re.compile(
    r"^mcr\.microsoft\.com/playwright:v(?P<version>\d+\.\d+\.\d+)-noble@sha256:[0-9a-f]{64}$"
)
PINNED_ACTION = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")


def _workflow() -> dict[str, Any]:
    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _job(name: str) -> dict[str, Any]:
    jobs = _workflow()["jobs"]
    assert name in jobs, f"ci.yml has no job {name!r}"
    job = jobs[name]
    assert isinstance(job, dict)
    return job


def _run_steps(job: dict[str, Any]) -> list[str]:
    """Every command line of the job's `run` steps."""
    return [
        line.strip()
        for step in job["steps"]
        if "run" in step
        for line in str(step["run"]).splitlines()
        if line.strip()
    ]


def _recipe(target: str) -> list[str]:
    """The command lines of a Makefile target, without the leading tab."""
    lines = MAKEFILE.read_text(encoding="utf-8").splitlines()
    head = re.compile(rf"^{re.escape(target)}:(?!=)")
    for index, line in enumerate(lines):
        if head.match(line):
            recipe: list[str] = []
            for body in lines[index + 1 :]:
                if not body.startswith("\t"):
                    break
                recipe.append(body[1:].strip())
            assert recipe, f"Makefile target {target!r} has no recipe"
            return recipe
    raise AssertionError(f"Makefile has no target {target!r}")


def test_lint_job_runs_the_full_make_lint() -> None:
    assert "make lint" in _run_steps(_job("lint"))


def test_lint_job_does_not_run_a_subset_of_lint() -> None:
    # A partial list of lint targets is how CI fell behind the Makefile before.
    for command in _run_steps(_job("lint")):
        assert not re.match(r"^make\s+(lint-|check-)", command), command


def test_browser_job_runs_in_the_pinned_playwright_container() -> None:
    container = _job("test-browser")["container"]
    image = container["image"] if isinstance(container, dict) else container
    match = PLAYWRIGHT_IMAGE.match(str(image))
    assert match, f"image {image!r} is not the Playwright image pinned by digest"
    specimen = yaml.safe_load(SPECIMEN.read_text(encoding="utf-8"))
    assert match["version"] == specimen["tools"]["playwright"]


def test_playwright_pin_agrees_with_the_npm_package() -> None:
    package = json.loads(PACKAGE_JSON.read_text(encoding="utf-8"))
    specimen = yaml.safe_load(SPECIMEN.read_text(encoding="utf-8"))
    assert package["devDependencies"]["playwright-core"] == specimen["tools"]["playwright"]


def test_browser_job_runs_the_make_test_browser_recipe() -> None:
    # The Playwright image has no make, so the job runs the recipe lines themselves.
    runs = _run_steps(_job("test-browser"))
    for line in _recipe("test-browser"):
        assert line in runs, f"test-browser job does not run {line!r}"


def test_browser_job_installs_like_make_bootstrap() -> None:
    runs = _run_steps(_job("test-browser"))
    for line in _recipe("bootstrap"):
        assert line in runs, f"test-browser job does not run {line!r}"


@pytest.mark.parametrize("job", ["lint", "test-browser"])
def test_jobs_do_not_keep_checkout_credentials(job: str) -> None:
    checkout = [
        step
        for step in _job(job)["steps"]
        if str(step.get("uses", "")).startswith("actions/checkout@")
    ]
    assert checkout, f"{job} does not check out the repository"
    assert checkout[0].get("with", {}).get("persist-credentials") is False


def test_every_action_is_pinned_by_commit() -> None:
    for name, job in _workflow()["jobs"].items():
        for step in job.get("steps", []):
            uses = step.get("uses")
            if uses is not None:
                assert PINNED_ACTION.match(str(uses)), (
                    f"{name}: {uses} is not pinned by a full commit sha"
                )


def test_recipe_reader_finds_known_targets() -> None:
    assert _recipe("test-browser") == ["cd js && npm run --silent test:browser"]
    with pytest.raises(AssertionError):
        _recipe("no-such-target")
