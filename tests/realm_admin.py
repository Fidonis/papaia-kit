"""A stand-in for the Keycloak admin API, served from a realm export.

It answers the read requests of ``papaia_kit.conformance.realm.read_realm_admin``
with the representations the admin API returns (ids instead of names in paths,
roles with ``containerId``, scope mappings with ``realmMappings`` and
``clientMappings``), so the admin reader and the export reader can be compared on
the same realm.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any
from urllib.parse import parse_qs, urlsplit

REALM_CONTAINER = "realm-container"


def _client_id(cid: str) -> str:
    return f"c-{cid}"


def _scope_id(name: str) -> str:
    return f"s-{name}"


def _role_id(owner: str | None, name: str) -> str:
    return f"r-{owner or 'realm'}-{name}"


class FakeAdmin:
    """Answers GET requests under ``<base>/admin/realms/<realm>``; records every request."""

    def __init__(self, export: Mapping[str, Any], base: str = "https://id.example.org") -> None:
        self.export = export
        self.base = base
        self.realm = str(export["realm"])
        self.requests: list[tuple[str, dict[str, str]]] = []
        self.overrides: dict[str, tuple[int, bytes]] = {}
        clients = export.get("clients", [])
        self.clients = {c["clientId"]: c for c in clients}
        self.scopes = {s["name"]: s for s in export.get("clientScopes", [])}
        roles = export.get("roles", {})
        self.realm_roles = {r["name"]: r for r in roles.get("realm", [])}
        self.client_roles = {
            cid: {r["name"]: r for r in rs} for cid, rs in roles.get("client", {}).items()
        }

    # -- representations -------------------------------------------------

    def _role(self, owner: str | None, name: str) -> dict[str, Any]:
        source = self.client_roles[owner][name] if owner else self.realm_roles[name]
        return {
            "id": _role_id(owner, name),
            "name": name,
            "composite": bool(source.get("composite", False)),
            "clientRole": owner is not None,
            "containerId": _client_id(owner) if owner else REALM_CONTAINER,
        }

    def _composites(self, role_id: str) -> list[dict[str, Any]]:
        for owner, table in [(None, self.realm_roles), *self.client_roles.items()]:
            for name, role in table.items():
                if _role_id(owner, name) != role_id:
                    continue
                comps = role.get("composites", {})
                found = [self._role(None, n) for n in comps.get("realm", [])]
                for cid, names in comps.get("client", {}).items():
                    found += [self._role(cid, n) for n in names]
                return found
        raise KeyError(role_id)

    def _scope_mappings(self, *, client: str | None = None, scope: str | None = None) -> Any:
        key, value = ("client", client) if client else ("clientScope", scope)
        realm_names: list[str] = []
        for entry in self.export.get("scopeMappings", []):
            if entry.get(key) == value:
                realm_names += entry.get("roles", [])
        mappings: dict[str, Any] = {}
        for owner, entries in self.export.get("clientScopeMappings", {}).items():
            names = [n for e in entries if e.get(key) == value for n in e.get("roles", [])]
            if names:
                mappings[owner] = {
                    "id": _client_id(owner),
                    "client": owner,
                    "mappings": [self._role(owner, n) for n in names],
                }
        body: dict[str, Any] = {}
        if realm_names:
            body["realmMappings"] = [self._role(None, n) for n in realm_names]
        if mappings:
            body["clientMappings"] = mappings
        return body

    @staticmethod
    def _page(items: list[Any], query: Mapping[str, list[str]]) -> list[Any]:
        first = int(query.get("first", ["0"])[0])
        size = int(query.get("max", ["100"])[0])
        return items[first : first + size]

    # -- dispatch ---------------------------------------------------------

    def _answer(self, path: str, query: Mapping[str, list[str]]) -> Any:  # noqa: PLR0911
        prefix = f"/admin/realms/{self.realm}"
        if not path.startswith(prefix):
            return None
        parts = path[len(prefix) :].strip("/").split("/")
        by_cid = {_client_id(c): c for c in self.clients}
        by_sid = {_scope_id(s): s for s in self.scopes}
        match parts:
            case ["clients"]:
                reps = [{**c, "id": _client_id(cid)} for cid, c in self.clients.items()]
                return self._page(reps, query)
            case ["clients", cid, "roles"] if cid in by_cid:
                owner = by_cid[cid]
                return [self._role(owner, n) for n in self.client_roles.get(owner, {})]
            case ["clients", cid, "scope-mappings"] if cid in by_cid:
                return self._scope_mappings(client=by_cid[cid])
            case ["client-scopes"]:
                return [{**s, "id": _scope_id(n)} for n, s in self.scopes.items()]
            case ["client-scopes", sid, "scope-mappings"] if sid in by_sid:
                return self._scope_mappings(scope=by_sid[sid])
            case ["roles"]:
                return self._page([self._role(None, n) for n in self.realm_roles], query)
            case ["roles-by-id", rid, "composites"]:
                return self._composites(rid)
            case ["client-policies", "policies"]:
                return self.export.get("clientPolicies", {"policies": []})
        return None

    def get(self, url: str, headers: Mapping[str, str], timeout: float) -> tuple[int, bytes]:
        self.requests.append((url, dict(headers)))
        if url in self.overrides:
            return self.overrides[url]
        parts = urlsplit(url)
        if f"{parts.scheme}://{parts.netloc}" != self.base:
            return 404, b"{}"
        answer = self._answer(parts.path, parse_qs(parts.query))
        if answer is None:
            return 404, b'{"error":"not found"}'
        return 200, json.dumps(answer).encode()
