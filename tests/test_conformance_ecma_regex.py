"""Syntax check of ECMA-262 regular expressions (Unicode mode) for embedded schemas."""

from __future__ import annotations

import pytest

from papaia_kit.conformance import ecma_pattern_error

VALID = [
    "",
    "a|b|",
    "^[a-z]+$",
    "^\\d{3,5}$",
    "x{2}y{0,}z{1,3}?",
    "^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$(?![\\s\\S])",
    "(?<year>\\d{4})-\\k<year>",
    "(a)(b)\\2\\1",
    "\\p{L}+\\P{Lu}\\p{gc=Nd}\\p{General_Category=Letter}",
    "\\p{Script=Latin}\\p{scx=Grek}\\p{ASCII_Hex_Digit}\\p{Any}",
    "[\\u{1F600}-\\u{1F64F}]",
    "\\uD83D\\uDE00",
    "(?<=a)b(?<!c)d(?=e)(?!f)",
    "\\/\\.\\*\\+\\?\\(\\)\\[\\]\\{\\}\\|\\^\\$\\\\",
    "[\\]\\-\\b]",
    "[-a][a-][a-z-0][^\\d]",
    "\\cJ\\0\\x41\\t\\n\\v\\f\\r",
    "(?:a|b)+?",
    "[\\s\\S]",
    "\\bword\\B",
    "(?<\\u0041b>x)\\k<Ab>",
    "(?<$_>x)",
]

INVALID = [
    ("(", "missing ')'"),
    (")", "unmatched ')'"),
    ("a)", "unmatched ')'"),
    ("[", "missing ']'"),
    ("]", "lone ']'"),
    ("}", "lone '}'"),
    ("{", "lone '{'"),
    ("a{", "lone '{'"),
    ("a{,5}", "lone '{'"),
    ("a{2,1}", "numbers out of order"),
    ("*a", "nothing to repeat"),
    ("a**", "nothing to repeat"),
    ("{2}", "nothing to repeat"),
    ("^*", "nothing to repeat"),
    ("(?=a)*", "nothing to repeat"),
    ("\\b+", "nothing to repeat"),
    ("\\", "at end of pattern"),
    ("\\q", "invalid escape"),
    ("\\-", "invalid escape"),
    ("\\c1", "invalid \\c escape"),
    ("\\00", "invalid escape"),
    ("\\x4", "invalid \\x escape"),
    ("\\u12", "invalid \\u escape"),
    ("\\u{110000}", "invalid \\u escape"),
    ("\\u{}", "invalid \\u escape"),
    ("(a)\\2", "back reference \\2"),
    ("\\1", "back reference \\1"),
    ("\\k<x>", "unknown group name 'x'"),
    ("\\k", "invalid group name"),
    ("(?<n>a)(?<n>b)", "duplicate group name 'n'"),
    ("(?<1n>a)", "invalid group name"),
    ("(?<n", "invalid group name"),
    ("(?P<n>a)", "invalid group"),
    ("(?i:a)", "invalid group"),
    ("\\p{Foo}", "unknown Unicode property"),
    ("\\p{Script=}", "unknown Unicode property"),
    ("\\p{Block=Basic_Latin}", "unknown Unicode property"),
    ("\\pL", "invalid property escape"),
    ("\\p{L", "invalid property escape"),
    ("[z-a]", "range out of order"),
    ("[\\d-z]", "invalid character class range"),
    ("[a-\\w]", "invalid character class range"),
    ("[\\1]", "invalid escape"),
    ("[\\q]", "invalid escape"),
    ("(" * 2000, "nested too deep"),
]


@pytest.mark.parametrize("pattern", VALID)
def test_valid_patterns_compile(pattern: str) -> None:
    assert ecma_pattern_error(pattern) is None


@pytest.mark.parametrize(("pattern", "reason"), INVALID, ids=[p[:20] for p, _ in INVALID])
def test_invalid_patterns_are_rejected_with_a_reason(pattern: str, reason: str) -> None:
    error = ecma_pattern_error(pattern)
    assert error is not None
    assert reason in error


def test_error_names_the_position() -> None:
    assert ecma_pattern_error("ab(") == "missing ')' at position 3"


def test_non_string_is_a_type_error() -> None:
    with pytest.raises(TypeError):
        ecma_pattern_error(1)  # type: ignore[arg-type]
