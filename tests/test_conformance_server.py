"""Server suite (V-09): the probe server passes, every seeded fault fails exactly one check."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET  # noqa: S405 - parses the suite's own output
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import jwt
import pytest

from papaia_kit import cli
from papaia_kit.cli import main
from papaia_kit.conformance import (
    SERVER_CHECKS,
    IssuerTokens,
    ServerSuiteError,
    ServerTarget,
    load_calls,
    run_server_suite,
)
from papaia_kit.conformance import server as server_suite
from tests.server_probe import (
    PROBE_MANIFEST,
    ROLE,
    STUDIO,
    Fault,
    probe_calls,
    probe_entry,
    revocations_dir_of,
    running_issuer,
    running_probe,
)


@pytest.fixture(scope="module")
def issuer() -> Iterator[str]:
    with running_issuer() as url:
        yield url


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
        "revocation_wait": 2.0,
    }
    # A running probe has made the folder; the tests without one need it too.
    revocations_dir_of(audit_file).mkdir(exist_ok=True)
    settings.update(overrides)
    return ServerTarget(**settings)  # type: ignore[arg-type]


def test_probe_server_passes_every_check(issuer: str, tmp_path: Path) -> None:
    audit = tmp_path / "audit.jsonl"
    with running_probe(issuer, audit) as probe:
        result = run_server_suite(target(issuer, probe.url, audit))
    assert [(c.name, c.failures) for c in result.failed] == []
    assert result.name == "server"
    assert {c.name for c in result.cases} == set(SERVER_CHECKS)
    assert {c.group for c in result.cases} == {"probe.notes"}
    # the write ran, the rejected calls never reached a tool
    assert probe.calls.count("delete_note") == 1


def test_paged_tool_list_is_read_to_the_end(issuer: str, tmp_path: Path) -> None:
    audit = tmp_path / "audit.jsonl"
    with running_probe(issuer, audit) as probe:
        probe.page_size = 1
        result = run_server_suite(target(issuer, probe.url, audit))
    assert result.failed == ()


EXPECTED_FAILURE = {
    Fault.UNDECLARED_TOOL: "tools-list",
    Fault.MISSING_TOOL: "tools-list",
    Fault.DESCRIBE_CONTENT: "describe-access",
    Fault.CHECK_CONTENT: "check-access",
    Fault.BARE_ERRORS: "error-envelope",
    Fault.NO_WRITE_AUDIT: "audit-per-write",
    Fault.DOUBLE_WRITE_AUDIT: "audit-per-write",
    Fault.FOREIGN_AUDIENCE: "foreign-audience",
    Fault.FOREIGN_AZP: "foreign-azp",
    Fault.MULTI_AUDIENCE: "multi-audience",
    Fault.MULTI_AUDIENCE_RELEASED: "multi-audience",
    Fault.MULTI_AUDIENCE_NO_CHAT: "multi-audience",
    Fault.LATE_DOUBLE_WRITE_AUDIT: "audit-per-write",
    Fault.NO_REVOCATION: "revocation",
}


@pytest.mark.parametrize("fault", list(Fault), ids=str)
def test_each_seeded_fault_fails_exactly_its_check(
    issuer: str, tmp_path: Path, fault: Fault
) -> None:
    audit = tmp_path / "audit.jsonl"
    with running_probe(issuer, audit, frozenset({fault})) as probe:
        result = run_server_suite(target(issuer, probe.url, audit))
    assert [c.name for c in result.failed] == [EXPECTED_FAILURE[fault]]


def test_multi_audience_of_the_released_client_is_named(issuer: str, tmp_path: Path) -> None:
    audit = tmp_path / "audit.jsonl"
    with running_probe(issuer, audit, frozenset({Fault.MULTI_AUDIENCE_NO_CHAT})) as probe:
        result = run_server_suite(target(issuer, probe.url, audit))
    (failed,) = result.failed
    assert any(f"token of {STUDIO} with two audiences" in f for f in failed.failures)


def test_platform_server_passes_at_trust_platform(issuer: str, tmp_path: Path) -> None:
    audit = tmp_path / "audit.jsonl"
    with running_probe(issuer, audit, trust="platform") as probe:
        result = run_server_suite(target(issuer, probe.url, audit, trust="platform"))
    assert [(c.name, c.failures) for c in result.failed] == []


def test_platform_server_taking_several_audiences_from_any_client_fails(
    issuer: str, tmp_path: Path
) -> None:
    audit = tmp_path / "audit.jsonl"
    faults = frozenset({Fault.MULTI_AUDIENCE_RELEASED})
    with running_probe(issuer, audit, faults, trust="platform") as probe:
        result = run_server_suite(target(issuer, probe.url, audit, trust="platform"))
    assert [c.name for c in result.failed] == ["multi-audience"]


def test_platform_trust_needs_a_released_client_other_than_the_chat(
    issuer: str, tmp_path: Path
) -> None:
    with pytest.raises(ServerSuiteError, match="other than librechat"):
        target(
            issuer,
            "http://127.0.0.1:1/mcp",
            tmp_path / "a.jsonl",
            trust="platform",
            azp="librechat",
        )


def test_endless_tool_list_fails_at_the_page_limit(issuer: str, tmp_path: Path) -> None:
    audit = tmp_path / "audit.jsonl"
    with running_probe(issuer, audit) as probe:
        probe.endless_pages = True
        result = run_server_suite(target(issuer, probe.url, audit))
    (failed,) = result.failed
    assert failed.name == "tools-list"
    assert failed.failures == (
        f"tools/list still names a next page after {server_suite.MAX_LIST_PAGES} pages",
    )


def test_audit_file_over_the_limit_is_a_problem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server_suite, "MAX_AUDIT_BYTES", 64)
    audit = tmp_path / "audit.jsonl"
    audit.write_text(json.dumps({"event": "operation", "pad": "x" * 80}) + "\n", encoding="utf-8")
    rows, problem = server_suite._read_audit(audit)
    assert rows == []
    assert problem == "audit file is larger than 64 bytes"


def test_every_check_has_a_seeded_fault() -> None:
    assert set(EXPECTED_FAILURE.values()) == set(SERVER_CHECKS)


def test_messages_never_carry_tokens_or_content(issuer: str, tmp_path: Path) -> None:
    audit = tmp_path / "audit.jsonl"
    faults = frozenset({Fault.DESCRIBE_CONTENT, Fault.FOREIGN_AUDIENCE})
    with running_probe(issuer, audit, faults) as probe:
        result = run_server_suite(target(issuer, probe.url, audit))
    text = "\n".join(f for c in result.cases for f in c.failures)
    assert "describe_access returns the field 'title'" in text
    assert "Quarterly notes" not in text
    assert "eyJ" not in text


def test_missing_write_arguments_fail_instead_of_skipping(issuer: str, tmp_path: Path) -> None:
    audit = tmp_path / "audit.jsonl"
    calls = probe_calls()["calls"]
    del calls["delete_note"]
    with running_probe(issuer, audit) as probe:
        result = run_server_suite(target(issuer, probe.url, audit, calls=calls))
    (failed,) = result.failed
    assert failed.name == "audit-per-write"
    assert "no call arguments for 'delete_note'" in failed.failures[0]


def test_unreachable_server_fails_every_check(issuer: str, tmp_path: Path) -> None:
    result = run_server_suite(target(issuer, "http://127.0.0.1:9/mcp", tmp_path / "audit.jsonl"))
    assert {c.name for c in result.failed} == set(SERVER_CHECKS)


def test_non_loopback_http_is_refused(issuer: str, tmp_path: Path) -> None:
    with pytest.raises(ServerSuiteError, match="https"):
        target(issuer, "http://probe.example.org/mcp", tmp_path / "audit.jsonl")
    with pytest.raises(ServerSuiteError, match="https"):
        IssuerTokens("http://localhost:8080")


def test_entry_that_is_not_mcp_is_refused(issuer: str, tmp_path: Path) -> None:
    entry = {**probe_entry(), "kind": "rest"}
    with pytest.raises(ServerSuiteError, match="mcp"):
        target(issuer, "http://127.0.0.1:1/mcp", tmp_path / "a.jsonl", entry=entry)


@pytest.mark.parametrize(
    ("document", "message"),
    [
        ({"calls": {}, "extra": 1}, "unknown fields"),
        ({"calls": {"nope": {}}}, "not declared"),
        ({"calls": {"read_note": []}}, "object"),
        ([], "object"),
    ],
)
def test_calls_file_is_strict(tmp_path: Path, document: object, message: str) -> None:
    path = tmp_path / "calls.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ServerSuiteError, match=message):
        load_calls(path, probe_entry())


# --- revocation -------------------------------------------------------------


def addon_manifest(**extra: object) -> dict[str, Any]:
    return {"name": "probe", "exposes": [probe_entry()], **extra}


def _run_with(issuer: str, tmp_path: Path, **overrides: object) -> dict[str, tuple[str, ...]]:
    audit = tmp_path / "audit.jsonl"
    with running_probe(issuer, audit) as probe:
        result = run_server_suite(target(issuer, probe.url, audit, **overrides))
    return {c.name: c.failures for c in result.cases}


@pytest.mark.parametrize("declared", [None, [], ["other-service"], "probe-mcp"])
def test_an_add_on_must_declare_the_service_under_revocations(
    issuer: str, tmp_path: Path, declared: object
) -> None:
    extra = {} if declared is None else {"revocations": declared}
    cases = _run_with(issuer, tmp_path, manifest=addon_manifest(**extra))
    (failure,) = cases.pop("revocation")
    assert "does not list the service 'probe-mcp' under revocations:" in failure
    assert not any(cases.values())


@pytest.mark.parametrize(
    ("manifest", "trust"),
    [
        (addon_manifest(revocations=["probe-mcp"]), "addon"),
        # A module of the platform mounts the security state itself and has no name here.
        ({"exposes": []}, "addon"),
        (addon_manifest(), "platform"),
        (None, "addon"),
    ],
)
def test_the_declaration_is_asked_of_add_ons_only(
    issuer: str, tmp_path: Path, manifest: object, trust: str
) -> None:
    cases = _run_with(issuer, tmp_path, manifest=manifest, trust=trust)
    assert cases["revocation"] == ()


def test_without_a_folder_the_revocation_check_fails_instead_of_skipping(
    issuer: str, tmp_path: Path
) -> None:
    cases = _run_with(issuer, tmp_path, revocations_dir=None)
    (failure,) = cases.pop("revocation")
    assert failure.startswith("cannot run: pass --revocations-dir")
    assert not any(cases.values())


def test_a_server_that_reads_no_list_is_named(issuer: str, tmp_path: Path) -> None:
    audit = tmp_path / "audit.jsonl"
    with running_probe(issuer, audit, frozenset({Fault.NO_REVOCATION})) as probe:
        result = run_server_suite(target(issuer, probe.url, audit, revocation_wait=0.0))
    (failed,) = result.failed
    (failure,) = failed.failures
    # The call passed the chain and failed only on the person's rights.
    assert "no identity_revoked within 0 s (class forbidden_or_not_found)" in failure
    assert "step 5 of the check chain does not run" in failure


def test_a_list_the_suite_did_not_write_is_never_replaced(issuer: str, tmp_path: Path) -> None:
    folder = tmp_path / "revocations"
    folder.mkdir()
    (folder / "revocations.json").write_bytes(b"the list of an installation")
    with pytest.raises(ServerSuiteError, match="did not write"):
        target(issuer, "http://127.0.0.1:1/mcp", tmp_path / "audit.jsonl")
    assert (folder / "revocations.json").read_bytes() == b"the list of an installation"


def test_the_folder_must_exist_and_the_subject_is_not_the_revoked_one(
    issuer: str, tmp_path: Path
) -> None:
    url = "http://127.0.0.1:1/mcp"
    with pytest.raises(ServerSuiteError, match="not an existing folder"):
        target(issuer, url, tmp_path / "a", revocations_dir=tmp_path / "nowhere")
    with pytest.raises(ServerSuiteError, match="revoked person"):
        target(
            issuer,
            url,
            tmp_path / "a",
            revocations_dir=None,
            subject=server_suite.REVOKED_SUBJECT,
        )


def test_a_service_only_entry_has_no_person_checks(issuer: str, tmp_path: Path) -> None:
    entry = {**probe_entry(), "identity": ["service"]}
    cases = _run_with(issuer, tmp_path, entry=entry)
    assert set(cases) == set(SERVER_CHECKS) - server_suite.PERSON_CHECKS


def test_cli_runs_the_suite_and_writes_junit(
    issuer: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    audit = tmp_path / "audit.jsonl"
    calls = tmp_path / "calls.json"
    calls.write_text(json.dumps(probe_calls()), encoding="utf-8")
    junit = tmp_path / "junit.xml"
    with running_probe(issuer, audit) as probe:
        args = [
            "conformance",
            "server",
            str(PROBE_MANIFEST),
            "--url",
            probe.url,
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
            "--junit",
            str(junit),
        ]
        assert main(args) == 0
    out = capsys.readouterr().out
    assert f"conformance server: {len(SERVER_CHECKS)} checks, 0 failed" in out
    root = ET.fromstring(junit.read_bytes())  # noqa: S314 - the suite's own output
    (suite,) = root
    assert suite.get("name") == "server"
    assert suite.get("skipped") == "0"
    assert {c.get("classname") for c in suite} == {"server.probe.notes"}


def test_cli_reports_a_failing_server_with_exit_1(
    issuer: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    audit = tmp_path / "audit.jsonl"
    calls = tmp_path / "calls.json"
    calls.write_text(json.dumps(probe_calls()), encoding="utf-8")
    with running_probe(issuer, audit, frozenset({Fault.FOREIGN_AZP})) as probe:
        code = main(
            [
                "conformance",
                "server",
                str(PROBE_MANIFEST),
                "--url",
                probe.url,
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
        )
    assert code == 1
    assert "FAIL probe.notes foreign-azp" in capsys.readouterr().err


def test_cli_usage_errors_exit_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    calls = tmp_path / "calls.json"
    calls.write_text(json.dumps(probe_calls()), encoding="utf-8")
    base = ["conformance", "server", str(PROBE_MANIFEST), "--azp", STUDIO, "--calls", str(calls)]
    remote = ["--url", "http://probe.example.org/mcp", "--issuer", "http://127.0.0.1:1"]
    assert main([*base, *remote, "--audit-file", str(tmp_path / "a")]) == 2
    unknown = ["--url", "http://127.0.0.1:1/mcp", "--issuer", "http://127.0.0.1:1", "--id", "x.y"]
    assert main([*base, *unknown, "--audit-file", str(tmp_path / "a")]) == 2
    err = capsys.readouterr().err
    assert "https" in err
    assert "no mcp entry 'x.y'" in err


# --- preferred_username of the person tokens ------------------------------------


class _TokenEndpoint:
    """Stands in for the issuer's token endpoint and keeps every request body."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def post(self, url: str, body: bytes, headers: Any, timeout: float) -> server_suite.Reply:
        self.requests.append(json.loads(body))
        return server_suite.Reply(200, "application/json", b'{"access_token": "t"}', None)


def test_issuer_tokens_send_preferred_username_only_when_given() -> None:
    endpoint = _TokenEndpoint()
    tokens = IssuerTokens("http://127.0.0.1:1", http=endpoint)  # type: ignore[arg-type]
    tokens.token(sub="kit-anna", azp=STUDIO, aud="mcp-a", roles=[], username="anna.berger")
    tokens.token(sub="kit-anna", azp=STUDIO, aud="mcp-a", roles=[])
    assert endpoint.requests[0]["preferred_username"] == "anna.berger"
    assert "preferred_username" not in endpoint.requests[1]


def test_username_defaults_to_the_subject(issuer: str, tmp_path: Path) -> None:
    default = target(issuer, "http://127.0.0.1:1/mcp", tmp_path / "a.jsonl", subject="kit-anna")
    assert default.username is None
    assert default.token_username == "kit-anna"
    named = target(
        issuer, "http://127.0.0.1:1/mcp", tmp_path / "a.jsonl", username="anna.berger@kit"
    )
    assert named.token_username == "anna.berger@kit"


@pytest.mark.parametrize("value", ["", "anna berger", "-anna", "änna", "a" * 129])
def test_malformed_username_is_refused(issuer: str, tmp_path: Path, value: str) -> None:
    with pytest.raises(ServerSuiteError, match="username"):
        target(issuer, "http://127.0.0.1:1/mcp", tmp_path / "a.jsonl", username=value)


@pytest.fixture
def seen_claims(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Claims of every token the CLI's suite run gets from the issuer."""
    seen: list[dict[str, Any]] = []

    class SeenTokens(IssuerTokens):
        def token(self, **kwargs: Any) -> str:
            value = super().token(**kwargs)
            seen.append(jwt.decode(value, options={"verify_signature": False}))
            return value

    monkeypatch.setattr(cli, "IssuerTokens", SeenTokens)
    return seen


def _cli_server(issuer: str, probe_url: str, tmp_path: Path, *extra: str) -> int:
    calls = tmp_path / "calls.json"
    calls.write_text(json.dumps(probe_calls()), encoding="utf-8")
    return main(
        [
            "conformance",
            "server",
            str(PROBE_MANIFEST),
            "--url",
            probe_url,
            "--issuer",
            issuer,
            "--azp",
            STUDIO,
            "--role",
            ROLE,
            "--calls",
            str(calls),
            "--audit-file",
            str(tmp_path / "audit.jsonl"),
            "--revocations-dir",
            str(revocations_dir_of(tmp_path / "audit.jsonl")),
            *extra,
        ]
    )


def _people(claims: list[dict[str, Any]]) -> set[tuple[str, str]]:
    """The (sub, preferred_username) pairs of the tokens, without the revoked person's."""
    revoked = (server_suite.REVOKED_SUBJECT, server_suite.REVOKED_SUBJECT)
    return {(c["sub"], c["preferred_username"]) for c in claims} - {revoked}


def test_cli_username_reaches_every_token_request(
    issuer: str, tmp_path: Path, seen_claims: list[dict[str, Any]]
) -> None:
    with running_probe(issuer, tmp_path / "audit.jsonl") as probe:
        code = _cli_server(issuer, probe.url, tmp_path, "--username", "anna.berger@kit")
    assert code == 0
    assert _people(seen_claims) == {(server_suite.DEFAULT_SUBJECT, "anna.berger@kit")}


def test_cli_username_defaults_to_the_subject(
    issuer: str, tmp_path: Path, seen_claims: list[dict[str, Any]]
) -> None:
    with running_probe(issuer, tmp_path / "audit.jsonl") as probe:
        code = _cli_server(issuer, probe.url, tmp_path)
    assert code == 0
    subject = server_suite.DEFAULT_SUBJECT
    assert _people(seen_claims) == {(subject, subject)}


def test_cli_username_follows_a_named_subject(
    issuer: str, tmp_path: Path, seen_claims: list[dict[str, Any]]
) -> None:
    # The probe owns its notes for the default subject only, so the run itself
    # may fail here; what matters is the claim pair of every token.
    with running_probe(issuer, tmp_path / "audit.jsonl") as probe:
        _cli_server(issuer, probe.url, tmp_path, "--subject", "kit-anna")
    assert _people(seen_claims) == {("kit-anna", "kit-anna")}


def test_cli_malformed_username_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = _cli_server(
        "http://127.0.0.1:1", "http://127.0.0.1:1/mcp", tmp_path, "--username", "a b"
    )
    assert code == 2
    assert "username" in capsys.readouterr().err


def test_cli_help_documents_username(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stop:
        main(["conformance", "server", "--help"])
    assert stop.value.code == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "--username" in out
    assert "preferred_username" in out
    assert "default: the value of --subject" in out
