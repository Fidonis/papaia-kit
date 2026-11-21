# Changelog

All notable changes of `papaia-kit` (Python package and TypeScript package,
which always carry the same version). Versions follow Semantic Versioning;
tags are `vX.Y.Z`. Schema versions have their own history in
[`schemas/CHANGELOG.md`](schemas/CHANGELOG.md). Newest entry first.

## [Unreleased]

### Added

- Tasks: schema `task-item.v1` (`papaia.task-item/1`) with the bodies of
  `GET /api/v1/me/tasks` and `/summary`, and `papaia_kit.tasks.collect()`,
  which reads Flow, Data and Studio with the person's exchanged token, merges,
  sorts and counts, and returns a hint line per unavailable source
  (`contract/tasks.md`).

## [0.1.2] - 2026-11-21

Release for the personal-area contract version 2: consumers that read
`me-contract.v2` (and the newer `exposes.v1` 1.1.0 and `audit.v1` 1.2.0)
re-vendor the wheel from the release registry and update `kit.lock` and
`uv.lock` (see "Releases and pinning" in the README).

### Added

- Manifest: optional `header_identity` marker per `exposes` entry (schema
  `exposes.v1` 1.1.0) for services that take a person's identity from a
  request header; the core refuses direct ports for them. The manifest suite
  reports the marked entries per manifest (JUnit property
  `header_identity.<file>` and one output line), and
  `papaia_kit.conformance.header_identity_entries()` reads the marker
  strictly.
- Personal-area contract version 2: schema `me-contract.v2`
  (`schemas/me-contract.v2.schema.json`), normative text
  `contract/me-contract.md` and shared vectors
  `testing/vectors/me-contract.v2.json` (declarations, runtime entries that
  widen the declaration, exchanges for `412`/`428`, idempotent repeat,
  deletion receipts, fresh sign-in and expired undo).
- Erasure: every journal write is audited as a `papaia.audit/1` row without
  content (schema `audit.v1` 1.2.0): `erasure_journaled` per `record`,
  `erasure_journal_flushed` per `flush` (and per `entries` that delivered an
  entry) with the delivered and renumbered counts, and
  `erasure_renumbering_acknowledged` per `acknowledge_renumbering`. Failed
  calls write the row with result `error` and an error code. Rows carry module,
  kind, `seq` and counts, never the `sub`, the `subject_ref`, the `object_ref`
  or the `reason` of an entry.
- Erasure: `erasure_replayed_event(result, ...)` builds the `erasure_replayed`
  row from a `ReplayResult` (trigger, counts per kind, `replayed_from`,
  `journal_end`, `journal_behind`); `LifecycleHandler` writes it.
- Conformance: suite `injection` with the shared corpus of injected
  instructions (`testing/injection/`, 45 cases over documents, mails, search
  hits, room lines, flow titles, event titles, correspondent names and tool
  descriptions, including PLT-60-A1 to A4) and its harness: driver line
  protocol or `FunctionDriver`, test model replies per case, corpus digest
  with `--pin`, module cases with `--cases` (schema
  `injection-corpus.v1`).
- Glossary: `glossary/glossary.yaml` with all 68 entries of the binding table,
  replacement patterns per language, restricted words, the fixed part (form of
  address, module names, role display, mandatory places) and
  `glossary.schema.json`; patterns use `(?<!\w)...(?!\w)` with Python `re`,
  `\b` and `\p{...}` are rejected, and a broken pattern stops the load with
  its line.
- Word check `papaia-kit words` (also `pk-words`): five sources (catalog
  export, templates, help, mails, message files) with the stages W1 to W5,
  replacements in every finding, a JSON report; runtime hooks for rendered
  text nodes (L2) and the check locale `x-pk` (L1).

### Changed

- Erasure: `ErasureJournal` requires `audit` (a sink, usually bound to the
  audit writer) and `writer`; `record`, `flush`, `entries` and
  `acknowledge_renumbering` take an optional `correlation_id`. Code that
  constructs a journal without them no longer starts.
- `repo words` allows the English product name of the map of knowledge
  sources from the glossary (exact case, whole name).
- English consequence sentence `block_locked` uses the glossary term
  ("building block").

## [0.1.1] - 2026-11-21

First release built from a tag. Wheels that were built and vendored under
0.1.0 came from different commits and therefore carry different sha256
digests for the same version; 0.1.1 replaces all of them. Re-vendor the wheel
(or the source tarball) from the release registry and update `kit.lock` and
`uv.lock` (see "Releases and pinning" in the README).

### Added

- Audit: optional token time fields `token_iat`, `token_auth_time` and
  `token_remaining_s` in `papaia.audit/1` (schema `audit.v1` 1.1.0) for the
  server row of an operation; the check chain records `auth_time` and fills
  them through `Principal.audit_fields()`. `FileAuditWriter` keeps the outbox
  of a source without its own database in a private SQLite file.
- Conformance: the server suite writes the provider recording
  (`--record FILE --image-digest sha256:<hex>`); recordings never carry token
  values or session ids.
- Word check: frozen per-repository baseline (`repo words --baseline`,
  `--write-baseline`) for existing product vocabulary; every new hit still
  fails.
- Release build: `make release` and `make release-verify` build the wheel and
  the source tarball reproducibly from a tag into a local registry directory,
  with `SHA256SUMS` and a `kit.lock` for consumers; the build backend is
  pinned with hashes in `release/build-constraints.txt`.

### Changed

- `cryptography` is no longer capped below 47 (now `>=46.0.7`); the lock of
  this repository and the test issuer image use 50.0.2. Consumers can drop
  their `cryptography` override.

### Fixed

- License policy: fonts (OFL-1.1) and attribution licenses (CC-BY-4.0) are
  allowed in the build and test scope; runtime and service scope are
  unchanged.

## [0.1.0] - 2026-11-20

Snapshot of the first contract package, never tagged: schemas (`exposes.v1`,
`platform-services.v1`, `platform-groups.v1`, `audit.v1`, `error.v1`,
`inventory.v1`, data classes), catalog reader, token exchange client, check
chain, audit and erasure journal writers, error envelope, naming register,
conformance suites (manifest, catalog consumer, realm, server, static) and
the license policy.
