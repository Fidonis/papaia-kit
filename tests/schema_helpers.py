"""Helpers for the schema tests: load a schema and its example, mutate a copy."""

from __future__ import annotations

import copy
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from tests.conftest import REPO_ROOT

SCHEMAS = REPO_ROOT / "schemas"
EXAMPLES = REPO_ROOT / "contract" / "examples"

Key = str | int
KeyPath = tuple[Key, ...]

CONDITIONALS = frozenset({"if", "then", "else", "not"})

# Marker for "remove this key" in a mutation.
DROP = object()


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def validator(schema_file: str) -> Draft202012Validator:
    schema = load_json(SCHEMAS / schema_file)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def mutate(document: Any, path: KeyPath, value: object) -> Any:
    """Copy of `document` with the value at `path` replaced (or removed with DROP)."""
    result = copy.deepcopy(document)
    parent = result
    for key in path[:-1]:
        parent = parent[key]
    last = path[-1]
    if value is DROP:
        del parent[last]
    else:
        parent[last] = copy.deepcopy(value)
    return result


def errors(check: Draft202012Validator, document: Any) -> list[str]:
    return [
        f"{'/'.join(str(p) for p in e.absolute_path)}: {e.message}"
        for e in check.iter_errors(document)
    ]


def walk_object_schemas(node: Any, where: str = "#") -> Iterator[tuple[str, dict[str, Any]]]:
    """Every subschema that declares `properties`, with its JSON pointer.

    Conditional subschemas (`if`/`then`/`else`/`not`) only narrow fields declared elsewhere, so
    they are not object definitions of their own and are skipped.
    """
    if isinstance(node, dict):
        if "properties" in node:
            yield where, node
        for key, child in node.items():
            if key not in CONDITIONALS:
                yield from walk_object_schemas(child, f"{where}/{key}")
    elif isinstance(node, list):
        for index, child in enumerate(node):
            yield from walk_object_schemas(child, f"{where}/{index}")


def property_names(node: Any) -> Iterator[str]:
    for _, schema in walk_object_schemas(node):
        yield from schema["properties"]


def unguarded_end_anchors(node: Any, where: str = "#") -> Iterator[str]:
    """Patterns with a `$` that a trailing newline can pass.

    Python's `re` lets `$` match before a final newline; ECMA-262 does not. Every `$` is
    followed by `(?!\\n)` so that both engines reject `"value\\n"`.
    """
    if isinstance(node, dict):
        pattern = node.get("pattern")
        if isinstance(pattern, str) and pattern.count("$") != pattern.count("$(?!\\n)"):
            yield f"{where}/pattern"
        for key, child in node.items():
            yield from unguarded_end_anchors(child, f"{where}/{key}")
    elif isinstance(node, list):
        for index, child in enumerate(node):
            yield from unguarded_end_anchors(child, f"{where}/{index}")
