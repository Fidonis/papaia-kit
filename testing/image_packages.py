"""Check that a built kit image carries at least the fixed versions of its Debian packages.

Usage::

    python3 -I testing/image_packages.py --image papaia-kit-test-issuer:ci \
        [--platform linux/arm64] [--name itk-...]

The check starts the image once, without network, with ``sh`` as entry point, and reads
each package with ``dpkg-query``; ``dpkg --compare-versions`` inside the image compares it
with the minimum below, so the comparison follows Debian's version rules. Package names and
versions are passed as arguments, never as part of the script text.

Exit codes: 0 every package at or above its minimum, 1 a package older or missing or docker
failed, 2 invalid arguments (nothing was started).
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from typing import Any

# Fixed versions of Debian 13 (trixie) packages with a HIGH finding in an older base digest:
# CVE-2026-124851 (libzstd1) and CVE-2026-85091 (zlib1g). An entry stays after the base
# digest carries the fix; it then guards against a pin back to an older digest.
MINIMUM: dict[str, str] = {
    "libzstd1": "1.5.7+dfsg-1+deb13u1",
    "zlib1g": "1:1.3.dfsg+really1.3.1-1+deb13u1",
}

# name[:tag][@sha256:digest], optional registry host with port; no option-like or shell input.
IMAGE_REF = re.compile(
    r"^(?=.{1,255}$)[a-z0-9][a-z0-9._-]*(?::[0-9]{1,5})?(?:/[a-z0-9][a-z0-9._-]*)*"
    r"(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?(?:@sha256:[0-9a-f]{64})?$"
)
PLATFORMS = ("linux/amd64", "linux/arm64")
CONTAINER_NAME = re.compile(r"^itk-[a-z0-9][a-z0-9-]{0,58}$")
ROW = re.compile(r"^(ok|old) ([a-z0-9][a-z0-9.+-]*) (\S+) (\S+)$")

CHECK = """set -eu
status=0
while [ "$#" -gt 1 ]; do
  pkg=$1
  min=$2
  shift 2
  have=$(dpkg-query -W -f='${Version}' "$pkg")
  if dpkg --compare-versions "$have" ge "$min"; then
    echo "ok $pkg $have $min"
  else
    echo "old $pkg $have $min"
    status=1
  fi
done
exit "$status"
"""

Runner = Callable[..., "subprocess.CompletedProcess[str]"]


def _image(value: str) -> str:
    if not IMAGE_REF.match(value):
        raise argparse.ArgumentTypeError(f"not an image reference: {value[:80]!r}")
    return value


def _name(value: str) -> str:
    if not CONTAINER_NAME.match(value):
        raise argparse.ArgumentTypeError("container name must match itk-[a-z0-9-]")
    return value


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--image", required=True, type=_image, help="image reference")
    parser.add_argument("--platform", choices=PLATFORMS, help="platform of the image to start")
    parser.add_argument("--name", type=_name, help="container name (itk- prefix)")
    return parser.parse_args(argv)


def command(image: str, platform: str | None, name: str | None) -> list[str]:
    args = ["docker", "run", "--rm", "--network", "none", "--entrypoint", "sh"]
    if platform:
        args += ["--platform", platform]
    if name:
        args += ["--name", name]
    args += [image, "-c", CHECK, "sh"]
    for package, version in MINIMUM.items():
        args += [package, version]
    return args


def main(argv: Sequence[str] | None = None, run: Runner | None = None) -> int:
    args = parse_args(argv)
    runner: Runner = run if run is not None else subprocess.run
    options: dict[str, Any] = {"check": False, "capture_output": True, "text": True}
    result = runner(command(args.image, args.platform, args.name), **options)

    seen: dict[str, tuple[str, str]] = {}
    failed = False
    for line in result.stdout.splitlines():
        row = ROW.match(line.strip())
        if row is None:
            print(f"[FAIL] unexpected output: {line[:200]!r}")
            failed = True
            continue
        state, package, have, _minimum = row.groups()
        seen[package] = (state, have)

    for package, minimum in MINIMUM.items():
        if package not in seen:
            print(f"[FAIL] {package} not reported by {args.image}")
            failed = True
            continue
        state, have = seen[package]
        if state == "ok":
            print(f"[ok] {package} {have} (minimum {minimum})")
        else:
            print(f"[FAIL] {package} {have} is older than {minimum}")
            failed = True

    if result.returncode != 0:
        if result.stderr:
            print(result.stderr.strip()[:2000], file=sys.stderr)
        failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
