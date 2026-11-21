"""Erasure journal writer: the single writer of the erasure journal.

Every module with personal data writes one journal through this package
(sicherheit §4.9, RE-06): one JSON line per deletion or delivery at
``<backup target>/erasure-journal/<module>.jsonl``, a local copy in the volume
``papaia-erasure`` and an optional mirror. Lines carry references only:
``subject_ref`` is ``HMAC-SHA256(erasure-hmac, sub)``, ``object_ref`` names
the object. After a restore, :func:`replay` applies the journal again; only
``papaia-ctl restore``, ``rollback``, ``recover-snapshot`` and the core start
gate call it.
"""

from papaia_kit.erasure._entry import (
    JOURNAL_SCHEMA,
    ErasureKey,
    JournalConflictError,
    JournalCorruptError,
    JournalEntry,
    JournalError,
    JournalGapError,
    JournalUnavailableError,
    Kind,
)
from papaia_kit.erasure._journal import (
    ErasureJournal,
    JournalRead,
    JournalStatus,
    PlaceState,
    read_journal,
)
from papaia_kit.erasure._replay import ReplayError, ReplayResult, ReplayTrigger, replay

__all__ = [
    "JOURNAL_SCHEMA",
    "ErasureJournal",
    "ErasureKey",
    "JournalConflictError",
    "JournalCorruptError",
    "JournalEntry",
    "JournalError",
    "JournalGapError",
    "JournalRead",
    "JournalStatus",
    "JournalUnavailableError",
    "Kind",
    "PlaceState",
    "ReplayError",
    "ReplayResult",
    "ReplayTrigger",
    "read_journal",
    "replay",
]
