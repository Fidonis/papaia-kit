# Schema changelog

Each schema carries its version in the top-level keyword `x-papaia-schema-version`
(Semantic Versioning). The major version is part of the file name
(`<name>.v<major>.schema.json`); a minor version adds optional fields, a patch
version tightens documentation or fixes a pattern without changing which
documents are valid on purpose. Newest entry first.

## recording.v1 1.0.0 (unreleased)

- First version: recording of a provider suite (`papaia.conformance-recording/1`)
  with kit version, suite, schema version, provider catalog id and image
  digest, time of the recording and request and response pairs. Headers that
  carry credentials are rejected.

## healthz.v1 1.0.0 (unreleased)

- First version: response body of `GET /healthz` of every module,
  `{"status": "ok" | "degraded" | "down"}` and nothing else.

## exposes.v1 1.0.0 (unreleased)

- First version of the manifest section `exposes:` (contract generation 7).
- Entry kinds `mcp`, `rest`, `ui`, `me`; the earlier kind `flow_provider` is
  not accepted and becomes `rest` with operations.
- Capability description per operation: effect (`read`, `write`, `send`,
  `delete`, `check`), retry class, input and output schema, highest data class,
  resource, rights check.
- `ui[]` for the module switcher and entry page, `events[]`, `downstream`,
  `standard_operations`, `roles[]`.
- `service_accounts[]` (`id` = `svc-<module>-<purpose>`, purpose, responsible
  person and deputy, roles, audiences, effects, `realm-management` roles,
  credential `private_key_jwt`).
- Entries of kind `me` accept only `person`.
- Embedded `input_schema`, `output_schema` and `payload_schema` reference
  nothing outside themselves (`$ref` and `$dynamicRef` start with `#`,
  `$schema` is the 2020-12 meta-schema) and contain no `$id`,
  `$recursiveRef` or `$recursiveAnchor` at any depth.
- Every pattern ends at the end of the input; a trailing line feed is
  rejected in Python and ECMA-262 validators alike.
- `delegation.purposes` lists ids of the fixed kit purposes `flow.run`,
  `assist.event`, `assist.room-check`, `assist.tools`; only the holder of a
  purpose (Flow for `flow.*`, the assistant for `assist.*`) may declare
  `delegation`, checked by the manifest conformance check.
- `delegation`, `models.needs`, `requires`, `volumes[].backup`, `export.exit`,
  `storage` (categories with purpose, legal basis, retention, data class and
  erasure path, `on_request`, secrets).
- Unknown fields are rejected everywhere; `trust`, `branding`, `state` and
  `public_url` are set by the core, never by a manifest.
