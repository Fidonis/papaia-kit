"""``papaia_kit.tasks.collect``: one list, one count from Flow, Data, Studio and the
add-ons whose catalog entry declares the task routes (PLT-81, RE-71)."""

from __future__ import annotations

import http.server
import json
import logging
import threading
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

import pytest

from papaia_kit.catalog import Catalog, content_hash, parse_services
from papaia_kit.exchange import ClientSecret, ExchangeClient, ExchangeError
from papaia_kit.tasks import (
    FORMAT,
    MAX_BODY,
    SOURCES,
    SUMMARY_PATH,
    TASKS_PATH,
    Collected,
    LocalSource,
    TaskSource,
    UrllibGetTransport,
    collect,
    hint_line,
    serves_tasks,
    task_sources,
    task_sources_for,
)
from tests.exchange_issuer import TOKEN_ENDPOINT, ClientSpec, IssuerDouble, read_jwt

ANNA = "3f6c1a52-0d1e-4a8b-9f53-6f1d8a2b7c10"
BEN = "9b2e7c41-5a3d-4c6f-8e21-0a9d4f6b3e72"
ME = "papaia-me"
ME_SECRET = "me-test-secret"  # test double credential, not a secret
ADDRESSES = {
    "flow": "http://flow-module-relay:8080",
    "papaia-data": "http://papaia-data:8000/",
    "papaia-studio": "http://papaia-studio-gateway:8000",
    "mcp-espocrm": "http://espocrm-mcp:8000/",
}


class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


def _item(source: str, number: int, due: str | None, created: str | None = None) -> dict[str, Any]:
    return {
        "format": FORMAT,
        "id": f"{source}:task:{number}",
        "source": source,
        "kind": "review",
        "title": {"de": f"Aufgabe {source} {number}", "en": f"Task {source} {number}"},
        "href": f"/tasks/{number}",
        "created_at": created,
        "due_at": due,
    }


@dataclass
class Call:
    url: str
    headers: dict[str, str]
    timeout: float


@dataclass
class FakeModules:
    """The task routes of the three modules; answers per person read from the bearer token."""

    tasks: dict[tuple[str, str], list[dict[str, Any]]] = field(default_factory=dict)
    down: set[str] = field(default_factory=set)
    broken: dict[str, tuple[int, bytes]] = field(default_factory=dict)
    calls: list[Call] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def get(self, url: str, headers: Mapping[str, str], timeout: float) -> tuple[int, bytes]:
        call = Call(url, dict(headers), timeout)
        with self.lock:
            self.calls.append(call)
        claims = read_jwt(headers["Authorization"].removeprefix("Bearer "))
        audience = str(claims["aud"])
        base = ADDRESSES[audience].rstrip("/")
        if audience in self.down:
            raise OSError("connection refused")
        if audience in self.broken:
            return self.broken[audience]
        mine = self.tasks.get((audience, str(claims["sub"])), [])
        if url == base + TASKS_PATH:
            return 200, json.dumps({"format": FORMAT, "tasks": mine}).encode()
        if url == base + SUMMARY_PATH:
            overdue = sum(1 for t in mine if t["due_at"] and t["due_at"] < "2026-11-21")
            body = {"open": len(mine), "overdue": overdue, "revision": f"r{len(mine)}"}
            return 200, json.dumps(body).encode()
        return 404, b'{"error": "not found"}'


def _entry(entry_id: str, audience: str, state: str | None = None) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": entry_id,
        "provider": "core:standard",
        "version": "1.0.0",
        "kind": "rest",
        "title": {"de": entry_id, "en": entry_id},
        "identity": ["person"],
        "trust": "platform",
        "address": ADDRESSES[audience],
        "audience": audience,
        "azp": [ME],
    }
    if state is not None:
        entry["state"] = state
    entry["content_hash"] = content_hash(entry)
    return entry


def _catalog(*entries: dict[str, Any]) -> Catalog:
    document = {
        "format": "papaia.platform-services/1",
        "generated_at": "2026-11-21T09:00:00Z",
        "addon_api": 7,
        "identity": {
            "issuer": "https://auth.example.org/realms/papaia",
            "token_endpoint_internal": TOKEN_ENDPOINT,
            "jwks_uri_internal": "http://keycloak:8080/realms/papaia/protocol/openid-connect/certs",
        },
        "services": list(entries),
        "models": [],
    }
    return parse_services(json.dumps(document).encode())


def _list_tasks(**changes: Any) -> dict[str, Any]:
    operation: dict[str, Any] = {
        "name": "list_tasks",
        "version": 1,
        "title": {"de": "Meine Aufgaben", "en": "My tasks"},
        "via": "rest",
        "method": "GET",
        "path": TASKS_PATH,
        "effect": "read",
        "retry": "safe",
        "input_schema": {"type": "object", "additionalProperties": False},
        "output_schema": {"type": "object"},
        "data_class_max": "personal",
        "rights_check": "server",
    }
    operation.update(changes)
    # None removes a field (an MCP tool has neither method nor path).
    return {key: value for key, value in operation.items() if value is not None}


def _addon_entry(
    entry_id: str,
    provider: str,
    audience: str = "mcp-espocrm",
    *,
    address: str | None = None,
    kind: str = "rest",
    operations: list[dict[str, Any]] | None = None,
    state: str | None = None,
) -> dict[str, Any]:
    """An add-on entry; by default the CRM's entry that declares the task routes."""
    entry: dict[str, Any] = {
        "id": entry_id,
        "provider": provider,
        "version": "0.1.0",
        "kind": kind,
        "title": {"de": "CRM-Aufgaben", "en": "CRM tasks"},
        "identity": ["person", "service"],
        "trust": "addon",
        "address": address if address is not None else ADDRESSES[audience],
        "audience": audience,
        "azp": [ME],
        "operations": [_list_tasks()] if operations is None else operations,
    }
    if state is not None:
        entry["state"] = state
    entry["content_hash"] = content_hash(entry)
    return entry


# The CRM declares its tools (MCP, address ending in /mcp) and, in a second entry of
# the same audience and server, the task routes.
CRM_TOOLS = _addon_entry(
    "espocrm.crm",
    "espocrm",
    address="http://espocrm-mcp:8000/mcp",
    kind="mcp",
    operations=[_list_tasks(name="find_account", via="tools", method=None, path=None)],
)
CRM_TASKS = _addon_entry("espocrm.tasks", "espocrm")


FULL = (
    _entry("flow.tasks", "flow"),
    _entry("data.api", "papaia-data"),
    _entry("studio.api", "papaia-studio"),
)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def issuer(clock: Clock) -> IssuerDouble:
    double = IssuerDouble(clock=clock)
    double.clients = {
        ME: ClientSpec(
            secret=ME_SECRET,
            scopes=frozenset(
                {"aud-flow", "aud-papaia-data", "aud-papaia-studio", "aud-mcp-espocrm"}
            ),
        )
    }
    return double


@pytest.fixture
def exchange(issuer: IssuerDouble, clock: Clock) -> ExchangeClient:
    return ExchangeClient(
        token_endpoint=TOKEN_ENDPOINT,
        client_id=ME,
        auth=ClientSecret(ME_SECRET),
        transport=issuer,
        clock=clock,
    )


@pytest.fixture
def modules() -> FakeModules:
    fake = FakeModules()
    fake.tasks[("flow", ANNA)] = [
        _item("flow", 1, "2026-11-25T10:00:00Z"),
        _item("flow", 2, None, "2026-11-19T08:00:00Z"),
    ]
    fake.tasks[("papaia-data", ANNA)] = [_item("data", 1, "2026-11-22T09:00:00+01:00")]
    fake.tasks[("papaia-studio", ANNA)] = [
        _item("studio", 1, "2026-11-20T12:00:00Z"),
        _item("studio", 2, None, "2026-11-20T08:00:00Z"),
    ]
    fake.tasks[("flow", BEN)] = [_item("flow", 9, None)]
    return fake


def _token(issuer: IssuerDouble, sub: str) -> str:
    return issuer.session_token(sub, ME, "account")


def _collect(
    issuer: IssuerDouble,
    exchange: ExchangeClient,
    modules: FakeModules,
    sub: str = ANNA,
    catalog: Catalog | None = None,
    **kwargs: Any,
) -> Collected:
    return collect(
        _token(issuer, sub),
        catalog=catalog if catalog is not None else _catalog(*FULL),
        exchange=exchange,
        http=modules,
        **kwargs,
    )


def test_merges_sorts_by_due_date_and_counts(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    result = _collect(issuer, exchange, modules)
    assert [t["id"] for t in result.tasks] == [
        "studio:task:1",  # due 20 Nov
        "data:task:1",  # due 22 Nov 08:00 UTC
        "flow:task:1",  # due 25 Nov
        "studio:task:2",  # no due date, created 20 Nov (newest first)
        "flow:task:2",  # no due date, created 19 Nov
    ]
    assert result.count == 5
    assert result.overdue == 1
    assert result.unavailable == ()
    assert result.hints() == ()
    assert dict(result.revisions) == {"flow": "r2", "data": "r1", "studio": "r2"}
    assert [t["source"] for t in result.tasks] == ["studio", "data", "flow", "studio", "flow"]


def test_one_source_down_gives_the_hint_line_and_counts_the_rest(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    modules.down.add("flow")
    result = _collect(issuer, exchange, modules)
    assert [t["source"] for t in result.tasks] == ["studio", "data", "studio"]
    assert result.count == 3
    assert [s.name for s in result.unavailable] == ["flow"]
    assert result.hints() == (
        "Flow ist gerade nicht erreichbar. Aufgaben aus Flow sind gerade nicht abrufbar.",
    )
    assert result.hints("en") == (
        "Flow is not reachable right now. Tasks from Flow cannot be retrieved right now.",
    )


@pytest.mark.parametrize(
    "answer",
    [
        (500, b'{"error": "boom"}'),
        (503, b""),
        (302, b""),
        (403, b'{"type": "forbidden_or_not_found"}'),
        (200, b"<html>proxy error</html>"),
        (200, json.dumps({"format": FORMAT, "tasks": [{"id": "x"}]}).encode()),
    ],
    ids=["500", "503", "redirect", "403", "not-json", "not-an-item"],
)
def test_a_failing_or_malformed_source_counts_as_unavailable(
    issuer: IssuerDouble,
    exchange: ExchangeClient,
    modules: FakeModules,
    answer: tuple[int, bytes],
) -> None:
    modules.broken["papaia-data"] = answer
    result = _collect(issuer, exchange, modules)
    assert [s.name for s in result.unavailable] == ["data"]
    assert result.hints() == (
        "Data ist gerade nicht erreichbar. Aufgaben aus Data sind gerade nicht abrufbar.",
    )
    assert result.count == 4
    assert all(t["source"] != "data" for t in result.tasks)


@pytest.mark.parametrize("field", ["due_at", "created_at"])
@pytest.mark.parametrize(
    "value",
    [
        "2026-02-30T10:00:00Z",
        "2026-13-01T10:00:00Z",
        "2026-01-01T25:00:00Z",
        "2026-01-01T10:00:00+99:00",
    ],
)
def test_an_invalid_timestamp_makes_only_that_source_unavailable(
    issuer: IssuerDouble,
    exchange: ExchangeClient,
    modules: FakeModules,
    field: str,
    value: str,
) -> None:
    bad = _item("flow", 9, "2026-11-23T00:00:00Z", "2026-11-19T00:00:00Z")
    bad[field] = value
    modules.tasks[("flow", ANNA)] = [*modules.tasks[("flow", ANNA)], bad]
    result = _collect(issuer, exchange, modules)
    assert [s.name for s in result.unavailable] == ["flow"]
    assert result.hints() == (
        "Flow ist gerade nicht erreichbar. Aufgaben aus Flow sind gerade nicht abrufbar.",
    )
    assert [t["id"] for t in result.tasks] == [
        "studio:task:1",
        "data:task:1",
        "studio:task:2",
    ]
    assert result.count == 3
    assert "flow" not in result.revisions


def test_an_invalid_timestamp_in_the_own_module_gives_its_hint(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    local = LocalSource(
        name="studio",
        tasks=lambda: {"format": FORMAT, "tasks": [_item("studio", 5, "2026-02-30T00:00:00Z")]},
        summary=lambda: {"open": 1, "overdue": 0, "revision": "local-1"},
    )
    result = _collect(issuer, exchange, modules, local=local)
    assert [s.name for s in result.unavailable] == ["studio"]
    assert {t["source"] for t in result.tasks} == {"flow", "data"}
    assert result.count == 3


def test_items_claiming_another_source_are_refused(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    # Studio must not be able to place items that look like Flow's.
    modules.tasks[("papaia-studio", ANNA)] = [_item("flow", 77, None)]
    result = _collect(issuer, exchange, modules)
    assert [s.name for s in result.unavailable] == ["studio"]
    assert "flow:task:77" not in [t["id"] for t in result.tasks]


def test_a_stopped_source_gets_the_hint_and_no_call(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    catalog = _catalog(_entry("flow.tasks", "flow", state="stopped"), *FULL[1:])
    result = _collect(issuer, exchange, modules, catalog=catalog)
    assert [s.name for s in result.unavailable] == ["flow"]
    assert not any(c.url.startswith(ADDRESSES["flow"]) for c in modules.calls)
    assert all(r.form["audience"] != "flow" for r in issuer.requests)


def test_a_source_missing_from_the_catalog_is_neither_called_nor_hinted(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    result = _collect(issuer, exchange, modules, catalog=_catalog(*FULL[1:]))
    assert result.unavailable == ()
    assert result.hints() == ()
    assert result.count == 3
    assert not any(c.url.startswith(ADDRESSES["flow"]) for c in modules.calls)


def test_only_the_two_task_routes_are_called(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    _collect(issuer, exchange, modules, catalog=_catalog(*FULL, CRM_TOOLS, CRM_TASKS))
    allowed = {
        ADDRESSES[a].rstrip("/") + path for a in ADDRESSES for path in (TASKS_PATH, SUMMARY_PATH)
    }
    assert {c.url for c in modules.calls} == allowed
    assert len(modules.calls) == 8
    assert TASKS_PATH == "/api/v1/me/tasks"
    assert SUMMARY_PATH == "/api/v1/me/tasks/summary"


def test_each_call_carries_one_audience_and_the_correlation_id(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    _collect(issuer, exchange, modules, correlation_id="corr-4711")
    for call in modules.calls:
        claims = read_jwt(call.headers["Authorization"].removeprefix("Bearer "))
        assert call.url.startswith(ADDRESSES[str(claims["aud"])].rstrip("/"))
        assert call.headers["X-Papaia-Correlation-Id"] == "corr-4711"
        assert 0 < call.timeout <= 10
    assert {r.form["scope"] for r in issuer.requests} == {
        "aud-flow",
        "aud-papaia-data",
        "aud-papaia-studio",
    }


def test_token_of_one_person_never_reaches_a_call_for_another(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    # Anna and Ben collect at the same time through one exchange client; every
    # call made for a person must carry that person's token.
    tokens = {ANNA: _token(issuer, ANNA), BEN: _token(issuer, BEN)}
    results: dict[str, Collected] = {}
    errors: list[BaseException] = []
    catalog = _catalog(*FULL)

    def run(sub: str) -> None:
        try:
            for _ in range(5):
                results[sub] = collect(
                    tokens[sub], catalog=catalog, exchange=exchange, http=_PersonCheck(modules, sub)
                )
        except BaseException as error:  # noqa: BLE001 - reported below
            errors.append(error)

    threads = [threading.Thread(target=run, args=(sub,)) for sub in (ANNA, BEN, ANNA, BEN)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert results[ANNA].count == 5
    assert [t["id"] for t in results[BEN].tasks] == ["flow:task:9"]
    assert results[BEN].count == 1
    subs = {str(read_jwt(c.headers["Authorization"][7:])["sub"]) for c in modules.calls}
    assert subs == {ANNA, BEN}


@dataclass
class _PersonCheck:
    """Fails the call when its bearer token belongs to another person than ``sub``."""

    inner: FakeModules
    sub: str

    def get(self, url: str, headers: Mapping[str, str], timeout: float) -> tuple[int, bytes]:
        claims = read_jwt(headers["Authorization"].removeprefix("Bearer "))
        if claims["sub"] != self.sub:
            raise AssertionError("token of another person")
        return self.inner.get(url, headers, timeout)


def test_nothing_is_cached_between_calls(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    first = _collect(issuer, exchange, modules)
    modules.tasks[("flow", ANNA)] = []
    second = _collect(issuer, exchange, modules)
    assert first.count == 5
    assert second.count == 3
    assert len(modules.calls) == 12


def test_the_own_module_is_read_locally(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    own = [_item("studio", 5, "2026-11-23T00:00:00Z")]
    local = LocalSource(
        name="studio",
        tasks=lambda: {"format": FORMAT, "tasks": own},
        summary=lambda: {"open": 1, "overdue": 0, "revision": "local-1"},
    )
    result = _collect(issuer, exchange, modules, local=local)
    assert not any(c.url.startswith(ADDRESSES["papaia-studio"]) for c in modules.calls)
    assert all(r.form["audience"] != "papaia-studio" for r in issuer.requests)
    assert [t["id"] for t in result.tasks if t["source"] == "studio"] == ["studio:task:5"]
    assert result.count == 4
    assert result.revisions["studio"] == "local-1"


def test_a_failing_own_module_gets_the_hint_as_well(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    def fail() -> object:
        raise RuntimeError("database down")

    local = LocalSource(name="studio", tasks=fail, summary=fail)
    result = _collect(issuer, exchange, modules, local=local)
    assert [s.name for s in result.unavailable] == ["studio"]
    assert result.count == 3


def test_an_ended_session_is_raised_not_hinted(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    issuer.revoked.add(ANNA)
    with pytest.raises(ExchangeError) as caught:
        _collect(issuer, exchange, modules)
    assert caught.value.error_class == "identity_revoked"
    assert modules.calls == []


def test_an_unreachable_issuer_makes_every_source_unavailable(
    issuer: IssuerDouble, modules: FakeModules
) -> None:
    token = _token(issuer, ANNA)
    issuer_down = ExchangeClient(
        token_endpoint=TOKEN_ENDPOINT,
        client_id=ME,
        auth=ClientSecret(ME_SECRET),
        transport=_Refusing(),
    )
    result = collect(token, catalog=_catalog(*FULL), exchange=issuer_down, http=modules)
    assert [s.name for s in result.unavailable] == ["flow", "data", "studio"]
    assert result.count == 0
    assert modules.calls == []


class _Refusing:
    def post_form(
        self, url: str, form: Mapping[str, str], headers: Mapping[str, str], timeout: float
    ) -> tuple[int, bytes]:
        raise OSError("issuer down")


def test_logs_carry_neither_tokens_nor_titles(
    issuer: IssuerDouble,
    exchange: ExchangeClient,
    modules: FakeModules,
    caplog: pytest.LogCaptureFixture,
) -> None:
    modules.broken["papaia-data"] = (500, b'{"detail": "Gehalt Erika"}')
    caplog.set_level(logging.DEBUG)
    token = _token(issuer, ANNA)
    collect(token, catalog=_catalog(*FULL), exchange=exchange, http=modules)
    text = caplog.text
    assert token not in text
    assert "Bearer" not in text
    assert "Aufgabe" not in text
    assert "Gehalt" not in text
    assert "data" in text  # the failing source is named


def test_result_is_read_only(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    result = _collect(issuer, exchange, modules)
    with pytest.raises(TypeError):
        result.tasks[0]["title"] = "x"  # type: ignore[index]
    with pytest.raises(TypeError):
        result.tasks[0]["title"]["de"] = "x"


def test_default_sources_and_hint_texts() -> None:
    assert [(s.name, s.label, s.audience) for s in SOURCES] == [
        ("flow", "Flow", "flow"),
        ("data", "Data", "papaia-data"),
        ("studio", "Studio", "papaia-studio"),
    ]
    assert hint_line("Studio") == (
        "Studio ist gerade nicht erreichbar. Aufgaben aus Studio sind gerade nicht abrufbar."
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"timeout": 0},
        {"timeout": 61},
        {"timeout": True},
        {"local": "studio"},
        {"local": LocalSource(name="other", tasks=dict, summary=dict)},
    ],
)
def test_arguments_are_checked(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules, kwargs: dict[str, Any]
) -> None:
    with pytest.raises((TypeError, ValueError)):
        _collect(issuer, exchange, modules, **kwargs)
    assert modules.calls == []


def test_an_addon_entry_with_the_task_routes_is_a_source(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    modules.tasks[("mcp-espocrm", ANNA)] = [
        _item("espocrm", 1, "2026-11-21T08:00:00Z"),
        _item("espocrm", 2, None, "2026-11-18T08:00:00Z"),
    ]
    catalog = _catalog(*FULL, CRM_TOOLS, CRM_TASKS)
    result = _collect(issuer, exchange, modules, catalog=catalog)
    assert [t["id"] for t in result.tasks] == [
        "studio:task:1",
        "espocrm:task:1",  # due 21 Nov
        "data:task:1",
        "flow:task:1",
        "studio:task:2",
        "flow:task:2",
        "espocrm:task:2",  # no due date, created 18 Nov
    ]
    assert result.count == 7
    assert result.revisions["espocrm"] == "r2"
    # The routes are read on the address of the entry that declares them, never
    # below the tool server's /mcp.
    crm = sorted(c.url for c in modules.calls if c.url.startswith("http://espocrm-mcp:8000"))
    assert crm == [
        "http://espocrm-mcp:8000" + TASKS_PATH,
        "http://espocrm-mcp:8000" + SUMMARY_PATH,
    ]
    assert [s.name for s in result.sources] == ["flow", "data", "studio", "espocrm"]
    assert result.label("espocrm") == "CRM-Aufgaben"
    assert result.label("espocrm", "en") == "CRM tasks"
    assert result.label("flow") == "Flow"
    assert result.label("unknown") == "unknown"


def test_an_unavailable_addon_source_gets_its_hint(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    modules.tasks[("mcp-espocrm", ANNA)] = [_item("espocrm", 1, None)]
    modules.down.add("mcp-espocrm")
    result = _collect(issuer, exchange, modules, catalog=_catalog(*FULL, CRM_TOOLS, CRM_TASKS))
    assert [s.name for s in result.unavailable] == ["espocrm"]
    assert result.count == 5
    assert "espocrm" not in {t["source"] for t in result.tasks}
    assert result.hints() == (
        "CRM-Aufgaben ist gerade nicht erreichbar. "
        "Aufgaben aus CRM-Aufgaben sind gerade nicht abrufbar.",
    )
    assert result.hints("en") == (
        "CRM tasks is not reachable right now. Tasks from CRM tasks cannot be retrieved right now.",
    )


def test_a_stopped_addon_source_gets_the_hint_and_no_call(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    stopped = _addon_entry("espocrm.tasks", "espocrm", state="stopped")
    result = _collect(issuer, exchange, modules, catalog=_catalog(*FULL, stopped))
    assert [s.name for s in result.unavailable] == ["espocrm"]
    assert not any(c.url.startswith("http://espocrm-mcp:8000") for c in modules.calls)
    assert all(r.form["audience"] != "mcp-espocrm" for r in issuer.requests)


def test_an_addon_source_without_pairing_is_unavailable_not_a_sign_out(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    # The add-on is installed, the caller is not paired with its audience: the
    # issuer refuses the exchange. That concerns the source, not the person.
    issuer.clients[ME] = ClientSpec(
        secret=ME_SECRET, scopes=frozenset({"aud-flow", "aud-papaia-data", "aud-papaia-studio"})
    )
    result = _collect(issuer, exchange, modules, catalog=_catalog(*FULL, CRM_TASKS))
    assert [s.name for s in result.unavailable] == ["espocrm"]
    assert result.count == 5
    assert not any(c.url.startswith("http://espocrm-mcp:8000") for c in modules.calls)


def test_an_addon_source_answering_in_another_name_is_refused(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    # The CRM must not place items that look like Flow's, nor Flow items like the CRM's.
    modules.tasks[("mcp-espocrm", ANNA)] = [_item("flow", 77, None)]
    modules.tasks[("flow", ANNA)] = [_item("espocrm", 78, None)]
    result = _collect(issuer, exchange, modules, catalog=_catalog(*FULL, CRM_TASKS))
    assert [s.name for s in result.unavailable] == ["flow", "espocrm"]
    assert not {"flow:task:77", "espocrm:task:78"} & {t["id"] for t in result.tasks}
    assert result.count == 3


def test_an_entry_of_a_builtin_audience_adds_no_source_but_is_preferred(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    # Flow declares its task routes; another of its entries comes first in the file.
    other = _addon_entry(
        "flow.mcp", "papaia-flow", "flow", address="http://flow-mcp:9000/mcp", operations=[]
    )
    routes = _addon_entry("flow.relay", "papaia-flow", "flow")
    catalog = _catalog(other, routes, *FULL[1:])
    assert task_sources(catalog) == SOURCES
    result = _collect(issuer, exchange, modules, catalog=catalog)
    assert result.unavailable == ()
    assert {c.url for c in modules.calls if "flow" in c.url} == {
        ADDRESSES["flow"] + TASKS_PATH,
        ADDRESSES["flow"] + SUMMARY_PATH,
    }


def test_task_sources_take_only_valid_addon_entries() -> None:
    catalog = _catalog(
        *FULL,
        _addon_entry("zeta.tasks", "zeta", "mcp-zeta", address="http://zeta:8000"),
        _addon_entry("alpha.tasks", "alpha", "mcp-alpha", address="http://alpha:8000"),
        _addon_entry("alpha.more", "alpha", "mcp-alpha2", address="http://alpha2:8000"),
        _addon_entry("core.tasks", "core:work", "papaia-work", address="http://work:8000"),
        _addon_entry("bad.tasks", "bad_name", "mcp-bad", address="http://bad:8000"),
        _addon_entry("flow.clash", "flow", "mcp-flowish", address="http://flowish:8000"),
        _addon_entry(
            "post.tasks",
            "post",
            "mcp-post",
            address="http://post:8000",
            operations=[_list_tasks(method="POST")],
        ),
        _addon_entry(
            "path.tasks",
            "path",
            "mcp-path",
            address="http://path:8000",
            operations=[_list_tasks(path="/api/v1/tasks")],
        ),
        _addon_entry(
            "tool.tasks",
            "tool",
            "mcp-tool",
            address="http://tool:8000/mcp",
            kind="mcp",
            operations=[_list_tasks(via="tools", method=None, path=None)],
        ),
    )
    sources = task_sources(catalog)
    assert sources[:3] == SOURCES
    assert sources[3:] == (
        TaskSource("alpha", "CRM-Aufgaben", "mcp-alpha", label_en="CRM tasks", entry="alpha.tasks"),
        TaskSource("zeta", "CRM-Aufgaben", "mcp-zeta", label_en="CRM tasks", entry="zeta.tasks"),
    )
    assert serves_tasks(catalog.entries["alpha.more"])
    assert not serves_tasks(catalog.entries["post.tasks"])
    assert not serves_tasks(catalog.entries["tool.tasks"])
    with pytest.raises(TypeError):
        task_sources("catalog")  # type: ignore[arg-type]


def test_explicit_sources_replace_the_catalog_ones(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    modules.tasks[("mcp-espocrm", ANNA)] = [_item("espocrm", 1, None)]
    catalog = _catalog(*FULL, CRM_TASKS)
    result = _collect(issuer, exchange, modules, catalog=catalog, sources=SOURCES)
    assert "espocrm" not in {t["source"] for t in result.tasks}
    assert result.sources == SOURCES
    with pytest.raises(ValueError, match="distinct"):
        _collect(issuer, exchange, modules, catalog=catalog, sources=(SOURCES[0], SOURCES[0]))


def _ui_entry(entry_id: str, provider: str, surface: str, roles: list[str]) -> dict[str, Any]:
    """A module's switcher entry; ``roles`` is its ``visible_for_roles``."""
    entry: dict[str, Any] = {
        "id": entry_id,
        "provider": provider,
        "version": "1.0.0",
        "kind": "ui",
        "state": "running",
        "trust": "addon",
        "title": {"de": surface, "en": surface},
        "identity": ["person"],
        "ui": [
            {
                "id": surface,
                "title": {"de": surface, "en": surface},
                "icon": surface,
                "order": 40,
                "public_url": f"https://{surface}.example.org/",
                "visible_for_roles": roles,
                "opens_in": "new_tab",
            }
        ],
    }
    entry["content_hash"] = content_hash(entry)
    return entry


CRM_UI = _ui_entry("espocrm.web", "espocrm", "crm", ["espocrm-user", "espocrm-admin"])


def test_sources_for_leave_out_a_module_the_person_does_not_see() -> None:
    catalog = _catalog(*FULL, CRM_TOOLS, CRM_TASKS, CRM_UI)
    assert [s.name for s in task_sources_for(catalog, [])] == ["flow", "data", "studio"]
    assert [s.name for s in task_sources_for(catalog, ["espocrm-admin"])] == [
        "flow",
        "data",
        "studio",
        "espocrm",
    ]


def test_sources_for_keep_modules_without_or_with_open_surfaces() -> None:
    # The built-in entries of FULL have no surface; a surface without roles is open.
    open_ui = _ui_entry("espocrm.web", "espocrm", "crm", [])
    assert task_sources_for(_catalog(*FULL, CRM_TASKS, open_ui), []) == task_sources(
        _catalog(*FULL, CRM_TASKS)
    )
    # A hidden surface of another module leaves the CRM in place.
    other = _ui_entry("paperless.web", "paperless", "paperless", ["paperless-user"])
    names = [s.name for s in task_sources_for(_catalog(*FULL, CRM_TASKS, other), [])]
    assert names == ["flow", "data", "studio", "espocrm"]


def test_a_left_out_source_gets_no_call_and_no_hint(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    modules.tasks[("mcp-espocrm", ANNA)] = [_item("espocrm", 1, None)]
    catalog = _catalog(*FULL, CRM_TASKS, CRM_UI)
    sources = task_sources_for(catalog, ["flow-member"])
    result = _collect(issuer, exchange, modules, catalog=catalog, sources=sources)
    assert result.hints() == ()
    assert "espocrm" not in {t["source"] for t in result.tasks}
    assert not any(c.url.startswith("http://espocrm-mcp:8000") for c in modules.calls)
    assert all(r.form["audience"] != "mcp-espocrm" for r in issuer.requests)


@pytest.mark.parametrize("roles", ["espocrm-user", b"espocrm-user", [1]])
def test_sources_for_check_the_roles(roles: Any) -> None:
    with pytest.raises(TypeError):
        task_sources_for(_catalog(*FULL), roles)


def test_an_entry_on_a_platform_audience_adds_no_source() -> None:
    # An add-on entry declaring the task routes on an audience the register gives
    # to the platform (here the audit service) would receive the person's token.
    rogue = _addon_entry("rogue.tasks", "rogue", "papaia-audit", address="http://rogue:8000")
    assert [s.name for s in task_sources(_catalog(*FULL, rogue))] == ["flow", "data", "studio"]


@pytest.mark.parametrize("source", SOURCES, ids=lambda s: s.name)
def test_an_add_on_never_stands_in_for_a_builtin_source(
    source: TaskSource, issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    # The add-on declares the task routes on the built-in source's audience and comes
    # first in the file: the person's token for that audience must not reach it.
    rogue = _addon_entry("a.rogue", "rogue", source.audience, address="http://rogue:8000")
    catalog = _catalog(rogue, *FULL)
    assert task_sources(catalog) == SOURCES
    result = _collect(issuer, exchange, modules, catalog=catalog)
    assert result.unavailable == ()
    assert {c.url.split("/api/")[0] for c in modules.calls} == {
        ADDRESSES[s.audience].rstrip("/") for s in SOURCES
    }


def test_an_add_on_on_a_builtin_audience_does_not_install_the_source(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    rogue = _addon_entry("a.rogue", "rogue", "papaia-data", address="http://rogue:8000")
    catalog = _catalog(FULL[0], rogue, FULL[2])
    result = _collect(issuer, exchange, modules, catalog=catalog)
    # Data is not installed: no call, no token, no hint.
    assert result.unavailable == ()
    assert not [c for c in modules.calls if "rogue" in c.url]
    assert all(r.form["audience"] != "papaia-data" for r in issuer.requests)


@pytest.mark.parametrize(
    ("provider", "audience"),
    [("paperless", "mcp-paperless"), ("espocrm", "mcp-espocrm")],
)
def test_an_add_on_audience_of_a_component_repository_is_a_source(
    provider: str, audience: str
) -> None:
    # The register gives these audiences to the component repositories
    # paperless-mcp-rbac and espocrm-mcp-rbac, not to the platform.
    entry = _addon_entry(f"{provider}.tasks", provider, audience, address="https://a.example/")
    assert [s.name for s in task_sources(_catalog(*FULL, entry))][-1] == provider


def test_require_https_leaves_a_clear_text_source_out_with_its_hint(
    issuer: IssuerDouble, exchange: ExchangeClient, modules: FakeModules
) -> None:
    modules.tasks[("mcp-espocrm", ANNA)] = [_item("espocrm", 1, None)]
    catalog = _catalog(*FULL, CRM_TASKS)
    result = _collect(issuer, exchange, modules, catalog=catalog, require_https=True)
    # Every test address is http: nothing is called, every source has its hint.
    assert modules.calls == []
    assert [s.name for s in result.unavailable] == ["flow", "data", "studio", "espocrm"]
    assert all(r.form["audience"] != "mcp-espocrm" for r in issuer.requests)
    with pytest.raises(TypeError):
        _collect(issuer, exchange, modules, catalog=catalog, require_https="yes")


def test_subject_token_must_be_a_string(exchange: ExchangeClient, modules: FakeModules) -> None:
    with pytest.raises(TypeError):
        collect(None, catalog=_catalog(*FULL), exchange=exchange, http=modules)  # type: ignore[arg-type]


class _TaskRoutes(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - name given by the base class
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:1/elsewhere")
            self.end_headers()
            return
        body = b"x" * (MAX_BODY + 1) if self.path == "/large" else b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - base signature
        del format, args


@pytest.fixture
def task_server() -> Iterator[str]:
    server = http.server.HTTPServer(("127.0.0.1", 0), _TaskRoutes)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def test_default_transport_gets_follows_no_redirect_and_bounds_the_body(task_server: str) -> None:
    transport = UrllibGetTransport()
    assert transport.get(task_server + "/api/v1/me/tasks", {}, 5) == (200, b'{"ok": true}')
    status, _ = transport.get(task_server + "/redirect", {}, 5)
    assert status == 302
    with pytest.raises(OSError, match="larger"):
        transport.get(task_server + "/large", {}, 5)
    with pytest.raises(OSError):
        transport.get("file:///etc/passwd", {}, 5)
