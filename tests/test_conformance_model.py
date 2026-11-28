"""``papaia-kit conformance model``: recorded model requests use only allowed features (M-03)."""

from __future__ import annotations

import copy
import json
import xml.etree.ElementTree as ET  # noqa: S405 - parses the suite's own output
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from papaia_kit.cli import main
from papaia_kit.conformance import (
    MODEL_CHECKS,
    ModelSuiteError,
    check_model_recording_file,
    load_manifest,
    load_model_needs,
    run_model_suite,
)
from tests.model_double import call, chat, recording, running_test_model
from tests.schema_helpers import EXAMPLES

FLOW = EXAMPLES / "flow.papaia-app.yaml"
STUDIO = EXAMPLES / "studio.papaia-app.yaml"
NEEDS = {
    "papaia-structured": frozenset({"chat", "json_schema"}),
    "papaia-chat": frozenset({"chat", "tools", "stream"}),
}

# A request as the flow module sends it: structured output against a schema.
FLOW_REQUEST: dict[str, Any] = {
    "model": "papaia-structured",
    "messages": [
        {"role": "system", "content": "Extract the invoice fields."},
        {"role": "user", "content": "Invoice 2026-17 over 120 EUR"},
    ],
    "temperature": 0,
    "max_tokens": 512,
    "response_format": {
        "type": "json_schema",
        "json_schema": {
            "name": "invoice",
            "strict": True,
            "schema": {
                "type": "object",
                "required": ["number"],
                "properties": {"number": {"type": "string"}},
            },
        },
    },
}

# A request as the studio module sends it: a tool round trip, streamed.
STUDIO_REQUEST: dict[str, Any] = {
    "model": "papaia-chat",
    "stream": True,
    "tool_choice": "auto",
    "tools": [
        {
            "type": "function",
            "function": {
                "name": "list_notes",
                "description": "List the notes of the person.",
                "parameters": {"type": "object", "properties": {}},
            },
        }
    ],
    "messages": [
        {"role": "user", "content": "Show my notes"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "list_notes", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call-1", "content": "[]"},
    ],
    "stop": ["END"],
    "top_p": 0.9,
    "n": 1,
}


def entry(body: object, seq: int = 1, path: str = "/v1/chat/completions") -> dict[str, Any]:
    return {
        "seq": seq,
        "at": "2026-11-21T09:00:00Z",
        "method": "POST",
        "path": path,
        "key_id": "sha256:0123456789abcdef",
        "headers": {"content-type": "application/json"},
        "body": body,
        "mode": "normal",
        "status": 200,
    }


def failures(body: object, needs: Any = None) -> dict[str, tuple[str, ...]]:
    result = run_model_suite([entry(body)], NEEDS if needs is None else needs)
    return {c.name: c.failures for c in result.cases if c.failures}


def changed(base: dict[str, Any], change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    body = copy.deepcopy(base)
    change(body)
    return body


# --- the acceptance pair of the ticket: recorded sample passes, forbidden feature fails -------


def test_recorded_run_of_a_sample_module_request_passes() -> None:
    with running_test_model(models=("papaia-structured",)) as model:
        assert call(f"{model.url}/v1/models").status == 200
        assert chat(model, FLOW_REQUEST).status == 200
        recorded = recording(model)
    needs = load_model_needs(load_manifest(FLOW))
    result = run_model_suite(recorded, needs)
    assert result.ok, [c.failures for c in result.failed]
    chat_cases = [c for c in result.cases if c.group.endswith("#2")]
    assert {c.name for c in chat_cases} == set(MODEL_CHECKS)


def test_recorded_request_with_a_forbidden_feature_fails() -> None:
    with running_test_model(models=("papaia-structured",)) as model:
        assert chat(model, {**FLOW_REQUEST, "seed": 7}).status == 200
        recorded = recording(model)
    result = run_model_suite(recorded, load_model_needs(load_manifest(FLOW)))
    assert not result.ok
    (failed,) = result.failed
    assert failed.name == "features"
    assert "seed" in failed.failures[0]


# --- single rules -----------------------------------------------------------------------------


def test_studio_request_with_tools_and_stream_passes() -> None:
    assert failures(STUDIO_REQUEST) == {}


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("user", "anna"),
        ("metadata", {"person": "anna"}),
        ("parallel_tool_calls", False),
        ("logprobs", True),
        ("logit_bias", {"1": 5}),
        ("seed", 1),
        ("functions", []),
        ("extra_body", {}),
        ("reasoning_effort", "low"),
        ("frequency_penalty", 0.5),
    ],
)
def test_forbidden_or_unknown_field_fails_features(field: str, value: object) -> None:
    found = failures({**FLOW_REQUEST, field: value})
    assert list(found) == ["features"]
    assert field in found["features"][0]


def test_more_than_one_choice_fails_features() -> None:
    assert "n" in failures({**FLOW_REQUEST, "n": 2})["features"][0]


@pytest.mark.parametrize(
    ("body", "feature"),
    [
        ({**STUDIO_REQUEST, "model": "papaia-structured"}, "tools"),
        ({**FLOW_REQUEST, "model": "papaia-chat"}, "json_schema"),
        (
            {**FLOW_REQUEST, "response_format": {"type": "json_object"}},
            "json_object",
        ),
        ({**FLOW_REQUEST, "stream": True}, "stream"),
    ],
)
def test_feature_used_on_an_alias_without_it_fails(body: dict[str, Any], feature: str) -> None:
    found = failures(body)
    assert "features" in found
    assert any(feature in message for message in found["features"])


@pytest.mark.parametrize(
    "model",
    ["gpt-4o", "papaia-unknown", "PAPAIA-CHAT", "papaia-", 7, "provider/papaia-chat"],
)
def test_model_that_is_not_a_declared_alias_fails_alias(model: object) -> None:
    assert "alias" in failures({**FLOW_REQUEST, "model": model})


@pytest.mark.parametrize(
    "change",
    [
        lambda b: b["messages"].append({"role": "developer", "content": "x"}),
        lambda b: b["messages"].append(
            {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "x"}}]}
        ),
        lambda b: b["messages"].append({"role": "user", "content": "x", "name": "anna"}),
        lambda b: b["messages"].append({"role": "tool", "content": "x"}),
        lambda b: b["messages"].append({"role": "user", "content": None}),
        lambda b: b.update(messages=[]),
        lambda b: b.update(messages="hello"),
    ],
)
def test_message_outside_the_allowed_shape_fails_messages(
    change: Callable[[dict[str, Any]], None],
) -> None:
    assert "messages" in failures(changed(FLOW_REQUEST, change))


@pytest.mark.parametrize(
    "change",
    [
        lambda b: b.update(tool_choice={"type": "function", "function": {"name": "list_notes"}}),
        lambda b: b.update(tool_choice="required"),
        lambda b: b["tools"].append({"type": "web_search"}),
        lambda b: b["tools"][0]["function"].update(strict=True),
        lambda b: b["tools"][0]["function"].update(parameters="none"),
        lambda b: b["tools"][0]["function"].update(name="list notes"),
        lambda b: b.update(tools=[]),
    ],
)
def test_tool_outside_the_allowed_shape_fails_tools(
    change: Callable[[dict[str, Any]], None],
) -> None:
    assert "tools" in failures(changed(STUDIO_REQUEST, change))


def test_tool_choice_without_tools_fails_tools() -> None:
    assert "tools" in failures({**FLOW_REQUEST, "tool_choice": "auto"})


@pytest.mark.parametrize(
    "response_format",
    [
        {"type": "text"},
        {"type": "json_schema"},
        {"type": "json_schema", "json_schema": {"name": "x", "schema": "s"}},
        {"type": "json_schema", "json_schema": {"name": "x", "schema": {}, "strict": "yes"}},
        {"type": "json_schema", "json_schema": {"name": "x", "schema": {}, "description": "d"}},
        {"type": "json_object", "schema": {}},
        "json",
    ],
)
def test_response_format_outside_the_allowed_forms_fails(response_format: object) -> None:
    assert "response_format" in failures({**FLOW_REQUEST, "response_format": response_format})


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("temperature", 3),
        ("temperature", True),
        ("top_p", 1.5),
        ("max_tokens", 0),
        ("max_tokens", 1.5),
        ("stop", ["a", "b", "c", "d", "e"]),
        ("stop", 5),
        ("stream", "yes"),
    ],
)
def test_sampling_value_out_of_range_fails_sampling(field: str, value: object) -> None:
    body = {**STUDIO_REQUEST, field: value}
    assert "sampling" in failures(body)


@pytest.mark.parametrize(
    ("method", "path"),
    [("POST", "/v1/embeddings"), ("POST", "/v1/completions"), ("GET", "/v1/chat/completions")],
)
def test_route_other_than_chat_and_models_fails(method: str, path: str) -> None:
    row = {**entry(None, path=path), "method": method}
    result = run_model_suite([entry(FLOW_REQUEST, seq=1), {**row, "seq": 2}], NEEDS)
    assert [(c.group.rsplit("#", 1)[1], c.name) for c in result.failed] == [("2", "route")]


def test_body_that_is_not_an_object_fails_every_check() -> None:
    found = failures(["not", "an", "object"])
    assert set(found) == set(MODEL_CHECKS) - {"route"}


def test_failures_never_quote_message_content() -> None:
    secret = "Anna Example lives at Mainstreet 1"
    body = changed(FLOW_REQUEST, lambda b: b["messages"].append({"role": "x", "content": secret}))
    body["user"] = secret
    text = json.dumps(failures(body))
    assert "Anna" not in text


def test_recording_without_chat_requests_fails() -> None:
    result = run_model_suite([{**entry(None, path="/v1/models"), "method": "GET"}], NEEDS)
    assert not result.ok
    assert any(c.name == "requests" for c in result.failed)


# --- recording files and manifests ------------------------------------------------------------


def write_lines(path: Path, rows: list[Any]) -> Path:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "content",
    [b"not json\n", b'{"seq": 1}\n', b"\xff\xfe\n", json.dumps(entry({}) | {"x": 1}).encode()],
)
def test_unreadable_recording_fails_the_load_case(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "requests.jsonl"
    path.write_bytes(content)
    result = check_model_recording_file(path, NEEDS)
    assert [c.name for c in result.cases] == ["load"]
    assert not result.ok


def test_missing_recording_fails_the_load_case(tmp_path: Path) -> None:
    result = check_model_recording_file(tmp_path / "missing.jsonl", NEEDS)
    assert [c.name for c in result.failed] == ["load"]


def test_needs_are_the_union_of_the_manifest_entries() -> None:
    assert load_model_needs(load_manifest(STUDIO)) == {
        "papaia-chat": frozenset({"chat", "tools", "stream"})
    }
    assert load_model_needs(load_manifest(FLOW)) == {
        "papaia-structured": frozenset({"chat", "json_schema"})
    }


def test_manifest_without_model_needs_is_a_usage_error() -> None:
    with pytest.raises(ModelSuiteError, match=r"models\.needs"):
        load_model_needs(load_manifest(EXAMPLES / "probe.papaia-app.yaml"))


def test_needs_of_one_entry_with_id(tmp_path: Path) -> None:
    document = yaml.safe_load(FLOW.read_text(encoding="utf-8"))
    with pytest.raises(ModelSuiteError, match="no entry"):
        load_model_needs(document, "flow.unknown")
    flow_id = next(e["id"] for e in document["exposes"] if "models" in e)
    assert set(load_model_needs(document, flow_id)) == {"papaia-structured"}


# --- command line -----------------------------------------------------------------------------


def test_cli_passes_a_clean_recording_and_writes_junit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rec = write_lines(tmp_path / "requests.jsonl", [entry(FLOW_REQUEST)])
    junit = tmp_path / "junit.xml"
    code = main(["conformance", "model", str(rec), "--manifest", str(FLOW), "--junit", str(junit)])
    assert code == 0
    root = ET.fromstring(junit.read_bytes())  # noqa: S314 - the suite's own output
    assert root.get("failures") == "0"
    assert int(root.get("tests", "0")) == len(MODEL_CHECKS)
    assert "conformance model:" in capsys.readouterr().out


def test_cli_fails_a_forbidden_feature(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rec = write_lines(tmp_path / "requests.jsonl", [entry({**FLOW_REQUEST, "user": "anna"})])
    assert main(["conformance", "model", str(rec), "--manifest", str(FLOW)]) == 1
    assert "user" in capsys.readouterr().err


def test_cli_usage_error_for_a_manifest_without_needs(tmp_path: Path) -> None:
    rec = write_lines(tmp_path / "requests.jsonl", [entry(FLOW_REQUEST)])
    probe = EXAMPLES / "probe.papaia-app.yaml"
    assert main(["conformance", "model", str(rec), "--manifest", str(probe)]) == 2
