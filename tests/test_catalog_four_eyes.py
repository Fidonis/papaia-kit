"""Four-eyes setting of the platform (E-18, Ä-52, OPS-18).

One installation setting ``approvals.four_eyes`` in the catalog decides for
every module whether an approval needs a second person. Profile ``kritis`` is
always on; a missing or unreadable catalog counts as on (fail closed).
"""

from __future__ import annotations

import copy
import dataclasses
import json
from types import MappingProxyType
from typing import Any

import pytest

from papaia_kit.catalog import (
    FOUR_EYES_DEFAULT,
    SELF_APPROVAL_FLAG,
    SELF_REVIEW_CODE,
    Catalog,
    CatalogError,
    ReviewDecision,
    four_eyes_required,
    four_eyes_setting,
    parse_services,
    review_decision,
)
from papaia_kit.errors import ErrorClass, class_for_code, is_known_code
from tests.schema_helpers import EXAMPLES, load_json

SERVICES: dict[str, Any] = load_json(EXAMPLES / "platform-services.example.json")
DORA = "4c0a9e1d-2b7f-4f53-9d0e-6a1c2b3d4e5f"
GERD = "7d1e2f3a-4b5c-4d6e-8f9a-0b1c2d3e4f5a"


def _document(profile: str | None, approvals: object) -> dict[str, Any]:
    document = copy.deepcopy(SERVICES)
    if profile is None:
        document.pop("security_profile", None)
    else:
        document["security_profile"] = profile
    if profile == "kritis":
        document["delegations"] = {"idle_days": 7, "max_days": 30}
    if approvals is None:
        document.pop("approvals", None)
    else:
        document["approvals"] = approvals
    return document


def _catalog(profile: str | None, approvals: object) -> Catalog:
    return parse_services(json.dumps(_document(profile, approvals)).encode("utf-8"))


def _forged(profile: str | None, approvals: object) -> Catalog:
    """A catalog object whose data the schema would refuse: the helper must not trust it."""
    base = _catalog("standard", {"four_eyes": "off"})
    data = dict(base.data)
    if profile is None:
        data.pop("security_profile", None)
    else:
        data["security_profile"] = profile
    if approvals is None:
        data.pop("approvals", None)
    else:
        data["approvals"] = approvals
    return dataclasses.replace(base, data=MappingProxyType(data))


def test_default_is_off() -> None:
    assert FOUR_EYES_DEFAULT == "off"


def test_example_catalog_validates_with_the_default() -> None:
    catalog = parse_services(json.dumps(SERVICES).encode("utf-8"))
    assert four_eyes_setting(catalog) == "off"
    assert four_eyes_required(catalog) is False


@pytest.mark.parametrize(
    ("profile", "approvals", "setting"),
    [
        ("standard", {"four_eyes": "off"}, "off"),
        ("standard", {"four_eyes": "on"}, "on"),
        ("standard", {}, "off"),
        ("standard", None, "off"),
        (None, None, "off"),
        (None, {"four_eyes": "on"}, "on"),
        ("kritis", {"four_eyes": "on"}, "on"),
    ],
    ids=[
        "standard off",
        "standard on",
        "standard empty block",
        "standard no block",
        "no profile no block",
        "no profile on",
        "kritis on",
    ],
)
def test_setting_of_a_checked_catalog(profile: str | None, approvals: object, setting: str) -> None:
    catalog = _catalog(profile, approvals)
    assert four_eyes_setting(catalog) == setting
    assert four_eyes_required(catalog) is (setting == "on")


@pytest.mark.parametrize(
    "approvals",
    [{"four_eyes": "off"}, {}, None, {"four_eyes": "on"}, {"four_eyes": False}, "off"],
    ids=["off", "empty block", "no block", "on", "boolean false", "block as text"],
)
def test_kritis_is_always_on_whatever_the_field_says(approvals: object) -> None:
    catalog = _forged("kritis", approvals)
    assert four_eyes_setting(catalog) == "on"
    assert four_eyes_required(catalog) is True


@pytest.mark.parametrize(
    "approvals",
    [{"four_eyes": True}, {"four_eyes": "OFF"}, {"four_eyes": ""}, {"four_eyes": None}, ["off"]],
    ids=["boolean", "upper case", "empty", "null", "list"],
)
def test_anything_but_off_counts_as_on(approvals: object) -> None:
    assert four_eyes_required(_forged("standard", approvals)) is True


def test_unknown_profile_counts_as_on() -> None:
    assert four_eyes_required(_forged("relaxed", {"four_eyes": "off"})) is True


@pytest.mark.parametrize(
    "catalog",
    [None, {}, {"security_profile": "standard", "approvals": {"four_eyes": "off"}}, b"{}", "off"],
    ids=["missing catalog", "empty mapping", "raw document", "bytes", "text"],
)
def test_missing_or_unchecked_catalog_fails_closed(catalog: object) -> None:
    # Only a catalog checked by parse_services may switch the rule off.
    assert four_eyes_setting(catalog) == "on"  # type: ignore[arg-type]
    assert four_eyes_required(catalog) is True  # type: ignore[arg-type]


def test_kritis_off_is_refused_by_the_reader() -> None:
    with pytest.raises(CatalogError):
        _catalog("kritis", {"four_eyes": "off"})


def test_kritis_without_the_setting_is_refused_by_the_reader() -> None:
    with pytest.raises(CatalogError):
        _catalog("kritis", None)


def test_old_single_admin_exception_is_refused_by_the_reader() -> None:
    with pytest.raises(CatalogError):
        _catalog("standard", {"single_admin_exception": True})


# Review decision: one person submits, one approves.


def test_second_person_is_allowed_with_the_setting_on() -> None:
    decision = review_decision(
        _catalog("standard", {"four_eyes": "on"}), submitter=DORA, approver=GERD
    )
    assert decision == ReviewDecision(allowed=True, self_approval=False, error_code=None)
    assert decision.audit_detail == {}


def test_second_person_is_allowed_with_the_setting_off() -> None:
    decision = review_decision(
        _catalog("standard", {"four_eyes": "off"}), submitter=DORA, approver=GERD
    )
    assert decision.allowed is True
    assert decision.self_approval is False
    assert decision.audit_detail == {}


@pytest.mark.parametrize(
    ("profile", "approvals"),
    [("standard", {"four_eyes": "on"}), ("kritis", {"four_eyes": "on"})],
    ids=["standard on", "kritis"],
)
def test_self_approval_is_refused_while_four_eyes_are_on(
    profile: str, approvals: dict[str, str]
) -> None:
    # PLT-76-A2 after Ä-52: refused with the message of pattern 8.
    decision = review_decision(_catalog(profile, approvals), submitter=DORA, approver=DORA)
    assert decision.allowed is False
    assert decision.self_approval is False
    assert decision.error_code == SELF_REVIEW_CODE == "PK-REVIEW-SELF"
    assert decision.audit_detail == {}


def test_self_approval_is_refused_on_a_missing_catalog() -> None:
    decision = review_decision(None, submitter=DORA, approver=DORA)
    assert decision.allowed is False
    assert decision.error_code == SELF_REVIEW_CODE


def test_self_approval_is_allowed_and_flagged_while_four_eyes_are_off() -> None:
    # Ä-52 A4: the approval goes through with the audit flag selbstfreigabe: true.
    decision = review_decision(
        _catalog("standard", {"four_eyes": "off"}), submitter=DORA, approver=DORA
    )
    assert decision.allowed is True
    assert decision.self_approval is True
    assert decision.error_code is None
    assert SELF_APPROVAL_FLAG == "selbstfreigabe"
    assert decision.audit_detail == {"selbstfreigabe": True}


def test_self_review_code_is_a_kit_error_code() -> None:
    assert is_known_code(SELF_REVIEW_CODE)
    assert class_for_code(SELF_REVIEW_CODE) is ErrorClass.FORBIDDEN_OR_NOT_FOUND


@pytest.mark.parametrize(
    ("submitter", "approver"),
    [("", GERD), (DORA, ""), (DORA, None), (None, GERD), (DORA, 7), ("x" * 256, GERD)],
    ids=[
        "empty submitter",
        "empty approver",
        "approver none",
        "submitter none",
        "number",
        "too long",
    ],
)
def test_review_decision_validates_the_persons(submitter: object, approver: object) -> None:
    with pytest.raises(ValueError):
        review_decision(
            _catalog("standard", {"four_eyes": "off"}),
            submitter=submitter,  # type: ignore[arg-type]
            approver=approver,  # type: ignore[arg-type]
        )


def test_audit_detail_is_read_only() -> None:
    decision = review_decision(
        _catalog("standard", {"four_eyes": "off"}), submitter=DORA, approver=DORA
    )
    with pytest.raises(TypeError):
        decision.audit_detail["selbstfreigabe"] = False  # type: ignore[index]
