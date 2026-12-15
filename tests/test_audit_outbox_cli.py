"""``papaia-kit audit status|quarantine``: outbox age and quarantine for doctor and alerting."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from papaia_kit.audit import validate_event
from papaia_kit.audit.outbox import event_time
from papaia_kit.audit.outbox_cli import operator_account, outbox_sources
from papaia_kit.audit.writer import FileAuditWriter
from papaia_kit.cli import main
from tests.audit_ingest import FakeIngest
from tests.test_audit_quarantine import spoil
from tests.test_audit_writer import event

SOURCE = "mcp-paperless"


_LOGIN_VARIABLES = ("LOGNAME", "USER", "LNAME", "USERNAME")


@pytest.mark.parametrize(
    ("login", "account"),
    [("ops", "host:ops"), (None, "host:unknown"), ("not a login", "host:unknown")],
)
def test_the_cli_starts_on_a_host_without_posix_accounts(login: str | None, account: str) -> None:
    # `pwd` exists on POSIX hosts only: the kit's CLI starts without it (Windows), and
    # the reset's account is the login name there, or `host:unknown` without a usable one
    # (Python 3.12's getpass falls back to pwd again and raises ImportError).
    code = (
        "import sys\n"
        "sys.modules['pwd'] = None\n"
        "import papaia_kit.cli\n"
        "from papaia_kit.audit.outbox_cli import operator_account\n"
        "print(operator_account())\n"
    )
    env = {key: value for key, value in os.environ.items() if key not in _LOGIN_VARIABLES}
    if login is not None:
        env["LOGNAME"] = login
    done = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == account


@pytest.fixture
def outbox(tmp_path: Path) -> Path:
    return tmp_path / "audit" / "outbox.sqlite3"


def file_writer(path: Path, ingest: FakeIngest) -> FileAuditWriter:
    return FileAuditWriter(path, ingest, source=SOURCE)


def test_status_of_an_empty_outbox(outbox: Path, capsys: pytest.CaptureFixture[str]) -> None:
    file_writer(outbox, FakeIngest())
    assert main(["audit", "status", str(outbox)]) == 0
    out = capsys.readouterr()
    assert out.out == "audit outbox: 0 rows waiting; 0 in quarantine (0 waiting)\n"
    assert out.err == ""


def test_status_warns_on_an_old_row(outbox: Path, capsys: pytest.CaptureFixture[str]) -> None:
    file_writer(outbox, FakeIngest()).record(event(time="2026-01-01T00:00:00.000Z"))
    assert main(["audit", "status", str(outbox)]) == 1
    out = capsys.readouterr()
    assert out.out.startswith("audit outbox: 1 rows waiting, the oldest for ")
    assert "waited" in out.err
    assert main(["audit", "status", str(outbox), "--json"]) == 1
    status = json.loads(capsys.readouterr().out)
    assert status["depth"] == 1
    assert status["oldest_time"] == "2026-01-01T00:00:00.000Z"
    assert status["age_seconds"] > 0
    assert (status["quarantined"], status["quarantine_waiting"]) == (0, 0)


def test_status_of_a_fresh_row_is_fine(outbox: Path, capsys: pytest.CaptureFixture[str]) -> None:
    file_writer(outbox, FakeIngest()).record(event(time=event_time()))
    assert main(["audit", "status", str(outbox), "--warn-minutes", "5"]) == 0
    assert capsys.readouterr().err == ""


def test_status_and_archive_of_the_quarantine(
    outbox: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ingest = FakeIngest()
    writer = file_writer(outbox, ingest)
    writer.record(event())
    writer.record(event())
    spoiled = spoil(outbox, 1)
    assert writer.deliver_once().quarantined == 1
    assert writer.deliver_once().acknowledged == 1

    assert main(["audit", "status", str(outbox)]) == 1
    out = capsys.readouterr()
    assert "1 in quarantine (0 waiting)" in out.out
    assert "papaia-kit audit quarantine" in out.err

    assert main(["audit", "quarantine", str(outbox)]) == 0
    listing = capsys.readouterr().out
    digest = hashlib.sha256(spoiled.encode()).hexdigest()
    assert f"source_seq 1  audit.invalid_submission  sha256:{digest}" in listing
    assert "marker delivered" in listing
    assert spoiled not in listing  # never the row itself

    archive = tmp_path / "archive"
    assert main(["audit", "quarantine", str(outbox), "--archive", str(archive)]) == 0
    assert "1 entries archived" in capsys.readouterr().out
    (filed,) = archive.iterdir()
    assert stat.S_IMODE(filed.stat().st_mode) == 0o600
    assert stat.S_IMODE(archive.stat().st_mode) == 0o700
    (line,) = filed.read_text().splitlines()
    record = json.loads(line)
    assert record["format"] == "papaia.audit-quarantine/1"
    assert (record["source_seq"], record["reason"], record["sha256"]) == (
        1,
        "audit.invalid_submission",
        digest,
    )
    assert record["line"] == spoiled
    validate_event(record["marker"], stage="submission")
    assert record["marker"]["detail"]["statement_hash"] == f"sha256:{digest}"

    assert main(["audit", "status", str(outbox)]) == 0
    assert main(["audit", "quarantine", str(outbox), "--archive", str(archive)]) == 0
    assert "no entry" in capsys.readouterr().out
    assert len(list(archive.iterdir())) == 1


def test_archive_keeps_an_entry_whose_marker_waits(
    outbox: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ingest = FakeIngest()
    writer = file_writer(outbox, ingest)
    writer.record(event())
    spoil(outbox, 1)
    ingest.refuse_markers = (503, None)
    writer.deliver_once()
    assert main(["audit", "quarantine", str(outbox), "--archive", str(tmp_path / "a")]) == 0
    assert "no entry" in capsys.readouterr().out
    assert main(["audit", "status", str(outbox)]) == 1
    assert "1 in quarantine (1 waiting)" in capsys.readouterr().out


def test_missing_file_is_not_created(outbox: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["audit", "status", str(outbox)]) == 2
    assert main(["audit", "quarantine", str(outbox), "--archive", str(outbox.parent)]) == 2
    assert not outbox.exists()
    assert "error:" in capsys.readouterr().err


def test_a_file_that_is_no_outbox(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    other = tmp_path / "other.db"
    with closing(sqlite3.connect(other)) as conn:
        conn.execute("CREATE TABLE notes (id INTEGER)")
    assert main(["audit", "status", str(other)]) == 2
    assert "not a readable audit outbox" in capsys.readouterr().err
    assert main(["audit", "status", str(tmp_path)]) == 2


def test_outbox_from_before_the_quarantine(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    old = tmp_path / "old.db"
    with closing(sqlite3.connect(old)) as conn:
        conn.execute("CREATE TABLE audit_outbox_state (id INTEGER, last_source_seq INTEGER)")
        conn.execute("CREATE TABLE audit_outbox (source_seq INTEGER, created_at TEXT, body TEXT)")
        conn.commit()
    assert main(["audit", "status", str(old)]) == 0
    assert "0 in quarantine" in capsys.readouterr().out
    assert main(["audit", "quarantine", str(old)]) == 0
    assert capsys.readouterr().out == "quarantine: 0 entries\n"
    assert main(["audit", "quarantine", str(old), "--archive", str(tmp_path / "a")]) == 0
    assert not (tmp_path / "a").exists()


def outbox_rows(path: Path) -> list[int]:
    with closing(sqlite3.connect(path)) as conn:
        return [r[0] for r in conn.execute("SELECT source_seq FROM audit_outbox ORDER BY 1")]


def test_resume_writes_its_row_and_resets_the_breaker(
    outbox: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ingest = FakeIngest()
    writer = file_writer(outbox, ingest)
    for _ in range(5):
        writer.record(event(writer=f"{SOURCE}/worker"))
    for seq in (1, 2, 3, 4):
        spoil(outbox, seq)
    results = [writer.deliver_once() for _ in range(4)]
    assert results[-1].error == "quarantine_limit"
    # A typo would write a row papaia-audit refuses, which would hold the outbox.
    for typo in ("mcp-paperles", "Bad"):
        assert main(["audit", "quarantine", str(outbox), "--resume", "--source", typo]) == 2
        assert "is not the source of this outbox (mcp-paperless)" in capsys.readouterr().err
    assert outbox_rows(outbox) == [4, 5]
    assert main(["audit", "quarantine", str(outbox), "--resume", "--source", SOURCE]) == 0
    assert "the circuit breaker is reset (audit row source_seq 6)" in capsys.readouterr().out
    with closing(sqlite3.connect(outbox)) as conn:
        (body,) = conn.execute("SELECT body FROM audit_outbox WHERE source_seq = 6").fetchone()
    row = json.loads(body)
    assert row["operation"] == "audit_quarantine.resume"
    assert row["writer"] == f"{SOURCE}/audit-quarantine"
    assert row["sub"] == operator_account()
    assert row["sub"].startswith("host:")
    assert writer.deliver_once().quarantined == 1
    assert main(["audit", "quarantine", str(outbox), "--resume"]) == 0  # derived
    assert "mcp-paperless: the circuit breaker is reset" in capsys.readouterr().out
    assert main(["audit", "status", str(outbox)]) == 1  # entries in quarantine
    assert "breaker reset" not in capsys.readouterr().err


def test_resume_refuses_an_outbox_without_a_clear_source(
    outbox: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    writer = file_writer(outbox, FakeIngest())
    assert main(["audit", "quarantine", str(outbox), "--resume", "--source", SOURCE]) == 2
    assert "no quarantine marker or waiting row names its source" in capsys.readouterr().err
    for name in (SOURCE, SOURCE, "papaia-flow"):
        writer.record(event(writer=f"{name}/worker"))
    assert main(["audit", "quarantine", str(outbox), "--resume"]) == 2
    err = capsys.readouterr().err
    assert "its rows name several sources (mcp-paperless, papaia-flow); nothing written" in err
    assert outbox_rows(outbox) == [1, 2, 3]


def test_resume_ignores_the_writer_of_the_refused_row(
    outbox: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The first waiting row may be the one refused for a wrong writer; it never names
    the source, nor does a row whose marker is in the quarantine."""
    ingest = FakeIngest()
    writer = file_writer(outbox, ingest)
    writer.record(event(writer="mcp-paperles/worker"))  # the refused row
    writer.record(event(writer=f"{SOURCE}/worker"))
    assert outbox_sources(outbox) == {SOURCE}
    assert main(["audit", "quarantine", str(outbox), "--resume", "--source", SOURCE]) == 0
    capsys.readouterr()


def test_resume_prefers_the_markers(outbox: Path) -> None:
    ingest = FakeIngest()
    writer = file_writer(outbox, ingest)
    writer.record(event(writer="papaia-flow/worker"))
    writer.record(event(writer="papaia-flow/worker"))
    writer.record(event(writer="papaia-flow/worker"))
    spoil(outbox, 1)
    ingest.refuse_markers = (503, None)
    assert writer.deliver_once().error == "rejected"  # entry made, marker waits
    # The marker names the outbox's own source; the rows name another.
    assert outbox_sources(outbox) == {SOURCE}


def test_status_warns_on_a_reset_without_its_row(
    outbox: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    file_writer(outbox, FakeIngest())
    with closing(sqlite3.connect(outbox)) as conn:
        conn.execute(
            "INSERT INTO audit_outbox_breaker (kind, source_seq, made_at)"
            " VALUES ('resume', 7, '2026-12-10T09:00:00.000Z')"
        )
        conn.commit()
    assert main(["audit", "status", str(outbox)]) == 1
    assert "breaker reset (2026-12-10T09:00:00.000Z) has no audit row" in capsys.readouterr().err


def test_resume_and_archive_exclude_each_other(outbox: Path, tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        main(["audit", "quarantine", str(outbox), "--resume", "--archive", str(tmp_path)])


def test_warn_minutes_must_be_a_positive_number(outbox: Path) -> None:
    with pytest.raises(SystemExit) as raised:
        main(["audit", "status", str(outbox), "--warn-minutes", "0"])
    assert raised.value.code == 2


def test_damaged_entry_is_not_archived(
    outbox: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    writer = file_writer(outbox, FakeIngest())
    writer.record(event())
    spoil(outbox, 1)
    assert writer.deliver_once().quarantined == 1
    with closing(sqlite3.connect(outbox)) as conn:
        conn.execute("UPDATE audit_outbox_quarantine SET marker = 'not json'")
        conn.commit()
    assert main(["audit", "quarantine", str(outbox), "--archive", str(tmp_path / "a")]) == 2
    assert "damaged" in capsys.readouterr().err
    assert writer.status().quarantined == 1
