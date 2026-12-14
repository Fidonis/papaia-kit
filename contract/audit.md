# Audit events `papaia.audit/1` and the correlation id

Schema: [`../schemas/audit.v1.schema.json`](../schemas/audit.v1.schema.json).
Test vectors: [`../testing/vectors/audit.v1.json`](../testing/vectors/audit.v1.json) and
[`../testing/vectors/correlation-id.json`](../testing/vectors/correlation-id.json).
Python: `papaia_kit.audit.validate_event`, `papaia_kit.correlation`.

## Who writes what

Every module and every server writes one event per `write`, `send` and
`delete` operation, per rejection, per call under a service account, and per
event type listed in the schema (`$defs/event`). Caller and server both write:
one operation produces one event at the calling module (`role: caller`) and one
at the server (`role: server`), with the same `correlation_id` and `sub`.

A source hands each event to the kit's audit writer, which stores it in the
source's outbox and delivers it to `papaia-audit`. `papaia-audit` is the only
store that can be read.

## Writer and ingest

Python: `papaia_kit.audit.writer` (`AuditWriter`, `AsyncAuditWriter`,
`FileAuditWriter`), `papaia_kit.audit.outbox`, `papaia_kit.audit.transport`.

**Outbox.** A source keeps four tables in its own database (`outbox_ddl`
creates them for SQLite and PostgreSQL):

| Table | Columns |
|---|---|
| `audit_outbox_state` | one row: `id = 1`, `last_source_seq` |
| `audit_outbox` | `source_seq` (key), `created_at` (the event's `time`), `body` (compact JSON) |
| `audit_outbox_quarantine` | `source_seq` (key), `quarantined_at`, `reason`, `sha256`, `line`, `marker`: rows `papaia-audit` refused for good (below) |
| `audit_outbox_breaker` | `kind` (`quarantine` or `resume`), `source_seq` (key with `kind`), `made_at`, `correlation_id`: the circuit breaker's record (below) |

The statements of `outbox_ddl` are idempotent (`CREATE TABLE IF NOT EXISTS`).
A source that builds its schema by migrations adds the last two tables in a
migration before it sets `source` (PostgreSQL, as `outbox_ddl("postgres")`;
the role name is the source's):

```sql
CREATE TABLE IF NOT EXISTS audit_outbox_quarantine (
  source_seq bigint PRIMARY KEY CHECK (source_seq >= 1),
  quarantined_at text NOT NULL, reason text NOT NULL, sha256 text NOT NULL,
  line text NOT NULL, marker text NOT NULL);
CREATE TABLE IF NOT EXISTS audit_outbox_breaker (
  kind text NOT NULL CHECK (kind IN ('quarantine', 'resume')),
  source_seq bigint NOT NULL CHECK (source_seq >= 1),
  made_at text NOT NULL, correlation_id text,
  PRIMARY KEY (kind, source_seq));
GRANT SELECT, INSERT, DELETE ON audit_outbox_quarantine, audit_outbox_breaker
  TO source_role;
```

The database role the writer runs as needs:

| Table | Privileges |
|---|---|
| `audit_outbox_state` | `SELECT`, `UPDATE` |
| `audit_outbox` | `SELECT`, `INSERT`, `DELETE` |
| `audit_outbox_quarantine`, `audit_outbox_breaker` (with `source`) | `SELECT`, `INSERT`, `DELETE` |

Without one of the last two tables or privileges the delivery goes on and
only a row that would be quarantined waits, with `quarantine_unavailable`;
the log names the table once per writer (`audit quarantine unavailable:
audit_outbox_breaker is not granted (SELECT, INSERT and DELETE needed)` or
`... is missing`). An async connection without `rollback()` (an adapter over
a driver that has none) cannot undo a failed statement: the delivery goes on
without the quarantine (`quarantine_unavailable`, `the database connection has
no rollback()`), and a breaker reset is refused. `status()`, `quarantine_entries()` and `unbacked_resumes()`
report no quarantine while its table is missing or cannot be read, also for a
writer without `source`, so the depth metric and `doctor` keep working; a
breaker reset fails with that text.

`write(conn, event)` runs in the caller's open transaction, next to the effect
it records: it validates the event as a submission, increments
`last_source_seq` and inserts the row. The caller commits or rolls back both
together. The counter row stays locked until the transaction ends, so
`source_seq` is gapless (a rollback returns its number) and rows commit in
`source_seq` order. The price is throughput: all transactions that write audit
rows for one source run one after another, so a caller keeps such a
transaction short and calls `write` as late in it as possible. The event must not carry `source_seq` (the writer assigns
it) nor `source`, `seq`, `prev_hash` or `hash` (assigned by `papaia-audit`).

**Delivery.** One loop per source reads the oldest rows, at most 500, and sends
them in `source_seq` order. A row is deleted only after `papaia-audit`
acknowledged it with the `seq` it assigned. A failed call keeps every row and
is retried with exponential backoff (1 s doubling up to 60 s, with jitter); the
next call starts again at the lowest unacknowledged row. Delivery is
therefore at least once, and `source_seq` is the idempotency key:
`papaia-audit` stores each `(source, source_seq)` once and acknowledges a
repeat with the `seq` it already assigned. Nothing is lost on restart, because
the outbox is the source's own database. While `papaia-audit` is unreachable
the source keeps working and the outbox grows; `status()` reports depth and
the oldest `time` for `papaia_audit_outbox_depth{source}`.

**Request.** `POST https://papaia-audit:8443/v1/ingest` over TLS with the
source's client certificate from the platform PKI; plaintext is refused, the
server certificate must chain to the platform CA and match the host name.
`papaia-audit` takes `source` from the client certificate. Body:
`Content-Type: application/x-ndjson`, 1 to 500 lines, one compact submission
per line, ascending `source_seq`.

**Storing a batch.** `papaia-audit` handles the lines of a request in
ascending `source_seq` and stores a line only when its `source_seq` is the
next one for the source (the highest stored plus 1, or 1 for a new source). A
line with a `source_seq` already stored is a repeat: it is not stored again
and is acknowledged with the `seq` it already has. At the first line it does
not store, for whatever reason (invalid submission, unknown schema version, a
gap in `source_seq`, a storage error), it stops and leaves that line and every
later line unstored. A gap cannot arise from the writer, which deletes only
acknowledged leading rows and whose counter is gapless; it means that rows
were removed from the outbox, and `papaia-audit` never closes it on its own.
`seq` therefore rises with `source_seq`, and the hash chain of a source
follows `source_seq` order.

**Response.** `200` with

```json
{"acknowledged": [{"source_seq": 9021, "seq": 18233}]}
```

listing the leading lines of the request that are stored or were already
stored, in request order, each once, with strictly rising `seq`: a prefix of
the batch, possibly empty. When the first line is not stored, the response is
`422` with an error envelope whose `error_code` names the cause
(`audit.invalid_submission`, `audit.unsupported_format`,
`audit.source_seq_gap`); it carries no event content. Any other status, more
than 256 KiB, an unknown field, a non-integer or non-positive number, an entry
for a row that was not sent, and any list that is not a prefix of the batch in
order with rising `seq` counts as no acknowledgement: the writer deletes
nothing and retries. The rows after an acknowledged prefix stay in the outbox
and are sent again, starting the next batch.

**A row that is never accepted.** Rows stay in the outbox until acknowledged
and are never skipped, so a row `papaia-audit` will not store holds back every
later row of that source. What happens next depends on the refusal of the
first row of a batch (`refusal_action`):

| Answer | Meaning | Writer |
|---|---|---|
| `422` with `audit.invalid_submission` | this row can never be stored | quarantine (with `source`), otherwise hold |
| `422` with `audit.unsupported_format` | `papaia-audit` is older than the row | hold |
| `422` with `audit.source_seq_gap`, another or no code | not a fault of this row | hold |
| `401`, `403`, any `5xx`, other status, timeout, TLS, connection | no refusal of the row | hold |

*Hold* keeps every row and retries with backoff; the source keeps working.
*Quarantine* needs the writer's `source` name (the name `papaia-audit` takes
from its client certificate) and runs in three steps:

1. In one transaction the writer adds an entry to `audit_outbox_quarantine`:
   the refused line exactly as sent, its SHA-256, the reason code, the time
   and the marker row, and a record of it to `audit_outbox_breaker`. The entry
   is made only while the outbox row still holds exactly that line, and only
   once per `source_seq`.
2. It sends the marker alone under the same `source_seq`. From then on the
   delivery sends the marker in place of the row, also after a restart; the
   outbox row itself is not changed.
3. Once `papaia-audit` acknowledged the marker, the outbox row is deleted like
   any acknowledged row, and the delivery goes on with the next row. The chain
   stays gapless and records that a row was replaced, never its content.

The marker is an `operation` row of the source itself (`quarantine_marker`),
the same row the core's deliveries (model gateway, `papaia-ctl`) send:

| Field | Value |
|---|---|
| `writer` | `<source>/audit-delivery` |
| `role`, `identity_kind` | `server`, `service` |
| `sub`, `service_account`, `azp` | `<source>` |
| `aud`, `data_class` | `null` |
| `catalog_id`, `operation`, `effect` | `<source>.audit_outbox`, `audit_outbox.quarantine`, `write` |
| `object_ref` | `{"type": "audit_row", "id": "<source_seq>"}` |
| `result`, `error_code` | `error`, the refusal code (`audit.invalid_submission`) |
| `detail` | `statement_hash` (`sha256:` and the hex SHA-256 of the refused line), `bytes` (its length) |
| `correlation_id` | that of the refused row when it is a valid one, otherwise a new one |

Two fields read differently from an ordinary row. The marker's `time` is the
time of the quarantine, not of the refused row; the refused row, with its own
`time`, is kept in the entry, which `detail.statement_hash` names. That field
holds the SHA-256 of the refused outbox line, not of a database statement:
`detail` takes no other key for a hash (`additionalProperties: false`), and the
operation `audit_outbox.quarantine` says which reading applies.

The schema is unchanged; the vector `outbox_quarantine_marker` in
`testing/vectors/audit.v1.json` is such a marker, so every ingest that runs
the vectors also checks it.

The steps are safe against a crash at any point: before step 1 is committed
nothing changed and the row is refused and quarantined again; after it, the
marker is sent from the entry. A marker `papaia-audit` refuses right away with
`422 audit.invalid_submission` was refused for no fault of the row: the entry
is taken back (removed by its exact content, never by position) and the row
holds the outbox as before. A marker refused so later holds the delivery with
`marker_refused`; any other failure keeps the entry and its marker is sent
again.

Nothing is quarantined while the fault may lie elsewhere than in the row
(`QuarantinePolicy`); the refused row then holds the outbox and the rows
before it are delivered:

- `upgrade_underway`: while the platform is being updated, since
  `papaia-audit` and the source may run different versions for that time. By
  default the writer reads the core's write lock `write-lock.json`
  (`write_lock_active`, failing closed) in `QuarantinePolicy(state_dir=...)`,
  or else in the folder `PAPAIA_HALT_DIR` names: the module's read-only mount
  of the core's `state/` folder, the same as for the halt (`contract/halt.md`).
  Without either there is no such hold, and the writer logs a warning once
  (`no_update_signal`); a module that sets `source` mounts the folder. A
  callable `upgrade_underway` replaces the check (one that raises counts as an
  update);
- `quarantine_limit`, the breaker: from `max_per_hour` entries (default 3)
  made within the last hour and after the last reset (below). It counts its
  records in `audit_outbox_breaker`, which neither a restart nor an archive of
  the quarantine removes; an entry taken back, or dated more than 5 minutes
  ahead of now (a clock set back), does not count;
- `quarantine_full`, the cap: when the new entry (refused line and marker,
  UTF-8) would take the quarantine past `max_bytes` (default 64 MiB).

`max_per_hour=0` or `max_bytes=0` turns quarantining off.

The breaker opens again once the hour has passed, or at once with a reset
after the operator has looked at the entries: `resume_breaker(sub)` (or
`papaia-kit audit quarantine <file> --resume [--source=<source>]`, as the
core's `papaia-ctl audit quarantine --resume`). The CLI takes the source from
the `writer` of the quarantine's markers or, without one, of the waiting rows
after the first (which may be the refused one) that have no entry, and
refuses, writing nothing, when they name none or several or `--source`
differs: a row of another source would be refused and hold the outbox. It writes one audit row of the reset
to the outbox and, in the same transaction, a `resume` record naming that row
by `source_seq` and correlation id; without the row there is no reset. The
quarantines before the record no longer count, so the next refused rows are
quarantined at once and the breaker counts again from there. A record dated
more than 5 minutes ahead does not count. The row (`resume_row`):

| Field | Value |
|---|---|
| `writer` | `<source>/audit-quarantine` |
| `role`, `sub` | `caller`, the account that ran the reset (`host:<login>` for the CLI) |
| `identity_kind`, `service_account`, `azp`, `catalog_id`, `detail` | `null`: no identity of the realm |
| `operation`, `effect`, `event` | `audit_quarantine.resume`, `write`, `config_changed` |
| `object_ref` | `{"type": "audit_quarantine", "id": "<source>"}` |
| `result` | `allowed` |

`unbacked_resumes()` names a `resume` record that no such row backs (while the
row waits in the outbox it must be that row; once delivered its `source_seq`
must lie within the counter and below the first waiting row), since only a
reset with its row may open the breaker; `papaia-kit audit status` warns on it.

The stall or the quarantine shows as:

- the warning `audit delivery failed: rejected (<n> rows, kept, status 422
  audit.unsupported_format)` on every attempt when the first row of the batch
  is held, `upgrade_underway`, `quarantine_limit`, `quarantine_full` or
  `marker_refused` when a refused row waits instead of being quarantined, or `not_acknowledged` when the service
  answers `200` with an empty list; `audit row quarantined: source_seq <n>
  (audit.invalid_submission)` for each quarantine;
- outbox depth (`status().depth`, `papaia_audit_outbox_depth{source}`) that
  only grows, and an age of the oldest row (`status().oldest_time`,
  `status().age_seconds()`) that no longer shrinks; `doctor audit` reports
  `warn` from 10 000 rows or an oldest row older than 15 minutes and `fail`
  with mail from 100 000 rows (governance GV-01), so a stall reaches the
  operator even below those depths through the age;
- `status().quarantined` (entries in the quarantine) and
  `status().quarantine_waiting` (those whose marker is not acknowledged yet),
  for a warning while the quarantine holds an entry. For a SQLite outbox,
  `papaia-kit audit status <file>` prints depth, age and quarantine (`--json`
  for checks and alerting) and exits 1 when the oldest row waited longer
  than `--warn-minutes` (default 15), the quarantine holds an entry or a
  breaker reset has no audit row;
- on the `papaia-audit` side, the `error_code` of the refused line in its own
  log.

The operator brings the two sides to the same contract version: update
`papaia-audit` when the source writes a newer schema, or the source when it
writes something the current schema refuses. A row is never deleted from the
outbox by hand to clear a stall; that would create the gap described above.
Quarantined rows are looked at with `quarantine_entries()` (or `papaia-kit
audit quarantine <file>`: `source_seq`, code, SHA-256, time; never the row) and
filed with `archive_quarantine(store)` (or `--archive <dir>`, a new file of mode
0600 with one `papaia.audit-quarantine/1` entry per line): only entries whose
marker was acknowledged leave the table, after `store` kept them. The
breaker's records stay until they are older than its hour, so an archive (for
example by cron) does not reset the breaker. Keep the archive as long as the
audit rows of that period: its hash is the one in the marker.

The writer logs reason codes and row counts only, never an event or a
response.

**Outbox in a file of its own.** A source without a database of its own (an
MCP server whose effect happens in a remote service) uses `FileAuditWriter`:
the same tables in a SQLite file on a persistent volume, for example
`/var/lib/<source>/audit/outbox.sqlite3`. The effect cannot share a
transaction with the outbox, so `record(event)` writes each row in a
transaction of its own, right after the remote call returns (`allowed` or
`error`) and before the source answers. A crash between the remote call and
`record` loses that one row; this is the accepted residual risk. The file
survives a restart of the source like any other outbox, and delivery,
ordering and acknowledgement are unchanged. The writer creates the directory
with mode 0700 and the file with mode 0600, tightens both if they belong to
the source's user, and refuses a symbolic link, a non-regular file and a
directory or file of another user. The database runs in WAL mode with
`synchronous=FULL`.

## Two forms of one event

| Form | Schema | Carries |
|---|---|---|
| Submission | `audit.v1.schema.json#/$defs/submission` | the body as written by the source |
| Stored | `audit.v1.schema.json` | the body plus `source`, `seq`, `prev_hash`, `hash` |

`source`, `seq`, `prev_hash` and `hash` are assigned by `papaia-audit` only.
A submission that carries any of them is rejected: the source is taken from the
mTLS client certificate, never from the body. The chain per source is
`hash = SHA-256(prev_hash || JCS(body))` with the canonical JSON of RFC 8785;
the first event of a source has `prev_hash` of 32 zero bytes. All four fields
are required in the stored form: `papaia-audit` computes `hash` for every event
it stores, and an export carries it so that a recipient can check the chain for
gaps and changes without access to the store.

## Fields

| Field | Required | Meaning |
|---|---|---|
| `format` | always | `papaia.audit/1` |
| `time` | always | time at the source, UTC with milliseconds (`2026-11-20T09:14:03.120Z`) |
| `source_seq` | always | gapless counter of the writer, from 1; repeated deliveries are dropped by it |
| `correlation_id` | always | see below |
| `writer` | always | `<source>` or `<source>/<component>` |
| `result` | always | `allowed`, `denied` or `error` |
| `event` | always | event type, one of `$defs/event` |
| `role` | operation | `caller` or `server` |
| `sub` | operation | subject of the acting identity |
| `identity_kind` | operation | `person` or `service` |
| `service_account` | with `service` | id of the service account; must be null for a person |
| `azp` | operation | authorized party of the presented token |
| `aud` | no | the single audience of the presented token |
| `origin_azp` | no | origin of a token chain, set by the server from the upstream origins enforced by the identity provider |
| `origin_source` | with `origin_azp` | `policy` (enforced upstream origin) or `azp` (the caller is its own origin) |
| `origin_asserted_by` | no | value of the `X-Papaia-Origin-Azp` header; information only, never used for a decision |
| `context` | no | `app`, `run`, `step`, `analysis`, `delegation` identifiers |
| `catalog_id` | operation | catalog entry, for example `paperless.documents` |
| `operation` | operation | operation name, for example `add_note` |
| `effect` | operation | `read`, `write`, `send`, `delete` or `check` |
| `object_ref` | no | `{type, id}` of the object acted on |
| `data_class` | no | one of the eight data classes |
| `error_code` | no | module error code or error class |
| `client_ip` | no | client address at the edge, for sign-in events |
| `detail` | no | `objects` (database object names), `rows`, `bytes`, `count`, `duration_ms`, `spid`, `statement_hash`; for the erasure journal `seq`, `kind`, `delivered`, `renumbered`, `renumbered_from`, `trigger`, `by_kind`, `replayed_from`, `journal_end`, `journal_behind`; for a delegation lifetime change `idle_days_old`, `idle_days_new`, `max_days_old`, `max_days_new`; for a four-eyes setting change `four_eyes_old`, `four_eyes_new`; for a data class change `class_old`, `class_new`, `operation_name`; the self-approval flag `selbstfreigabe` (below) |
| `token_iat` | server operation | `iat` of the presented token, seconds since the epoch |
| `token_auth_time` | server operation | `auth_time` of the presented token (time of the sign-in); null when the token has none, for example a service account |
| `token_remaining_s` | server operation | seconds from the check of the token to its `exp`; 0 when the token is past `exp` within the 30 s tolerance |

"operation" means the field is required and not null when `event` is
`operation`. Optional fields may be omitted or null.

**Token times** (since schema 1.1.0). `token_iat`, `token_auth_time` and
`token_remaining_s` are optional integers from 0 to 2^63 - 1, or null. A
non-null value is allowed only in a row with `role: server` and
`event: operation`; any other row with one is rejected. A server fills them
from `Principal.audit_fields()` of the check chain (`contract/authz.md`), so
its row of PLT-11-A2 shows `iat`, `auth_time` and the remaining lifetime of
the token that arrived, never the token. Rows written before 1.1.0 stay
valid; a validator of 1.0.0 rejects a row that carries the new fields, so
`papaia-audit` is updated before or together with its sources.

**Erasure journal rows** (since schema 1.2.0). The kit's journal writer
(`papaia_kit.erasure.ErasureJournal`) writes one row per call that changes
the journal, with `object_ref` `{"type": "erasure_journal", "id": "<module>"}`,
`role: server` and no `sub`:

| Event | When | `detail` |
|---|---|---|
| `erasure_journaled` | each `record` | `kind`, `seq` of the entry (missing when the call failed), `delivered`, `renumbered` |
| `erasure_journal_flushed` | each `flush`; each `entries` that delivered an entry | `delivered`, `renumbered` |
| `erasure_renumbering_acknowledged` | each `acknowledge_renumbering` | `renumbered_from` that was cleared, or no `detail` |
| `retention_run` | each `retain` (retention run of the journal) | `count` (entries removed at the backup target), `seq` (highest `seq` removed, missing when none), `delivered`, `renumbered` |
| `erasure_replayed` | each replay (`erasure_replayed_event`, `LifecycleHandler`) | `count` (entries applied), `seq` (last applied), `trigger`, `by_kind`, `replayed_from`, `journal_end`, `journal_behind` |

`delivered` counts the entries the backup target received in the call (for
`record` including the new entry), `renumbered` those that reached the target
under a later `seq` than first handed out. A failed call writes its row with
result `error` and `error_code` (`PK-UPSTREAM-001` for an unusable place,
`PK-CONFLICT-001` for a damaged or conflicting journal, `PK-INTERNAL-001`
otherwise). The `sub`, the `subject_ref`, the `object_ref` and the `reason`
of a journal entry never appear in a row: the journal holds references to
deleted personal data, and the audit trail does not repeat them. `by_kind`
keys are the journal kinds of `erasure-journal-entry.v1` and nothing else.

**Delegation lifetime rows** (since schema 1.3.0). The core writes one
`delegation_lifetime_changed` row for every change of the installation's
delegation lifetime (`delegations.idle_days` and `delegations.max_days` of
`platform-services.v1`, sicherheit 1.10), with `sub` and `identity_kind:
person` of the administrator who made the change and `time` of the change.
`detail` carries the values in days before and after the change:

| Field | Meaning |
|---|---|
| `idle_days_old`, `idle_days_new` | days without use before and after the change |
| `max_days_old`, `max_days_new` | maximum age before and after the change |

Each value is an integer from 1 to 365. The four fields come together or not
at all, and only in a `delegation_lifetime_changed` row; any other event with
one of them is rejected. A row with result `allowed` must carry all four. A
row for a refused change (for example 400 days, or more than 7 / 30 days in
profile `kritis`) has result `denied`, `error_code` `PK-INPUT-001` and no
values, because the requested value may lie outside the range the row can
hold. The old values are those in effect before the change, including
the profile defaults when nothing was set. The schema bounds each value on
its own; that `idle_days` is not greater than `max_days` is checked by the
core before the change is accepted.

**Four-eyes rows** (since schema 1.4.0). The core writes one
`four_eyes_changed` row for every change of the installation's four-eyes
setting (`approvals.four_eyes` of `platform-services.v1`, E-18, sicherheit
1.3), with `sub` and `identity_kind: person` of the administrator and `time`
of the change. `detail` carries both values:

| Field | Meaning |
|---|---|
| `four_eyes_old` | `on` or `off`, the value in effect before the change (the default `off` when nothing was set) |
| `four_eyes_new` | `on` or `off`, the value after the change; in a refused row the value asked for |

The two fields come together or not at all, and only in a `four_eyes_changed`
row. A row with result `allowed` must carry both, and they differ: setting the
value it already has is no change and writes no row. An attempt to switch the
setting off in profile `kritis` is refused, the value stays `on`, and the core
writes the row with result `denied`, an `error_code` and `four_eyes_old: on`,
`four_eyes_new: off`. A refusal for a missing right may omit the values.

**Data class change rows** (since schema 1.5.0). When the operator lowers
the class of a catalog entry or of one of its operations (an operator
ceiling, `platform-services.md` 2.3), or takes a ceiling back, the core
writes a `config_changed` row for every request, confirmation and
revocation, and for every refused attempt. `detail` carries:

| Field | Meaning |
|---|---|
| `class_old` | the class in effect before the change (the declared one when no ceiling applied) |
| `class_new` | the class after the change; in a refused row or a waiting request the class asked for |
| `operation_name` | the operation the ceiling names (`operations[].name` of the catalog); absent for the whole entry |
| `statement_hash` | SHA-256 over the stored record of the ceiling, the justification included |

`class_old` and `class_new` come together or not at all, only in a
`config_changed` row, and in a row with result `allowed` they differ;
`operation_name` needs both. The values are classes of the scale, never
null. The justification itself stays with the operator's record:
`statement_hash` binds the row to it without putting free text into the
audit trail. `object_ref` names the entry, `data_class` the ceiling.

**Self-approval flag.** While `approvals.four_eyes` is `off`, a module that
lets the submitter approve their own object (an app version, a figure, a run
definition, a connection) adds `"selbstfreigabe": true` to `detail` of the
approval's row. The field only takes `true`, only in a row with result
`allowed`, and is absent for every approval by a second person. The kit names
it `papaia_kit.catalog.SELF_APPROVAL_FLAG`; `review_decision` returns it.

## Never in an event

Token values, request or response payloads, titles, search texts, form values,
SQL statements or literals, document content and vector values. The schema
enforces this as far as a schema can:

- unknown fields are rejected at every level, so there is no place for
  `token`, `payload`, `title`, `query`, `content` or similar fields;
- every string is an identifier with a fixed character set and length;
- strings shaped like a JSON Web Token, a bearer credential or a PEM block are
  rejected in every identifier field;
- opaque keys with a well-known prefix are rejected in every identifier field:
  `sk-` (LLM gateway and provider keys), `ghp_`, `gho_`, `ghu_`, `ghs_`, `ghr_`,
  `github_pat_`, `glpat-`, `xoxa-`, `xoxb-`, `xoxe-`, `xoxp-`, `xoxr-`, `xoxs-`
  and `AKIA`, each followed by the usual minimum of characters and preceded by
  the start of the value or a character that is not a letter or digit.

"Every identifier field" means every string of the event except `time`,
`client_ip` and the hash fields, whose patterns admit only digits, hex or
address characters. This includes the fields a server or `papaia-audit` sets
(`writer`, `catalog_id`, `operation`, `object_ref.type`, `source`) and
`correlation_id`, the one identifier that arrives unchanged from outside (HTTP
header, MCP `_meta`). A receiver therefore treats a key-shaped correlation id
as invalid and replaces it (see below), so the value never reaches an event.

What the schema cannot catch: an opaque random secret without a known prefix
(for example a client secret or a session id) looks like any other identifier.
Writers must never put such values into an event; the schema only stops the
recognisable shapes. The token search of PLT-19-A4 covers exactly the shapes
above (JSON Web Token, bearer credential, PEM block, prefixed keys); a wider
search such as a full secret scanner may find more and is welcome as an extra.

`validate_event` reports problems as `<json path>: <rule>` and never repeats a
value of the rejected event, because that value may be the token or content the
event was rejected for. An unknown field is named only when its name is a field
of the schema or a common content field name (`payload`, `content`, `token`,
`title`, `query` and similar); any other key may itself be a secret used as a
key and appears as `<redacted>`.

## Person route

`papaia-audit` answers a person the person's own operations, without values,
so that the personal area can show them in its activity
(`me-contract.md`, Activity). Python: `papaia_kit.audit.person`
(`person_operations`, `validate_person_page`). Schema:
`audit.v1.schema.json#/$defs/person_operations_page`. Vectors:
[`../testing/vectors/audit-person-operations.v1.json`](../testing/vectors/audit-person-operations.v1.json).

```http
GET /v1/me/operations?limit=100&page_token=<next_page_token of the previous page>
Authorization: Bearer <token of the person for audience papaia-audit>
```

**Who.** The route follows `GET /v1/me/reads`, which the audit service already
serves to the personal area: it is reached only by the caller `papaia-me`,
known by the source of its client certificate, which forwards the person's
own token for the audience `papaia-audit`. Any other caller gets `404`, as
for every route it does not reach. A token without `sub`, a service token
(service account, `client_credentials`) or a token of another audience is
refused with `401`. The person is the `sub` of the token and nothing else:
the route takes no `sub`, no source and no other selection, and refuses any
query parameter but `limit` and `page_token` with `400`. No role is needed;
the route never answers rows of another person, also not for
`papaia-auditor`, whose queries use `/v1/events` with a ticket.

**Which rows.** Stored rows with

- `event: operation`,
- `role: server`, so each operation appears once: the caller's row of the
  same call (same `correlation_id`) is left out, and a call that never reached
  its server is not an operation on the person's data,
- `identity_kind: person` and `sub` equal to the token's `sub`, so calls under
  a service account are left out; a step a flow runs with the person's
  delegation is the person's own,
- `effect` `write`, `send` or `delete`, with any `result` (`allowed`,
  `denied`, `error`).

**Reads.** The contract asks for a row of a read only on a rejection or a
call under a service account (see [Who writes what](#who-writes-what)); a
module may write more, but a person's successful reads are not recorded
completely. The route leaves out every row with effect `read` or `check`,
refused ones and those a module wrote on its own included, so the activity
shows what the person changed or sent and never becomes an incomplete record
of what they looked at. Recording reads is a separate decision; until then
the route answers none.

**Which fields.** Each entry of `operations` is a projection of one row (`$defs/person_operation`):

| Field | From the row |
|---|---|
| `time` | `time` |
| `catalog_id`, `operation`, `effect` | the same fields; the personal area takes titles from the catalog |
| `result` | `result` |
| `correlation_id` | `correlation_id`, the reference the person can quote |
| `object_type` | `object_ref.type`, when the row has one |
| `data_class` | `data_class`, when the row has one |

Nothing else leaves the trail through this route: not `object_ref.id` (the
id of an object may name another person, a customer or a document title),
`detail`, `error_code`, `context`, `azp`, `aud`, the origin fields,
`client_ip`, the token times, `source`, `seq` or the hashes. An entry carries
no `sub`: it is always the caller's own.

An answer with one entry:

```json
{"operations": [{"time": "2026-12-01T09:00:00.000Z", "catalog_id": "paperless.documents",
                 "operation": "add_note", "effect": "write", "result": "allowed",
                 "correlation_id": "c1-note", "object_type": "document",
                 "data_class": "confidential"}],
 "next_page_token": null}
```

**Order and paging.** Newest first by `time`, then by `source` and `seq`,
each descending. `limit` is 1 to 100 (default 100). The answer is
`{operations, next_page_token}`: `next_page_token` is an opaque page token
(at most 256 characters out of `A-Z`, `a-z`, `0-9`, `.`, `_`, `-`) that the
caller passes as `page_token` for the following, older page, or `null` on
the last page. The audit service may build it as on `/v1/events` (time,
source and `seq` of the last row of the page); a consumer never reads its
content. A malformed page token is refused with `400`; since the route
selects by the token's `sub` alone, a page token never leads to another
person's rows. Rows stored while a person pages may appear on a later first
page; paging never repeats or skips a row that was stored before the first
page was read. The route answers no totals.

**Its own trail.** A call of the route is a read of the person's own data and
writes no row; a refused call writes one, as every rejection. The route reads
only what the retention of the trail still holds.

## Correlation id

- Header `X-Papaia-Correlation-Id`: 1 to 64 characters out of `A-Z`, `a-z`,
  `0-9` and `-`, and not shaped like a prefixed key (the token rule above,
  `#/$defs/token_free`). A value such as `AKIA` followed by 16 capitals has only
  allowed characters and is still invalid.
- **Generation:** a receiver with no valid value creates a new UUIDv7
  (RFC 9562) with `new_correlation_id()`.
- **Validation:** a missing, invalid or oversized value, and a header repeated
  with different values, is replaced by a new id. It is never shortened or
  repaired, and the replaced value is not recorded anywhere
  (`accept_correlation_id`, `correlation_id_from_headers`).
- **Propagation:** every follow-up call carries the accepted id: the HTTP header
  (`correlation_headers`), `_meta.correlation_id` in MCP requests (`mcp_meta`,
  `correlation_id_from_mcp_meta`), and the state of a flow run. The helpers
  refuse to propagate a value that did not pass validation. A `_meta` that is
  not a JSON object (a list, a string, a number) counts as missing and gets a
  new id; it never raises.
- `traceparent` (W3C Trace Context) may travel alongside. It never replaces the
  correlation id, which is the value audit events and error envelopes carry.
- **One rule in the kit.** The error envelope uses the same rule:
  `papaia_kit.errors.normalize_correlation_id` is `accept_correlation_id`,
  `parse_envelope` rejects a body whose `correlation_id` fails it, and
  `error.v1.schema.json` carries the same `#/$defs/correlation_id` as
  `audit.v1.schema.json`. An id taken from an error envelope can therefore
  always be written into an audit event.

## Checks beyond the schema

Every implementation that validates `papaia.audit/1` (the kit's
`validate_event`, `papaia-audit` at ingest, validators in other languages)
applies these checks in addition to the schema. Test vectors marked
`"checked_by": "validator"` are valid JSON Schema but break one of them.

1. **Limits before patterns.** Reject, before any schema keyword runs:
   - any string or field name longer than 256 characters (the largest
     `maxLength` in the schema),
   - any event larger than 16 KiB (16384 bytes), measured as the UTF-8 bytes of
     its compact JSON serialisation: no whitespace between tokens (separators
     `,` and `:`), non-ASCII characters written as themselves, not as `\u`
     escapes,
   - objects or arrays nested deeper than 3 levels (event, `detail`,
     `detail.objects` or `detail.by_kind`),
   - more than 512 values in one event.

   JSON Schema validators evaluate `pattern` even when `maxLength` in the same
   schema already failed, so without these limits one oversized value costs CPU
   time in every pattern. `validate_event` reports `<path>: too long`,
   `$: event too large` or `<path>: nested too deeply` and stops there.
2. **Plain JSON only.** Every object key at every level is a string; values
   are objects, arrays, strings, integers, `true`, `false` or `null`. Bindings
   whose native maps admit other keys (for example `True` or `7` in Python)
   reject them as `$: not plain JSON` instead of converting them to strings.
3. **Integers are integers.** Counters and amounts (`source_seq`, `seq`,
   `detail.rows`, `bytes`, `count`, `duration_ms`, `spid` and the erasure
   journal counters and positions, including the values of `by_kind`, and the
   day values of a delegation lifetime change) are written as JSON
   integers without fraction or exponent. JSON Schema accepts `3.0` as an
   integer; the hash chain (`JCS(body)`) and the `bigint` columns of
   `papaia-audit` do not treat it as `3`. The schema has no non-integer number,
   so `validate_event` rejects every number that the JSON parser does not
   return as an integer.
4. **Real dates.** `time` must name a date that exists (no 30 February, no
   29 February outside a leap year). The schema carries `format: date-time`;
   validators that do not assert formats check the date themselves.

The token pattern itself uses only bounded quantifiers, so a consumer that
skips the limits still validates in linear time.

## Notes for schema consumers

JSON Schema patterns are ECMA-262 regular expressions. Anchored patterns end in
`$(?!\n)` so that engines whose `$` also matches before a final newline (Python)
reject a trailing newline as ECMA-262 does. `client_ip` uses `format` in
addition to a pattern; validators that assert formats reject more invalid
addresses than the pattern alone.
