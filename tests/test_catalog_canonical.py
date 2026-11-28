"""RFC 8785 canonical form and the catalog entry hash."""

from __future__ import annotations

import hashlib
import json
import struct
from typing import Any

import pytest

from papaia_kit.catalog import canonical_json, content_hash
from tests.schema_helpers import EXAMPLES, load_json

# RFC 8785 section 3.2.2 (input as in the RFC, output byte for byte).
RFC_INPUT = (
    '{"numbers": [333333333.33333329, 1E30, 4.50, 2e-3, 0.000000000000000000000000001],'
    ' "string": "\\u20ac$\\u000F\\u000aA\'\\u0042\\u0022\\u005c\\\\\\"\\/",'
    ' "literals": [null, true, false]}'
)
RFC_OUTPUT = (
    '{"literals":[null,true,false],"numbers":[333333333.3333333,1e+30,4.5,0.002,1e-27],'
    '"string":"€$\\u000f\\nA\'B\\"\\\\\\\\\\"/"}'
)

# RFC 8785 appendix B: IEEE 754 bit pattern -> ECMAScript text.
NUMBERS = [
    ("0000000000000000", "0"),
    ("8000000000000000", "0"),
    ("0000000000000001", "5e-324"),
    ("8000000000000001", "-5e-324"),
    ("7fefffffffffffff", "1.7976931348623157e+308"),
    ("ffefffffffffffff", "-1.7976931348623157e+308"),
    ("4340000000000000", "9007199254740992"),
    ("c340000000000000", "-9007199254740992"),
    ("4430000000000000", "295147905179352830000"),
    ("44b52d02c7e14af5", "9.999999999999997e+22"),
    ("44b52d02c7e14af6", "1e+23"),
    ("44b52d02c7e14af7", "1.0000000000000001e+23"),
    ("444b1ae4d6e2ef4e", "999999999999999700000"),
    ("444b1ae4d6e2ef4f", "999999999999999900000"),
    ("444b1ae4d6e2ef50", "1e+21"),
    ("3eb0c6f7a0b5ed8c", "9.999999999999997e-7"),
    ("3eb0c6f7a0b5ed8d", "0.000001"),
    ("41b3de4355555553", "333333333.3333332"),
    ("41b3de4355555554", "333333333.33333325"),
    ("41b3de4355555555", "333333333.3333333"),
    ("41b3de4355555556", "333333333.3333334"),
    ("41b3de4355555557", "333333333.33333343"),
    ("becbf647612f3696", "-0.0000033333333333333333"),
    ("43143ff3c1cb0959", "1424953923781206.2"),
]


def test_rfc_8785_example() -> None:
    assert canonical_json(json.loads(RFC_INPUT)) == RFC_OUTPUT.encode("utf-8")


@pytest.mark.parametrize(("bits", "text"), NUMBERS)
def test_number_serialization(bits: str, text: str) -> None:
    (value,) = struct.unpack(">d", bytes.fromhex(bits))
    assert canonical_json(value) == text.encode()


def test_member_order_by_utf16_code_units() -> None:
    # RFC 8785 section 3.2.3: U+1F600 (surrogate pair d83d) sorts before U+FB33.
    names = ["€", "\r", "דּ", "1", "\U0001f600", "\u0080", "ö"]
    out = canonical_json(dict.fromkeys(names, 0)).decode()
    order = [json.loads(f'"{part.split(":")[0][1:-1]}"') for part in out[1:-1].split(",")]
    assert order == ["\r", "1", "\u0080", "ö", "€", "\U0001f600", "דּ"]


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (1, "1"),
        (-0.0, "0"),
        (1.0, "1"),
        (2**53, "9007199254740992"),
        (2**60, "1152921504606847000"),
        ("\x7f ", '"\x7f "'),
        ("\x00\x1f\b", '"\\u0000\\u001f\\b"'),
        ([], "[]"),
        ({}, "{}"),
        ({"b": [1, {"d": None, "c": True}], "a": "x"}, '{"a":"x","b":[1,{"c":true,"d":null}]}'),
    ],
)
def test_values(value: Any, text: str) -> None:
    assert canonical_json(value) == text.encode("utf-8")


@pytest.mark.parametrize(
    "value",
    [
        float("nan"),
        float("inf"),
        2**53 + 1,
        "\ud800",
        {1: "x"},
        {"a": {1, 2}},
        b"bytes",
    ],
)
def test_values_without_canonical_form(value: Any) -> None:
    with pytest.raises(ValueError, match=r"."):
        canonical_json(value)


def test_content_hash_leaves_out_its_own_field() -> None:
    entry = {"id": "x", "b": 1, "content_hash": "sha256:" + "0" * 64}
    expected = hashlib.sha256(b'{"b":1,"id":"x"}').hexdigest()
    assert content_hash(entry) == f"sha256:{expected}"
    assert content_hash({"b": 1, "id": "x"}) == content_hash(entry)


def test_content_hash_of_the_example_catalog() -> None:
    catalog = load_json(EXAMPLES / "platform-services.example.json")
    for entry in catalog["services"]:
        assert entry["content_hash"] == content_hash(entry), entry["id"]


def test_content_hash_needs_an_object() -> None:
    with pytest.raises(TypeError):
        content_hash(["not", "an", "entry"])  # type: ignore[arg-type]
