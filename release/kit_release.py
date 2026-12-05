"""Build a kit release from a tag into a local registry, or verify one there.

Consumers vendor the kit by version and sha256 (wheel, source tarball or npm
package, ``kit.lock`` and ``uv.lock``) and compare their pages against the
reference images of the release. That only works if one version always means
the same bytes, so the build

- exports exactly the tagged commit (``git archive``), never the work tree,
- sets ``SOURCE_DATE_EPOCH`` to the commit time and pins the build backend with
  hashes (``release/build-constraints.txt`` of that commit),
- packs the npm package (``js/`` with LICENSE and THIRD_PARTY_LICENSES.md) and the reference
  images itself, with sorted entries, the commit time, owner 0 and mode 0644,
- takes the reference images only as the complete set that ``make refimg`` of
  the tag writes (every path of ``js/src/conform/refimg.ts`` of the tag for the
  Playwright version the tag pins and both platforms, PNG files only),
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
    <registry>/papaia-kit/<version>/papaia-kit-<version>.tgz
    <registry>/papaia-kit/<version>/papaia-kit-refimg-<version>.tar.gz
    <registry>/papaia-kit/<version>/SHA256SUMS
    <registry>/papaia-kit/<version>/kit.lock

``--dry-run`` builds and checks the same set but writes nothing. Nothing is
fetched from the network during the build: ``uv build`` runs offline against
the uv cache, which ``make release-backend`` fills beforehand with the pinned
and hashed backend, and ``node`` only reads the image layout of the exported
tag.

Exit codes: 0 done, 1 refused or mismatch, 2 invalid input. Uses only the
standard library, ``git``, ``uv`` and ``node``.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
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
PLATFORMS = ("linux-amd64", "linux-arm64")
THEMES = ("light", "dark")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_IMAGE_BYTES = 16 << 20
NPM_EXTRA = ("LICENSE", "THIRD_PARTY_LICENSES.md")
LOCK_HEADER = """\
# papaia-kit release for consumers that vendor the kit.
# Copy the files you use into vendor/papaia-kit/<version>/, keep this file next
# to the pyproject.toml that binds the wheel as a path source; uv.lock carries
# the same sha256. The .tgz is the npm package (pk-conform, pk-audit), the
# refimg archive the reference images for --kit-dir. Rebuild and compare with:
# make release-verify TAG=v<version>
"""
# Prints every reference image path of the exported tag for one Playwright
# version and the given platforms; the layout is the one of refimg.ts there.
REFIMG_LAYOUT_JS = """
const [layout, playwright, ...platforms] = process.argv.slice(1);
const r = await import(layout);
const out = [];
for (const platform of platforms) {
  for (const theme of ["light", "dark"]) {
    for (const module of r.REFIMG_MODULES)
      for (const shot of (r.shotsFor ? r.shotsFor(module) : r.REFIMG_SHOTS))
      out.push(r.refimgPath({ playwright, platform, module, shot: shot.name, theme }));
    for (const page of r.PAGE_SHOTS) for (const viewport of Object.keys(r.PAGE_SHOT_VIEWPORTS))
      out.push(r.pageShotPath({ playwright, platform, page, viewport, theme }));
  }
}
console.log(JSON.stringify(out));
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


def _python_names(version: str) -> tuple[str, str]:
    return f"papaia_kit-{version}-py3-none-any.whl", f"papaia_kit-{version}.tar.gz"


def _npm_name(version: str) -> str:
    return f"papaia-kit-{version}.tgz"


def _refimg_name(version: str) -> str:
    return f"papaia-kit-refimg-{version}.tar.gz"


def _artifact_names(version: str) -> tuple[str, ...]:
    return (*_python_names(version), _npm_name(version), _refimg_name(version))


def _check_refimg_arg(raw: str) -> Path:
    path = Path(raw)
    if not path.is_absolute() or ".." in path.parts or str(path) != os.path.normpath(raw):
        raise InvalidInputError(f"refimg must be an absolute, normalized path, got {raw!r}")
    if path.is_symlink() or not path.is_dir():
        raise InvalidInputError(f"refimg {path} must be a directory, not a symlink or file")
    return path


def _expected_refimg(source: Path) -> list[str]:
    """Paths below ``refimg/`` that ``make refimg`` of the exported tag writes."""
    expected = json.loads(
        (source / "contract" / "specimen-expected.light.json").read_text(encoding="utf-8")
    )
    playwright = expected.get("tools", {}).get("playwright")
    if not isinstance(playwright, str) or not re.fullmatch(
        r"\d{1,4}\.\d{1,4}\.\d{1,4}", playwright
    ):
        raise RefusedError("contract/specimen-expected.light.json names no Playwright version")
    node = shutil.which("node")
    if node is None:
        raise RefusedError("node is needed to read the reference image layout")
    layout = (source / "js" / "src" / "conform" / "refimg.ts").as_uri()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("NODE_", "npm_"))}
    result = subprocess.run(  # noqa: S603 - fixed program and script, no shell
        [node, "--input-type=module", "-e", REFIMG_LAYOUT_JS, layout, playwright, *PLATFORMS],
        cwd=source,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RefusedError(f"reading the reference image layout failed: {result.stderr.strip()}")
    paths = json.loads(result.stdout)
    prefix = f"refimg/{playwright}/"
    if (
        not isinstance(paths, list)
        or not paths
        or not all(isinstance(p, str) and p.startswith(prefix) for p in paths)
        or len(set(paths)) != len(paths)
    ):
        raise RefusedError("the reference image layout of the tag is malformed")
    return sorted(p.removeprefix("refimg/") for p in paths)


def _refimg_files(root: Path, expected: list[str]) -> dict[str, bytes]:
    """Read the reference image set below ``root``; refuse anything but exactly ``expected``."""
    found: dict[str, Path] = {}
    for current, dirs, files in os.walk(root, followlinks=False):
        here = Path(current)
        for name in dirs + files:
            path = here / name
            rel = path.relative_to(root).as_posix()
            if path.is_symlink():
                raise InvalidInputError(f"refimg {rel} is a symlink")
            if name in files:
                if not path.is_file():
                    raise InvalidInputError(f"refimg {rel} is not a regular file")
                found[rel] = path
    missing = sorted(set(expected) - set(found))
    extra = sorted(set(found) - set(expected))
    if missing or extra:
        raise InvalidInputError(
            f"refimg is not the set of this release: {len(missing)} missing "
            f"{missing[:3]}, {len(extra)} unexpected {extra[:3]}"
        )
    images: dict[str, bytes] = {}
    for rel in expected:
        data = found[rel].read_bytes()
        if len(data) > MAX_IMAGE_BYTES or not data.startswith(PNG_SIGNATURE):
            raise InvalidInputError(f"refimg {rel} is not a PNG image of at most 16 MiB")
        images[rel] = data
    return images


def _pack(entries: dict[str, bytes], epoch: int, target: Path) -> None:
    """Write a gzip tar whose bytes depend only on ``entries`` and ``epoch``."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name in sorted(entries):
            info = tarfile.TarInfo(name)
            info.size = len(entries[name])
            info.mtime = epoch
            info.mode = 0o644
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            tar.addfile(info, io.BytesIO(entries[name]))
    with (
        target.open("wb") as handle,
        gzip.GzipFile(filename="", mode="wb", fileobj=handle, mtime=0, compresslevel=9) as gz,
    ):
        gz.write(raw.getvalue())


def _npm_entries(source: Path) -> dict[str, bytes]:
    """``npm pack`` layout of ``js/``: package.json, ``files``, LICENSE, THIRD_PARTY_LICENSES.md."""
    js = source / "js"
    manifest = json.loads((js / "package.json").read_text(encoding="utf-8"))
    listed = manifest.get("files")
    if not isinstance(listed, list) or not all(
        isinstance(f, str) and re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", f) for f in listed
    ):
        raise RefusedError("js/package.json files must list plain folder names")
    entries = {"package/package.json": (js / "package.json").read_bytes()}
    for folder in listed:
        root = js / folder
        if not root.is_dir() or root.is_symlink():
            raise RefusedError(f"js/{folder} named in package.json is not a folder")
        for path in root.rglob("*"):
            if path.is_symlink():
                raise RefusedError(f"js/{path.relative_to(js).as_posix()} is a symlink")
            if path.is_file():
                entries[f"package/{path.relative_to(js).as_posix()}"] = path.read_bytes()
    for name in NPM_EXTRA:
        entries[f"package/{name}"] = (source / name).read_bytes()
    return entries


def _build(
    repo: Path, tag: str, work: Path, refimg: Path | None
) -> tuple[str, str, int, dict[str, Path]]:
    """Build the artefacts of ``tag`` under ``work``; return version, commit, epoch, files.

    Without ``refimg`` only the artefacts made from the tag alone are built
    (wheel, sdist, npm package); ``verify`` checks the image archive itself.
    """
    version, commit, epoch = _check_tag(repo, tag)
    source = work / "source"
    source.mkdir()
    _export(repo, commit, source)
    _check_consequences(repo, version, commit)
    _check_source(source, version)
    files: dict[str, Path] = {}
    if refimg is not None:
        images = _refimg_files(refimg, _expected_refimg(source))
        files[_refimg_name(version)] = work / _refimg_name(version)
        _pack(
            {f"refimg/{rel}": data for rel, data in images.items()},
            epoch,
            files[_refimg_name(version)],
        )
    out = work / "dist"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("UV_", "PIP_"))}
    env["SOURCE_DATE_EPOCH"] = str(epoch)
    command = [
        "uv", "build", "--offline", "--sdist", "--wheel", "--no-config", "--quiet",
        "--build-constraints", str(source / "release" / "build-constraints.txt"),
        "--require-hashes", "--out-dir", str(out), str(source),
    ]  # fmt: skip
    result = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        hint = ""
        if "network was disabled" in result.stderr:
            hint = " (fetch the pinned build backend first: make release-backend)"
        raise RefusedError(f"build failed{hint}: {result.stderr.strip()}")
    names = _python_names(version)
    built = sorted(p.name for p in out.iterdir() if p.name != ".gitignore")
    if built != sorted(names):
        raise RefusedError(f"unexpected build output: {built}")
    files.update({name: out / name for name in names})
    files[_npm_name(version)] = work / _npm_name(version)
    _pack(_npm_entries(source), epoch, files[_npm_name(version)])
    return version, commit, epoch, files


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


def build(repo: Path, tag: str, registry_arg: str, refimg_arg: str, dry_run: bool = False) -> str:
    registry = _check_registry(registry_arg, repo)
    refimg = _check_refimg_arg(refimg_arg)
    with tempfile.TemporaryDirectory(prefix="kit-release-") as tmp:
        version, commit, epoch, files = _build(repo, tag, Path(tmp), refimg)
        sums = {name: _sha256(path) for name, path in files.items()}
        if dry_run:
            return (
                f"{PACKAGE} {version} from {commit}: dry run, nothing written\n"
                + _sums_text(sums)
                + _lock_text(version, commit, epoch, sums)
            )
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
        work = Path(tmp)
        _, commit, epoch, files = _build(repo, tag, work, None)
        local = {name: _sha256(path) for name, path in files.items()}
        local[_refimg_name(version)] = _repack_refimg(
            folder / _refimg_name(version), _expected_refimg(work / "source"), epoch, work
        )
    if local != recorded:
        differing = sorted(n for n in local if local[n] != recorded.get(n))
        raise RefusedError(
            f"local build of {tag} ({commit}) differs from the registry: {differing}"
        )
    return f"{PACKAGE} {version}: local build of {tag} matches the registry\n" + _sums_text(local)


def _repack_refimg(archive: Path, expected: list[str], epoch: int, work: Path) -> str:
    """Unpack the image archive of the registry, check its set and pack it again.

    The images are an input of the release (rendered in the platform
    containers), so they cannot be rebuilt from the tag; the archive must hold
    exactly the set of the tag and be packed the way ``build`` packs it.
    """
    unpacked = work / "refimg-check"
    try:
        with tarfile.open(archive, "r:gz") as tar:
            for member in tar.getmembers():
                if not member.isfile() or not member.name.startswith("refimg/"):
                    raise RefusedError(f"{archive.name} holds {member.name!r}")
            tar.extractall(unpacked, filter="data")
        images = _refimg_files(unpacked / "refimg", expected)
    except (tarfile.TarError, OSError, InvalidInputError) as exc:
        raise RefusedError(f"{archive.name} is not the image set of this release: {exc}") from exc
    repacked = work / archive.name
    _pack({f"refimg/{rel}": data for rel, data in images.items()}, epoch, repacked)
    return _sha256(repacked)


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
        if name == "build":
            sub.add_argument(
                "--refimg",
                required=True,
                help="absolute refimg/ directory written by make refimg of the tag",
            )
            sub.add_argument(
                "--dry-run", action="store_true", help="build and list the set, write nothing"
            )
    args = parser.parse_args(argv)
    repo = Path(args.repo)
    os.umask(0o022)
    try:
        if not repo.is_absolute() or not repo.is_dir():
            raise InvalidInputError("--repo must be an absolute path to a directory")
        if args.command == "build":
            print(build(repo, args.tag, args.registry, args.refimg, args.dry_run))
        else:
            print(verify(repo, args.tag, args.registry))
    except InvalidInputError as exc:
        sys.stderr.write(f"{PROG}: invalid input: {exc}\n")
        return 2
    except RefusedError as exc:
        sys.stderr.write(f"{PROG}: refused: {exc}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
