"""Delegation lifetime published in the catalog (E-22, PLT-58-A6/A9 after Ä-57).

Holders and the personal area compute expiry dates from the values the core
publishes in ``services.json``, never from numbers of their own.
"""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from papaia_kit.catalog import (
    DELEGATION_DAYS_LIMIT,
    CatalogError,
    DelegationLifetime,
    parse_services,
)
from tests.schema_helpers import EXAMPLES, load_json

SERVICES: dict[str, Any] = load_json(EXAMPLES / "platform-services.example.json")
GRANTED = datetime(2026, 11, 21, 9, 30, tzinfo=UTC)


def _catalog(profile: str | None, delegations: dict[str, int] | None) -> bytes:
    document = copy.deepcopy(SERVICES)
    if profile is None:
        document.pop("security_profile", None)
    else:
        document["security_profile"] = profile
    if profile == "kritis":
        # The four-eyes setting is always on and stated explicitly in kritis.
        document["approvals"] = {"four_eyes": "on"}
    if delegations is None:
        document.pop("delegations", None)
    else:
        document["delegations"] = delegations
    return json.dumps(document).encode("utf-8")


def _problems(data: bytes) -> tuple[str, ...]:
    with pytest.raises(CatalogError) as caught:
        parse_services(data)
    return caught.value.problems


def test_limit_is_365_days() -> None:
    assert DELEGATION_DAYS_LIMIT == 365


def test_example_catalog_publishes_90_and_180_days() -> None:
    lifetime = parse_services(json.dumps(SERVICES).encode()).delegation_lifetime
    assert lifetime == DelegationLifetime(idle_days=90, max_days=180)


@pytest.mark.parametrize(
    ("profile", "delegations", "expected"),
    [
        ("standard", {"idle_days": 365, "max_days": 365}, (365, 365)),
        ("standard", {"idle_days": 14, "max_days": 60}, (14, 60)),
        ("kritis", {"idle_days": 3, "max_days": 14}, (3, 14)),
        ("kritis", {"idle_days": 7, "max_days": 30}, (7, 30)),
    ],
)
def test_published_values_are_used(
    profile: str, delegations: dict[str, int], expected: tuple[int, int]
) -> None:
    lifetime = parse_services(_catalog(profile, delegations)).delegation_lifetime
    assert (lifetime.idle_days, lifetime.max_days) == expected


@pytest.mark.parametrize(
    ("profile", "delegations", "expected"),
    [
        ("standard", None, (90, 180)),
        (None, None, (90, 180)),
        ("standard", {}, (90, 180)),
        ("standard", {"idle_days": 30}, (30, 180)),
        ("standard", {"max_days": 365}, (90, 365)),
        ("kritis", None, (7, 30)),
        ("kritis", {}, (7, 30)),
        ("kritis", {"idle_days": 2}, (2, 30)),
        ("kritis", {"max_days": 10}, (7, 10)),
    ],
)
def test_missing_values_take_the_contract_default_of_the_profile(
    profile: str | None, delegations: dict[str, int] | None, expected: tuple[int, int]
) -> None:
    lifetime = parse_services(_catalog(profile, delegations)).delegation_lifetime
    assert (lifetime.idle_days, lifetime.max_days) == expected


@pytest.mark.parametrize(
    ("profile", "delegations"),
    [
        ("standard", {"idle_days": 365, "max_days": 180}),
        ("standard", {"idle_days": 200}),
        ("standard", {"max_days": 30}),
        ("kritis", {"idle_days": 7, "max_days": 5}),
        ("kritis", {"max_days": 6}),
    ],
)
def test_idle_above_max_age_makes_the_catalog_invalid(
    profile: str, delegations: dict[str, int]
) -> None:
    assert _problems(_catalog(profile, delegations)) == (
        "delegations/idle_days: greater than max_days",
    )


@pytest.mark.parametrize(
    ("profile", "delegations"),
    [
        ("standard", {"idle_days": 366, "max_days": 366}),
        ("standard", {"idle_days": 90, "max_days": 400}),
        ("kritis", {"idle_days": 30, "max_days": 180}),
        ("kritis", {"idle_days": 8, "max_days": 30}),
        ("kritis", {"idle_days": 7, "max_days": 31}),
    ],
)
def test_values_outside_the_bounds_make_the_catalog_invalid(
    profile: str, delegations: dict[str, int]
) -> None:
    problems = _problems(_catalog(profile, delegations))
    assert problems
    assert all(p.startswith("delegations/") for p in problems), problems
    assert not any(str(v) in p for p in problems for v in delegations.values()), problems


def test_expiry_dates_follow_the_published_values() -> None:
    lifetime = DelegationLifetime(idle_days=90, max_days=180)
    assert lifetime.max_expires_at(GRANTED) == GRANTED + timedelta(days=180)
    assert lifetime.idle_expires_at(GRANTED) == GRANTED + timedelta(days=90)
    # Fresh grant: the idle period ends first.
    assert lifetime.expires_at(GRANTED) == GRANTED + timedelta(days=90)
    # Regular use pushes the idle end out, never past the maximum age.
    used = GRANTED + timedelta(days=150)
    assert lifetime.expires_at(GRANTED, last_used_at=used) == GRANTED + timedelta(days=180)
    used = GRANTED + timedelta(days=20)
    assert lifetime.expires_at(GRANTED, last_used_at=used) == used + timedelta(days=90)


def test_changed_values_change_the_dates_without_code_change() -> None:
    longer = parse_services(_catalog("standard", {"idle_days": 365, "max_days": 365}))
    shorter = parse_services(_catalog("kritis", {"idle_days": 7, "max_days": 30}))
    assert longer.delegation_lifetime.expires_at(GRANTED) == GRANTED + timedelta(days=365)
    assert shorter.delegation_lifetime.expires_at(GRANTED) == GRANTED + timedelta(days=7)


def test_expiry_keeps_the_time_zone_of_the_input() -> None:
    cet = timezone(timedelta(hours=1))
    granted = datetime(2026, 11, 21, 10, 30, tzinfo=cet)
    expires = DelegationLifetime(idle_days=7, max_days=30).expires_at(granted)
    assert expires.utcoffset() == timedelta(hours=1)
    assert expires == granted + timedelta(days=7)


@pytest.mark.parametrize(
    "call",
    [
        lambda lt: lt.expires_at(datetime(2026, 11, 21, 9, 30)),
        lambda lt: lt.max_expires_at(datetime(2026, 11, 21, 9, 30)),
        lambda lt: lt.idle_expires_at(datetime(2026, 11, 21, 9, 30)),
        lambda lt: lt.expires_at(GRANTED, last_used_at=datetime(2026, 11, 22)),
    ],
    ids=["expires_at", "max_expires_at", "idle_expires_at", "naive last use"],
)
def test_naive_times_are_rejected(call: Any) -> None:
    with pytest.raises(ValueError, match="time zone"):
        call(DelegationLifetime(idle_days=90, max_days=180))


def test_last_use_before_the_grant_is_rejected() -> None:
    with pytest.raises(ValueError, match="before the grant"):
        DelegationLifetime(idle_days=90, max_days=180).expires_at(
            GRANTED, last_used_at=GRANTED - timedelta(seconds=1)
        )


@pytest.mark.parametrize(
    ("idle", "max_days"),
    [(0, 180), (90, 0), (366, 366), (90, 366), (181, 180), (True, 180), (90, 180.0)],
)
def test_lifetime_rejects_values_outside_the_contract(idle: Any, max_days: Any) -> None:
    with pytest.raises(ValueError):
        DelegationLifetime(idle_days=idle, max_days=max_days)
