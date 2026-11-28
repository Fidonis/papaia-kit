"""Server code that follows the static rules: the suite reports nothing here.

A docstring may name a model such as gpt-4o when it explains a setting.
"""

import ast
import subprocess

import yaml

from papaia_kit.names import exchange_scope

MODEL_ALIAS_SETTING = "PAPAIA_MODEL_ALIAS"
NOTE_COUNT = "SELECT count(*) FROM notes WHERE owner = %s"


class Evaluator:
    def eval(self, text: str) -> int:
        return len(text)


def scope_for(audience: str) -> str:
    return exchange_scope(audience)


def git_version() -> str:
    return subprocess.run(
        ["git", "--version"], check=True, capture_output=True, text=True
    ).stdout


def count_notes(connection, owner: str) -> int:
    rows = connection.execute(NOTE_COUNT, (owner,))
    return int(rows.fetchone()[0])


def literal(text: str) -> object:
    return ast.literal_eval(text)


def describe(audience: str, evaluator: Evaluator) -> str:
    return f"audience {audience}: {evaluator.eval(audience)} ({MODEL_ALIAS_SETTING})"


def load_settings(text: str) -> object:
    return yaml.load(text, Loader=yaml.SafeLoader)


def greeting(name: str) -> str:
    return " ".join(["Hello", name]) + f" - sorted {len(name)} notes from the list"


def first_notes(connection) -> object:
    return connection.execute(NOTE_COUNT + " LIMIT 10", ("owner",))


class StrictLoader(yaml.SafeLoader):
    """A safe loader of this module."""


def load_strict(text: str) -> object:
    return yaml.load(text, Loader=StrictLoader)
