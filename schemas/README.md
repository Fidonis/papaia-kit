# Contract schemas

This directory holds the machine-readable contract of the papaia platform. Every
module, add-on and server validates against these files; none keeps its own copy.

| Schema | Format | File it describes | Description |
|---|---|---|---|
| `platform-services.v1.schema.json` | `papaia.platform-services/1` | `platform/services.json` (catalog) | `contract/platform-services.md` |
| `platform-groups.v1.schema.json` | `papaia.platform-groups/1` | `platform/groups.json` (group list) | `contract/platform-services.md` |

Rules for every schema file:

- JSON Schema draft 2020-12, one schema per file.
- File name `<name>.v<major>.schema.json`; the `$id` ends with the same file name.
- Unknown properties are rejected (`"additionalProperties": false` or
  `"unevaluatedProperties": false`) unless the schema states why not.
- Every `$` anchor in a `pattern` is written `$(?!\n)`: Python's `re` lets a bare
  `$` match before a trailing line break, ECMA-262 does not.
- A breaking change creates a new major file next to the old one; the old file
  stays until no released consumer reads it.

The Python package exposes this directory as `papaia_kit.schemas_dir()`; the
wheel carries a copy under `papaia_kit/_data/schemas`.
