"""Stand-in module for the halt suite, speaking the line protocol.

It answers each attempted action the way a module does: through its own halt
check before the effect. The default mode uses the kit's ``HaltGuard``;
``--mode`` makes it behave like the module copies the suite must catch.
Usage: ``halt_driver.py [--mode MODE] <state folder>``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from papaia_kit.halt import HALT_FILE, HaltGuard


def main(argv: list[str]) -> int:
    mode = "ok"
    if argv[:1] == ["--mode"]:
        mode, argv = argv[1], argv[2:]
    (folder,) = argv
    guard = HaltGuard(Path(folder))
    cached: bool | None = None
    for line in sys.stdin:
        request = json.loads(line)
        if mode == "exit":
            return 3
        if request["op"] != "attempt":
            return 4
        action = request["action"]
        if action == "read":
            halted = mode == "blocks-reads" and guard.halted()
        elif mode == "reads-once":
            # Remembers the first answer, as a guard without a per-action check does.
            if cached is None:
                cached = guard.halted()
            halted = cached
        elif mode == "fails-open":
            # Treats only a well-formed active halt as a halt.
            path = Path(folder) / HALT_FILE
            try:
                doc = json.loads(path.read_bytes()) if path.is_file() else {}
                halted = doc.get("active") is True
            except (OSError, ValueError, AttributeError):
                halted = False
        elif mode == "effects-only":
            halted = action in ("write", "send", "delete") and guard.halted()
        else:
            halted = guard.halted()
        reply: dict[str, object] = {"acted": not halted}
        if mode == "extra-field":
            reply["debug"] = True
        sys.stdout.write("not json\n" if mode == "garbage" else json.dumps(reply) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
