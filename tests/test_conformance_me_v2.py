"""me-v2 suite (V-09, ME-19): the reference module passes, each seeded fault fails one check."""

from __future__ import annotations

import copy
import json
import xml.etree.ElementTree as ET  # noqa: S405 - parses the suite's own output
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from papaia_kit.cli import main
from papaia_kit.conformance import (
    ME_V2_CHECKS,
    RECORDING_CHECK,
    IssuerTokens,
    MeTarget,
    MeV2SuiteError,
    Provider,
    check_recording_file,
    load_me_declaration,
    load_recording,
    record_me_v2_suite,
    recording_digest,
    run_me_v2_suite,
)
from tests.me_probe import (
    AUDIENCE,
    DECLARATION_FILE,
    ME_CLIENT,
    Fault,
    declaration,
    running_me_probe,
)
from tests.server_probe import running_issuer

IMAGE_DIGEST = "sha256:" + "7a" * 32
PROVIDER = Provider(image_digest=IMAGE_DIGEST, image="registry.example.org/probe-me:0.1.0")


@pytest.fixture(scope="module")
def issuer() -> Iterator[str]:
    with running_issuer() as url:
        yield url


class SpyTokens:
    """The issuer's tokens, remembered so the test can look for them in the recording."""

    def __init__(self, issuer: str) -> None:
        self.inner = IssuerTokens(issuer)
        self.values: list[str] = []
        self.ages: list[int] = []

    def token(
        self,
        *,
        sub: str,
        azp: str,
        aud: str | list[str],
        roles: Any,
        auth_age: int = 0,
    ) -> str:
        value = self.inner.token(sub=sub, azp=azp, aud=aud, roles=roles, auth_age=auth_age)
        self.values.append(value)
        self.ages.append(auth_age)
        return value


def target(issuer: str, url: str, **overrides: Any) -> MeTarget:
    settings: dict[str, Any] = {
        "url": url,
        "declaration": declaration(),
        "tokens": IssuerTokens(issuer),
        "audience": AUDIENCE,
        "azp": ME_CLIENT,
    }
    settings.update(overrides)
    return MeTarget(**settings)


def failed(result: Any) -> dict[str, tuple[str, ...]]:
    return {c.name: c.failures for c in result.failed}


def test_reference_module_passes_every_check(issuer: str) -> None:
    with running_me_probe(issuer) as probe:
        result = run_me_v2_suite(target(issuer, probe.url))
    assert failed(result) == {}
    assert result.name == "me-v2"
    assert [c.name for c in result.cases] == list(ME_V2_CHECKS)
    assert {c.group for c in result.cases} == {"probe.me"}
    # one write of the settings group (the repeat answered from the store),
    # the stale-token write refused, the deletion through delete_all
    assert probe.writes == ["replace display", "delete_all notes"]


def test_stale_sign_in_is_requested_with_auth_age(issuer: str) -> None:
    spy = SpyTokens(issuer)
    with running_me_probe(issuer) as probe:
        result = run_me_v2_suite(target(issuer, probe.url, tokens=spy))
    assert result.ok
    assert sorted(set(spy.ages)) == [0, 600]


EXPECTED_FAILURE = {
    Fault.ANONYMOUS_READ: "unauthorized",
    Fault.CACHEABLE_READ: "read",
    Fault.WRITE_WITHOUT_IF_MATCH: "precondition",
    Fault.STALE_WITHOUT_ETAG: "stale",
    Fault.REPLAY_RUNS_AGAIN: "idempotency",
    Fault.UNKNOWN_KEY_ACCEPTED: "field-errors",
    Fault.NO_FRESH_SIGN_IN: "fresh-login",
    Fault.NEW_RECEIPT_ON_REPLAY: "deletion-receipt",
}


def test_every_fault_has_a_check() -> None:
    assert set(EXPECTED_FAILURE) == set(Fault)
    assert set(EXPECTED_FAILURE.values()) == set(ME_V2_CHECKS) - {"declaration"}


@pytest.mark.parametrize("fault", list(Fault))
def test_each_fault_fails_exactly_its_check(issuer: str, fault: Fault) -> None:
    with running_me_probe(issuer, frozenset({fault})) as probe:
        result = run_me_v2_suite(target(issuer, probe.url))
    assert set(failed(result)) == {EXPECTED_FAILURE[fault]}


def test_messages_never_carry_a_token(issuer: str) -> None:
    spy = SpyTokens(issuer)
    with running_me_probe(issuer, frozenset(Fault)) as probe:
        result = run_me_v2_suite(target(issuer, probe.url, tokens=spy))
    text = json.dumps([c.failures for c in result.cases])
    assert not result.ok
    assert "eyJ" not in text
    assert all(value not in text for value in spy.values)


def test_declaration_against_the_schema(issuer: str) -> None:
    broken = declaration()
    del broken["title"]
    broken["groups"][0]["papaia_kit_unknown"] = True
    with running_me_probe(issuer) as probe:
        result = run_me_v2_suite(target(issuer, probe.url, declaration=broken))
    failures = failed(result)
    assert set(failures) == set(ME_V2_CHECKS)
    assert any("title" in f or "required" in f for f in failures["declaration"])
    assert failures["read"] == ("not run: the declaration fails the schema",)
    # nothing was written against a module whose declaration is broken
    assert probe.writes == []


def test_deletion_through_the_category_when_there_is_no_delete_all(issuer: str) -> None:
    changed = declaration()
    del changed["groups"][2]["delete_all"]
    with running_me_probe(issuer) as probe:
        result = run_me_v2_suite(target(issuer, probe.url, declaration=changed))
    assert failed(result) == {}
    assert probe.writes == ["replace display", "erase notes"]


def test_fresh_sign_in_through_the_export_when_no_group_is_sensitive(issuer: str) -> None:
    changed = declaration()
    del changed["groups"][1]["sensitive"]
    with running_me_probe(issuer, frozenset({Fault.NO_FRESH_SIGN_IN})) as probe:
        result = run_me_v2_suite(target(issuer, probe.url, declaration=changed))
    assert set(failed(result)) == {"fresh-login"}
    assert any("export" in f for f in failed(result)["fresh-login"])


def test_module_without_fresh_sign_in_or_deletion_route(issuer: str) -> None:
    changed = declaration()
    del changed["groups"][1]["sensitive"]
    del changed["groups"][2]["delete_all"]
    for group in changed["groups"]:
        group["data_class"] = "internal"
    changed["data"] = {
        "summary": "/api/me/data/summary",
        "export": "/api/me/data/export",
        "erasure": "none",
        "categories": [{"id": "notes", "erasure": "none"}],
    }
    with running_me_probe(issuer) as probe:
        result = run_me_v2_suite(target(issuer, probe.url, declaration=changed))
    assert failed(result) == {}
    properties = dict(result.properties)
    assert properties["not_applicable.fresh-login"].startswith("no group")
    assert properties["not_applicable.deletion-receipt"].startswith("no delete_all")
    assert probe.writes == ["replace display"]


def test_unreachable_module_fails_every_check_after_the_declaration(issuer: str) -> None:
    result = run_me_v2_suite(target(issuer, "http://127.0.0.1:9/api/me", timeout=1.0))
    failures = failed(result)
    assert "declaration" not in failures
    assert set(failures) == set(ME_V2_CHECKS) - {"declaration"}


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"url": "http://module.example.org/api/me"}, "https"),
        ({"url": "https://user:pw@module.example.org/api/me"}, "credentials"),
        ({"audience": "Bad Audience"}, "audience"),
        ({"azp": ""}, "azp"),
        ({"subject": "a b"}, "subject"),
        ({"declaration": ["not", "a", "mapping"]}, "declaration"),
    ],
)
def test_target_is_validated(issuer: str, override: dict[str, Any], message: str) -> None:
    settings: dict[str, Any] = {
        "url": "http://127.0.0.1:1/api/me",
        "declaration": declaration(),
        "tokens": IssuerTokens(issuer),
        "audience": AUDIENCE,
        "azp": ME_CLIENT,
        **override,
    }
    with pytest.raises(MeV2SuiteError, match=message):
        MeTarget(**settings)


def test_declaration_file_is_read_strictly(tmp_path: Path) -> None:
    assert load_me_declaration(DECLARATION_FILE)["module"] == "papaia-probe"
    plain = tmp_path / "plain.yaml"
    plain.write_text(yaml.safe_dump(declaration()), encoding="utf-8")
    with pytest.raises(MeV2SuiteError, match="personal_settings"):
        load_me_declaration(plain)
    duplicate = tmp_path / "duplicate.yaml"
    duplicate.write_text("personal_settings: {}\npersonal_settings: {}\n", encoding="utf-8")
    with pytest.raises(MeV2SuiteError):
        load_me_declaration(duplicate)
    with pytest.raises(MeV2SuiteError, match="cannot read"):
        load_me_declaration(tmp_path / "missing.yaml")


# -- recording (TS-12, ME-29-A2) ---------------------------------------------


def test_recording_of_a_passing_run(issuer: str, tmp_path: Path) -> None:
    spy = SpyTokens(issuer)
    with running_me_probe(issuer) as probe:
        result, data = record_me_v2_suite(target(issuer, probe.url, tokens=spy), PROVIDER)
    assert failed(result) == {}
    assert [c.name for c in result.cases] == [*ME_V2_CHECKS, RECORDING_CHECK]
    assert data is not None
    text = data.decode("utf-8")
    assert all(value not in text for value in spy.values)
    assert "authorization" not in text.lower()
    document = load_recording(data)
    assert document["suite"] == "me-v2"
    assert document["schema_version"] == "2.0.0"
    assert document["provider"] == {
        "catalog_id": "probe.me",
        "image": "registry.example.org/probe-me:0.1.0",
        "image_digest": IMAGE_DIGEST,
    }
    exchanges = document["exchanges"]
    assert all(e["request"]["transport"] == "http" for e in exchanges)
    assert all(e["request"]["path"].startswith("/api/me") for e in exchanges)
    statuses = {e["response"]["status"] for e in exchanges}
    assert {200, 401, 403, 409, 412, 422, 428}.issubset(statuses)
    copy_path = tmp_path / "recording.json"
    copy_path.write_bytes(data)
    pin = recording_digest(document)
    assert check_recording_file(copy_path, pin=pin) == []


def test_altered_copy_of_the_recording_fails_its_pin(issuer: str, tmp_path: Path) -> None:
    # ME-29-A2: a consumer that tests against an altered copy fails its run.
    with running_me_probe(issuer) as probe:
        _, data = record_me_v2_suite(target(issuer, probe.url), PROVIDER)
    assert data is not None
    document = load_recording(data)
    pin = recording_digest(document)
    altered = copy.deepcopy(document)
    altered["exchanges"][0]["response"]["status"] = (
        200 if (altered["exchanges"][0]["response"]["status"] != 200) else 204
    )
    path = tmp_path / "recording.json"
    path.write_text(json.dumps(altered), encoding="utf-8")
    problems = check_recording_file(path, pin=pin)
    assert len(problems) == 1 and "does not match the pin" in problems[0]
    assert main(["conformance", "recording", str(path), "--pin", pin]) == 1
    path.write_bytes(data)
    assert main(["conformance", "recording", str(path), "--pin", pin]) == 0


def test_no_recording_when_a_check_fails(issuer: str) -> None:
    with running_me_probe(issuer, frozenset({Fault.STALE_WITHOUT_ETAG})) as probe:
        result, data = record_me_v2_suite(target(issuer, probe.url), PROVIDER)
    assert data is None
    assert set(failed(result)) == {"stale", RECORDING_CHECK}


# -- command line ------------------------------------------------------------


def cli_args(issuer: str, url: str, *extra: str) -> list[str]:
    return [
        "conformance",
        "me-v2",
        str(DECLARATION_FILE),
        "--url",
        url,
        "--issuer",
        issuer,
        "--audience",
        AUDIENCE,
        *extra,
    ]


def test_cli_writes_junit(issuer: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    junit = tmp_path / "me-v2.xml"
    with running_me_probe(issuer) as probe:
        code = main(cli_args(issuer, probe.url, "--junit", str(junit)))
    assert code == 0
    root = ET.parse(junit).getroot()  # noqa: S314 - the suite's own output
    assert root.get("tests") == str(len(ME_V2_CHECKS))
    assert root.get("failures") == "0"
    assert "conformance me-v2: 9 checks, 0 failed" in capsys.readouterr().out


def test_cli_fails_on_a_fault(issuer: str, capsys: pytest.CaptureFixture[str]) -> None:
    with running_me_probe(issuer, frozenset({Fault.UNKNOWN_KEY_ACCEPTED})) as probe:
        code = main(cli_args(issuer, probe.url))
    assert code == 1
    assert "FAIL probe.me field-errors" in capsys.readouterr().err


def test_cli_records(issuer: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    record = tmp_path / "recording.json"
    with running_me_probe(issuer) as probe:
        code = main(
            cli_args(issuer, probe.url, "--record", str(record), "--image-digest", IMAGE_DIGEST)
        )
    assert code == 0
    digest = recording_digest(load_recording(record.read_bytes()))
    assert f"recording written: {record} ({digest})" in capsys.readouterr().out


def test_cli_usage_errors(issuer: str, tmp_path: Path) -> None:
    assert main(cli_args(issuer, "http://module.example.org/api/me")) == 2
    missing = ["conformance", "me-v2", str(tmp_path / "missing.yaml")]
    assert (
        main(
            [
                *missing,
                "--url",
                "http://127.0.0.1:1/api/me",
                "--issuer",
                issuer,
                "--audience",
                AUDIENCE,
            ]
        )
        == 2
    )
    with pytest.raises(SystemExit) as exit_info:
        main(cli_args(issuer, "http://127.0.0.1:1/api/me", "--record", str(tmp_path / "r.json")))
    assert exit_info.value.code == 2
    with pytest.raises(SystemExit) as exit_info:
        main(cli_args(issuer, "http://127.0.0.1:1/api/me", "--image-digest", IMAGE_DIGEST))
    assert exit_info.value.code == 2
