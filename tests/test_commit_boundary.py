"""Start boundary of the commit check (`commit-boundary.toml`, `repo commits`)."""

from __future__ import annotations

from pathlib import Path

import pytest

from papaia_kit.cli import main
from papaia_kit.repo import CommitBoundaryError, load_commit_boundary
from tests.conftest import GitRun

SIGNED = "\n\nSigned-off-by: Jane Doe <jane.doe@fidonis.de>"
OUTSIDE = "Max Muster <max@example.org>"
REASON = "Commit rules apply from this commit on; earlier commits predate them."


def _commit(run: GitRun, root: Path, name: str, message: str, author: str | None = None) -> str:
    (root / name).write_text(f"{name}\n", encoding="utf-8")
    run("add", name)
    if author is None:
        run("commit", "-q", "-m", message)
    else:
        run("commit", "-q", "-m", message, author=author)
    return run("rev-parse", "HEAD").strip()


def _boundary(root: Path, body: str, name: str = "commit-boundary.toml") -> Path:
    path = root / name
    path.write_text(body, encoding="utf-8")
    return path


def _config(sha: str, reason: str = REASON) -> str:
    return f'version = 1\ncommit = "{sha}"\nreason = "{reason}"\n'


def _commits(root: Path, *extra: str) -> int:
    return main(["repo", "commits", "--root", str(root), *extra])


@pytest.fixture
def history(git_repo: tuple[Path, GitRun]) -> tuple[Path, GitRun, list[str]]:
    """Two commits outside the rules (no sign-off, foreign address), then one signed."""
    root, run = git_repo
    shas = [
        _commit(run, root, "a.txt", "chore: start", OUTSIDE),
        _commit(run, root, "b.txt", "chore: more", OUTSIDE),
        _commit(run, root, "c.txt", "feat: add c" + SIGNED),
    ]
    return root, run, shas


def test_no_config_keeps_the_check_unchanged(
    history: tuple[Path, GitRun, list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    root, _, shas = history
    assert _commits(root, "HEAD") == 1
    out, err = capsys.readouterr()
    assert shas[0][:12] in err
    assert shas[1][:12] in err
    assert "boundary" not in out + err


def test_boundary_excludes_itself_and_its_ancestors(
    history: tuple[Path, GitRun, list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    root, _, shas = history
    _boundary(root, _config(shas[1]))
    assert _commits(root, "HEAD") == 0
    out = capsys.readouterr().out
    lines = [line for line in out.splitlines() if "boundary" in line]
    assert len(lines) == 1
    assert shas[1] in lines[0]
    assert REASON in lines[0]


def test_boundary_applies_to_a_range(
    history: tuple[Path, GitRun, list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    root, _, shas = history
    _boundary(root, _config(shas[1]))
    assert _commits(root, f"{shas[0]}..HEAD") == 0
    assert REASON in capsys.readouterr().out


def test_later_commits_are_still_checked(
    history: tuple[Path, GitRun, list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    root, run, shas = history
    _boundary(root, _config(shas[1]))
    late = _commit(run, root, "d.txt", "chore: unsigned after the boundary")
    assert _commits(root, "HEAD") == 1
    err = capsys.readouterr().err
    assert late[:12] in err
    assert "sign-off" in err
    assert shas[0][:12] not in err
    assert shas[1][:12] not in err


def test_boundary_before_a_violation_still_reports_it(
    history: tuple[Path, GitRun, list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    root, _, shas = history
    _boundary(root, _config(shas[0]))
    assert _commits(root, "HEAD") == 1
    err = capsys.readouterr().err
    assert shas[1][:12] in err
    assert shas[0][:12] not in err


def test_boundary_that_is_no_ancestor_of_the_checked_head_fails(
    history: tuple[Path, GitRun, list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    root, run, shas = history
    run("checkout", "-q", "-b", "side", shas[0])
    side = _commit(run, root, "s.txt", "chore: side" + SIGNED)
    run("checkout", "-q", "main")
    _boundary(root, _config(side))
    assert _commits(root, "HEAD") == 1
    err = capsys.readouterr().err
    assert "not an ancestor" in err
    assert side in err


def test_boundary_must_be_an_ancestor_of_the_range_end(
    history: tuple[Path, GitRun, list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    root, _, shas = history
    _boundary(root, _config(shas[2]))
    assert _commits(root, f"{shas[0]}..{shas[1]}") == 1
    assert "not an ancestor" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ('version = 1\ncommit = "{sha}"\n', "reason"),
        ('version = 1\ncommit = "{sha}"\nreason = ""\n', "reason"),
        ('version = 1\ncommit = "{sha}"\nreason = "  "\n', "reason"),
        ('version = 1\nreason = "x"\n', "commit"),
        ('version = 1\ncommit = "{short}"\nreason = "x"\n', "full"),
        ('version = 1\ncommit = "{upper}"\nreason = "x"\n', "full"),
        ('version = 1\ncommit = "HEAD"\nreason = "x"\n', "full"),
        ('version = 1\ncommit = "*"\nreason = "x"\n', "full"),
        ('version = 1\ncommit = "{sha}"\nreason = "x"\nauthor = "a"\n', "unknown"),
        ('version = 1\ncommit = "{sha}"\nreason = "x"\nsince = 2026-01-01\n', "unknown"),
        ('version = 2\ncommit = "{sha}"\nreason = "x"\n', "version"),
        ('commit = "{sha}"\nreason = "x"\n', "version"),
        ('version = 1\ncommit = ["{sha}"]\nreason = "x"\n', "full"),
        ('version = 1\ncommit = "{sha}"\nreason = "two\\nlines"\n', "reason"),
        ("version = 1\ncommit = ", "boundary"),
    ],
)
def test_malformed_config_is_a_usage_error(
    history: tuple[Path, GitRun, list[str]],
    capsys: pytest.CaptureFixture[str],
    body: str,
    expected: str,
) -> None:
    root, _, shas = history
    sha = shas[1]
    _boundary(root, body.format(sha=sha, short=sha[:12], upper=sha.upper()))
    assert _commits(root, "HEAD") == 2
    err = capsys.readouterr().err
    assert "commit-boundary.toml" in err
    assert expected in err


def test_reason_with_a_denied_term_is_refused(
    history: tuple[Path, GitRun, list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    root, _, shas = history
    _boundary(root, _config(shas[1], "written by an ag" + "ent"))
    assert _commits(root, "HEAD") == 2
    assert "reason" in capsys.readouterr().err


def test_unknown_commit_is_a_usage_error(
    history: tuple[Path, GitRun, list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    root, _, _ = history
    _boundary(root, _config("0" * 40))
    assert _commits(root, "HEAD") == 2
    assert "no commit" in capsys.readouterr().err


def test_explicit_boundary_file(
    history: tuple[Path, GitRun, list[str]], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, _, shas = history
    path = _boundary(tmp_path, _config(shas[1]), "elsewhere.toml")
    assert _commits(root, "--boundary", str(path), "HEAD") == 0
    assert REASON in capsys.readouterr().out


def test_missing_explicit_boundary_file_is_a_usage_error(
    history: tuple[Path, GitRun, list[str]], tmp_path: Path
) -> None:
    root, _, _ = history
    assert _commits(root, "--boundary", str(tmp_path / "missing.toml"), "HEAD") == 2


def test_loader_returns_commit_and_reason(history: tuple[Path, GitRun, list[str]]) -> None:
    root, _, shas = history
    boundary = load_commit_boundary(_boundary(root, _config(shas[1])))
    assert (boundary.commit, boundary.reason) == (shas[1], REASON)
    with pytest.raises(CommitBoundaryError):
        load_commit_boundary(_boundary(root, 'version = 1\ncommit = "x"\n'))
