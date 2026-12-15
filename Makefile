# papaia-kit developer entry points. CI calls the same targets, so a green
# `make lint test` locally means a green pipeline.

SHELL := bash
.SHELLFLAGS := -euo pipefail -c
.DEFAULT_GOAL := help
MAKEFLAGS += --no-builtin-rules

# `--locked` fails when uv.lock is out of date instead of silently rewriting it.
UV_RUN ?= uv run --locked
KIT := $(UV_RUN) papaia-kit
LICENSE_INPUTS := --python-project . --npm-lock js/package-lock.json

SHELLCHECK_IMAGE ?= docker.io/koalaman/shellcheck:v0.11.0@sha256:61862eba1fcf09a484ebcc6feea46f1782532571a34ed51fedf90dd25f925a8d
# A local shellcheck is used when installed; otherwise the pinned container.
SHELLCHECK ?= $(shell command -v shellcheck 2>/dev/null || echo 'docker run --rm -v "$(CURDIR):/mnt" -w /mnt $(SHELLCHECK_IMAGE)')

.PHONY: help
help: ## List available targets
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z0-9_-]+:.*## / {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

.PHONY: bootstrap
bootstrap: release-backend ## Install the Python and Node tool chains from the lock files
	uv sync --locked
	cd js && npm ci --ignore-scripts

.PHONY: lint
lint: lint-py lint-yaml lint-shell lint-ts check-words check-glossary check-messages check-static check-licenses check-notice check-tokens check ## Run every linter and repository check

.PHONY: lint-py
lint-py: ## ruff (lint and format check) and mypy --strict
	$(UV_RUN) ruff check .
	$(UV_RUN) ruff format --check .
	$(UV_RUN) mypy

.PHONY: lint-yaml
lint-yaml: ## yamllint
	$(UV_RUN) yamllint --strict .

.PHONY: lint-shell
lint-shell: ## shellcheck over every tracked shell script
	@files="$$(git ls-files '*.sh')"; \
	if [[ -z "$$files" ]]; then echo "lint-shell: no shell scripts"; \
	else xargs $(SHELLCHECK) --severity=warning <<<"$$files"; fi

.PHONY: lint-ts
lint-ts: ## TypeScript type check
	cd js && npm run --silent typecheck

.PHONY: check-words
check-words: ## Denied terms in tracked and new files
	$(KIT) repo words

.PHONY: check-glossary
check-glossary: ## Glossary against its schema, and the kit's own texts against the glossary
	$(KIT) words glossary
	$(KIT) words check --source templates --source docs --source mails --source messages

.PHONY: check-messages
check-messages: ## Forbidden patterns and language parity of the kit's message files
	$(KIT) messages check

.PHONY: check-static
check-static: ## Static suite over the kit's package and the probe server (exceptions in static-exceptions.toml)
	$(KIT) conformance static py/papaia_kit probe-addon/probe_mcp

.PHONY: check-licenses
check-licenses: ## Dependency licenses against the policy, plus the seeded-violation self test
	$(KIT) licenses check $(LICENSE_INPUTS) --report licenses-report.json
	@status=0; $(KIT) licenses check --records tests/fixtures/licenses/seeded-gpl.json >/dev/null 2>&1 || status=$$?; \
	if [[ $$status -ne 1 ]]; then \
		echo "check-licenses: seeded forbidden license not rejected (exit $$status)" >&2; exit 1; \
	fi; echo "check-licenses: seeded forbidden license rejected as expected"

.PHONY: check-notice
check-notice: ## THIRD_PARTY_LICENSES.md is current
	$(KIT) licenses render $(LICENSE_INPUTS) --media tokens/media.yaml --check

.PHONY: notice
notice: ## Regenerate THIRD_PARTY_LICENSES.md (dependencies and the bundled fonts and icons)
	$(KIT) licenses render $(LICENSE_INPUTS) --media tokens/media.yaml

.PHONY: tokens
tokens: ## Generate dist/ from tokens/ (stylesheets, Tailwind preset, fonts, icons), js/src/classes.ts and js/src/errors-data.ts
	$(UV_RUN) python tools/build.py
	$(UV_RUN) python tools/ts_classes.py
	$(UV_RUN) python tools/ts_errors.py
	$(UV_RUN) python tools/ts_shell.py

.PHONY: check-tokens
check-tokens: ## dist/, js/src/classes.ts and js/src/errors-data.ts are current and the colour pairs meet the WCAG contrast thresholds
	$(UV_RUN) python tools/build.py --check
	$(UV_RUN) python tools/ts_classes.py --check
	$(UV_RUN) python tools/ts_errors.py --check
	$(UV_RUN) python tools/ts_shell.py --check
	$(KIT) tokens contrast

# CONTRACT_DIR points the check at a copy of the generated files (tests); default: contract/.
CONTRACT_OUT = $(if $(CONTRACT_DIR),--out "$(CONTRACT_DIR)")

.PHONY: check
check: ## Generated contract files are current: specimen and base expected values, composed pages
	$(KIT) specimen expected --check $(CONTRACT_OUT)
	$(KIT) base expected --check $(CONTRACT_OUT)
	$(KIT) specimen pages --check $(CONTRACT_OUT)
	$(UV_RUN) python tools/error_vectors.py --check

.PHONY: specimen
specimen: ## Regenerate contract/specimen-expected.<theme>.json, base-expected.<theme>.json and examples/pages/
	$(KIT) specimen expected
	$(KIT) base expected
	$(KIT) specimen pages

.PHONY: test-browser
test-browser: ## pk-conform and pk-audit against the reference specimen page (needs the pinned Chromium)
	cd js && npm run --silent test:browser

.PHONY: shots
shots: ## Local review images of the specimen and composed pages (1440x900, 390x844, both themes) in shots/
	node js/tools/shots.ts --out shots

.PHONY: refimg
refimg: ## Reference images of release TAG (vX.Y.Z) for this platform; run in the pinned Playwright container
	@test -n "$(TAG)" || { echo "usage: make refimg TAG=vX.Y.Z"; exit 2; }
	node js/tools/refimg.ts --release "$(TAG)"

.PHONY: check-commits
check-commits: ## Author, committer, sign-off and wording for RANGE (e.g. origin/main..HEAD)
	@test -n "$(RANGE)" || { echo "usage: make check-commits RANGE=origin/main..HEAD"; exit 2; }
	$(KIT) repo commits "$(RANGE)"

.PHONY: secrets
secrets: ## Secret scan over the full git history (needs gitleaks on PATH)
	gitleaks git --redact --verbose --exit-code 1 .

.PHONY: vulns
vulns: ## Known vulnerabilities of the locked Python and JavaScript dependencies (needs osv-scanner on PATH)
	osv-scanner scan source --lockfile uv.lock --lockfile js/package-lock.json

# Outside the repository: an environment that keeps the pinned build backend in the uv
# cache, so that the release build itself runs with uv build --offline.
BACKEND_ENV = $(shell uv cache dir)/papaia-kit-release-backend

.PHONY: release-backend
release-backend: ## Fetch the pinned build backend (release/build-constraints.txt, sha256) into the uv cache
	uv venv --quiet --allow-existing "$(BACKEND_ENV)"
	uv pip install --quiet --python "$(BACKEND_ENV)" --require-hashes -r release/build-constraints.txt

RELEASE_USAGE = usage: make $@ TAG=vX.Y.Z REGISTRY=/abs/path REFIMG=/abs/path/to/refimg

.PHONY: release
release: release-backend ## Build TAG (vX.Y.Z) into REGISTRY: wheel, sdist, npm package, images of REFIMG, SHA256SUMS, kit.lock
	@test -n "$(TAG)" -a -n "$(REGISTRY)" -a -n "$(REFIMG)" || { echo "$(RELEASE_USAGE)"; exit 2; }
	$(UV_RUN) python -I release/kit_release.py build --tag "$(TAG)" --registry "$(REGISTRY)" --refimg "$(REFIMG)"

.PHONY: release-dry-run
release-dry-run: release-backend ## Build and list the full artefact set of TAG with REFIMG; writes nothing
	@test -n "$(TAG)" -a -n "$(REGISTRY)" -a -n "$(REFIMG)" || { echo "$(RELEASE_USAGE)"; exit 2; }
	$(UV_RUN) python -I release/kit_release.py build --dry-run --tag "$(TAG)" --registry "$(REGISTRY)" --refimg "$(REFIMG)"

.PHONY: release-verify
release-verify: release-backend ## Rebuild TAG locally and compare it with the registry REGISTRY
	@test -n "$(TAG)" -a -n "$(REGISTRY)" || { echo "usage: make release-verify TAG=vX.Y.Z REGISTRY=/abs/path"; exit 2; }
	$(UV_RUN) python -I release/kit_release.py verify --tag "$(TAG)" --registry "$(REGISTRY)"

.PHONY: test
test: ## Unit tests (Python and TypeScript)
	$(UV_RUN) python -m pytest
	cd js && npm run --silent test

# Not in uv.lock: only the PostgreSQL tests use it (LGPL-3.0, never shipped).
PSYCOPG = psycopg[binary]==3.2.10

.PHONY: test-postgres
test-postgres: ## Audit outbox tests on PostgreSQL (PAPAIA_KIT_TEST_POSTGRES_DSN; skipped in make test)
	@test -n "$(PAPAIA_KIT_TEST_POSTGRES_DSN)" || { echo "usage: make test-postgres PAPAIA_KIT_TEST_POSTGRES_DSN=postgresql://user:password@host:port/db"; exit 2; }
	PAPAIA_KIT_TEST_POSTGRES_DSN="$(PAPAIA_KIT_TEST_POSTGRES_DSN)" $(UV_RUN) --with "$(PSYCOPG)" python -m pytest -rs tests/test_audit_postgres.py

.PHONY: probe-live
probe-live: ## Probe add-on in Docker: install, server suite, uninstall, residue check (PROJECT, PORT, SUBNET)
	$(UV_RUN) python -I probe-addon/testing/live_check.py $(if $(PROJECT),--project "$(PROJECT)") \
		$(if $(PORT),--port "$(PORT)") $(if $(SUBNET),--subnet "$(SUBNET)")
