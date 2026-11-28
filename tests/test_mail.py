"""Mail template of the notifications (oberflaeche 3.5, 7; PLT-78 with Ä-32, RE-48)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from papaia_kit import contract_dir, ui_dist_dir
from papaia_kit.ui.mail import KINDS, MailInputError, render_notification
from tests.shell_dom import Element, parse, tag

MAIL = contract_dir() / "mail"
INPUTS = sorted(p.stem for p in (MAIL / "inputs").glob("*.json"))


def _input(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((MAIL / "inputs" / f"{name}.json").read_text("utf-8"))
    return data


def _base(**changes: object) -> dict[str, Any]:
    data = _input("reminder-assistant-de")
    data.update(changes)
    return {k: v for k, v in data.items() if v is not None}


def _links(html: str) -> list[str]:
    root: Element = parse(html)
    return [a.attrs.get("href") or "" for a in root.find_all(tag("a"))]


def test_reference_inputs_cover_both_kinds_and_languages() -> None:
    data = [_input(n) for n in INPUTS]
    assert {d["kind"] for d in data} == set(KINDS) == {"reminder", "task"}
    assert {d["lang"] for d in data} == {"de", "en"}


@pytest.mark.parametrize("name", INPUTS)
def test_golden_rendering(name: str) -> None:
    mail = render_notification(_input(name))
    expected = MAIL / "expected"
    head = json.loads((expected / f"{name}.json").read_text("utf-8"))
    assert {"sender_name": mail.sender_name, "subject": mail.subject} == head
    assert mail.text == (expected / f"{name}.txt").read_text("utf-8")
    assert mail.html == (expected / f"{name}.html").read_text("utf-8")


def test_every_expected_file_has_an_input() -> None:
    stems = {p.name.split(".")[0] for p in (MAIL / "expected").iterdir()}
    assert stems == set(INPUTS)


@pytest.mark.parametrize(
    ("lang", "kind", "title", "subject"),
    [
        ("de", "reminder", "Rechnung Y prüfen", "Erinnerung: Rechnung Y prüfen"),
        ("de", "task", "Urlaubsantrag Cem", "Aufgabe: Urlaubsantrag Cem"),
        ("en", "reminder", "Check invoice Y", "Reminder: Check invoice Y"),
        ("en", "task", "Leave request Cem", "Task: Leave request Cem"),
    ],
)
def test_subject_is_kind_colon_title(lang: str, kind: str, title: str, subject: str) -> None:
    """Ä-32: subject '<Art>: <Titel>' with the kinds 'Erinnerung' and 'Aufgabe' only."""
    assert render_notification(_base(lang=lang, kind=kind, title=title)).subject == subject


def test_same_sender_name_for_every_module() -> None:
    """Ä-32: sender name '<Name der Installation>' for all mails, never with the module."""
    flow = render_notification(_base(module="Flow", kind="task"))
    assistant = render_notification(_base(module="Assistant", kind="reminder"))
    assert flow.sender_name == assistant.sender_name == "Musterfirma"


@pytest.mark.parametrize("name", INPUTS)
def test_first_line_names_the_module_and_footer_repeats_it(name: str) -> None:
    data = _input(name)
    mail = render_notification(data)
    first = {"de": "Aus", "en": "From"}[data["lang"]]
    lines = mail.text.splitlines()
    assert lines[0] == f"{first} {data['module']}"
    footer = mail.text.rsplit("\n\n", 1)[1]
    assert data["module"] in footer
    assert data["installation"] in footer
    html_footer = mail.html.rsplit('data-pk-part="footer"', 1)[1]
    assert data["module"] in html_footer
    assert f">{first} {data['module']}<" in mail.html


@pytest.mark.parametrize("name", INPUTS)
def test_one_link_to_the_object_and_one_to_the_notifications(name: str) -> None:
    data = _input(name)
    mail = render_notification(data)
    assert _links(mail.html) == [data["object_url"], data["notifications_url"]]
    assert mail.text.count(data["object_url"]) == 1
    assert mail.text.count(data["notifications_url"]) == 1


def test_html_escapes_values() -> None:
    mail = render_notification(_base(title='Prüfen <b>"x"</b> & y'))
    assert "<b>" not in mail.html
    assert "Prüfen &lt;b&gt;&#34;x&#34;&lt;/b&gt; &amp; y" in mail.html
    assert mail.subject == 'Erinnerung: Prüfen <b>"x"</b> & y'


def test_logo_is_optional() -> None:
    assert "<img" not in render_notification(_base(logo_src=None)).html
    assert '<img src="cid:brand-logo"' in render_notification(_base(logo_src="cid:brand-logo")).html


def test_templates_are_shipped_in_dist() -> None:
    for name in ("notification.html.j2", "notification.txt.j2"):
        assert (ui_dist_dir() / "mail" / name).is_file()


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"kind": "notice"}, "kind"),
        ({"lang": "fr"}, "lang"),
        ({"title": ""}, "title"),
        ({"title": "x" * 121}, "title"),
        ({"title": "Rechnung\r\nBcc: x@example.test"}, "title"),
        ({"title": "Rechnung\u202eY"}, "title"),
        ({"installation": "Muster\nfirma"}, "installation"),
        ({"module": 7}, "module"),
        ({"object_url": "http://flow.example.test/runs/1"}, "object_url"),
        ({"object_url": "javascript:alert(1)"}, "object_url"),
        ({"object_url": "https://u:p@flow.example.test/"}, "object_url"),
        ({"notifications_url": "https://me.example.test/a\nb"}, "notifications_url"),
        ({"logo_src": "data:image/png;base64,AAAA"}, "logo_src"),
        ({"body": "one sentence"}, "body"),
        ({"body": ["x"] * 4}, "body"),
        ({"body": ["x" * 301]}, "body"),
        ({"content": "from an integration"}, "unknown"),
    ],
)
def test_input_is_validated(changes: dict[str, object], message: str) -> None:
    with pytest.raises(MailInputError, match=message):
        render_notification(_base(**changes))


def test_missing_field_is_refused() -> None:
    data = _base()
    del data["object_url"]
    with pytest.raises(MailInputError, match="object_url"):
        render_notification(data)


def test_input_must_be_a_mapping() -> None:
    with pytest.raises(MailInputError):
        render_notification([])  # type: ignore[arg-type]


def test_fixture_folder_holds_only_inputs_and_expected() -> None:
    assert sorted(p.name for p in MAIL.iterdir()) == ["README.md", "expected", "inputs"]
