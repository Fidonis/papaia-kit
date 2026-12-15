# Shell markup contract

Every module delivers its HTML documents from its own server with the same
frame: brand, module switcher, navigation, an optional module panel, footer
with account menu, page header. This file is the normative text; `expected/` holds the reference
outputs, `inputs/` the reference inputs, `normalize.md` the comparison rules.

Python modules render the frame with `papaia_kit.ui.render_shell()` or with the
Jinja2 macro `shell` from `pk/shell.html` (`papaia_kit.ui.shell.kit_loader()`).
A module that renders it itself (the manager) must produce the same normalised
output for every reference input.

## 1 Input

`input.schema.json` (`papaia.shell-input/1`) defines the input. Unknown fields
are rejected, every text has a length limit, every link is an own path (never
`//…`, never a backslash) or an `https://` address. The embedded catalog is
checked by the catalog reader (schema and content hashes) before anything is
rendered. Further checks:

- `page.back.module` names a module of the catalog, and `page.back.href` lies
  below that module's `public_url` (no redirect to another host).
- `nav.groups[].items[].module` names a module of the catalog.
- Without a catalog, or with a catalog without `branding`, the input carries
  `branding` itself.

The shell is display only. Whether a module is listed grants or withholds
nothing; every module checks rights server-side on every request.

## 2 Document

```html
<!doctype html>
<html lang="{locale}" data-theme="{light|dark}">          <!-- no data-theme for system -->
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="papaia-kit" content="{kit version}">
  <title>{page} – {module} – {installation}</title>
  <link rel="stylesheet" href="/_kit/{kit version}/css/papaia-kit.css">
  <script src="/_kit/{kit version}/js/shell.js" defer></script>
  <script src="/_kit/{kit version}/js/theme-sync.js" defer></script>   <!-- assets.theme_sync -->
  <script src="/_kit/{kit version}/js/side-panel.js" defer></script>   <!-- assets.side_panel -->
  <link rel="stylesheet" href="{assets.styles[]}">                     <!-- own paths -->
  <script type="module" src="{assets.scripts[]}"></script>
</head>
<body class="pk-body">
  <a class="pk-skip" href="#pk-main">…</a>
  <div class="pk-shell" data-pk-sidebar="{pinned|collapsed}">
    <aside id="pk-sidebar" class="pk-sidebar">
      brand · switcher · nav · panel (optional) · footer · <a class="pk-drawer-close" href="#pk-main">
    </aside>
    <div class="pk-content">
      page-header · notice (optional) · <main id="pk-main" tabindex="-1"> · <div id="pk-toasts">
    </div>
  </div>
</body>
</html>
```

- The module's own stylesheets and scripts (the build of a React console) come
  from the input `assets`: at most four each, paths on the module's own host
  without query or fragment, written after the kit's; `theme_sync` adds the
  kit's `theme-sync.js`, `side_panel` the kit's `side-panel.js` (section 9).
  There is no other slot in the head.
- No inline script and no inline style (CSP `script-src` without
  `unsafe-inline`). Symbols come from `/_kit/{kit version}/icons/sprite.svg`.
- The zones `brand`, `switcher`, `nav`, `footer`, `page-header` occur exactly
  once and in this order (`data-pk-zone`); `panel` stands between `nav` and
  `footer` only when the input carries a `panel` (section 12); `notice` follows
  `page-header` only when the catalog has `platform_notices`. There is exactly one `main` and one
  `h1`. The skip link is the first focusable element.
- `<title>` is `<page> – <module> – <installation>` with an en dash and
  spaces.

## 3 Zones and measures

Measures are those of the manager (interface spec 2.1); all values come from
`tokens.css`. Breakpoint 1024 px.

| Zone | Markup | Measures |
|---|---|---|
| `brand` | `div.pk-brand` › `a[href][aria-label="<installation> <suffix>, Übersicht"]` › `img.pk-brand-logo[src="/_kit/brand/logo?v=<sha256>"][alt=""]` (only with `logo_sha256`), `span.pk-brand-name`, `span.pk-brand-suffix` | padding 1.25 rem; border bottom 1 px `border`; logo height 2 rem; name Manrope 800 1 rem; suffix 0.75 rem `text-muted`, no opacity on text |
| `switcher` | with catalog: `details.pk-switcher` › `summary[aria-label="Modul wechseln, aktuell: <module>"]` (symbol, name, chevron) and `ul` › `li` › `a`; without catalog: `div.pk-switcher` with symbol and name only | container padding 0.5 rem × 0.75 rem, border bottom 1 px; button width 14.5 rem (232 px), min height 2.5 rem, padding 0.625 rem × 0.75 rem, radius `--pk-radius-btn`; the list opens in the flow below the button and pushes `nav` down, in the 64 px rail as an overlay to its right |
| `nav` | `nav.pk-nav[aria-label="<module>"]` › `ul` with the fixed first row „Übersicht“ (`/`), then per group `h2#pk-nav-g<n>.pk-nav-group` and `ul[aria-labelledby="pk-nav-g<n>"]` | padding 1 rem × 0.75 rem, row gap 0.125 rem; row padding 0.625 rem × 0.75 rem, radius 0.5 rem, 0.875 rem / 1.25 rem, 500; current row `aria-current="page"`, `nav-active-bg`, `secondary`, 600; group heading 0.75 rem, uppercase, `text-muted` |
| `panel` | only with `panel` in the input (section 12): `section.pk-panel[aria-labelledby=pk-panel-title]` › `div.pk-panel-head` (`h2#pk-panel-title.pk-panel-title` with symbol and label, optional `a.pk-btn.pk-panel-more[data-pk-variant=ghost][data-pk-size=sm]`), `div.pk-panel-body[data-pk-panel-body]` › per group `h3#pk-panel-g<n>.pk-nav-group` and `ul[aria-labelledby="pk-panel-g<n>"]` › `li.pk-panel-row` (`a`, optional `details.pk-menu`) | border top 1 px, padding 0 × 0.75 rem 0.75 rem, at least 12 rem high; title row as a `nav` row, 600; rows as `nav` rows; only the body scrolls, brand, switcher and `nav` stay at the top and the footer at the bottom (on a short screen the whole sidebar scrolls) |
| `footer` | `div.pk-footer` › `form[action=/_kit/sidebar]`, `form[action=/_kit/appearance]`, `details.pk-account`, optional `p.pk-version` › `span.pk-label` (section 13) | border top 1 px, padding 0.75 rem; rows as `nav`; the version line 0.75 rem `text-muted`, hidden in the 64 px rail |
| `page-header` | `header.pk-page-header` › `div.pk-page-header-inner` › `a.pk-menu-button[href="#pk-sidebar"][aria-controls=pk-sidebar]`, `div.pk-page-heading` (`nav.pk-breadcrumb[aria-label=Brotkrume]` › `ol`, `h1`), `div.pk-actions` | padding 1.25 rem × 2 rem (below 1024 px: 1 rem); border bottom 1 px; `surface-raised`; inner row at most 1680 px minus the padding of `main`, centred, so that it starts and ends with the content of `main`; sticky only from 1024 px width and 600 px height; `h1` Manrope 700 1.5 rem / 2 rem; at most one `a.pk-btn[data-pk-variant=primary]` (`page.primary_action`); every further action in the menu `details.pk-menu` „Weitere Aktionen“ / “More actions” (`page.more_actions`, at most 8: links, or with `post` buttons in forms with `pk_csrf`; `destructive` in the error colour; component `menu` of `contract/patterns/`) |
| `notice` | `div.pk-notice[role=status]` › `p[data-pk-level=info|warning]` (symbol, text from `platform_notices[].text`) | padding as `main`; at most 1680 px, centred like `main`; look of the inline alert `.pk-alert`: `--pk-color-<level>-subtle`, accent bar and symbol in the level colour |
| content | `main#pk-main[tabindex=-1]` | padding 1.5 rem × 2 rem (below 1024 px: 1 rem); at most 1680 px including the padding, centred in the space beside the sidebar; page ground `surface-page` |
| toasts | `div#pk-toasts` › `div[role=status]`, `div[role=alert]` | fixed, right 1 rem, top below the page header + 1 rem, 28 rem wide; below 1024 px at the bottom, full width minus 2 rem; 0.5 rem between toasts (`contract/patterns/README.md`, symbols and surfaces); `shell.js` removes a toast or alert whose `[data-pk-dismiss]` button is pressed |

Long texts break (`overflow-wrap: anywhere`); nothing is cut off with an
ellipsis.

## 4 Brand (Ä-30)

The brand links to the start page of the current module, `/` of the own
module, with the accessible name
`<installation> <suffix>, Übersicht` (English: `<installation> <suffix>,
overview`; without a suffix `<installation>, Übersicht`). The accessible name
starts with the visible text of the link, name and suffix (WCAG 2.5.3, label in
name). Mein Bereich stays one step away in the account menu. The first `nav`
row of every module is
„Übersicht“ (overview of the module).

## 5 Switcher (PLT-25-A1…A3, Ä-51)

- The entries are exactly `visible_modules(catalog, roles)` in that order
  (shared vectors `contract/vectors/visible_modules.json`): running modules
  whose `visible_for_roles` is empty or shares a role with the person, sorted
  by `order`, then `id`. Display names come only from `ui[].title` of the
  catalog; the shell has no module name of its own.
- The current module carries `aria-current="page"`, `nav-active-bg` **and**
  the check symbol (`svg[data-pk-current-mark]`), never colour alone.
- An entry with `opens_in: new_tab` carries `target="_blank" rel="noopener"`
  and the visible addition „(öffnet in neuem Tab)“ / „(opens in new tab)“,
  which is part of its accessible name.

## 6 Navigation rows into another module

A row with `module` links into that module (address resolved by the caller from
the catalog targets). It shows that module's symbol on the right and the
addition „(in <module>)“, which is part of its accessible name.

## 7 Footer and account menu (PLT-25-A4, Ä-36)

From top to bottom:

1. Sidebar: `button[name=sidebar]` with value `collapsed` („Seitenleiste
   einklappen“) or `pinned` („Seitenleiste ausklappen“); the server sets the
   `pk_sidebar` cookie for the domain of `pk_ui` (the platform domain the core
   names; host-only without one), so every module opens the sidebar the way the
   person left it: `papaia_kit.ui.prefs.sidebar_set_cookie`, one year, `HttpOnly`,
   `SameSite=Lax`. It is a setting of the browser, never a preference in `prefs`.
   A module that set the cookie host-only before removes that one in the same answer
   (`pk_sidebar=; Path=/; Max-Age=0` without `Domain`, ahead of the new cookie):
   the browser sends both, and the old one can hide the new one.
2. Appearance: `button[name=appearance]`. Its label names the action, the
   appearance the switch turns on, never the one that shows: value `dark`
   („Dunkler Modus“ / “Dark mode”, moon symbol) while the light appearance
   shows, value `light` („Heller Modus“ / “Light mode”, sun symbol) while the
   dark one shows. The server renders it from the stored choice and renders
   `system` like light; the button carries both labels
   (`data-pk-label-dark`, `data-pk-label-light`), and `shell.js` sets label,
   symbol and value from `prefers-color-scheme` on load and on every change
   while no choice is stored. The accessible name is the visible label (no
   `aria-label`, no `aria-pressed`). The server writes `prefs` with the
   person's token and answers `303`
   (`papaia_kit.ui.prefs.write_preferences`, `return_target`).
3. Account menu `details.pk-account`, `summary[aria-label="Kontomenü für
   <name>"]`, opening upwards. Its top-level `ul` has exactly four `li`, in this
   order, and no others:
   1. „Sprache“ / „Language“: nested `details.pk-language` with three forms
      `POST /_kit/language`, values `browser` („Automatisch (<language>)“),
      `de` („Deutsch“), `en` („English“); the stored setting carries
      `aria-current="true"`. The submenu is part of this entry (Ä-36).
   2. „Mein Bereich“ / „My area“: `public_url` of `me`; without a catalog
      `/me` of the own module; with a catalog without `me` the entry is left
      out (the menu then has three entries).
   3. „Hilfe“ / „Help“: `/help` of the own module.
   4. „Abmelden“ / „Sign out“: `form[method=post][action=/auth/logout]`.

Every form is `method="post"` and carries `input[type=hidden][name=pk_csrf]`.

Below 1024 px the sidebar is hidden. The menu button „Menü“ / “Menu” shows
the menu symbol (`#pk-icon-menu` of the kit sprite, `aria-hidden`) next to its
label on one line; its accessible name is the label. It is a link to
`#pk-sidebar`; `#pk-sidebar:target` shows the sidebar as a 256 px drawer and
`a.pk-drawer-close[href="#pk-main"]` closes it. With `shell.js` the link
becomes a button without history entry, the drawer is modal (focus kept, rest
`inert`, Escape closes and returns focus to the menu button).

## 8 Fixed texts

`contract/messages/shell.{de,en}.yaml`, identical keys in both languages.
Modules never keep their own copy. The day groups of the module panel
(`panel_today`, `panel_yesterday`, `panel_week`, `panel_older`) and the name
of a row's actions button (`panel_row_actions`) are fixed texts as well.

## 9 Script `shell.js`

Optional enhancement, no dependencies, no stored state:

- switcher and account menu: Escape closes and returns focus to the summary,
  arrow keys, Home and End move between entries, a click outside closes;
- drawer as described in 7;
- appearance switch as described in 7: label, symbol and value follow the
  shown appearance (`data-theme`, otherwise `prefers-color-scheme`, also when
  it changes while the page is open); the script reads only that media query;
- `--pk-page-header-height` for scroll padding and the toast position;
- a navigation longer than the sidebar scrolls by itself; at the start and after
  `pkShell.update({navCurrent})` the script brings the current row into its
  scrolled area, also in the 64 px rail, and never scrolls the page;
- `window.pkShell.update({title, navCurrent, panelCurrent, focus})` for route
  changes in a React console: `h1`, `<title>`, current `nav` row, current row of
  the module panel (`null`: none), focus on `h1` (not with `focus: false`),
  announcement of the title in the status region, in an element of its own
  (`[data-pk-announce]`) that screen readers read and that is never shown, so
  the toasts of the region stay in place;
- menus that the module renders later anywhere in the document (rows of the
  module panel, actions in `.pk-actions`, rows of a list) get the same keyboard
  handling as the menus of the first render;
- `window.pkShell.closeDrawer({focus})` closes the open drawer after the
  console's router followed a link inside it (returns whether it was open);
  with `focus: false` the focus stays for the `update` that follows.

`side-panel.js` (only with `assets.side_panel`, for the components
`side_panel` and `composer` of `contract/patterns/`), no dependencies:

- marks the document with `data-pk-side-panel`; launcher, close button and
  resize edge of a side panel show only from then on;
- `[data-pk-side-open]` and `[data-pk-side-close]` set `data-pk-side` of the
  split to `open` or `closed`; the focus moves into the panel (its composer
  field with a mouse, its close button on a touch screen) or back to the
  launcher;
- the resize edge sets the width of the panel with the pointer and the keys
  (arrows 16 px, with Shift 64 px, Home and End the bounds, a double click the
  width of the stylesheet), as `--pk-side-w` on the split through the CSS
  object model, never a style attribute in the markup; `aria-valuenow`
  follows;
- with `data-pk-area` on the split it keeps width and closed state per device
  in `localStorage` under `pk.side-panel.<area>`: layout only, never content,
  and the only thing a kit script stores in the browser; `shell.js` and
  `theme-sync.js` store nothing. A split rendered later gets its kept state
  when it appears;
- a composer field grows with its text up to 18rem; with
  `data-pk-send-on-enter` the Enter key sends through `requestSubmit` (the
  module's submit handler runs) and Shift and Enter start a new line;
- every change fires `pk:side-panel` on the split with `{area, open,
  width}`; `window.pkSidePanel.open(el)`, `close(el)` and `fit(textarea)`
  do the same from a console.

## 10 Reference inputs

`inputs/*.json`, one expected output per input in `expected/`:

| Input | Case |
|---|---|
| `rs-anna-de-light` | catalog of the reference system, Anna, German, light, back link and primary action |
| `rs-anna-en-dark` | the same in English, dark, stored language `en` |
| `rs-anna-de-system-collapsed` | appearance follows the system, collapsed sidebar |
| `rs-carla-de-light` | Carla, user role only: Chat and Mein Bereich |
| `rs-dora-en-light` | Dora, platform administrator: Chat, Mein Bereich, Manager; stored language `de` |
| `no-data-anna-de-light` | catalog without `data` |
| `notice-anna-de-dark` | catalog with `platform_notices` (zone `notice`) |
| `no-me-anna-de-light` | catalog without `me`: three menu entries |
| `standalone-flow-de-light` | no catalog (Flow standalone): name only, Mein Bereich → `/me` |
| `panel-anna-de-light` | module panel with the four day groups, a group with its own label, a current row, row actions and „Alle“ |
| `panel-anna-en-dark-collapsed` | module panel in English, dark, in the collapsed rail |

The test branding of all inputs is `inputs/branding/` (name, suffix, contact,
logo; Ä-33). The catalogs' `branding.logo_sha256` is the SHA-256 of
`inputs/branding/logo.svg`; the reference system uses the same branding.

The test roles are those of the vectors: Anna holds a member role of every
module plus `papaia-auditor`, Carla only `user`, Dora `papaia-admin`.

The module of an input is always the checking one: a module renders every
input with its own `module` (the catalog title and symbol win), and the
normalised result must equal `expected/<input>.html`. The kit tests this for
every module of every reference catalog.

`papaia-kit shell render --input <file>` prints the document for one input
(the reference for each module's `render-shell --input`), `papaia-kit shell
normalize <file>` the normalised form, `papaia-kit shell expected [--check]`
writes or checks `expected/`.

## 11 Versioning

A change to this contract, to `input.schema.json`, to `normalize.md` or to
`expected/` is a change of the markup contract and needs a new major version
of the kit (interface spec 3.6), except for corrections of generated files
without a change of the markup.

## 12 Module panel (WORK-P27)

A module whose people switch between items all the time (the conversations of
the workplace) shows a short list of them in the sidebar: the zone `panel`
between `nav` and `footer`. Every other module leaves `panel` out of the input,
and its document is the same as without the zone.

- **Input.** `panel: {label, icon, more?: {label, href}, groups: [{label | period,
  items: [{label, href, current?, actions?: [{label, href, post?, destructive?}]}]}]}`.
  A group carries either its own `label` or a `period` (`today`, `yesterday`,
  `week`, `older`), whose label is the fixed text of section 8. At most 50 rows
  in all groups together and at most one `current` row; links follow the rule of
  section 1.
- **Day groups.** `papaia_kit.ui.shell.panel_period(moment, now)` names the group
  of an item: calendar days in the time zone of `now` (the person's zone from
  `prefs`), `week` for the 2 to 7 days before today, `older` before that, a
  moment after `now` counts as today. Every module groups the same way;
  `@papaia/kit` has the same rule as `panelPeriod(moment, now, timeZone)` and the
  labels as `panelGroupLabel` and `panelRowActionsLabel` (`js/src/shell.ts`).
- **Without script** the server's rows are complete: the links work, and the
  actions menu of a row (`details.pk-menu`, component `menu` of
  `contract/patterns/`) posts its forms with `pk_csrf`.
- **With script** the module owns the children of `[data-pk-panel-body]` and
  renders the same markup there (a new item, a rename);
  `pkShell.update({panelCurrent})` moves `aria-current`. A change of the list is
  announced in the status region only when the person caused it.
- **Layout.** The body of the panel is the only part of the sidebar that
  scrolls. The actions button of a row shows on hover and focus of its row and
  while its menu is open, and always on touch screens; it stays focusable.
- **Rail.** In the collapsed 64 px rail the panel shows its symbol only; it
  opens with the rail as an overlay on hover or keyboard focus, like every other
  part of the sidebar.
- **Drawer.** Below 1024 px the panel is part of the drawer.
- **Reference images.** A module with a panel (`work`) has the shot `panel-rest`
  in its reference images; its `/_kit/specimen` passes the panel of
  `papaia_kit.ui.specimen.specimen_panel(lang)` to the shell, so the shot compares.
- **Normalisation.** The children of `[data-pk-panel-body]` are module content
  (`normalize.md`, rule 5); the zone, its head and the empty body stay in the
  comparison.

## 13 Version line

The footer ends with the releases a person names when asking for help:
`p.pk-version` with `papAIa <platform> · <module> <release>`, the module named by its
product name (`Work`, `Me`, `Flow`, `Manager`, `Chat`, `Studio`), any other by its title.

- **Platform.** The version of the core's own catalog entries (provider
  `core:…`), when they all carry the same one; without a catalog, or with
  differing versions, it is left out.
- **Module.** `module.version` of the input, the module's own release; the
  catalog carries the platform's release for core modules, not theirs.
- Versions that do not start with a digit (`unversioned`) are left out. With
  neither part the paragraph is left out.

## 14 Product name in the brand zone

While the installation keeps the platform's product name (`branding.name` is
`papAIa`), `span.pk-brand-name` adds the product name of the rendering module
in `span.pk-brand-product` (colour `secondary`): `work` → „papAIa Work“,
`me` → „papAIa Me“, likewise `flow`, `manager`, `chat`, `studio`. Other modules, and every installation with a name of its own,
show the installation's name alone. The accessible name of the brand link
starts with the same text (section 4).

A switcher entry whose catalog `icon` names no symbol of the sprite (an
add-on's own name) shows `layout-grid`, so no entry stands without a symbol.

## 15 Row symbols and the rail

Every `nav` row starts with its symbol: „Übersicht“ with `house`, a module row
with `nav.groups[].items[].symbol` of the input (`svg.pk-icon[data-pk-nav-symbol]`).
A row without a symbol, or with one the sprite lacks, carries
`span.pk-nav-mark[aria-hidden=true]` with the first letter or digit of its
label; it shows only in the 64 px rail. In the rail every row is a centred
square with its symbol or letter, the current one on `nav-active-bg`; group
headings, the symbol of another module, the panel's „Alle“ and its rows are
hidden, a hairline keeps the groups apart. Hover and keyboard focus open the
rail as before. In the open sidebar the row symbols show only when every row has
one, so that the labels stay aligned.

