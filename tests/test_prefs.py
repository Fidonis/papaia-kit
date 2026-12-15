"""Preference-aware rendering: language, appearance and time zone from prefs (oberflaeche 3.3).

The source is the core service ``prefs`` only (architecture D-02, RE-08); the
claims ``locale`` and ``zoneinfo`` never are. The session cookie ``pk_ui``
tells a module that another one changed the values, and the module reloads
them before it renders.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import pytest

from papaia_kit.audit import validate_event
from papaia_kit.errors import ErrorClass
from papaia_kit.ui.prefs import (
    COOKIE_NAME,
    ME_PATH,
    SESSION_KEY,
    Preferences,
    PreferencesClient,
    PreferencesError,
    appearance_change,
    current_preferences,
    language_change,
    language_from_accept,
    load_on_login,
    parse_preferences,
    parse_ui_cookie,
    rendering,
    return_target,
    sidebar_set_cookie,
    ui_set_cookie,
    welcome_change,
    write_preferences,
)
from papaia_kit.ui.shell import parse_shell_input, render_shell
from tests.test_shell import _input

BASE = "http://prefs:8080"
CID = "0190f3a2-7c4e-7b2a-9c1d-3e5f6a7b8c9d"
SUB = "6f1c2b3a-1111-4222-8333-944455556666"
AZP = "papaia-flow"
TOKEN = "person-token-for-papaia-prefs"  # noqa: S105 - a dummy value, never sent anywhere


def _record(**changes: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "preferred_channel": "chat_window",
        "fallback_channel": "mail",
        "fallback_after": 10,
        "quiet_hours": {"enabled": False, "start": "20:00", "end": "07:00", "days": ["mo"]},
        "time_zone": "Europe/Berlin",
        "locale": "de",
        "appearance": "dark",
        "welcome_seen": {},
        "etag": "e1",
        "updated_at": "2026-11-20T09:00:00Z",
    }
    record.update(changes)
    return record


class FakeTransport:
    """Answers GET and PUT on the preference route from a list of replies."""

    def __init__(self, *replies: tuple[int, object]) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[str, str, dict[str, str], bytes | None]] = []

    def send(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout: float,
    ) -> tuple[int, bytes]:
        self.calls.append((method, url, dict(headers), body))
        status, payload = self.replies.pop(0)
        if isinstance(payload, BaseException):
            raise payload
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        return status, raw


def _client(*replies: tuple[int, object]) -> tuple[PreferencesClient, FakeTransport]:
    transport = FakeTransport(*replies)
    return PreferencesClient(BASE, transport=transport), transport


# --- first byte -------------------------------------------------------------------------


def test_dark_preference_renders_dark_on_first_byte_and_claims_are_ignored() -> None:
    session: dict[str, Any] = {
        # What an OIDC library keeps of the ID token; a module must never read it.
        "claims": {"sub": SUB, "locale": "en", "zoneinfo": "America/New_York"},
    }
    client, _ = _client((200, _record(appearance="dark", locale="de")))
    load_on_login(session, client, lambda: TOKEN, correlation_id=CID)
    prefs = current_preferences(
        session,
        f"{COOKIE_NAME}=dark.de.e1",
        client=client,
        token=lambda: TOKEN,
        correlation_id=CID,
    )
    view = rendering(prefs, accept_language="en-US,en;q=0.9")
    document = {**_input("rs-anna-de-light"), **view.shell_fields()}
    html = render_shell(parse_shell_input(document))
    assert html.startswith('<!doctype html>\n<html lang="de" data-theme="dark">')
    assert view.time_zone == "Europe/Berlin"
    assert session["claims"]["locale"] == "en"


def test_system_appearance_renders_without_data_theme() -> None:
    view = rendering(parse_preferences(_record(appearance="system")), accept_language=None)
    document = {**_input("rs-anna-de-light"), **view.shell_fields()}
    html = render_shell(parse_shell_input(document))
    assert html.startswith('<!doctype html>\n<html lang="de">\n')


def test_browser_locale_follows_accept_language() -> None:
    prefs = parse_preferences(_record(locale="browser"))
    assert rendering(prefs, accept_language="en-GB,en;q=0.8,de;q=0.5").lang == "en"
    assert rendering(prefs, accept_language="fr-FR").lang == "de"
    view = rendering(prefs, accept_language="en")
    assert view.shell_fields() == {"locale": "en", "language_setting": "browser", "theme": "dark"}
    stored = rendering(parse_preferences(_record(locale="en")), accept_language="de")
    assert stored.lang == "en"


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, "de"),
        ("", "de"),
        ("en", "en"),
        ("EN-us", "en"),
        ("de-AT,en;q=0.9", "de"),
        ("fr;q=1, en;q=0.4, de;q=0.3", "en"),
        ("en;q=0, de;q=0.1", "de"),
        ("en;q=0", "de"),
        ("*", "de"),
        ("en;q=abc", "de"),
        ("en;q=1.5", "de"),
        ("x" * 5000, "de"),
        ("de;q=0.5,en;q=0.5", "de"),
        ("en;q=0.5,de;q=0.5", "en"),
    ],
)
def test_accept_language_mapping(header: str | None, expected: str) -> None:
    assert language_from_accept(header) == expected


# --- reading ----------------------------------------------------------------------------


def test_parse_preferences_rejects_unknown_and_invalid_fields() -> None:
    assert parse_preferences(_record()).appearance == "dark"
    cases: tuple[object, ...] = (
        _record(extra=1),
        _record(locale="fr"),
        _record(appearance="blue"),
        _record(time_zone="Mars/Olympus"),
        _record(time_zone=7),
        _record(etag=""),
        _record(etag="bad etag"),
        _record(etag="x" * 129),
        _record(welcome_seen={"Flow": "2026-11-20T09:00:00Z"}),
        _record(welcome_seen={"flow": "yesterday"}),
        _record(welcome_seen=[]),
        {k: v for k, v in _record().items() if k != "appearance"},
        [],
        "dark",
    )
    for bad in cases:
        with pytest.raises(PreferencesError) as error:
            parse_preferences(bad)
        assert error.value.error_class == "contract_mismatch"


def test_get_sends_the_person_token_and_correlation_id() -> None:
    client, transport = _client((200, _record()))
    prefs = client.get(TOKEN, correlation_id=CID)
    assert prefs == Preferences("de", "dark", "Europe/Berlin", {}, "e1")
    method, url, headers, body = transport.calls[0]
    assert (method, url, body) == ("GET", BASE + ME_PATH, None)
    assert headers["Authorization"] == f"Bearer {TOKEN}"
    assert headers["X-Papaia-Correlation-Id"] == CID


@pytest.mark.parametrize(
    ("status", "error_class"),
    [
        (401, "unauthenticated"),
        (403, "forbidden_or_not_found"),
        (404, "forbidden_or_not_found"),
        (412, "conflict"),
        (500, "upstream_unavailable"),
        (503, "upstream_unavailable"),
    ],
)
def test_get_maps_refusals_to_error_classes(status: int, error_class: str) -> None:
    client, _ = _client((status, {"error": "x"}))
    with pytest.raises(PreferencesError) as error:
        client.get(TOKEN, correlation_id=CID)
    assert error.value.error_class == error_class
    assert TOKEN not in str(error.value)


def test_get_maps_transport_failure_and_bad_json() -> None:
    client, _ = _client((0, OSError("refused")), (200, b"{not json"))
    with pytest.raises(PreferencesError) as error:
        client.get(TOKEN, correlation_id=CID)
    assert error.value.error_class == "upstream_unavailable"
    with pytest.raises(PreferencesError) as error:
        client.get(TOKEN, correlation_id=CID)
    assert error.value.error_class == "contract_mismatch"


def test_client_rejects_bad_base_url_and_token() -> None:
    for base in ("ftp://prefs", "prefs:8080", "http://prefs/api?x=1", "http://user@prefs"):
        with pytest.raises(ValueError, match="base_url"):
            PreferencesClient(base, transport=FakeTransport())
    client, transport = _client()
    for token in ("", "a b", "x\n", "t" * 20000):
        with pytest.raises(ValueError, match="token"):
            client.get(token, correlation_id=CID)
    assert transport.calls == []


# --- session and pk_ui ------------------------------------------------------------------


def test_cookie_with_new_etag_reloads_before_rendering() -> None:
    session: dict[str, Any] = {}
    client, transport = _client((200, _record()), (200, _record(appearance="light", etag="e2")))
    load_on_login(session, client, lambda: TOKEN, correlation_id=CID)
    same = current_preferences(
        session, "a=1; pk_ui=dark.de.e1", client=client, token=lambda: TOKEN, correlation_id=CID
    )
    assert same.appearance == "dark"
    assert len(transport.calls) == 1
    changed = current_preferences(
        session, "pk_ui=light.de.e2; b=2", client=client, token=lambda: TOKEN, correlation_id=CID
    )
    assert changed.appearance == "light"
    assert len(transport.calls) == 2
    assert session[SESSION_KEY]["etag"] == "e2"


def test_cookie_values_never_replace_prefs() -> None:
    """The cookie only says that something changed; the values come from prefs."""
    session: dict[str, Any] = {}
    client, _ = _client((200, _record()), (200, _record(appearance="dark", etag="e3")))
    load_on_login(session, client, lambda: TOKEN, correlation_id=CID)
    prefs = current_preferences(
        session, "pk_ui=light.en.e3", client=client, token=lambda: TOKEN, correlation_id=CID
    )
    assert (prefs.appearance, prefs.locale) == ("dark", "de")


def test_missing_or_broken_session_reloads() -> None:
    client, transport = _client((200, _record()), (200, _record()))
    session: dict[str, Any] = {SESSION_KEY: {"appearance": "evil", "etag": "e1"}}
    prefs = current_preferences(
        session, None, client=client, token=lambda: TOKEN, correlation_id=CID
    )
    assert prefs.appearance == "dark"
    empty: dict[str, Any] = {}
    current_preferences(empty, "", client=client, token=lambda: TOKEN, correlation_id=CID)
    assert len(transport.calls) == 2


def test_unreadable_cookie_keeps_the_session() -> None:
    session: dict[str, Any] = {}
    client, transport = _client((200, _record()))
    load_on_login(session, client, lambda: TOKEN, correlation_id=CID)
    broken = ("pk_ui=", "pk_ui=dark.de", "pk_ui=purple.de.e9", "pk_ui=dark.de.e 9", "x" * 9000)
    for cookie in broken:
        prefs = current_preferences(
            session, cookie, client=client, token=lambda: TOKEN, correlation_id=CID
        )
        assert prefs.etag == "e1"
    assert len(transport.calls) == 1


def test_parse_ui_cookie() -> None:
    parsed = parse_ui_cookie("pk_ui=system.browser.AbC_-9~")
    assert parsed is not None
    assert (parsed.appearance, parsed.locale, parsed.etag) == ("system", "browser", "AbC_-9~")
    assert parse_ui_cookie("other_pk_ui=dark.de.e1") is None
    assert parse_ui_cookie(None) is None


def test_set_cookie_attributes() -> None:
    prefs = parse_preferences(_record(etag="Zx-9_"))
    header = ui_set_cookie(prefs, domain="example.test")
    assert header == "pk_ui=dark.de.Zx-9_; Domain=example.test; Path=/; Secure; SameSite=Lax"
    assert "Max-Age" not in header
    assert "Expires" not in header
    assert ui_set_cookie(prefs, domain=None) == "pk_ui=dark.de.Zx-9_; Path=/; Secure; SameSite=Lax"
    for domain in ("", "example.test; HttpOnly", ".example.test", "exa mple.test", "a" * 300):
        with pytest.raises(ValueError, match="domain"):
            ui_set_cookie(prefs, domain=domain)


def test_sidebar_cookie_is_set_for_the_domain_of_pk_ui() -> None:
    assert sidebar_set_cookie("collapsed", domain="example.test") == (
        "pk_sidebar=collapsed; Domain=example.test; Path=/; Max-Age=31536000; HttpOnly; "
        "Secure; SameSite=Lax"
    )
    assert sidebar_set_cookie("pinned", domain=None, secure=False) == (
        "pk_sidebar=pinned; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax"
    )
    for value in ("", "open", None, "pinned; Domain=evil.test"):
        with pytest.raises(ValueError, match="sidebar"):
            sidebar_set_cookie(value, domain=None)
    for domain in ("", ".example.test", "example.test; Secure"):
        with pytest.raises(ValueError, match="domain"):
            sidebar_set_cookie("pinned", domain=domain)


# --- writing ----------------------------------------------------------------------------


class Sink:
    def __init__(self) -> None:
        self.rows: list[dict[str, object]] = []

    def __call__(self, row: dict[str, object]) -> None:
        validate_event({**row, "source_seq": len(self.rows) + 1})
        self.rows.append(row)


def _write(
    client: PreferencesClient, session: dict[str, Any], change: dict[str, Any], sink: Sink
) -> Any:
    return write_preferences(
        session,
        client,
        lambda: TOKEN,
        change,
        sub=SUB,
        azp=AZP,
        writer="flow/web",
        audit=sink,
        correlation_id=CID,
        domain="example.test",
    )


def test_write_puts_with_if_match_sets_cookie_and_audits_field_names() -> None:
    session: dict[str, Any] = {}
    client, transport = _client((200, _record()), (200, _record(appearance="light", etag="e2")))
    load_on_login(session, client, lambda: TOKEN, correlation_id=CID)
    sink = Sink()
    result = _write(client, session, appearance_change("light"), sink)
    method, url, headers, body = transport.calls[1]
    assert (method, url) == ("PUT", BASE + ME_PATH)
    assert headers["If-Match"] == '"e1"'
    assert headers["Content-Type"] == "application/json"
    assert json.loads(body or b"") == {"appearance": "light"}
    assert result.preferences.appearance == "light"
    assert result.set_cookie.startswith("pk_ui=light.de.e2; Domain=example.test;")
    assert session[SESSION_KEY]["etag"] == "e2"
    assert len(sink.rows) == 1
    row = sink.rows[0]
    assert row["result"] == "allowed"
    assert row["correlation_id"] == CID
    assert row["effect"] == "write"
    assert row["role"] == "caller"
    assert row["detail"] == {"objects": ["appearance"]}
    assert "light" not in json.dumps(row)
    assert TOKEN not in json.dumps(row)


def test_write_retries_once_after_a_stale_etag() -> None:
    session: dict[str, Any] = {}
    client, transport = _client(
        (200, _record()),
        (412, {"error": "conflict"}),
        (200, _record(etag="e5", locale="en")),
        (200, _record(etag="e6", locale="en", appearance="light")),
    )
    load_on_login(session, client, lambda: TOKEN, correlation_id=CID)
    sink = Sink()
    result = _write(client, session, appearance_change("light"), sink)
    assert transport.calls[3][2]["If-Match"] == '"e5"'
    assert (result.preferences.locale, result.preferences.etag) == ("en", "e6")
    assert [r["result"] for r in sink.rows] == ["allowed"]


def test_failed_write_audits_once_and_keeps_session() -> None:
    session: dict[str, Any] = {}
    client, _ = _client((200, _record()), (403, {"error": "forbidden"}))
    load_on_login(session, client, lambda: TOKEN, correlation_id=CID)
    sink = Sink()
    with pytest.raises(PreferencesError) as error:
        _write(client, session, language_change("en"), sink)
    assert error.value.error_class == "forbidden_or_not_found"
    assert session[SESSION_KEY]["etag"] == "e1"
    assert len(sink.rows) == 1
    assert sink.rows[0]["result"] == "denied"
    assert sink.rows[0]["error_code"] == "PK-ACCESS-001"


def test_upstream_failure_audits_error() -> None:
    session: dict[str, Any] = {}
    client, _ = _client((200, _record()), (0, OSError("down")))
    load_on_login(session, client, lambda: TOKEN, correlation_id=CID)
    sink = Sink()
    with pytest.raises(PreferencesError):
        _write(client, session, language_change("browser"), sink)
    assert [(r["result"], r["error_code"]) for r in sink.rows] == [("error", "PK-UPSTREAM-001")]


def test_write_validates_the_change_before_sending() -> None:
    session: dict[str, Any] = {}
    client, transport = _client((200, _record()))
    load_on_login(session, client, lambda: TOKEN, correlation_id=CID)
    sink = Sink()
    for change in (
        {},
        {"appearance": "blue"},
        {"preferred_channel": "mail"},
        {"welcome_seen": {"studio": "2026-11-20T09:00:00Z"}},
        {"welcome_seen": {"flow": "2026-11-20T09:00:00Z", "me": "2026-11-20T09:00:00Z"}},
        {"time_zone": "Nowhere/City"},
    ):
        with pytest.raises(PreferencesError) as error:
            _write(client, session, change, sink)
        assert error.value.error_class == "invalid_input"
    assert len(transport.calls) == 1
    assert [r["error_code"] for r in sink.rows] == ["PK-INPUT-001"] * 6


def test_form_values_are_closed_sets() -> None:
    assert appearance_change("dark") == {"appearance": "dark"}
    assert language_change("browser") == {"locale": "browser"}
    for value in ("system", "", None, "DARK", ["dark"]):
        with pytest.raises(PreferencesError):
            appearance_change(value)
    for value in ("fr", "", None, "de "):
        with pytest.raises(PreferencesError):
            language_change(value)


def test_welcome_change_writes_only_the_own_surface() -> None:
    moment = datetime(2026, 11, 22, 8, 30, 15, 999, tzinfo=UTC)
    assert welcome_change("flow", moment) == {"welcome_seen": {"flow": "2026-11-22T08:30:15Z"}}
    for bad in ("Flow", "", "a" * 40, "flow/x"):
        with pytest.raises(PreferencesError):
            welcome_change(bad, moment)
    with pytest.raises(ValueError, match="aware"):
        welcome_change("flow", datetime(2026, 11, 22, 8, 30))  # noqa: DTZ001 - the test case


def test_welcome_seen_round_trip() -> None:
    session: dict[str, Any] = {}
    seen = {"flow": "2026-11-22T08:30:15Z"}
    client, transport = _client((200, _record()), (200, _record(welcome_seen=seen, etag="e2")))
    load_on_login(session, client, lambda: TOKEN, correlation_id=CID)
    sink = Sink()
    moment = datetime(2026, 11, 22, 8, 30, 15, tzinfo=UTC)
    result = _write(client, session, welcome_change("flow", moment), sink)
    assert json.loads(transport.calls[1][3] or b"") == {"welcome_seen": seen}
    assert result.preferences.welcome_seen == seen
    assert sink.rows[0]["detail"] == {"objects": ["welcome_seen"]}


# --- return target ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("referer", "expected"),
    [
        ("https://flow.example.test/tasks?view=open", "/tasks?view=open"),
        ("https://flow.example.test/", "/"),
        ("https://flow.example.test", "/"),
        ("https://flow.example.test:443/tasks", "/"),
        ("https://other.example.test/tasks", "/"),
        ("http://flow.example.test/tasks", "/"),
        ("https://flow.example.test.evil.test/tasks", "/"),
        ("https://user@flow.example.test/tasks", "/"),
        ("https://flow.example.test//evil.test/x", "/"),
        ("https://flow.example.test/a\\b", "/"),
        ("https://flow.example.test/tasks#top", "/tasks"),
        ("https://flow.example.test/a\nb", "/"),
        ("/tasks", "/"),
        ("", "/"),
        (None, "/"),
        ("https://flow.example.test/" + "a" * 3000, "/"),
    ],
)
def test_return_target_only_same_origin(referer: str | None, expected: str) -> None:
    assert return_target(referer, origin="https://flow.example.test") == expected


def test_a_revoked_identity_keeps_its_own_code() -> None:
    assert PreferencesError(ErrorClass.IDENTITY_REVOKED, "exchange").code == "PK-IDENTITY-001"
