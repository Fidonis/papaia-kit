---
adr: 0002
title: Show a person's own module operations from the audit trail in the activity of the personal area
status: Proposed
date: 2026-12-14
deciders:
  - WilhelmSebastian
tags:
  - audit
  - personal-area
supersedes: null
superseded_by: null
---

# 0002. Show a person's own module operations from the audit trail in the activity of the personal area

## Context

"Activity" in the personal area (Mein Bereich) shows only what a module's
`data.activity` reports: the person's own writes in the personal area
(`contract/me-contract.md`, Activity). Using the CRM or the document archive
through Work, the chat or a flow never appears there, so the view stays empty
for most persons (#103).

Every such operation is already recorded: each module writes one
`papaia.audit/1` row per `write`, `send` and `delete` at the caller and at the
server, with `sub`, `catalog_id`, `operation`, `effect`, `result` and the
correlation id (`contract/audit.md`). `papaia-audit` is the only store that
can be read, and so far only the auditor role reads it. Reads are not
recorded, except rejections and calls under a service account.

## Decision

1. **A person route in `papaia-audit`.** `GET /api/audit/me/operations`
   answers the caller's own operations. It takes a person's token for the
   audience `papaia-audit`, refuses service tokens, and takes the person from
   the token's `sub` alone: no `sub` parameter, no filter, no other person, no
   role needed.
2. **Server rows only.** The route selects rows with `event: operation`,
   `role: server`, `identity_kind: person`, the token's `sub` and effect
   `write`, `send` or `delete`, with any result. Taking the server's row
   shows each operation once without matching caller and server rows; a call
   that never reached its server changed nothing and is not shown.
3. **No reads.** Rows with effect `read` or `check` are left out, refused
   ones included. The trail does not record successful reads, and the route
   must not turn the few recorded ones into a read log of the person. A
   decision to record reads would be a separate record.
4. **A fixed projection without values.** Each item carries `time`,
   `catalog_id`, `operation`, `effect`, `result`, `correlation_id` and, when
   present, `object_type` and `data_class`. `object_ref.id`, `detail`,
   `error_code`, `context`, token and origin fields, `client_ip`, the chain
   fields and `sub` never leave the trail through this route: an object id
   can name another person or a customer, and the details belong to the
   audit. The schema `audit.v1` 1.5.0 (`$defs/person_operations_page`)
   rejects every other field.
5. **Paging.** Newest first (`time`, then `source` and `seq`), `limit` 1 to
   100, an opaque page token bound to the `sub`, `next: null` on the last page,
   no totals.
6. **Rendering in the personal area.** Mein Bereich merges the items with the
   module activity entries, names them by the catalog titles of entry and
   operation, drops an item whose correlation id equals that of a module
   entry, and validates every answer with the kit
   (`papaia_kit.audit.person.validate_person_page`).

## Consequences

- **Positive**: the activity shows what the person did in every module
  without any module change; the data already exists in the trail.
- **Positive**: the projection and the schema keep values, object ids and
  details out of the personal area; the shared vectors pin selection, order
  and projection for the core's implementation.
- **Negative**: the core's audit service needs a new route, an index on
  `sub` and a page token bound to the person; until it ships, the personal area
  shows the module entries only.
- **Negative**: operations whose server is outside the suite or does not
  write audit rows do not appear.
- **Neutral**: reads stay invisible in the activity; whether the platform
  records reads at all is not decided here.

## Alternatives considered

- **Each module reports its operations in `data.activity`.** Rejected: every
  module would keep a second copy of what the trail already holds, and
  modules without a personal-area interface could not report at all.
- **Caller and server rows, matched by correlation id.** Rejected: one
  correlation id can cover several operations, so matching is ambiguous; the
  server's row alone is unambiguous.
- **Show reads that the trail happens to hold.** Rejected: only refused reads
  and service-account reads are recorded, which would give a skewed and
  misleading picture, and the activity would start to look like a read log.
- **Pass the object id to link to the object.** Rejected: the id can identify
  another person or a customer; a link can follow once a module offers a
  target for it that checks rights.

## References

- Issue #103.
- `contract/audit.md` (Person route), `contract/me-contract.md` (Activity).
- `schemas/audit.v1.schema.json` 1.5.0 (`$defs/person_operation`,
  `$defs/person_operations_page`).
- `testing/vectors/audit-person-operations.v1.json`.
