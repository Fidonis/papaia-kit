"""Manifest section ``exposes:`` (schema ``exposes.v1``) and its normative description."""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Iterator
from functools import cache
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator

from tests.conftest import REPO_ROOT

SCHEMA_PATH = REPO_ROOT / "schemas" / "exposes.v1.schema.json"
CHANGELOG_PATH = REPO_ROOT / "schemas" / "CHANGELOG.md"
DOC_PATH = REPO_ROOT / "contract" / "exposes.md"
EXAMPLES_DIR = REPO_ROOT / "contract" / "examples"
EXAMPLE_MANIFESTS = ("paperless", "flow", "studio")
KINDS = ("mcp", "rest", "ui", "me")

Json = dict[str, Any]


@cache
def schema() -> Json:
    loaded: Json = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return loaded


@cache
def validator() -> Draft202012Validator:
    return Draft202012Validator(schema())


def is_valid(instance: object) -> bool:
    return validator().is_valid(instance)


def error_text(instance: object) -> str:
    return "\n".join(
        f"{'/'.join(map(str, e.absolute_path))}: {e.message}"
        for e in validator().iter_errors(instance)
    )


# --- valid building blocks ----------------------------------------------------


def text(de: str, en: str) -> Json:
    return {"de": de, "en": en}


def operation(name: str, effect: str = "read", **extra: Any) -> Json:
    op: Json = {
        "name": name,
        "version": 1,
        "title": text(f"Titel {name}", f"Title {name}"),
        "via": "tools",
        "effect": effect,
        "retry": "safe" if effect == "read" else "at_most_once",
        "input_schema": {
            "type": "object",
            "properties": {"document_id": {"type": "integer"}},
            "additionalProperties": False,
        },
        "output_schema": {"type": "object"},
        "data_class_max": "confidential",
        "rights_check": "server",
    }
    if effect in ("write", "delete", "check"):
        op["resource"] = {"type": "document", "id_field": "document_id"}
    op.update(extra)
    return op


def mcp_entry() -> Json:
    return {
        "id": "paperless.documents",
        "kind": "mcp",
        "title": text("Dokumente", "Documents"),
        "address": {"service": "paperless-mcp", "port": 8000, "scheme": "http", "path": "/mcp"},
        "audience": "mcp-paperless",
        "identity": ["person", "service"],
        "standard_operations": ["describe_access", "check_access"],
        "operations": [
            operation("search_documents"),
            operation("describe_access"),
            operation("add_note", "write"),
            operation("check_access", "check", rights_check="server"),
        ],
    }


def rest_entry() -> Json:
    return {
        "id": "flow.runs",
        "kind": "rest",
        "title": text("Abläufe", "Workflows"),
        "address": {"service": "papaia-flow-api", "port": 8080},
        "audience": "flow",
        "identity": ["person"],
        "operations": [
            operation(
                "start_run",
                "write",
                via="rest",
                method="POST",
                path="/api/v1/workflows/{workflow_id}/runs",
                resource={"type": "workflow", "id_field": "workflow_id"},
            ),
            operation("list_tasks", via="rest", method="GET", path="/api/v1/me/tasks"),
        ],
    }


def ui_entry() -> Json:
    return {
        "id": "flow.console",
        "kind": "ui",
        "title": text("Flow", "Flow"),
        "identity": ["person"],
        "ui": [
            {
                "id": "flow",
                "title": text("Flow", "Flow"),
                "summary": text("Abläufe bauen und verfolgen", "Build and track flows"),
                "icon": "flow",
                "order": 30,
                "host_key": "flow",
                "path": "/",
                "visible_for_roles": ["flow-member", "flow-admin"],
                "targets": {"run": {"pattern": "/runs/{run_id}", "after_done": "/runs"}},
                "opens_in": "same_tab",
            }
        ],
    }


def me_entry() -> Json:
    return {
        "id": "flow.me",
        "kind": "me",
        "title": text("Flow in Mein Bereich", "Flow in my area"),
        "address": {"service": "papaia-flow-api", "port": 8080, "path": "/api/me"},
        "audience": "flow",
        "identity": ["person"],
    }


def full_entry() -> Json:
    """A ``rest`` entry that carries every optional section."""
    entry = rest_entry()
    entry.update(
        {
            "description": text("Startet Abläufe.", "Starts workflows."),
            "events": [
                {
                    "name": "flow.run.finished",
                    "version": 1,
                    "title": text("Lauf beendet", "Run finished"),
                    "payload_schema": {"type": "object"},
                    "data_class_max": "internal",
                }
            ],
            "downstream": ["paperless.documents", {"kind": "catalog_sources"}],
            "roles": [{"name": "flow-admin", "title": text("Flow verwalten", "Manage Flow")}],
            "service_accounts": [
                {
                    "id": "svc-flow-events",
                    "purpose": text("Rechnungseingang", "Incoming invoices"),
                    "owner_sub": "${PAPAIA_FLOW_EVENTS_OWNER}",
                    "deputy_sub": "${PAPAIA_FLOW_EVENTS_DEPUTY}",
                    "roles": [],
                    "audiences": ["mcp-paperless"],
                    "effects": ["read"],
                    "realm_management_roles": [],
                    "credential": "private_key_jwt",
                }
            ],
            "delegation": {
                "purposes": ["flow.run"],
                "max_idle_days": 90,
                "max_age_days": 180,
            },
            "models": {
                "needs": [
                    {
                        "alias": "papaia-structured",
                        "features": ["chat", "json_schema"],
                        "min_context": 8192,
                        "max_class": "confidential",
                    }
                ]
            },
            "requires": {"addon_api": [12], "addons": [{"id": "papaia-data", "optional": True}]},
            "volumes": [
                {"name": "flow-db", "backup": "include"},
                {
                    "name": "flow-delegation-key",
                    "backup": "exclude",
                    "reason": text("Vollmachtsschlüssel", "Delegation key"),
                },
            ],
            "export": {"exit": {"format": "papaia.flow-export/1", "schema": "schemas/exit.json"}},
            "storage": {
                "personal_data": True,
                "retention": {"days": 1095},
                "categories": [
                    {
                        "id": "runs",
                        "title": text("Läufe", "Runs"),
                        "purpose": text("Nachweis der Läufe", "Record of runs"),
                        "legal_basis": text("Art. 6 Abs. 1 lit. f", "Art. 6(1)(f)"),
                        "retention": {"days": 1095},
                        "data_class": "personal",
                        "erasure": "retention",
                    },
                    {
                        "id": "approvals",
                        "title": text("Freigaben", "Approvals"),
                        "purpose": text("Nachweis", "Evidence"),
                        "legal_basis": text("Art. 6 Abs. 1 lit. c", "Art. 6(1)(c)"),
                        "retention": {"until": "legal_obligation"},
                        "data_class": "personal",
                        "erasure": "on_request",
                        "on_request": {
                            "action": "erase-approvals",
                            "way": text("Antrag im Manager", "Request in the manager"),
                            "responsible": text("Flow-Verwaltung", "Flow administration"),
                        },
                    },
                ],
                "secrets": [{"kind": "file", "location": "flow-delegation-key"}],
            },
        }
    )
    return entry


BASES = {
    "mcp": mcp_entry,
    "rest": rest_entry,
    "ui": ui_entry,
    "me": me_entry,
    "full": full_entry,
}


# --- path helpers -------------------------------------------------------------


def _parent(doc: Any, path: str) -> tuple[Any, str | int]:
    parts: list[str | int] = [int(p) if p.isdigit() else p for p in path.split("/")]
    node = doc
    for part in parts[:-1]:
        node = node[part]
    return node, parts[-1]


def without(base: str, path: str) -> list[Json]:
    entry = BASES[base]()
    node, key = _parent(entry, path)
    del node[key]
    return [entry]


def with_value(base: str, path: str, value: Any) -> list[Json]:
    entry = BASES[base]()
    node, key = _parent(entry, path)
    node[key] = copy.deepcopy(value)
    return [entry]


def with_unknown(base: str, path: str) -> list[Json]:
    entry = BASES[base]()
    node: Any = entry
    if path:
        node, key = _parent(entry, path)
        node = node[key]
    node["unexpected"] = True
    return [entry]


# --- schema file --------------------------------------------------------------


def test_schema_is_valid_json_schema_2020_12() -> None:
    doc = schema()
    assert doc["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    Draft202012Validator.check_schema(doc)


def test_schema_id_names_the_file() -> None:
    assert schema()["$id"].endswith("/" + SCHEMA_PATH.name)


def test_schema_version_names_the_messenger_purpose() -> None:
    assert schema()["x-papaia-schema-version"] == "1.6.0"


def test_schema_version_string_has_a_changelog_entry() -> None:
    version = schema()["x-papaia-schema-version"]
    assert re.fullmatch(r"1\.\d+\.\d+", version), "major version 1 belongs to exposes.v1"
    changelog = CHANGELOG_PATH.read_text(encoding="utf-8")
    assert re.search(rf"^## exposes\.v1 {re.escape(version)} ", changelog, re.MULTILINE)


# Keywords whose subschemas select or constrain instances already described
# elsewhere; they define no object of their own.
_CONDITION_KEYWORDS = ("if", "then", "else", "not", "contains")


def _objects(node: Any, where: str = "#") -> Iterator[tuple[str, Json]]:
    if isinstance(node, dict):
        if "properties" in node:
            yield where, node
        for key, value in node.items():
            if key in ("const", "enum", "default", "examples", *_CONDITION_KEYWORDS):
                continue
            yield from _objects(value, f"{where}/{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _objects(value, f"{where}/{index}")


def test_every_object_in_the_schema_rejects_unknown_fields() -> None:
    open_objects = [
        where
        for where, node in _objects(schema())
        if node.get("additionalProperties") is not False
        and node.get("unevaluatedProperties") is not False
        # The schemas README allows an open object only when the schema says why.
        and not str(node.get("$comment", "")).startswith("open object: ")
    ]
    assert open_objects == []


# --- valid examples -----------------------------------------------------------


@pytest.mark.parametrize("base", sorted(BASES))
def test_building_blocks_are_valid(base: str) -> None:
    entries = [BASES[base]()]
    assert is_valid(entries), error_text(entries)


def test_responsible_person_may_be_a_subject_instead_of_a_placeholder() -> None:
    entries = with_value("full", "service_accounts/0/owner_sub", "4c0a5d1e-7b7e-4c43-9b8e-2f1d3c")
    assert is_valid(entries), error_text(entries)


def _doc_examples() -> list[Any]:
    blocks = re.findall(r"```yaml\n(.*?)```", DOC_PATH.read_text(encoding="utf-8"), re.DOTALL)
    return [yaml.safe_load(block) for block in blocks]


def test_description_has_examples() -> None:
    assert len(_doc_examples()) >= len(KINDS)


def test_description_examples_validate() -> None:
    failures = []
    for index, example in enumerate(_doc_examples()):
        if not isinstance(example, dict) or set(example) != {"exposes"}:
            failures.append(f"example {index}: not one manifest section exposes:")
        elif not is_valid(example["exposes"]):
            failures.append(f"example {index}:\n{error_text(example['exposes'])}")
    assert failures == []


def test_description_has_one_example_per_kind() -> None:
    kinds = {entry["kind"] for example in _doc_examples() for entry in example["exposes"]}
    assert kinds == set(KINDS)


def test_description_covers_every_entry_field() -> None:
    prose = DOC_PATH.read_text(encoding="utf-8")
    fields = schema()["$defs"]["Entry"]["properties"]
    missing = [name for name in fields if f"`{name}`" not in prose]
    assert missing == []


def test_description_covers_the_nine_contract_topics() -> None:
    headings = set(re.findall(r"^### (.+)$", DOC_PATH.read_text(encoding="utf-8"), re.MULTILINE))
    topics = {
        "Discovery",
        "Capability description",
        "Read and write",
        "Identity propagation",
        "Rights check",
        "Data classes",
        "Audit",
        "Error model",
        "Versioning",
    }
    assert topics <= headings


def test_description_states_the_rules_for_embedded_schemas() -> None:
    prose = DOC_PATH.read_text(encoding="utf-8")
    assert "MUST NOT resolve remote references" in prose
    assert "regular expression" in prose


def test_description_forbids_identifiers_in_embedded_schemas() -> None:
    prose = DOC_PATH.read_text(encoding="utf-8")
    assert "An embedded schema MUST NOT contain `$id`" in prose
    assert "`$recursiveRef` and `$recursiveAnchor`" in prose


def test_description_binds_delegation_to_the_purpose_holder() -> None:
    prose = DOC_PATH.read_text(encoding="utf-8")
    assert "`delegation` is allowed only in the manifest of the purpose's holder" in prose
    assert "`flow.*` only for Flow (client `flow-engine`)" in prose
    assert "`assist.*` only for the assistant (client `assist-gate`)" in prose
    checks = prose.split("## Checks beyond the schema", 1)[1].split("\n## ", 1)[0]
    assert "- `delegation` is declared only by the holder of each of its purposes" in checks
    assert "Only modules with this field may hold delegations" not in prose


def test_description_limits_me_entries_to_persons() -> None:
    prose = DOC_PATH.read_text(encoding="utf-8")
    assert "Entries of kind `me` accept only `person`" in prose


@pytest.mark.parametrize(("idle", "age"), [(365, 365), (90, 180), (1, 1), (7, 30)])
def test_delegation_lifetime_up_to_365_days_is_accepted(idle: int, age: int) -> None:
    entries = full_entry()
    entries["delegation"].update(max_idle_days=idle, max_age_days=age)
    assert is_valid([entries]), error_text([entries])


def test_description_states_the_delegation_lifetime_bounds() -> None:
    prose = DOC_PATH.read_text(encoding="utf-8")
    assert "`max_idle_days` and `max_age_days` are each at most 365" in prose
    assert "never computes an expiry date from these declared values" in prose
    assert "max_idle_days is at most 30" not in prose.replace("`", "")


def test_description_lists_the_fixed_delegation_purposes() -> None:
    prose = DOC_PATH.read_text(encoding="utf-8")
    purposes = schema()["$defs"]["DelegationPurpose"]["enum"]
    assert "messenger.start" in purposes
    for purpose in purposes:
        assert f"`{purpose}`" in prose


def test_description_states_the_healthz_contract() -> None:
    prose = DOC_PATH.read_text(encoding="utf-8")
    assert "`/healthz`" in prose
    assert "revocations_age_seconds" in prose


# --- round trip of example manifests ------------------------------------------


def _manifest(name: str) -> Json:
    loaded: Json = yaml.safe_load(
        (EXAMPLES_DIR / f"{name}.papaia-app.yaml").read_text(encoding="utf-8")
    )
    return loaded


@pytest.mark.parametrize("name", EXAMPLE_MANIFESTS)
def test_example_manifest_validates(name: str) -> None:
    exposes = _manifest(name)["exposes"]
    assert exposes, "every declaration carries at least one entry"
    assert is_valid(exposes), error_text(exposes)


@pytest.mark.parametrize("name", EXAMPLE_MANIFESTS)
def test_example_manifest_round_trips(name: str) -> None:
    exposes = _manifest(name)["exposes"]
    as_json = json.loads(json.dumps(exposes, ensure_ascii=False, sort_keys=True))
    as_yaml = yaml.safe_load(yaml.safe_dump(as_json, allow_unicode=True, sort_keys=False))
    assert as_json == exposes
    assert as_yaml == exposes
    assert is_valid(as_json), error_text(as_json)


@pytest.mark.parametrize("name", EXAMPLE_MANIFESTS)
def test_example_manifest_ids_are_unique(name: str) -> None:
    ids = [entry["id"] for entry in _manifest(name)["exposes"]]
    assert len(ids) == len(set(ids))


def _operations(name: str) -> dict[str, str]:
    return {
        op["name"]: op["effect"]
        for entry in _manifest(name)["exposes"]
        for op in entry.get("operations", [])
    }


def test_flow_example_declares_the_default_delegation_lifetime() -> None:
    (entry,) = [e for e in _manifest("flow")["exposes"] if "delegation" in e]
    assert entry["delegation"]["max_idle_days"] == 90
    assert entry["delegation"]["max_age_days"] == 180


def test_paperless_declares_its_writing_tools() -> None:
    effects = _operations("paperless")
    assert effects["upload_document"] == "write"
    assert effects["update_document"] == "write"
    assert effects["add_note"] == "write"
    assert effects["delete_document"] == "delete"


def test_flow_offers_rest_instead_of_flow_provider() -> None:
    entries = _manifest("flow")["exposes"]
    assert all(entry["kind"] in KINDS for entry in entries)
    rest = [entry for entry in entries if entry["kind"] == "rest"]
    names = {op["name"] for entry in rest for op in entry["operations"]}
    assert {"start_run", "send_signal", "list_tasks"} <= names


# --- invalid examples: one per required field ---------------------------------

REQUIRED = [
    *(("mcp", path) for path in ("id", "kind", "title", "identity", "address", "audience")),
    ("mcp", "operations"),
    ("mcp", "standard_operations"),
    ("mcp", "address/service"),
    ("mcp", "address/port"),
    *(
        ("mcp", f"operations/0/{field}")
        for field in (
            "name",
            "version",
            "title",
            "via",
            "effect",
            "retry",
            "input_schema",
            "output_schema",
            "data_class_max",
            "rights_check",
        )
    ),
    ("mcp", "operations/2/resource"),
    ("mcp", "operations/2/resource/type"),
    ("rest", "address"),
    ("rest", "audience"),
    ("rest", "operations"),
    ("rest", "operations/0/method"),
    ("rest", "operations/0/path"),
    ("me", "address"),
    ("me", "audience"),
    ("ui", "ui"),
    *(
        ("ui", f"ui/0/{field}")
        for field in (
            "id",
            "title",
            "summary",
            "icon",
            "order",
            "host_key",
            "path",
            "visible_for_roles",
        )
    ),
    ("ui", "ui/0/targets/run/pattern"),
    *(
        ("full", f"service_accounts/0/{field}")
        for field in (
            "id",
            "purpose",
            "owner_sub",
            "deputy_sub",
            "audiences",
            "effects",
            "credential",
        )
    ),
    ("full", "events/0/name"),
    ("full", "events/0/version"),
    ("full", "events/0/title"),
    ("full", "events/0/payload_schema"),
    ("full", "events/0/data_class_max"),
    ("full", "roles/0/name"),
    ("full", "roles/0/title"),
    ("full", "delegation/purposes"),
    ("full", "delegation/max_idle_days"),
    ("full", "delegation/max_age_days"),
    ("full", "models/needs"),
    *(
        ("full", f"models/needs/0/{field}")
        for field in ("alias", "features", "min_context", "max_class")
    ),
    ("full", "requires/addon_api"),
    ("full", "requires/addons/0/id"),
    ("full", "requires/addons/0/optional"),
    ("full", "volumes/0/name"),
    ("full", "volumes/0/backup"),
    ("full", "volumes/1/reason"),
    ("full", "export"),
    ("full", "export/exit"),
    ("full", "export/exit/format"),
    ("full", "export/exit/schema"),
    ("full", "storage/personal_data"),
    ("full", "storage/categories"),
    ("full", "storage/retention"),
    *(
        ("full", f"storage/categories/0/{field}")
        for field in ("id", "title", "purpose", "legal_basis", "retention", "data_class", "erasure")
    ),
    ("full", "storage/categories/1/on_request"),
    ("full", "storage/categories/1/on_request/action"),
    ("full", "storage/categories/1/on_request/way"),
    ("full", "storage/categories/1/on_request/responsible"),
    ("full", "storage/secrets/0/kind"),
    ("full", "storage/secrets/0/location"),
]


@pytest.mark.parametrize(("base", "path"), REQUIRED, ids=[f"{b}:{p}" for b, p in REQUIRED])
def test_missing_required_field_is_rejected(base: str, path: str) -> None:
    assert is_valid([BASES[base]()])
    assert not is_valid(without(base, path))


UNKNOWN = [
    ("mcp", ""),
    ("mcp", "title"),
    ("mcp", "address"),
    ("mcp", "operations/0"),
    ("mcp", "operations/2/resource"),
    ("ui", "ui/0"),
    ("ui", "ui/0/targets/run"),
    ("full", "events/0"),
    ("full", "roles/0"),
    ("full", "service_accounts/0"),
    ("full", "delegation"),
    ("full", "models"),
    ("full", "models/needs/0"),
    ("full", "requires"),
    ("full", "requires/addons/0"),
    ("full", "volumes/0"),
    ("full", "export"),
    ("full", "export/exit"),
    ("full", "storage"),
    ("full", "storage/retention"),
    ("full", "storage/categories/0"),
    ("full", "storage/categories/1/on_request"),
    ("full", "storage/secrets/0"),
    ("full", "downstream/1"),
]


@pytest.mark.parametrize(("base", "path"), UNKNOWN, ids=[f"{b}:{p or '.'}" for b, p in UNKNOWN])
def test_unknown_field_is_rejected(base: str, path: str) -> None:
    assert not is_valid(with_unknown(base, path))


SUMMARY_16_WORDS = " ".join(["Wort"] * 16)

INVALID_VALUES = [
    ("kind flow_provider removed", "rest", "kind", "flow_provider"),
    ("trust is set by the core", "mcp", "trust", "platform"),
    ("no branding per add-on", "ui", "branding", {"name": "x"}),
    ("id upper case", "mcp", "id", "Paperless"),
    ("id too long", "mcp", "id", "a" * 129),
    ("audience removed name data", "rest", "audience", "data"),
    ("audience removed name wiki-mcp", "rest", "audience", "wiki-mcp"),
    ("audience exchange scope", "rest", "audience", "aud-mcp-paperless"),
    ("identity empty", "mcp", "identity", []),
    ("identity unknown", "mcp", "identity", ["robot"]),
    ("identity repeated", "mcp", "identity", ["person", "person"]),
    ("port zero", "mcp", "address/port", 0),
    ("scheme ftp", "mcp", "address/scheme", "ftp"),
    ("address path traversal", "mcp", "address/path", "/a/../b"),
    ("service name with dot", "mcp", "address/service", "evil.example.com"),
    ("operations empty", "mcp", "operations", []),
    ("effect unknown", "mcp", "operations/0/effect", "execute"),
    ("retry unknown", "mcp", "operations/0/retry", "always"),
    ("data class unknown", "mcp", "operations/0/data_class_max", "secret"),
    ("version zero", "mcp", "operations/0/version", 0),
    ("tools with method", "mcp", "operations/0/method", "GET"),
    ("input schema not object", "mcp", "operations/0/input_schema", {"type": "array"}),
    ("input schema invalid", "mcp", "operations/0/input_schema", {"type": 5}),
    ("output schema invalid", "mcp", "operations/0/output_schema", {"required": "x"}),
    ("rights check unknown", "mcp", "operations/0/rights_check", "client"),
    ("role hint too long", "mcp", "operations/0/role_hint", "x" * 81),
    ("timeout hours", "mcp", "operations/0/timeout", "5h"),
    ("rest path traversal", "rest", "operations/0/path", "/api/../admin"),
    ("rest method unknown", "rest", "operations/0/method", "TRACE"),
    ("standard operations unknown", "mcp", "standard_operations", ["list_everything"]),
    ("title empty", "mcp", "title", {}),
    ("title language unknown", "mcp", "title", {"fr": "Documents"}),
    ("title too long", "mcp", "title/de", "x" * 81),
    ("title with link", "mcp", "title/de", "siehe https://example.org"),
    ("title with www", "mcp", "title/en", "see www.example.org"),
    ("title with markup", "mcp", "title/de", "<b>Dokumente</b>"),
    ("title with markdown link", "mcp", "title/de", "[x](y)"),
    ("title with control character", "mcp", "title/de", "Doku\u0007mente"),
    ("title with zero width", "mcp", "title/de", "Doku\u200bmente"),
    ("title with direction change", "mcp", "title/de", "Doku\u202emente"),
    ("description too long", "full", "description/de", "x" * 301),
    ("summary over 15 words", "ui", "ui/0/summary/de", SUMMARY_16_WORDS),
    ("opens_in unknown", "ui", "ui/0/opens_in", "popup"),
    ("order negative", "ui", "ui/0/order", -1),
    ("visible_for_roles empty", "ui", "ui/0/visible_for_roles", []),
    ("public_url is set by the core", "ui", "ui/0/public_url", "https://flow.example.org/"),
    ("state is set by the core", "ui", "ui/0/state", "running"),
    ("target pattern absolute url", "ui", "ui/0/targets/run/pattern", "https://x/runs"),
    ("admin_url absolute", "ui", "ui/0/admin_url", "https://flow.example.org/admin"),
    ("ui entry with address", "ui", "address", {"service": "flow", "port": 8080}),
    ("ui entry with operations", "ui", "operations", [operation("list_runs")]),
    ("ui list on a non-ui entry", "rest", "ui", ui_entry()["ui"]),
    ("service account without svc prefix", "full", "service_accounts/0/id", "flow-directory"),
    ("service account removed prefs name", "full", "service_accounts/0/id", "svc-flow-prefs"),
    ("service account secret", "full", "service_accounts/0/credential", "client_secret"),
    ("service account no effects", "full", "service_accounts/0/effects", []),
    ("service account owner lower placeholder", "full", "service_accounts/0/owner_sub", "${x}"),
    ("service account audience scope", "full", "service_accounts/0/audiences", ["aud-flow"]),
    (
        "service account over 12 audiences",
        "full",
        "service_accounts/0/audiences",
        [f"mcp-s{i}" for i in range(13)],
    ),
    ("delegation idle over 365", "full", "delegation/max_idle_days", 366),
    ("delegation age over 365", "full", "delegation/max_age_days", 366),
    ("delegation idle zero", "full", "delegation/max_idle_days", 0),
    ("delegation age zero", "full", "delegation/max_age_days", 0),
    ("delegation idle not an integer", "full", "delegation/max_idle_days", 90.5),
    ("delegation without purposes", "full", "delegation/purposes", []),
    ("delegation purpose unknown", "full", "delegation/purposes", ["evil.anything"]),
    ("delegation purpose of no holder", "full", "delegation/purposes", ["flow.event"]),
    ("delegation purpose schedule (FLO-28)", "full", "delegation/purposes", ["flow.schedule"]),
    ("delegation purpose repeated", "full", "delegation/purposes", ["flow.run", "flow.run"]),
    (
        "delegation purpose with own title",
        "full",
        "delegation/purposes",
        [{"id": "flow.run", "title": text("Läufe", "Runs")}],
    ),
    ("me entry accepts a service", "me", "identity", ["person", "service"]),
    ("me entry for services only", "me", "identity", ["service"]),
    ("model alias with wildcard", "full", "models/needs/0/alias", "provider/*"),
    ("model alias with space", "full", "models/needs/0/alias", "local chat"),
    ("model alias starting with dash", "full", "models/needs/0/alias", "-local"),
    ("model alias starting with slash", "full", "models/needs/0/alias", "/local"),
    ("model alias too long", "full", "models/needs/0/alias", "m" * 129),
    ("model alias empty", "full", "models/needs/0/alias", ""),
    ("model feature unknown", "full", "models/needs/0/features", ["vision"]),
    ("model context small", "full", "models/needs/0/min_context", 512),
    ("addon api below 7", "full", "requires/addon_api", [6]),
    ("volume backup unknown", "full", "volumes/0/backup", "sometimes"),
    ("export format without version", "full", "export/exit/format", "papaia.flow-export"),
    ("storage personal without categories", "full", "storage/categories", []),
    ("retention empty", "full", "storage/retention", {}),
    ("retention zero days", "full", "storage/retention", {"days": 0}),
    ("erasure unknown", "full", "storage/categories/0/erasure", "never"),
    ("data class of category unknown", "full", "storage/categories/0/data_class", "secret"),
    ("downstream kind unknown", "full", "downstream/1", {"kind": "everything"}),
    ("event name upper case", "full", "events/0/name", "Run.Finished"),
    ("role name without module", "full", "roles/0/name", "admin"),
    ("secret kind unknown", "full", "storage/secrets/0/kind", "env"),
    *(
        (f"remote reference in {path}", "full", path, value)
        for path, value in (
            ("operations/0/input_schema/properties/r", {"$ref": "https://evil.example/x"}),
            ("operations/0/input_schema/properties/r", {"$ref": "other.json#/a"}),
            ("operations/0/input_schema/properties/r", {"$dynamicRef": "https://evil.example/x"}),
            ("operations/0/input_schema/$schema", "https://evil.example/meta"),
            ("operations/1/output_schema", {"items": [{"$ref": "//evil.example/x"}]}),
            ("events/0/payload_schema", {"$defs": {"a": {"$ref": "file:///etc/passwd"}}}),
        )
    ),
    *(
        (f"base or draft keyword in {path}", "full", path, value)
        for path, value in (
            ("operations/0/input_schema/$id", "https://evil.example/s"),
            ("operations/0/input_schema/$id", "urn:example:s"),
            ("operations/0/input_schema/$id", "s.json"),
            (
                "operations/0/input_schema/properties/r",
                {"$id": "https://json-schema.org/draft/2020-12/schema", "type": "string"},
            ),
            (
                "operations/1/output_schema",
                {"$defs": {"a": {"$id": "https://evil.example/x", "items": {"$ref": "#/x"}}}},
            ),
            ("operations/0/input_schema/properties/r", {"$recursiveRef": "https://evil.example/x"}),
            ("operations/0/input_schema/properties/r", {"$recursiveRef": "#"}),
            ("operations/0/input_schema/properties/r", {"$recursiveAnchor": "a"}),
        )
    ),
]

# Python's ``$`` also matches before a final line feed; every anchor must end the input
# in Python and in ECMA-262 alike.
TRAILING_NEWLINE = [
    ("mcp", "id", "paperless.documents"),
    ("mcp", "audience", "mcp-paperless"),
    ("rest", "audience", "flow"),
    ("mcp", "address/service", "paperless-mcp"),
    ("mcp", "address/path", "/mcp"),
    ("mcp", "operations/0/name", "search_documents"),
    ("mcp", "title/de", "Dokumente"),
    ("rest", "operations/0/path", "/api/v1/workflows/{workflow_id}/runs"),
    ("ui", "ui/0/summary/de", "Abläufe bauen und verfolgen"),
    ("ui", "ui/0/visible_for_roles/0", "flow-member"),
    ("full", "service_accounts/0/id", "svc-flow-events"),
    ("full", "service_accounts/0/owner_sub", "${PAPAIA_FLOW_EVENTS_OWNER}"),
    ("full", "service_accounts/0/deputy_sub", "4c0a5d1e-7b7e-4c43-9b8e-2f1d3c"),
    ("full", "service_accounts/0/purpose/en", "Incoming invoices"),
    ("full", "delegation/purposes/0", "flow.run"),
    ("full", "events/0/name", "flow.run.finished"),
    ("full", "export/exit/format", "papaia.flow-export/1"),
    ("full", "export/exit/schema", "schemas/exit.json"),
    ("full", "storage/categories/0/id", "runs"),
]


@pytest.mark.parametrize(
    ("base", "path", "value"), TRAILING_NEWLINE, ids=[f"{b}:{p}" for b, p, _ in TRAILING_NEWLINE]
)
def test_trailing_newline_is_rejected(base: str, path: str, value: str) -> None:
    entries = with_value(base, path, value)
    assert is_valid(entries), error_text(entries)
    assert not is_valid(with_value(base, path, value + "\n"))


def _patterns(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "pattern" and isinstance(value, str):
                yield value
            else:
                yield from _patterns(value)
    elif isinstance(node, list):
        for value in node:
            yield from _patterns(value)


END_OF_INPUT = "$(?![\\s\\S])"


def test_every_end_anchor_ends_the_input() -> None:
    loose = [
        pattern
        for pattern in _patterns(schema())
        if pattern.count("$") - pattern.count("\\$") != pattern.count(END_OF_INPUT)
    ]
    assert loose == []


def test_embedded_schema_may_use_local_references() -> None:
    entries = with_value(
        "full",
        "operations/0/input_schema",
        {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object",
            "$defs": {"id": {"type": "integer"}},
            "properties": {"workflow_id": {"$ref": "#/$defs/id"}},
        },
    )
    assert is_valid(entries), error_text(entries)


def test_embedded_schema_may_use_plain_anchors() -> None:
    entries = with_value(
        "full",
        "operations/0/input_schema",
        {
            "type": "object",
            "$defs": {"id": {"$anchor": "workflow-id", "type": "integer"}},
            "properties": {"workflow_id": {"$ref": "#workflow-id"}},
        },
    )
    assert is_valid(entries), error_text(entries)


@pytest.mark.parametrize(
    "alias", ["papaia-chat", "local-chat", "team/large:v2", "Model.A-1", "m" * 128]
)
def test_model_need_may_name_any_model_name(alias: str) -> None:
    entries = with_value("full", "models/needs/0/alias", alias)
    assert is_valid(entries), error_text(entries)


@pytest.mark.parametrize(
    ("label", "base", "path", "value"), INVALID_VALUES, ids=[c[0] for c in INVALID_VALUES]
)
def test_invalid_value_is_rejected(label: str, base: str, path: str, value: Any) -> None:
    assert not is_valid(with_value(base, path, value)), label


def test_on_request_only_with_erasure_on_request() -> None:
    entries = full_entry()
    category = entries["storage"]["categories"][0]
    category["on_request"] = entries["storage"]["categories"][1]["on_request"]
    assert not is_valid([entries])


def test_standard_operation_must_be_declared_as_operation() -> None:
    entry = mcp_entry()
    entry["operations"] = [op for op in entry["operations"] if op["name"] != "check_access"]
    assert not is_valid([entry])


def test_standard_operation_check_access_has_effect_check() -> None:
    entry = mcp_entry()
    for op in entry["operations"]:
        if op["name"] == "check_access":
            op["effect"] = "read"
            op["retry"] = "safe"
    assert not is_valid([entry])


def test_service_only_mcp_entry_needs_no_standard_operations() -> None:
    entry = mcp_entry()
    entry["identity"] = ["service"]
    del entry["standard_operations"]
    assert is_valid([entry]), error_text([entry])


def test_personal_data_requires_exit_export() -> None:
    entry = full_entry()
    del entry["export"]
    assert not is_valid([entry])
    entry["storage"] = {"personal_data": False}
    assert is_valid([entry]), error_text([entry])


@pytest.mark.parametrize("value", [{}, [], [{}]])
def test_section_must_be_a_non_empty_list_of_entries(value: object) -> None:
    assert not is_valid(value)


# --- header identity marker ---------------------------------------------------


@pytest.mark.parametrize("base", ["mcp", "rest", "ui", "me", "full"])
def test_header_identity_true_is_valid(base: str) -> None:
    entries = with_value(base, "header_identity", True)
    assert is_valid(entries), error_text(entries)


@pytest.mark.parametrize("base", ["mcp", "ui"])
def test_header_identity_false_is_valid(base: str) -> None:
    entries = with_value(base, "header_identity", False)
    assert is_valid(entries), error_text(entries)


@pytest.mark.parametrize("value", ["true", "false", "yes", 1, 0, None, [], {}, [True]], ids=repr)
def test_header_identity_must_be_a_boolean(value: object) -> None:
    assert not is_valid(with_value("ui", "header_identity", value))


def test_missing_header_identity_equals_false() -> None:
    marker = schema()["$defs"]["Entry"]["properties"]["header_identity"]
    assert marker["type"] == "boolean"
    assert marker["default"] is False
    assert "header_identity" not in schema()["$defs"]["Entry"]["required"]
    for build in BASES.values():
        entry = build()
        assert "header_identity" not in entry
        assert is_valid([entry]), error_text([entry])


def test_header_identity_needs_a_person() -> None:
    entry = mcp_entry()
    entry["identity"] = ["service"]
    del entry["standard_operations"]
    entry["header_identity"] = True
    assert not is_valid([entry])
    entry["header_identity"] = False
    assert is_valid([entry]), error_text([entry])


def test_description_lists_header_identity_next_to_delegation() -> None:
    prose = DOC_PATH.read_text(encoding="utf-8")
    table = prose.split("## Entry fields", 1)[1].split("\n## ", 1)[0]
    rows = [line.split("|")[1].strip() for line in table.splitlines() if line.startswith("| `")]
    assert rows[rows.index("`delegation`") + 1] == "`header_identity`"
    assert "## Header identity" in prose
    section = prose.split("## Header identity", 1)[1].split("\n## ", 1)[0]
    assert "`--allow-direct-port-access`" in section
    assert "also on `127.0.0.1`" in section
    assert "A missing field is `false`" in section


def test_paperless_example_marks_its_web_interface() -> None:
    entries = {entry["id"]: entry for entry in _manifest("paperless")["exposes"]}
    assert entries["paperless.web"]["header_identity"] is True
    assert "header_identity" not in entries["paperless.documents"]
