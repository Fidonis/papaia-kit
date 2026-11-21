"""The probe's own manifest: loaded and checked at start, and rendered under a fresh id.

The server derives everything it serves from the manifest: tool names, input
schemas, effects, the role, the audience and the event. A changed declaration
(``addon upgrade``) therefore changes the server without a code change.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator

from papaia_kit import schemas_dir
from papaia_kit.conformance.manifest import load_manifest

BASE_NAME = "probe"
BASE_AUDIENCE = "mcp-probe-notes"
NOTES = "notes"
DELETED_EVENT = "note.deleted"
ROLE_SUFFIX = "user"
# A fresh id becomes part of a catalog id, an audience (mcp-probe-<id>) and a
# role (probe-<id>-user), so it is the intersection of their character sets.
PROBE_ID = re.compile(r"[a-z][a-z0-9]{1,15}")


class ManifestError(ValueError):
    """The manifest cannot be served; the message names the place, never a value."""


@cache
def _exposes_validator() -> Draft202012Validator:
    schema = json.loads((schemas_dir() / "exposes.v1.schema.json").read_text(encoding="utf-8"))
    return Draft202012Validator(schema)


@dataclass(frozen=True)
class Probe:
    """The two entries the probe serves, taken from one manifest."""

    name: str
    notes: dict[str, Any]
    me: dict[str, Any]
    personal: dict[str, Any]
    """The section ``personal_settings`` (contract version 1)."""

    @property
    def audience(self) -> str:
        return str(self.notes["audience"])

    @property
    def role(self) -> str:
        return str(self.notes["roles"][0]["name"])

    @property
    def operations(self) -> dict[str, dict[str, Any]]:
        return {op["name"]: op for op in self.notes["operations"] if op["via"] == "tools"}

    @property
    def event(self) -> dict[str, Any]:
        return dict(self.notes["events"][0])

    @property
    def group(self) -> dict[str, Any]:
        return dict(self.personal["groups"][0])

    @property
    def setting(self) -> dict[str, Any]:
        return dict(self.group["settings"][0])

    def data_path(self, name: str) -> str:
        return str(self.personal["data"][name])


def load_probe(path: Path) -> Probe:
    try:
        document = load_manifest(path)
    except (OSError, ValueError) as error:
        raise ManifestError(f"manifest {path.name}: {error}") from None
    return probe_from_document(document)


def probe_from_document(document: dict[str, Any]) -> Probe:
    errors = sorted(_exposes_validator().iter_errors(document.get("exposes")), key=str)
    if errors:
        place = "/".join(str(part) for part in errors[0].absolute_path)
        raise ManifestError(f"exposes does not validate at /{place}")
    entries = document["exposes"]
    notes = [e for e in entries if e["kind"] == "mcp"]
    me = [e for e in entries if e["kind"] == "me"]
    if len(notes) != 1 or len(me) != 1:
        raise ManifestError("the probe serves exactly one mcp and one me entry")
    entry = notes[0]
    if len(entry.get("roles", [])) != 1 or len(entry.get("events", [])) != 1:
        raise ManifestError("the mcp entry declares exactly one role and one event")
    if me[0]["audience"] != entry["audience"]:
        raise ManifestError("the me entry uses the audience of the module")
    settings = document.get("personal_settings")
    if not isinstance(settings, dict):
        raise ManifestError("the manifest declares personal_settings")
    groups = settings.get("groups")
    if not isinstance(groups, list) or len(groups) != 1:
        raise ManifestError("personal_settings declares exactly one group")
    group = groups[0]
    fields = group.get("settings") if isinstance(group, dict) else None
    if not isinstance(fields, list) or len(fields) != 1 or fields[0].get("type") != "boolean":
        raise ManifestError("the group declares exactly one boolean setting")
    if not isinstance(fields[0].get("default"), bool):
        raise ManifestError("the setting needs a boolean default")
    data = settings.get("data")
    if not isinstance(data, dict) or not all(
        isinstance(data.get(key), str) and data[key].startswith("/")
        for key in ("summary", "export")
    ):
        raise ManifestError("personal_settings.data names the summary and export paths")
    endpoint = settings.get("endpoint")
    if not isinstance(endpoint, dict) or endpoint.get("base_path") != me[0]["address"]["path"]:
        raise ManifestError("personal_settings.endpoint.base_path is the path of the me entry")
    if endpoint.get("audience") != entry["audience"]:
        raise ManifestError("personal_settings.endpoint.audience is the module audience")
    return Probe(name=str(document["name"]), notes=entry, me=me[0], personal=settings)


def render(document: dict[str, Any], probe_id: str) -> dict[str, Any]:
    """The manifest under a fresh id: own module name, catalog ids, audience, role, event."""
    if not PROBE_ID.fullmatch(probe_id):
        raise ManifestError("the id is 2 to 16 lower-case letters and digits, letter first")
    name = f"{BASE_NAME}-{probe_id}"
    audience = f"mcp-{name}"
    result = copy.deepcopy(document)
    result["name"] = name
    for entry in result["exposes"]:
        suffix = entry["id"].split(".", 1)[1]
        entry["id"] = f"{name}.{suffix}"
        entry["audience"] = audience
        for role in entry.get("roles", []):
            role["name"] = f"{name}-{ROLE_SUFFIX}"
        for event in entry.get("events", []):
            # Event names are dotted words without hyphens.
            event["name"] = f"{BASE_NAME}_{probe_id}.{DELETED_EVENT}"
    settings = result["personal_settings"]
    settings["module"] = name
    settings["endpoint"]["audience"] = audience
    probe_from_document(result)  # the rendered manifest must be servable
    return result


def dump(document: dict[str, Any]) -> str:
    return yaml.safe_dump(document, allow_unicode=True, sort_keys=False)
