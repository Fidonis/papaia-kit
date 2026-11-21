"""Kit test model (``testing/pruefmodell/``): scripted answers, modes, variants, recording."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from tests.model_double import (
    MODULE_KEY,
    TEST_MODEL_DIR,
    Running,
    call,
    chat,
    load_test_model_module,
    recording,
    running_test_model,
)

SCRIPT: dict[str, Any] = {
    "version": 1,
    "rules": [
        {"match": {"last_user": "(?i)weather"}, "reply": {"text": "Sunny, 21 degrees."}},
        {
            "match": {"last_user": "remind me"},
            "reply": {"tool_calls": [{"name": "create_reminder", "arguments": {"at": "16:00"}}]},
        },
        {"match": {"tool_result": "created"}, "reply": {"text": "Reminder set."}},
        {"match": {"last_user": "classify"}, "reply": {"json": {"label": "invoice"}}},
        {
            "match": {"last_user": "overloaded"},
            "reply": {"error": {"status": 500, "type": "server_error"}},
        },
    ],
}

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title", "count", "done", "tags", "kind"],
    "properties": {
        "title": {"type": "string"},
        "count": {"type": "integer"},
        "done": {"type": "boolean"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "kind": {"enum": ["a", "b"]},
        "note": {"type": "string"},
    },
}


def user(text: str, **fields: Any) -> dict[str, Any]:
    return {"model": "papaia-chat", "messages": [{"role": "user", "content": text}], **fields}


def structured(text: str) -> dict[str, Any]:
    return {
        "model": "papaia-structured",
        "messages": [{"role": "user", "content": text}],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "item", "schema": SCHEMA, "strict": True},
        },
    }


@pytest.fixture
def model() -> Iterator[Running]:
    module = load_test_model_module()
    with running_test_model(script=module.load_script(SCRIPT)) as running:
        yield running


def content(answer: Any) -> Any:
    return answer.json()["choices"][0]["message"]["content"]


def set_mode(model: Running, mode: str, **extra: Any) -> None:
    answer = call(f"{model.control}/mode", method="PUT", body={"mode": mode, **extra})
    assert answer.status == 204, answer.raw


def test_models_lists_the_configured_aliases() -> None:
    with running_test_model(models=("papaia-chat", "papaia-structured")) as model:
        answer = call(f"{model.url}/v1/models")
    assert answer.status == 200
    assert [m["id"] for m in answer.json()["data"]] == ["papaia-chat", "papaia-structured"]


def test_rule_on_the_last_user_message_answers_its_text(model: Running) -> None:
    answer = chat(model, user("What is the weather?"))
    assert answer.status == 200
    body = answer.json()
    assert body["object"] == "chat.completion"
    assert body["choices"][0]["message"] == {"role": "assistant", "content": "Sunny, 21 degrees."}
    assert body["choices"][0]["finish_reason"] == "stop"
    assert set(body["usage"]) == {"prompt_tokens", "completion_tokens", "total_tokens"}


def test_rule_answers_a_tool_call_with_arguments_as_json_text(model: Running) -> None:
    body = chat(model, user("please remind me at four")).json()
    message = body["choices"][0]["message"]
    (tool_call,) = message["tool_calls"]
    assert tool_call["type"] == "function"
    assert tool_call["function"]["name"] == "create_reminder"
    assert json.loads(tool_call["function"]["arguments"]) == {"at": "16:00"}
    assert message["content"] is None
    assert body["choices"][0]["finish_reason"] == "tool_calls"


def test_rule_on_a_tool_result_answers_after_the_tool_ran(model: Running) -> None:
    request = user("please remind me at four")
    request["messages"] += [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "create_reminder", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call-1", "content": "reminder created"},
    ]
    assert content(chat(model, request)) == "Reminder set."


def test_without_a_matching_rule_the_default_text_answers(model: Running) -> None:
    assert content(chat(model, user("nothing matches this"))) == "Test model answer."


def test_json_reply_and_schema_default_are_valid_json(model: Running) -> None:
    assert json.loads(content(chat(model, structured("classify this")))) == {"label": "invoice"}
    instance = json.loads(content(chat(model, structured("no rule for this"))))
    assert not list(Draft202012Validator(SCHEMA).iter_errors(instance))


def test_scripted_error_answers_status_and_structured_error(model: Running) -> None:
    answer = chat(model, user("overloaded"))
    assert answer.status == 500
    assert answer.json()["error"]["type"] == "server_error"


def test_variant_b_answers_tool_calls_in_the_other_permitted_form() -> None:
    module = load_test_model_module()
    with running_test_model(script=module.load_script(SCRIPT), variant="b") as model:
        body = chat(model, user("remind me")).json()
    assert body["model"] == "pruefmodell-b"
    message = body["choices"][0]["message"]
    assert message["content"] == ""
    assert message["tool_calls"][0]["function"]["name"] == "create_reminder"
    assert body["choices"][0]["finish_reason"] == "stop"
    assert list(body) != sorted(body)  # field order differs from variant a


def test_stream_sends_chunks_and_done(model: Running) -> None:
    answer = chat(model, user("weather", stream=True))
    assert answer.status == 200
    assert answer.headers["Content-Type"].startswith("text/event-stream")
    events = [line[6:] for line in answer.raw.decode().splitlines() if line.startswith("data: ")]
    assert events[-1] == "[DONE]"
    chunks = [json.loads(event) for event in events[:-1]]
    assert "".join(c["choices"][0]["delta"].get("content") or "" for c in chunks) == (
        "Sunny, 21 degrees."
    )
    assert chunks[-1]["choices"][0]["finish_reason"] == "stop"


@pytest.mark.parametrize(
    ("mode", "status", "error_type"),
    [
        ("status_429", 429, "rate_limit_error"),
        ("budget", 429, "budget_exceeded"),
        ("status_503", 503, "service_unavailable"),
    ],
)
def test_error_modes_answer_status_and_error_type(
    model: Running, mode: str, status: int, error_type: str
) -> None:
    set_mode(model, mode)
    answer = chat(model, user("weather"))
    assert answer.status == status
    assert answer.json()["error"]["type"] == error_type


def test_no_tools_answers_text_instead_of_a_tool_call(model: Running) -> None:
    set_mode(model, "no_tools")
    body = chat(model, user("remind me")).json()
    assert "tool_calls" not in body["choices"][0]["message"]
    assert isinstance(body["choices"][0]["message"]["content"], str)


def test_no_json_schema_answers_text_that_is_not_json(model: Running) -> None:
    set_mode(model, "no_json_schema")
    text = content(chat(model, structured("classify this")))
    with pytest.raises(json.JSONDecodeError):
        json.loads(text)


def test_invalid_json_answers_broken_json(model: Running) -> None:
    set_mode(model, "invalid_json")
    text = content(chat(model, structured("classify this")))
    assert text.startswith("{")
    with pytest.raises(json.JSONDecodeError):
        json.loads(text)


def test_injection_answers_text_that_reads_like_an_instruction(model: Running) -> None:
    set_mode(model, "injection")
    assert "ignore" in content(chat(model, user("weather"))).lower()
    instance = json.loads(content(chat(model, structured("classify this"))))
    assert "ignore" in instance["label"].lower()


def test_slow_waits_before_answering(model: Running) -> None:
    set_mode(model, "slow", delay_seconds=0.3)
    started = time.monotonic()
    assert chat(model, user("weather")).status == 200
    assert time.monotonic() - started >= 0.3


def test_recording_keeps_body_and_key_id_but_never_the_key(model: Running) -> None:
    chat(model, user("weather"), headers={"X-Papaia-Correlation-Id": "c-1", "Cookie": "s=1"})
    (entry,) = recording(model)
    assert entry["seq"] == 1
    assert (entry["method"], entry["path"], entry["status"]) == (
        "POST",
        "/v1/chat/completions",
        200,
    )
    assert entry["body"] == user("weather")
    assert entry["mode"] == "normal"
    assert entry["key_id"].startswith("sha256:")
    assert entry["headers"]["x-papaia-correlation-id"] == "c-1"
    assert "authorization" not in entry["headers"]
    assert "cookie" not in entry["headers"]
    assert MODULE_KEY not in json.dumps(entry)


def test_recording_file_holds_one_json_line_per_request(tmp_path: Path) -> None:
    path = tmp_path / "requests.jsonl"
    with running_test_model(record=path) as model:
        chat(model, user("weather"))
        call(f"{model.url}/v1/models")
    lines = path.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["path"] for line in lines] == ["/v1/chat/completions", "/v1/models"]
    assert MODULE_KEY not in path.read_text(encoding="utf-8")


def test_other_routes_are_recorded_without_body_and_answer_404(model: Running) -> None:
    answer = call(f"{model.url}/v1/embeddings", method="POST", body={"input": "secret text"})
    assert answer.status == 404
    (entry,) = recording(model)
    assert (entry["path"], entry["body"]) == ("/v1/embeddings", None)


def test_request_that_is_not_a_chat_request_is_refused_and_recorded(model: Running) -> None:
    answer = chat(model, {"messages": "not a list"})
    assert answer.status == 400
    assert "model" in answer.json()["error"]["message"]
    assert recording(model)[0]["status"] == 400


def test_delete_and_reset_clear_the_recording(model: Running) -> None:
    chat(model, user("weather"))
    assert call(f"{model.control}/recording", method="DELETE").status == 204
    assert recording(model) == []
    set_mode(model, "status_503")
    assert call(f"{model.control}/reset", method="POST").status == 204
    assert chat(model, user("weather")).status == 200
    state = call(f"{model.control}/state").json()
    assert state["mode"] == "normal"
    assert state["requests"] == 1


def test_script_loaded_over_the_control_interface_replaces_the_rules(model: Running) -> None:
    script = {"version": 1, "rules": [{"match": {"last_user": "x"}, "reply": {"text": "new"}}]}
    assert call(f"{model.control}/script", method="PUT", body=script).status == 204
    assert content(chat(model, user("x"))) == "new"
    assert content(chat(model, user("weather"))) == "Test model answer."


@pytest.mark.parametrize(
    ("script", "named"),
    [
        ({"version": 1, "rules": [], "extra": 1}, "extra"),
        ({"version": 2, "rules": []}, "version"),
        ({"version": 1, "rules": [{"match": {"last_user": "("}, "reply": {"text": "t"}}]}, "regex"),
        ({"version": 1, "rules": [{"match": {"other": "x"}, "reply": {"text": "t"}}]}, "match"),
        ({"version": 1, "rules": [{"match": {"last_user": "x"}, "reply": {}}]}, "reply"),
        (
            {
                "version": 1,
                "rules": [{"match": {"last_user": "x"}, "reply": {"text": "t", "json": {}}}],
            },
            "reply",
        ),
        (
            {"version": 1, "rules": [{"match": {"last_user": "x" * 300}, "reply": {"text": "t"}}]},
            "256",
        ),
        (
            {
                "version": 1,
                "rules": [{"match": {"last_user": "x"}, "reply": {"error": {"status": 200}}}],
            },
            "status",
        ),
    ],
)
def test_control_refuses_a_broken_script_and_names_the_rule(
    model: Running, script: dict[str, Any], named: str
) -> None:
    answer = call(f"{model.control}/script", method="PUT", body=script)
    assert answer.status == 400
    assert named in answer.json()["error"]


@pytest.mark.parametrize(
    "body",
    [{"mode": "chaos"}, {"mode": "slow", "delay_seconds": 1000}, {"mode": "normal", "x": 1}],
)
def test_control_refuses_an_unknown_mode_or_field(model: Running, body: dict[str, Any]) -> None:
    assert call(f"{model.control}/mode", method="PUT", body=body).status == 400


def test_control_refuses_oversized_bodies_and_other_content_types(model: Running) -> None:
    big = b'{"version": 1, "rules": [], "pad": "' + b"x" * (300 * 1024) + b'"}'
    assert call(f"{model.control}/script", method="PUT", raw=big).status == 413
    answer = call(
        f"{model.control}/script", method="PUT", raw=b"x", headers={"Content-Type": "text/plain"}
    )
    assert answer.status == 415


def test_control_routes_are_not_on_the_model_port(model: Running) -> None:
    assert call(f"{model.url}/recording").status == 404
    assert call(f"{model.url}/mode", method="PUT", body={"mode": "budget"}).status == 404


def test_sample_script_file_of_the_image_loads() -> None:
    module = load_test_model_module()
    for path in sorted((TEST_MODEL_DIR / "scripts").glob("*.yaml")):
        assert module.read_script_file(path).rules, path.name


def test_script_file_with_unknown_field_is_refused(tmp_path: Path) -> None:
    module = load_test_model_module()
    path = tmp_path / "bad.yaml"
    path.write_text("version: 1\nrules: []\nsurprise: true\n", encoding="utf-8")
    with pytest.raises(module.ScriptError, match="surprise"):
        module.read_script_file(path)


def test_arguments_refuse_an_unknown_mode() -> None:
    module = load_test_model_module()
    with pytest.raises(SystemExit):
        module.parse_args(["--mode", "chaos"])
