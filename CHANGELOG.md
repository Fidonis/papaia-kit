# Changelog

All notable changes of `papaia-kit` (Python package and TypeScript package,
which always carry the same version). Versions follow Semantic Versioning;
tags are `vX.Y.Z`. Schema versions have their own history in
[`schemas/CHANGELOG.md`](schemas/CHANGELOG.md). Newest entry first.

## [Unreleased]

## [0.7.0] - 2026-12-31

A minor release that changes no markup and no variable of the shell (the row
0.7.0 of `contract/versions.yaml`), with what papaia 1.17.0 and papaia-data
0.2.0 need and a service account of Flow. Modules of one suite may combine
0.6.0 and 0.7.0, so no module has to move for its pages. For consumers:

- Approvals in modules bind to the new approval hash (see "Changed").
- A reader of an older kit refuses a catalog with `models[].target`.
- A kit up to 0.6.0 refuses an exception list with an `isolated-execution`
  entry.
- A reader of an older kit does not know the service account `svc-flow-mail`
  and refuses it.

### Added

- Static suite: the input value `isolated-execution` for a service whose
  purpose is to run code that a person or a model writes, with the new field
  `isolated_service` that names it. It is valid for the rule `code-exec` only
  and refused for the other rules, and only for the subjects that run code or
  start a process: deserialization and an import named at runtime are never
  excepted this way. Such an entry passes only with the security officer's
  approval (not pending), in every run. Every other list behaves as before; a
  kit up to 0.6.0 refuses a list that holds such an entry. See
  `contract/conformance.md`, "Isolated code execution".
- Naming register: the module `papaia-messenger` (role prefix `messenger`):
  the audience and client `papaia-messenger-me` with its exchange scope
  `aud-papaia-messenger-me`, the clients `papaia-messenger-gate` (token
  exchange) and `papaia-messenger-ui`, the roles `messenger-member` and
  `messenger-admin` and the service account `svc-messenger-connect`. The
  prefix `messenger` is reserved with it: an add-on named `messenger` or
  `messenger-...` other than `papaia-messenger` fails the `names` check of the
  manifest suite. See `contract/names.md`.
- Naming register: the service account `svc-flow-mail` (owner `papaia-flow`),
  with which a workflow works on a team mailbox through an add-on. A reader of
  an older kit does not know it and refuses it. See `contract/names.md`.
- `exposes.v1` 1.6.0: the delegation purpose `messenger.start`, held only by
  `papaia-messenger` (client `papaia-messenger-gate`); the manifest suite
  refuses it for every other module (Fidonis/papaia#1085).
- `platform-services.v1`: the optional `models[].target`, a digest of what
  answers behind a model alias, compared for equality only. A reader of an
  older kit refuses a catalog with the field, so the core writes it once
  every module reads with this release (Fidonis/papaia#1096).
- `papaia_kit.catalog.approval_hash(entry)` and `Entry.approval_hash`:
  `sha256:` + SHA-256 over the canonical form of a catalog entry without
  `content_hash`, `state` and `azp`, the value an approval binds to (#71). The
  shared vectors `contract/vectors/catalog_reader.json` carry entries with
  their hash and the state of stored approvals.

### Changed

- Approvals bind to the approval hash, so a start or stop of an add-on and a
  change of its approved callers no longer rest them (#71). A consumer stores
  `Entry.approval_hash` with a new approval. **Transition:** an approval stored
  with a `content_hash` stays `active` while that is the entry's current
  `content_hash`; its next change, a start or stop included, rests it once
  more, and the approval given then stores the new value. Stored values need
  no migration.
- The catalog reader reports an entry as `changed` when its approval hash
  differs: a change of only `state` or `azp` is none any more. A module that
  acted on `changed` when an add-on stopped reads `state` itself. A reader of
  its own that runs the `catalog-consumer` suite follows the same rule.

## [0.6.0] - 2026-12-27

A minor release that is visual: a sidebar that scrolls shows at its edge that
more entries lie beyond it, so existing markup renders differently in a low
window (the row 0.6.0 of `contract/versions.yaml`, `visual: true`). Modules of
one suite that render kit UI move to 0.6.0 together. The naming register gains
the identities of the workflow reader of the knowledge base, of the web search,
of the memory of the platform and of the personal area of the add-on
`espocrm`; a reader of kit 0.5.0 or older does not know them and refuses them.
The server suite gains a breaking check of the revocation list (see
"Changed").

### Added

- Naming register: the service account `svc-flow-knowledge` (owner
  `papaia-flow`), with which a workflow reads documents of the knowledge base
  without a person. A reader of an older kit does not know it and refuses it.
  See `contract/names.md`.
- Naming register: the audience and bearer-only client `mcp-websearch` with its
  exchange scope `aud-mcp-websearch` (owner `papaia-websearch`, core profile
  `web-search-mcp`) and the role `rag-user` (owner `papaia-rag`, core profile
  `rag`); `papaia-websearch` joins the owners. See `contract/names.md`.
- Naming register: the audience and bearer-only client `mcp-espocrm-me` with
  its exchange scope `aud-mcp-espocrm-me` (owner `espocrm-mcp-rbac`), for the
  personal area of the add-on `espocrm` (core ADR 0045, Fidonis/papaia#714).
  Its tools keep `mcp-espocrm`, which service accounts reach; see
  `contract/names.md`. Only the module `espocrm` may declare the new audience,
  and the manifest suite refuses any other add-on that does.
- `papaia_kit.authz.RevocationLoader`: the loader of the signed revocation list
  that `authz.md` named as missing (core ADR 0043, Fidonis/papaia#712). It
  reads `revocations.json`, `revocations.json.sig` and `revocations.pub.pem`
  from the folder `PAPAIA_REVOCATIONS_DIR` names, verifies the Ed25519
  signature, keeps the previous list when a pair does not verify and reads
  again at least every 15 s; `RevocationLoader.from_env().current` is the
  `revocations` source of `CheckChain`. `RevocationStatus.metrics()` renders
  the gauge `revocations_age_seconds` for `/metrics`. A published list that has
  never verified raises `RevocationsUnavailableError` instead of skipping step
  5, and an older list signed with the same key does not replace a newer one.
- Naming register: the client property `prefs_reader` of a resource client
  `mcp-<system>`, set on `mcp-espocrm` and `mcp-paperless` (core ADR 0046,
  Fidonis/papaia#718), and the constant `PREFERENCES_AUDIENCE`. `papaia-kit
  names list` prints the property for every entry. See `contract/names.md`.
- `ExchangeClient` accepts a preference reader with exactly
  `downstream=("papaia-prefs",)`: the tool server exchanges a token it received
  for reading the person's preferences, and for nothing else; it also takes the
  chat token with several audiences, and it authenticates with `private_key_jwt`
  only. See `contract/exchange.md`.
- Realm suite: check `prefs-reader`, and `separation` admits a preference reader
  that carries the settings of core ADR 0046 and can get no other audience than
  `papaia-prefs`. See `contract/conformance.md`.
- Naming register: the audience and bearer-only client `papaia-memory` with its
  exchange scope `aud-papaia-memory` and the role `memory-editor` of the core
  profile `memory` (Fidonis/papaia#913); `papaia-memory` joins the owners. See
  `contract/names.md`.

### Changed

- **Server suite, breaking:** `papaia-kit conformance server` has a new check
  `revocation` for entries that admit persons. It needs `--revocations-dir`,
  the folder the server under test reads its revocation list from, and fails
  without it. The suite publishes a signed test list there and expects the
  revoked person to be refused with `identity_revoked`; at `trust: addon` the
  manifest of an add-on must also name the service under `revocations:`. A
  server that runs the chain passes the loader as `revocations` and mounts the
  folder in its test stack.
- The probe add-on reads the revocation list, declares `revocations:` (and
  therefore `requires.addon_api: [27]`) and serves `/metrics`.
- Where a sidebar without a module panel, or its navigation on its own,
  scrolls (a low window), a band of the sunken surface at its top or bottom
  edge says that more entries lie beyond it; before, an entry cut off at the
  edge was the only sign. CSS only, no markup and no variable; a sidebar that
  does not scroll, and a module panel, look as before.

### Fixed

- Glossary: `ablauf` (Ablauf/Workflow) is defined by what it is, a fixed
  sequence of steps that a trigger starts and Flow runs, instead of "Gegenstand
  von Flow" (#133).
- `pk-conform` no longer stops for good on a page with a closed `details`
  element whose content changes its size with the viewport: the transition the
  change starts there never runs, since the browser does not render that
  content, and waiting for the page to settle waited for it. The wait now
  leaves out animations of elements that are not rendered and ends after
  5 seconds in any case.

## [0.5.0] - 2026-12-23

A minor release that changes no markup and no variable of the shell (the row
0.5.0 of `contract/versions.yaml`): the naming register gains the identities of
the RAG ingester and of the Manager's service API, and names outside the
platform register get layers of their own. Modules of one suite may combine
0.4.0, 0.4.1 and 0.5.0, so no module has to move. A reader of kit 0.4.1 or
older does not know the two new identities and refuses them, so the core names
them to a module only once that module reads the register with this release.

### Added

- Naming register: the service account `svc-rag-ingest` (owner `papaia-rag`,
  #120), with which the RAG ingester of the core profile `rag` reads its source
  credentials from the connection register; `papaia-rag` joins the owners. See
  `contract/names.md`.
- Naming register: the audience and bearer-only client `papaia-manager-api`
  of the Manager's service API (owner `papaia-manager`) with its exchange scope
  `aud-papaia-manager-api`, so the core can pair callers with the Manager's
  service routes (Fidonis/papaia#881). See `contract/names.md`.
- Naming register: names outside the platform register (#124, ADR 0049 of the
  core). `papaia_kit.names.layers` reads and checks a catalog register
  (`names.yaml`, `papaia.catalog-names/1`) and the installation register
  (`names-installation.json`, `papaia.names-installation/1`). Only roles,
  service accounts and audiences in an own namespace can be named there;
  `lookup` and `validate` never read these layers. See `contract/names.md`.

### Changed

- The manifest suite accepts an unregistered role of an add-on whose module is
  outside the platform register, if it follows `<module>-<role>`.

## [0.4.1] - 2026-12-17

A patch release that changes no markup and no variable of the shell (the row
0.4.1 of `contract/versions.yaml`): the schemas accept any model name of the
model gateway, and the release build backend is hatchling 1.33.0. A module on 0.4.0 reads every document of this
release unless the document names a model without the `papaia-` prefix, so no
module has to move; modules of one suite may combine 0.4.0 and 0.4.1.

### Changed

- A model need (`exposes.v1` 1.5.0) and a model of the catalog
  (`platform-services.v1`) may name any model name of the model gateway, not
  only `papaia-<purpose>`; `*`, whitespace and control characters stay
  refused. The `model` conformance suite accepts the same names; a model or
  provider name in a request of a module still fails `alias`. A reader of
  kit 0.4.0 or older refuses a catalog that lists a model without the prefix,
  so the core lists such a model only once every module reads with this kit or
  later.

### Build

- The release build backend is hatchling 1.33.0; its new dependency tomlkit
  0.15.3 is pinned with sha256 in `release/build-constraints.txt`. The wheel
  holds the same files; its metadata version is 2.5 instead of 2.4.

## [0.4.0] - 2026-12-15

A minor release that is visual: the shell comes back to the look of the
manager before the shared shell (brand with the module's product, symbols in
every navigation row, a version line in the footer), so every module of a
suite that renders the kit's shell moves to 0.4.0 together
(`contract/versions.yaml`, `visual: true`). The audit writer gains public API
(the quarantine of rows `papaia-audit` refuses for good, its circuit breaker
and reset, the outbox status and the `papaia-kit audit` commands); a writer
without the new option `source` behaves as in 0.3.1, one with it needs the two
new outbox tables and their privileges (below). Task sources come from the
catalog, and the naming register carries the names of the add-ons espocrm and
paperless.

### For consumers

- Shell (breaking for modules that render the shell themselves or compare
  against `expected/`): the brand links to `/` of the rendering module, the
  brand zone carries `span.pk-brand-product`, every navigation row starts
  with a symbol (`nav.groups[].items[].symbol`, else its first letter in
  `span.pk-nav-mark`), and the footer ends with `p.pk-version` (normalised to
  `{version}`). Pass `module.version` to fill the line; update golden
  documents from `contract/shell/expected/`.
- Sidebar state across modules: set `pk_sidebar` with
  `papaia_kit.ui.prefs.sidebar_set_cookie`, which uses the domain of `pk_ui`,
  and remove a host-only `pk_sidebar` of an earlier release in the same answer.
- Operator ceilings: decide on `data_class_max` only; `data_class_declared`
  is for display. The core writes the field once every module reads the
  catalog with this release.
- Migrations: a source that sets `source` adds both new tables,
  `audit_outbox_quarantine` and `audit_outbox_breaker`, in one migration
  (statements in `contract/audit.md`, equal to `outbox_ddl`); `ensure_schema()`
  does it for a source without migrations.
- Grants: the writer's role needs `SELECT, INSERT, DELETE` on both tables,
  next to `SELECT, UPDATE` on `audit_outbox_state` and `SELECT, INSERT,
  DELETE` on `audit_outbox`. Without them only a row that would be
  quarantined waits (`quarantine_unavailable`); the status reports no
  quarantine.
- Adapter capabilities: an async connection needs `execute()` and
  `commit()` as before. `rollback()` is optional: without it the delivery
  goes on, but a writer with `source` quarantines nothing
  (`quarantine_unavailable`, logged once) and `resume_breaker()` refuses,
  since a failed statement could not be undone.
- The update hold needs the core's `state/` folder mounted read-only
  (`PAPAIA_HALT_DIR`, as for the halt) or `QuarantinePolicy(state_dir=...)`.

### Contract

- Error catalogue: `PK-PREFS-001` (`forbidden_or_not_found`) for a setting
  that cannot be saved yet because the module's write pairing with `prefs`
  waits for approval; the person asks the contact point. The preferences
  client maps a refused exchange of a revoked identity to `PK-IDENTITY-001`
  instead of `PK-INTERNAL-001`.

- **Task sources from the catalog** (#109). `papaia_kit.tasks.collect()` no
  longer asks only Flow, Data and Studio: every installed add-on whose catalog
  entry declares the task routes (`list_tasks`, `GET /api/v1/me/tasks`,
  effect `read`) is a source as well, named after the add-on, with the
  entry's audience, address and title. New: `task_sources(catalog)`,
  `serves_tasks(entry)`, `LIST_TASKS`, `TaskSource.label_en`,
  `TaskSource.entry`, `TaskSource.title(lang)`, `Collected.sources` and
  `Collected.label(name, lang)`; `collect(sources=...)` now defaults to the
  catalog's sources, and the hint line names a source in the language asked.
  A built-in source prefers the entry of its audience that declares the task
  routes, and only entries of the core or of the module that owns the audience
  count: an add-on that names `flow`, `papaia-data` or `papaia-studio` never
  receives the person's token for it. The rules stay: own open tasks only,
  decided by the source; an item in another source's name makes the source
  unavailable. `contract/tasks.md`
  describes how a module declares the routes; `task-item.v1` 1.0.1 names the
  add-on in the description of `source`. Consumers (Mein Bereich, Studio,
  Flow) pick up the new sources with the kit release; to show an add-on's
  items by name they use `Collected.label`.
  New as well: `task_sources_for(catalog, roles)`, the catalog's sources
  without those whose module the person does not see in the switcher (every
  surface of the module hidden for the `roles` claim). A caller that passes it
  as `sources` shows no "not reachable" hint for a module the person has no
  role for; the source still checks the person on every call.
  A catalog entry on an audience the naming register gives to a component
  of the platform (owner `papaia` or `papaia-*`) adds no task source, and
  `collect(require_https=True)` (security profile kritis) calls no source
  whose address is not `https://`.

- Naming register: the role `probe-user` of the kit's probe add-on (owner
  `probe`, test profile only), so the probe add-on's manifest passes the
  stricter role check below; see `contract/names.md`.

- An operator may lower the data class of a catalog entry or operation
  (#93): `platform-services.v1` gains the optional `data_class_declared` on
  operations and events (the provider's declaration, while `data_class_max`
  is the effective class), the catalog reader refuses a declaration that is
  not higher than `data_class_max`, and `audit.v1` 1.5.0 gains the optional
  `detail` fields `class_old`, `class_new` and `operation_name` for the
  `config_changed` rows of such a change. Every catalog and row valid before
  stays valid; a reader of an older kit refuses a catalog with the new field.
- The audit writer quarantines a row `papaia-audit` refuses for good
  (`422 audit.invalid_submission`) instead of holding every later row of the
  source (#81): the row moves to the new outbox table
  `audit_outbox_quarantine` and a marker row takes its `source_seq`, so the
  chain stays gapless and records the replacement, never the content. The
  marker is the row the core's deliveries send (`quarantine_marker`; operation
  `audit_outbox.quarantine` on `<source>.audit_outbox`, `detail` with the
  SHA-256 and length of the refused line), and the shared vector
  `outbox_quarantine_marker` holds every ingest to it. Every other refusal
  holds the outbox as before, `audit.unsupported_format` included
  (`refusal_action`). The writers quarantine only with the new option
  `source`; without it nothing changes.
- A platform update in progress, a breaker (3 quarantines per hour) and a cap
  (64 MiB) hold the refused row instead of quarantining it
  (`QuarantinePolicy`). The update hold applies only where the writer can see
  the update: by default it reads the core's write lock `write-lock.json`
  (`papaia_kit.halt.write_lock_active`, failing closed) in
  `QuarantinePolicy(state_dir=...)` or else in the state folder
  `PAPAIA_HALT_DIR` names; without either there is no update hold, and the
  writer logs that once (`no_update_signal`) when it first weighs a
  quarantine. A callable given to the policy replaces that check.
- The breaker keeps its record in the new table `audit_outbox_breaker`, so
  neither a restart nor an archive resets it. `resume_breaker(sub)` and
  `papaia-kit audit quarantine <file> --resume` reset it with one audit row in
  the same transaction (`resume_row`, operation `audit_quarantine.resume`, as
  the core's `papaia-ctl audit quarantine --resume`); the CLI takes the source
  from the outbox's rows and refuses a `--source` that differs.
  `unbacked_resumes()` names a reset without that row.
- `ensure_schema()` and `outbox_ddl` create the two new tables; a source that
  builds its schema by migrations adds them and grants its role `SELECT,
  INSERT, DELETE` on both before it sets `source` (`contract/audit.md` has the
  statements). A missing table or privilege holds only a row that would be
  quarantined (`quarantine_unavailable`, the log names the table); every
  other row is delivered.
- `IngestError` carries the HTTP `status` and the reason `code` of a refusal;
  the warning names the code (`status 422 audit.unsupported_format`).
- `OutboxStatus` reports the quarantine (`quarantined`,
  `quarantine_waiting`) and `age_seconds()` of the oldest row;
  `quarantine_entries()` lists the quarantine and `archive_quarantine(store)`
  files the entries whose marker was acknowledged.
- `papaia-kit audit status <file>` prints depth, age of the oldest row and
  quarantine of a SQLite outbox (`--json`), exit 1 when the oldest row waited
  longer than `--warn-minutes`, the quarantine holds an entry or a breaker
  reset has no audit row, for `doctor` checks and alerting; `papaia-kit audit
  quarantine <file> [--archive <dir> | --resume]` lists, files and resumes the
  quarantine.
- Register: owner and declaring modules (#75). A register entry may list the
  module names allowed to declare it (`Entry.modules`); without the field only
  the module named like `owner` may, as before, and `owner` stays the
  accountable repository. `declarers(name, kind)` returns the allowed modules
  (or `(owner,)`), `may_declare(module, name, kind)` answers for one module;
  the manifest check refuses a declaration by another module, and `papaia-kit
  names list` prints `modules`. New roles `paperless-user` and
  `paperless-admin` (owner `paperless-mcp-rbac`, modules `paperless` and
  `paperless-connect`), so the Paperless add-ons can declare them; see
  `contract/names.md`.
- Naming register: the names of the add-on `espocrm` (#97), so the core's
  realm sync and the conformance checks accept them without a hand-edited
  register: the audience and bearer-only client `mcp-espocrm` with its
  exchange scope `aud-mcp-espocrm` (owner `espocrm-mcp-rbac`) and the realm
  roles `espocrm-user` and `espocrm-admin` (owner `espocrm`). `espocrm` is no
  entry of `ROLE_MODULES`, so the add-on keeps its module name; see
  `contract/names.md`.
- Event delivery (#76): `contract/events.md` states how a module delivers the
  events of `exposes[].events[]`: CloudEvents 1.0 in structured JSON, signed
  with the headers of Standard Webhooks (`webhook-id`, `webhook-timestamp`,
  `webhook-signature: v1,...` over `<id>.<timestamp>.<body>`), target and
  secret rendered by the core from its manifest's `events.send` and
  `events.receive`, at least once with dedupe on `id`, the previous secret
  valid while a rotation window is open. `papaia_kit.events` signs (`sign`,
  `headers`), checks (`verify`, a list of secrets, 300 s tolerance) and builds
  the event (`cloud_event`, `event_type`); `testing/vectors/events.v1.json`
  holds the shared vectors for senders and receivers, the example of the
  Standard Webhooks specification included. `exposes.v1` is unchanged.
- Catalog widgets (#102, decision record `docs/adr/0001`): an entry of kind
  `mcp` or `rest` that serves persons may declare `widgets[]`, views of one of
  its reading operations with fixed `input`, a `content_type` (`count`,
  `list`), a `refresh` of 60 to 86400 seconds, `visible_for_roles` and a
  `link_target` into a surface's targets. Work renders them as the viewing
  person without code of its own for the module (`contract/exposes.md`,
  Widgets). `exposes.v1` 1.4.0 and `platform-services.v1` carry the field;
  both changes are additive, but a reader of an older kit refuses a catalog
  with widgets, so modules take up this kit before the core renders them.
- A person sees their own module operations in the activity of the
  personal area (#103, decision record `docs/adr/0002`): `papaia-audit`
  answers `GET /v1/me/operations`, like `/v1/me/reads` only to the caller
  `papaia-me` with the person's own token, with the person's own rows of
  effect `write`, `send` or `delete` (server rows, person identity, `sub`
  from the token only), as a projection without values, object ids, `azp`
  or `error_code`, in pages of `limit` 1 to 100 with `page_token` and
  `next_page_token` (`contract/audit.md`, Person route). Reads and checks
  stay out. Mein Bereich merges them with the module entries
  (`contract/me-contract.md`, Activity). Schema `audit.v1` 1.5.0 adds
  `$defs/person_operation` and `$defs/person_operations_page`
  (`operations`, `next_page_token`); `papaia_kit.audit.person` holds the
  reference selection (`person_operations`) and the check of an answer
  (`validate_person_page`), the shared vectors are
  `testing/vectors/audit-person-operations.v1.json`.

### Design

- **Shell in the look of the manager** (`contract/shell/shell.md`): the
  platform's mark where an installation has no logo, module symbols on a
  tinted square in the switcher, muted rows that take full colour on hover
  and a tint when current, a hairline above every navigation group, a round
  person symbol in the account row. An add-on symbol the sprite lacks shows
  `layout-grid`.
- **Brand** (section 14, breaking): while the installation keeps the
  platform's product name, the brand names the rendering module's product
  after it ("papAIa Work", "papAIa Me", …) in its own element
  `span.pk-brand-product` in the colour `secondary`; an installation with a
  name of its own shows that name alone. The brand links to `/` of the
  rendering module instead of the overview of Mein Bereich.
- **Navigation symbols** (breaking): every navigation row starts with its
  symbol, the overview with `house`, a module row with the new optional
  input `symbol`, otherwise with its first letter (`span.pk-nav-mark`, hidden
  from assistive technology, shown only in the rail). In the 64 px rail all
  rows, the switcher, the footer buttons and the brand share one centre
  line, and the panel's link to all items is hidden.
- **Version line** (section 13, breaking): the sidebar ends with
  `p.pk-version`, for example "papAIa 1.13.0 · Work 0.3.0": the platform's
  release from the core's catalog entries and the module's release from the
  new optional input `module.version`; the 64 px rail hides it.
- The current navigation row is scrolled into the navigation's view at the
  start and after `pkShell.update({navCurrent})`, and the rail scrolls once.
- The sidebar's collapsed state is shared across the modules of a platform
  domain (`papaia_kit.ui.prefs.sidebar_set_cookie`, section 7); it stays a
  setting of the browser, never a preference in prefs.

- **Running text takes the full width of the content area.** Paragraphs,
  description lists, blockquotes and lists without class in `#pk-main`, the
  lead `.pk-lead` and `.pk-section-description` no longer stop at
  `--pk-measure` (72ch), so a wide screen shows no empty band next to the
  text while tables and cards beside it run to the edge. Only text in a
  dialog (`dialog.pk-dialog`) keeps the measure; the field widths
  (`--pk-field-max`, `--pk-field-max-wide`) and the edge pages are unchanged,
  and the variable `--pk-measure` stays. The change is visual on screens
  wider than the measure (`contract/base.md`, `contract/patterns/README.md`).

### Checks

- The manifest suite has the new check `widgets`: the operation is a `read`
  operation of the same entry, `input` validates against its
  `input_schema`, widget ids are unique per entry, the roles are declared in
  the manifest's `roles[]` and a link into a surface of the same manifest
  names fitting targets. The roles of `widgets[].visible_for_roles` also go
  through the check `names`.

- `tests/test_audit_postgres.py` runs the outbox, the quarantine, the breaker
  and the privileges of `contract/audit.md` on a real PostgreSQL, sync and
  async, when `PAPAIA_KIT_TEST_POSTGRES_DSN` names a database
  (`make test-postgres`, with psycopg outside the lock file); `make test`
  skips it without one.

- The design review drops the check `measure` (a paragraph in `#pk-main` at
  most 80 characters wide): it contradicts full-width text and would fail
  every page with a longer paragraph (`contract/design-review.md`).
- `conformance manifest` fails on a role the register does not list, in
  `roles[]`, `ui[].visible_for_roles`, `widgets[].visible_for_roles` and
  `service_accounts[].roles`, and on a role in `roles[]` registered for
  another module (a role whose entry lists `modules` goes by that list,
  as for `paperless-user`). A role with the module's
  own prefix is no longer accepted on its prefix alone: the core's realm sync
  stops at any unregistered role. A probe manifest under a fresh id now fails
  on its role until the register lists it.

## [0.3.1] - 2026-12-11

Fix release for the side panel of 0.3.0: the launcher of a closed panel
stands in a row of its own below the view instead of covering it, and the
design review measures an interactive element only where it shows. The
launcher's new place is visual on pages with a side panel, so a module that
renders kit UI on 0.3.1 needs the other such modules of its suite on 0.3.1
as well (`contract/versions.yaml`); modules without kit UI may stay.

### Fixed

- **Side panel: the launcher no longer covers the view.** It floated over the end of the
  split, so on a phone it lay on the view's content (in a module: on a chart). It now
  stands in a row of its own below the view, at its end, without a shadow; the view takes
  the rest of the split's height. The markup is unchanged.
- **Design review: targets count with the part that shows.** `target-gap` measured the
  whole box of an element, also where an area that scrolls hides it, and so reported an
  element scrolled out of sight as touching one below the area. Each target is now clipped
  to every ancestor that clips its overflow; one scrolled out of sight is not measured.

## [0.3.0] - 2026-12-11

Release for the side panel: the split view with a side panel beside a view,
the composer, the optional script `side-panel.js`, and the page column
centred above the width cap. The centring is visual on screens wider than
about 1940 px, so a module that renders kit UI on 0.3.0 needs the other such
modules of its suite on 0.3.0 as well (`contract/versions.yaml`); modules
without kit UI may stay. Documents without `assets.side_panel` load no new
script.

### Contract

- Two new components for a view with a panel beside it, for example a
  conversation next to an analysis: `side_panel` and `composer` in
  `contract/patterns/`, with examples
  `contract/patterns/examples/{side_panel,composer}`, and the macros
  `split`, `split_main`, `side_panel` and `composer`. The split
  `div.pk-split[data-pk-side=auto|open|closed]` holds the view
  and `section.pk-side-panel` with head, close button, resize edge
  (`role="separator"`), body and foot, and the launcher that opens a closed
  panel. The panel grows with the split, about a third of it, at least
  26rem, at most 40rem; below 48rem view and open panel take turns. The
  composer `form.pk-composer` keeps its field on the whole width with the
  module's tools and „Senden“ / “Send” (or „Anhalten“ / “Stop”) in the row
  below, so a narrow panel no longer squeezes it. New fixed texts
  `side_panel_close`, `side_panel_resize`, `composer_send`,
  `composer_stop` and `composer_hint`.
- The shell input takes `assets.side_panel`: it adds the kit's
  `side-panel.js` to the head (`contract/shell/shell.md`, sections 2 and 9).
  The script opens and closes the panel, sets its width with the pointer
  and the keys, keeps width and closed state per device under
  `data-pk-area` (`localStorage`, layout only), lets a composer field grow
  and send on Enter, and fires `pk:side-panel`. Documents without the flag
  render as before.

### Design

- The page column is centred: above the width cap of 1680 px the inner row
  of the page header, the platform notice and `main` stand in the middle of
  the space beside the sidebar instead of at its left edge, with the same
  start and end edge for header row and content. Until now a screen wider
  than about 1940 px left the whole surplus on the right. This is visual
  against 0.2.0 on such screens; at 1440 px and below nothing moves
  (`contract/shell/shell.md`, section 3).

### Build

- The pull request workflows run on `pull_request` instead of
  `pull_request_target`.
- Tool chain: TypeScript 7.0.2 (native compiler) and `@types/node` 26.6.11
  for the type check, ruff 0.17.6, `types-pyyaml` 6.0.12.20261122, and the
  pinned actions `setup-uv` 10.4.2, `setup-node` 7.2.0,
  `action-semantic-pull-request` 6.1.4 and `release-drafter` 7.11.0. The
  lock files carry pyyaml 6.0.4 (the package keeps the range
  `pyyaml>=6.0.3,<7`) and the release build backend packaging 26.4. The
  package still runs on Node 22 or later.

## [0.2.0] - 2026-12-05

Release for the workplace (papaia-work): the module panel, the module's own
stylesheets and scripts in the shell, the workplace's symbols, names and
error codes, and the error envelope for browser consoles. Documents without
a panel or module assets render as before, so modules that vendor 0.1.0 or
0.1.1 may stay next to 0.2.0 (`contract/versions.yaml`); a module with a
panel needs 0.2.0.

### Contract

- The naming register carries the module API of the workplace for Me: the
  audience and bearer-only client `papaia-work-me` (owner `papaia-work`) and
  its exchange scope `aud-papaia-work-me`, built by `exchange_scope`
  (WORK-P25). The client `papaia-work` stays a client with token exchange
  that is never an audience.
- The error catalogue carries the codes of the workplace: 23 codes with their
  own texts in both languages (`WORK-AUTH-001` to `WORK-MCP-005`) and 6 aliases
  numbered 101 to 199 that show a kit text (`WORK-AUTH-101`, `WORK-CHAT-101`,
  `WORK-MAIL-101`, `WORK-MCP-101` → `PK-UPSTREAM-001`; `WORK-MCP-102` →
  `PK-ACCESS-001`; `WORK-MCP-103` → `PK-CONTRACT-001`). Only the workplace's own
  session takes the class `unauthenticated`; an unfinished sign-in at a
  provider (`WORK-AUTH-002`) is a `conflict`. No new consequence sentence.
- The reference catalogs of the shell inputs and the shared vectors of
  `visible_modules` carry the workplace: switcher id `work` („Arbeitsplatz“ /
  “Workplace”, symbol `work`, roles `work-user` and `work-admin`) right after
  the chat; Anna holds `work-user`. The glossary names the module in
  `fixed.modules`. The expected outputs and composed pages follow.

### Design

- The sprite carries the symbols of the workplace (WORK-P26), drawn by
  lucide-static 1.69.0 and registered with license and checksum in
  `tokens/media.yaml`: the module symbol `work` and `mail`, `mail-open`,
  `send`, `paperclip`, `forward`, `reply-all`, `undo-2`, `upload`,
  `file-text`, `file-spreadsheet`, `folder`, `archive`, `table`,
  `chart-column`, `chart-line`, `presentation`, `layout-dashboard`,
  `layout-grid`, `list`, `funnel`, `pin`, `flag`, `history`, `rotate-ccw`,
  `house`, `settings`, `key`, `shield-check`, `server`, `plug`, `plug-zap`,
  `unplug`, `cloud`, `code`, `database`, `sparkles`, `sticky-note`,
  `message-square-plus`, `messages-square`, `square-pen`, `square`,
  `grip-vertical`, `chevron-left`, `chevron-up`, `arrow-left`,
  `arrow-up-right`, `arrow-down-right`, `arrow-up-to-line` and
  `octagon-alert`. `settings`, `database`, `sparkles` and `layout-dashboard`
  share their drawing with the module symbols `manager`, `data`, `assistant`
  and `studio`, whose source files are now named after the module. Existing
  symbols are unchanged.
- The icon build accepts digits in attribute names, so the coordinates `x1`,
  `y1`, `x2` and `y2` of a `line` element pass the accepted SVG subset.
- The shell has an optional zone `panel` between `nav` and `footer`, the
  module panel (WORK-P27, `contract/shell/shell.md` section 12): a short list
  of recent items with an actions menu per row, grouped by day with the fixed
  texts `panel_today`, `panel_yesterday`, `panel_week` and `panel_older`
  (`papaia_kit.ui.shell.panel_period`). Input `panel` in
  `papaia.shell-input/1`, at most 50 rows and one current row; only its body
  scrolls; in the rail it shows its symbol until the rail opens; the module
  owns the rows with script and moves the current one with
  `pkShell.update({panelCurrent})`. New reference inputs
  `panel-anna-de-light` and `panel-anna-en-dark-collapsed` with their expected
  outputs; normalisation drops the rows like the `nav` rows. This changes the
  markup contract (section 11): modules that render the shell themselves
  render the zone for inputs that carry a panel. Documents without a panel
  render exactly as before.
- `pk-conform` accepts the zone `panel` once between `nav` and `footer` and
  reports it anywhere else.
- Pattern 8 has a short form for a compact row that the person opens and
  closes: the closed row shows the error symbol and part 1 with its
  consequence, the opened row the whole three-part message
  (`contract/patterns/README.md`).
- The shell takes the module's own stylesheets and scripts in the input
  `assets` (paths on the module's own host only, at most four each, written
  after the kit's) and the kit's `theme-sync.js` with `assets.theme_sync`;
  documents without `assets` are unchanged. `pkShell.closeDrawer({focus})`
  closes the drawer after a console's router followed a link inside it.
- `pkShell.update` announces the title in an element of its own in the status
  region (`[data-pk-announce]`), which screen readers read and the page never
  shows. Before, the title replaced the content of the region: it showed as
  text in the toast area and removed the toasts that were there.
- `shell.js` gives every menu that a module renders later the keyboard handling
  of the first render (Escape, arrow keys, Home and End), wherever it appears in
  the document, for example the actions a React console renders into
  `.pk-actions`; before, only menus in the module panel got it.

### Build

- `axe-core` and `playwright-core` are optional peer dependencies of
  `@papaia/kit` (`peerDependenciesMeta`): a console that binds the package
  for its types and formats no longer pulls them into its runtime tree. Who
  runs `pk-conform` or `pk-audit` installs both in the pinned versions, as
  before.
- `@papaia/kit` binds the error envelope for browser consoles:
  `parseEnvelope`, `displayTextFor`, `displayText`, `classForCode`,
  `isWellFormedCode`, `isValidCorrelationId` and `findForbiddenPatterns`
  (`js/src/errors.ts`), with the catalogue generated from the contract files
  into `js/src/errors-data.ts` (`tools/ts_errors.py`, part of `make tokens`).
  Shared vectors in `contract/vectors/errors.json` (`tools/error_vectors.py`,
  checked by `make check`) hold it to the results of `papaia_kit.errors`. A
  forbidden pattern with an inline flag group is written with case pairs for
  ECMA-262.
- `@papaia/kit` has the helpers of the module panel: `panelPeriod(moment, now,
  timeZone)` by the rule of `panel_period`, and `panelGroupLabel` and
  `panelRowActionsLabel` with the fixed shell texts generated into
  `js/src/shell-data.ts` (`tools/ts_shell.py`, part of `make tokens`).

### Checks

- The reference images cover the workplace (`work` in `REFIMG_MODULES`, so
  `pk-conform --module work` runs) and the module panel: the shot
  `panel-rest` belongs only to modules with a panel (`shotsFor(module)`). The
  specimen page of such a module shows the fixed panel of
  `papaia_kit.ui.specimen.specimen_panel(lang)`; a module passes the same panel
  to the shell of its own `/_kit/specimen`.
- The shot `panel-rest` photographs the module panel at the height of its
  content. Before, the panel filled the free height of the sidebar, so the
  image of a module with a taller navigation was shorter than the reference.
- The mask covers the current module's row in the switcher only while the
  switcher is open. The rows of a closed switcher are not shown but keep a box,
  which laid a strip of the mask colour over the top of the panel in the
  reference images.
- `pk-audit` and the axe run of `pk-design` close a dialog that the page
  renders open (pattern 5, `<dialog open>`) before they open it as a modal
  dialog in the state `dialog-open`. Before, `showModal()` refused the open
  dialog with `InvalidStateError` and the run ended without a report.

## [0.1.1] - 2026-12-01

Patch release for the module wave. It adds two names to the register and
changes no code; modules that vendor 0.1.0 may keep it next to 0.1.1
(`contract/versions.yaml`).

### Contract

- The naming register carries the Flow tool server and the personal-area
  module API of Flow: the audiences and bearer-only clients `papaia-flow-use`
  and `papaia-flow-me` (owner `papaia-flow`) and their exchange scopes
  `aud-papaia-flow-use` and `aud-papaia-flow-me`, built by `exchange_scope`.
  Registering a name grants nothing; the core creates the clients and scopes
  only for an installed module.

### Build

- CI runs on GitHub-hosted runners, and the unit tests fetch the pinned build
  backend into the default uv cache.

## [0.1.0] - 2026-11-28

First public release of the kit, published under the MIT license
(`LICENSE`; bundled fonts and symbols keep their own licenses, listed in
`THIRD_PARTY_LICENSES.md`). Every release carries the wheel, the source
tarball, the npm package, the reference images, `SHA256SUMS` and `kit.lock`;
consumers pin the kit by version, commit and sha256 (README, "Install" and
"Releases and pinning").

### Contract

- Schemas (JSON Schema 2020-12) in `schemas/`: `audit.v1`, `error.v1`,
  `exposes.v1`, `platform-services.v1`, `platform-groups.v1`, `inventory.v1`,
  `healthz.v1`, `recording.v1`, `me-contract.v2`, `task-item.v1`,
  `injection-corpus.v1`, `erasure-epoch.v1`, `erasure-journal-entry.v1` and
  the data classes; versions in `schemas/CHANGELOG.md`.
- Audit format `papaia.audit/1` with the correlation id rule, the audit
  writer with outbox (`FileAuditWriter`) and the token time fields of the
  server row.
- Naming register of clients, audiences and scopes (including the person
  search audience `papaia-people` and its scope `aud-papaia-people`), token
  exchange (RFC 8693, one audience per token), module context assertion
  `X-Papaia-Module-Context` and the check chain.
- Catalog reader of `platform-services.v1` (`approvals.four_eyes`,
  `delegations`, create operations without `resource.id_field`) and the
  manifest block `exposes:` with `header_identity` and the delegation limits.
- Error envelope and catalog: kit codes per class with German and English
  display texts and consequence sentences, the codes of the connection
  register (`CONNECT-…`) mapped to kit classes, forbidden text patterns.
  Module prefixes: `FLOW`, `DATA`, `STUDIO`, `ASSIST`, `ME`, `CONNECT`,
  `WORK`, `MCP`; `PK` is the kit.
- Erasure journal (`papaia_kit.erasure`): the only writer, audited writes,
  retention run, replay after a restore and the state epoch check.
- Platform halt: `papaia_kit.halt.HaltGuard` reads `state/halt.json` before
  each write, send, delete, model call, flow step and delivery, fails closed
  and writes one `denied` audit row with `PK-HALT-001` for a refused write;
  shared vectors in `contract/vectors/halt.json` (`contract/halt.md`).
- The naming register carries the core chat relay (core ADR 0029): the
  audience and the client `papaia-chat-relay` (owner `papaia`, client with
  token exchange) and its exchange scope `aud-papaia-chat-relay`, built by
  `exchange_scope`. The relay is the second named exception to the rule that a
  client with token exchange is never an audience, next to the chain holder
  `papaia-data`. The register names them and grants nothing
  (`contract/names.md`), and the `separation` check of the realm suite
  accepts both exceptions.
- The connection register is `papaia-connect`: audience and bearer-only
  client `papaia-connect`, exchange scope `aud-papaia-connect`, role
  `connect-admin` (part of `papaia-admin`), module prefix `connect` in
  `ROLE_MODULES` and error prefix `CONNECT-`. The names `papaia-connections`,
  `aud-papaia-connections` and `connections-admin` of the unreleased drafts are
  removed names whose rejection names the successor (`contract/names.md`).
- The naming register carries the workplace: owner `papaia-work`, the client
  `papaia-work` (back end for the front end, token exchange per target, never
  an audience), the roles `work-user` and `work-admin`, module prefix `work`
  in `ROLE_MODULES` and error prefix `WORK-`. Registering a name grants
  nothing; the core creates the client and roles only for an installed
  module.
- Personal-area contract version 2, task items (Meine Aufgaben), page list
  and addresses (`papaia_kit.ui.address`), preferences (language, appearance,
  time zone) and the shared date, time and number formats.

### Checks

- Conformance suites `papaia-kit conformance manifest`, `catalog-consumer`,
  `recording`, `static`, `realm`, `injection`, `server`, `model`, `halt`,
  `handover` and `me-v2`, with the kit test issuer (`testing/issuer/`), the
  kit test model (`testing/pruefmodell/`) and the probe add-on
  (`probe-addon/`).
- Repository checks: denied terms and commit rules (`papaia-kit repo words`,
  `repo commits`) with a frozen per-repository baseline, the dependency
  license policy (`papaia-kit licenses check|render`, project license MIT in
  `policy/license-policy.toml`), the glossary and word check (`pk-words`)
  over catalog, templates, help, mails and message files.
- `papaia-kit repo commits` reads an optional start boundary from
  `commit-boundary.toml` at the repository root (or `--boundary <file>`): one
  commit by full SHA with a required reason. That commit and its ancestors are
  not checked, every later commit is; the boundary must be an ancestor of the
  end of the checked range, and the check prints one line naming it and its
  reason. Without the file the check is unchanged (README, "Start boundary of
  the commit check").
- `testing/image_packages.py` checks a built image against the minimum
  versions of its fixed Debian packages; CI runs it after every image build,
  and the job `probe-image` runs hadolint, the build and the package check of
  the probe add-on image.
- Kit versions of a suite: compatibility matrix `contract/versions.yaml` and
  `pk-check bom` (also `papaia-kit bom check`) for `papaia.kit-bom/1` and the
  `kit` field of `papaia.suite-bom/1`; `renders_ui: false` marks modules
  without kit UI. A later release that changes how existing markup renders
  carries the rendering flag in its changelog entry and in the matrix.
- UI conformance with `pk-conform` and `pk-audit` (npm package `@papaia/kit`):
  shell landmarks, specimen expected values, reference images and the design
  checks of `pk-conform --design` (fonts, spacing grid, target distance, one
  primary action, line length, no horizontal scroll at 320 px, axe, and
  `appearance-label`: an appearance switch, of the shell or of a console, whose
  label names the appearance that already shows is a finding).

### Design layer

- Design tokens `tokens/papaia.tokens.json` built into `dist/` (stylesheets
  in the layers `pk.tokens, pk.base, pk.shell, pk.patterns`, Tailwind
  preset, fonts, symbols) and the class constants of `@papaia/kit`; every
  colour pair of `tokens/contrast-pairs.yaml` meets its WCAG threshold.
- Variables beyond the manager's set: `--pk-measure`, `--pk-field-max`,
  `--pk-field-max-wide`, `--pk-shadow-sm`, `--pk-shadow-md` and per theme
  `--pk-color-primary-hover`, `--pk-color-primary-active`,
  `--pk-color-error-hover`, `--pk-color-surface-hover`,
  `--pk-color-surface-sunken`, `--pk-color-disabled-bg`,
  `--pk-color-disabled-fg` and the subtle state surfaces
  `--pk-color-info-subtle`, `--pk-color-success-subtle`,
  `--pk-color-warning-subtle`, `--pk-color-error-subtle`. Every variable the
  manager defines keeps its value.
- Base layer `pk.base` for plain headings, text, lists, links and form
  controls in the content area (`contract/base.md`).
- Shell (`contract/shell/`): zones, switcher, account menu, notice zone,
  actions menu of the page header, `shell.js` and `theme-sync.js`; edge pages,
  mail and login theme.
- The nine interaction patterns (`contract/patterns/`) and the components
  with examples `contract/patterns/examples/{layout,section,card,tile,list,badge,dl,menu,welcome}`
  in German and English; no state, tone or message is told apart by colour
  alone, and numeric table cells are aligned to the end.
- Jinja2 macros in `papaia_kit/ui/templates/pk/components.html`
  (`papaia_kit.ui.extend_environment`): `button`, `icon`, `stack`,
  `cluster`, `grid`, `lead`, `form`, `field`, `form_actions`,
  `error_summary`, `discard_dialog`, `table`, `count`, `section`, `card`,
  `tile`, `tiles`, `list`, `list_row`, `badge`, `dl`, `menu`, `alert`,
  `toast`, `toasts`, `empty`, `loading`, `error_message`, `state_page`,
  `confirm_dialog`, `receipt`, `destructive_dialog`, `welcome`,
  `welcome_target`, `welcome_restart`, `datetime` and `number`. Every value
  is escaped and fixed texts come from `contract/messages`.
- Reference pages: the specimen page `/_kit/specimen` and the composed pages
  `contract/examples/pages/{overview,settings,list,state,data}.{de,en}.html`.

### UI

- Quotes: the base layer indents a `blockquote` in the content area and in
  dialogs at the inline start with a start border (`--pk-space-4`,
  `--pk-space-1`, `--pk-color-border`); a nested quote indents once more. The
  specimen page shows a quote.
- Appearance switch: the label names the action, the appearance the switch
  turns on: "Dunkler Modus"/"Dark mode" while the light appearance shows,
  "Heller Modus"/"Light mode" while the dark one shows. The server renders it
  from a stored choice; when the person follows the system setting, `shell.js`
  sets label, symbol and value from `prefers-color-scheme` on load and on
  every change (`theme-sync.js` follows the same rule). Without the script the
  server label stays and the form still posts.
- Menu button: the button that opens the navigation below 1024 px reads
  "Menü"/"Menu" next to the menu symbol of the kit sprite.

### Security

- The three images (probe add-on, test issuer, test model) are built on the
  digest of `python:3.12-slim` with Debian 13.8, which carries the fixed
  `zlib1g` 1:1.3.dfsg+really1.3.1-1+deb13u1 (CVE-2026-85091), and install
  exactly `libzstd1` 1.5.7+dfsg-1+deb13u1 from the Debian security archive
  (CVE-2026-124851) until the base digest carries that fix.

### Release

- `make release`, `make release-dry-run` and `make release-verify` build
  every artefact reproducibly from the tag (`uv build --offline`, build
  backend pinned with sha256) into a local registry with `SHA256SUMS` and
  `kit.lock`; a version is never rebuilt from another commit.
