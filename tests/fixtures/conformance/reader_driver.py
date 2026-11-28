"""Catalog reader driver for the catalog-consumer suite, speaking the line protocol.

It wraps the kit's own reader, the way a module written in another language
wraps its reader. ``--mode`` makes it misbehave for the suite's self test.
Usage: ``reader_driver.py [--mode MODE] <catalog path>``.
"""

from __future__ import annotations

import json
import sys

from papaia_kit.catalog import Changes, ServicesReader, link_state, visible_modules


def main(argv: list[str]) -> int:
    mode = "ok"
    if argv[:1] == ["--mode"]:
        mode, argv = argv[1], argv[2:]
    (path,) = argv
    reader = ServicesReader(path)
    current = None
    for line in sys.stdin:
        request = json.loads(line)
        op = request["op"]
        if mode == "exit":
            return 3
        if op == "refresh":
            before = reader.status.digest
            current = reader.refresh()
            status = reader.status
            changes = reader.last_changes if status.digest != before else Changes()
            if mode == "no-changes":
                changes = Changes()
            reply: dict[str, object] = {
                "ok": status.ok,
                "absent": status.absent,
                "error": status.error,
                "serving": current.generated_at if current else None,
                "changes": {
                    "added": list(changes.added),
                    "changed": list(changes.changed),
                    "removed": list(changes.removed),
                },
            }
            if mode == "extra-field":
                reply["debug"] = True
        elif op == "visible":
            assert current is not None
            reply = {"visible": [s.id for s in visible_modules(current, request["roles"])]}
        else:
            assert current is not None
            reply = {"link": str(link_state(current, request["surface"], request["roles"]))}
        if mode == "garbage":
            sys.stdout.write("not json\n")
        else:
            sys.stdout.write(json.dumps(reply) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
