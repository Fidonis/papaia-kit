"""Server suite with ``--record``: the run against the probe as a provider recording."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from papaia_kit import __version__
from papaia_kit.cli import main
from papaia_kit.conformance import (
    RECORDING_CHECK,
    RECORDING_FORMAT,
    SERVER_CHECKS,
    IssuerTokens,
    Provider,
    RecordingError,
    ServerSuiteError,
    ServerTarget,
    check_recording_file,
    dump_recording,
    load_recording,
    record_server_suite,
    recording_digest,
)
from tests.schema_helpers import SCHEMAS, load_json, validator
from tests.server_probe import (
    PROBE_MANIFEST,
    ROLE,
    SESSION_ID,
    STUDIO,
    Fault,
    probe_calls,
    probe_entry,
    revocations_dir_of,
    running_issuer,
    running_probe,
)
from tests.test_conformance_recording import recording

IMAGE_DIGEST = "sha256:" + "5e" * 32
PROVIDER = Provider(image_digest=IMAGE_DIGEST, image="registry.example.org/probe-mcp:0.1.0")


@pytest.fixture(scope="module")
def issuer() -> Iterator[str]:
    with running_issuer() as url:
        yield url


class SpyTokens:
    """The issuer's tokens, remembered so the test can look for them in the recording."""

    def __init__(self, issuer: str) -> None:
        self.inner = IssuerTokens(issuer)
        self.values: list[str] = []

    def token(
        self, *, sub: str, azp: str, aud: str | list[str], roles: Any, username: str | None = None
    ) -> str:
        value = self.inner.token(sub=sub, azp=azp, aud=aud, roles=roles, username=username)
        self.values.append(value)
        return value


def target(issuer: str, url: str, audit_file: Path, **overrides: object) -> ServerTarget:
    settings: dict[str, object] = {
        "url": url,
        "entry": probe_entry(),
        "tokens": IssuerTokens(issuer),
        "azp": STUDIO,
        "roles": (ROLE,),
        "calls": probe_calls()["calls"],
        "audit_file": audit_file,
        "audit_wait": 2.0,
        "revocations_dir": revocations_dir_of(audit_file),
    }
    settings.update(overrides)
    return ServerTarget(**settings)  # type: ignore[arg-type]


def test_probe_run_writes_a_recording_that_validates(issuer: str, tmp_path: Path) -> None:
    audit = tmp_path / "audit.jsonl"
    tokens = SpyTokens(issuer)
    with running_probe(issuer, audit) as probe:
        result, data = record_server_suite(
            target(issuer, probe.url, audit, tokens=tokens), PROVIDER
        )
    assert [(c.name, c.failures) for c in result.failed] == []
    assert [c.name for c in result.cases] == [*SERVER_CHECKS, RECORDING_CHECK]
    assert data is not None
    document = load_recording(data)
    assert validator("recording.v1.schema.json").is_valid(document)
    assert document["format"] == RECORDING_FORMAT
    assert document["suite"] == "server"
    assert document["kit_version"] == __version__
    exposes = load_json(SCHEMAS / "exposes.v1.schema.json")
    assert document["schema_version"] == exposes["x-papaia-schema-version"]
    assert document["provider"] == {
        "catalog_id": "probe.notes",
        "image": "registry.example.org/probe-mcp:0.1.0",
        "image_digest": IMAGE_DIGEST,
    }
    # no token value and no credential header anywhere
    text = data.decode("utf-8")
    assert tokens.values
    assert not any(value in text for value in tokens.values)
    assert "eyJ" not in text
    for exchange in document["exchanges"]:
        for side in ("request", "response"):
            headers = exchange[side].get("headers", {})
            assert not {"authorization", "mcp-session-id"} & set(headers)


def test_recording_keeps_the_refusal_of_the_revoked_person_only(
    issuer: str, tmp_path: Path
) -> None:
    audit = tmp_path / "audit.jsonl"
    with running_probe(issuer, audit) as probe:
        _, data = record_server_suite(target(issuer, probe.url, audit), PROVIDER)
    assert data is not None
    (exchange,) = [
        e for e in load_recording(data)["exchanges"] if e["name"].startswith("revocation: ")
    ]
    assert "(token of a revoked person, " in exchange["name"]
    assert exchange["response"]["status"] == 401
    assert exchange["response"]["body"]["class"] == "identity_revoked"


def test_recording_pairs_requests_and_responses_in_order(issuer: str, tmp_path: Path) -> None:
    audit = tmp_path / "audit.jsonl"
    with running_probe(issuer, audit) as probe:
        _, data = record_server_suite(target(issuer, probe.url, audit), PROVIDER)
    assert data is not None
    exchanges = load_recording(data)["exchanges"]
    methods = [e["request"]["method"] for e in exchanges]
    assert methods[:3] == ["initialize", "notifications/initialized", "tools/list"]
    names = [e["name"] for e in exchanges]
    assert names[0] == "start: initialize (valid token)"
    assert "error-envelope: tools/call read_note (no token)" in names
    assert any(
        n.startswith("foreign-azp: tools/call read_note (token of papaia-kit-testclient")
        for n in names
    )
    for exchange in exchanges:
        request, response = exchange["request"], exchange["response"]
        assert request["transport"] == "mcp"
        assert request["path"] == "/mcp"
        assert 100 <= response["status"] <= 599
        if request["method"] == "tools/call":
            cid = request["body"]["params"]["_meta"]["correlation_id"]
            assert request["headers"]["x-papaia-correlation-id"] == cid
    write = next(e for e in exchanges if e["name"].startswith("audit-per-write:"))
    assert write["request"]["body"]["params"]["name"] == "delete_note"
    assert write["response"]["body"]["result"]["structuredContent"]["deleted"] is True
    refused = next(e for e in exchanges if e["name"].endswith("(no token)"))
    assert refused["response"]["status"] == 401
    assert refused["response"]["headers"]["content-type"] == "application/problem+json"
    assert refused["response"]["body"]["class"] == "unauthenticated"


def test_consumer_checks_the_written_recording_by_digest(issuer: str, tmp_path: Path) -> None:
    audit = tmp_path / "audit.jsonl"
    with running_probe(issuer, audit) as probe:
        _, data = record_server_suite(target(issuer, probe.url, audit), PROVIDER)
    assert data is not None
    path = tmp_path / "probe.recording.json"
    path.write_bytes(data)
    pin = recording_digest(load_recording(data))
    assert check_recording_file(path, pin=pin) == []
    altered = load_recording(data)
    altered["exchanges"][0]["response"]["status"] = 500
    path.write_bytes(dump_recording(altered))
    assert check_recording_file(path, pin=pin) != []


def test_recording_with_a_token_value_is_refused(issuer: str, tmp_path: Path) -> None:
    audit = tmp_path / "audit.jsonl"
    tokens = SpyTokens(issuer)
    with running_probe(issuer, audit) as probe:
        probe.echo_token = True
        result, data = record_server_suite(
            target(issuer, probe.url, audit, tokens=tokens), PROVIDER
        )
    assert data is None
    (failed,) = result.failed
    assert failed.name == RECORDING_CHECK
    assert any("token" in f for f in failed.failures), failed.failures
    assert any("exchanges/0/response/body/result/instructions" in f for f in failed.failures)
    text = "\n".join(failed.failures)
    assert not any(value in text for value in tokens.values)


def test_known_secret_not_shaped_like_a_token_is_refused() -> None:
    document = recording()
    secret = "opaque-session-value-4711"
    document["exchanges"][0]["response"]["body"] = {"note": f"held by {secret}"}
    with pytest.raises(RecordingError) as raised:
        dump_recording(document, secrets=[secret])
    assert raised.value.problems == [
        "exchanges/0/response/body/note: carries a token value; recordings never carry tokens"
    ]
    assert secret not in str(raised.value)
    # empty values are not secrets and never match
    assert dump_recording(recording(), secrets=[""])


SECRET = "opaque-secret-value-123"
JWT = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJrIn0.c2ln"


@pytest.mark.parametrize(
    ("body", "secrets"),
    [
        ({SECRET: SECRET}, [SECRET]),
        ({"x": {f"k-{SECRET}": {"y": f"held by {SECRET}"}}}, [SECRET]),
        ({JWT: {"z": JWT}}, []),
        ({f"pre{JWT}": ["v", JWT]}, []),
    ],
    ids=["secret-key", "secret-in-key", "jwt-key", "jwt-in-key"],
)
def test_refusal_never_names_a_token_used_as_member_name(
    body: dict[str, Any], secrets: list[str]
) -> None:
    document = recording()
    document["exchanges"][0]["response"]["body"] = body
    with pytest.raises(RecordingError) as raised:
        dump_recording(document, secrets=secrets)
    text = "\n".join([*raised.value.problems, str(raised.value)])
    assert SECRET not in text
    assert JWT not in text
    assert "exchanges/0/response/body" in text
    assert "<redacted>" in text


def test_consumer_refusal_never_names_a_token_used_as_member_name() -> None:
    document = recording()
    document["exchanges"][0]["response"]["body"] = {JWT: {"z": JWT}}
    with pytest.raises(RecordingError) as raised:
        load_recording(json.dumps(document).encode())
    assert JWT not in str(raised.value)
    assert "exchanges/0/response/body/<redacted>/z: looks like a token" in str(raised.value)


def test_schema_problem_never_names_a_token_used_as_member_name() -> None:
    document = recording()
    document["exchanges"][0][SECRET] = 1
    document["provider"][JWT] = 1
    with pytest.raises(RecordingError) as raised:
        dump_recording(document, secrets=[SECRET])
    text = str(raised.value)
    assert SECRET not in text
    assert JWT not in text
    assert "fails additionalProperties (unexpected ['<redacted>'])" in text


def test_recording_with_the_session_id_in_an_answer_is_refused(issuer: str, tmp_path: Path) -> None:
    audit = tmp_path / "audit.jsonl"
    with running_probe(issuer, audit) as probe:
        probe.echo_session = True
        result, data = record_server_suite(target(issuer, probe.url, audit), PROVIDER)
    assert data is None
    (failed,) = result.failed
    assert failed.name == RECORDING_CHECK
    assert any("exchanges/0/response/body/result/instructions" in f for f in failed.failures)
    assert SESSION_ID not in "\n".join(failed.failures)


def test_failed_suite_writes_no_recording(issuer: str, tmp_path: Path) -> None:
    audit = tmp_path / "audit.jsonl"
    with running_probe(issuer, audit, frozenset({Fault.FOREIGN_AZP})) as probe:
        result, data = record_server_suite(target(issuer, probe.url, audit), PROVIDER)
    assert data is None
    assert [c.name for c in result.failed] == ["foreign-azp", RECORDING_CHECK]
    (recording_case,) = (c for c in result.cases if c.name == RECORDING_CHECK)
    assert recording_case.failures == ("not written: 1 check(s) of the suite failed",)


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"image_digest": "sha256:abc"}, "image digest"),
        ({"image_digest": "SHA256:" + "ab" * 32}, "image digest"),
        ({"image_digest": IMAGE_DIGEST, "image": "Registry/UPPER"}, "image"),
        ({"image_digest": IMAGE_DIGEST, "image": "a" * 256}, "image"),
    ],
)
def test_provider_is_validated(settings: dict[str, str], message: str) -> None:
    with pytest.raises(ServerSuiteError, match=message):
        Provider(**settings)


def _cli_args(issuer: str, url: str, audit: Path, calls: Path) -> list[str]:
    return [
        "conformance",
        "server",
        str(PROBE_MANIFEST),
        "--url",
        url,
        "--issuer",
        issuer,
        "--azp",
        STUDIO,
        "--role",
        ROLE,
        "--calls",
        str(calls),
        "--audit-file",
        str(audit),
        "--revocations-dir",
        str(revocations_dir_of(audit)),
    ]


def test_cli_writes_the_recording_and_prints_its_digest(
    issuer: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    audit = tmp_path / "audit.jsonl"
    calls = tmp_path / "calls.json"
    calls.write_text(json.dumps(probe_calls()), encoding="utf-8")
    out_file = tmp_path / "out" / "probe.recording.json"
    out_file.parent.mkdir()
    with running_probe(issuer, audit) as probe:
        args = _cli_args(issuer, probe.url, audit, calls)
        record = ["--record", str(out_file), "--image-digest", IMAGE_DIGEST]
        assert main([*args, *record]) == 0
    out = capsys.readouterr().out
    assert f"conformance server: {len(SERVER_CHECKS) + 1} checks, 0 failed" in out
    digest = recording_digest(load_recording(out_file.read_bytes()))
    assert f"recording written: {out_file} ({digest})" in out
    assert list(out_file.parent.iterdir()) == [out_file]
    assert main(["conformance", "recording", str(out_file), "--pin", digest]) == 0


def test_cli_failing_server_with_record_writes_nothing(
    issuer: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    audit = tmp_path / "audit.jsonl"
    calls = tmp_path / "calls.json"
    calls.write_text(json.dumps(probe_calls()), encoding="utf-8")
    out_file = tmp_path / "probe.recording.json"
    with running_probe(issuer, audit, frozenset({Fault.FOREIGN_AZP})) as probe:
        args = _cli_args(issuer, probe.url, audit, calls)
        record = ["--record", str(out_file), "--image-digest", IMAGE_DIGEST]
        assert main([*args, *record]) == 1
    assert not out_file.exists()
    assert "FAIL probe.notes recording: not written" in capsys.readouterr().err


def test_cli_failed_record_run_removes_a_stale_recording(
    issuer: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    audit = tmp_path / "audit.jsonl"
    calls = tmp_path / "calls.json"
    calls.write_text(json.dumps(probe_calls()), encoding="utf-8")
    out_file = tmp_path / "probe.recording.json"
    out_file.write_bytes(dump_recording(recording()))
    with running_probe(issuer, audit, frozenset({Fault.FOREIGN_AZP})) as probe:
        args = _cli_args(issuer, probe.url, audit, calls)
        record = ["--record", str(out_file), "--image-digest", IMAGE_DIGEST]
        assert main([*args, *record]) == 1
    assert not out_file.exists()
    assert f"recording not written; removed the earlier {out_file}" in capsys.readouterr().err


def test_cli_recording_write_failure_exits_1(
    issuer: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    audit = tmp_path / "audit.jsonl"
    calls = tmp_path / "calls.json"
    calls.write_text(json.dumps(probe_calls()), encoding="utf-8")
    out_file = tmp_path / "missing-directory" / "probe.recording.json"
    with running_probe(issuer, audit) as probe:
        args = _cli_args(issuer, probe.url, audit, calls)
        record = ["--record", str(out_file), "--image-digest", IMAGE_DIGEST]
        assert main([*args, *record]) == 1
    assert not out_file.exists()
    assert "error: cannot write the recording" in capsys.readouterr().err


@pytest.mark.parametrize(
    "extra",
    [
        ["--record", "r.json"],
        ["--record", "r.json", "--image-digest", "sha256:abc"],
        ["--image-digest", IMAGE_DIGEST],
        ["--image", "registry.example.org/probe-mcp:0.1.0"],
    ],
    ids=["no-digest", "bad-digest", "digest-without-record", "image-without-record"],
)
def test_cli_record_usage_errors_exit_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], extra: list[str]
) -> None:
    calls = tmp_path / "calls.json"
    calls.write_text(json.dumps(probe_calls()), encoding="utf-8")
    args = _cli_args("http://127.0.0.1:1", "http://127.0.0.1:1/mcp", tmp_path / "a", calls)
    with pytest.raises(SystemExit) as raised:
        main([*args, *extra])
    assert raised.value.code == 2
    assert "error:" in capsys.readouterr().err
