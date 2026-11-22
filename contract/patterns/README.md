# Patterns

The nine interaction patterns and the components (layout primitives, section
head, card, module tile) every module renders the same way. Mandatory are
the element, its role, the ARIA attributes, the `data-pk-*` hooks and the fixed
texts. Recommended are the `pk-*` classes of `dist/css/patterns.css` (layer
`pk.patterns` of `papaia-kit.css`). Own classes and components are allowed when
the computed styles of the specimen page are the same and own values use only
`var(--pk-*)`.

| File | Content |
|---|---|
| `patterns.yaml` | States per pattern and per component, mandatory elements, fixed text keys, timing |
| `examples/<id>.<lang>.html` | Example markup of a pattern or component, one `<section data-pk-example="<state>">` per state |
| `../messages/patterns.{de,en}.yaml` | Fixed texts of the patterns |
| `../messages/states.{de,en}.yaml` | Fixed texts of the five states (missing, stopped, no access, not found, session expired) |
| `../messages/codes.{de,en}.yaml`, `../messages/consequences.{de,en}.yaml` | Pattern 8 texts per code and the closed list of consequence sentences |
| `../vectors/formats.json` | Pattern 9 formats, kinds of time value, shared test vectors |

`papaia_kit.ui.patterns.check_example` checks parsed markup against a state of
`patterns.yaml` (`load_patterns()` for the nine patterns, `load_components()`
for the components); `papaia_kit.ui.messages.text` fills a fixed text;
`papaia-kit messages check [--dir DIR]` runs the forbidden patterns
(`../forbidden-patterns.yaml`) over every message file of a directory, with
placeholders filled, and fails when the German and English files differ in
keys or placeholders.

## Symbols and surfaces

No state is told apart by colour alone. Every message block shows a symbol
`<svg class="pk-icon" aria-hidden="true" focusable="false"><use
href="…/sprite.svg#pk-icon-<symbol>"></use></svg>` and a text; `symbols` in
`patterns.yaml` is the rule the checker applies:

| Block | Symbol |
|---|---|
| `.pk-toast`, `.pk-alert` with `data-pk-tone` | `info` → `info`, `success` → `circle-check`, `warning` → `warning`, `error` → `circle-x` |
| `.pk-error` (pattern 8) | `circle-x` |
| `.pk-loading` (pattern 7) | `loader`, turning with `data-pk-spin` (still under reduced motion) |
| `.pk-empty` (pattern 6) | any; `inbox` by default, `data-pk-size="lg"` |

Toast markup: symbol, `<p class="pk-message-text">`, optional undo form
(`data-pk-size="sm"` ghost button "Rückgängig" / "Undo"), close button
`<button type="button" class="pk-btn" data-pk-variant="ghost"
data-pk-size="sm" data-pk-icon-only data-pk-dismiss aria-label="Meldung
schließen">` ("Close message", text `close_message`). The surface is
`--pk-color-<tone>-subtle` with a 4 px accent bar in the tone colour at the
start; a toast also has `--pk-shadow-md`, at most 28rem width and enters and
leaves in 0.2 s (none under reduced motion); `shell.js` removes a message
whose close button is pressed. The inline alert `.pk-alert` looks the same in
the flow of the page, for hint lines with `role="status"` such as
`states.stopped`; the shell's notice zone uses the same look. Symbol-only
buttons (`data-pk-icon-only`) need an `aria-label`; small buttons
(`data-pk-size="sm"`) are 2rem high, every target at least 24 × 24 px. Symbol
sizes: `.pk-icon[data-pk-size="sm|md|lg"]` (1, 1.25, 1.5rem).

`papaia_kit.ui.patterns.check_example` reports a block without symbol, with a
visible symbol (no `aria-hidden="true"`), with the wrong symbol or without
text, and a symbol-only button without name.

## Timing

One value per entry in all modules (`patterns.yaml`, `timing`):

| Entry | Value |
|---|---|
| Undo offer after a reversible write (patterns 4 and 5) | 15 s, equal to the validity of `undo_token`, and as long as pointer or focus is inside |
| Loading indicator appears after | 0.3 s |
| Second loading stage after | 10 s |
| Loading aborted with a pattern 8 message after | 30 s |
| Success toast stands at least | 6 s; error toasts stay until closed |

## Pattern 1: table

`<table>` with `<th scope="col">`; sorting through a `<button>` in the header
cell and `aria-sort` on the `th`; container `div.pk-table-scroll` with
`tabindex="0"` and a name. From 50 rows on, pages with the range
`table_range` ("1–50 von 120" / "1–50 of 120"). Row action in the last column,
one visible, the rest in a menu ("Weitere Aktionen" / "More actions");
multiple selection only with check boxes. Focus outlines inside scroll
containers are drawn inward (`outline-offset: -2px`). States: `default`, `paged`.

## Pattern 2: form

`<label for>` above the field; mandatory fields carry `required`,
`aria-required="true"` and "(Pflicht)" / "(required)" in the name; field
errors in a `<p id>` referenced by `aria-describedby`; error summary
`<div role="alert" tabindex="-1">` ("Prüfen Sie die markierten Angaben." /
"Check the marked details."), focused after a failed submit. Checks run on
leaving a field and on submit. Primary action bottom left, "Abbrechen" /
"Cancel" next to it. Unsaved changes on leaving: dialog "Änderungen
verwerfen?" / "Discard changes?" with focus on "Weiter bearbeiten" / "Keep
editing". States: `default`, `error`, `discard`.

## Pattern 3: write in the own module

Message in `role="status"`: "Gespeichert." / "Saved.". State: `default`.

## Pattern 4: write into an integration

Before writing, a `<dialog aria-labelledby aria-describedby>` names the three
details `data-pk-confirm="integration|function|object"` ("Anbindung",
"Funktion", "Objekt" / "Integration", "Function", "Object"); without
confirmation nothing is written. Afterwards the receipt "Ausgeführt am <Zeit>.
Kennung: <Korrelationskennung>" / "Carried out on <time>. Reference:
<correlation id>", whose reference is found in the audit. A reversible write
offers "Rückgängig" / "Undo" for the undo window (`data-pk-undo-ms="15000"`).
States: `dialog`, `receipt`, `undo`.

## Pattern 5: destructive action

`pk-btn` with `data-pk-variant="danger"`; `<dialog>` with default focus on
"Abbrechen" / "Cancel" (`autofocus`), so the Enter key deletes nothing. The
dialog names object and consequence: "„<Objekt>“ wird endgültig gelöscht." /
"“<object>” will be deleted permanently.", or "… wird gelöscht und kann
<Frist> wiederhergestellt werden." / "… will be deleted and can be restored
for <period>.". More than one object: the number ("<n> Einträge werden
endgültig gelöscht."), the affected people, groups, workflows or dashboards
("Betroffen: …" / "Affected: …") and typing the name ("Geben Sie zur
Bestätigung „<Name>“ ein.") or a fresh sign-in. After a reversible delete the
same undo offer as in pattern 4. Every write action of a module is classified
in its `ui/write-actions.yaml` as `umkehrbar`, `endgültig` or `wirkt auf
andere`. States: `final`, `restorable`, `many`, `undo`.

## Pattern 6: empty state

`<div class="pk-empty" data-pk-state="empty">` with a symbol (`inbox` by
default), one sentence saying what appears here (in `--pk-color-text`) and at
most one action as a secondary button. The sentence belongs to the module.
Inside cards `data-pk-compact` gives less space and a smaller symbol. State:
`default`.

## Pattern 7: loading

`<div data-pk-state="loading" aria-busy="true">`, shown only after 0.3 s:
the turning `loader` symbol next to "Wird geladen …" / "Loading …". Lists and
cards may show skeleton blocks `<span class="pk-skeleton" aria-hidden="true">`
(`data-pk-shape="card"` for a card) with the text for screen readers. After 10 s "Das dauert länger als üblich." /
"This is taking longer than usual."; after 30 s the load is aborted with a
pattern 8 message, for example "Die Daten konnten nicht geladen werden. Es
wurde nichts geändert." / "The data could not be loaded. Nothing was
changed.", and "Erneut versuchen" / "Try again". States: `loading`, `slow`,
`skeleton`, `failed`.

## Pattern 8: error message

`<div class="pk-error" role="alert">` with three children
`data-pk-part="what|todo|id"` in this order: (1) what happened, one sentence,
followed where the person entered or triggered something by the consequence
sentence `<span data-pk-part="consequence">` from the closed list (referred to
by id in `codes.{de,en}.yaml`; free consequence text is rejected; the list
grows only with a kit minor version, see `consequences.register.json`); (2)
what to do, exactly one action; (3) "Kennung: <Korrelationskennung>" / "Reference:
<correlation id>" with a small ghost copy button ("Kennung kopieren" / "Copy
reference"). The block starts with the `circle-x` symbol on the subtle error
surface.
Parts 1 and 2 never match a forbidden pattern. The state pages "Kein Zugang" /
"No access" (HTTP 403) and "Nicht gefunden oder nicht erlaubt" / "Not found or
not permitted" (HTTP 404) inside the frame use the texts of
`states.{de,en}.yaml` and the same reference line. States: `default`,
`unavailable` (inline alert with `states.stopped`), `no_access`, `not_found`.

## Pattern 9: date, time, number

`<time datetime="2026-03-07T14:05:00+01:00">`; German "07.03.2026", "14:05",
"1.234.567,5"; English "7 Mar 2026", "14:05", "1,234,567.5". The date never
contains a weekday. `formats.json` decides per kind of time value whether a
weekday stands as its own element `<span data-pk-weekday>` before the
`<time>`: with weekday for due dates, reminders and the next scheduled run;
never for log entries, versions and the data state. Form: "Sa., 07.03.2026,
14:05" / "Sat 7 Mar 2026, 14:05". The server formats in the time zone of the
person (`time_zone` from `prefs`). Relative times only with the absolute time
as `title` or second line; exports in ISO 8601 with offset. Formats are fixed
patterns with the kit's own month list, not locale data (English "Sep", never
"Sept"); Python (`papaia_kit.ui.formats`) and TypeScript (`@papaia/kit`) run
the same vectors. Numbers use `<data value="1234567.5">`. States:
`with_weekday`, `without_weekday`, `number`.

```python
from papaia_kit.ui.formats import format_moment, format_number, moment_html

moment = format_moment(due_at, kind="due", lang="de", time_zone="Europe/Berlin")
moment.text  # "Sa., 07.03.2026, 14:05"
moment_html(
    moment
)  # '<span data-pk-weekday>Sa.</span>, <time datetime="…">07.03.2026, 14:05</time>'
format_number("1234567.5", "en")  # "1,234,567.5"
```

## Components

Building blocks that are not one of the nine numbered patterns, described in
`patterns.yaml` under `components` in the same form (states, mandatory
elements, fixed texts) and with examples per language. The recommended classes
are in `dist/css/patterns.css`; their children lose the flow margins of the
base layer. Symbols are `<svg class="pk-icon" aria-hidden="true"
focusable="false" data-pk-symbol="<name>">`; the examples write the reference
as a fragment (`<use href="#pk-icon-lock">`), a module points it at its copy of
`icons/sprite.svg`. A state is never told by colour alone: it always has a
symbol and words. `papaia-kit components page [--lang] [--theme]` prints every
example inside the shell (fixture of `js/test-browser/components.browser.ts`).

## Component: layout

| Class | Behaviour |
|---|---|
| `.pk-stack` | Vertical, `data-pk-gap="sm|md|lg"` = 0.5, 1, 2rem (`md` without the attribute) |
| `.pk-cluster` | Wrapping row, gap 0.5rem, centred on the cross axis |
| `.pk-grid` | As many columns as fit, each at least `data-pk-min="sm|md|lg"` = 12, 16, 22rem (`md` without the attribute), gap 1rem, never wider than its container |
| `.pk-lead` | Intro paragraph: `--pk-text-lg`, `text-muted`, at most `--pk-measure` |

States: `stack`, `cluster`, `grid`, `lead`.

## Component: section

`<section aria-labelledby>` with `div.pk-section-head`: the `h2` (with `id`) on
the left; on the right optionally a count `span.pk-section-count` with
`<data value>` and at most one action (`.pk-btn`); optionally a description
`p.pk-section-description` below in `text-muted`. Below 640px the parts stack.
On the landing page each section has one `h2` (UXB-P16). States: `default`
(count and action), `described`.

## Component: card

`.pk-card` on `<article>` or `<section>` with `aria-labelledby`: raised
surface, 1px border, `--pk-radius-box`, padding 1.25rem (1rem below 640px).
Parts: `div.pk-card-head` (title `h3` and one trailing action, on one baseline
from 640px, stacked below), `div.pk-card-body` (for example one summary
sentence), `p.pk-card-foot` (meta line, 0.875rem, `text-muted`). A card that is
one link (`data-pk-linked`) holds exactly one real `<a class="pk-card-link">`
in its title whose hit area covers the card: one tab stop, no other control.
`data-pk-state="unavailable"`: dashed border on `--pk-color-surface-sunken`,
`p.pk-card-status` with the warning symbol and the fixed sentence of
`states.{de,en}.yaml` (`stopped.text`). `data-pk-highlight` with
`tabindex="-1"`: 2px `secondary` border for the target card of an address such
as `/reminders/{id}`, which the page focuses. States: `default`, `linked`,
`unavailable`, `highlight`.

## Component: tile

Module tiles of the landing page (interface spec 2.6, PLT-58): `ul.pk-tiles`
(at most three columns, at least 18rem each, one column on narrow screens),
one `li.pk-tile` per module with `data-pk-state="open|no_access|stopped"`.

- `open`: symbol `span.pk-tile-symbol` (2.5rem on `nav-active-bg`), display
  name `h3.pk-tile-name` (brand font, 600, `--pk-text-lg`) holding the one
  link `a.pk-tile-link` whose hit area covers the tile, purpose
  `p.pk-tile-purpose` (one sentence of at most 15 words), example
  `p.pk-tile-example` led by `<span data-pk-label="example">` "Beispiel:" /
  "Example:", and `span.pk-tile-go` with the symbol `go` (the arrow). A link
  that opens a new tab has `target="_blank" rel="noopener noreferrer"`, the
  hint `span.pk-tile-hint` "(öffnet in neuem Tab)" / "(opens in new tab)"
  inside the link and the symbol `external-link`. Hovering raises the border
  colour and adds `--pk-shadow-sm`. Name, purpose and example come from the
  platform catalogue (`ui[].summary`, `ui[].example`), never from the module.
- `no_access`: an installed module the person cannot open. No link; dashed
  border on `--pk-color-surface-sunken`; `p.pk-tile-status` with the lock
  symbol and "Kein Zugang" / "No access" (`states.no_access.title`), then the
  sentence "Zugang erhalten Sie über <Ansprechstelle>." / "You can get access
  through <contact point>." (`states.no_access.todo`, contact point from
  `branding.contact`). Every text in `--pk-color-text`, no `opacity`.
- `stopped`: no link; `p.pk-tile-status` with the warning symbol and the
  sentence `states.stopped.text` ("<Modul> ist gerade nicht erreichbar.").
