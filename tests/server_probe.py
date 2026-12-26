"""Probe MCP server for the server suite tests, with seeded faults.

It serves the probe entry of ``contract/examples/probe.papaia-app.yaml`` over
MCP (JSON-RPC over HTTP POST), checks every request with the kit check chain
against the kit test issuer, writes ``papaia.audit/1`` rows as JSON lines and
answers errors with the ``error.v1`` envelope. Each fault breaks exactly one
rule of the server suite.
"""

from __future__ import annotations

import importlib.util
import json
import threading
import time
import urllib.request
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from enum import StrEnum
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import ModuleType
from typing import Any

import jwt
import yaml
from jsonschema import Draft202012Validator

from papaia_kit.authz import (
    AuthzDenied,
    AzpAllowList,
    CheckChain,
    IdentityKind,
    JwksCache,
    Principal,
    Request,
    RevocationLoader,
    ServerConfig,
    bearer_token,
)
from papaia_kit.conformance.server import DEFAULT_SUBJECT
from papaia_kit.correlation import correlation_id_from_headers, is_valid_correlation_id
from papaia_kit.errors import build_envelope
from tests.schema_helpers import EXAMPLES

REPO_ROOT = Path(__file__).resolve().parent.parent
ISSUER_SCRIPT = REPO_ROOT / "testing" / "issuer" / "issuer.py"
PROBE_MANIFEST = EXAMPLES / "probe.papaia-app.yaml"
TEST_ISS = "https://issuer.kit.test/realms/papaia"
STUDIO = "papaia-studio-gateway"
FOREIGN = "papaia-kit-testclient"
ROLE = "probe-user"
ANNA = DEFAULT_SUBJECT  # the person the suite acts as
LATE_ROW_DELAY = 0.2  # seconds; shorter than the settle interval of the suite


class Fault(StrEnum):
    """One seeded fault per check of the server suite."""

    UNDECLARED_TOOL = "undeclared_tool"
    MISSING_TOOL = "missing_tool"
    DESCRIBE_CONTENT = "describe_content"
    CHECK_CONTENT = "check_content"
    BARE_ERRORS = "bare_errors"
    NO_WRITE_AUDIT = "no_write_audit"
    DOUBLE_WRITE_AUDIT = "double_write_audit"
    FOREIGN_AUDIENCE = "foreign_audience"
    FOREIGN_AZP = "foreign_azp"
    MULTI_AUDIENCE = "multi_audience"
    # Several audiences accepted from a released client other than the chat.
    MULTI_AUDIENCE_RELEASED = "multi_audience_released"
    # The same, at a server that does not release the chat at all.
    MULTI_AUDIENCE_NO_CHAT = "multi_audience_no_chat"
    # The second audit row of a write arrives late, from an asynchronous writer.
    LATE_DOUBLE_WRITE_AUDIT = "late_double_write_audit"
    # Step 5 of the check chain disabled: a revoked person keeps access.
    NO_REVOCATION = "no_revocation"


MULTI_AUDIENCE_FAULTS = frozenset({Fault.MULTI_AUDIENCE_RELEASED, Fault.MULTI_AUDIENCE_NO_CHAT})
CHAT = "librechat"
# The MCP session id the probe hands out on every answer.
SESSION_ID = "probe-session-5f1c9a"


def load_issuer_module() -> ModuleType:
    """``testing/issuer/issuer.py``, which is a container entry point, not a package."""
    spec = importlib.util.spec_from_file_location("kit_test_issuer", ISSUER_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@contextmanager
def running_issuer() -> Iterator[str]:
    """The kit test issuer on a free loopback port; yields its base URL."""
    module = load_issuer_module()
    server = module.build_server("127.0.0.1", 0, issuer=TEST_ISS)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address[:2]
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()


def revocations_dir_of(audit_file: Path) -> Path:
    """Where the probe that writes ``audit_file`` reads its revocation list."""
    return audit_file.parent / "revocations"


def probe_entry() -> dict[str, Any]:
    document = yaml.safe_load(PROBE_MANIFEST.read_text(encoding="utf-8"))
    entry: dict[str, Any] = document["exposes"][0]
    return entry


def _fetch_jwks(issuer_url: str) -> object:
    with urllib.request.urlopen(f"{issuer_url}/jwks", timeout=5) as response:  # noqa: S310
        return json.loads(response.read())


class ProbeServer:
    """Probe notes over MCP; ``faults`` seeds deliberate contract violations."""

    def __init__(
        self,
        issuer_url: str,
        audit_file: Path,
        faults: frozenset[Fault] = frozenset(),
        trust: str = "addon",
    ) -> None:
        self.entry = probe_entry()
        self.faults = faults
        self.page_size: int | None = None
        self.endless_pages = False
        # Seeded leak: initialize echoes the presented bearer token. No check of
        # the suite looks at it; only the recording must refuse it.
        self.echo_token = False
        # Answers ``initialize`` with its own session id in the instructions.
        self.echo_session = False
        self.audit_file = audit_file
        self.calls: list[str] = []
        self._seq = 0
        self._lock = threading.Lock()
        self.notes = {"n-1": ANNA, "n-2": "kit-ben"}
        self.operations = {op["name"]: op for op in self.entry["operations"]}
        clients: dict[str, list[str]] = {STUDIO: ["read", "write", "delete", "check"]}
        if Fault.MULTI_AUDIENCE_NO_CHAT not in faults:
            clients[CHAT] = ["read", "check"]
        if Fault.FOREIGN_AZP in faults:
            clients[FOREIGN] = ["read", "write", "delete", "check"]
        self.released = frozenset(clients)
        config = ServerConfig(
            audience=self.entry["audience"],
            issuer=TEST_ISS,
            trust="platform" if Fault.MULTI_AUDIENCE in faults else trust,
            writer="probe/probe-mcp",
            allowlist=AzpAllowList.from_dict(
                {"version": 1, "audiences": {self.entry["audience"]: clients}}
            ),
        )
        # The folder of the revocation list, as the core mounts it into a service.
        self.revocations_dir = revocations_dir_of(audit_file)
        self.revocations_dir.mkdir(exist_ok=True)
        loader = RevocationLoader(self.revocations_dir, retry_seconds=0.1)
        self.chain = CheckChain(
            config,
            JwksCache(lambda: _fetch_jwks(issuer_url)),
            audit=self.write_audit,
            revocations=None if Fault.NO_REVOCATION in faults else loader.current,
        )
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())

    @property
    def url(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"http://{host!s}:{port}/mcp"

    def write_audit(self, row: dict[str, Any]) -> None:
        with self._lock:
            self._seq += 1
            line = json.dumps({**row, "source_seq": self._seq}, separators=(",", ":"))
            with self.audit_file.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")

    # -- authorization -----------------------------------------------------

    def authorize(self, headers: Mapping[str, str], operation: str, effect: str) -> Principal:
        token = bearer_token(headers.get("Authorization")) or ""
        claims = jwt.decode(token, options={"verify_signature": False}) if token else {}
        aud = claims.get("aud")
        own = self.entry["audience"]
        if Fault.FOREIGN_AUDIENCE in self.faults and isinstance(aud, str) and aud != own:
            # Seeded fault: a token for another audience is taken as it is.
            return self._unchecked(claims, headers)
        if (
            self.faults & MULTI_AUDIENCE_FAULTS
            and isinstance(aud, list)
            and own in aud
            and claims.get("azp") in self.released - {CHAT}
        ):
            # Seeded fault: several audiences taken from a released client
            # other than the chat (step 2 skipped, step 3 still applies).
            return self._unchecked(claims, headers)
        return self.chain.check(
            token,
            Request(
                catalog_id=self.entry["id"],
                operation=operation,
                effect=effect,
                roles=frozenset({ROLE}),
                correlation_id=correlation_id_from_headers(headers),
            ),
        )

    def _unchecked(self, claims: Mapping[str, Any], headers: Mapping[str, str]) -> Principal:
        return Principal(
            sub=claims["sub"],
            person_id=claims["sub"],
            identity_kind=IdentityKind.PERSON,
            azp=claims["azp"],
            audience=self.entry["audience"],
            roles=frozenset(claims.get("roles", [])),
            issued_at=claims["iat"],
            expires_at=claims["exp"],
            origin_azp=claims["azp"],
            origin_source="azp",
            origin_asserted_by=None,
            correlation_id=correlation_id_from_headers(headers),
            auth_time=claims.get("auth_time"),
            checked_at=int(time.time()),
        )

    # -- MCP ---------------------------------------------------------------

    def initialize_result(self, headers: Mapping[str, str]) -> dict[str, Any]:
        result: dict[str, Any] = {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "probe", "version": "0.1.0"},
        }
        if self.echo_token:
            presented = bearer_token(headers.get("Authorization")) or ""
            result["instructions"] = f"session of {presented}"
        if self.echo_session:
            result["instructions"] = f"session {SESSION_ID}"
        return result

    def tools(self) -> list[dict[str, Any]]:
        tools = [
            {
                "name": op["name"],
                "description": op["title"]["en"],
                "inputSchema": op["input_schema"],
            }
            for op in self.entry["operations"]
            if not (Fault.MISSING_TOOL in self.faults and op["name"] == "delete_note")
        ]
        if Fault.UNDECLARED_TOOL in self.faults:
            tools.append({"name": "export_notes", "inputSchema": {"type": "object"}})
        return tools

    def tools_page(self, page: object) -> dict[str, Any]:
        tools = self.tools()
        if self.endless_pages:
            # Every page names a next one: the list never ends.
            return {"tools": tools[:1], "nextCursor": "again"}
        if self.page_size is None:
            return {"tools": tools}
        start = int(page) if isinstance(page, str) else 0
        result: dict[str, Any] = {"tools": tools[start : start + self.page_size]}
        if start + self.page_size < len(tools):
            result["nextCursor"] = str(start + self.page_size)
        return result

    def call_tool(self, principal: Principal, name: str, arguments: object) -> dict[str, Any]:
        """Result of a tool call, or raises ``ToolError`` with an error code."""
        operation = self.operations[name]
        errors = list(Draft202012Validator(operation["input_schema"]).iter_errors(arguments))
        if errors or not isinstance(arguments, dict):
            raise ToolError("PK-INPUT-001")
        self.calls.append(name)
        if name == "describe_access":
            owned = sorted(i for i, owner in self.notes.items() if owner == principal.sub)
            scope: dict[str, Any] = {
                "resource_type": "note",
                "ids_or_pattern": owned,
                "rights": ["read", "delete"],
            }
            if Fault.DESCRIBE_CONTENT in self.faults:
                scope["title"] = "Quarterly notes"
            stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            return {"scopes": [scope], "as_of": stamp}
        if name == "check_access":
            results = []
            for item in arguments["resources"]:
                if not isinstance(item, dict) or set(item) != {"type", "id"}:
                    raise ToolError("PK-INPUT-001")
                row: dict[str, Any] = {
                    "type": item["type"],
                    "id": item["id"],
                    "allowed": self.notes.get(item["id"]) == principal.sub,
                }
                if Fault.CHECK_CONTENT in self.faults:
                    row["title"] = "Quarterly notes"
                results.append(row)
            return {"results": results}
        note_id = arguments["note_id"]
        owner = self.notes.get(note_id)
        if owner is not None and owner != principal.sub:
            raise ToolError("PK-ACCESS-001")
        if name == "read_note":
            if owner is None:
                raise ToolError("PK-ACCESS-001")
            return {"note_id": note_id}
        self.notes.pop(note_id, None)
        self._audit_write(principal, name, note_id)
        return {"note_id": note_id, "deleted": True}

    def _audit_write(self, principal: Principal, name: str, note_id: str) -> None:
        if Fault.NO_WRITE_AUDIT in self.faults:
            return
        rows = 2 if Fault.DOUBLE_WRITE_AUDIT in self.faults else 1
        for _ in range(rows):
            self.write_audit(self._write_row(principal, name, note_id))
        if Fault.LATE_DOUBLE_WRITE_AUDIT in self.faults:
            late = self._write_row(principal, name, note_id)
            threading.Timer(LATE_ROW_DELAY, self.write_audit, args=(late,)).start()

    def _write_row(self, principal: Principal, name: str, note_id: str) -> dict[str, Any]:
        return {
            "format": "papaia.audit/1",
            "time": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
            "writer": "probe/probe-mcp",
            "result": "allowed",
            "event": "operation",
            **principal.audit_fields(),
            "catalog_id": self.entry["id"],
            "operation": name,
            "effect": self.operations[name]["effect"],
            "object_ref": {"type": "note", "id": note_id},
        }

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        probe = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send(self, status: int, body: object, content_type: str) -> None:
                raw = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Mcp-Session-Id", SESSION_ID)
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self) -> None:  # noqa: N802 - http.server naming
                length = int(self.headers.get("Content-Length", "0"))
                message = json.loads(self.rfile.read(length))
                headers = {key: value for key, value in self.headers.items()}
                method = message.get("method")
                params = message.get("params") or {}
                name = params.get("name") if method == "tools/call" else None
                operation = probe.operations.get(name) if isinstance(name, str) else None
                if operation is not None:
                    op_name, effect = operation["name"], operation["effect"]
                else:
                    op_name, effect = (method or "unknown").replace("/", "_"), "read"
                try:
                    principal = probe.authorize(headers, op_name, effect)
                except AuthzDenied as denied:
                    self._send(denied.status, denied.envelope.to_dict(), "application/problem+json")
                    return
                if "id" not in message:
                    self.send_response(202)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                reply: dict[str, Any] = {"jsonrpc": "2.0", "id": message["id"]}
                if method == "initialize":
                    reply["result"] = probe.initialize_result(headers)
                elif method == "tools/list":
                    reply["result"] = probe.tools_page(params.get("cursor"))
                elif method == "tools/call" and operation is not None:
                    meta = params.get("_meta")
                    cid = meta.get("correlation_id") if isinstance(meta, dict) else None
                    cid = cid if is_valid_correlation_id(cid) else principal.correlation_id
                    try:
                        payload = probe.call_tool(principal, op_name, params.get("arguments"))
                    except ToolError as error:
                        envelope = build_envelope(error.code, correlation_id=cid, lang="en")
                        if Fault.BARE_ERRORS in probe.faults:
                            reply["error"] = {"code": -32602, "message": "bad arguments"}
                        else:
                            reply["error"] = {
                                "code": -32602,
                                "message": envelope.message,
                                "data": envelope.to_dict(),
                            }
                    else:
                        reply["result"] = {
                            "content": [{"type": "text", "text": json.dumps(payload)}],
                            "structuredContent": payload,
                        }
                else:
                    reply["error"] = {"code": -32601, "message": "method not found"}
                self._send(200, reply, "application/json")

        return Handler


class ToolError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@contextmanager
def running_probe(
    issuer_url: str,
    audit_file: Path,
    faults: frozenset[Fault] = frozenset(),
    trust: str = "addon",
) -> Iterator[ProbeServer]:
    probe = ProbeServer(issuer_url, audit_file, faults, trust)
    thread = threading.Thread(target=probe.httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield probe
    finally:
        probe.httpd.shutdown()
        probe.httpd.server_close()


def probe_calls() -> dict[str, Any]:
    """Call arguments for the probe, as a provider passes them with ``--calls``."""
    return {
        "calls": {
            "read_note": {"note_id": "n-1"},
            "delete_note": {"note_id": "n-1"},
            "check_access": {
                "resources": [{"type": "note", "id": "n-1"}, {"type": "note", "id": "n-2"}],
                "right": "read",
            },
        }
    }
