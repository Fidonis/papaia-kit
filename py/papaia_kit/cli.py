"""Command line entry point ``papaia-kit``."""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from papaia_kit import __version__
from papaia_kit.conformance import (
    CommandDriver,
    KitReaderDriver,
    ManifestError,
    SuiteResult,
    check_manifest_files,
    check_recording_file,
    junit_xml,
    run_catalog_consumer,
)
from papaia_kit.conformance.result import case
from papaia_kit.licenses import (
    EnvironmentMismatch,
    Exceptions,
    PolicyError,
    Record,
    evaluate,
    json_records,
    load_exceptions,
    load_policy,
    npm_records,
    python_records,
    render_markdown,
)
from papaia_kit.names import InvalidName, Kind, entries, exchange_scope, validate
from papaia_kit.repo import check_commits, scan_files, valid_range

EXIT_OK, EXIT_FAIL, EXIT_USAGE = 0, 1, 2


def _license_inputs(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--policy", type=Path, help="policy file (default: the kit's policy)")
    parser.add_argument(
        "--exceptions",
        type=Path,
        help="license-exceptions.toml of the repository (default: ./license-exceptions.toml)",
    )
    parser.add_argument(
        "--python-project",
        type=Path,
        help="uv project whose environment runs this command; every package of its uv.lock "
        "must be installed there at the locked version",
    )
    parser.add_argument("--npm-lock", type=Path, action="append", default=[])
    parser.add_argument("--records", type=Path, action="append", default=[])
    parser.add_argument("--edition", help="standalone edition rule from the policy")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="papaia-kit", description=__doc__)
    parser.add_argument("--version", action="version", version=f"papaia-kit {__version__}")
    groups = parser.add_subparsers(dest="group", required=True)

    licenses = groups.add_parser("licenses", help="dependency license policy")
    lic = licenses.add_subparsers(dest="command", required=True)
    check = lic.add_parser("check", help="fail on any dependency the policy does not allow")
    _license_inputs(check)
    check.add_argument("--report", type=Path, help="write a JSON report")
    render = lic.add_parser("render", help="write THIRD_PARTY_LICENSES.md")
    _license_inputs(render)
    render.add_argument("--output", type=Path, default=Path("THIRD_PARTY_LICENSES.md"))
    render.add_argument("--check", action="store_true", help="fail if the file is not current")

    repo = groups.add_parser("repo", help="repository discipline")
    rep = repo.add_subparsers(dest="command", required=True)
    words = rep.add_parser("words", help="denied terms in tracked and new files")
    words.add_argument("--root", type=Path, default=Path())
    commits = rep.add_parser("commits", help="author, committer, sign-off and message")
    commits.add_argument("--root", type=Path, default=Path())
    commits.add_argument("--email-domain", default="fidonis.de")
    commits.add_argument("range", help="revision range, e.g. origin/main..HEAD or HEAD")

    names = groups.add_parser("names", help="naming register")
    nam = names.add_subparsers(dest="command", required=True)
    kinds = [k.value for k in Kind]
    listing = nam.add_parser("list", help="print the register as JSON")
    listing.add_argument("--kind", choices=kinds)
    check_names = nam.add_parser("check", help="fail on any name that breaks the register")
    check_names.add_argument("--kind", choices=kinds, required=True)
    check_names.add_argument("name", nargs="+")
    scope = nam.add_parser("scope", help="print the exchange scope of one audience")
    scope.add_argument("audience")

    conformance = groups.add_parser("conformance", help="conformance suites of the contract")
    suites = conformance.add_subparsers(dest="command", required=True)
    manifest = suites.add_parser(
        "manifest", help="exposes: against schema, naming register and the checks beyond it"
    )
    manifest.add_argument("manifest", type=Path, nargs="+", help="papaia-app.yaml or exposes.yaml")
    manifest.add_argument("--compose", type=Path, help="compose file of the module (one manifest)")
    manifest.add_argument(
        "--core-profile",
        action="store_true",
        help="the files are exposes.yaml of core profiles (no name, no module prefix)",
    )
    consumer = suites.add_parser(
        "catalog-consumer", help="shared catalog reader vectors against a reader"
    )
    consumer.add_argument(
        "--driver",
        help="driver command of the reader under test (line protocol); default: the kit reader",
    )
    consumer.add_argument("--timeout", type=float, default=10.0, help="seconds per driver reply")
    recording = suites.add_parser("recording", help="provider recording against format and pin")
    recording.add_argument("recording", type=Path)
    recording.add_argument("--pin", help="pinned digest sha256:<hex> of the recording")
    for suite in (manifest, consumer, recording):
        suite.add_argument("--junit", type=Path, help="write the result as JUnit XML")
    return parser


def _collect(args: argparse.Namespace, exceptions: Exceptions) -> list[Record]:
    records: list[Record] = []
    if args.python_project:
        records += python_records(args.python_project, exceptions.verified)
    for lock in args.npm_lock:
        records += npm_records(lock)
    for path in args.records:
        records += json_records(path)
    if not (args.python_project or args.npm_lock or args.records):
        raise PolicyError("no input: pass --python-project, --npm-lock or --records")
    return records


def _exceptions_path(args: argparse.Namespace) -> Path | None:
    if args.exceptions:
        return Path(args.exceptions)
    default = Path("license-exceptions.toml")
    return default if default.is_file() else None


def _licenses(args: argparse.Namespace) -> int:
    policy = load_policy(args.policy)
    exceptions = load_exceptions(_exceptions_path(args))
    records = _collect(args, exceptions)
    if args.command == "render":
        incomplete = [r for r in records if r.problem]
        for record in incomplete:
            print(f"  {record.name} {record.version}: {record.problem}", file=sys.stderr)
        if incomplete:
            print("cannot render from an incomplete environment", file=sys.stderr)
            return EXIT_FAIL
        text = render_markdown(records, exceptions, policy)
        if args.check:
            current = args.output.read_text(encoding="utf-8") if args.output.is_file() else ""
            if current != text:
                print(
                    f"{args.output} is out of date; run papaia-kit licenses render", file=sys.stderr
                )
                return EXIT_FAIL
            return EXIT_OK
        args.output.write_text(text, encoding="utf-8")
        return EXIT_OK

    today = datetime.now(UTC).date()
    results = [
        (r, evaluate(r, policy, exceptions, today=today, edition=args.edition)) for r in records
    ]
    if args.report:
        report = {
            "kit_version": __version__,
            "packages": [{**asdict(r), "violation": reason} for r, reason in results],
        }
        args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    failures = [(r, reason) for r, reason in results if reason]
    for record, reason in failures:
        print(
            f"  {record.name} {record.version} ({record.ecosystem}, {record.scope}): {reason}",
            file=sys.stderr,
        )
    if failures:
        print(f"license check failed: {len(failures)} of {len(records)} packages", file=sys.stderr)
        return EXIT_FAIL
    print(f"license check passed: {len(records)} packages")
    return EXIT_OK


def _repo(args: argparse.Namespace) -> int:
    if args.command == "words":
        findings = scan_files(args.root)
        label = "denied term(s)"
    else:
        if not valid_range(args.range):
            print(f"invalid revision range {args.range!r}", file=sys.stderr)
            return EXIT_USAGE
        findings = check_commits(args.root, args.range, args.email_domain)
        label = "commit rule violation(s)"
    for finding in findings:
        print(f"  {finding.location}: {finding.message}", file=sys.stderr)
    if findings:
        print(f"{len(findings)} {label}", file=sys.stderr)
        return EXIT_FAIL
    print(f"repo {args.command}: no findings")
    return EXIT_OK


def _names(args: argparse.Namespace) -> int:
    if args.command == "list":
        rows = [{**asdict(e), "kind": e.kind.value} for e in entries(args.kind)]
        print(json.dumps(rows, indent=2))
        return EXIT_OK
    if args.command == "scope":
        try:
            print(exchange_scope(args.audience))
        except InvalidName as exc:
            print(f"error: {exc}", file=sys.stderr)
            return EXIT_FAIL
        return EXIT_OK
    failures: list[InvalidName] = []
    for name in args.name:
        try:
            validate(name, args.kind)
        except InvalidName as exc:
            failures.append(exc)
    for failure in failures:
        print(f"  {failure}", file=sys.stderr)
    if failures:
        print(f"{len(failures)} of {len(args.name)} name(s) invalid", file=sys.stderr)
        return EXIT_FAIL
    print(f"names check: {len(args.name)} name(s) valid")
    return EXIT_OK


def _report(result: SuiteResult, junit: Path | None) -> int:
    if junit is not None:
        junit.write_bytes(junit_xml([result]))
    for item in result.failed:
        for failure in item.failures:
            print(f"  FAIL {item.group} {item.name}: {failure}", file=sys.stderr)
    print(f"conformance {result.name}: {len(result.cases)} checks, {len(result.failed)} failed")
    return EXIT_OK if result.ok else EXIT_FAIL


def _conformance(args: argparse.Namespace) -> int:
    if args.command == "manifest":
        try:
            result = check_manifest_files(
                args.manifest, compose=args.compose, core_profile=args.core_profile
            )
        except (ValueError, ManifestError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return EXIT_USAGE
    elif args.command == "catalog-consumer":
        if args.driver is not None:
            try:
                driver = CommandDriver(shlex.split(args.driver), timeout=args.timeout)
            except ValueError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return EXIT_USAGE
            result = run_catalog_consumer(driver)
        else:
            result = run_catalog_consumer(KitReaderDriver)
    else:
        try:
            problems = check_recording_file(args.recording, pin=args.pin)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return EXIT_USAGE
        name = "recording"
        result = SuiteResult(name, (case(name, args.recording.name, "recording", problems),))
    return _report(result, args.junit)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    handlers = {
        "licenses": _licenses,
        "repo": _repo,
        "names": _names,
        "conformance": _conformance,
    }
    try:
        return handlers[args.group](args)
    except EnvironmentMismatch as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAIL
    except PolicyError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except subprocess.CalledProcessError as exc:
        print(f"error: {' '.join(exc.cmd)} failed: {exc.stderr}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
