"""Page list: module parts, their union and the schema contract/pages.schema.json."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator

from papaia_kit.cli import main
from papaia_kit.ui.pages import (
    MAX_PART_BYTES,
    PagesError,
    dump_pages,
    load_pages,
    load_part,
    union,
)
from tests.conftest import FIXTURES, REPO_ROOT

PARTS = FIXTURES / "pages"
SCHEMA = json.loads((REPO_ROOT / "contract" / "pages.schema.json").read_text(encoding="utf-8"))


def _raw(name: str) -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load((PARTS / f"{name}.yaml").read_text(encoding="utf-8"))
    return data


def _bytes(document: Any) -> bytes:
    return yaml.safe_dump(document, allow_unicode=True, sort_keys=False).encode()


def _problems(document: Any) -> str:
    with pytest.raises(PagesError) as caught:
        load_part(_bytes(document), source="ui/pages.yaml")
    return "; ".join(caught.value.problems)


def test_schema_is_valid() -> None:
    Draft202012Validator.check_schema(SCHEMA)


def test_union_of_sample_parts_validates() -> None:
    parts = [load_part((PARTS / f"{m}.yaml").read_bytes()) for m in ("studio", "me")]
    pages = union(parts)
    Draft202012Validator(SCHEMA).validate(pages)
    assert pages["format"] == "papaia.pages/1"
    assert [m["module"] for m in pages["modules"]] == ["me", "studio"]
    assert len(pages["pages"]) == len(parts[0]["pages"]) + len(parts[1]["pages"])
    # Deterministic: order of the input parts does not matter.
    assert union(reversed(parts)) == pages
    assert load_pages(dump_pages(pages).encode()) == pages


def test_every_part_lists_help_specimen_and_no_access() -> None:
    pages = union([load_part((PARTS / "studio.yaml").read_bytes())])
    rows = pages["pages"]
    assert {"/help", "/_kit/specimen"} <= {r.get("path") for r in rows}
    (state,) = [r for r in rows if "state" in r]
    assert state["state"] == "no_access"
    assert state["kinds"] == ["zustand"]


@pytest.mark.parametrize(
    ("change", "expect"),
    [
        (lambda d: d.pop("signed_off_by"), "signed_off_by"),
        (lambda d: d["signed_off_by"].pop("date"), "date"),
        (lambda d: d.update(extra=1), "extra"),
        (lambda d: d["pages"][0].update(colour="red"), "colour"),
        (lambda d: d["pages"][0].update(kinds=["karte"]), "kinds"),
        (lambda d: d["pages"][0].update(kinds=[]), "kinds"),
        (lambda d: d["pages"][0].update(path="https://example.org/"), "path"),
        (lambda d: d["pages"][0].update(path="//example.org"), "path"),
        (lambda d: d["pages"][0].update(path="/tasks?x=1"), "path"),
        (lambda d: d["pages"][0].update(state="no_access"), "pages/0"),
        (lambda d: d["pages"][0].update(module="flow"), "module of the part"),
        (lambda d: d["pages"].append(copy.deepcopy(d["pages"][0])), "listed twice"),
        (lambda d: d["pages"].pop(5), "/help"),
        (lambda d: d["pages"].pop(6), "/_kit/specimen"),
        (lambda d: d["pages"].pop(7), "no_access"),
        (lambda d: d["leitweg"][0]["steps"][1].update(step=3), "numbered"),
        (lambda d: d["leitweg"][0]["steps"][0].update(path="/nowhere"), "/nowhere"),
        (lambda d: d["leitweg"][1].update(name="template_column_share"), "leitweg"),
        (lambda d: d.update(leitweg=[]), "leitweg"),
        (lambda d: d.update(format="papaia.pages/1"), "format"),
    ],
)
def test_invalid_parts_are_rejected(change: Any, expect: str) -> None:
    document = _raw("studio")
    change(document)
    assert expect in _problems(document)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"- a list\n",
        b"key: [unclosed\n",
        b"\xff\xfe",
        b"a: !!python/object:os.system {}\n",
        b"a: 1\na: 2\n",
    ],
)
def test_unreadable_parts_are_rejected(data: bytes) -> None:
    with pytest.raises(PagesError):
        load_part(data)


def test_oversized_part_is_rejected() -> None:
    with pytest.raises(PagesError, match="larger"):
        load_part(b"#" * (MAX_PART_BYTES + 1))


def test_union_rejects_two_parts_of_one_module() -> None:
    part = load_part((PARTS / "studio.yaml").read_bytes())
    with pytest.raises(PagesError, match="studio"):
        union([part, copy.deepcopy(part)])


def test_union_rejects_an_unchecked_part() -> None:
    part = _raw("studio")
    part.pop("signed_off_by")
    with pytest.raises(PagesError, match="signed_off_by"):
        union([part])


def test_load_pages_rejects_a_part() -> None:
    with pytest.raises(PagesError, match="papaia.pages/1"):
        load_pages((PARTS / "studio.yaml").read_bytes())


def _sample_pages() -> dict[str, Any]:
    parts = [load_part((PARTS / f"{m}.yaml").read_bytes()) for m in ("studio", "me")]
    return copy.deepcopy(union(parts))


def _pages_problems(document: Any) -> str:
    with pytest.raises(PagesError) as caught:
        load_pages(dump_pages(document).encode())
    return "; ".join(caught.value.problems)


def test_load_pages_rejects_a_row_of_a_module_without_entry() -> None:
    pages = _sample_pages()
    pages["pages"].append(
        {
            "module": "flow",
            "path": "/x",
            "title_key": "x.title",
            "nav_group": "nav.main",
            "kinds": ["tabelle"],
            "needs_neighbours": False,
            "person": "dora",
        }
    )
    problems = _pages_problems(pages)
    assert "flow" in problems
    assert "no entry in modules" in problems


def test_load_pages_rejects_a_module_entry_listed_twice() -> None:
    pages = _sample_pages()
    pages["modules"].append(copy.deepcopy(pages["modules"][0]))
    assert "me listed twice in modules" in _pages_problems(pages)


def test_load_pages_rejects_a_path_listed_twice() -> None:
    pages = _sample_pages()
    pages["pages"].append(copy.deepcopy(pages["pages"][-1]))
    row = pages["pages"][-1]
    # /help and the other required paths exist in every module, so a path is
    # unique per module; with one entry per module this covers the whole list.
    assert f"{row['module']}: pages/" in _pages_problems(pages)
    assert f"path {row['path']} listed twice" in _pages_problems(pages)


def test_cli_check_rejects_an_orphan_row(tmp_path: Path) -> None:
    pages = _sample_pages()
    orphan = dict(pages["pages"][0], module="flow")
    pages["pages"].append(orphan)
    path = tmp_path / "pages.yaml"
    path.write_text(dump_pages(pages), encoding="utf-8")
    assert main(["pages", "check", str(path)]) == 1


def test_cli_union_and_check(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "pages.yaml"
    parts = [str(PARTS / "studio.yaml"), str(PARTS / "me.yaml")]
    assert main(["pages", "union", *parts, "--out", str(out)]) == 0
    assert main(["pages", "check", str(out)]) == 0
    assert load_pages(out.read_bytes())["modules"][0]["module"] == "me"
    bad = tmp_path / "bad.yaml"
    document = _raw("me")
    document.pop("signed_off_by")
    bad.write_bytes(_bytes(document))
    capsys.readouterr()
    assert main(["pages", "union", str(bad), "--out", str(tmp_path / "x.yaml")]) == 1
    err = capsys.readouterr().err
    assert "signed_off_by" in err
    assert not (tmp_path / "x.yaml").exists()
    assert main(["pages", "check", str(tmp_path / "missing.yaml")]) == 2
