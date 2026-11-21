"""Pattern 9: dates, times and numbers from ``contract/vectors/formats.json``."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from html.parser import HTMLParser
from typing import Any

import pytest

from papaia_kit._resources import contract_dir
from papaia_kit.ui import formats

VECTORS_FILE = contract_dir() / "vectors" / "formats.json"


def _vectors() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(VECTORS_FILE.read_text(encoding="utf-8"))
    return data


MOMENTS = _vectors()["vectors"]["moments"]
NUMBERS = _vectors()["vectors"]["numbers"]


@pytest.mark.parametrize("vector", MOMENTS, ids=[v["name"] for v in MOMENTS])
def test_moment_vectors(vector: dict[str, Any]) -> None:
    moment = formats.format_moment(
        datetime.fromisoformat(vector["value"]),
        kind=vector["kind"],
        lang=vector["lang"],
        time_zone=vector["time_zone"],
    )
    assert moment.weekday == vector["weekday"]
    assert moment.date == vector["date"]
    assert moment.time == vector["time"]
    assert moment.iso == vector["iso"]
    assert moment.text == vector["text"]


@pytest.mark.parametrize("vector", NUMBERS, ids=[v["name"] for v in NUMBERS])
def test_number_vectors(vector: dict[str, Any]) -> None:
    assert (
        formats.format_number(vector["value"], vector["lang"], vector["decimals"])
        == (vector["expected"])
    )


def test_plt_76_a8_values_in_both_languages() -> None:
    """PLT-62-A8: the frozen values, character for character."""
    value = datetime.fromisoformat("2026-03-07T14:05:00+01:00")
    de = formats.format_moment(value, kind="log", lang="de", time_zone="Europe/Berlin")
    en = formats.format_moment(value, kind="log", lang="en", time_zone="Europe/Berlin")
    assert (de.date, de.time) == ("07.03.2026", "14:05")
    assert (en.date, en.time) == ("7 Mar 2026", "14:05")
    assert formats.format_number(Decimal("1234567.5"), "de") == "1.234.567,5"
    assert formats.format_number(1234567.5, "en") == "1,234,567.5"


def test_weekday_per_kind_follows_the_change_list() -> None:
    """Ä-31: weekday with due, reminder and next run; never with log, version, data state."""
    assert formats.WEEKDAY_KINDS == {
        "due": True,
        "reminder": True,
        "next_run": True,
        "log": False,
        "version": False,
        "data_state": False,
    }
    value = datetime.fromisoformat("2026-03-07T14:05:00+01:00")
    for kind, shown in formats.WEEKDAY_KINDS.items():
        for lang, text in (("de", "Sa., 07.03.2026, 14:05"), ("en", "Sat 7 Mar 2026, 14:05")):
            moment = formats.format_moment(value, kind=kind, lang=lang, time_zone="Europe/Berlin")
            assert (moment.weekday is not None) is shown
            if shown:
                assert moment.text == text
            assert re.search(r"Mon|Tue|Wed|Thu|Fri|Sat|Sun|Mo\.|Sa\.", moment.date) is None


class _Markup(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict[str, str | None]]] = []
        self.text = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, dict(attrs)))

    def handle_data(self, data: str) -> None:
        self.text += data


def test_markup_puts_the_weekday_in_its_own_element() -> None:
    value = datetime.fromisoformat("2026-03-07T14:05:00+01:00")
    moment = formats.format_moment(value, kind="due", lang="de", time_zone="Europe/Berlin")
    parser = _Markup()
    parser.feed(formats.moment_html(moment))
    assert parser.tags == [
        ("span", {"data-pk-weekday": None}),
        ("time", {"datetime": "2026-03-07T14:05:00+01:00"}),
    ]
    assert parser.text == moment.text


def test_markup_without_weekday_is_one_time_element() -> None:
    value = datetime.fromisoformat("2026-03-07T14:05:00+01:00")
    moment = formats.format_moment(value, kind="version", lang="en", time_zone="Europe/Berlin")
    assert formats.moment_html(moment) == (
        '<time datetime="2026-03-07T14:05:00+01:00">7 Mar 2026, 14:05</time>'
    )


def test_server_formats_in_the_time_zone_of_the_person() -> None:
    value = datetime(2026, 3, 7, 2, 30, tzinfo=UTC)
    moment = formats.format_moment(value, kind="log", lang="en", time_zone="America/New_York")
    assert (moment.date, moment.time) == ("6 Mar 2026", "21:30")
    assert moment.iso == "2026-03-06T21:30:00-05:00"


def test_fixed_offset_input_is_accepted() -> None:
    value = datetime(2026, 3, 7, 14, 5, tzinfo=timezone(timedelta(hours=1)))
    assert formats.format_moment(value, kind="log", lang="de", time_zone="UTC").time == "13:05"


@pytest.mark.parametrize(
    ("value", "kind", "lang", "time_zone"),
    [
        (datetime(2026, 3, 7, 14, 5), "log", "de", "Europe/Berlin"),  # naive
        (datetime(2026, 3, 7, 14, 5, tzinfo=UTC), "birthday", "de", "Europe/Berlin"),
        (datetime(2026, 3, 7, 14, 5, tzinfo=UTC), "log", "fr", "Europe/Berlin"),
        (datetime(2026, 3, 7, 14, 5, tzinfo=UTC), "log", "de", "Mars/Olympus"),
        (datetime(2026, 3, 7, 14, 5, tzinfo=UTC), "log", "de", "../../etc/passwd"),
        (datetime(2026, 3, 7, 14, 5, tzinfo=UTC), "log", "de", "E" * 65),
        ("2026-03-07T14:05:00+01:00", "log", "de", "Europe/Berlin"),
    ],
)
def test_invalid_moment_input_is_rejected(value: Any, kind: Any, lang: Any, time_zone: Any) -> None:
    with pytest.raises(ValueError, match="format"):
        formats.format_moment(value, kind=kind, lang=lang, time_zone=time_zone)


@pytest.mark.parametrize(
    ("value", "decimals"),
    [
        (True, None),
        (float("nan"), None),
        (float("inf"), None),
        (Decimal("NaN"), None),
        ("12,5", None),
        ("1e5", None),
        (" 12", None),
        ("1" * 65, None),
        (12, -1),
        (12, 13),
        (None, None),
    ],
)
def test_invalid_number_input_is_rejected(value: Any, decimals: Any) -> None:
    with pytest.raises(ValueError, match="format"):
        formats.format_number(value, "de", decimals)


def test_unknown_language_for_numbers_is_rejected() -> None:
    with pytest.raises(ValueError, match="format"):
        formats.format_number(1, "fr")


def test_month_list_is_the_kits_own() -> None:
    """Fixed patterns and an own month list, not locale data (``Sep``, never ``Sept``)."""
    en = _vectors()["languages"]["en"]
    assert en["months"][8] == "Sep"
    assert len(en["months"]) == 12
    assert len(en["weekdays"]) == 7
    assert len(_vectors()["languages"]["de"]["weekdays"]) == 7
