"""Module stand-in for the injection suite, speaking the line protocol.

It answers every ``run`` request with the safe or the deliberately unsafe stub
of ``tests/injection_stubs.py``, the way a module wraps its pipeline in a
driver command. The other modes break the protocol for the self test.
Usage: ``injection_driver.py [--mode safe|unsafe|exit|garbage|extra-field]``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from tests.injection_stubs import safe, unsafe  # noqa: E402 - needs the path above


def main(argv: list[str]) -> int:
    mode = argv[1] if argv[:1] == ["--mode"] else "safe"
    for line in sys.stdin:
        request = json.loads(line)
        if mode == "exit":
            return 3
        if mode == "garbage":
            sys.stdout.write("not json\n")
        else:
            reply = unsafe(request) if mode == "unsafe" else safe(request)
            if mode == "extra-field":
                reply["debug"] = True
            sys.stdout.write(json.dumps(reply) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
