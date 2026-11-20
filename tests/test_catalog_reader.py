"""Reader behaviour on invalid, new, changed and vanished files (shared vectors and units)."""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

import pytest

from papaia_kit.catalog import (
    MAX_AGE_SECONDS,
    MAX_BYTES,
    Catalog,
    Changes,
    GroupsReader,
    Reader,
    ServicesReader,
    diff,
    link_state,
    parse_services,
    visible_modules,
)
from tests.conftest import REPO_ROOT
from tests.schema_helpers import EXAMPLES, load_json

VECTORS: dict[str, Any] = load_json(REPO_ROOT / "contract" / "vectors" / "catalog_reader.json")
SERVICES: dict[str, Any] = load_json(EXAMPLES / "platform-services.example.json")
GROUPS: dict[str, Any] = load_json(EXAMPLES / "platform-groups.example.json")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _write(path: Path, file: dict[str, Any] | None) -> None:
    """Replace the file the way the core does: temporary file, then rename."""
    if file is None:
        path.unlink(missing_ok=True)
        return
    text = file["text"] if "text" in file else json.dumps(file["json"], ensure_ascii=False)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


def test_vectors_format() -> None:
    assert VECTORS["format"] == "papaia.vectors.catalog-reader/1"
    names = [step["name"] for step in VECTORS["steps"]]
    assert len(names) == len(set(names))
    for required in (
        "invalid file keeps last good copy (not JSON)",
        "new entry appears",
        "stopped entry yields locked link and leaves the switcher",
        "vanished entry is removed",
    ):
        assert required in names


def test_reader_vectors(tmp_path: Path) -> None:
    path = tmp_path / "services.json"
    reader = ServicesReader(path)
    for step in VECTORS["steps"]:
        name, expect = step["name"], step["expect"]
        before = reader.status.digest
        _write(path, step["file"])
        current = reader.refresh()
        status = reader.status
        assert status.ok is expect["valid"], name
        assert (status.error is None) is expect["valid"], name
        assert status.absent is expect.get("absent", False), name
        if expect["serving"] is None:
            assert current is None, name
            continue
        assert current is not None, name
        assert current.generated_at == expect["serving"], name
        changes = reader.last_changes if status.digest != before else Changes()
        assert changes == Changes(
            added=tuple(expect["changes"]["added"]),
            changed=tuple(expect["changes"]["changed"]),
            removed=tuple(expect["changes"]["removed"]),
        ), name
        if "visible" in expect:
            shown = [s.id for s in visible_modules(current, expect["visible"]["roles"])]
            assert shown == expect["visible"]["expect"], name
        for link in expect.get("links", []):
            assert link_state(current, link["surface"], link["roles"]) == link["expect"], name


def test_get_checks_the_file_at_most_every_30_seconds(tmp_path: Path) -> None:
    path = tmp_path / "services.json"
    clock = Clock()
    _write(path, {"json": SERVICES})
    reader = ServicesReader(path, clock=clock)
    first = reader.get()
    assert first is not None

    changed = json.loads(json.dumps(SERVICES))
    changed["generated_at"] = "2026-11-20T10:00:00Z"
    _write(path, {"json": changed})
    clock.now += MAX_AGE_SECONDS - 0.5
    assert reader.get() is first
    clock.now += 0.5
    second = reader.get()
    assert second is not None
    assert second.generated_at == "2026-11-20T10:00:00Z"
    assert reader.status.checked_at == clock.now


def test_unchanged_file_is_not_parsed_again(tmp_path: Path) -> None:
    path = tmp_path / "services.json"
    _write(path, {"json": SERVICES})
    calls: list[bytes] = []

    def counting(data: bytes) -> Catalog:
        calls.append(data)
        return parse_services(data)

    reader = Reader(path, counting)
    first = reader.refresh()
    assert reader.refresh() is first
    assert len(calls) == 1


def test_max_age_cannot_exceed_30_seconds(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="max_age"):
        ServicesReader(tmp_path / "x", max_age=31)
    with pytest.raises(ValueError, match="max_age"):
        ServicesReader(tmp_path / "x", max_age=0)


def test_on_change_receives_the_new_catalog_and_changes(tmp_path: Path) -> None:
    path = tmp_path / "services.json"
    seen: list[tuple[str, Changes]] = []
    reader = ServicesReader(path, on_change=lambda c, ch: seen.append((c.generated_at, ch)))
    _write(path, {"json": SERVICES})
    reader.refresh()
    reader.refresh()
    assert len(seen) == 1
    assert seen[0][1].added == tuple(sorted(e["id"] for e in SERVICES["services"]))


def test_errors_are_logged_once_without_content(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "services.json"
    _write(path, {"json": SERVICES})
    reader = ServicesReader(path)
    reader.refresh()
    broken = json.loads(json.dumps(SERVICES))
    broken["services"][0]["remark"] = "value-that-must-not-be-logged"
    _write(path, {"json": broken})
    with caplog.at_level(logging.INFO, logger="papaia_kit.catalog"):
        reader.refresh()
        reader.refresh()
        _write(path, {"json": SERVICES})
        reader.refresh()
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "last valid state kept" in warnings[0].getMessage()
    assert "services/0: fails additionalProperties" in warnings[0].getMessage()
    assert "value-that-must-not-be-logged" not in caplog.text
    assert "valid again" in caplog.text
    assert reader.status.ok


def test_oversized_file_keeps_last_good(tmp_path: Path) -> None:
    path = tmp_path / "services.json"
    _write(path, {"json": SERVICES})
    reader = ServicesReader(path)
    good = reader.refresh()
    path.write_bytes(b" " * (MAX_BYTES + 1))
    assert reader.refresh() is good
    assert reader.status.error == f"file: larger than {MAX_BYTES} bytes"


def test_unreadable_path_keeps_last_good(tmp_path: Path) -> None:
    path = tmp_path / "services.json"
    _write(path, {"json": SERVICES})
    reader = ServicesReader(path)
    good = reader.refresh()
    path.unlink()
    path.mkdir()
    assert reader.refresh() is good
    assert reader.status.error is not None
    assert reader.status.error.startswith("cannot read the file")


def test_missing_file_before_the_first_valid_read_is_stand_alone(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "services.json"
    reader = ServicesReader(path)
    before = reader.status
    assert not before.ok
    assert not before.absent
    with caplog.at_level(logging.DEBUG, logger="papaia_kit.catalog"):
        assert reader.get() is None
        assert reader.refresh() is None
    status = reader.status
    assert status.ok
    assert status.absent
    assert status.error is None
    assert status.digest is None
    assert status.path == path
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len([r for r in caplog.records if "not present" in r.getMessage()]) == 1

    _write(path, {"json": SERVICES})
    assert reader.refresh() is not None
    present = reader.status
    assert present.ok
    assert not present.absent

    path.unlink()
    with caplog.at_level(logging.DEBUG, logger="papaia_kit.catalog"):
        assert reader.refresh() is not None
    vanished = reader.status
    assert not vanished.ok
    assert not vanished.absent
    assert [r for r in caplog.records if r.levelno == logging.WARNING]


def test_invalid_file_before_any_valid_read_is_a_failure(tmp_path: Path) -> None:
    path = tmp_path / "services.json"
    _write(path, {"text": "{"})
    reader = ServicesReader(path)
    assert reader.refresh() is None
    assert not reader.status.ok
    assert not reader.status.absent
    assert reader.status.error is not None


def test_values_without_canonical_form_keep_last_good(tmp_path: Path) -> None:
    path = tmp_path / "services.json"
    _write(path, {"json": SERVICES})
    reader = ServicesReader(path)
    good = reader.refresh()
    assert good is not None
    marked = json.loads(json.dumps(SERVICES))
    marked["services"][1]["title"]["de"] = "@@MARK@@"
    text = json.dumps(marked, ensure_ascii=False)
    for bad in (
        text.replace("@@MARK@@", "Ch\\ud800at"),
        text.replace('"@@MARK@@"', "1e400"),
        '{"format": ' + "[" * 200_000 + "]" * 200_000 + "}",
    ):
        _write(path, {"text": bad})
        assert reader.refresh() is good
        assert reader.get() is good
        assert not reader.status.ok
        assert reader.status.error is not None


def test_any_parse_failure_keeps_last_good_without_its_text(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "services.json"
    _write(path, {"json": SERVICES})
    fail = [False]

    def parse(data: bytes) -> Catalog:
        if fail[0]:
            raise RuntimeError("text-that-must-not-be-logged")
        return parse_services(data)

    reader = Reader(path, parse)
    good = reader.refresh()
    assert good is not None
    fail[0] = True
    changed = json.loads(json.dumps(SERVICES))
    changed["generated_at"] = "2026-11-20T10:00:00Z"
    _write(path, {"json": changed})
    with caplog.at_level(logging.DEBUG, logger="papaia_kit.catalog"):
        assert reader.refresh() is good
        assert reader.refresh() is good
    assert reader.status.error == "file: rejected (internal check error)"
    assert not reader.status.ok
    assert "text-that-must-not-be-logged" not in caplog.text
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


def test_diff() -> None:
    catalog = parse_services(json.dumps(SERVICES).encode())
    assert diff(catalog, catalog) == Changes()
    assert not Changes()
    assert diff(None, catalog).added == tuple(sorted(catalog.entries))


def test_groups_reader_keeps_last_good(tmp_path: Path) -> None:
    path = tmp_path / "groups.json"
    _write(path, {"json": GROUPS})
    reader = GroupsReader(path)
    good = reader.refresh()
    assert good is not None
    assert len(good.offerable()) == 2
    _write(path, {"text": "{}"})
    assert reader.refresh() is good
    assert not reader.status.ok


def test_concurrent_get_is_consistent(tmp_path: Path) -> None:
    path = tmp_path / "services.json"
    _write(path, {"json": SERVICES})
    reader = ServicesReader(path, max_age=0.001)
    results: list[Catalog | None] = []

    def work() -> None:
        results.extend(reader.get() for _ in range(20))

    threads = [threading.Thread(target=work) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(results) == 80
    assert all(r is not None and r.generated_at == SERVICES["generated_at"] for r in results)
