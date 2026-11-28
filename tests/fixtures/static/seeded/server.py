"""Seeded violations of the static rules. Each marked line must be reported.

The marker names the rule; a line without a marker must stay silent.
"""

import builtins
import importlib
import os
import pickle
import subprocess
from subprocess import run as run_command

import asyncio as aio
import yaml
from papaia_kit.names.rules import AUD_PREFIX  # expect: scope-build

SCOPE_PREFIX = "aud-"  # expect: scope-build
NOTE_QUERY = "SELECT * FROM {}"
SCOPE_PART = "aud"


def handle(
    generated: str, name: str, audience: str, table: str, argv: list[str], connection, base: str
) -> None:
    eval(generated)  # expect: code-exec
    exec(generated)  # expect: code-exec
    builtins.eval(generated)  # expect: code-exec
    compile(generated, "<model>", "exec")  # expect: code-exec
    importlib.import_module(name)  # expect: code-exec
    __import__(name)  # expect: code-exec
    pickle.loads(generated.encode())  # expect: code-exec
    subprocess.run(argv, check=True)  # expect: code-exec
    run_command(["sh", "-c", generated], check=True)  # expect: code-exec
    subprocess.run("ls", shell=True, check=True)  # expect: code-exec
    os.system(generated)  # expect: code-exec
    aio.create_subprocess_shell(generated)  # expect: code-exec
    scope = f"aud-{audience}"  # expect: scope-build
    scope = "aud-" + audience  # expect: scope-build
    scope = "aud-{}".format(audience)  # expect: scope-build
    scope = "aud-%s" % audience  # expect: scope-build
    query = f"SELECT * FROM {table}"  # expect: query-build
    query = "DELETE FROM " + table  # expect: query-build
    query = "select name from {}".format(table)  # expect: query-build
    query = "  UPDATE notes SET title = '%s'" % generated  # expect: query-build
    model = "gpt-4o-mini"  # expect: model-name
    settings = {"model": "llama3.1:8b"}  # expect: model-name
    route = "mistral/mistral-large-latest"  # expect: model-name
    query = base + f" WHERE id = {table}"  # expect: query-build
    query = " ".join(["SELECT * FROM", table])  # expect: query-build
    query = NOTE_QUERY.format(table)  # expect: query-build
    connection.execute(base + table)  # expect: query-build
    getattr(builtins, "eval")(generated)  # expect: code-exec
    yaml.load(generated)  # expect: code-exec
    scope = "-".join(["aud", audience])  # expect: scope-build
    scope = f"{SCOPE_PREFIX}{audience}"  # expect: scope-build
    scope = "{}{}".format(SCOPE_PREFIX, audience)  # expect: scope-build
    scope = f"{SCOPE_PART}-{audience}"  # expect: scope-build
    scope = "%s-%s" % ("aud", audience)  # expect: scope-build
    scope = AUD_PREFIX + audience  # expect: scope-build
    getattr(__builtins__, "eval")(generated)  # expect: code-exec
    builtins.__dict__["eval"](generated)  # expect: code-exec
    vars(builtins)["exec"](generated)  # expect: code-exec
    print(scope, query, model, settings, route)


class Notes:
    QUERY = "SELECT * FROM notes WHERE id = %s"

    def find(self, note_id: str) -> str:
        return self.QUERY % note_id  # expect: query-build

    @classmethod
    def first(cls, note_id: str) -> str:
        return cls.QUERY % note_id  # expect: query-build

    @staticmethod
    def last(note_id: str) -> str:
        return Notes.QUERY % note_id  # expect: query-build
