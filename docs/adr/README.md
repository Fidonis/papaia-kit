# Decision records

Decisions about the contracts of papaia-kit (manifest sections, catalog,
audit, personal area, user interface) that need more than a schema change
are recorded here, one file per decision. Decisions of the core are recorded
in the core repository and cited as "core ADR NNNN".

## Conventions

- File name `NNNN-short-kebab-title.md`, numbered in the order the records
  are written.
- Each file starts with YAML front matter (`adr`, `title`, `status`, `date`,
  `deciders`, `tags`, `supersedes`, `superseded_by`), followed by the
  sections Context, Decision, Consequences, Alternatives considered and
  References.
- Status is `Proposed`, `Accepted`, `Deprecated` or `Superseded`. An accepted
  record is not changed; a new record supersedes it.
- The contract text in `contract/` stays normative. A record explains why the
  contract says what it says and names the files it changed.

## Index

| # | Title | Status | Date |
|---|---|---|---|
| [0001](0001-catalog-widgets-read-one-operation-as-the-person.md) | Let catalog entries declare widgets that read one operation as the person | Proposed | 2026-12-14 |
| [0002](0002-show-a-persons-own-operations-from-the-audit-trail.md) | Show a person's own module operations from the audit trail in the activity of the personal area | Proposed | 2026-12-14 |
