"""``collect``: the one place that merges 'Meine Aufgaben' (PLT-81, RE-71).

Flow (relay), Data and Studio, and every installed module whose catalog entry
declares the task routes, serve ``GET /api/v1/me/tasks`` and
``GET /api/v1/me/tasks/summary`` in ``papaia.task-item/1``. ``collect`` reads
both routes of every source the catalog lists, with a token exchanged for the
person and for exactly that source's audience, merges the items, sorts them by
due date (items without one last) and adds the counts. It keeps nothing
between calls, so no answer of one person can reach another.

A source that is stopped, unreachable or answers outside the contract counts
as unavailable: its items and counts are left out and ``Collected.hints()``
carries the hint line for it. A source the catalog does not list is not part
of the installation and gets no hint.
"""

from __future__ import annotations

import datetime as dt
import http.client
import logging
import re
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import partial
from types import MappingProxyType
from typing import Any, Final, Protocol

from papaia_kit.catalog import Catalog, Entry, LinkState, State, link_state
from papaia_kit.errors import ErrorClass, normalize_correlation_id
from papaia_kit.exchange import ExchangedToken, ExchangeError
from papaia_kit.names import lookup as _register_lookup
from papaia_kit.tasks._items import (
    Summary,
    TaskContractError,
    check_summary,
    check_task_list,
    instant,
    parse_summary,
    parse_task_list,
)
from papaia_kit.tasks.transport import GetTransport, UrllibGetTransport

log = logging.getLogger("papaia_kit.tasks")

TASKS_PATH: Final = "/api/v1/me/tasks"
SUMMARY_PATH: Final = "/api/v1/me/tasks/summary"
MAX_TIMEOUT: Final = 60.0
_OK = 200
_HINTS: Final = {
    "de": "{m} ist gerade nicht erreichbar. Aufgaben aus {m} sind gerade nicht abrufbar.",
    "en": "{m} is not reachable right now. Tasks from {m} cannot be retrieved right now.",
}
# Refusals that concern the person's sign-in, not one source: the caller has
# to sign the person in again, a hint per source would hide that.
_PERSON_ERRORS: Final = frozenset(
    {ErrorClass.UNAUTHENTICATED, ErrorClass.IDENTITY_REVOKED, ErrorClass.INVALID_INPUT}
)


LIST_TASKS: Final = "list_tasks"
# The item field ``source`` (task-item.v1 ``#/$defs/Source``).
_SOURCE_NAME = re.compile(r"[a-z][a-z0-9-]{0,39}")


@dataclass(frozen=True, slots=True)
class TaskSource:
    """A module that serves the task routes: item ``source``, display name, audience.

    ``label`` is the display name in German, ``label_en`` in English (the German
    one when absent). ``entry`` is the id of the catalog entry that declares the
    task routes; without it the source is found by its audience.
    """

    name: str
    label: str
    audience: str
    label_en: str | None = None
    entry: str | None = None

    def title(self, lang: str = "de") -> str:
        """The display name in ``lang`` (``de`` or ``en``)."""
        return self.label_en if lang == "en" and self.label_en else self.label


SOURCES: Final = (
    TaskSource("flow", "Flow", "flow"),
    TaskSource("data", "Data", "papaia-data"),
    TaskSource("studio", "Studio", "papaia-studio"),
)


class Exchanger(Protocol):
    """What ``collect`` needs of ``papaia_kit.exchange.ExchangeClient``."""

    def exchange(
        self, subject_token: str, audience: str, *, correlation_id: str | None = None
    ) -> ExchangedToken: ...


@dataclass(frozen=True, slots=True)
class LocalSource:
    """The calling module's own tasks, read in process instead of over HTTP.

    ``tasks`` returns the body of its own ``GET /api/v1/me/tasks`` and
    ``summary`` the body of ``/summary``, both as decoded JSON, for the person
    the caller has already checked. They are checked like a remote answer.
    """

    name: str
    tasks: Callable[[], object]
    summary: Callable[[], object]


def hint_line(label: str, lang: str = "de") -> str:
    """The hint line for an unavailable source (oberflaeche 2.6)."""
    return _HINTS[lang].format(m=label)


def serves_tasks(entry: Entry) -> bool:
    """Whether a catalog entry declares the task routes of ``contract/tasks.md``.

    It does when it has an address and an audience and one of its operations is
    ``list_tasks`` over REST: ``GET /api/v1/me/tasks`` with the effect ``read``.
    """
    data = entry.data
    if "address" not in data or "audience" not in data:
        return False
    return any(
        operation.get("name") == LIST_TASKS
        and operation.get("via") == "rest"
        and operation.get("method") == "GET"
        and operation.get("path") == TASKS_PATH
        and operation.get("effect") == "read"
        for operation in data.get("operations", ())
    )


def _platform_owner(audience: str) -> str | None:
    """The component of the platform (``papaia`` or ``papaia-*``) the naming
    register gives ``audience`` to, else None: such an audience is never an
    add-on's, so a catalog entry naming it adds no task source."""
    entry = _register_lookup(audience, "audience")
    if entry is None or not (entry.owner == "papaia" or entry.owner.startswith("papaia-")):
        return None
    return entry.owner


def _may_serve(entry: Entry, audience: str) -> bool:
    """Whether ``entry`` may receive a person's token for ``audience``: an audience
    of the platform is served by the core or by the component that owns it, never by
    an add-on whose manifest names it."""
    owner = _platform_owner(audience)
    return owner is None or entry.provider == owner or entry.provider.startswith("core:")


def task_sources(catalog: Catalog) -> tuple[TaskSource, ...]:
    """The task sources of an installation: the built-in ones, then the catalog's.

    Flow, Data and Studio (``SOURCES``) are sources as always. Every other
    catalog entry that declares the task routes (:func:`serves_tasks`) adds a
    source named after its add-on (``provider``), with the entry's audience and
    its title as display name; such sources follow the built-in ones, ordered
    by name. An entry whose audience is a built-in source's is that source and
    adds nothing. An entry of a core profile, a provider name that is no valid
    item ``source`` or a name already taken adds no source either, nor does an
    entry whose audience the naming register gives to a component of the
    platform (owner ``papaia`` or ``papaia-*``); for one add-on with several
    such entries the first in the catalog counts.
    """
    if not isinstance(catalog, Catalog):
        raise TypeError("catalog must be a papaia_kit.catalog.Catalog")
    builtin = {source.audience for source in SOURCES}
    taken = {source.name for source in SOURCES}
    found: dict[str, TaskSource] = {}
    for entry in catalog.entries.values():
        if not serves_tasks(entry) or entry.data["audience"] in builtin:
            continue
        if _platform_owner(str(entry.data["audience"])) is not None:
            # A person's token for a platform audience never goes to an add-on.
            log.info("task source not added: entry=%s reason=platform_audience", entry.id)
            continue
        name = entry.provider
        if not _SOURCE_NAME.fullmatch(name) or name in taken or name in found:
            log.info("task source not added: entry=%s", entry.id)
            continue
        title = entry.data["title"]
        found[name] = TaskSource(
            name,
            str(title["de"]),
            str(entry.data["audience"]),
            label_en=str(title["en"]),
            entry=entry.id,
        )
    return SOURCES + tuple(found[name] for name in sorted(found))


def task_sources_for(catalog: Catalog, roles: Iterable[str]) -> tuple[TaskSource, ...]:
    """The task sources of :func:`task_sources` whose module the person may see.

    A source is left out when its module, the ``provider`` of its catalog entry,
    has switcher surfaces and every one of them is hidden for ``roles``
    (:func:`~papaia_kit.catalog.link_state`: ``visible_for_roles`` set, none of
    them held). Such a module has no tasks for the person, and calling it would
    only bring back a refusal and the hint that it is not reachable. A source
    whose module has no surface, or that the catalog does not list, stays.
    ``roles`` is the same ``roles`` claim the switcher uses. Display only, like
    the switcher: every source still checks the person on every call.
    """
    if isinstance(roles, str | bytes):
        raise TypeError("roles must be a collection of role names, not a single string")
    held = frozenset(roles)
    if not all(isinstance(role, str) for role in held):
        raise TypeError("every role must be a string")
    sources = task_sources(catalog)
    kept: list[TaskSource] = []
    for source in sources:
        entry = _entry(catalog, source)
        surfaces = (
            ()
            if entry is None
            else tuple(
                s
                for s in catalog.surfaces
                if (owner := catalog.entry(s.entry_id)) is not None
                and owner.provider == entry.provider
            )
        )
        if surfaces and all(link_state(catalog, s.id, held) is LinkState.HIDDEN for s in surfaces):
            log.info("task source left out: source=%s reason=no_module_role", source.name)
            continue
        kept.append(source)
    return tuple(kept)


@dataclass(frozen=True)
class Collected:
    """The one list 'Meine Aufgaben' of a person and its count.

    ``tasks`` are the items read-only, sorted by due date; ``count`` and
    ``overdue`` add up the summaries of the sources that answered;
    ``unavailable`` lists the sources that did not, in source order;
    ``revisions`` holds the summary revision per source that answered;
    ``sources`` lists every source the call considered, in source order, so a
    caller can show an item's ``source`` by its display name (:meth:`label`).
    """

    tasks: tuple[Mapping[str, Any], ...]
    count: int
    overdue: int
    unavailable: tuple[TaskSource, ...]
    revisions: Mapping[str, str]
    sources: tuple[TaskSource, ...] = ()

    def hints(self, lang: str = "de") -> tuple[str, ...]:
        if lang not in _HINTS:
            raise ValueError("lang must be 'de' or 'en'")
        return tuple(hint_line(source.title(lang), lang) for source in self.unavailable)

    def label(self, name: str, lang: str = "de") -> str:
        """The display name of the source ``name``; the name itself when unknown."""
        for source in self.sources:
            if source.name == name:
                return source.title(lang)
        return name


@dataclass(frozen=True, slots=True)
class _Answer:
    tasks: tuple[Mapping[str, Any], ...]
    summary: Summary


class _Unavailable(Exception):  # noqa: N818 - internal signal, becomes a hint
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def collect(
    subject_token: str,
    *,
    catalog: Catalog,
    exchange: Exchanger,
    http: GetTransport | None = None,
    local: LocalSource | None = None,
    sources: tuple[TaskSource, ...] | None = None,
    correlation_id: str | None = None,
    timeout: float = 5.0,
    require_https: bool = False,
) -> Collected:
    """Read, merge, sort and count the tasks of the person behind ``subject_token``.

    ``subject_token`` is the person's token the caller has verified
    (``papaia_kit.authz``) or obtained from its own sign-in; it is exchanged
    per source and never sent to a source as it is. ``local`` replaces the
    remote call for the caller's own module. ``sources`` defaults to
    :func:`task_sources` of the catalog. A refusal that concerns the person
    (session ended, token expired or malformed) raises
    :class:`~papaia_kit.exchange.ExchangeError`. With ``require_https``
    (security profile kritis) a source whose address is not ``https://`` is not
    called and counts as unavailable, so no exchanged token travels in clear.
    """
    if sources is None and isinstance(catalog, Catalog):
        sources = task_sources(catalog)
    sources = _check_arguments(subject_token, catalog, local, sources, timeout)
    if not isinstance(require_https, bool):
        raise TypeError("require_https must be a bool")
    cid = normalize_correlation_id(correlation_id)
    remote = _Remote(
        subject_token=subject_token,
        exchange=exchange,
        transport=http if http is not None else UrllibGetTransport(),
        cid=cid,
        timeout=float(timeout),
    )

    work: list[tuple[TaskSource, Callable[[], _Answer]]] = []
    unavailable: set[str] = set()
    for source in sources:
        if local is not None and source.name == local.name:
            work.append((source, partial(_read_local, local)))
            continue
        entry = _entry(catalog, source)
        if entry is None:
            continue  # not installed: no hint (STU-22-A5)
        if entry.state is State.STOPPED:
            log.info(
                "task source unavailable: source=%s reason=stopped correlation_id=%s",
                source.name,
                cid,
            )
            unavailable.add(source.name)
            continue
        address = str(entry.data["address"]).rstrip("/")
        if require_https and not address.startswith("https://"):
            log.info(
                "task source unavailable: source=%s reason=insecure_address correlation_id=%s",
                source.name,
                cid,
            )
            unavailable.add(source.name)
            continue
        work.append((source, partial(remote.read, source, address)))

    answers: dict[str, _Answer] = {}
    if work:
        with ThreadPoolExecutor(max_workers=len(work), thread_name_prefix="pk-tasks") as pool:
            futures = [(source, pool.submit(read)) for source, read in work]
            for source, future in futures:
                try:
                    answers[source.name] = future.result()
                except _Unavailable as missing:
                    log.info(
                        "task source unavailable: source=%s reason=%s correlation_id=%s",
                        source.name,
                        missing.reason,
                        cid,
                    )
                    unavailable.add(source.name)

    tasks = sorted(
        (item for answer in answers.values() for item in answer.tasks),
        key=_order_key({s.name: i for i, s in enumerate(sources)}),
    )
    return Collected(
        tasks=tuple(tasks),
        count=sum(a.summary.open for a in answers.values()),
        overdue=sum(a.summary.overdue for a in answers.values()),
        unavailable=tuple(s for s in sources if s.name in unavailable),
        revisions=MappingProxyType(
            {s.name: answers[s.name].summary.revision for s in sources if s.name in answers}
        ),
        sources=sources,
    )


def _entry(catalog: Catalog, source: TaskSource) -> Entry | None:
    """The catalog entry that serves ``source`` over HTTP, if the installation has one.

    A source from the catalog names its entry. A built-in source is found by its
    audience among the entries of the module that owns it (:func:`_may_serve`); an
    entry that declares the task routes goes before another entry of the same
    audience.
    """
    if source.entry is not None:
        named = catalog.entry(source.entry)
        if named is None or named.data.get("audience") != source.audience:
            return None
        return named if "address" in named.data else None
    candidates = [
        entry
        for entry in catalog.entries.values()
        if entry.data.get("audience") == source.audience
        and "address" in entry.data
        and _may_serve(entry, source.audience)
    ]
    return next((e for e in candidates if serves_tasks(e)), candidates[0] if candidates else None)


def _read_local(local: LocalSource) -> _Answer:
    try:
        return _Answer(
            tasks=check_task_list(local.tasks(), source=local.name),
            summary=check_summary(local.summary()),
        )
    except TaskContractError:
        raise _Unavailable("contract_mismatch") from None
    except Exception as error:  # noqa: BLE001 - any failure of the own source is an outage
        raise _Unavailable(f"local_error:{type(error).__name__}") from None


@dataclass(frozen=True, slots=True)
class _Remote:
    """One person's reads from remote sources; holds the token, never logs it."""

    subject_token: str = field(repr=False)
    exchange: Exchanger
    transport: GetTransport
    cid: str
    timeout: float

    def read(self, source: TaskSource, address: str) -> _Answer:
        try:
            token = self.exchange.exchange(
                self.subject_token, source.audience, correlation_id=self.cid
            )
        except ExchangeError as error:
            if error.error_class in _PERSON_ERRORS:
                raise
            raise _Unavailable(f"exchange_{error.reason}") from None
        headers = token.headers()
        try:
            tasks = parse_task_list(self._get(address + TASKS_PATH, headers), source=source.name)
            summary = parse_summary(self._get(address + SUMMARY_PATH, headers))
        except TaskContractError:
            raise _Unavailable("contract_mismatch") from None
        return _Answer(tasks=tasks, summary=summary)

    def _get(self, url: str, headers: Mapping[str, str]) -> bytes:
        try:
            status, body = self.transport.get(url, headers, self.timeout)
        except (OSError, ValueError, http.client.HTTPException):
            raise _Unavailable("unreachable") from None
        if status != _OK:
            raise _Unavailable(f"status_{int(status)}")
        return body


def _check_arguments(
    subject_token: object,
    catalog: object,
    local: object,
    sources: object,
    timeout: object,
) -> tuple[TaskSource, ...]:
    """Refuse wrong arguments; return the checked sources."""
    if not isinstance(subject_token, str):
        raise TypeError("subject_token must be a string")
    if not isinstance(catalog, Catalog):
        raise TypeError("catalog must be a papaia_kit.catalog.Catalog")
    if isinstance(timeout, bool) or not isinstance(timeout, int | float):
        raise TypeError("timeout must be a number")
    if not 0 < timeout <= MAX_TIMEOUT:
        raise ValueError(f"timeout must be within (0, {MAX_TIMEOUT}] seconds")
    if not isinstance(sources, tuple) or not all(isinstance(s, TaskSource) for s in sources):
        raise TypeError("sources must be a tuple of TaskSource")
    if len({s.name for s in sources}) != len(sources):
        raise ValueError("sources must have distinct names")
    if local is not None:
        if not isinstance(local, LocalSource):
            raise TypeError("local must be a LocalSource")
        if local.name not in {s.name for s in sources}:
            raise ValueError("local must name one of the sources")
    return sources


def _instant(value: object) -> dt.datetime | None:
    # Items reach the sort only after check_task_list, which refused any
    # timestamp ``instant`` cannot read.
    return instant(value) if isinstance(value, str) else None


_LAST = dt.datetime.max.replace(tzinfo=dt.UTC)
_FIRST = dt.datetime.min.replace(tzinfo=dt.UTC)


def _order_key(rank: Mapping[str, int]) -> Callable[[Mapping[str, Any]], tuple[Any, ...]]:
    """Due date ascending, items without one last; then newest first; then source and id."""

    def key(item: Mapping[str, Any]) -> tuple[Any, ...]:
        due = _instant(item.get("due_at"))
        created = _instant(item.get("created_at"))
        return (
            due is None,
            due or _LAST,
            created is None,
            # Newest first: compare the negated distance from the earliest instant.
            -((created or _FIRST) - _FIRST).total_seconds(),
            rank.get(item["source"], len(rank)),
            item["id"],
        )

    return key
