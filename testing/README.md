# Test support

Test doubles and fixtures that modules use in their own test suites, such as the
test model service and recorded provider responses. Nothing in this directory is
used at runtime.

## Kit test issuer

`issuer/` is a minimal OIDC token issuer for the server suite
(`papaia-kit conformance server`) and other CI test stacks. It is never part
of a product image; see [`issuer/README.md`](issuer/README.md).

## Debian packages of the images

The three images of the kit (`probe-addon/`, `issuer/`, `pruefmodell/`) build on
`python:3.12-slim`, pinned by tag and digest. When the pinned digest still
carries a Debian package with a HIGH or CRITICAL finding that has a fixed
version, the final stage upgrades exactly that package to the fixed version
from the Debian archive (apt signature checks on), with a comment naming the
CVE; the step goes once the base digest carries the fix. No scanner exception
is added for such a finding.

`image_packages.py` checks a built image against the minimum versions
(`MINIMUM`; currently `libzstd1` for CVE-2026-124851 and `zlib1g` for
CVE-2026-85091). It starts the image once without network and compares with
`dpkg --compare-versions` inside the image:

```sh
python3 -I testing/image_packages.py --image papaia-kit-test-issuer:ci [--platform linux/arm64]
```

Exit codes: 0 all at or above the minimum, 1 a package older or missing (or
docker failed), 2 invalid arguments. CI runs it after each image build (jobs
`issuer-image`, `test-model-image`, `probe-image`).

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
