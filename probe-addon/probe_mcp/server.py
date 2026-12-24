"""HTTP front of the probe: MCP (JSON-RPC over POST), the personal-area API, ``/healthz``
and ``/metrics``.

Every request except ``/healthz`` and ``/metrics`` runs the kit check chain
first; the person is taken from the verified token only. Inputs are checked against the declared
schemas before anything else happens, and unknown fields are refused.
"""

from __future__ import annotations

import json
import logging
import posixpath
import re
import threading
import urllib.request
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from jsonschema import Draft202012Validator

from papaia_kit.audit import AuditEventError
from papaia_kit.authz import (
    AuthzDenied,
    AzpAllowList,
    CheckChain,
    Effect,
    JwksCache,
    Principal,
    Request,
    RevocationLoader,
    ServerConfig,
    bearer_token,
)
from papaia_kit.correlation import correlation_id_from_headers, is_valid_correlation_id
from papaia_kit.errors import ErrorEnvelope, build_envelope
from probe_mcp import __version__
from probe_mcp.config import Settings
from probe_mcp.manifest import Probe
from probe_mcp.sinks import EventSender, audit_transport, read_secret
from probe_mcp.store import Store, Transaction

_log = logging.getLogger("probe_mcp")

MAX_BODY = 64 * 1024
MAX_JWKS = 256 * 1024
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26")
JSONRPC_KEYS = frozenset({"jsonrpc", "id", "method", "params"})
# Operation names the check chain accepts; any other method name is recorded as "unknown".
OPERATION_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
WRITE_EFFECTS = frozenset({Effect.WRITE, Effect.SEND, Effect.DELETE})
# Contract codes of the personal-settings API (contract version 1, section 3.4).
CONTRACT_CODES = {401: "unauthorized", 403: "forbidden", 404: "unknown_group"}


class ToolError(Exception):
    """A refused tool call; ``code`` is a kit error code, never a value."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class HttpError(Exception):
    def __init__(self, status: int, body: Mapping[str, Any]) -> None:
        super().__init__(status)
        self.status = status
        self.body = body


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _reject_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _reject_constant(name: str) -> Any:
    raise ValueError("non-standard JSON constant")


def parse_json(raw: bytes) -> Any:
    return json.loads(
        raw.decode("utf-8"), object_pairs_hook=_reject_duplicates, parse_constant=_reject_constant
    )


def _fetch_jwks(url: str) -> Callable[[], object]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def fetch() -> object:
        with opener.open(url, timeout=5) as response:
            raw = response.read(MAX_JWKS + 1)
        if len(raw) > MAX_JWKS:
            raise ValueError("JWKS answer too large")
        return parse_json(raw)

    return fetch


class ProbeApp:
    """The probe server; ``start()`` serves until ``stop()``."""

    def __init__(self, settings: Settings, probe: Probe) -> None:
        self.settings = settings
        self.probe = probe
        self.store = Store(settings.database, audit_transport(settings))
        self.allowlist = AzpAllowList.from_file(settings.allowlist)
        self.writer_name = f"{probe.name}/probe-mcp"
        config = ServerConfig(
            audience=probe.audience,
            issuer=settings.issuer,
            trust=settings.trust,
            writer=self.writer_name,
            allowlist=self.allowlist,
        )
        # The core mounts the revocation list (step 5); while the folder holds
        # none, the step is skipped and /metrics reports no age.
        self.chain = CheckChain(
            config,
            JwksCache(_fetch_jwks(settings.jwks_url)),
            audit=self._audit_rejection,
            revocations=RevocationLoader(settings.revocations_dir).current,
            lang="en",
        )
        self.inputs = {
            name: Draft202012Validator(op["input_schema"]) for name, op in probe.operations.items()
        }
        self.event_payload = Draft202012Validator(probe.event["payload_schema"])
        self.events: EventSender | None = None
        if settings.event_url is not None and settings.event_secret_file is not None:
            key = read_secret(settings.event_secret_file)
            self.events = EventSender(self.store, settings.event_url, key)
        self.unrecorded_rejections = 0
        self.httpd = ThreadingHTTPServer((settings.host, settings.port), _handler(self))
        self.httpd.daemon_threads = True
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    @property
    def url(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"http://{host!s}:{port}"

    def start(self) -> None:
        loops: list[Callable[[threading.Event], None]] = [self.store.writer.run]
        if self.events is not None:
            loops.append(self.events.run)
        for loop in loops:
            thread = threading.Thread(target=loop, args=(self._stop,), daemon=True)
            thread.start()
            self._threads.append(thread)
        serving = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        serving.start()
        self._threads.append(serving)

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=5)
        self.store.writer.deliver_once()  # flush what is left before the volume goes

    # -- audit -------------------------------------------------------------

    def _audit_rejection(self, row: dict[str, Any]) -> None:
        try:
            with self.store.transaction() as tx:
                tx.audit(row)
        except AuditEventError:
            # A rejection before the identity is known (no or a forged token) has
            # null identity fields, which papaia.audit/1 does not admit yet.
            self.unrecorded_rejections += 1
            _log.warning(
                "rejection without identity not recorded (error_code %s)", row.get("error_code")
            )

    def row(
        self,
        principal: Principal,
        catalog_id: str,
        operation: str,
        effect: str,
        cid: str,
        *,
        result: str = "allowed",
        error_code: str | None = None,
        object_id: str | None = None,
    ) -> dict[str, Any]:
        row: dict[str, Any] = {
            "format": "papaia.audit/1",
            "time": _now(),
            "writer": self.writer_name,
            "result": result,
            "event": "operation",
            **principal.audit_fields(),
            "correlation_id": cid,
            "catalog_id": catalog_id,
            "operation": operation,
            "effect": effect,
        }
        if object_id is not None:
            row["object_ref"] = {"type": "note", "id": object_id}
        if error_code is not None:
            row["error_code"] = error_code
        return row

    # -- authorization -----------------------------------------------------

    def authorize(
        self, headers: Mapping[str, str], catalog_id: str, operation: str, effect: Effect
    ) -> Principal:
        token = bearer_token(headers.get("Authorization")) or ""
        return self.chain.check(
            token,
            Request(
                catalog_id=catalog_id,
                operation=operation,
                effect=effect,
                roles=frozenset({self.probe.role}),
                correlation_id=correlation_id_from_headers(headers),
            ),
        )

    def released(self, principal: Principal) -> frozenset[Effect]:
        return self.allowlist.effects(self.probe.audience, principal.azp) or frozenset()

    # -- MCP ---------------------------------------------------------------

    def mcp(self, headers: Mapping[str, str], message: Any) -> tuple[int, Any]:
        if not isinstance(message, dict) or not set(message) <= JSONRPC_KEYS:
            raise HttpError(400, self._envelope("PK-INPUT-001", headers).to_dict())
        method = message.get("method")
        params = message.get("params") or {}
        if (
            message.get("jsonrpc") != "2.0"
            or not isinstance(method, str)
            or not isinstance(params, dict)
        ):
            raise HttpError(400, self._envelope("PK-INPUT-001", headers).to_dict())
        name = params.get("name") if method == "tools/call" else None
        operation = self.probe.operations.get(name) if isinstance(name, str) else None
        if operation is not None:
            op_name, effect = str(operation["name"]), Effect(operation["effect"])
        else:
            op_name = method.replace("/", "_")
            op_name = op_name if OPERATION_NAME.fullmatch(op_name) else "unknown"
            effect = Effect.READ
        principal = self.authorize(headers, self.probe.notes["id"], op_name, effect)
        if "id" not in message:
            return 202, None
        reply: dict[str, Any] = {"jsonrpc": "2.0", "id": message["id"]}
        if method == "initialize":
            asked = params.get("protocolVersion")
            version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
            reply["result"] = {
                "protocolVersion": version,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": self.probe.name, "version": __version__},
            }
        elif method == "ping":
            reply["result"] = {}
        elif method == "tools/list":
            reply["result"] = {"tools": self.tools()}
        elif method == "tools/call":
            reply.update(self._tool_reply(principal, operation, params))
        else:
            reply["error"] = {"code": -32601, "message": "method not found"}
        return 200, reply

    def tools(self) -> list[dict[str, Any]]:
        return [
            {
                "name": op["name"],
                "title": op["title"].get("en") or op["title"]["de"],
                "description": op["title"].get("en") or op["title"]["de"],
                "inputSchema": op["input_schema"],
                "outputSchema": op["output_schema"],
            }
            for op in self.probe.operations.values()
        ]

    def _tool_reply(
        self, principal: Principal, operation: dict[str, Any] | None, params: Mapping[str, Any]
    ) -> dict[str, Any]:
        meta = params.get("_meta")
        cid = meta.get("correlation_id") if isinstance(meta, dict) else None
        cid = cid if is_valid_correlation_id(cid) else principal.correlation_id
        try:
            if operation is None:
                raise ToolError("PK-CONTRACT-001")  # not declared: never runs
            payload = self.call_tool(principal, operation, params.get("arguments"), cid)
        except ToolError as error:
            envelope = build_envelope(error.code, correlation_id=cid, lang="en")
            return {
                "error": {"code": -32602, "message": envelope.message, "data": envelope.to_dict()}
            }
        return {
            "result": {
                "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
                "structuredContent": payload,
            }
        }

    def call_tool(
        self, principal: Principal, operation: dict[str, Any], arguments: object, cid: str
    ) -> dict[str, Any]:
        name = str(operation["name"])
        effect = Effect(operation["effect"])
        if not isinstance(arguments, dict) or any(self.inputs[name].iter_errors(arguments)):
            if effect in WRITE_EFFECTS:
                with self.store.transaction() as tx:
                    tx.audit(
                        self.row(
                            principal,
                            self.probe.notes["id"],
                            name,
                            effect,
                            cid,
                            result="denied",
                            error_code="PK-INPUT-001",
                        )
                    )
            raise ToolError("PK-INPUT-001")
        handler = getattr(self, f"_op_{name}", None)
        if handler is None:
            raise ToolError("PK-CONTRACT-001")
        with self.store.transaction() as tx:
            result: dict[str, Any] = handler(tx, principal, arguments, cid)
            return result

    def _audit_effect(
        self, tx: Transaction, principal: Principal, name: str, cid: str, note_id: str
    ) -> None:
        effect = self.probe.operations[name]["effect"]
        tx.audit(self.row(principal, self.probe.notes["id"], name, effect, cid, object_id=note_id))

    def _op_read_note(
        self, tx: Transaction, principal: Principal, args: dict[str, Any], cid: str
    ) -> dict[str, Any]:
        text = tx.note(principal.sub, args["note_id"])
        if text is None:
            raise ToolError("PK-ACCESS-001")
        return {"note_id": args["note_id"], "text": text}

    def _op_write_note(
        self, tx: Transaction, principal: Principal, args: dict[str, Any], cid: str
    ) -> dict[str, Any]:
        created = tx.put_note(principal.sub, args["note_id"], args["text"])
        self._audit_effect(tx, principal, "write_note", cid, args["note_id"])
        return {"note_id": args["note_id"], "created": created}

    def _op_delete_note(
        self, tx: Transaction, principal: Principal, args: dict[str, Any], cid: str
    ) -> dict[str, Any]:
        note_id = args["note_id"]
        deleted = tx.delete_note(principal.sub, note_id)
        announce, _ = tx.setting(principal.sub, bool(self.probe.setting["default"]))
        if deleted and announce and self.events is not None:
            data = {"note_id": note_id}
            if any(self.event_payload.iter_errors(data)):
                raise ToolError("PK-INTERNAL-001")
            event = self.probe.event
            tx.queue_event(
                {
                    "type": event["name"],
                    "version": event["version"],
                    "timestamp": _now(),
                    "data": data,
                }
            )
        self._audit_effect(tx, principal, "delete_note", cid, note_id)
        return {"note_id": note_id, "deleted": deleted}

    def _op_describe_access(
        self, tx: Transaction, principal: Principal, args: dict[str, Any], cid: str
    ) -> dict[str, Any]:
        released = self.released(principal)
        rights = [e.value for e in (Effect.READ, Effect.WRITE, Effect.DELETE) if e in released]
        scope = {
            "resource_type": "note",
            "ids_or_pattern": tx.note_ids(principal.sub),
            "rights": rights,
        }
        return {"scopes": [scope] if rights else [], "as_of": _now()[:19] + "Z"}

    def _op_check_access(
        self, tx: Transaction, principal: Principal, args: dict[str, Any], cid: str
    ) -> dict[str, Any]:
        right_released = Effect(args["right"]) in self.released(principal)
        owned = set(tx.note_ids(principal.sub))
        return {
            "results": [
                {
                    "type": item["type"],
                    "id": item["id"],
                    "allowed": right_released and item["id"] in owned,
                }
                for item in args["resources"]
            ]
        }

    # -- personal area -----------------------------------------------------

    def me(self, method: str, path: str, headers: Mapping[str, str], body: bytes) -> Any:
        base = str(self.probe.me["address"]["path"])
        group = str(self.probe.group["id"])
        summary, export = self.probe.data_path("summary"), self.probe.data_path("export")
        routes: dict[tuple[str, str], tuple[str, Effect]] = {
            ("GET", base): ("settings_read", Effect.READ),
            ("PUT", f"{base}/{group}"): ("settings_write", Effect.WRITE),
            ("GET", summary): ("data_summary", Effect.READ),
            ("GET", export): ("data_export", Effect.READ),
            ("DELETE", posixpath.dirname(summary)): ("data_erase", Effect.DELETE),
        }
        route = routes.get((method, path))
        if route is None:
            raise HttpError(404, {"code": "unknown_group"})
        operation, effect = route
        try:
            principal = self.authorize(headers, self.probe.me["id"], operation, effect)
        except AuthzDenied as denied:
            raise HttpError(denied.status, self._me_denied(denied.envelope)) from None
        handler = getattr(self, f"_me_{operation}")
        return handler(principal, headers, body)

    def _me_denied(self, envelope: ErrorEnvelope) -> dict[str, Any]:
        body = envelope.to_dict()
        body["contract_code"] = CONTRACT_CODES.get(envelope.status, "forbidden")
        return body

    def _group_view(self, value: bool, version: int) -> dict[str, Any]:
        return {"etag": f'"s-{version}"', "values": {self.probe.setting["key"]: value}}

    def _me_settings_read(self, principal: Principal, headers: object, body: bytes) -> Any:
        with self.store.transaction() as tx:
            value, version = tx.setting(principal.sub, bool(self.probe.setting["default"]))
        return {
            "contract": 1,
            "module": self.probe.name,
            "groups": {self.probe.group["id"]: self._group_view(value, version)},
        }

    def _me_settings_write(
        self, principal: Principal, headers: Mapping[str, str], body: bytes
    ) -> Any:
        key = str(self.probe.setting["key"])
        if_match = headers.get("If-Match")
        if not if_match:
            raise HttpError(428, {"code": "precondition_required"})
        try:
            values = parse_json(body)
        except ValueError:
            raise HttpError(400, {"code": "malformed_request"}) from None
        if not isinstance(values, dict):
            raise HttpError(400, {"code": "malformed_request"})
        errors = [{"pointer": f"/{k}", "code": "unknown_key"} for k in sorted(values) if k != key]
        if key not in values:
            errors.append({"pointer": f"/{key}", "code": "required"})
        elif not isinstance(values[key], bool):
            errors.append({"pointer": f"/{key}", "code": "wrong_type"})
        if errors:
            raise HttpError(422, {"code": "invalid", "errors": errors})
        cid = principal.correlation_id
        with self.store.transaction() as tx:
            _, version = tx.setting(principal.sub, bool(self.probe.setting["default"]))
            current = f'"s-{version}"'
            if if_match != current:
                raise HttpError(412, {"code": "stale", "etag": current})
            tx.put_setting(principal.sub, values[key], version + 1)
            tx.audit(self.row(principal, self.probe.me["id"], "settings_write", "write", cid))
        return self._group_view(values[key], version + 1)

    def _me_data_summary(self, principal: Principal, headers: object, body: bytes) -> Any:
        with self.store.transaction() as tx:
            notes = len(tx.note_ids(principal.sub))
            _, version = tx.setting(principal.sub, False)
        categories = {c["id"]: c for c in self.probe.notes["storage"]["categories"]}
        return {
            "contract": 1,
            "erasure": self.probe.personal["data"]["erasure"],
            "categories": [
                {
                    "id": "notes",
                    "title": categories["notes"]["title"],
                    "count": notes,
                    "data_class": categories["notes"]["data_class"],
                },
                {
                    "id": "settings",
                    "title": categories["settings"]["title"],
                    "count": 1 if version else 0,
                    "data_class": categories["settings"]["data_class"],
                },
            ],
        }

    def _me_data_export(self, principal: Principal, headers: object, body: bytes) -> Any:
        with self.store.transaction() as tx:
            notes = tx.notes(principal.sub)
            value, _ = tx.setting(principal.sub, bool(self.probe.setting["default"]))
        return {
            "format": self.probe.notes["export"]["exit"]["format"],
            "module": self.probe.name,
            "generated_at": _now(),
            "notes": notes,
            "settings": {self.probe.setting["key"]: value},
        }

    def _me_data_erase(self, principal: Principal, headers: object, body: bytes) -> Any:
        with self.store.transaction() as tx:
            tx.erase_person(principal.sub)
            tx.audit(
                self.row(
                    principal, self.probe.me["id"], "data_erase", "delete", principal.correlation_id
                )
            )
        return {"receipt_id": principal.correlation_id}

    def _envelope(self, code: str, headers: Mapping[str, str]) -> ErrorEnvelope:
        return build_envelope(code, correlation_id=correlation_id_from_headers(headers), lang="en")


def _handler(app: ProbeApp) -> type[BaseHTTPRequestHandler]:
    mcp_path = str(app.probe.notes["address"]["path"])

    class Handler(BaseHTTPRequestHandler):
        server_version = "probe-mcp"
        sys_version = ""

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return  # request lines carry paths and ids only, but the probe logs nothing

        def _send(self, status: int, body: Any, content_type: str = "application/json") -> None:
            raw = b"" if body is None else json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Cache-Control", "no-store")
            if body is not None:
                self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            if isinstance(body, dict) and isinstance(body.get("etag"), str):
                self.send_header("ETag", body["etag"])
            self.end_headers()
            self.wfile.write(raw)

        def _metrics(self) -> None:
            raw = app.chain.revocation_status().metrics().encode("ascii")
            self.send_response(200)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _headers(self) -> dict[str, str]:
            """Headers by canonical name; a repeated header counts as absent (ambiguous)."""
            seen: dict[str, list[str]] = {}
            for key, value in self.headers.items():
                seen.setdefault(key.title(), []).append(value)
            return {key: values[0] for key, values in seen.items() if len(set(values)) == 1}

        def _body(self) -> bytes:
            length = self.headers.get("Content-Length", "0")
            if not length.isdigit() or int(length) > MAX_BODY:
                raise HttpError(413, app._envelope("PK-INPUT-001", self._headers()).to_dict())
            return self.rfile.read(int(length))

        def _dispatch(self, method: str) -> None:
            path = self.path.split("?", 1)[0]
            headers = self._headers()
            try:
                if method == "GET" and path == "/healthz":
                    self._send(200, {"status": "ok"})
                    return
                if method == "GET" and path == "/metrics":
                    self._metrics()
                    return
                body = self._body()
                if method == "POST" and path == mcp_path:
                    self._mcp(headers, body)
                    return
                self._send(200, app.me(method, path, headers, body))
            except HttpError as problem:
                kind = "application/problem+json" if "class" in problem.body else None
                self._send(problem.status, problem.body, kind or "application/json")
            except Exception as error:
                _log.error("request failed: %s", type(error).__name__)
                envelope = app._envelope("PK-INTERNAL-001", headers)
                self._send(500, envelope.to_dict(), "application/problem+json")

        def _mcp(self, headers: Mapping[str, str], body: bytes) -> None:
            try:
                message = parse_json(body)
            except ValueError:
                raise HttpError(400, app._envelope("PK-INPUT-001", headers).to_dict()) from None
            try:
                status, reply = app.mcp(headers, message)
            except AuthzDenied as denied:
                self._send(denied.status, denied.envelope.to_dict(), "application/problem+json")
                return
            self._send(status, reply)

        def do_GET(self) -> None:  # noqa: N802 - http.server naming
            self._dispatch("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._dispatch("POST")

        def do_PUT(self) -> None:  # noqa: N802
            self._dispatch("PUT")

        def do_DELETE(self) -> None:  # noqa: N802
            self._dispatch("DELETE")

    return Handler
