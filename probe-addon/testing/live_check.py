"""Install the probe add-on in Docker, run the server suite, uninstall, check for residue.

``make probe-live [PROJECT=<name>] [PORT=<n>] [SUBNET=<cidr>]``. Test stacks only:
the kit test issuer runs next to the probe, and both publish their ports on
127.0.0.1 alone (the probe on PORT, the issuer on PORT+1). The run passes when
the server suite passes against the container and ``docker compose down -v``
leaves no container, volume, network or image of the project behind.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from papaia_kit.cli import main as kit_main

ROOT = Path(__file__).resolve().parents[2]
ADDON = ROOT / "probe-addon"
ISSUER_DIR = ROOT / "testing" / "issuer"
TEST_ISS = "https://issuer.kit.test/realms/papaia"
STUDIO = "papaia-studio-gateway"
DOCKER_TIMEOUT = 120


def docker(*args: str, timeout: int = 600, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(  # noqa: S603 - fixed argument list, no shell
        ["docker", *args],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )
    return result.stdout


def override(
    project: str, port: int, audit: Path, revocations: Path, subnet: str | None
) -> dict[str, object]:
    network: dict[str, object] = {}
    if subnet:
        network = {"ipam": {"config": [{"subnet": subnet}]}}
    return {
        "services": {
            "probe-mcp": {
                "image": f"{project}-probe-mcp:live",
                "ports": [f"127.0.0.1:{port}:8000"],
                "environment": {"PROBE_AUDIT_SINK": "file:/audit/audit.jsonl"},
                # Stands in for the mount the core renders for "revocations:".
                "volumes": [f"{audit}:/audit", f"{revocations}:/var/lib/papaia-security-state:ro"],
                "depends_on": ["issuer"],
            },
            "issuer": {
                "build": {"context": str(ISSUER_DIR)},
                "image": f"{project}-issuer:live",
                "command": ["--issuer", TEST_ISS, "--public-url", "http://issuer:8080"],
                "ports": [f"127.0.0.1:{port + 1}:8080"],
                "networks": ["probe-net"],
            },
        },
        "networks": {"probe-net": network},
    }


def residue(project: str) -> list[str]:
    label = f"label=com.docker.compose.project={project}"
    found = []
    for kind, args in (
        ("container", ("ps", "-a", "-q", "--filter", label)),
        ("volume", ("volume", "ls", "-q", "--filter", label)),
        ("network", ("network", "ls", "-q", "--filter", label)),
        ("image", ("image", "ls", "-q", f"{project}-*")),
    ):
        found += [f"{kind} {item}" for item in docker(*args).split()]
    return found


def run(project: str, port: int, subnet: str | None) -> int:
    docker("version", "--format", "{{.Server.Version}}", timeout=DOCKER_TIMEOUT)
    with tempfile.TemporaryDirectory(prefix="probe-live-") as tmp:
        work = Path(tmp)
        security, audit = work / "security", work / "audit"
        security.mkdir()
        audit.mkdir()
        audit.chmod(0o777)  # the probe runs as an unprivileged user in the container
        revocations = work / "revocations"
        revocations.mkdir()
        revocations.chmod(0o755)  # read by that user
        allow = {
            "version": 1,
            "audiences": {
                "mcp-probe-notes": {
                    STUDIO: ["read", "write", "delete", "check"],
                    "librechat": ["read", "check"],
                }
            },
        }
        (security / "azp-allowlist.json").write_text(json.dumps(allow))
        (security / "azp-allowlist.json").chmod(0o644)
        calls = work / "calls.json"
        calls.write_text(
            json.dumps(
                {
                    "calls": {
                        "write_note": {"note_id": "n-1", "text": "synthetic note"},
                        "delete_note": {"note_id": "n-1"},
                        "check_access": {
                            "resources": [{"type": "note", "id": "n-1"}],
                            "right": "read",
                        },
                    }
                }
            )
        )
        extra = work / "compose.live.yml"
        extra.write_text(json.dumps(override(project, port, audit, revocations, subnet)))
        env = {
            **os.environ,
            "PROBE_MCP_IMAGE": f"{project}-probe-mcp:live",
            "PROBE_ISSUER": TEST_ISS,
            "PROBE_JWKS_URL": "http://issuer:8080/jwks",
            "PROBE_SECURITY_DIR": str(security),
        }
        compose = [
            "compose",
            "-p",
            project,
            "-f",
            str(ADDON / "docker-compose.yml"),
            "-f",
            str(extra),
        ]
        status = 1
        try:
            docker(*compose, "up", "-d", "--build", "--wait", "--wait-timeout", "120", env=env)
            print("installed: containers healthy")
            status = kit_main(
                [
                    "conformance",
                    "server",
                    str(ADDON / "papaia-app.yaml"),
                    "--id",
                    "probe.notes",
                    "--url",
                    f"http://127.0.0.1:{port}/mcp",
                    "--issuer",
                    f"http://127.0.0.1:{port + 1}",
                    "--azp",
                    STUDIO,
                    "--role",
                    "probe-user",
                    "--calls",
                    str(calls),
                    "--audit-file",
                    str(audit / "audit.jsonl"),
                    "--revocations-dir",
                    str(revocations),
                ]
            )
        finally:
            docker(*compose, "down", "-v", "--rmi", "all", "--remove-orphans", env=env)
            print("uninstalled: docker compose down -v")
        left = residue(project)
        for item in left:
            print(f"residue: {item}", file=sys.stderr)
        print(f"residue check: {len(left)} item(s) left")
        return 0 if status == 0 and not left else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", default="probe-live")
    parser.add_argument("--port", type=int, default=18000)
    parser.add_argument("--subnet")
    args = parser.parse_args()
    return run(args.project, args.port, args.subnet)


if __name__ == "__main__":
    raise SystemExit(main())
