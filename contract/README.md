# Contract documents

Normative prose that accompanies the schemas in `../schemas`: field meanings,
examples and the rules a consumer or provider must follow. Where prose and schema
disagree, the schema wins and the prose is corrected.

| Document | Schemas |
|---|---|
| `platform-services.md` | `platform-services.v1`, `platform-groups.v1` |

`examples/` holds documents that validate against the schemas; the tests in
`tests/` use them as the base of every positive and negative vector.

| File | Content |
|---|---|
| `errors.yaml` | Module code → error class (`schemas/error.v1.schema.json`), aliases, generic code |
| `messages/codes.{de,en}.yaml` | Display texts per code after pattern 8 and class titles |
| `messages/consequences.{de,en}.yaml` | Closed list of consequence sentences |
| `forbidden-patterns.yaml` | Patterns that never appear in text shown to people |
