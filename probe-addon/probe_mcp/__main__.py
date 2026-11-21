"""``python -m probe_mcp serve | health | manifest --id <id>``."""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
import threading
import urllib.request
from pathlib import Path

from papaia_kit.conformance.manifest import load_manifest
from probe_mcp.config import ConfigError, Settings
from probe_mcp.manifest import ManifestError, dump, load_probe, render


def _serve() -> int:
    try:
        settings = Settings.from_env()
        probe = load_probe(settings.manifest)
    except (ConfigError, ManifestError) as error:
        print(f"probe-mcp: {error}", file=sys.stderr)
        return 2
    from probe_mcp.server import ProbeApp  # noqa: PLC0415 - needs a valid configuration

    app = ProbeApp(settings, probe)
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    app.start()
    stop.wait()
    app.stop()
    return 0


def _health() -> int:
    port = os.environ.get("PROBE_PORT", "8000")
    if not port.isdigit():
        return 1
    url = f"http://127.0.0.1:{int(port)}/healthz"
    try:
        with urllib.request.urlopen(url, timeout=3) as response:  # noqa: S310 - loopback
            return 0 if json.loads(response.read()) == {"status": "ok"} else 1
    except OSError:
        return 1


def _manifest(source: Path, probe_id: str, output: Path | None) -> int:
    try:
        text = dump(render(load_manifest(source), probe_id))
    except (OSError, ValueError) as error:
        print(f"probe-mcp: {error}", file=sys.stderr)
        return 2
    if output is None:
        sys.stdout.write(text)
    else:
        output.write_text(text, encoding="utf-8")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="probe_mcp")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve", help="serve MCP and the personal-area API")
    commands.add_parser("health", help="exit 0 when /healthz answers ok")
    manifest = commands.add_parser("manifest", help="write the manifest under a fresh id")
    manifest.add_argument("--id", required=True, dest="probe_id")
    manifest.add_argument(
        "--source", type=Path, default=Path(__file__).parent.parent / "papaia-app.yaml"
    )
    manifest.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    if args.command == "serve":
        return _serve()
    if args.command == "health":
        return _health()
    return _manifest(args.source, args.probe_id, args.output)


if __name__ == "__main__":
    raise SystemExit(main())
