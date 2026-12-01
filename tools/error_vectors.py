"""Write ``contract/vectors/errors.json``: shared vectors of the error envelope and pattern 8.

The inputs below are fixed; every expected result is computed by
``papaia_kit.errors``, the reference. ``tests/test_errors_vectors.py`` keeps the
file current and ``js/test/errors.test.ts`` holds the TypeScript binding to the
same results. A change of a catalogue text changes the expected results, so
``--check`` (part of ``make check``) names a stale file and exits 1.

    uv run --locked python tools/error_vectors.py           # write the vectors
    uv run --locked python tools/error_vectors.py --check   # exit 1 if they are not current
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from papaia_kit.errors import build_envelope, display_text, display_text_for, parse_envelope

ROOT = Path(__file__).resolve().parent.parent
TARGET = Path("contract/vectors/errors.json")
CID = "0193c0de-7a1b-7c3d-8e9f-0123456789ab"


def _envelope(code: str, **kwargs: Any) -> dict[str, Any]:
    return build_envelope(code, correlation_id=CID, **kwargs).to_dict()


def _changed(body: dict[str, Any], **changes: Any) -> dict[str, Any]:
    out = copy.deepcopy(body)
    for key, value in changes.items():
        if value is None:
            out.pop(key, None)
        else:
            out[key] = value
    return out


def _parse_cases() -> list[dict[str, Any]]:
    mail = _envelope("WORK-MAIL-002")
    rate = _envelope("PK-RATE-001", retry_after=30)
    return [
        {"name": "envelope built by the kit", "body": mail},
        {
            "name": "class does not match the known code",
            "body": _changed(
                mail,
                **{
                    "class": "conflict",
                    "type": "https://schemas.papaia.dev/errors/conflict",
                    "status": 409,
                },
            ),
        },
        {"name": "unknown field", "body": _changed(mail, detail="x")},
        {"name": "missing hint", "body": _changed(mail, hint=None)},
        {"name": "status not allowed for the class", "body": _changed(mail, status=409)},
        {"name": "retryable differs from the class", "body": _changed(mail, retryable=True)},
        {"name": "malformed code", "body": _changed(mail, code="WORK_MAIL")},
        {
            "name": "well-formed unknown code keeps any class",
            "body": _changed(_envelope("PK-CONFLICT-001"), code="WORK-FOO-001"),
        },
        {"name": "malformed correlation id", "body": _changed(mail, correlation_id="abc def")},
        {"name": "rate limited with retry_after", "body": rate},
        {"name": "rate limited without retry_after", "body": _changed(rate, retry_after=None)},
        {"name": "retry_after on a final class", "body": _changed(mail, retry_after=30)},
        {"name": "retry_after out of range", "body": _changed(rate, retry_after=0)},
        {"name": "title with a status number", "body": _changed(mail, title="Fehler 404")},
        {"name": "message with a control character", "body": _changed(mail, message="Text\u0007")},
        {"name": "malformed contract code", "body": _changed(mail, contract_code="a b")},
        {"name": "not an object", "body": [mail]},
    ]


def _display_cases() -> list[dict[str, Any]]:
    return [
        {"name": "own texts with a consequence", "code": "WORK-MAIL-002", "lang": "de"},
        {"name": "own texts in English", "code": "WORK-MAIL-002", "lang": "en"},
        {
            "name": "contact from the branding",
            "code": "WORK-CHAT-002",
            "lang": "de",
            "params": {"contact": "das IT-Team"},
        },
        {
            "name": "a bad contact falls back to the default",
            "code": "WORK-CHAT-002",
            "lang": "en",
            "params": {"contact": "{x}"},
        },
        {
            "name": "alias shows the kit text and its own code",
            "code": "WORK-MCP-101",
            "lang": "de",
            "with_code": True,
        },
        {"name": "review role of the module", "code": "FLOW-REVIEW-SELF", "lang": "de"},
        {"name": "well-formed unknown code", "code": "WORK-FOO-001", "lang": "de"},
        {"name": "malformed code", "code": "bad code", "lang": "en", "with_code": True},
        {
            "name": "unknown placeholder is dropped",
            "code": "PK-INPUT-001",
            "lang": "de",
            "params": {"secret": "x"},
        },
    ]


def _display_for_cases() -> list[dict[str, Any]]:
    unknown = _changed(_envelope("PK-CONFLICT-001"), code="WORK-FOO-001")
    return [
        {"name": "known code", "body": _envelope("WORK-MAIL-006"), "lang": "de"},
        {"name": "alias", "body": _envelope("WORK-MAIL-101"), "lang": "en"},
        {"name": "unknown code takes the texts of its class", "body": unknown, "lang": "de"},
    ]


def _text(result: Any) -> dict[str, Any]:
    return {
        "code": result.code,
        "what": result.what,
        "consequence": result.consequence,
        "todo": result.todo,
        "reference": result.reference,
    }


def vectors() -> dict[str, Any]:
    parse = []
    for case in _parse_cases():
        try:
            parse_envelope(case["body"])
            ok = True
        except ValueError:
            ok = False
        parse.append({**case, "ok": ok})
    display = []
    for case in _display_cases():
        result = display_text(
            case["code"],
            correlation_id=CID,
            lang=case["lang"],
            params=case.get("params"),
            with_code=case.get("with_code", False),
        )
        display.append({**case, "correlation_id": CID, "expect": _text(result)})
    display_for = []
    for case in _display_for_cases():
        result = display_text_for(parse_envelope(case["body"]), lang=case["lang"])
        display_for.append({**case, "expect": _text(result)})
    return {
        "format": "papaia.vectors.errors/1",
        "description": (
            "Shared vectors of the error envelope error.v1 (parse) and of the three-part "
            "message of pattern 8 (display, display_for). Expected results come from "
            "papaia_kit.errors."
        ),
        "parse": parse,
        "display": display,
        "display_for": display_for,
    }


def render() -> str:
    return json.dumps(vectors(), ensure_ascii=False, indent=2) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--root", type=Path, default=ROOT, help="repository root")
    parser.add_argument("--check", action="store_true", help="exit 1 if the file is not current")
    args = parser.parse_args(argv)
    target = args.root / TARGET
    wanted = render()
    if args.check:
        current = target.read_text(encoding="utf-8") if target.is_file() else ""
        if current != wanted:
            print(f"{TARGET.as_posix()} is not current: run make vectors", file=sys.stderr)
            return 1
        print(f"{TARGET.as_posix()} is current")
        return 0
    target.write_bytes(wanted.encode("utf-8"))
    print(f"wrote {TARGET.as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
