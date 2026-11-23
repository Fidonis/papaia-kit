# Changelog

All notable changes of `papaia-kit` (Python package and TypeScript package,
which always carry the same version). Versions follow Semantic Versioning;
tags are `vX.Y.Z`. Schema versions have their own history in
[`schemas/CHANGELOG.md`](schemas/CHANGELOG.md). Newest entry first.

## [Unreleased]

### Added

- Community files: contribution guide, trademark notice, code owners, issue
  forms, dependabot, release-drafter and the milestone workflows that label
  issues on merge into `releases/x.y.z` and close them when the release is
  published.

- Error model: the 19 codes of the connection register (`CONNECTIONS-…`) map
  to a kit class, with display texts in German and English. `FORBIDDEN`,
  `NOT-ALLOWED` and `NOT-FOUND` are aliases of `PK-ACCESS-001` and read like a
  missing account or target; `CONSENT-MISSING`, `FOUR-EYES` and
  `TARGET-NOT-APPROVED` stay `forbidden_or_not_found` and carry an own hint;
  `TOO-LARGE` is `invalid_input`, `SERVICE-HELD` is `budget_exceeded`, and the
  remaining codes are aliases of the kit code of their class. Before, every
  register code fell back to `internal_error`. No new consequence sentence.
- Naming register: the audience and bearer-only client `papaia-people` (core
  person search, owner `papaia`) and its exchange scope `aud-papaia-people`,
  as the core register already carries them. A test compares the kit register
  with the core's register snapshot on every entry both carry.
- Kit versions of a suite: `renders_ui` per entry of `papaia.kit-bom/1`
  (`contract/kit-bom.schema.json`). The rendering rule of `pk-check bom` (no
  release with a rendering change between two versions) applies only to
  modules that render kit UI; the contract rule (version in the
  matrix, same major version) still applies to every module. A module without
  the field renders kit UI. A suite with core tools and connections on 0.1.4
  and UI modules on 0.2.x now passes; a UI module on 0.1.x is still refused.
- `pk-check bom` also reads a suite bill of materials `papaia.suite-bom/1`:
  per repo `kit: {version, renders_ui}`. The kit defines that field in
  `contract/suite-bom-kit.schema.json` (`$defs/module_kit`, example
  `contract/examples/suite-bom-kit.yaml`) for the core's schema to take over.
- Refusals name the modules and the kit version to move them to.
- `THIRD_PARTY_LICENSES.md` has a section "Bundled assets": every font under
  `dist/fonts` and every symbol of `dist/icons/sprite.svg` with license,
  license text, rights holder, release and source.
  `papaia-kit licenses render --media tokens/media.yaml` generates it from
  the media register; `make notice` and `make check-notice` pass the option.
  `tools/build.py` and the renderer share one register reader
  (`papaia_kit.licenses.media`).
- `papaia_kit.halt.HaltGuard`: the shared reader of the platform halt
  (`state/halt.json`, security 4.11, PLT-61). Checked before each write,
  send, delete, model call, flow step and delivery (one `stat`, parsed again
  on change and at least every 5 s), plus a 5 s poll thread. Fails closed on
  an unusable file, a link, folder or pipe in its place, a file that
  disappeared after it was seen and a missing folder; it only reads. A
  refused write, send or delete writes one `denied` audit row with the new
  kit code `PK-HALT-001` (`upstream_unavailable`, HTTP 503). See
  `contract/halt.md`.
- Shared vectors `contract/vectors/halt.json` and the conformance suite
  `papaia-kit conformance halt` (kit guard, or a module's halt check behind a
  driver command).
- Release build: `make release` also writes the npm package
  `papaia-kit-<version>.tgz` (`js/` with `LICENSE` and
  `THIRD_PARTY_LICENSES.md`, laid out as `npm pack` does) and the reference images `papaia-kit-refimg-<version>.tar.gz`
  (the complete `make refimg` set of the tag for both platforms, given with
  `REFIMG=`); both are listed in `SHA256SUMS` and `kit.lock` and rebuild byte
  for byte. `make release-dry-run` builds and lists the set without writing.
  `uv build` runs offline; `make release-backend` fetches the pinned backend.
- README section "Install" for users of a release: download, check
  `SHA256SUMS`, bind the wheel as a path source, unpack the browser tools.

### Changed

- License: the kit is licensed under the MIT license, like every other papaia
  repository, and no longer under Apache-2.0. `NOTICE` is dropped; the
  third-party licenses stay in `THIRD_PARTY_LICENSES.md`, and the bundled
  fonts and icons keep their own licenses. Versions released before this
  change keep the license they were published under. The change reaches a
  consuming repository with the next kit version it vendors. The wheel, the
  source tarball and the npm tarball carry `LICENSE` and
  `THIRD_PARTY_LICENSES.md`; `policy/license-policy.toml` names the project
  license in the new `[project]` table.
- CI: the lint job runs the full `make lint`, so the glossary, message,
  static suite, token and generated contract file checks run on every pull
  request, as the Makefile states. Before, it ran only `lint-py`, `lint-yaml`,
  `lint-shell` and `lint-ts`.
- CI: the new `test-browser` job runs the browser suite (`make test-browser`)
  in the Playwright container `v1.65.1-noble`, pinned by digest.
  `tests/test_ci_workflow.py` keeps the workflow, the Makefile recipes and the
  Playwright pin of `contract/specimen.yaml` in step.
- `papaia_kit.bom.load_bom` returns `BomEntry` tuples `(name, kit,
  renders_ui)`; `check_bom` takes `(name, kit)` (counts as rendering kit UI)
  or `(name, kit, renders_ui)`.
- `pk-check bom` accepts files up to 1 MiB (the limit of the suite bill of
  materials), up from 256 KiB, and its summary counts the modules with kit UI.

### Fixed

- Numeric table cells (`.pk-num`) are aligned to the end again. The rule
  `.pk-table th, .pk-table td {text-align: start}` outranked `.pk-num`, so
  every numeric column in every module was left-aligned; `.pk-table .pk-num`
  now carries the end alignment. Browser test on the specimen and the
  composed list page.
- Specimen page (English): the restore period reads "can be restored for
  30 days" instead of "for for 30 days".
- Composed data page: the Flow module is named "Flow" (it was "Abläufe" and
  "Workflows"), as on the overview and in the glossary.

### Fixed

- The probe add-on image label `de.fidonis.platform-kit` and the test model
  image tag in `testing/pruefmodell/README.md` name the kit version; a test
  keeps them equal to `py/papaia_kit/__init__.py`.

## [0.2.3] - 2026-11-23

Schema fix for add-ons with create tools. No variable, macro or page changes,
so 0.2.3 combines with 0.2.0 to 0.2.2 in one suite. The core re-vendors the
wheel and the npm tarball and updates `kit.lock` and `uv.lock`, so that it
accepts the catalog of an add-on whose manifest declares a create operation;
CI stacks use the issuer image `papaia-kit-test-issuer:0.2.3`.

### Fixed

- `platform-services.v1`: a create operation (`effect: write` with
  `retry: at_most_once`) may leave out `resource.id_field`, as `exposes.v1`
  allows. Before, the catalog schema required `id_field` on every
  `resource`, and every add-on with a create tool (for example the paperless
  tools `upload_document`, `create_tag` and `create_correspondent`) could not
  be installed. Every other operation with a `resource` still needs
  `id_field`.
- `exposes.v1` 1.3.0: the schema states the same condition in the same
  `if`/`else` branch; before, only the prose of `contract/exposes.md` limited
  the omission to creates, and the schema accepted an update or delete
  without `id_field`. No known manifest is affected.
- Example catalog: `paperless.documents` shows a create operation without
  `id_field` next to the write operation with it.
- Contract test `tests/test_schema_create_operations.py`: every operation
  valid under `exposes.v1` maps to a valid `platform-services.v1` operation,
  and both schemas accept the same resource shapes.

## [0.2.2] - 2026-11-23

Accessibility fix of the shell. No variable is added or changes its value, no
macro argument changes its meaning and nothing renders differently on screen,
so 0.2.2 combines with 0.2.0 and 0.2.1 in one suite. Consumers re-vendor the
wheel and update `kit.lock` and `uv.lock`; CI stacks use the issuer image
`papaia-kit-test-issuer:0.2.2`. A module that renders the shell itself follows
the changed accessible name of `contract/shell/shell.md` section 4.

### Fixed

- Shell brand link: the accessible name starts with the visible text of the
  link, installation name and suffix (`Musterfirma Testinstallation,
  Übersicht` instead of `Musterfirma, Übersicht`), WCAG 2.5.3 label in name.
  Without a suffix it stays `<installation>, Übersicht`. The axe rule
  `label-content-name-mismatch` reported the brand on every page of every
  module (KIT-023); the browser tests no longer list it as a known defect.

## [0.2.1] - 2026-11-23

Fixes of the 0.2.0 patterns found on the first module pages built from them,
two more design checks and a fifth composed reference page. No variable is
added or changes its value; no macro argument changes its meaning. The
patterns now render as 0.2.0 specified them, so 0.2.1 combines with 0.2.0 in
one suite. Consumers re-vendor the wheel and update `kit.lock` and
`uv.lock`; CI stacks use the issuer image `papaia-kit-test-issuer:0.2.1`.

### Fixed

- Description list `pk-dl`: the list's own width decides its columns
  (container query, term and value side by side from 32rem, term above value
  below), no longer the viewport. In a card of a three-column grid the fixed
  14rem term column left the value a few characters wide, one word per line.
- Card `pk-card` in state `unavailable`: the state sentence comes right after
  the head, before the body, so the consequence that follows reads after the
  state, as on a tile without access.
- Welcome target `welcome_target`: the block has the head of a section
  (`pk-section-head`, new optional argument `count`) and no permanent
  outline; its heading carries the secondary bar of the welcome card, and the
  focus ring shows on keyboard focus only.
- Shell: from 1024px the first column carries the sidebar surface and border
  down to the end of the page; the sticky sidebar ended after one screen
  height on long pages.

### Added

- Design checks of `pk-conform --design`: `narrow-text` (a box of wrapping
  text narrower than 120 px in a parent wider than 400 px, or over three
  lines and more) and `outline` (an outline on an element without focus).
- Composed reference page `data` (`contract/examples/pages/data.{de,en}.html`):
  module cards in a grid with one description list per category and whole
  sentences as values, one module unreachable; part of the browser design
  run and of the page images.

## [0.2.0] - 2026-11-22

Release of the design layer: a base layer for plain content elements and
form controls, layout primitives, cards, tiles, list rows, badges,
description lists, the actions menu, the welcome pattern, state visuals with
symbols and tinted surfaces, the Jinja2 macros of every pattern and
component, the extended specimen page, the composed reference pages and the
design checks. It also ships everything added since 0.1.5 (0.1.6 included).
New variables, patterns and macros make it a minor version; no existing
variable changes its value. Consumers re-vendor the wheel from the release
registry and update `kit.lock` and `uv.lock` (see "Releases and pinning" in
the README); CI stacks use the issuer image `papaia-kit-test-issuer:0.2.0`.

### Compatibility

- visual against every 0.1.x release: the base layer and the changed button,
  field, message and shell states render plain elements differently. A suite
  bill of materials must not combine 0.1.x and 0.2.0; `pk-check bom` refuses
  it (compatibility matrix `contract/versions.yaml`).

### Added

- Kit versions of a suite (interface spec 3.6, UXB-P13): compatibility matrix
  `contract/versions.yaml` (`papaia.kit-versions/1`, every release with its
  `visual` flag) and `pk-check bom FILE` (also `papaia-kit bom check FILE`)
  for a bill of materials `papaia.kit-bom/1` (`contract/kit-bom.schema.json`,
  example `contract/examples/kit-bom.yaml`). It refuses kit versions of
  different major versions, versions the matrix does not know, and versions
  with a `visual` release after the lower and up to the higher one; exit 0
  allowed, 1 refused or malformed, 2 file not readable.
- Design checks `pk-conform --design --page PATH …` for any page of a module
  (interface spec 3.8, UXB-P12; PLT-83, PLT-75): no text in a font outside the
  kit's, vertical gaps between siblings in `#pk-main` only in multiples of
  0.25rem, no two interactive elements closer than 8 px, at most one primary
  button in `page-header`, paragraph lines of at most 80 characters, no
  horizontal scroll at 320 px, and the axe run without critical or serious
  findings, both themes, at 1440 × 900 and 390 × 844. Review list for module
  pull requests in `contract/design-review.md`.
- Composed reference pages `contract/examples/pages/{overview,settings,list,state}.{de,en}.html`,
  rendered from the macros with the test branding and synthetic data;
  `papaia-kit specimen page --page <name>` prints one, `papaia-kit specimen
  pages [--check]` writes or checks the files.
- Specimen page `/_kit/specimen` extended: base elements, layout, cards,
  tiles in three states, list rows, badges, count, description list, actions
  menu open, toast with undo, alerts, skeleton, confirmation and destructive
  dialog drawn open, welcome, ghost, small and symbol-only buttons, and every
  control type in the states rest, hover, focus, disabled and invalid.
  `contract/specimen.yaml` knows the states `hover` and `invalid` and
  selectors inside the hook of another element; expected values regenerated.
- Whole-page reference images of the specimen and the composed pages at
  1440 × 900 and 390 × 844, both themes, German, under
  `refimg/<playwright>/<platform>/pages/` (kit release only); `make shots`
  renders them into the untracked folder `shots/` for a local review.
- `make check`: every generated contract file is current (specimen and base
  expected values, composed pages); part of `make lint`.
- Macros: `menu(…, open=true)` for reference pages, `state_page(…,
  heading=false)` inside the shell, whose page header carries the `h1`.

- Jinja2 macros of the patterns and components (interface spec 3.1, 3.5, 3.7;
  PLT-76, PLT-75, PLT-83): `papaia_kit/ui/templates/pk/components.html` with
  `button`, `icon`, `form`, `field` (text, email, search, number, date, time,
  select, textarea, checkbox, radio, checkbox and radio groups in a fieldset
  with legend), `form_actions`, `error_summary`, `discard_dialog`, `table`,
  `section`, `card`, `tiles`/`tile`, `list`/`list_row`, `badge`, `count`,
  `dl`, `menu`, `alert`, `toast`/`toasts`, `empty`, `loading`,
  `error_message` (pattern 8 from a kit code or a module's code text),
  `state_page`, `confirm_dialog`, `receipt`, `destructive_dialog`, `welcome`,
  `welcome_target`, `welcome_restart`, `datetime`, `number`, `stack`,
  `cluster`, `grid` and `lead`. Every value is escaped, an unknown argument
  raises, a value outside the contract raises `papaia_kit.ui.MacroError`, no
  macro writes a script, style or event handler, fixed texts come from
  `contract/messages` in the page language (`pk_lang`). Golden test against
  every state of `contract/patterns/examples` in German and English.
- `papaia_kit.ui.extend_environment(env, sprite=…)` adds the kit loader and
  the macro helpers (`pk_ui`, `pk_text`) to a module's Jinja2 environment.
- TypeScript: class constants `classes` and type `PkClass` of `@papaia/kit`,
  generated from `tokens/patterns.css` by `tools/ts_classes.py` (`make
  tokens`; `make check-tokens` fails when they are not current).
- `contract/patterns/README.md`, section "Macros": pattern → macro → class.
- Components (interface spec 2.1, 2.6, 3.5, patterns 1 and 9; PLT-76, PLT-71,
  PLT-75; RE-44, UXA-P13): list rows `ul.pk-list` / `li.pk-list-row` (symbol,
  primary line, meta line with pattern 9 dates, trailing badge or one action;
  `data-pk-linked` with one stretched link and one tab stop;
  `data-pk-density="compact|comfortable"`); badge `.pk-badge` with
  `data-pk-tone="neutral|info|success|warning|error"` on the subtle surfaces;
  count `.pk-count` (tabular figures, hidden words `count_open` "<n> offen" /
  "<n> open"); description list `dl.pk-dl` (two columns from 640px); actions
  menu `details.pk-menu` "Weitere Aktionen" / "More actions" (ghost summary
  with the `ellipsis` symbol, raised panel, links and buttons in forms,
  `data-pk-destructive` in the error colour, works without script); welcome
  `section.pk-welcome` (progress, title, sentence, "Weiter" and "Überspringen"
  as forms, `data-pk-welcome-target` with a 2px `secondary` outline). Examples
  `contract/patterns/examples/{list,badge,dl,menu,welcome}.{de,en}.html`, new
  message file `contract/messages/welcome.{de,en}.yaml` (progress, buttons,
  the three steps of the landing page, "Begrüßung erneut zeigen" / "Show the
  welcome again"); text keys `welcome.*` in `patterns.yaml`.
- Checker (`papaia_kit.ui.patterns.check_example`, `name_problems`): a badge
  without text or with an unknown tone and an actions menu whose summary has
  no name are reported.
- Shell input `page.more_actions` (at most 8 links or form posts with
  `pk_csrf`, optionally `destructive`): the page header renders them in the
  menu "Weitere Aktionen" beside the one primary action. The reference input
  `rs-anna-de-light` uses it, so `contract/shell/expected/rs-anna-de-light.html`
  changes (visual change of the reference page header).
- `shell.js` gives `details.pk-menu` the menu keys of the switcher and the
  account menu: Escape closes with the focus back on the summary, arrow keys,
  Home and End move, a click outside or leaving focus closes.
- Contrast pair `text-muted` on `surface-hover` (meta line of a hovered row).
- Components (interface spec 2.6, 3.5; modul-me MF-06; PLT-71, PLT-76,
  PLT-75, PLT-24): layout primitives `.pk-stack` (`data-pk-gap="sm|md|lg"`),
  `.pk-cluster`, `.pk-grid` (`data-pk-min="sm|md|lg"` = 12/16/22rem),
  `.pk-lead`; section head `.pk-section-head` (count, at most one action,
  description); card `.pk-card` with `.pk-card-head`, `.pk-card-body`,
  `.pk-card-foot`, `data-pk-linked` (one stretched link, one tab stop),
  `data-pk-state="unavailable"` and `data-pk-highlight`; module tiles
  `ul.pk-tiles` / `.pk-tile` with `data-pk-state="open|no_access|stopped"`
  (lock symbol, "Kein Zugang" and the contact sentence in `--pk-color-text`,
  no opacity). Markup contract under `components` in
  `contract/patterns/patterns.yaml` with examples
  `contract/patterns/examples/{layout,section,card,tile}.{de,en}.html`,
  `papaia_kit.ui.patterns.load_components()`, fixed texts `tile_example`
  ("Beispiel:" / "Example:") and `new_tab` ("(öffnet in neuem Tab)" /
  "(opens in new tab)") in `patterns.{de,en}.yaml`, fixture page
  `papaia-kit components page` and browser test
  `js/test-browser/components.browser.ts`.
- New variables (no existing variable changes its value): per theme
  `--pk-shadow-sm` and `--pk-shadow-md` in the token file (group `shadow`), and
  the derived colour `--pk-color-surface-sunken` (page ground one OKLCH step of
  0.03 away from the raised surface; light `#e9ebed`, dark `#0a0c0d`), with
  eight new pairs in `tokens/contrast-pairs.yaml`.
- Base layer `pk.base` (`visual`; interface spec 3.1, 3.2, 3.5, 5; PLT-24, PLT-83,
  PLT-75): `ui/base.css`, shipped as `dist/css/base.css` and as the second
  layer of `dist/css/papaia-kit.css` (layer order now
  `pk.tokens, pk.base, pk.shell, pk.patterns`), scoped to
  `.pk-body #pk-main` and `dialog.pk-dialog`. Plain headings, paragraphs,
  lists, links, fieldsets, labels and form controls without a wrapper get the
  kit's typography, flow spacing and `.pk-field` look (`contract/base.md`,
  `contract/base.yaml`, generated `contract/base-expected.<theme>.json`,
  `papaia-kit base expected|page`, fixture page and browser test
  `js/test-browser/base.browser.ts`, `js/src/conform/base.ts`).
- New variables (no existing variable changes its value): `--pk-measure`
  (72ch), `--pk-field-max` (32rem), `--pk-field-max-wide` (40rem) in the token
  file (groups `measure` and `field`); per theme the derived state colours
  `--pk-color-primary-hover`, `--pk-color-primary-active`,
  `--pk-color-error-hover`, `--pk-color-surface-hover`,
  `--pk-color-disabled-bg`, `--pk-color-disabled-fg` (OKLCH lightness step,
  written out as hex; light `#1b3f5e`, `#2c4f6f`, `#b0262b`, `#eeeeee`,
  `#e2e4e6`, `#636363`; dark `#155d95`, `#004c82`, `#da5758`, `#232528`,
  `#1b1d1f`, `#acacac`), listed in `tokens/contrast-pairs.yaml`.
- State visuals (KIT-049; interface spec 3.1, 3.5, 5; PLT-75, PLT-76, PLT-40):
  no state, tone or message is told apart by colour alone. Toast and new
  inline alert `.pk-alert` (`data-pk-tone`) show the symbol of their tone,
  the text, an optional undo button and a close button "Meldung schließen" /
  "Close message" (`data-pk-dismiss`, handled by `shell.js`); tinted surface,
  4 px accent bar at the start, toast with `--pk-shadow-md`, at most 28rem
  wide, entering and leaving in `--pk-duration-base`. Error message with the
  `circle-x` symbol and a small ghost copy button; empty state with a symbol
  (`inbox`) and a compact variant `data-pk-compact`; loading state with the
  turning `loader` symbol (`data-pk-spin`) and skeleton blocks
  `.pk-skeleton`; small buttons `data-pk-size="sm"` (2rem) and symbol-only
  buttons `data-pk-icon-only` (accessible name required); symbol sizes
  `.pk-icon[data-pk-size="sm|md|lg"]`. Under reduced motion nothing moves.
- Pattern checker: `symbols` in `contract/patterns/patterns.yaml` and
  `papaia_kit.ui.patterns.symbol_problems` fail a toast, alert, error, empty
  or loading block without a hidden symbol (`aria-hidden="true"`), with the
  wrong symbol or without text, and a symbol-only button without a name. New
  example states `loading.skeleton` and `error.unavailable` (inline alert).
- Fixed text `close_message` in `contract/messages/patterns.{de,en}.yaml`.
- Symbols from Lucide (`lucide-static` 1.69.0, ISC): `circle-check`,
  `circle-x`, `plus`, `pencil`, `trash-2`, `search`, `chevron-right`,
  `arrow-up`, `arrow-down`, `arrow-right`, `calendar`, `clock`, `bell`,
  `user`, `inbox`, `loader`, `refresh-cw`, `download`, `eye`, `ellipsis`
  (`pk-icon-<name>`); generated `dist/icons/NOTICE.txt` names every symbol
  with release, rights holder and license.
- New variables (no existing variable changes its value): per theme
  `--pk-color-info-subtle`, `--pk-color-success-subtle`,
  `--pk-color-warning-subtle`, `--pk-color-error-subtle` (state colour mixed
  into `surface-raised`, 10 % light, 16 % dark; light `#e8f1f5`, `#e7f1ed`,
  `#f3efe8`, `#f9ecec`; dark `#1f2f3b`, `#1f352e`, `#373021`, `#3a2628`) and
  `--pk-shadow-md`; 32 new contrast pairs (106 in all, all pass).

### Fixed

- `code`, `kbd`, `samp` and `pre` in the content area use `--pk-font-mono`
  instead of the browser's monospace (found by the extended specimen).
- Checkboxes and radios inside `.pk-field` no longer get the size and padding
  of text controls, so they stay on the text line of their label; choices of
  one group stand 0.5rem apart (found by the design checks).
- `.pk-table-scroll` is the containing block of the hidden texts of its table,
  so they no longer widen the page at 320 px (found by the design checks).

### Changed

- Pattern examples: every symbol names itself (`data-pk-symbol`) as in the
  component examples, and every form posting to the module carries the hidden
  field `pk_csrf` (forms, dialogs of patterns 4 and 5, undo forms).
- `papaia_kit.ui.messages.text`: file, language and key are positional only,
  so the placeholder `{name}` of `type_name` can be filled.
- visual: toasts, the notice zone of the shell and the error message use the
  tinted state surfaces instead of a coloured border on `surface-raised`
  (notice zone: instead of a filled state colour); the empty state's
  sentence is drawn in `--pk-color-text`; `#pk-toasts` is 28rem wide from
  1024 px on and keeps 0.5rem between messages (`specimen.yaml` elements
  `toast-*`, `empty`, `error` updated).
- `settle()` of the conformance tools no longer waits for endless animations.
- visual: buttons have hover, pressed and disabled states in all four
  variants; disabled is drawn with `--pk-color-disabled-bg`/`-fg` instead of
  `opacity: 0.6` (`specimen.yaml` element `button-primary-disabled` updated).
  `<a class="pk-btn">` and `<button class="pk-btn">` render the same box
  (box sizing, margin, font reset); adjacent buttons keep 0.5rem apart;
  `.pk-form-actions`, `.pk-dialog-actions` and `.pk-actions` wrap.
- visual: `.pk-field` controls get hover, focus and disabled borders.
- visual (shell): the menu button label stays on one line; `h1`, breadcrumb
  and navigation rows hyphenate before breaking anywhere; the page heading
  moves under the menu button where it would get less than 15rem; an empty
  `.pk-actions` takes no space.

## [0.1.6] - 2026-11-22

Release for the Flow console: preference-aware rendering of the shell, the
edge pages and the UI conformance checks; the release also ships everything
added since 0.1.5.

### Added

- Preferences: `papaia_kit.ui.prefs` reads language, appearance and time
  zone from `prefs` (`GET /api/v1/preferences/me`) into the session at login,
  reloads them before rendering when the `pk_ui` etag changed, and gives
  `lang`, `data-theme` and the time zone for the first HTML byte (`browser`
  from `Accept-Language`, default German; claims `locale`/`zoneinfo` are not
  read). The write path `write_preferences()` sends `PUT` with `If-Match`,
  sets `pk_ui` and writes one `papaia.audit/1` row with field names only;
  `appearance_change()`, `language_change()`, `welcome_change()` (own
  surface only) and `return_target()` serve the forms `/_kit/appearance` and
  `/_kit/language`.

- Edge pages, mail and login theme (interface spec 2.3, 2.4, 3.5, 7):
  `dist/proxy/{404,503}.{de,en}.html` and `dist/signed-out.{de,en}.html`
  (self-contained, embedded kit values, slots for name, logo and My area
  filled by `papaia_kit.ui.edge.fill_edge_page`, `csp_style_source` for the
  module's `style-src`); `dist/mail/notification.{html,txt}.j2` with
  `papaia_kit.ui.mail.render_notification` (sender name `<installation>`,
  subject `<kind>: <title>` with `Erinnerung`/`Aufgabe`, first line
  `Aus <module>`, module in the footer; Ä-32, RE-48); the login theme
  `dist/keycloak/papaia/login/` with `theme.properties` and
  `papaia-login.css`. Fixed texts in `contract/messages/{edge,mail}.*.yaml`,
  reference cases in `contract/edge/` and `contract/mail/`.

## [0.1.5] - 2026-11-22

Release for Mein Bereich: the shell pages consume the page list, the
addresses and the administration map; the release also ships everything
added since 0.1.4.

### Added

- Addresses and page list: `papaia_kit.ui.address` with `target_url()` and
  `delegation_url()`, built on `papaia_kit.catalog.resolve_from()`, for links
  with the return parameter `from` and the delegation targets `flow:delegation` and `assistant:delegation` with
  `return_to` (shared vectors `contract/vectors/from.json`); the page list
  schema `contract/pages.schema.json` (`papaia.pages-part/1`,
  `papaia.pages/1`), `papaia_kit.ui.pages` and `papaia-kit pages union|check`
  for the union of the module parts `ui/pages.yaml`; the administration map
  `contract/admin-map.yaml` and the dependent places `contract/depends-on.yaml`
  with `papaia_kit.ui.admin_map` (`contract/pages.md`).
- UI conformance (oberflaeche 3.5, 3.8, 5; PLT-83, PLT-25-A7, PLT-75):
  `contract/specimen.md` and `contract/specimen.yaml` (elements of
  `/_kit/specimen`, read properties, pinned Playwright 1.65.1 and axe-core
  4.14.1, viewports), generated `contract/specimen-expected.<theme>.json`
  (`papaia-kit specimen expected [--check]`, part of `make check-tokens`),
  the reference specimen content `papaia_kit.ui.specimen.specimen_body()` and
  document (`papaia-kit specimen page`). TypeScript: `pk-conform` (computed
  styles and tokens with the comparison rule, landmarks, zones, reflow at
  320 px, reference images with YIQ threshold 0.1 and at most 0.5 %
  differing pixels) and `pk-audit` (axe baseline with `a11y-known.yaml`);
  `make refimg TAG=…` makes the reference images of a kit release under
  `refimg/<playwright>/<platform>/<module>/`.
- Patterns (`visual`, new classes only): toast tones `info`, `warning`,
  `error`; `.pk-h2`, `.pk-h3`, `.pk-link`, `.pk-specimen-row`.

- Erasure: `ErasureJournal.retain()` is the retention run of the journal. It
  removes entries older than the oldest restore point plus 30 days and older
  than `--offsite-retention` (default 90 days) plus 30 days, only as a prefix
  by `seq`, never the newest entry of a file and never one line of an entry
  without the others. The cutoff is recorded at the target and in the local
  copy, so places that missed the run never deliver the removed entries
  again. Each run writes one `retention_run` row (`count`, `seq`,
  `delivered`, `renumbered`).
- TypeScript package `@papaia/kit`: catalog types and `readCatalog()` (checks
  `ui[]` strictly against `platform-services.v1`), `visibleModules()`,
  `linkState()` and `resolveFrom()`, tested with `node --test` against the
  shared vectors; `tests/test_ts_parity.py` compares the Python and the
  TypeScript output for every vector. `make test` runs both.
- Catalog: `resolve_from(catalog, from)` for the return path
  `<module>:<target>:<key>` with the shared vectors `contract/vectors/from.json`
  (foreign and malformed values are discarded; a stopped module resolves with
  `running` false for the locked link of interface spec 2.4, Python and
  TypeScript alike).
- `dist/js/theme-sync.js` (from `ui/theme-sync.js`) for React consoles:
  appearance switch without reload, fallback to the plain form post, `pk_ui`
  sync across hosts with the window event `pk:preferences`.
- Messages: the message schema of pattern 8 is enforced for every code text.
  `papaia_kit.errors.check_code_text()` validates one entry of
  `codes.{de,en}.yaml`: part 1 exactly one sentence, an optional consequence
  given only as an id of the closed list (free text and unknown ids are
  rejected), part 2 exactly one action, no other fields; the catalog loader
  applies it to every shipped code and checks that each consequence sentence
  is one sentence and that both languages list the same ids in the same order.
  `contract/messages/consequences.register.json` records the kit minor version
  of every consequence id (`check_consequence_register()`); `make release`
  refuses a tag that adds ids in a patch release or changes the ids of an
  earlier minor. Tests pin the 25 ids of the interface spec and that the
  aliases `STUDIO-REVIEW-001`, `FLOW-REVIEW-SELF` and `DATA-REVIEW-SELF`
  render character for character like `PK-REVIEW-SELF`.

## [0.1.4] - 2026-11-21

Release for the four-eyes setting (E-18): the core vendors it to publish
`approvals.four_eyes` in the catalog and to write `four_eyes_changed`, and the
modules vendor it to read the setting with `four_eyes_required` and
`review_decision`. Consumers re-vendor the wheel from the release registry
and update `kit.lock` and `uv.lock` (see "Releases and pinning" in the
README). A core in profile `kritis` that takes up this release must publish
`approvals.four_eyes: "on"`, or the catalog reader of the modules rejects
its catalog.

### Added

- Catalog: `approvals.four_eyes` (`on`/`off`, default `off`) in
  `papaia.platform-services/1`, the only four-eyes setting of the platform; a
  `kritis` catalog must state `on`. Helpers `four_eyes_setting(catalog)`,
  `four_eyes_required(catalog)` (`True` in `kritis`, with `on`, and for a
  missing or unchecked catalog) and `review_decision(catalog, submitter=…,
  approver=…)`, which refuses the submitter's own approval with
  `PK-REVIEW-SELF` while four eyes are on and otherwise returns the audit
  flag `selbstfreigabe: true` (`SELF_APPROVAL_FLAG`).
- Audit: event type `four_eyes_changed` with `four_eyes_old` and
  `four_eyes_new` in `detail`, also for a refused switch-off in `kritis`
  (result `denied`), and the `detail` flag `selbstfreigabe` (schema `audit.v1`
  1.4.0).

### Changed

- Catalog: `approvals.single_admin_exception` is removed; a catalog that
  carries it is invalid. `PK-REVIEW-SELF` and its module aliases are used only
  while four eyes are on.

## [0.1.3] - 2026-11-21

Release for servers that map the person to a backend user by name: the kit
test issuer issues `preferred_username` and the server suite passes it. It
also ships everything added since 0.1.2 (task items, delegation lifetime,
design tokens, the probe add-on, the `me-v2`, `handover` and `model` suites,
the module context assertion, the shell, patterns, fixed texts and formats).
Consumers re-vendor the wheel from the release registry and update `kit.lock`
and `uv.lock` (see "Releases and pinning" in the README); CI stacks use the
issuer image `papaia-kit-test-issuer:0.1.3`.

### Added

- Shell: markup contract `contract/shell/` (`shell.md` with zones and
  measures, input schema `papaia.shell-input/1`, reference inputs with the
  test branding, normalised expected outputs, `normalize.md`), the renderer
  `papaia_kit.ui.render_shell()` with the Jinja2 macro `pk/shell.html`, the
  normaliser `normalize_shell()`, the fixed texts
  `contract/messages/shell.{de,en}.yaml` and `papaia-kit shell
  render|normalize|expected`. The brand links to the overview of Mein Bereich
  (or `/` without `me`), the switcher lists `visible_modules()`, the account
  menu has exactly four top-level entries. `dist/css/shell.css` (layer
  `pk.shell` of `papaia-kit.css`) and the dependency-free `dist/js/shell.js`
  are generated from `ui/`. New runtime dependency: Jinja2.
- Patterns: the nine interaction patterns in `contract/patterns/`
  (description, states with mandatory elements and fixed text keys, example
  markup per state in German and English, timing with the undo window of
  15 s for patterns 4 and 5), `papaia_kit.ui.patterns.check_example`, and
  `dist/css/patterns.css` from `tokens/patterns.css` as layer `pk.patterns`
  of `papaia-kit.css` (kit variables only; no variable value changed).
- Fixed texts: `contract/messages/states.{de,en}.yaml` (not installed,
  stopped, no access, not found, session expired) and
  `contract/messages/patterns.{de,en}.yaml`; `papaia_kit.ui.messages` fills
  them, and `papaia-kit messages check` (target `check-messages`) runs the
  forbidden patterns over every message file of a directory and compares the
  languages.
- Formats: `contract/vectors/formats.json` with fixed date, time and number
  formats, the weekday per kind of time value (due, reminder, next run: yes;
  log, version, data state: no) and shared vectors; `papaia_kit.ui.formats`
  and the TypeScript functions `formatMoment`, `formatNumber`, `momentHtml`
  run them (`make test` now also runs the TypeScript tests).
- Test issuer: optional token request field `preferred_username` (persons
  only, refused for `kind: service`; 1 to 128 characters with the rule of
  `sub`) becomes the claim of that name. Without the field the token has no
  such claim, as before.
- Conformance: `papaia-kit conformance server --username NAME` puts
  `preferred_username` into every person token of the run (default: the value
  of `--subject`); a malformed name, or a malformed subject without
  `--username`, exits 2. `IssuerTokens.token` and `ServerTarget` take
  `username`.
- Tasks: schema `task-item.v1` (`papaia.task-item/1`) with the bodies of
  `GET /api/v1/me/tasks` and `/summary`, and `papaia_kit.tasks.collect()`,
  which reads Flow, Data and Studio with the person's exchanged token, merges,
  sorts and counts, and returns a hint line per unavailable source
  (`contract/tasks.md`).
- Catalog: optional block `delegations` (`idle_days`, `max_days`) in
  `papaia.platform-services/1` for the delegation lifetime of the
  installation; `Catalog.delegation_lifetime` returns the published values or
  the profile defaults (90 / 180 days, `kritis` 7 / 30), and
  `DelegationLifetime` computes expiry dates from them. The reader rejects a
  catalog whose `idle_days` is greater than `max_days`; the schema rejects
  values above 7 / 30 days in profile `kritis`. Two catalog reader vectors
  cover both cases. The `catalog-consumer` suite runs them against every
  module's reader: a reader that does not come from the kit must enforce
  `idle_days` ≤ `max_days` (after profile defaults) to pass the suite once
  the module takes up this release.
- Audit: event type `delegation_lifetime_changed` with the old and new
  values in `detail` (`idle_days_old`, `idle_days_new`, `max_days_old`,
  `max_days_new`, 1 to 365 days; schema `audit.v1` 1.3.0). An allowed change
  must carry all four.
- Design tokens: `tokens/papaia.tokens.json` (Design Tokens Format Module
  2025.10) with the values of the manager themes `fidonis-light` and
  `fidonis-dark` for both themes, plus `text-muted` and `nav-active-bg`;
  SHA-256 of every font file. `tokens/contrast-pairs.yaml` and
  `papaia-kit tokens contrast` check WCAG 2.1 contrast in both themes.
- `tools/build.py` (`make tokens`, `make check-tokens`) generates `dist/`
  reproducibly: `css/tokens.css`, `css/papaia-kit.css` (layer order
  `pk.tokens, pk.shell, pk.patterns`), the Tailwind/daisyUI preset, the fonts
  (Manrope, IBM Plex Sans, IBM Plex Mono), the icon sprite and the token
  stylesheet of the login theme, listed in `dist/SHA256SUMS`. Every media file
  is registered in `tokens/media.yaml` with source, license and checksum.
- `papaia_kit.tokens_dir()` and `papaia_kit.ui_dist_dir()`; the wheel ships
  `tokens/` and `dist/`.
- Conformance: suite `me-v2` (`papaia-kit conformance me-v2`) checks a
  running personal-area module API against its declaration (contract version
  2): `401`, read of all groups, `428`, `412` with the current ETag,
  idempotent repeat and `409` for a reused key, field errors `unknown_key` and
  `read_only`, `403 step_up_required` for a sign-in older than 300 s and the
  deletion receipt with its repeat; `--record` writes the provider recording
  (`suite: me-v2`).
- Conformance: suite `handover` (`papaia-kit conformance handover`) compares the
  digest (RFC 8785 canonical form) of the handover schema
  `papaia.data-handover/1` with pinned digests (`--pin`, `--pin-file`) and the
  entry of the bill of materials (`--bom`).
- Test issuer: token request field `auth_age` (persons only, 0 to 86400 s)
  puts `auth_time` that many seconds before `iat`; `IssuerTokens.token` takes
  `auth_age`.
- Assertion: module context assertion `X-Papaia-Module-Context`
  (`papaia_kit.assertion`): `ModuleContextSigner`, `ModuleContextVerifier`
  with a fixed check order and an atomic replay store
  (`ReplayCache.claim`, insert-if-absent; `LruReplayCache` refuses when full
  instead of dropping unexpired ids), `ContextGuard` with the server
  modes `off`, `log` and `enforce`, error code `PK-CONTEXT-001`, shared test
  vectors `testing/vectors/module-context.v1.json` and
  `papaia-kit assertion vectors --compare` for copies in other repositories.
- Probe add-on (`probe-addon/`, PLT-49): manifest with `exposes:` (tool
  server `probe.notes` with read, write and delete of a note, the standard
  operations and the event `probe.note.deleted`; personal-area entry
  `probe.me`), one personal setting, data classes and storage declared, and a
  small MCP server that uses the kit check chain and audit writer. It passes
  the manifest and the server suite; `python -m probe_mcp manifest --id <id>`
  writes the manifest under a fresh id, and `make probe-live` installs it in
  Docker, runs the server suite and checks that uninstalling leaves nothing
  behind.
- Kit test model (`testing/pruefmodell/`, image for test stacks only): a
  scripted chat completions service with the modes `normal`, `no_tools`,
  `no_json_schema`, `invalid_json`, `slow`, `status_429`, `budget`,
  `status_503` and `injection`, answer variants `a` and `b`, a control
  interface on its own port and a recording of every request without keys.
- Conformance: suite `model` (`papaia-kit conformance model RECORDING
  --manifest FILE`) checks every recorded model request against the
  declared model needs: gateway routes only, declared platform aliases only,
  only the allowed request features (M-03).

### Changed

- Conformance: the server suite sends `preferred_username` with every token
  request, so a `TokenSource` used with `ServerTarget` must accept the keyword
  `username`.
- Manifest: `delegation.max_idle_days` and `delegation.max_age_days` accept up
  to 365 days each (schema `exposes.v1` 1.2.0, before 30 and 180); examples
  declare 90 / 180. The declared values never set the lifetime in effect.

### Fixed

- Display name of the assistant module is "Assistant" in German and English.
  Glossary entry 45: `de.term` "Assistant", `de.plural` "Assistants";
  "Assistenz" and "Assistenzen" are replaced words, so the word check reports
  them; definitions of entries 1, 44, 45, 46 and 48 and the fixed module name
  use "Assistant" (role display "Assistant-Verwalter"). The catalog example,
  the catalog reader and visible-modules vectors and the me-contract examples
  carry the new title (entry `content_hash` values updated). Technical
  identifiers (`papaia-assist`, `assist-api`, `assist-gate`, audiences, roles,
  ids) are unchanged.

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
