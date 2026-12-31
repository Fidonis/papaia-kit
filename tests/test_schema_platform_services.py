"""Positive and negative vectors for platform-services.v1 (catalog platform/services.json)."""

from __future__ import annotations

import copy
import re
from typing import Any

import pytest

from tests.schema_helpers import (
    DROP,
    EXAMPLES,
    SCHEMAS,
    KeyPath,
    errors,
    load_json,
    mutate,
    property_names,
    unguarded_end_anchors,
    validator,
    walk_object_schemas,
)

SCHEMA_FILE = "platform-services.v1.schema.json"
CHECK = validator(SCHEMA_FILE)
EXAMPLE: dict[str, Any] = load_json(EXAMPLES / "platform-services.example.json")


def _index(entry_id: str) -> int:
    return next(i for i, e in enumerate(EXAMPLE["services"]) if e["id"] == entry_id)


P = ("services", _index("paperless.documents"))  # kind mcp, with operations and events
F = ("services", _index("flow.console"))  # kind ui, with targets and admin_url
UI = (*F, "ui", 0)
OP_READ = (*P, "operations", 0)
OP_WRITE = (*P, "operations", 1)
OP_CREATE = (*P, "operations", 2)  # write, at_most_once, resource without id_field
EVENT = (*P, "events", 0)


def _without_id_field(effect: str, retry: str) -> dict[str, Any]:
    """The example's write operation turned into a non-create without resource.id_field."""
    op: dict[str, Any] = copy.deepcopy(EXAMPLE["services"][P[1]]["operations"][1])
    op.update(effect=effect, retry=retry, resource={"type": "document"})
    return op


# PLT-02-A1: at least one entry each for these surfaces.
REQUIRED_SURFACES = {
    "paperless.documents",
    "qdrant.collections",
    "knowledge-map",
    "studio",
    "data",
    "flow.console",
    "assistant",
    "me",
    "probe.echo",
}


def test_schema_is_valid_2020_12_with_matching_id() -> None:
    schema = load_json(SCHEMAS / SCHEMA_FILE)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"].endswith("/" + SCHEMA_FILE)


def test_example_catalog_is_valid() -> None:
    assert errors(CHECK, EXAMPLE) == []


def test_example_catalog_covers_required_surfaces() -> None:
    assert {e["id"] for e in EXAMPLE["services"]} >= REQUIRED_SURFACES


def test_every_pattern_rejects_a_trailing_newline() -> None:
    assert list(unguarded_end_anchors(load_json(SCHEMAS / SCHEMA_FILE))) == []


def test_every_object_rejects_unknown_fields() -> None:
    schema = load_json(SCHEMAS / SCHEMA_FILE)
    open_objects = [
        where
        for where, node in walk_object_schemas(schema)
        if node.get("additionalProperties") is not False
    ]
    assert open_objects == []


def test_no_field_is_named_like_a_secret() -> None:
    schema = load_json(SCHEMAS / SCHEMA_FILE)
    secretish = re.compile(r"secret|password|passwd|credential|api_?key|token(?!_endpoint)", re.I)
    assert sorted({n for n in property_names(schema) if secretish.search(n)}) == []


VALID: list[tuple[str, KeyPath, object]] = [
    ("entry without optional description", (*P, "description"), DROP),
    ("entry without events", (*P, "events"), DROP),
    ("state stopped", (*F, "state"), "stopped"),
    ("ui entry without summary", (*UI, "summary"), DROP),
    ("ui entry without example", (*UI, "example"), DROP),
    ("ui entry without targets", (*UI, "targets"), DROP),
    ("ui entry without admin_url", (*UI, "admin_url"), DROP),
    ("visible to everyone", (*UI, "visible_for_roles"), []),
    ("opens in new tab", (*UI, "opens_in"), "new_tab"),
    ("public url with port and path", (*UI, "public_url"), "https://flow.example.org:8443/app/"),
    ("summary of 15 words", (*UI, "summary", "en"), " ".join(["word"] * 15)),
    ("target with mixed segment", (*UI, "targets", "run", "pattern"), "/runs/run-{run_id}/log"),
    ("target without after_done", (*UI, "targets", "run", "after_done"), DROP),
    ("legacy audience name flow", (*P, "audience"), "flow"),
    ("service identity only", (*P, "identity"), ["service"]),
    (
        "operation over rest",
        OP_READ,
        {
            **EXAMPLE["services"][P[1]]["operations"][0],
            "via": "rest",
            "method": "GET",
            "path": "/api/documents/{document_id}",
        },
    ),
    ("no models offered", ("models",), []),
    ("model without papaia prefix", ("models", 0, "alias"), "local-chat"),
    ("model with path and tag", ("models", 0, "alias"), "team/large:v2"),
    ("model name of 128 characters", ("models", 0, "alias"), "m" * 128),
    ("model with a target digest", ("models", 0, "target"), "0f" * 32),
    ("branding without optional fields", ("branding",), {"name": "Beispiel GmbH"}),
    ("no platform notices", ("platform_notices",), []),
    ("no branding", ("branding",), DROP),
    ("internal address over https", (*P, "address"), "https://paperless-mcp:8443/mcp"),
    ("chained exchange to catalog sources", (*P, "downstream"), [{"kind": "catalog_sources"}]),
    # delegation lifetime (E-22): up to 365 days each in profile standard
    ("delegations 365 / 365", ("delegations",), {"idle_days": 365, "max_days": 365}),
    ("delegations 1 / 1", ("delegations",), {"idle_days": 1, "max_days": 1}),
    ("delegations without idle_days", ("delegations", "idle_days"), DROP),
    ("delegations without max_days", ("delegations", "max_days"), DROP),
    ("no delegations block", ("delegations",), DROP),
    ("no security profile with 365 days", ("security_profile",), DROP),
    # operator ceiling: the provider's declaration next to the effective class
    ("operation lowered by the operator", (*OP_READ, "data_class_declared"), "special"),
    ("event lowered by the operator", (*EVENT, "data_class_declared"), "special"),
]


@pytest.mark.parametrize(("label", "path", "value"), VALID, ids=[label for label, _, _ in VALID])
def test_valid_variants(label: str, path: KeyPath, value: object) -> None:
    assert errors(CHECK, mutate(EXAMPLE, path, value)) == [], label


def test_example_catalog_publishes_the_default_delegation_lifetime() -> None:
    assert EXAMPLE["delegations"] == {"idle_days": 90, "max_days": 180}


def test_delegation_defaults_depend_on_the_profile_and_are_no_schema_default() -> None:
    # A fixed 'default' keyword would be wrong in profile kritis (7 / 30): a tool
    # that fills schema defaults would write 90 / 180 into a kritis catalog,
    # which the kritis branch rejects. The description names both profiles.
    block = load_json(SCHEMAS / SCHEMA_FILE)["properties"]["delegations"]
    assert "default" not in block
    for name in ("idle_days", "max_days"):
        assert "default" not in block["properties"][name], name
    assert "90 / 180 days in standard" in block["description"]
    assert "7 / 30 days in kritis" in block["description"]
    assert block["properties"]["idle_days"]["maximum"] == 365
    assert block["properties"]["max_days"]["maximum"] == 365


def _kritis(delegations: dict[str, int] | None) -> dict[str, Any]:
    document: dict[str, Any] = mutate(EXAMPLE, ("security_profile",), "kritis")
    document["approvals"] = {"four_eyes": "on"}
    if delegations is None:
        del document["delegations"]
    else:
        document["delegations"] = delegations
    return document


@pytest.mark.parametrize(
    "delegations",
    [
        {"idle_days": 7, "max_days": 30},
        {"idle_days": 1, "max_days": 14},
        {"idle_days": 7},
        {"max_days": 30},
        {},
        None,
    ],
    ids=["7/30", "1/14", "idle only", "max only", "empty block", "no block"],
)
def test_kritis_accepts_lifetimes_up_to_7_and_30_days(delegations: dict[str, int] | None) -> None:
    assert errors(CHECK, _kritis(delegations)) == []


@pytest.mark.parametrize(
    "delegations",
    [
        {"idle_days": 30, "max_days": 180},
        {"idle_days": 90, "max_days": 180},
        {"idle_days": 8, "max_days": 30},
        {"idle_days": 7, "max_days": 31},
        {"idle_days": 365, "max_days": 365},
        {"idle_days": 8},
        {"max_days": 31},
    ],
    ids=["30/180", "90/180", "8/30", "7/31", "365/365", "idle 8 only", "max 31 only"],
)
def test_kritis_rejects_lifetimes_above_7_and_30_days(delegations: dict[str, int]) -> None:
    assert errors(CHECK, _kritis(delegations)) != []


# Four-eyes setting (E-18, Ä-52): one installation setting for every module.


def _approvals(profile: str | None, approvals: object) -> dict[str, Any]:
    document: dict[str, Any] = copy.deepcopy(EXAMPLE)
    if profile is None:
        document.pop("security_profile", None)
    else:
        document["security_profile"] = profile
        if profile == "kritis":
            document["delegations"] = {"idle_days": 7, "max_days": 30}
    if approvals is DROP:
        document.pop("approvals", None)
    else:
        document["approvals"] = approvals
    return document


def test_example_catalog_publishes_the_default_four_eyes_setting() -> None:
    assert EXAMPLE["approvals"] == {"four_eyes": "off"}


def test_four_eyes_is_the_only_approval_setting() -> None:
    block = load_json(SCHEMAS / SCHEMA_FILE)["properties"]["approvals"]
    assert block["additionalProperties"] is False
    assert set(block["properties"]) == {"four_eyes"}
    assert block["properties"]["four_eyes"]["enum"] == ["on", "off"]
    assert block["properties"]["four_eyes"]["default"] == "off"


@pytest.mark.parametrize(
    ("profile", "approvals"),
    [
        ("standard", {"four_eyes": "off"}),
        ("standard", {"four_eyes": "on"}),
        ("standard", {}),
        ("standard", DROP),
        (None, {"four_eyes": "on"}),
        (None, {"four_eyes": "off"}),
        (None, DROP),
        ("kritis", {"four_eyes": "on"}),
    ],
    ids=[
        "standard off",
        "standard on",
        "standard empty block",
        "standard no block",
        "no profile on",
        "no profile off",
        "no profile no block",
        "kritis on",
    ],
)
def test_four_eyes_values_accepted(profile: str | None, approvals: object) -> None:
    assert errors(CHECK, _approvals(profile, approvals)) == []


@pytest.mark.parametrize(
    ("profile", "approvals"),
    [
        ("kritis", {"four_eyes": "off"}),
        ("kritis", {}),
        ("kritis", DROP),
        ("standard", {"single_admin_exception": False}),
        ("standard", {"single_admin_exception": True}),
        ("standard", {"four_eyes": "off", "single_admin_exception": False}),
        ("kritis", {"four_eyes": "on", "single_admin_exception": False}),
        ("standard", {"four_eyes": True}),
        ("standard", {"four_eyes": False}),
        ("standard", {"four_eyes": "ON"}),
        ("standard", {"four_eyes": "yes"}),
        ("standard", {"four_eyes": ""}),
        ("standard", {"four_eyes": None}),
        ("standard", {"four_eyes": "on\n"}),
        ("standard", {"four_eyes": "off", "size_profile": "small"}),
        ("standard", ["four_eyes"]),
        ("standard", "on"),
    ],
    ids=[
        "kritis off",
        "kritis empty block",
        "kritis no block",
        "old field false",
        "old field true",
        "old field next to off",
        "old field next to on in kritis",
        "boolean true",
        "boolean false",
        "upper case",
        "unknown value",
        "empty value",
        "null",
        "trailing newline",
        "unknown field",
        "block not an object",
        "block as text",
    ],
)
def test_four_eyes_values_rejected(profile: str | None, approvals: object) -> None:
    assert errors(CHECK, _approvals(profile, approvals)) != []


def test_ca_is_allowed_under_kritis() -> None:
    document = _kritis({"idle_days": 7, "max_days": 30})
    document["services"][P[1]]["ca"] = "/run/papaia/pki/ca.pem"
    assert errors(CHECK, document) == []


INVALID: list[tuple[str, KeyPath, object]] = [
    ("entry id with trailing newline", (*P, "id"), "paperless.documents\n"),
    ("audience with trailing newline", (*P, "audience"), "mcp-paperless\n"),
    ("ui public url with trailing newline", (*UI, "public_url"), "https://flow.example.org/\n"),
    # top level
    ("unknown top-level field", ("members",), []),
    ("wrong format", ("format",), "papaia.platform-services/2"),
    ("missing format", ("format",), DROP),
    ("missing generated_at", ("generated_at",), DROP),
    ("generated_at not a timestamp", ("generated_at",), "yesterday"),
    ("addon_api below generation 7", ("addon_api",), 6),
    ("missing identity", ("identity",), DROP),
    ("issuer with credentials", ("identity", "issuer"), "https://u:p@auth.example.org/realms/x"),
    ("token endpoint with query", ("identity", "token_endpoint_internal"), "http://kc:8080/t?x=1"),
    ("missing services", ("services",), DROP),
    ("missing models", ("models",), DROP),
    ("unknown security profile", ("security_profile",), "relaxed"),
    ("ca outside kritis", (*P, "ca"), "/run/papaia/pki/ca.pem"),
    # delegation lifetime
    ("delegations idle 366", ("delegations", "idle_days"), 366),
    ("delegations max 366", ("delegations", "max_days"), 366),
    ("delegations max 400", ("delegations", "max_days"), 400),
    ("delegations idle zero", ("delegations", "idle_days"), 0),
    ("delegations max negative", ("delegations", "max_days"), -1),
    ("delegations idle not an integer", ("delegations", "idle_days"), 90.5),
    ("delegations idle as text", ("delegations", "idle_days"), "90"),
    ("delegations idle null", ("delegations", "idle_days"), None),
    ("delegations not an object", ("delegations",), [90, 180]),
    ("delegations unknown field", ("delegations", "purposes"), ["flow.run"]),
    # branding
    ("branding without name", ("branding", "name"), DROP),
    ("branding name too long", ("branding", "name"), "x" * 61),
    ("branding logo hash not sha256", ("branding", "logo_sha256"), "abc"),
    ("branding raw logo field", ("branding", "logo"), "data:image/png;base64,AAAA"),
    ("branding contact without name", ("branding", "contact", "name"), DROP),
    ("branding contact mail malformed", ("branding", "contact", "mail"), "not-a-mail"),
    ("branding contact unknown field", ("branding", "contact", "sub"), "4c0a"),
    # platform notices
    ("notice with unknown level", ("platform_notices", 0, "level"), "error"),
    ("notice without text", ("platform_notices", 0, "text"), DROP),
    ("notice text missing en", ("platform_notices", 0, "text", "en"), DROP),
    ("notice bad id", ("platform_notices", 0, "id"), "Test Mode"),
    # models
    ("model alias with wildcard", ("models", 0, "alias"), "provider/*"),
    ("model alias with space", ("models", 0, "alias"), "local chat"),
    ("model alias starting with dash", ("models", 0, "alias"), "-local"),
    ("model alias too long", ("models", 0, "alias"), "m" * 129),
    ("model unknown feature", ("models", 0, "features"), ["telepathy"]),
    ("model context too small", ("models", 0, "context"), 512),
    ("model unknown data class", ("models", 0, "max_class"), "secret"),
    ("model target not hex", ("models", 0, "target"), "z" * 64),
    ("model target in capitals", ("models", 0, "target"), "0F" * 32),
    ("model target with a prefix", ("models", 0, "target"), "sha256:" + "0f" * 32),
    ("model target too short", ("models", 0, "target"), "0f" * 31),
    ("model target with a line break", ("models", 0, "target"), "0f" * 32 + "\n"),
    ("model target null", ("models", 0, "target"), None),
    ("model unknown field", ("models", 0, "endpoint"), "http://localai:8080/v1"),
    # entry
    ("entry unknown field", (*P, "storage"), {"personal_data": True}),
    ("entry missing id", (*P, "id"), DROP),
    ("entry bad id", (*P, "id"), "Paperless Documents"),
    ("entry missing provider", (*P, "provider"), DROP),
    ("entry bad provider", (*P, "provider"), "core:"),
    ("entry missing version", (*P, "version"), DROP),
    ("entry unknown kind", (*P, "kind"), "flow_provider"),
    ("entry missing title", (*P, "title"), DROP),
    ("entry title missing de", (*P, "title", "de"), DROP),
    ("entry missing identity", (*P, "identity"), DROP),
    ("entry empty identity", (*P, "identity"), []),
    ("entry unknown identity kind", (*P, "identity"), ["robot"]),
    ("entry duplicate identity kind", (*P, "identity"), ["person", "person"]),
    ("entry missing content_hash", (*P, "content_hash"), DROP),
    ("entry bad content_hash", (*P, "content_hash"), "sha1:abc"),
    ("entry missing trust", (*P, "trust"), DROP),
    ("entry unknown trust", (*P, "trust"), "user"),
    ("entry unknown state", (*P, "state"), "paused"),
    ("mcp entry without address", (*P, "address"), DROP),
    ("mcp entry without audience", (*P, "audience"), DROP),
    ("mcp entry without operations", (*P, "operations"), DROP),
    ("address with credentials", (*P, "address"), "http://user:pw@paperless-mcp:8000/mcp"),
    ("address with query", (*P, "address"), "http://paperless-mcp:8000/mcp?token=x"),
    ("address not http", (*P, "address"), "ftp://paperless-mcp/mcp"),
    ("audience outside naming rule", (*P, "audience"), "paperless"),
    ("azp bad client id", (*P, "azp"), ["Flow Engine"]),
    ("downstream bad id", (*P, "downstream"), ["Not An Id"]),
    ("unknown standard operation", (*P, "standard_operations"), ["grant_access"]),
    ("role without title", (*P, "roles", 0, "title"), DROP),
    ("role bad name", (*P, "roles", 0, "name"), "Paperless Admin"),
    # operation
    ("operation unknown field", (*OP_READ, "secret"), "x"),
    ("operation missing name", (*OP_READ, "name"), DROP),
    ("operation version zero", (*OP_READ, "version"), 0),
    ("operation missing title", (*OP_READ, "title"), DROP),
    ("operation unknown via", (*OP_READ, "via"), "grpc"),
    ("operation tools with method", (*OP_READ, "method"), "GET"),
    ("operation unknown effect", (*OP_READ, "effect"), "update"),
    ("operation missing effect", (*OP_READ, "effect"), DROP),
    ("operation unknown retry", (*OP_READ, "retry"), "always"),
    ("operation missing retry", (*OP_READ, "retry"), DROP),
    ("operation missing input schema", (*OP_READ, "input_schema"), DROP),
    ("operation input schema not a schema", (*OP_READ, "input_schema"), {"type": 12}),
    ("operation missing output schema", (*OP_READ, "output_schema"), DROP),
    ("operation unknown data class", (*OP_READ, "data_class_max"), "top_secret"),
    ("operation missing data class", (*OP_READ, "data_class_max"), DROP),
    ("operation declared class off the scale", (*OP_READ, "data_class_declared"), "secret"),
    ("operation declared class upper case", (*OP_READ, "data_class_declared"), "SPECIAL"),
    ("operation unknown rights check", (*OP_READ, "rights_check"), "client"),
    ("operation role hint too long", (*OP_READ, "role_hint"), "x" * 81),
    ("operation bad timeout", (*OP_READ, "timeout"), "30 seconds"),
    ("write operation without resource", (*OP_WRITE, "resource"), DROP),
    ("update without id_field", OP_WRITE, _without_id_field("write", "idempotent")),
    ("delete without id_field", OP_WRITE, _without_id_field("delete", "idempotent")),
    ("check without id_field", OP_WRITE, _without_id_field("check", "safe")),
    ("create resource without type", (*OP_CREATE, "resource", "type"), DROP),
    # event
    ("event missing payload schema", (*EVENT, "payload_schema"), DROP),
    ("event missing data class", (*EVENT, "data_class_max"), DROP),
    ("event bad name", (*EVENT, "name"), "Document Added!"),
    ("event unknown field", (*EVENT, "signature_key"), "k"),
    ("event declared class off the scale", (*EVENT, "data_class_declared"), "secret"),
    ("event declared class null", (*EVENT, "data_class_declared"), None),
    # ui entry
    ("ui kind without state", (*F, "state"), DROP),
    ("ui kind without ui list", (*F, "ui"), DROP),
    ("ui kind with empty ui list", (*F, "ui"), []),
    ("ui unknown field", (*UI, "members"), ["anna"]),
    ("ui missing id", (*UI, "id"), DROP),
    ("ui missing title", (*UI, "title"), DROP),
    ("ui title missing en", (*UI, "title", "en"), DROP),
    ("ui missing icon", (*UI, "icon"), DROP),
    ("ui bad icon", (*UI, "icon"), "../flow.svg"),
    ("ui missing order", (*UI, "order"), DROP),
    ("ui order not integer", (*UI, "order"), "40"),
    ("ui order negative", (*UI, "order"), -1),
    ("ui missing public_url", (*UI, "public_url"), DROP),
    ("ui public url over http", (*UI, "public_url"), "http://flow.example.org/"),
    ("ui public url with credentials", (*UI, "public_url"), "https://a:b@flow.example.org/"),
    ("ui public url with query", (*UI, "public_url"), "https://flow.example.org/?k=v"),
    ("ui missing visible_for_roles", (*UI, "visible_for_roles"), DROP),
    ("ui bad role name", (*UI, "visible_for_roles"), ["Flow Member"]),
    ("ui duplicate role", (*UI, "visible_for_roles"), ["flow-member", "flow-member"]),
    ("ui missing opens_in", (*UI, "opens_in"), DROP),
    ("ui unknown opens_in", (*UI, "opens_in"), "popup"),
    ("ui summary of 16 words", (*UI, "summary", "de"), " ".join(["Wort"] * 16)),
    ("ui example missing de", (*UI, "example", "de"), DROP),
    ("ui bad host_key", (*UI, "host_key"), "Flow_Host"),
    ("ui path protocol relative", (*UI, "path"), "//evil.example.org/"),
    ("ui admin_url absolute", (*UI, "admin_url"), "https://evil.example.org/admin"),
    ("ui admin_url protocol relative", (*UI, "admin_url"), "//evil.example.org/admin"),
    ("ui bad target name", (*UI, "targets", "Run Details"), {"pattern": "/runs"}),
    ("ui target without pattern", (*UI, "targets", "run", "pattern"), DROP),
    ("ui target pattern absolute url", (*UI, "targets", "run", "pattern"), "https://x.org/r"),
    ("ui target bad placeholder", (*UI, "targets", "run", "pattern"), "/runs/{Run Id}"),
    ("ui target after_done protocol relative", (*UI, "targets", "run", "after_done"), "//x"),
    ("ui target unknown field", (*UI, "targets", "run", "query"), "a=b"),
    ("header_identity is a manifest field only", (*P, "header_identity"), True),
]


@pytest.mark.parametrize(
    ("label", "path", "value"), INVALID, ids=[label for label, _, _ in INVALID]
)
def test_invalid_variants(label: str, path: KeyPath, value: object) -> None:
    assert errors(CHECK, mutate(EXAMPLE, path, value)) != [], label


def test_services_list_is_bounded() -> None:
    entry = EXAMPLE["services"][P[1]]
    too_many = [{**entry, "id": f"e{i}"} for i in range(501)]
    assert errors(CHECK, mutate(EXAMPLE, ("services",), too_many)) != []
