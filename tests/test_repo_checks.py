"""Repository discipline checks: wording in files and commit metadata."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from papaia_kit.cli import main
from papaia_kit.repo import find_denied_words, load_words_baseline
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
    # English name of the manager's map of knowledge sources (glossary entry 17)
    "Open the A" + "I Map",
    "A" + "I Maps of two installations",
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
        "A" + "I Map built by an A" + "I",
        "A" + "I Mapper",
        "A" + "I-Map",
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


# Frozen per-repository baseline of the word check (`repo words --baseline`).
TERM = "Clau" + "de"
OTHER_TERM = "Co" + "pilot"
REASON = "product term of the chat feature"


def _words(root: Path, *extra: str) -> int:
    return main(["repo", "words", "--root", str(root), *extra])


def _write_baseline(root: Path, baseline: Path, reason: str = REASON) -> int:
    return _words(root, "--baseline", str(baseline), "--write-baseline", "--reason", reason)


@pytest.fixture
def baselined(
    git_repo: tuple[Path, GitRun], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> tuple[Path, Path]:
    """A repository with two product-term lines and a baseline written for them."""
    root, run = git_repo
    (root / "chat.md").write_text(
        f"# Chat\n\nAsk {TERM} about the file.\nplain line\nThe {TERM} model answers.\n",
        encoding="utf-8",
    )
    _commit(run, root, "README.md", "docs: add readme")
    run("add", "chat.md")
    baseline = tmp_path / "words-baseline.toml"
    assert _write_baseline(root, baseline) == 0
    capsys.readouterr()
    return root, baseline


def test_baseline_hit_passes(
    baselined: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    root, baseline = baselined
    assert _words(root) == 1
    assert _words(root, "--baseline", str(baseline)) == 0
    assert "2 baselined" in capsys.readouterr().out


def test_new_hit_in_the_same_file_fails(
    baselined: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    root, baseline = baselined
    chat = root / "chat.md"
    chat.write_text(chat.read_text(encoding="utf-8") + f"Use {OTHER_TERM} here.\n", "utf-8")
    assert _words(root, "--baseline", str(baseline)) == 1
    err = capsys.readouterr().err
    assert "chat.md:6" in err
    assert "chat.md:3" not in err
    assert "stale" not in err


def test_the_same_term_on_a_new_line_fails(
    baselined: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    root, baseline = baselined
    chat = root / "chat.md"
    chat.write_text(chat.read_text(encoding="utf-8") + f"Then {TERM} replies.\n", "utf-8")
    assert _words(root, "--baseline", str(baseline)) == 1
    assert "chat.md:6" in capsys.readouterr().err


def test_moved_line_with_the_same_text_passes_by_fingerprint(baselined: tuple[Path, Path]) -> None:
    root, baseline = baselined
    chat = root / "chat.md"
    lines = chat.read_text(encoding="utf-8").splitlines()
    # Both term lines move; one is also indented (surrounding white space is not text).
    moved = [
        "intro",
        "",
        "more text",
        "\t" + lines[2] + "  ",
        lines[0],
        lines[1],
        lines[3],
        lines[4],
    ]
    chat.write_text("\n".join(moved) + "\n", encoding="utf-8")
    assert _words(root, "--baseline", str(baseline)) == 0


def test_a_copied_line_beyond_the_count_fails(
    baselined: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    root, baseline = baselined
    chat = root / "chat.md"
    text = chat.read_text(encoding="utf-8")
    chat.write_text(text + text.splitlines()[2] + "\n", encoding="utf-8")
    assert _words(root, "--baseline", str(baseline)) == 1
    assert "2 found, 1 in the baseline" in capsys.readouterr().err


def test_the_same_line_in_another_file_fails(
    baselined: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    root, baseline = baselined
    line = (root / "chat.md").read_text(encoding="utf-8").splitlines()[2]
    (root / "other.md").write_text(line + "\n", encoding="utf-8")
    assert _words(root, "--baseline", str(baseline)) == 1
    assert "other.md:1" in capsys.readouterr().err


def test_stale_entry_is_reported(
    baselined: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    root, baseline = baselined
    chat = root / "chat.md"
    chat.write_text(
        "\n".join(line for line in chat.read_text("utf-8").splitlines() if "model" not in line),
        encoding="utf-8",
    )
    assert _words(root, "--baseline", str(baseline)) == 1
    err = capsys.readouterr().err
    assert "stale" in err
    assert "chat.md" in err
    assert "1 stale baseline entr" in err


def test_an_edited_line_fails_and_its_entry_is_stale(
    baselined: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    root, baseline = baselined
    chat = root / "chat.md"
    chat.write_text(chat.read_text("utf-8").replace("about the file", "about it"), "utf-8")
    assert _words(root, "--baseline", str(baseline)) == 1
    err = capsys.readouterr().err
    assert "chat.md:3" in err
    assert "stale" in err


def test_a_removed_file_makes_its_entries_stale(
    baselined: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    root, baseline = baselined
    (root / "chat.md").unlink()
    assert _words(root, "--baseline", str(baseline)) == 1
    assert "2 stale baseline entr" in capsys.readouterr().err


def test_write_baseline_creates_the_file_only_once(
    baselined: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    root, baseline = baselined
    before = baseline.read_bytes()
    assert _write_baseline(root, baseline) == 2
    assert "already exists" in capsys.readouterr().err
    assert baseline.read_bytes() == before


def test_written_baseline_lists_path_term_fingerprint_and_reason(
    baselined: tuple[Path, Path],
) -> None:
    root, baseline = baselined
    entries = load_words_baseline(baseline)
    assert [(e.path, e.term, e.count, e.reason) for e in entries] == [
        ("chat.md", TERM, 1, REASON),
        ("chat.md", TERM, 1, REASON),
    ]
    assert all(len(e.fingerprint) == 64 for e in entries)
    assert entries[0].fingerprint != entries[1].fingerprint


@pytest.mark.parametrize(
    "extra",
    [
        ["--write-baseline", "--reason", REASON],
        ["--baseline", "b.toml", "--write-baseline"],
        ["--baseline", "b.toml", "--reason", REASON],
        ["--baseline", "b.toml", "--write-baseline", "--reason", ""],
        ["--baseline", "b.toml", "--write-baseline", "--reason", "by an ag" + "ent"],
        ["--baseline", "b.toml", "--write-baseline", "--reason", "two\nlines"],
        ["--baseline", "b.toml", "--write-baseline", "--reason", "x" * 301],
    ],
)
def test_write_baseline_usage_errors(
    git_repo: tuple[Path, GitRun], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extra: list[str]
) -> None:
    root, _ = git_repo
    monkeypatch.chdir(tmp_path)
    assert _words(root, *extra) == 2
    assert not (tmp_path / "b.toml").exists()


ENTRY: dict[str, object] = {
    "path": "chat.md",
    "term": TERM,
    "fingerprint": "a" * 64,
    "reason": REASON,
}


def _toml(entries: list[dict[str, object]], head: str = "version = 1\n") -> str:
    parts = [head]
    for entry in entries:
        parts.append("\n[[entry]]\n")
        for key, value in entry.items():
            rendered = json.dumps(value)  # JSON scalars are valid TOML values here
            parts.append(f"{key} = {rendered}\n")
    return "".join(parts)


@pytest.mark.parametrize(
    ("document", "expected"),
    [
        (_toml([ENTRY], head="version = 2\n"), "version"),
        (_toml([ENTRY], head="version = 1.0\n"), "version"),
        (_toml([ENTRY], head="version = true\n"), "version"),
        (_toml([ENTRY], head=""), "version"),
        (_toml([ENTRY], head="version = 1\nextra = 1\n"), "unknown"),
        (_toml([{**ENTRY, "line": 3}]), "unknown"),
        (_toml([{k: v for k, v in ENTRY.items() if k != "reason"}]), "reason"),
        (_toml([{**ENTRY, "fingerprint": "A" * 64}]), "fingerprint"),
        (_toml([{**ENTRY, "fingerprint": "a" * 63}]), "fingerprint"),
        (_toml([{**ENTRY, "term": "product"}]), "term"),
        (_toml([{**ENTRY, "term": TERM + " " + OTHER_TERM}]), "term"),
        (_toml([{**ENTRY, "reason": ""}]), "reason"),
        (_toml([{**ENTRY, "reason": "written by Co" + "pilot"}]), "reason"),
        (_toml([{**ENTRY, "path": "/etc/passwd"}]), "path"),
        (_toml([{**ENTRY, "path": "../outside.md"}]), "path"),
        (_toml([{**ENTRY, "path": "a/./b.md"}]), "path"),
        (_toml([{**ENTRY, "path": "a\\b.md"}]), "path"),
        (_toml([{**ENTRY, "count": 0}]), "count"),
        (_toml([{**ENTRY, "count": True}]), "count"),
        (_toml([{**ENTRY, "count": "1"}]), "count"),
        (_toml([ENTRY, ENTRY]), "twice"),
        ("version = 1\nentry = 3\n", "array"),
        ("version = 1\n[[entry]\n", "baseline"),
    ],
)
def test_invalid_baseline_is_a_usage_error(
    git_repo: tuple[Path, GitRun],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    document: str,
    expected: str,
) -> None:
    root, _ = git_repo
    baseline = tmp_path / "words-baseline.toml"
    baseline.write_text(document, encoding="utf-8")
    assert _words(root, "--baseline", str(baseline)) == 2
    assert expected in capsys.readouterr().err


def test_oversized_baseline_is_refused(
    git_repo: tuple[Path, GitRun], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, _ = git_repo
    baseline = tmp_path / "words-baseline.toml"
    baseline.write_text("version = 1\n" + "#" * (2 * 1024 * 1024) + "\n", encoding="utf-8")
    assert _words(root, "--baseline", str(baseline)) == 2
    assert "larger than" in capsys.readouterr().err


def test_missing_baseline_is_a_usage_error(git_repo: tuple[Path, GitRun], tmp_path: Path) -> None:
    root, _ = git_repo
    assert _words(root, "--baseline", str(tmp_path / "missing.toml")) == 2


def test_baseline_inside_the_repository_does_not_match_itself(
    git_repo: tuple[Path, GitRun], capsys: pytest.CaptureFixture[str]
) -> None:
    root, run = git_repo
    (root / "chat.md").write_text(f"Ask {TERM}.\n", encoding="utf-8")
    run("add", "chat.md")
    baseline = root / "words-baseline.toml"
    assert _write_baseline(root, baseline) == 0
    assert TERM in baseline.read_text(encoding="utf-8")
    assert _words(root, "--baseline", str(baseline)) == 0
    # Only the validated term values are exempt; any other text in the file is checked.
    with baseline.open("a", encoding="utf-8") as handle:
        handle.write(f"# reviewed by {OTHER_TERM}\n")
    capsys.readouterr()
    assert _words(root, "--baseline", str(baseline)) == 1
    assert "words-baseline.toml" in capsys.readouterr().err


def test_term_lines_are_exempt_only_in_the_baseline_file(
    git_repo: tuple[Path, GitRun], tmp_path: Path
) -> None:
    root, run = git_repo
    (root / "notes.toml").write_text(f'term = "{TERM}"\n', encoding="utf-8")
    run("add", "notes.toml")
    baseline = tmp_path / "words-baseline.toml"
    baseline.write_text("version = 1\n", encoding="utf-8")
    assert _words(root, "--baseline", str(baseline)) == 1


def test_empty_baseline_behaves_like_no_baseline(
    git_repo: tuple[Path, GitRun], tmp_path: Path
) -> None:
    root, run = git_repo
    _commit(run, root, "README.md", "docs: add readme")
    baseline = tmp_path / "words-baseline.toml"
    assert _write_baseline(root, baseline) == 0
    assert load_words_baseline(baseline) == ()
    assert _words(root, "--baseline", str(baseline)) == 0
    (root / "notes.md").write_text(f"by {TERM}\n", encoding="utf-8")
    assert _words(root, "--baseline", str(baseline)) == 1


def test_written_baseline_round_trips_unusual_paths(
    git_repo: tuple[Path, GitRun], tmp_path: Path
) -> None:
    root, run = git_repo
    name = 'docs/Grüße "quoted" #1.md'
    (root / "docs").mkdir()
    (root / name).write_text(f"{TERM} and {OTHER_TERM} on one line\n", encoding="utf-8")
    run("add", "docs")
    baseline = tmp_path / "words-baseline.toml"
    assert _write_baseline(root, baseline) == 0
    entries = load_words_baseline(baseline)
    assert {(e.path, e.term) for e in entries} == {(name, TERM), (name, OTHER_TERM)}
    assert _words(root, "--baseline", str(baseline)) == 0


def test_in_repo_baseline_exempts_listed_paths_that_hold_a_term(
    git_repo: tuple[Path, GitRun], capsys: pytest.CaptureFixture[str]
) -> None:
    root, run = git_repo
    name = f"src/{TERM.lower()}/notes.md"
    (root / "src" / TERM.lower()).mkdir(parents=True)
    (root / name).write_text(f"Ask {TERM}.\n", encoding="utf-8")
    run("add", "src")
    baseline = root / "words-baseline.toml"
    assert _write_baseline(root, baseline) == 0
    assert f"path = {json.dumps(name)}" in baseline.read_text(encoding="utf-8")
    capsys.readouterr()
    assert _words(root, "--baseline", str(baseline)) == 0
    # A path line of a path the baseline does not list is still a hit.
    with baseline.open("a", encoding="utf-8") as handle:
        handle.write(f'# path = "docs/{OTHER_TERM}.md"\n')
    assert _words(root, "--baseline", str(baseline)) == 1
    assert "words-baseline.toml:" in capsys.readouterr().err


def test_path_lines_are_exempt_only_in_the_baseline_file(
    git_repo: tuple[Path, GitRun], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, run = git_repo
    name = f"{TERM.lower()}.md"
    (root / name).write_text("plain\n", encoding="utf-8")
    (root / "notes.toml").write_text(f"path = {json.dumps(name)}\n", encoding="utf-8")
    run("add", name, "notes.toml")
    baseline = tmp_path / "words-baseline.toml"
    assert _write_baseline(root, baseline) == 0
    capsys.readouterr()
    assert _words(root, "--baseline", str(baseline)) == 0
    (root / "other.toml").write_text(f"path = {json.dumps(name)}\n", encoding="utf-8")
    assert _words(root, "--baseline", str(baseline)) == 1
    assert "other.toml:1" in capsys.readouterr().err


def _assert_write_refused(
    root: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], expected: str
) -> None:
    baseline = tmp_path / "words-baseline.toml"
    assert _write_baseline(root, baseline, reason="r" * 300) == 2
    assert expected in capsys.readouterr().err
    assert not baseline.exists()


def test_write_refuses_a_count_the_loader_rejects(
    git_repo: tuple[Path, GitRun], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, run = git_repo
    (root / "many.md").write_text(f"Ask {TERM}.\n" * 1001, encoding="utf-8")
    run("add", "many.md")
    _assert_write_refused(root, tmp_path, capsys, "count")


def test_write_refuses_more_entries_than_the_loader_accepts(
    git_repo: tuple[Path, GitRun], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, run = git_repo
    (root / "many.md").write_text("".join(f"{TERM} {n}\n" for n in range(10_001)), encoding="utf-8")
    run("add", "many.md")
    _assert_write_refused(root, tmp_path, capsys, "entries")


def test_write_refuses_a_file_larger_than_the_loader_reads(
    git_repo: tuple[Path, GitRun], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, run = git_repo
    (root / "many.md").write_text("".join(f"{TERM} {n}\n" for n in range(3_000)), encoding="utf-8")
    run("add", "many.md")
    _assert_write_refused(root, tmp_path, capsys, "bytes")


def test_write_refuses_a_term_the_loader_rejects(
    git_repo: tuple[Path, GitRun], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, run = git_repo
    (root / "long.md").write_text("vibe" + "cod" + "x" * 80 + "\n", encoding="utf-8")
    run("add", "long.md")
    _assert_write_refused(root, tmp_path, capsys, "term")


def test_written_baseline_counts_hits_not_lines(
    git_repo: tuple[Path, GitRun], tmp_path: Path
) -> None:
    root, run = git_repo
    (root / "twice.md").write_text(f"{TERM} and {TERM}\n", encoding="utf-8")
    run("add", "twice.md")
    baseline = tmp_path / "words-baseline.toml"
    assert _write_baseline(root, baseline) == 0
    assert [e.count for e in load_words_baseline(baseline)] == [2]
    assert "hits" in baseline.read_text(encoding="utf-8")
    assert _words(root, "--baseline", str(baseline)) == 0
