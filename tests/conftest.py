from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"

GitRun = Callable[..., str]


@pytest.fixture
def git_repo(tmp_path: Path) -> tuple[Path, GitRun]:
    """An empty git repository with a fixed identity, isolated from user config."""
    root = tmp_path / "repo"
    root.mkdir()
    env = {
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "HOME": str(tmp_path),
        "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
    }

    def run(*args: str, author: str = "Jane Doe <jane.doe@fidonis.de>") -> str:
        name, email = author[: author.index(" <")], author[author.index("<") + 1 : -1]
        full_env = {
            **env,
            "GIT_AUTHOR_NAME": name,
            "GIT_AUTHOR_EMAIL": email,
            "GIT_COMMITTER_NAME": name,
            "GIT_COMMITTER_EMAIL": email,
        }
        return subprocess.run(
            ["git", *args], cwd=root, env=full_env, check=True, capture_output=True, text=True
        ).stdout

    run("init", "-q", "-b", "main")
    return root, run
