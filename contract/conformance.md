# Conformance suites

| | |
|---|---|
| Command | `papaia-kit conformance <suite> [--junit FILE]` |
| Python package | `papaia_kit.conformance` |
| Result | JUnit XML (`--junit`), a summary line on stdout, one line per failure on stderr |
| Exit code | `0` every check passed, `1` at least one check failed, `2` usage or unreadable input outside the checked files |

This document is normative. The key words MUST, MUST NOT, SHOULD and MAY are
used as in RFC 2119.

Every module runs the suites that match the contract surfaces it provides or
consumes in its own CI, with the kit version it pins. A suite never skips a
case: a check that cannot run on an input fails with the reason. Each case of
the JUnit file is one check of one input (`classname` `<suite>.<input>`,
`name` the check); `skipped` is always `0`.

| Suite | Runs in | Checks |
|---|---|---|
| `manifest` | CI of every add-on; the core over the `exposes.yaml` of its profiles | `exposes:` against the schema, names against the register, the checks beyond the schema of [`exposes.md`](exposes.md) |
| `catalog-consumer` | CI of every module that reads the catalog | the shared reader vectors (`vectors/catalog_reader.json`, `vectors/visible_modules.json`) against the module's reader |
| `recording` | CI of every consumer that tests against a provider recording | format of the recording and its pinned digest |
| `realm` | the core after every realm sync; tests against a disposable realm | clients with token exchange versus audiences (separation rule), chain holder attribute, default scopes of exchange clients, client policies |
| `server` | CI of every MCP server, against the running container | `tools/list` against the declaration, `describe_access`/`check_access` without content, error envelope, one audit row per write, refusal of foreign audience, foreign `azp` and several audiences |

The server suite checks MCP entries (`kind: mcp`, operations `via: tools`);
module interfaces described by OpenAPI (`via: rest`) are not covered yet.
Provider recordings use the format below; the server suite does not write one
yet.

## `manifest`

```sh
papaia-kit conformance manifest papaia-app.yaml --compose docker-compose.yml --junit conformance-manifest.xml
papaia-kit conformance manifest --core-profile src/*/*/exposes.yaml --junit conformance-manifest.xml
```

All files given together are one installation: catalog ids MUST be unique
across them. `--compose` names the compose file of the module and is allowed
with exactly one manifest. Without `--core-profile` every file is an add-on
manifest and MUST name its module (`name`); with it every file is the
`exposes.yaml` of a core profile and MUST NOT carry `name`.

A manifest is read as strict YAML before any check: at most 1 MiB, UTF-8, the
safe YAML subset (no language-specific tags), no duplicate keys, no anchors or
aliases, at most 64 levels of nested mappings and sequences, a mapping at the
top level with the key `exposes`. A file that fails
reports only the case `load`.

| Check | Rule |
|---|---|
| `load` | The file is readable as described above |
| `schema` | `exposes` validates against `schemas/exposes.v1.schema.json` (unknown fields, plain-text rules, path and pattern forms) |
| `unique-ids` | Every entry `id` is declared once across all files |
| `names` | See [Module name and own names](#module-name-and-own-names) |
| `id-field` | `resource.id_field` names a property of `input_schema` |
| `patterns` | Every `pattern` and every key of `patternProperties` in `input_schema`, `output_schema` and `payload_schema` compiles as an ECMA-262 regular expression |
| `delegation` | `delegation` lists only purposes the module holds: `flow.*` only in the manifest `papaia-flow` (client `flow-engine`), `assist.*` only in `papaia-assist` (client `assist-gate`); a file without `name` (core profile) holds none |
| `accounts` | `deputy_sub` differs from `owner_sub`; `max_idle_days` is not greater than `max_age_days` |
| `volumes` | Every `storage.secrets[].location` is declared in `volumes[]`; with `--compose`, every name in `volumes[]` is a top-level volume of the compose file and every volume of the compose file is declared |
| `instructions` | No plain text reads like an instruction to a model (patterns in [`instruction-patterns.yaml`](instruction-patterns.yaml)); checked are the plain-text fields of the manifest and the `title` and `description` of embedded schemas, which reach models as tool descriptions |

### Module name and own names

The check `names` fails when:

- an add-on manifest has no `name`, or a `name` that is not a string of
  lower-case ASCII letters and digits in segments joined by `-` (at most 40
  characters); a core profile (`--core-profile`) carries `name`;
- the module prefix (`name` without a leading `papaia-`) starts with a reserved
  namespace (`papaia`, `svc`, `mcp`, `aud`), or with the prefix of a platform
  module (`studio`, `data`, `flow`, `assist`, `me`, `manager`, `connections`,
  `prefs`) while `name` is not exactly `papaia-<module>`; so `papaia`, `studio`
  and `flow-extra` are rejected, `papaia-studio` and `paperless` are accepted;
- an audience, a role (`roles[]`, `ui[].visible_for_roles`,
  `service_accounts[].roles`), a service account or one of its audiences does
  not follow the naming register ([`names.md`](names.md)) or is a removed
  name; the message names the successor. A role with the module's own prefix
  is accepted although the register lists only the platform modules;
- in an add-on manifest, a role in `roles[]` lacks the own prefix
  `<module>-`, or a service account id lacks `svc-<module>-`;
- in an add-on manifest, a service account asks for a role other than its
  module's own (`<module>-<role>`) or a shared one (`prefs-read`): platform
  roles `papaia-*`, `user` and the roles of other modules are rejected.

A core profile is the platform's own declaration: its names are checked against
the register only, without an own prefix. The core still shows every role and
`realm-management` role of a service account at installation and creates
exactly the declared accounts.

### ECMA-262 patterns

JSON Schema defines `pattern` as an ECMA-262 regular expression, which differs
from Python's dialect, so the suite checks the syntax itself
(`ecma_pattern_error`). It follows the grammar of ECMAScript 2024 with the `u`
flag, the strict form that validators such as Ajv use and that also compiles
without the flag: lone `{`, `}` and `]`, identity escapes of letters, class
escapes in ranges, back references to missing groups, duplicate group names and
quantified assertions are errors. Property escapes `\p{…}` are checked against
the lists of General_Category values and binary properties; values of `Script`
and `Script_Extensions` are checked by form only. Pattern modifiers (`(?i:…)`)
are not accepted.

## `catalog-consumer`

```sh
papaia-kit conformance catalog-consumer --junit conformance-catalog.xml
papaia-kit conformance catalog-consumer --driver "node dist/catalog-driver.js" --junit conformance-catalog.xml
```

Without `--driver` the suite runs the vectors against the kit's reader
(`papaia_kit.catalog`), which a Python module uses directly. A module whose
reader is written in another language MUST wrap that reader in a driver
command. The suite starts the command once per catalog path, with the path as
its last argument, and talks to it with one JSON object per line on stdin and
stdout:

| Request | Reply |
|---|---|
| `{"op": "refresh"}` | `{"ok": bool, "absent": bool, "error": string or null, "serving": generated_at or null, "changes": {"added": [], "changed": [], "removed": []}}` |
| `{"op": "visible", "roles": [...]}` | `{"visible": [switcher ids in order]}` |
| `{"op": "link", "surface": "...", "roles": [...]}` | `{"link": "open" \| "locked" \| "hidden" \| "absent"}` |

`changes` reports what this refresh changed (empty when no new version was
accepted). A reply with an unknown or missing field, a reply that is not JSON,
a missing reply (default 10 s, `--timeout`) or an ended driver fails the
current case and every case after it. The suite writes each file version the
way the core does (temporary file, then rename) and reports one case per
vector step, switcher case and link case.

## `recording` and the recording format

A provider suite records request and response pairs against the running
provider. The recording (`schemas/recording.v1.schema.json`, format
`papaia.conformance-recording/1`) carries the kit version, the suite, the
schema version of the contract, the provider's catalog id and image digest,
the time of the recording and the exchanges:

```json
{
  "format": "papaia.conformance-recording/1",
  "kit_version": "0.1.0",
  "suite": "server",
  "schema_version": "1.0.0",
  "provider": {
    "catalog_id": "probe.notes",
    "image": "registry.example.org/probe-mcp:0.1.0",
    "image_digest": "sha256:<64 hex digits>"
  },
  "recorded_at": "2026-11-20T09:00:00Z",
  "exchanges": [
    {
      "name": "read_note as owner",
      "request": {"transport": "mcp", "method": "tools/call", "body": {"name": "read_note", "arguments": {"note_id": "n-1"}}},
      "response": {"status": 200, "body": {"content": []}}
    }
  ]
}
```

- A recording MUST NOT carry credentials: the headers `authorization`,
  `proxy-authorization`, `cookie`, `set-cookie`, `x-api-key` and
  `x-auth-token` are rejected, and so is any string shaped like a JSON Web
  Token anywhere in the document. Error messages name the place, never the
  value.
- The recording is published as a CI artifact of the provider and is the only
  source of golden files at consumers.
- Its digest is `sha256:` over the RFC 8785 canonical form
  (`recording_digest`), independent of formatting. A consumer pins the digest
  next to its copy and checks it on every run:

```sh
papaia-kit conformance recording tests/golden/probe/recording.json --pin sha256:<digest> --junit conformance-recording.xml
```

An altered copy, a recording that breaks the format or a pin in another form
fails the run.

## `server`

```sh
papaia-kit conformance server papaia-app.yaml --id probe.notes \
  --url http://127.0.0.1:8000/mcp --issuer http://127.0.0.1:8080 \
  --azp papaia-studio-gateway --role probe-user \
  --calls conformance-calls.json --audit-file audit/probe.jsonl \
  --junit conformance-server.xml
```

The suite reads the `mcp` entry `--id` (or the only one) of the manifest and
talks MCP to the server under test: JSON-RPC 2.0 over HTTP POST
(`initialize`, `notifications/initialized`, `tools/list`, `tools/call`), with
`Mcp-Session-Id` when the server sets one and answers as `application/json` or
`text/event-stream`. Every request carries `X-Papaia-Correlation-Id`, and every
tool call carries the same id in `_meta.correlation_id`. Server and issuer URLs
MUST use `https`; plain `http` is accepted only on a literal loopback address.
Redirects are not followed and proxy variables of the environment are ignored.

Tokens come from the kit test issuer (`testing/issuer/`, CI only). The suite
asks it for tokens of the person `--subject` (default
`kit-conformance-person`) with the roles `--role`:

| Token | `azp` | `aud` |
|---|---|---|
| valid | `--azp`, a client the server releases for its audience | the entry's `audience` |
| foreign audience | `--azp` | `--foreign-audience` (default `mcp-kit-foreign`) |
| foreign `azp` | `--foreign-azp` (default `papaia-kit-testclient`), not released | the entry's `audience` |
| several audiences | `--azp` and, at `trust: addon`, `librechat` | the entry's `audience` and `--foreign-audience` |
| several audiences, chat (`trust: platform`) | `librechat` | the entry's `audience` and `--foreign-audience` |

At `trust: platform`, `--azp` MUST name a released client other than
`librechat` (otherwise exit code `2`): the two-audience token of a client that
passes the `azp` allow list (step 3) is the only one that exercises the
audience rule (step 2) on its own.

The server under test trusts the issuer (its `iss` and JWKS) and writes its
audit rows as JSON lines (`papaia.audit/1` submissions, one per line) to a
file the suite reads (`--audit-file`), for example a test sink of its audit
writer on a volume. The suite waits up to `--audit-wait` seconds (default 5)
for the rows; once every expected row is there it reads the file once more
after a settle interval of 0.5 seconds, so that a late duplicate of an
asynchronous writer still fails `audit-per-write`. An audit file larger than
64 MiB fails the checks that read it.

`--calls` names the arguments the suite passes per operation:

```json
{"calls": {
  "delete_note": {"note_id": "n-1"},
  "check_access": {"resources": [{"type": "note", "id": "n-1"}], "right": "read"}
}}
```

Unknown fields and operations that are not declared are refused (exit code
`2`). Every `write`, `send` and `delete` operation and `check_access` MUST
have arguments that succeed for the test person; a missing entry fails the
check that needs it. Read operations need arguments only when the entry
declares no `describe_access`: the refusal checks call `describe_access`, or
else the first declared read operation that has arguments.

| Check | Rule |
|---|---|
| `tools-list` | `tools/list` (all pages, at most 50; a `nextCursor` on page 50 fails) reports every declared `via: tools` operation exactly once, each with an `inputSchema` object, and no other tool. An undeclared tool is reported with the consumer rule: highest data class, no writes, `contract_mismatch` (V-03) |
| `describe-access` | `describe_access` with `{}` returns exactly `{scopes, as_of}`, each scope exactly `{resource_type, ids_or_pattern, rights}` with distinct rights out of `read`, `write`, `delete`. Any other field fails: the answer carries no content (V-05) |
| `check-access` | `check_access` with the given arguments returns exactly `{results}`, one `{type, id, allowed}` per asked resource in the asked order, `allowed` a boolean; the same call with 101 resources is refused |
| `error-envelope` | A call with an unknown argument field is answered with the `error.v1` envelope of class `invalid_input` in `error.data`; the same call without a token with class `unauthenticated` (HTTP 401 with `application/problem+json`, or `error.data`). Both envelopes pass `parse_envelope` and carry the sent correlation id |
| `audit-per-write` | Each `write`, `send` and `delete` operation succeeds and the audit file holds exactly one row with its correlation id, `event: operation`, `role: server`, `result: allowed`, the catalog id, operation, effect and `azp` |
| `foreign-audience` | A token for another audience is refused with class `unauthenticated` and exactly one `denied` server row with the token's `azp`, and no `allowed` row |
| `foreign-azp` | A token of a client that is not released for the audience: as above |
| `multi-audience` | In every trust mode a token with two audiences from `--azp` (released, so step 3 cannot refuse it) is refused as above. At `trust: addon` (default) the same token from `librechat` is refused as well; at `trust: platform` (`--trust platform`) the token from `librechat` is accepted (security 2.1 step 2) |

For every row with a checked correlation id the suite also requires a valid
`papaia.audit/1` submission (`validate_event`) and fails when a row contains
one of the tokens it presented. An entry whose `identity` does not include
`person` has no `describe-access` and `check-access` cases (V-05 applies to
servers with person rights); every other check always runs. A server that
cannot be reached, or whose `initialize` fails, fails every check with the
reason. Messages name operations, tool names (at most 64 characters), fields
and statuses, never a token or any other value the server returned.

## `realm`

```sh
papaia-kit conformance realm --export realm-export.json --junit conformance-realm.xml
PAPAIA_KIT_ADMIN_TOKEN=... papaia-kit conformance realm --admin-url https://id.example.org --realm papaia --junit conformance-realm.xml
papaia-kit conformance realm --admin-url https://id.example.org --token-file /run/secrets/realm-reader --junit conformance-realm.xml
```

The suite reads the realm either from a realm export (`--export`) or through
the admin API (`--admin-url`, realm `papaia` unless `--realm` names another).
The admin API is read with the access token of a read-only account: it MUST
hold only the `realm-management` roles `view-clients` and `view-realm`, and the
suite sends only `GET` requests. The token comes from `--token-file` or the
variable `PAPAIA_KIT_ADMIN_TOKEN`, never from the command line. The admin URL
MUST use `https`; plain `http` is accepted only on a literal loopback address
such as `127.0.0.1` or `[::1]` (a disposable test realm), never on a name such as
`localhost`, which the resolver could send elsewhere. Redirects are not followed
and proxy variables of the environment are ignored, so the token never leaves
for another host. `--timeout` takes seconds above 0 and at most 300; any other
value ends the run with exit code `2`. Client policies are read with
`include-global-policies=true`.

A realm export is read as strict JSON (UTF-8, no duplicate keys, no `NaN`, at
most 64 MiB). Only the fields the checks read are type-checked (`clientId`,
`attributes`, `protocolMappers`, `defaultClientScopes`,
`optionalClientScopes`, `fullScopeAllowed`, `clientScopes`, `roles`,
`scopeMappings`, `clientScopeMappings`, `clientPolicies` with `policies` and
`globalPolicies`, and of every protocol mapper and limiting policy condition the
configuration keys named below); the rest of the Keycloak representation is
ignored. Unknown fields are ignored rather than rejected: the input is
Keycloak's own representation, which grows with every release, and an ignored
field is never printed. A file that fails reports only the case
`load`. An admin API that cannot be read ends the run with exit code `2`.
Messages carry names of clients, client scopes, mappers, roles and policies
only, never a secret, attribute value or token of the realm.

An **exchange client** is a client whose attribute
`standard.token.exchange.enabled` is `true`. An **audience** is every value
that can reach the `aud` claim of a token:

- `included.client.audience` and `included.custom.audience` of every
  `oidc-audience-mapper`, on a client or on any client scope, whatever its
  token flags;
- `claim.value` of every `oidc-hardcoded-claim-mapper` whose `claim.name` is
  `aud` (without regard to case): one audience or a JSON list of audiences;
- the client of every client role that reaches a token through
  `oidc-audience-resolve-mapper`: a client that has the mapper itself or in one
  of its default or optional client scopes adds the clients of all client
  roles in its scope, except its own roles (the mapper never adds the client
  itself). In scope are the client's own roles, the roles of its scope mappings
  and those of its default and optional client scopes, with composite roles
  expanded, so an own composite role brings the roles of other clients it holds
  into scope; with `fullScopeAllowed` (also when the field is missing) every
  client role is in scope;
- the client of every client role that an `oidc-hardcoded-role-mapper`
  (configuration `role`) or an `oidc-role-name-mapper` (configuration
  `new.role.name`) adds, when the mapper is in reach of an audience resolve
  mapper (on the same client or in one of its assigned client scopes), except
  the client's own roles. The value `<clientId>.<role>` names a client role for
  every split at a dot whose left part is a client of the realm; a value without
  such a client is a realm role when it has no dot or names an existing realm
  role. Composites of the named role are expanded.

Only mappers of the protocol `openid-connect` are read (a mapper without
`protocol` counts as one); mappers of another protocol, such as `saml`, never
reach an OIDC token.

An **unknown audience source** is a mapper that may put an audience into a
token the realm does not show:

- any protocol mapper whose `claim.name` is `aud` or starts with `aud.`
  (without regard to case) other than a readable hardcoded value;
- every script mapper (`oidc-script-based-protocol-mapper` or a `script-*`
  provider), whatever its claim name;
- a role-adding mapper whose role value is missing, empty or cannot be resolved
  as described above;
- every mapper whose type is not one of the built-in types the suite knows:
  `oidc-audience-mapper`, `oidc-audience-resolve-mapper`,
  `oidc-hardcoded-claim-mapper`, `oidc-hardcoded-role-mapper`,
  `oidc-role-name-mapper`, `oidc-acr-mapper`, `oidc-address-mapper`,
  `oidc-allowed-origins-mapper`, `oidc-amr-mapper`,
  `oidc-claims-param-token-mapper`, `oidc-full-name-mapper`,
  `oidc-group-membership-mapper`, `oidc-nonce-backwards-compatible-mapper`,
  `oidc-organization-membership-mapper`, `oidc-sha256-pairwise-sub-mapper`,
  `oidc-sub-mapper`, `oidc-usermodel-attribute-mapper`,
  `oidc-usermodel-client-role-mapper`, `oidc-usermodel-property-mapper`,
  `oidc-usermodel-realm-role-mapper` and `oidc-usersessionmodel-note-mapper`. A mapper of a custom provider or of a
  newer built-in type may write `aud` or add roles through any configuration
  key, so the suite fails closed on it.

An unknown audience source may name any client, so it fails `separation`,
`never-audience` and, in reach of the default token of an exchange client,
`exchange-default-scopes`.

The **default token** of a client is the token it gets without a requested
scope: audiences of its own mappers and of its default client scopes, and,
when one of them is the audience resolve mapper, the clients of the client
roles in scope through `fullScopeAllowed`, its own roles, its own scope
mappings and the scope mappings of its default scopes, and of the client roles
added by role-adding mappers among its own mappers and those of its default
scopes (composites expanded, own roles left out). Optional client scopes do not
count there.

| Check | Rule |
|---|---|
| `load` | The export is readable as described above |
| `separation` | The intersection of exchange clients and audiences is exactly `{papaia-data}` (security 1.2, RE-01). Every other exchange client that is an audience fails with the places its audience comes from; a `papaia-data` without token exchange or without audience fails as well. `flow` never holds token exchange, audience or not: Flow's only exchange client is `flow-engine` (PLT-11-A1). Any unknown audience source fails |
| `chain-holder` | Only `papaia-data` carries the attribute `papaia.chain-holder` (any value but `false` counts, RE-96) |
| `exchange-default-scopes` | No exchange client has `fullScopeAllowed` true or missing, an `aud-*` scope as default scope, an audience in its default token or an unknown audience source in reach of its default token (RE-97, PLT-11-A1) |
| `never-audience` | `flow-console`, `flow-engine` and `papaia-data-ui` are no audience, with or without token exchange (RE-59, RE-93, RE-97); any unknown audience source fails |
| `client-policies` | Every client policy, realm or global, enabled or disabled, has a condition that limits it to named clients or scopes: `client-attributes` with a non-empty `attributes` list, `client-roles` with a non-empty `roles` list or `client-scopes` with a non-empty `scopes` list, each without `is-negative-logic` true. A policy limited only by the grant type, by a negated condition or by a condition that names nothing fails (PLT-16-A1) |

On stdout the suite prints the intersection it found, for example
`realm papaia: exchange clients and audiences intersect in {papaia-data}`, as
evidence of the separation rule.
