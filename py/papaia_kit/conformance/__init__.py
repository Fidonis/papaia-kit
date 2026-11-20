"""Conformance suites for consumers and providers of the contract, with test vectors.

``papaia-kit conformance <suite>`` runs a suite and writes JUnit XML:

- ``manifest``: the section ``exposes:`` against the schema, names against the
  register and the checks beyond the schema (``contract/exposes.md``);
- ``catalog-consumer``: the shared catalog reader vectors against the kit reader
  or a module's own reader behind a driver command;
- ``recording``: a provider recording against its format and a pinned digest.

See ``contract/conformance.md``.
"""

from papaia_kit.conformance.catalog_consumer import (
    CommandDriver,
    DriverError,
    DriverFactory,
    KitReaderDriver,
    Observation,
    ReaderDriver,
    run_catalog_consumer,
)
from papaia_kit.conformance.ecma_regex import ecma_pattern_error
from papaia_kit.conformance.manifest import (
    DELEGATION_HOLDERS,
    MANIFEST_CHECKS,
    DelegationHolder,
    ManifestError,
    check_manifest_documents,
    check_manifest_files,
    load_compose_volumes,
    load_manifest,
)
from papaia_kit.conformance.recording import (
    RECORDING_FORMAT,
    RecordingError,
    check_recording_file,
    dump_recording,
    load_recording,
    recording_digest,
)
from papaia_kit.conformance.result import Case, SuiteResult, junit_xml

__all__ = [
    "DELEGATION_HOLDERS",
    "MANIFEST_CHECKS",
    "RECORDING_FORMAT",
    "Case",
    "CommandDriver",
    "DelegationHolder",
    "DriverError",
    "DriverFactory",
    "KitReaderDriver",
    "ManifestError",
    "Observation",
    "ReaderDriver",
    "RecordingError",
    "SuiteResult",
    "check_manifest_documents",
    "check_manifest_files",
    "check_recording_file",
    "dump_recording",
    "ecma_pattern_error",
    "junit_xml",
    "load_compose_volumes",
    "load_manifest",
    "load_recording",
    "recording_digest",
    "run_catalog_consumer",
]
