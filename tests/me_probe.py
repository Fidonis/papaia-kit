"""Reference personal-area module API (contract version 2) for the me-v2 suite tests.

It serves the declaration ``tests/fixtures/me/probe.personal-settings.yaml`` over
HTTP under ``/api/me``: reading all groups, replacing a settings group,
``delete_all`` of the collection, deleting the data category ``notes`` and the
export. Tokens of the kit test issuer are verified (signature, issuer, audience,
``azp``); ``auth_time`` decides the fresh sign-in. Each fault breaks exactly one
rule of the suite.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.request
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import jwt
import yaml

from tests.server_probe import TEST_ISS

DECLARATION_FILE = Path(__file__).parent / "fixtures" / "me" / "probe.personal-settings.yaml"
AUDIENCE = "probe-me"
ME_CLIENT = "papaia-me"
BASE = "/api/me"
FRESH_SECONDS = 300


class Fault(StrEnum):
    """One seeded fault per check of the me-v2 suite."""

    ANONYMOUS_READ = "anonymous_read"
    CACHEABLE_READ = "cacheable_read"
    WRITE_WITHOUT_IF_MATCH = "write_without_if_match"
    STALE_WITHOUT_ETAG = "stale_without_etag"
    REPLAY_RUNS_AGAIN = "replay_runs_again"
    UNKNOWN_KEY_ACCEPTED = "unknown_key_accepted"
    NO_FRESH_SIGN_IN = "no_fresh_sign_in"
    NEW_RECEIPT_ON_REPLAY = "new_receipt_on_replay"


def declaration() -> dict[str, Any]:
    document = yaml.safe_load(DECLARATION_FILE.read_text(encoding="utf-8"))
    value: dict[str, Any] = document["personal_settings"]
    return value


class ProblemError(Exception):
    def __init__(self, status: int, code: str, **extra: Any) -> None:
        super().__init__(code)
        self.body: dict[str, Any] = {"status": status, "code": code, **extra}


@dataclass
class Answer:
    status: int
    body: object
    headers: dict[str, str] = field(default_factory=dict)


class MeProbe:
    """The module state of one test person plus the idempotency store."""

    def __init__(self, issuer_url: str, faults: frozenset[Fault] = frozenset()) -> None:
        self.faults = faults
        self.declaration = declaration()
        with urllib.request.urlopen(f"{issuer_url}/jwks", timeout=5) as response:  # noqa: S310
            self._keys = jwt.PyJWKSet.from_dict(json.loads(response.read()))
        self.values: dict[str, dict[str, Any]] = {
            "display": {"detail": "short", "compact": False, "since": "2026-01-01"},
            "security": {"alerts": True},
        }
        self.versions = {"display": 1, "security": 1, "notes": 1}
        self.notes = 3
        self.receipts = 0
        self.operations = 0
        self.writes: list[str] = []
        self._idempotent: dict[tuple[str, str, str], tuple[bytes, Answer]] = {}
        self._lock = threading.Lock()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())

    @property
    def url(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"http://{host!s}:{port}{BASE}"

    # -- helpers -----------------------------------------------------------

    def etag(self, group: str) -> str:
        return f'"{group}-{self.versions[group]}"'

    def _operation(self) -> str:
        self.operations += 1
        return f"op-{self.operations}"

    def _receipt(self) -> str:
        self.receipts += 1
        return f"rcpt-{self.receipts}"

    def claims(self, headers: Mapping[str, str]) -> dict[str, Any]:
        value = headers.get("Authorization", "")
        if not value.startswith("Bearer "):
            raise ProblemError(401, "unauthorized")
        token = value.removeprefix("Bearer ")
        try:
            key = self._keys[jwt.get_unverified_header(token)["kid"]]
            claims: dict[str, Any] = jwt.decode(
                token, key=key, algorithms=["RS256"], audience=AUDIENCE, issuer=TEST_ISS
            )
        except (jwt.PyJWTError, KeyError):
            raise ProblemError(401, "unauthorized") from None
        if claims.get("azp") != ME_CLIENT:
            raise ProblemError(401, "unauthorized")
        return claims

    def fresh(self, claims: Mapping[str, Any]) -> None:
        if Fault.NO_FRESH_SIGN_IN in self.faults:
            return
        auth_time = claims.get("auth_time")
        if not isinstance(auth_time, int) or time.time() - auth_time > FRESH_SECONDS:
            raise ProblemError(403, "step_up_required", max_age=FRESH_SECONDS)

    def _groups(self) -> dict[str, dict[str, Any]]:
        return {group["id"]: group for group in self.declaration["groups"]}

    # -- routes ------------------------------------------------------------

    def read(self) -> Answer:
        groups: dict[str, Any] = {
            group: {"etag": self.etag(group), "values": dict(values)}
            for group, values in self.values.items()
        }
        groups["notes"] = {"etag": self.etag("notes"), "count": self.notes}
        body = {"contract": 2, "module": self.declaration["module"], "groups": groups}
        return Answer(200, body)

    def idempotent(
        self, method: str, path: str, headers: Mapping[str, str], raw: bytes, run: Any
    ) -> Answer:
        key = headers.get("Idempotency-Key")
        if not key:
            raise ProblemError(400, "malformed_request")
        slot = (method, path, key)
        with self._lock:
            known = self._idempotent.get(slot)
            if known is not None:
                if known[0] != raw:
                    raise ProblemError(409, "conflict")
                first = known[1]
                if Fault.REPLAY_RUNS_AGAIN in self.faults and method == "PUT":
                    # Seeded fault: the repeat is applied a second time.
                    self.versions[path.removeprefix(f"{BASE}/")] -= 1
                    again: Answer = run()
                    return again
                receipt = isinstance(first.body, dict) and "receipt_id" in first.body
                if Fault.NEW_RECEIPT_ON_REPLAY in self.faults and receipt:
                    assert isinstance(first.body, dict)
                    return Answer(first.status, {**first.body, "receipt_id": self._receipt()})
                return first
            answer: Answer = run()
            self._idempotent[slot] = (raw, answer)
            return answer

    def replace(self, group: str, headers: Mapping[str, str], body: object) -> Answer:
        spec = self._groups().get(group)
        if spec is None or group not in self.values:
            raise ProblemError(404, "unknown_group")
        if_match = headers.get("If-Match")
        if not if_match and Fault.WRITE_WITHOUT_IF_MATCH not in self.faults:
            raise ProblemError(428, "precondition_required")
        if if_match and if_match != self.etag(group):
            if Fault.STALE_WITHOUT_ETAG in self.faults:
                raise ProblemError(412, "stale")
            raise ProblemError(412, "stale", etag=self.etag(group))
        if not isinstance(body, dict):
            raise ProblemError(400, "malformed_request")
        fields = {f["key"]: f for f in spec["settings"]}
        if errors := self.field_errors(fields, body):
            raise ProblemError(422, "invalid", errors=errors)
        for key, value in body.items():
            if key in fields:
                self.values[group][key] = value
        self.versions[group] += 1
        self.writes.append(f"replace {group}")
        result = {
            "etag": self.etag(group),
            "values": dict(self.values[group]),
            "operation_id": self._operation(),
        }
        return Answer(200, result, {"ETag": self.etag(group)})

    def field_errors(
        self, fields: Mapping[str, Mapping[str, Any]], body: Mapping[str, Any]
    ) -> list[dict[str, str]]:
        errors = []
        for key in body:
            if key not in fields:
                if Fault.UNKNOWN_KEY_ACCEPTED not in self.faults:
                    errors.append({"pointer": f"/{key}", "code": "unknown_key"})
            elif fields[key].get("editable", True) is False:
                errors.append({"pointer": f"/{key}", "code": "read_only"})
        for key, spec_field in fields.items():
            if spec_field.get("editable", True) and key not in body:
                errors.append({"pointer": f"/{key}", "code": "required"})
        return errors

    def delete_all(self, headers: Mapping[str, str]) -> Answer:
        if_match = headers.get("If-Match")
        if not if_match:
            raise ProblemError(428, "precondition_required")
        if if_match != self.etag("notes"):
            raise ProblemError(412, "stale", etag=self.etag("notes"))
        deleted, self.notes = self.notes, 0
        self.versions["notes"] += 1
        self.writes.append("delete_all notes")
        result = {"operation_id": self._operation(), "receipt_id": self._receipt()}
        return Answer(200, {**result, "deleted": deleted})

    def erase(self) -> Answer:
        deleted, self.notes = self.notes, 0
        self.writes.append("erase notes")
        receipt = {"receipt_id": self._receipt(), "operation_id": self._operation()}
        return Answer(200, {**receipt, "mode": "self", "state": "done", "deleted": deleted})

    def export(self) -> Answer:
        return Answer(200, {"settings": self.values, "notes": self.notes})

    def route(self, method: str, path: str, headers: Mapping[str, str], raw: bytes) -> Answer:
        try:
            claims = self.claims(headers)
        except ProblemError:
            if Fault.ANONYMOUS_READ in self.faults and method == "GET" and path == BASE:
                return self.read()
            raise
        if method == "GET" and path == BASE:
            return self.read()
        if method == "GET" and path == self.declaration["data"]["export"]:
            self.fresh(claims)
            return self.export()
        try:
            body = json.loads(raw) if raw else None
        except ValueError:
            raise ProblemError(400, "malformed_request") from None
        groups = self._groups()
        if method == "PUT" and path.startswith(f"{BASE}/"):
            group = path.removeprefix(f"{BASE}/")
            if groups.get(group, {}).get("sensitive"):
                self.fresh(claims)
            return self.idempotent(
                method, path, headers, raw, lambda: self.replace(group, headers, body)
            )
        if method == "POST" and path == f"{BASE}/notes/delete_all":
            self.fresh(claims)
            return self.idempotent(method, path, headers, raw, lambda: self.delete_all(headers))
        if method == "POST" and path == "/api/me/data/notes/erase":
            self.fresh(claims)
            return self.idempotent(method, path, headers, raw, self.erase)
        raise ProblemError(404, "unknown_group")

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        probe = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _answer(self, method: str) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length else b""
                headers = {key: value for key, value in self.headers.items()}
                try:
                    answer = probe.route(method, self.path, headers, raw)
                    content_type = "application/json"
                except ProblemError as problem:
                    answer = Answer(int(problem.body["status"]), problem.body)
                    content_type = "application/problem+json"
                data = json.dumps(answer.body).encode("utf-8")
                self.send_response(answer.status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                # Seeded fault: the successful read of all groups may be cached.
                cacheable = Fault.CACHEABLE_READ in probe.faults and answer.status == 200
                if not (cacheable and method == "GET" and self.path == BASE):
                    self.send_header("Cache-Control", "no-store")
                for name, value in answer.headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:  # noqa: N802 - http.server naming
                self._answer("GET")

            def do_PUT(self) -> None:  # noqa: N802 - http.server naming
                self._answer("PUT")

            def do_POST(self) -> None:  # noqa: N802 - http.server naming
                self._answer("POST")

        return Handler


@contextmanager
def running_me_probe(issuer_url: str, faults: frozenset[Fault] = frozenset()) -> Iterator[MeProbe]:
    probe = MeProbe(issuer_url, faults)
    thread = threading.Thread(target=probe.httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield probe
    finally:
        probe.httpd.shutdown()
        probe.httpd.server_close()


def new_key() -> str:
    return str(uuid.uuid4())
