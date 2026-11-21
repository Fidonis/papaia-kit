"""Build a kit release from a tag into a local registry, or verify one there.

Consumers vendor the kit by version and sha256 (wheel or source tarball,
``kit.lock`` and ``uv.lock``). That only works if one version always means the
same bytes, so the build

- exports exactly the tagged commit (``git archive``), never the work tree,
- sets ``SOURCE_DATE_EPOCH`` to the commit time and pins the build backend with
  hashes (``release/build-constraints.txt`` of that commit),
- refuses a tag whose version differs from the package or has no changelog
  entry,
- refuses a tag that changes the closed list of consequence sentences other
  than by adding ids under its own new minor version (patch releases keep the
  list, a major version may change it), and
- never replaces a version that is already in the registry: an identical
  rebuild is a no-op, other content is refused.

Layout of the registry (a plain directory, usable as ``--find-links``)::

    <registry>/papaia-kit/<version>/papaia_kit-<version>-py3-none-any.whl
    <registry>/papaia-kit/<version>/papaia_kit-<version>.tar.gz
    <registry>/papaia-kit/<version>/SHA256SUMS
    <registry>/papaia-kit/<version>/kit.lock

Exit codes: 0 done, 1 refused or mismatch, 2 invalid input. Uses only the
standard library, ``git`` and ``uv``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import NoReturn

PROG = "kit-release"
PACKAGE = "papaia-kit"
TAG_RE = re.compile(r"v(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})")
VERSION_RE = re.compile(r'^__version__ = "([^"\n]{1,32})"$', re.M)
COMMIT_RE = re.compile(r"[0-9a-f]{40}")
REGISTER = "contract/messages/consequences.register.json"
LOCK_HEADER = """\
# papaia-kit release for consumers that vendor the kit.
# Copy the files into vendor/papaia-kit/<version>/, keep this file next to the
# pyproject.toml that binds the wheel as a path source; uv.lock carries the
# same sha256. Rebuild and compare with: make release-verify TAG=v<version>
"""


class RefusedError(Exception):
    """The request is well formed but not allowed (exit 1)."""


class InvalidInputError(Exception):
    """The request is malformed (exit 2)."""


def _git(repo: Path, *args: str, binary: bool = False) -> bytes:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    result = subprocess.run(
        ["git", "-C", str(repo), *args], env=env, capture_output=True, check=False
    )
    if result.returncode != 0:
        raise InvalidInputError(f"git {args[0]} failed: {result.stderr.decode(errors='replace')}")
    return result.stdout if binary else result.stdout.strip()


def _check_tag(repo: Path, tag: str) -> tuple[str, str, int]:
    """Return version, commit and commit time of ``tag``."""
    if not TAG_RE.fullmatch(tag):
        raise InvalidInputError(f"tag must look like vX.Y.Z, got {tag!r}")
    probe = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", f"refs/tags/{tag}^{{commit}}"],
        env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
        capture_output=True,
        text=True,
        check=False,
    )
    commit = probe.stdout.strip()
    if probe.returncode != 0 or not COMMIT_RE.fullmatch(commit):
        raise InvalidInputError(f"no tag {tag} in {repo}")
    epoch = int(_git(repo, "show", "-s", "--format=%ct", commit))
    return tag[1:], commit, epoch


def _check_registry(raw: str, repo: Path) -> Path:
    path = Path(raw)
    if not path.is_absolute() or ".." in path.parts or str(path) != os.path.normpath(raw):
        raise InvalidInputError(f"registry must be an absolute, normalized path, got {raw!r}")
    resolved = path.resolve()
    if resolved.is_relative_to(repo.resolve()):
        raise InvalidInputError("registry must be outside the repository")
    for part in (path, path / PACKAGE):
        if part.is_symlink() or (part.exists() and not part.is_dir()):
            raise InvalidInputError(f"{part} must be a directory, not a symlink or file")
    return path


def _export(repo: Path, commit: str, dest: Path) -> None:
    archive = _git(repo, "archive", "--format=tar", commit, binary=True)
    tar_path = dest.parent / "source.tar"
    tar_path.write_bytes(archive)
    with tarfile.open(tar_path) as tar:
        tar.extractall(dest, filter="data")
    tar_path.unlink()


def _version_key(version: str) -> tuple[int, int, int]:
    major, minor, patch = (int(part) for part in version.split("."))
    return major, minor, patch


def check_consequence_growth(
    previous: dict[str, list[str]], current: dict[str, list[str]], old: str, new: str
) -> None:
    """Refuse a change of the consequence register from release ``old`` to ``new``.

    Within one major version the ids of every earlier minor stay as they are,
    in order; new ids appear only under the minor of ``new`` and only when
    ``new`` starts that minor.
    """
    (old_major, old_minor, _), (major, minor, _) = _version_key(old), _version_key(new)
    if major != old_major:
        return
    for key, ids in previous.items():
        if current.get(key) != ids:
            raise RefusedError(f"consequence ids of kit {key} changed since v{old}")
    added = sorted(set(current) - set(previous))
    if not added:
        return
    if minor == old_minor:
        raise RefusedError(f"new consequence ids {added} need a kit minor version")
    if added != [f"{major}.{minor}"]:
        raise RefusedError(f"new consequence ids only under {major}.{minor}, got {added}")


def _register_at(repo: Path, rev: str) -> dict[str, list[str]] | None:
    probe = subprocess.run(
        ["git", "-C", str(repo), "show", f"{rev}:{REGISTER}"],
        env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
        capture_output=True,
        check=False,
    )
    if probe.returncode != 0:
        return None
    try:
        minors = json.loads(probe.stdout.decode("utf-8"))["minors"]
    except (ValueError, KeyError, TypeError) as exc:
        raise RefusedError(f"{REGISTER} at {rev} is malformed") from exc
    if not isinstance(minors, dict) or not all(
        isinstance(ids, list) and all(isinstance(i, str) for i in ids) for ids in minors.values()
    ):
        raise RefusedError(f"{REGISTER} at {rev} is malformed")
    return minors


def _check_consequences(repo: Path, version: str, commit: str) -> None:
    """Compare the register of ``commit`` with the latest earlier release tag."""
    earlier = []
    for name in _git(repo, "tag", "--list", "v*").decode().split():
        found = TAG_RE.fullmatch(name)
        if found and _version_key(name[1:]) < _version_key(version):
            earlier.append(name[1:])
    if not earlier:
        return
    old = max(earlier, key=_version_key)
    previous = _register_at(repo, f"v{old}")
    if previous is None:
        return
    current = _register_at(repo, commit)
    if current is None:
        raise RefusedError(f"{REGISTER} was removed since v{old}")
    check_consequence_growth(previous, current, old, version)


def _check_source(source: Path, version: str) -> None:
    init = (source / "py" / "papaia_kit" / "__init__.py").read_text(encoding="utf-8")
    found = VERSION_RE.search(init)
    if not found or found.group(1) != version:
        package = found.group(1) if found else "none"
        raise RefusedError(f"tag version {version} differs from the package version {package}")
    js = json.loads((source / "js" / "package.json").read_text(encoding="utf-8"))
    if js.get("version") != version:
        raise RefusedError(f"tag version {version} differs from js/package.json")
    changelog = source / "CHANGELOG.md"
    entry = re.compile(rf"^## \[{re.escape(version)}\] - \d{{4}}-\d{{2}}-\d{{2}}$", re.M)
    if not changelog.is_file() or not entry.search(changelog.read_text(encoding="utf-8")):
        raise RefusedError(f"CHANGELOG.md has no dated entry for {version}")


def _artifact_names(version: str) -> tuple[str, str]:
    return f"papaia_kit-{version}-py3-none-any.whl", f"papaia_kit-{version}.tar.gz"


def _build(repo: Path, tag: str, work: Path) -> tuple[str, str, int, dict[str, Path]]:
    """Build wheel and sdist of ``tag`` under ``work``; return version, commit, epoch, files."""
    version, commit, epoch = _check_tag(repo, tag)
    source = work / "source"
    source.mkdir()
    _export(repo, commit, source)
    _check_consequences(repo, version, commit)
    _check_source(source, version)
    out = work / "dist"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("UV_", "PIP_"))}
    env["SOURCE_DATE_EPOCH"] = str(epoch)
    command = [
        "uv", "build", "--sdist", "--wheel", "--no-config", "--quiet",
        "--build-constraints", str(source / "release" / "build-constraints.txt"),
        "--require-hashes", "--out-dir", str(out), str(source),
    ]  # fmt: skip
    result = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RefusedError(f"build failed: {result.stderr.strip()}")
    names = _artifact_names(version)
    built = sorted(p.name for p in out.iterdir() if p.name != ".gitignore")
    if built != sorted(names):
        raise RefusedError(f"unexpected build output: {built}")
    return version, commit, epoch, {name: out / name for name in names}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _sums_text(sums: dict[str, str]) -> str:
    return "".join(f"{sums[name]}  {name}\n" for name in sorted(sums))


def _read_sums(folder: Path) -> dict[str, str]:
    sums: dict[str, str] = {}
    for line in (folder / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        found = re.fullmatch(r"([0-9a-f]{64})  ([A-Za-z0-9_.-]{1,128})", line)
        if not found:
            raise RefusedError(f"SHA256SUMS in {folder} has a malformed line")
        sums[found.group(2)] = found.group(1)
    return sums


def _lock_text(version: str, commit: str, epoch: int, sums: dict[str, str]) -> str:
    lines = [
        LOCK_HEADER,
        f'version = "{version}"',
        f'commit = "{commit}"',
        f"source_date_epoch = {epoch}",
    ]
    for name in sorted(sums):
        lines += [
            "",
            "[[files]]",
            f'name = "{name}"',
            f'path = "vendor/papaia-kit/{version}/{name}"',
            f'sha256 = "{sums[name]}"',
        ]
    return "\n".join(lines) + "\n"


def build(repo: Path, tag: str, registry_arg: str) -> str:
    registry = _check_registry(registry_arg, repo)
    with tempfile.TemporaryDirectory(prefix="kit-release-") as tmp:
        version, commit, epoch, files = _build(repo, tag, Path(tmp))
        sums = {name: _sha256(path) for name, path in files.items()}
        folder = registry / PACKAGE / version
        if folder.is_symlink():
            raise InvalidInputError(f"{folder} must not be a symlink")
        if folder.exists():
            if (folder / "SHA256SUMS").is_file() and _read_sums(folder) == sums:
                return f"{PACKAGE} {version} already in the registry, identical: {folder}"
            raise RefusedError(f"{PACKAGE} {version} is already in the registry with other content")
        (registry / PACKAGE).mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=f".{version}-", dir=registry / PACKAGE))
        try:
            for name, path in files.items():
                shutil.copyfile(path, staging / name)
            (staging / "SHA256SUMS").write_text(_sums_text(sums), encoding="utf-8")
            (staging / "kit.lock").write_text(_lock_text(version, commit, epoch, sums), "utf-8")
            for child in staging.iterdir():
                child.chmod(0o644)
            staging.chmod(0o755)
            # rename fails if the version appeared meanwhile, so nothing is replaced.
            staging.rename(folder)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
    return f"{PACKAGE} {version} from {commit} written to {folder}\n" + _sums_text(sums)


def verify(repo: Path, tag: str, registry_arg: str) -> str:
    registry = _check_registry(registry_arg, repo)
    version = tag[1:] if TAG_RE.fullmatch(tag) else ""
    folder = registry / PACKAGE / version
    if not version or not folder.is_dir() or folder.is_symlink():
        _check_tag(repo, tag)
        raise RefusedError(f"{PACKAGE} {version} is not in the registry")
    recorded = _read_sums(folder)
    expected = set(_artifact_names(version))
    if set(recorded) != expected:
        raise RefusedError(f"SHA256SUMS in {folder} does not list exactly {sorted(expected)}")
    for name, digest in recorded.items():
        if not (folder / name).is_file() or _sha256(folder / name) != digest:
            raise RefusedError(f"{name} does not match SHA256SUMS in {folder}")
    with tempfile.TemporaryDirectory(prefix="kit-release-") as tmp:
        _, commit, _, files = _build(repo, tag, Path(tmp))
        local = {name: _sha256(path) for name, path in files.items()}
    if local != recorded:
        differing = sorted(n for n in local if local[n] != recorded.get(n))
        raise RefusedError(
            f"local build of {tag} ({commit}) differs from the registry: {differing}"
        )
    return f"{PACKAGE} {version}: local build of {tag} matches the registry\n" + _sums_text(local)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        sys.stderr.write(f"{PROG}: {message}\n")
        raise SystemExit(2)


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(prog=PROG, description=__doc__.split("\n", 1)[0] if __doc__ else None)
    commands = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)
    for name in ("build", "verify"):
        sub = commands.add_parser(name)
        sub.add_argument("--tag", required=True, help="release tag vX.Y.Z")
        sub.add_argument("--registry", required=True, help="absolute registry directory")
        sub.add_argument(
            "--repo",
            default=str(Path(__file__).resolve().parent.parent),
            help="repository holding the tag (default: this checkout)",
        )
    args = parser.parse_args(argv)
    repo = Path(args.repo)
    os.umask(0o022)
    try:
        if not repo.is_absolute() or not repo.is_dir():
            raise InvalidInputError("--repo must be an absolute path to a directory")
        action = build if args.command == "build" else verify
        print(action(repo, args.tag, args.registry))
    except InvalidInputError as exc:
        sys.stderr.write(f"{PROG}: invalid input: {exc}\n")
        return 2
    except RefusedError as exc:
        sys.stderr.write(f"{PROG}: refused: {exc}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
