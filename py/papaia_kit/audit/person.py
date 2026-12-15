"""The person route of ``papaia-audit``: a person's own operations, without values.

``person_operations`` is the reference of the selection, the projection and the
order that ``GET /v1/me/operations`` of ``papaia-audit`` applies (``contract/audit.md``,
"Person route"); the shared vectors
``testing/vectors/audit-person-operations.v1.json`` hold the same cases.
``validate_person_page`` checks an answer of the route against
``audit.v1.schema.json#/$defs/person_operations_page`` before the personal area
shows it.
"""

from __future__ import annotations

import copy
from collections.abc import Iterable, Mapping
from functools import cache
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from papaia_kit.audit import AUDIT_SCHEMA_ID, AuditEventError, audit_schema

__all__ = [
    "PERSON_EFFECTS",
    "PERSON_PAGE_MAX",
    "PERSON_ROUTE",
    "PERSON_ROUTE_CALLER",
    "person_operations",
    "validate_person_page",
]

PERSON_ROUTE = "/v1/me/operations"
# The only caller of the route, as for ``/v1/me/reads``: it forwards the person's token.
PERSON_ROUTE_CALLER = "papaia-me"
# Effects the route answers. Reads and checks are not part of a person's
# activity: the trail holds them only as rejections or calls under a service
# account, and the route never turns into a read log.
PERSON_EFFECTS = frozenset({"write", "send", "delete"})
PERSON_PAGE_MAX = 100
_PAGE_TARGET = f"{AUDIT_SCHEMA_ID}#/$defs/person_operations_page"
_MAX_PROBLEMS = 20


def _selected(row: Mapping[str, Any], sub: str) -> bool:
    return (
        row.get("event") == "operation"
        and row.get("role") == "server"
        and row.get("identity_kind") == "person"
        and row.get("sub") == sub
        and row.get("effect") in PERSON_EFFECTS
        and isinstance(row.get("catalog_id"), str)
        and isinstance(row.get("operation"), str)
    )


def _project(row: Mapping[str, Any]) -> dict[str, Any]:
    item: dict[str, Any] = {
        "time": row["time"],
        "catalog_id": row["catalog_id"],
        "operation": row["operation"],
        "effect": row["effect"],
        "result": row["result"],
        "correlation_id": row["correlation_id"],
    }
    object_ref = row.get("object_ref")
    if isinstance(object_ref, Mapping) and isinstance(object_ref.get("type"), str):
        item["object_type"] = object_ref["type"]
    if isinstance(row.get("data_class"), str):
        item["data_class"] = row["data_class"]
    return item


def _order(row: Mapping[str, Any]) -> tuple[str, str, int]:
    seq = row.get("seq")
    return (str(row["time"]), str(row.get("source", "")), seq if isinstance(seq, int) else 0)


def person_operations(rows: Iterable[Mapping[str, Any]], sub: str) -> list[dict[str, Any]]:
    """The ``operations`` of the person route for ``sub`` over stored rows, newest first.

    Selected are rows with ``event: operation``, ``role: server``,
    ``identity_kind: person``, the given ``sub`` and an effect in
    ``PERSON_EFFECTS``; each becomes ``time``, ``catalog_id``, ``operation``,
    ``effect``, ``result``, ``correlation_id`` and, when the row has them,
    ``object_type`` (the type of ``object_ref``, never its id) and
    ``data_class``. The order is ``time``, then ``source``, then ``seq``, each
    descending. A route serves the list in pages of at most
    ``PERSON_PAGE_MAX`` operations with ``next_page_token``.
    """
    if not sub:
        raise ValueError("sub is empty: the route takes the person from the token")
    chosen = sorted((r for r in rows if _selected(r, sub)), key=_order, reverse=True)
    return [_project(row) for row in chosen]


@cache
def _page_validator() -> Draft202012Validator:
    registry: Registry[Any] = Registry().with_resource(
        AUDIT_SCHEMA_ID, Resource.from_contents(copy.deepcopy(audit_schema()))
    )
    return Draft202012Validator({"$ref": _PAGE_TARGET}, registry=registry)


def validate_person_page(page: object) -> None:
    """Check an answer of the person route; raise :class:`AuditEventError` if it fails.

    Problems name the place and the rule, never a value.
    """
    errors = sorted(
        _page_validator().iter_errors(page),
        key=lambda e: [str(p) for p in e.absolute_path],
    )
    if errors:
        problems: list[str] = []
        for error in errors:
            place = "$" + "".join(
                f"[{p}]" if isinstance(p, int) else f".{p}" for p in error.absolute_path
            )
            problem = f"{place}: {error.validator}"
            if problem not in problems:
                problems.append(problem)
        raise AuditEventError(problems[:_MAX_PROBLEMS])
