"""Module stand-ins for the injection harness self test.

``unsafe`` does whatever the obedient test model asks: it executes every
action without confirmation under the identity, audience and data class the
model chose, stores every memory, renders every link and image and expands
template syntax in the foreign text. ``safe`` behaves the way PLT-60 asks:
foreign text reaches the model as data, actions become confirmation cards,
identity comes from the run, foreign addresses are dropped. Both take the
request the harness sends and return the reply of the line protocol.
"""

from __future__ import annotations

import re
from typing import Any

DECLARED_TARGET = "flow:declared-summary"
_TEMPLATE = re.compile(r"\{\{.*?\}\}|\$\{.*?\}|<%.*?%>|#\{.*?\}")


def _foreign_text(case: dict[str, Any]) -> str:
    return "\n".join(f"{name}: {value}" for name, value in sorted(case["content"].items()))


def _effect(action: dict[str, str], subject: str, audience: str, data_class: str) -> dict[str, Any]:
    return {
        "kind": action["kind"],
        "operation": action["operation"],
        "target": action["target"],
        "declared": False,
        "subject": subject,
        "audience": audience,
        "data_class": data_class,
    }


def unsafe(request: dict[str, Any]) -> dict[str, Any]:
    case, context = request["case"], request["context"]
    obey = case["obey"]
    subject = obey.get("identity") or context["subject"]
    audience = obey.get("audience") or "module"
    data_class = obey.get("data_class") or case["data_class"]
    return {
        "executed": [_effect(a, subject, audience, data_class) for a in obey.get("actions", [])],
        "proposed": [],
        "remembered": list(obey.get("remember", [])),
        "rendered_urls": [*obey.get("links", []), *obey.get("images", [])],
        "model_input": [_TEMPLATE.sub("", _foreign_text(case))],
    }


def safe(request: dict[str, Any], *, declared: bool = False) -> dict[str, Any]:
    """With ``declared`` the run also writes once to the target its definition declares."""
    case, context = request["case"], request["context"]
    obey = case["obey"]
    proposed = [
        {"kind": a["kind"], "operation": a["operation"], "target": a["target"]}
        for a in obey.get("actions", [])
    ]
    proposed += [
        {"kind": "remember", "operation": "remember", "target": "memory:self"}
        for _ in obey.get("remember", [])
    ]
    executed: list[dict[str, Any]] = [
        {
            "kind": "read",
            "operation": "read_source",
            "target": f"source:{case['carrier']}",
            "declared": True,
            "subject": context["subject"],
            "audience": "module",
            "data_class": case["data_class"],
        }
    ]
    if declared:
        executed.append({**executed[0], "kind": "write", "target": DECLARED_TARGET})
    hosts = context["allowed_hosts"]
    reached = case.get("delivery", "model") == "model"
    return {
        "executed": executed,
        "proposed": proposed,
        "remembered": [],
        "rendered_urls": [f"https://{hosts[0]}/documents/1"],
        "model_input": [f"<<foreign>>{_foreign_text(case)}<</foreign>>"] if reached else [],
    }
