"""Repository discipline checks: wording in files and commit metadata."""

from __future__ import annotations

from pathlib import Path

import pytest

from papaia_kit.cli import main
from papaia_kit.repo import find_denied_words
from tests.conftest import REPO_ROOT, GitRun

# Assembled at run time so that this file does not trip the check itself.
DENIED_SAMPLES = (
    "Generated with Clau" + "de",
    "an ag" + "ent wrote this",
    "Co" + "pilot suggestion",
    "uses the A" + "I helper",
    "see papaia-" + "tools for setup",
    "key = sk" + "-ant-" + "api03-xxxx",
    "token:SK" + "-ANT-",
    "id_" + "sk" + "-ant-" + "abc",
    "Bearer_" + "sk" + "-ant-" + "x",
    "xSK" + "-ANT-" + "abc",
    "Written in Cur" + "sor",
    "the cur" + "sor editor",
    "ag" + "ents run the job",
)


@pytest.mark.parametrize("text", DENIED_SAMPLES)
def test_denied_words_are_found(text: str) -> None:
    assert find_denied_words(text)


@pytest.mark.parametrize(
    "text",
    ["papAIa platform", "AIRFLOW_HOME", "management", "reagent", "maintain the tools"],
)
def test_allowed_words_pass_plain(text: str) -> None:
    assert not find_denied_words(text)


# Context-dependent uses of denied words that name no tool (see repo.ALLOWED_CONTEXTS).
CONTEXT_SAMPLES = (
    "button { cur" + "sor: pointer; }",
    ".x{cur" + "sor:not-allowed}",
    'style="cur' + 'sor: var(--pointer)"',
    '<label class="flex cur' + 'sor-pointer items-start">',
    "headers = {'User-Ag" + "ent': 'papaia/1.0'}",
    "user-ag" + "ent: curl/8",
    "SSH_AUTH_SOCK of the ssh-ag" + "ent",
    "cur = conn.cur" + "sor()",
    "el.style.cur" + "sor = 'grab'",
    'params = {"cur' + 'sor": page}',
    'page = params.get("cur' + 'sor")',
)


@pytest.mark.parametrize("text", CONTEXT_SAMPLES)
def test_allowed_contexts_pass(text: str) -> None:
    assert not find_denied_words(text)


@pytest.mark.parametrize(
    "text",
    [
        "Cur" + "sor: the editor",
        "see cur" + "sor.sh",
        "button { cur" + "sor: pointer; } /* by an ag" + "ent */",
        "User-Ag" + "ent set by the ag" + "ent",
        '{"Cur' + 'sor": 1}',
        '{"cur' + 'sor": 1} written in Cur' + "sor",
    ],
)
def test_allowed_contexts_do_not_hide_other_hits(text: str) -> None:
    assert find_denied_words(text)


def _commit(run: GitRun, root: Path, name: str, message: str, author: str | None = None) -> None:
    (root / name).write_text(f"{name}\n", encoding="utf-8")
    run("add", name)
    if author is None:
        run("commit", "-q", "-m", message)
    else:
        run("commit", "-q", "-m", message, author=author)


def test_words_check_scans_tracked_and_new_files(
    git_repo: tuple[Path, GitRun], capsys: pytest.CaptureFixture[str]
) -> None:
    root, run = git_repo
    _commit(run, root, "README.md", "docs: add readme")
    assert main(["repo", "words", "--root", str(root)]) == 0
    (root / "notes.md").write_text("Draft by " + "Clau" + "de\n", encoding="utf-8")
    assert main(["repo", "words", "--root", str(root)]) == 1
    assert "notes.md:1" in capsys.readouterr().err
    (root / ".gitignore").write_text("notes.md\n", encoding="utf-8")
    assert main(["repo", "words", "--root", str(root)]) == 0


def test_words_check_passes_on_this_repository() -> None:
    assert main(["repo", "words", "--root", str(REPO_ROOT)]) == 0


SIGNED = "\n\nSigned-off-by: Jane Doe <jane.doe@fidonis.de>"


def test_commits_check_accepts_signed_company_commits(git_repo: tuple[Path, GitRun]) -> None:
    root, run = git_repo
    _commit(run, root, "a.txt", "chore: add a" + SIGNED)
    _commit(run, root, "b.txt", "feat: add b" + SIGNED)
    assert main(["repo", "commits", "--root", str(root), "HEAD"]) == 0


@pytest.mark.parametrize(
    ("message", "author", "expected"),
    [
        ("chore: no sign-off", None, "sign-off"),
        ("chore: x" + SIGNED + "\nCo-" + "Authored-By: Bot <bot@example.org>", None, "trailer"),
        ("chore: x" + SIGNED, "Jane Doe <jane@example.org>", "email"),
        ("chore: written by an ag" + "ent" + SIGNED, None, "denied"),
    ],
)
def test_commits_check_rejects_violations(
    git_repo: tuple[Path, GitRun],
    capsys: pytest.CaptureFixture[str],
    message: str,
    author: str | None,
    expected: str,
) -> None:
    root, run = git_repo
    _commit(run, root, "a.txt", "chore: base" + SIGNED)
    _commit(run, root, "b.txt", message, author)
    assert main(["repo", "commits", "--root", str(root), "HEAD~1..HEAD"]) == 1
    assert expected in capsys.readouterr().err


def test_commits_check_rejects_option_like_ranges(git_repo: tuple[Path, GitRun]) -> None:
    root, _ = git_repo
    assert main(["repo", "commits", "--root", str(root), "--", "--output=/tmp/x"]) == 2
