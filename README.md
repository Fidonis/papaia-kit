# papaia-kit

Shared contract package of the papaia platform. Every module, add-on and server
reads the contract from here instead of keeping its own copy: schemas, readers
and writers for the shared formats, the license policy and the conformance
checks that run in each repository's CI.

The kit is a library. It runs no service of its own.

## Layout

| Path | Content |
|---|---|
| `schemas/` | Contract schemas (JSON Schema 2020-12), see `schemas/README.md` |
| `policy/` | License policy shared by all repositories |
| `py/papaia_kit/` | Python package `papaia-kit` |
| `js/` | TypeScript package `@papaia/kit` for user interfaces |
| `contract/` | Normative prose accompanying the schemas |
| `glossary/` | Glossary binding for user-facing texts |
| `tokens/` | Design tokens |
| `testing/` | Test doubles, fixtures and shared test vectors (`testing/vectors/`) |
| `probe-addon/` | Minimal example add-on proving the contract end to end |

Python subpackages: `catalog`, `exchange`, `authz`, `audit`, `erasure`,
`errors`, `assertion`, `conformance`, `names`, `ui`, plus `licenses` and `repo`
for the repository checks below.

`papaia_kit.data_classes` reads the one data class scale
(`schemas/data-classes.json`) and compares classes by their order; see
`contract/data-classes.md`.

## Audit format and correlation id

Every write, send or delete produces one `papaia.audit/1` event that carries the
request's correlation id. The format is `schemas/audit.v1.schema.json`, the rules
are in `contract/audit.md`:

```python
from papaia_kit.audit import validate_event
from papaia_kit.correlation import correlation_headers, correlation_id_from_headers

correlation_id = correlation_id_from_headers(request.headers)  # keeps or replaces
outgoing = correlation_headers(correlation_id)  # for every follow-up call
validate_event(event)  # raises AuditEventError naming fields, never values
```

## Development

Requirements: [uv](https://docs.astral.sh/uv/) and Node.js 22 or later.

```sh
make bootstrap   # uv sync --locked, npm ci
make lint        # ruff, mypy, yamllint, shellcheck, typecheck, wording, licenses
make test        # pytest
```

## Repository checks

The kit ships the checks every papaia repository runs in CI:

```sh
# Dependency licenses against the shared policy (Python environment of the
# project, npm lock files, or JSON records)
uv run --locked papaia-kit licenses check --python-project . --npm-lock js/package-lock.json

# Regenerate THIRD_PARTY_LICENSES.md (CI runs the same with --check)
uv run --locked papaia-kit licenses render --python-project . --npm-lock js/package-lock.json

# Denied terms in tracked and new files
uv run --locked papaia-kit repo words

# Author, committer, sign-off and wording of every commit in a range
uv run --locked papaia-kit repo commits origin/main..HEAD
```

## Catalog reader

`papaia_kit.catalog` is the one reader of the platform catalog
(`platform/services.json`) and the group list (`platform/groups.json`). It
checks size, strict JSON, the schema, unique ids and every entry's
`content_hash` (RFC 8785), keeps the last valid state when a file is invalid,
reports added, changed and removed entries, and derives the switcher with
`visible_modules(catalog, roles)` and link states with `link_state`. Behaviour
and shared vectors (`contract/vectors/`) are described in
`contract/catalog-reader.md`.

```python
from papaia_kit.catalog import ServicesReader, visible_modules

reader = ServicesReader("/etc/papaia/platform/services.json")
catalog = reader.get()  # checks the file at most every 30 s
if catalog is not None:
    switcher = visible_modules(catalog, id_token_claims["roles"])
```

## Check chain

`papaia_kit.authz.CheckChain` checks every bearer token on the server: RS256 or
ES256 signature against the realm keys, exact issuer, access token type, one audience (several
only for `trust: platform` and the chat client), `azp` in the allow list
`azp-allowlist.json` of the own audience (an empty list refuses every token),
identity kind, revocation list (`global_since`, revoked `sub`), module role and
the effect released for the `azp`. The `scope` claim is never a rights source.
A refusal raises `AuthzDenied` with an error envelope and hands one
`papaia.audit/1` row with result `denied` to the audit writer. `origin_azp`
comes from the configured upstream origins; the `X-Papaia-Origin-Azp` header is
information only, a mismatch is recorded as `origin_header_mismatch`. Details:
`contract/authz.md`.

## Conformance suites

`papaia-kit conformance <suite>` runs a conformance suite and writes JUnit XML
with `--junit`; every module runs the suites for the contract surfaces it
provides or consumes in its own CI. Checks, driver protocol and recording format
are described in `contract/conformance.md`.

```sh
# Section exposes: of an add-on: schema, naming register, checks beyond the schema
uv run --locked papaia-kit conformance manifest papaia-app.yaml --compose docker-compose.yml --junit conformance-manifest.xml

# The exposes.yaml of core profiles (no module name)
uv run --locked papaia-kit conformance manifest --core-profile src/*/*/exposes.yaml --junit conformance-manifest.xml

# Shared catalog reader vectors against the kit reader, or a reader behind a driver command
uv run --locked papaia-kit conformance catalog-consumer --junit conformance-catalog.xml

# A provider recording against its format and the pinned digest
uv run --locked papaia-kit conformance recording tests/golden/probe/recording.json --pin sha256:<digest>
```

`papaia-kit conformance realm` checks the separation rule of the realm: the
clients with token exchange and the audiences (including audiences from client
roles) intersect in exactly `{papaia-data}`. It reads a realm export or, with
the token of a read-only admin account, the admin API:

```sh
uv run --locked papaia-kit conformance realm --export realm-export.json --junit conformance-realm.xml
PAPAIA_KIT_ADMIN_TOKEN=... uv run --locked papaia-kit conformance realm --admin-url https://id.example.org --junit conformance-realm.xml
```

## Naming register

`papaia_kit.names` holds the binding names of audiences, exchange scopes,
clients, roles, service accounts, core services and core networks, each with its
owning repository, plus the rule for new names and the list of removed names.
`exchange_scope(audience)` is the only way to build `aud-<audience>`;
`person_id(claims)` applies the person identifier rule (`sub`). Rules, removed
names and the `papaia-kit names` commands are described in `contract/names.md`.

CI also scans the full history for secrets (`make secrets`, gitleaks) and the
lock files for known vulnerabilities (`make vulns`, osv-scanner); both tools are
pinned by version and sha256 in the workflow.

### Python dependencies

`--python-project` reads every third-party package of the project's `uv.lock`
and takes its license from the project's environment, so the command must run
in that environment (`uv run --locked` inside the project, or the environment
named by `UV_PROJECT_ENVIRONMENT`); otherwise it fails. It also fails for every
locked package that is missing from the environment or installed at another
version. A package that an environment marker excludes on the checking platform
needs a `[[verified]]` entry.

Scopes: the closure of the dependencies and of the extras is `runtime`;
dependency groups named `test`, `tests` or `testing` are `test`; every other
group, and extras named like a development group (`dev`, `lint`, `docs`,
`typing`, `test`), are `build`. A package reached from several of them takes
the strictest scope (runtime, then build, then test).

The license is read from `License-Expression`, then `License`, then the license
classifiers, plus the files in the `licenses/` folder of the dist-info. Several
license classifiers are combined with AND. A `License` field that is neither a
known name nor an SPDX expression is never dropped: next to classifiers it adds
`LicenseRef-unparsed-license-field`; only pure pointers such as `see LICENSE` or
`UNKNOWN` give way to the classifiers. GNU GPL, LGPL or AGPL named in the license
files (any letter case; fixed passages of the PSF and MPL-2.0 texts excepted)
adds `LicenseRef-GPL-family-text-in-license-files` unless every choice of the
expression already includes a GPL-family license. These parts, and classifiers
without a version (`BSD License`, `Apache Software License`), need a
`[[verified]]` entry.

### Denied terms

`repo words` reports tool and vendor names, private tooling and key prefixes.
A few fixed contexts that name no tool are allowed (HTTP header names, key
daemons, the CSS pointer-shape property and utility classes, attribute access
on code objects); see `ALLOWED_CONTEXTS_B64` in `py/papaia_kit/repo`.

## License policy

`policy/license-policy.toml` sorts SPDX identifiers into classes and decides
per scope (`runtime`, `build`, `test`, `service`) which classes are allowed,
allowed only with an exception, or denied. In short:

1. Own code and own images use permissive licenses only (fonts OFL-1.1, data
   and icons CC-BY-4.0 with attribution).
2. Weak copyleft only unmodified, as a separate file or dynamically loaded,
   with an exception entry and an ADR per package.
3. GPL, AGPL, SSPL, BUSL, Elastic, RSAL, non-commercial or no-derivatives terms
   and unknown licenses never enter own code or images.
4. Third-party services that run separately (own container, network protocols
   only): permissive and weak copyleft freely; GPL and AGPL only unmodified with
   source provision; source-available licenses only with written approval of
   the owner; proprietary only in tests or when procured by the operator.
5. Build and test tools may carry any free license as long as they never enter
   an artefact.

Exceptions live in each repository's `license-exceptions.toml`: one entry per
package and exact version with scope, reason, ADR, expiry date and approval. An
exception never lifts a denied class. Empty or ambiguous package metadata is
resolved with a `[[verified]]` entry naming the https source where the license
was checked.

## Error envelope

Every module answers errors with one envelope, `schemas/error.v1.schema.json`:
the body of an `application/problem+json` response (RFC 9457) or the
`error.data` of an MCP JSON-RPC error.

```json
{
  "type": "https://schemas.papaia.dev/errors/forbidden_or_not_found",
  "title": "Nicht gefunden oder nicht erlaubt",
  "status": 404,
  "code": "PK-ACCESS-001",
  "class": "forbidden_or_not_found",
  "message": "Der Inhalt ist nicht vorhanden oder nicht für Sie freigegeben.",
  "hint": "Fragen Sie Ihre Ansprechstelle, wenn Sie Zugriff brauchen.",
  "correlation_id": "c0a8-4e2f-91",
  "retryable": false
}
```

| Class | HTTP | Retryable |
|---|---|---|
| `unauthenticated` | 401 | no |
| `forbidden_or_not_found` | 404 (default) or 403; the target decides, the answer never tells whether the object exists | no |
| `invalid_input` | 422 (default) or 400 | no |
| `conflict` | 409 (default) or 412 | no |
| `rate_limited` | 429, `retry_after` and `Retry-After` required | yes |
| `upstream_unavailable` | 503 (default), 502 or 504; `retry_after` optional | yes |
| `identity_revoked` | 401 | no |
| `class_exceeded` | 403 | no |
| `contract_mismatch` | 409 | no |
| `budget_exceeded` | 429 | no |
| `internal_error` | 500; generic class of every unknown code | no |

Module codes (`<MODULE>-<AREA>-<NR>`, modules `FLOW`, `DATA`, `STUDIO`,
`ASSIST`, `ME`, `CONNECTIONS`, `MCP`; `PK` is the kit) map to exactly one class
in `contract/errors.yaml`. A well-formed code that is not listed keeps its name
and gets the class and texts of `PK-INTERNAL-001`; a malformed code is replaced
by `PK-INTERNAL-001`.

```python
from papaia_kit.errors import build_envelope, display_text, display_text_for, parse_envelope

# Sending side
envelope = build_envelope("PK-ACCESS-001", correlation_id=request_correlation_id, lang="de")
response_body, response_headers = envelope.to_dict(), envelope.http_headers()

text = display_text(
    "PK-ACCESS-001", correlation_id=envelope.correlation_id, params={"contact": "die IT-Abteilung"}
)
text.parts()  # (what happened + consequence, what to do, "Kennung: c0a8-4e2f-91")

# Receiving side
received = parse_envelope(json_body)  # strict; raises ValueError
shown = display_text_for(received, lang="de")  # the only way to show it to a person
```

- On the sending side `title`, `message` and `hint` come only from
  `contract/messages/codes.{de,en}.yaml`; `build_envelope` takes no free text.
- On the receiving side, never show the received `title`, `message` or
  `hint`. `parse_envelope` rejects texts with a forbidden pattern or a control,
  format (bidi, zero-width), private-use or separator character, and a known
  code that carries another class; a well-formed unknown code may carry any
  class. Only `display_text_for(received)` produces text for a person: it
  rebuilds all three parts from `code` and `class` (an unknown code gets the
  texts of the kit code of its class). Together these keep source content,
  credentials and raw server or model output away from people, also when the
  other side is faulty or foreign.
- A missing or invalid correlation id (more than 64 characters, other than
  `[A-Za-z0-9-]`, or shaped like a token or prefixed key) is replaced by a new
  UUIDv7. The envelope uses the same rule as `papaia_kit.correlation` and the
  audit schema (`contract/audit.md`).
- Placeholder values (`{contact}`, `{role}`, `{n}`, `{step}`) come from
  configuration (`branding.contact`, role names of the interface) or from names
  the person may see anyway (a workflow step, a count), never from the content,
  title or owner of a source object. They are length-checked, must pass the
  forbidden patterns and must not contain control, format, private-use or
  separator characters. `check_params` raises on a bad value (use it when
  loading configuration); `display_text`, `display_text_for` and
  `build_envelope` drop bad values instead, so the error path never fails:
  `{contact}` falls back to `contact_default`, `{role}` to the reviewer role of
  the code's module (`Studio-Prüfer`, `Flow-Prüfer`, `Data-Prüfer`, else
  `Prüfer`). Parts 1 and 2 only use these two placeholders; a consequence
  sentence without its `{n}` or `{step}` falls back to its `_unnamed` variant
  or is left out.
- `contract/messages/consequences.{de,en}.yaml` holds the closed list of
  consequence sentences that a code may append to part 1.
- `contract/forbidden-patterns.yaml` lists patterns that never appear in visible
  text (codes outside part 3, a status code on its own, identifiers and key
  names, stack traces, opaque values); `find_forbidden_patterns(text)` applies
  it, and the tests run it over every text of the catalog.

## Token exchange

`papaia_kit.exchange` is the only builder of token exchange requests: RFC 8693
with `audience=<a>` and `scope=aud-<a>`, exactly one audience per token. A
received token is exchanged further only for audiences declared as `downstream`
(chain holder only), with the informational header `X-Papaia-Origin-Azp`.
Exchanged tokens are cached per `sub` and audience and never beyond their
lifetime; a refusal after revocation is `identity_revoked`, and modules call
`forget(sub)` on the lifecycle signal. The chain holder never exchanges a token
of its own. Client authentication is `private_key_jwt`, a client secret only as
a fallback. Details in `contract/exchange.md`.

## Releases and pinning

- Versions follow Semantic Versioning; tags are `vX.Y.Z`.
- The Python package and the TypeScript package always carry the same version.
- Every consumer pins the kit by exact version **and** sha256 digest of the
  released artefact (wheel or tarball), for example in `pyproject.toml`:
  `papaia-kit @ https://<release host>/papaia_kit-0.1.0-py3-none-any.whl#sha256=<digest>`.
- Images that contain the kit carry the label `de.fidonis.platform-kit=<version>`.

## License

Apache License 2.0, see `LICENSE` and `NOTICE`. Third-party components are
listed in `THIRD_PARTY_LICENSES.md`.
