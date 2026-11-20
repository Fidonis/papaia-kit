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
| `testing/` | Test doubles and fixtures for module test suites |
| `probe-addon/` | Minimal example add-on proving the contract end to end |

Python subpackages: `catalog`, `exchange`, `authz`, `audit`, `erasure`,
`errors`, `assertion`, `conformance`, `names`, `ui`, plus `licenses` and `repo`
for the repository checks below.

`papaia_kit.data_classes` reads the one data class scale
(`schemas/data-classes.json`) and compares classes by their order; see
`contract/data-classes.md`.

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
