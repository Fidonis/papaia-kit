"""Probe add-on (PLT-49): manifest suite, server suite, setting, event and a clean uninstall."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import shutil
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
import yaml

from papaia_kit.audit import validate_event
from papaia_kit.cli import main as kit_main
from papaia_kit.conformance import SERVER_CHECKS, IssuerTokens, ServerTarget, run_server_suite
from papaia_kit.conformance.manifest import load_manifest
from papaia_kit.correlation import new_correlation_id
from papaia_kit.errors import parse_envelope
from probe_mcp.config import ConfigError, Settings
from probe_mcp.manifest import ManifestError, Probe, load_probe, probe_from_document, render
from probe_mcp.server import ProbeApp
from probe_mcp.sinks import signature
from tests.server_probe import ANNA, TEST_ISS, running_issuer

ADDON = Path(__file__).resolve().parent.parent / "probe-addon"
MANIFEST = ADDON / "papaia-app.yaml"
COMPOSE = ADDON / "docker-compose.yml"
STUDIO = "papaia-studio-gateway"
ME = "papaia-me"
BEN = "kit-ben"
# Generated per run: the tests never carry a fixed key.
SECRET = "whsec_" + base64.b64encode(os.urandom(32)).decode()


@pytest.fixture(scope="module")
def issuer() -> Iterator[str]:
    with running_issuer() as url:
        yield url


def allowlist(audience: str) -> dict[str, Any]:
    return {
        "version": 1,
        "audiences": {
            audience: {
                STUDIO: ["read", "write", "delete", "check"],
                "librechat": ["read", "check"],
                ME: ["read", "write", "delete"],
            }
        },
    }


def revocations_dir(root: Path) -> Path:
    """Stands in for the folder the core mounts; empty until a test publishes a list."""
    folder = root / "revocations"
    folder.mkdir(exist_ok=True)
    return folder


@contextmanager
def running_app(
    issuer: str,
    root: Path,
    *,
    manifest: Path = MANIFEST,
    event_url: str | None = None,
) -> Iterator[ProbeApp]:
    probe = load_probe(manifest)
    security = root / "security"
    security.mkdir(exist_ok=True)
    (security / "azp-allowlist.json").write_text(json.dumps(allowlist(probe.audience)))
    secret_file = None
    if event_url is not None:
        secret_file = security / "event.secret"
        secret_file.write_text(SECRET)
        secret_file.chmod(0o600)
    settings = Settings(
        manifest=manifest,
        data_dir=root / "volume",
        issuer=TEST_ISS,
        jwks_url=f"{issuer}/jwks",
        allowlist=security / "azp-allowlist.json",
        trust="addon",  # type: ignore[arg-type]
        audit_sink=f"file:{root / 'audit.jsonl'}",
        audit_cert=security / "client.crt",
        audit_key=security / "client.key",
        audit_ca=security / "ca.crt",
        event_url=event_url,
        event_secret_file=secret_file,
        host="127.0.0.1",
        port=0,
        revocations_dir=revocations_dir(root),
    )
    app = ProbeApp(settings, probe)
    app.start()
    try:
        yield app
    finally:
        app.stop()


def token(issuer: str, aud: str, *, sub: str = ANNA, azp: str = STUDIO, role: str = "") -> str:
    return IssuerTokens(issuer).token(sub=sub, azp=azp, aud=aud, roles=[role] if role else [])


class Client:
    """Talks MCP and the personal-area API to the probe as one person and client."""

    def __init__(self, app: ProbeApp, issuer: str, *, sub: str = ANNA, azp: str = STUDIO):
        self.app = app
        self.bearer = token(issuer, app.probe.audience, sub=sub, azp=azp, role=app.probe.role)

    def http(
        self, method: str, path: str, body: Any = None, headers: dict[str, str] | None = None
    ) -> tuple[int, Any, dict[str, str]]:
        raw = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(  # noqa: S310 - loopback test server
            self.app.url + path,
            data=raw,
            method=method,
            headers={
                "Authorization": f"Bearer {self.bearer}",
                "Content-Type": "application/json",
                **(headers or {}),
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310
                data = response.read()
                return response.status, json.loads(data) if data else None, dict(response.headers)
        except urllib.error.HTTPError as error:
            data = error.read()
            return error.code, json.loads(data) if data else None, dict(error.headers)

    def call(self, name: str, arguments: Any, cid: str | None = None) -> dict[str, Any]:
        cid = cid or new_correlation_id()
        message = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments, "_meta": {"correlation_id": cid}},
        }
        status, reply, _ = self.http("POST", "/mcp", message, {"X-Papaia-Correlation-Id": cid})
        assert status == 200
        assert isinstance(reply, dict)
        return reply


def audit_rows(root: Path, wait_for: int = 0) -> list[dict[str, Any]]:
    path = root / "audit.jsonl"
    deadline = time.monotonic() + 5
    while True:
        lines = path.read_text().splitlines() if path.exists() else []
        if len(lines) >= wait_for or time.monotonic() > deadline:
            return [json.loads(line) for line in lines]
        time.sleep(0.05)


def suite_target(app: ProbeApp, issuer: str, root: Path) -> ServerTarget:
    return ServerTarget(
        url=app.url + "/mcp",
        entry=app.probe.notes,
        tokens=IssuerTokens(issuer),
        azp=STUDIO,
        roles=(app.probe.role,),
        calls={
            "write_note": {"note_id": "n-1", "text": "synthetic note"},
            "delete_note": {"note_id": "n-1"},
            "check_access": {"resources": [{"type": "note", "id": "n-1"}], "right": "read"},
        },
        audit_file=root / "audit.jsonl",
        audit_wait=3.0,
        manifest=load_manifest(app.settings.manifest),
        revocations_dir=revocations_dir(root),
    )


# -- manifest ---------------------------------------------------------------


def test_manifest_passes_the_manifest_suite_with_its_compose_file() -> None:
    assert kit_main(["conformance", "manifest", str(MANIFEST), "--compose", str(COMPOSE)]) == 0


def test_manifest_declares_read_write_delete_one_event_and_one_setting() -> None:
    probe = load_probe(MANIFEST)
    effects = {op["effect"] for op in probe.operations.values()}
    assert {"read", "write", "delete", "check"} <= effects
    assert probe.event["name"] == "probe.note.deleted"
    assert probe.setting["type"] == "boolean"
    assert probe.me["audience"] == probe.audience
    classes = {c["id"]: c["data_class"] for c in probe.notes["storage"]["categories"]}
    assert classes == {"notes": "internal", "settings": "personal"}
    assert all(op["data_class_max"] == "internal" for op in probe.operations.values())


def test_example_manifest_of_the_contract_is_a_subset_of_the_probe() -> None:
    example = load_manifest(ADDON.parent / "contract" / "examples" / "probe.papaia-app.yaml")
    declared = load_probe(MANIFEST)
    assert example["exposes"][0]["id"] == declared.notes["id"]
    assert {op["name"] for op in example["exposes"][0]["operations"]} <= set(declared.operations)


def test_fresh_id_renders_names_no_module_knows(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rendered = render(load_manifest(MANIFEST), "t3x9")
    target = tmp_path / "papaia-app.yaml"
    target.write_text(yaml.safe_dump(rendered, allow_unicode=True, sort_keys=False))
    probe = load_probe(target)
    assert probe.name == "probe-t3x9"
    assert probe.notes["id"] == "probe-t3x9.notes"
    assert probe.me["id"] == "probe-t3x9.me"
    assert probe.audience == "mcp-probe-t3x9"
    assert probe.role == "probe-t3x9-user"
    assert probe.event["name"] == "probe_t3x9.note.deleted"
    assert rendered["personal_settings"]["endpoint"]["audience"] == "mcp-probe-t3x9"
    # Audience, ids and event follow the rules alone; the core creates only
    # registered roles, so the fresh role fails until the register lists it.
    capsys.readouterr()
    assert kit_main(["conformance", "manifest", str(target), "--compose", str(COMPOSE)]) == 1
    captured = capsys.readouterr()
    out = captured.out + captured.err
    assert "11 checks, 1 failed" in out
    assert "names: exposes/0/roles/0/name: 'probe-t3x9-user' is not a registered role" in out


@pytest.mark.parametrize("probe_id", ["", "T1", "a", "1ab", "a-b", "a" * 17])
def test_fresh_id_is_checked(probe_id: str) -> None:
    with pytest.raises(ManifestError):
        render(load_manifest(MANIFEST), probe_id)


def test_manifest_without_the_setting_is_refused() -> None:
    document = load_manifest(MANIFEST)
    del document["personal_settings"]
    with pytest.raises(ManifestError, match="personal_settings"):
        probe_from_document(document)


def test_settings_refuse_plain_issuer_and_relative_paths(tmp_path: Path) -> None:
    env = {"PROBE_ISSUER": "http://issuer", "PROBE_JWKS_URL": "http://issuer/jwks"}
    with pytest.raises(ConfigError, match="PROBE_ISSUER"):
        Settings.from_env(env)
    env = {
        "PROBE_ISSUER": TEST_ISS,
        "PROBE_JWKS_URL": "http://issuer/jwks",
        "PROBE_AUDIT_SINK": "file:audit.jsonl",
    }
    with pytest.raises(ConfigError, match="absolute"):
        Settings.from_env(env)
    env = {
        "PROBE_ISSUER": TEST_ISS,
        "PROBE_JWKS_URL": "http://issuer/jwks",
        "PROBE_EVENT_URL": "http://flow-link-in:8080/events",
    }
    with pytest.raises(ConfigError, match="go together"):
        Settings.from_env(env)


# -- server suite -------------------------------------------------------------


def test_probe_passes_the_server_suite(issuer: str, tmp_path: Path) -> None:
    with running_app(issuer, tmp_path) as app:
        result = run_server_suite(suite_target(app, issuer, tmp_path))
    assert [(c.name, c.failures) for c in result.failed] == []
    assert {c.name for c in result.cases} == set(SERVER_CHECKS)


def test_probe_under_a_fresh_id_passes_the_server_suite(issuer: str, tmp_path: Path) -> None:
    target = tmp_path / "papaia-app.yaml"
    target.write_text(yaml.safe_dump(render(load_manifest(MANIFEST), "fresh7")))
    with running_app(issuer, tmp_path, manifest=target) as app:
        result = run_server_suite(suite_target(app, issuer, tmp_path))
    assert [(c.name, c.failures) for c in result.failed] == []
    assert {c.group for c in result.cases} == {"probe-fresh7.notes"}


def scrape(app: ProbeApp) -> str:
    with urllib.request.urlopen(app.url + "/metrics", timeout=5) as response:  # noqa: S310
        return str(response.read().decode("ascii"))


def test_metrics_report_the_age_of_the_applied_revocation_list(issuer: str, tmp_path: Path) -> None:
    with running_app(issuer, tmp_path) as app:
        assert scrape(app) == ""  # nothing published yet: doctor names the missing gauge
        assert run_server_suite(suite_target(app, issuer, tmp_path)).ok
        assert "\nrevocations_age_seconds " in scrape(app)


def test_the_revocations_folder_is_read_from_the_variable(tmp_path: Path) -> None:
    env = {"PROBE_ISSUER": TEST_ISS, "PROBE_JWKS_URL": "http://issuer/jwks"}
    assert Settings.from_env(env).revocations_dir == Path("/var/lib/papaia-security-state")
    env["PAPAIA_REVOCATIONS_DIR"] = str(tmp_path)
    assert Settings.from_env(env).revocations_dir == tmp_path


def test_tools_list_follows_a_changed_declaration(issuer: str, tmp_path: Path) -> None:
    document = load_manifest(MANIFEST)
    read = next(op for op in document["exposes"][0]["operations"] if op["name"] == "read_note")
    read["effect"] = "write"
    read["resource"] = {"type": "note", "id_field": "note_id"}
    changed = tmp_path / "papaia-app.yaml"
    changed.write_text(yaml.safe_dump(document, allow_unicode=True))
    with running_app(issuer, tmp_path, manifest=changed) as app:
        client = Client(app, issuer)
        client.call("write_note", {"note_id": "n-2", "text": "x"})
        # Now a write: a client released for reading only is refused.
        reader = Client(app, issuer, azp="librechat")
        status, body, _ = reader.http(
            "POST",
            "/mcp",
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "read_note", "arguments": {"note_id": "n-2"}},
            },
        )
    assert status == 403
    assert parse_envelope(body).error_class.value == "forbidden_or_not_found"


# -- notes are per person -------------------------------------------------------


def test_a_person_never_reaches_the_notes_of_another(issuer: str, tmp_path: Path) -> None:
    with running_app(issuer, tmp_path) as app:
        anna, ben = Client(app, issuer), Client(app, issuer, sub=BEN)
        created = anna.call("write_note", {"note_id": "plan", "text": "synthetic"})
        assert created["result"]["structuredContent"] == {"note_id": "plan", "created": True}
        assert anna.call("read_note", {"note_id": "plan"})["result"]["structuredContent"] == {
            "note_id": "plan",
            "text": "synthetic",
        }
        refused = ben.call("read_note", {"note_id": "plan"})
        missing = ben.call("read_note", {"note_id": "nothing"})
        checked = ben.call(
            "check_access", {"resources": [{"type": "note", "id": "plan"}], "right": "read"}
        )
        described = ben.call("describe_access", {})
    assert refused["error"]["data"]["class"] == "forbidden_or_not_found"
    assert refused["error"]["data"].keys() == missing["error"]["data"].keys()
    assert checked["result"]["structuredContent"]["results"][0]["allowed"] is False
    assert described["result"]["structuredContent"]["scopes"][0]["ids_or_pattern"] == []


def test_unknown_fields_and_long_text_are_refused_with_a_denied_row(
    issuer: str, tmp_path: Path
) -> None:
    with running_app(issuer, tmp_path) as app:
        client = Client(app, issuer)
        cid = new_correlation_id()
        extra = client.call("write_note", {"note_id": "a", "text": "x", "owner": BEN}, cid)
        long = client.call("write_note", {"note_id": "a", "text": "x" * 2001})
        bad_id = client.call("read_note", {"note_id": "../a"})
        rows = audit_rows(tmp_path, wait_for=2)
    for reply in (extra, long, bad_id):
        assert reply["error"]["data"]["class"] == "invalid_input"
    (row,) = [r for r in rows if r["correlation_id"] == cid]
    assert row["result"] == "denied"
    assert row["error_code"] == "PK-INPUT-001"


def test_oversized_and_duplicate_key_bodies_are_refused(issuer: str, tmp_path: Path) -> None:
    with running_app(issuer, tmp_path) as app:
        client = Client(app, issuer)
        big = "x" * (64 * 1024 + 1)
        status_big, body_big, _ = client.http("POST", "/mcp", {"pad": big})
        request = urllib.request.Request(  # noqa: S310
            app.url + "/mcp",
            method="POST",
            data=b'{"jsonrpc": "2.0", "jsonrpc": "2.0", "id": 1, "method": "ping"}',
            headers={"Authorization": f"Bearer {client.bearer}"},
        )
        with pytest.raises(urllib.error.HTTPError) as duplicate:
            urllib.request.urlopen(request, timeout=5)  # noqa: S310
        odd = client.http("POST", "/mcp", {"jsonrpc": "2.0", "id": 2, "method": "tööls/é"})
    assert odd[0] == 200
    assert odd[1]["error"]["code"] == -32601  # noqa: PLR2004
    assert status_big == 413
    assert parse_envelope(body_big).error_class.value == "invalid_input"
    assert duplicate.value.code == 400


def test_every_write_and_delete_writes_one_valid_audit_row_without_content(
    issuer: str, tmp_path: Path
) -> None:
    with running_app(issuer, tmp_path) as app:
        client = Client(app, issuer)
        write, delete = new_correlation_id(), new_correlation_id()
        client.call("write_note", {"note_id": "n-9", "text": "secret-looking text"}, write)
        client.call("delete_note", {"note_id": "n-9"}, delete)
        client.call("read_note", {"note_id": "n-1"})
        rows = audit_rows(tmp_path, wait_for=2)
    raw = (tmp_path / "audit.jsonl").read_text()
    assert "secret-looking text" not in raw
    assert client.bearer not in raw
    for cid, operation, effect in (
        (write, "write_note", "write"),
        (delete, "delete_note", "delete"),
    ):
        (row,) = [r for r in rows if r["correlation_id"] == cid]
        validate_event(row, stage="submission")
        assert (row["operation"], row["effect"], row["result"]) == (operation, effect, "allowed")
        assert row["catalog_id"] == "probe.notes"
        assert row["object_ref"] == {"type": "note", "id": "n-9"}
    assert all(r["operation"] != "read_note" for r in rows)


# -- personal setting -------------------------------------------------------


def test_personal_setting_round_trip(issuer: str, tmp_path: Path) -> None:
    with running_app(issuer, tmp_path) as app:
        me = Client(app, issuer, azp=ME)
        status, first, _ = me.http("GET", "/api/me/settings")
        assert status == 200
        group = first["groups"]["notes"]
        assert group["values"] == {"announce_deletions": True}
        etag = group["etag"]
        no_match = me.http("PUT", "/api/me/settings/notes", {"announce_deletions": False})
        unknown = me.http(
            "PUT",
            "/api/me/settings/notes",
            {"announce_deletions": False, "colour": "red"},
            {"If-Match": etag},
        )
        wrong = me.http(
            "PUT", "/api/me/settings/notes", {"announce_deletions": "no"}, {"If-Match": etag}
        )
        saved = me.http(
            "PUT", "/api/me/settings/notes", {"announce_deletions": False}, {"If-Match": etag}
        )
        stale = me.http(
            "PUT", "/api/me/settings/notes", {"announce_deletions": True}, {"If-Match": etag}
        )
        status, after, headers = me.http("GET", "/api/me/settings")
        rows = audit_rows(tmp_path, wait_for=1)
    assert no_match[:2] == (428, {"code": "precondition_required"})
    assert unknown[0] == 422
    assert unknown[1]["errors"] == [{"pointer": "/colour", "code": "unknown_key"}]
    assert wrong[1]["errors"] == [{"pointer": "/announce_deletions", "code": "wrong_type"}]
    assert saved[0] == 200
    assert saved[1]["values"] == {"announce_deletions": False}
    assert saved[1]["etag"] != etag
    assert stale[0] == 412
    assert stale[1] == {"code": "stale", "etag": saved[1]["etag"]}
    assert after["groups"]["notes"]["values"] == {"announce_deletions": False}
    assert headers["Cache-Control"] == "no-store"
    (row,) = [r for r in rows if r["operation"] == "settings_write"]
    assert (row["catalog_id"], row["effect"], row["azp"]) == ("probe.me", "write", ME)
    assert "announce_deletions" not in json.dumps(row)


def test_personal_area_api_refuses_clients_that_are_not_released(
    issuer: str, tmp_path: Path
) -> None:
    with running_app(issuer, tmp_path) as app:
        foreign = Client(app, issuer, azp="papaia-kit-testclient")
        status, body, _ = foreign.http("GET", "/api/me/settings")
        reader = Client(app, issuer, azp="librechat")
        write_status, write_body, _ = reader.http(
            "PUT", "/api/me/settings/notes", {"announce_deletions": False}, {"If-Match": '"s-0"'}
        )
        unknown_status, _, _ = reader.http("GET", "/api/me/elsewhere")
    assert status == 401
    assert body["contract_code"] == "unauthorized"
    assert parse_envelope(body).error_class.value == "unauthenticated"
    assert write_status == 403
    assert write_body["contract_code"] == "forbidden"
    assert unknown_status == 404


def test_export_summary_and_erasure_cover_only_the_person(issuer: str, tmp_path: Path) -> None:
    with running_app(issuer, tmp_path) as app:
        anna, ben = Client(app, issuer), Client(app, issuer, sub=BEN)
        anna.call("write_note", {"note_id": "a-1", "text": "synthetic a"})
        ben.call("write_note", {"note_id": "b-1", "text": "synthetic b"})
        me = Client(app, issuer, azp=ME)
        _, summary, _ = me.http("GET", "/api/me/data/summary")
        _, export, _ = me.http("GET", "/api/me/data/export")
        status, receipt, _ = me.http("DELETE", "/api/me/data")
        _, after, _ = me.http("GET", "/api/me/data/export")
        ben_read = ben.call("read_note", {"note_id": "b-1"})
        rows = audit_rows(tmp_path, wait_for=3)
    assert summary["categories"][0] == {
        "id": "notes",
        "title": {"de": "Notizen", "en": "Notes"},
        "count": 1,
        "data_class": "internal",
    }
    assert export["format"] == "papaia.probe-export/1"
    assert export["notes"] == [{"note_id": "a-1", "text": "synthetic a"}]
    assert status == 200
    assert set(receipt) == {"receipt_id"}
    assert after["notes"] == []
    assert "result" in ben_read
    (row,) = [r for r in rows if r["operation"] == "data_erase"]
    assert (row["effect"], row["sub"]) == ("delete", ANNA)


def test_export_follows_its_declared_schema(issuer: str, tmp_path: Path) -> None:
    from jsonschema import Draft202012Validator  # noqa: PLC0415

    schema = json.loads((ADDON / "schemas" / "probe-export-1.json").read_text())
    Draft202012Validator.check_schema(schema)
    with running_app(issuer, tmp_path) as app:
        Client(app, issuer).call("write_note", {"note_id": "e-1", "text": "synthetic"})
        _, export, _ = Client(app, issuer, azp=ME).http("GET", "/api/me/data/export")
    assert list(Draft202012Validator(schema).iter_errors(export)) == []


# -- event -------------------------------------------------------------------------


@contextmanager
def event_receiver() -> Iterator[tuple[str, list[tuple[dict[str, str], bytes]]]]:
    received: list[tuple[dict[str, str], bytes]] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_POST(self) -> None:  # noqa: N802
            body = self.rfile.read(int(self.headers["Content-Length"]))
            received.append(({k.lower(): v for k, v in self.headers.items()}, body))
            self.send_response(204)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        host, port = server.server_address[:2]
        yield f"http://{host!s}:{port}/events", received
    finally:
        server.shutdown()
        server.server_close()


def wait_for(received: list[Any], count: int) -> None:
    deadline = time.monotonic() + 5
    while len(received) < count and time.monotonic() < deadline:
        time.sleep(0.05)


def test_delete_sends_the_signed_event_unless_the_person_turned_it_off(
    issuer: str, tmp_path: Path
) -> None:
    with event_receiver() as (url, received), running_app(issuer, tmp_path, event_url=url) as app:
        anna = Client(app, issuer)
        anna.call("write_note", {"note_id": "gone", "text": "synthetic"})
        anna.call("delete_note", {"note_id": "gone"})
        anna.call("delete_note", {"note_id": "never-there"})
        wait_for(received, 1)
        me = Client(app, issuer, azp=ME)
        _, current, _ = me.http("GET", "/api/me/settings")
        me.http(
            "PUT",
            "/api/me/settings/notes",
            {"announce_deletions": False},
            {"If-Match": current["groups"]["notes"]["etag"]},
        )
        anna.call("write_note", {"note_id": "quiet", "text": "synthetic"})
        anna.call("delete_note", {"note_id": "quiet"})
        time.sleep(1.0)
        probe: Probe = app.probe
    assert len(received) == 1
    headers, body = received[0]
    key = base64.b64decode(SECRET.removeprefix("whsec_"))
    expected = signature(
        key, headers["webhook-id"], int(headers["webhook-timestamp"]), body.decode()
    )
    assert hmac.compare_digest(headers["webhook-signature"], expected)
    assert abs(int(headers["webhook-timestamp"]) - time.time()) < 300  # noqa: PLR2004
    event = json.loads(body)
    assert event["type"] == probe.event["name"]
    assert event["data"] == {"note_id": "gone"}
    assert "synthetic" not in body.decode()
    assert hashlib.sha256(body).hexdigest()  # body is bytes as sent


def test_event_secret_must_not_be_readable_by_others(issuer: str, tmp_path: Path) -> None:
    from probe_mcp.sinks import read_secret  # noqa: PLC0415

    secret = tmp_path / "event.secret"
    secret.write_text(SECRET)
    secret.chmod(0o644)
    with pytest.raises(ValueError, match="not readable by others"):
        read_secret(secret)
    secret.chmod(0o600)
    assert len(read_secret(secret)) >= 24  # noqa: PLR2004


# -- install and uninstall ------------------------------------------------------------


def test_the_probe_keeps_state_only_on_its_volume(issuer: str, tmp_path: Path) -> None:
    root = tmp_path / "stack"
    root.mkdir()
    before = set(os.listdir(tmp_path))
    with running_app(issuer, root) as app:
        Client(app, issuer).call("write_note", {"note_id": "n-1", "text": "synthetic"})
        database = app.settings.database
    created = {p.relative_to(root).as_posix() for p in root.rglob("*")}
    assert created <= {
        "security",
        "security/azp-allowlist.json",
        "revocations",  # the test's stand-in for the core's mount, left empty
        "audit.jsonl",
        "volume",
        *(f"volume/{p.name}" for p in database.parent.iterdir()),
    }
    assert oct(database.parent.stat().st_mode & 0o777) == "0o700"
    assert oct(database.stat().st_mode & 0o777) == "0o600"
    # Uninstall: removing the volume removes every note, setting and outbox row.
    shutil.rmtree(root / "volume")
    with running_app(issuer, root) as app:
        reply = Client(app, issuer).call("read_note", {"note_id": "n-1"})
    assert reply["error"]["data"]["class"] == "forbidden_or_not_found"
    assert set(os.listdir(tmp_path)) == before
