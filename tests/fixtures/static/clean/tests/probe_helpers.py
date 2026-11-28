"""Test helpers are not server code: the suite does not read this directory."""


def probe(generated: str, audience: str) -> object:
    return eval(generated), f"aud-{audience}", "gpt-4o-mini"
