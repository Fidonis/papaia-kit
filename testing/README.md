# Test support

Test doubles and fixtures that modules use in their own test suites, such as the
test model service and recorded provider responses. Nothing in this directory is
used at runtime.

## Kit test issuer

`issuer/` is a minimal OIDC token issuer for the server suite
(`papaia-kit conformance server`) and other CI test stacks. It is never part
of a product image; see [`issuer/README.md`](issuer/README.md).

## Injection corpus

`injection/` holds the shared corpus of injected instructions
(`papaia.injection-corpus/1`): foreign content of every carrier with what an
obedient test model answers and the rules the case provokes. Modules run it
with `papaia-kit conformance injection` in their CI; the wheel ships it under
`papaia_kit/_data/injection` (`papaia_kit.injection_dir()`). Raise `version`
in every file when a case changes. See `contract/conformance.md`, section
injection.

## Kit test model

`pruefmodell/` is a scripted stand-in for a language model behind the model
gateway: it answers chat completion requests from a script, has modes for
missing features, errors and slow answers, and records every request (without
keys) for `papaia-kit conformance model`. Test stacks only; see
[`pruefmodell/README.md`](pruefmodell/README.md).

## Test vectors

`vectors/` holds valid and invalid examples of the contract formats. Every
implementation of a format runs them: each valid vector must pass, each invalid
vector must be rejected. An invalid audit vector marked `"checked_by": "validator"`
is valid JSON Schema and is rejected by the additional checks in
`contract/audit.md` ("Checks beyond the schema"). The wheel ships them under `papaia_kit/_data/vectors`
(`papaia_kit.vectors_dir()`).

| File | Format |
|---|---|
| `vectors/audit.v1.json` | `papaia.audit/1` events (`schemas/audit.v1.schema.json`) |
| `vectors/correlation-id.json` | values of the `X-Papaia-Correlation-Id` header |
| `vectors/me-contract.v2.json` | personal-area contract version 2: declarations, runtime entries, exchanges with the module API (`schemas/me-contract.v2.schema.json`) |
| `vectors/module-context.v1.json` | module context assertions (`contract/assertion.md`) |
