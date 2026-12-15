---
adr: 0001
title: Let catalog entries declare widgets that read one operation as the person
status: Proposed
date: 2026-12-14
deciders:
  - WilhelmSebastian
tags:
  - exposes
  - catalog
  - work
supersedes: null
superseded_by: null
---

# 0001. Let catalog entries declare widgets that read one operation as the person

## Context

Work's start page has six built-in widget kinds. A module cannot offer a
widget of its own, so "new documents in the inbox" of the document archive or
"my open opportunities" of the CRM each need code in Work for that add-on
(#102). The Work concept describes view modules, but no contract exists.

Every module already declares its surfaces in `exposes:` and the core renders
them into the catalog `services.json`, which every module reads. Operations
carry an effect, an input and an output schema and a data class, and every
call is made as the person with a token for the entry's audience. A widget
contract can reuse all of this instead of opening a new channel into Work.

## Decision

1. **Part of `exposes.v1`.** An entry of kind `mcp` or `rest` whose
   `identity` lists `person` may declare `widgets[]` (at most 10). The field
   is optional and additive: `exposes.v1` 1.4.0, contract generation
   unchanged. The core renders it into the entry of `platform-services.v1`
   and fills the defaults, so a reader needs none of its own.
2. **One reading operation of the same entry is the only data source.**
   `operation` names an operation of the entry with effect `read`. Work calls
   it as the viewing person with a token for the entry's audience, never with
   a service identity, never shares an answer between persons and keeps an
   answer at most `refresh` seconds. The target checks rights on every call,
   as for any other call. A widget therefore needs no right, no audience and
   no audit rule of its own, and it can show nothing the person could not
   read through the operation directly.
3. **Fixed input.** `input` is a fixed JSON object in the manifest, checked
   against the operation's `input_schema` by the manifest check. It carries
   no viewer-dependent value; the person comes from the token alone. This
   keeps the widget declarative: no expression language, no placeholders,
   nothing Work evaluates.
4. **Two content types.** `content_type` is `count` (`{count}`) or `list`
   (`{items: [{title, key?, time?}]}`, at most 10 shown). Work renders these
   two shapes and shows any other answer as the widget's error state. More
   types are additive later.
5. **Bounded refresh.** `refresh` is 60 to 86400 seconds, default 300, so a
   start page cannot turn into a polling load on a module.
6. **Roles of the module.** `visible_for_roles` lists 1 to 20 roles declared
   in `roles[]` of the same manifest. As with `ui[].visible_for_roles`, this
   decides only what the start page shows.
7. **Links through targets, never addresses.** `link_target` is
   `{module, target, item_target?}`: a switcher id and names in its
   `targets`, resolved like a return address of the catalog reader. The
   title links to a target without placeholder, an item to one with exactly
   one placeholder filled with its `key`. No widget can carry a URL.
8. **Checks.** The schema enforces the shapes and the entry kinds; the
   manifest check `widgets` enforces what the schema cannot compare: the
   operation exists in the entry and reads, `input` fits, ids are unique per
   entry, roles are declared, and a link into a surface of the same manifest
   names fitting targets.

## Consequences

- **Positive**: an add-on offers a start-page widget with a few lines of
  manifest; Work renders every catalog widget with one generic component.
  The rights model is unchanged: a widget is an ordinary read by the person.
- **Positive**: reads write no audit row (`contract/audit.md`), so a widget
  adds no audit volume; a refused call is recorded as every rejection.
- **Negative**: the operation must answer in one of the two shapes. A module
  whose existing read answers differently adds a small reading operation for
  the widget.
- **Negative**: a reader of an older kit refuses a catalog with widgets
  (unknown field). Modules take up the kit with this change before the core
  renders widgets; the core renders them only once its own kit pin carries
  `exposes.v1` 1.4.0.
- **Neutral**: the data class of a widget is the operation's
  `data_class_max`; Work handles the answer at that class.

## Alternatives considered

- **Widgets as embedded module pages (iframes).** Rejected: every module
  would need its own widget page, framing rules and sign-in inside the frame,
  and Work could not apply one layout or one error state.
- **A separate widget endpoint per module.** Rejected: it duplicates what an
  operation already declares (schema, data class, rights check) and would
  need its own audience and its own rules.
- **Input with placeholders such as the viewer's id.** Rejected: the target
  knows the person from the token; a placeholder would add an evaluation step
  in Work and a way to ask for another person's data.
- **A free output format rendered from the output schema.** Rejected for
  now: a generic renderer for any schema is a larger contract; two fixed
  shapes cover the known cases.

## References

- Issue #102.
- `contract/exposes.md` (Widgets), `contract/platform-services.md` (2.8),
  `contract/conformance.md` (check `widgets`).
- `schemas/exposes.v1.schema.json` 1.4.0, `schemas/platform-services.v1.schema.json`.
- `contract/catalog-reader.md` (Return path) for the address of a target.
