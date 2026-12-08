"""Run-record integrity: canonical serialization, hashing, write-once
storage, read-back verification, and supersession.

Frozen rules:
  - Canonical serialization: reviewbench.canon.canonical_json (sort_keys,
    compact separators, UTF-8, no native floats).
  - record_hash = "sha256:" + sha256(canonical_json(record minus the
    "record_hash" key)).hexdigest(). The field is removed entirely before
    hashing (not set to null/""), and appended only after the hash is
    computed.
  - Write-once: a run_id may only be written once (exclusive create).
  - Read-back verification: every load recomputes the hash; a mismatch
    raises RunRecordIntegrityError, and the record is excluded from
    aggregation, flagged rather than silently dropped.
  - Supersession: a correction is a new record with a fresh run_id and
    supersedes=<old_run_id>. The old record is never edited or deleted.
    No database — flat JSON files on disk.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from reviewbench.canon import canonical_json


class RunRecordIntegrityError(Exception):
    """Raised when a loaded run record's stored hash does not match the
    hash recomputed from its own content."""


class RunRecordAlreadyExistsError(Exception):
    """Raised on an attempt to write a run_id that already has a stored
    record. Run records are write-once."""


def compute_record_hash(record: dict[str, Any]) -> str:
    """Compute the record hash: sha256 over the canonical serialization of
    every field except 'record_hash', which is excluded entirely (not
    nulled) before hashing."""
    payload = {k: v for k, v in record.items() if k != "record_hash"}
    digest = hashlib.sha256(canonical_json(payload)).hexdigest()
    return f"sha256:{digest}"


def finalize_record(record: dict[str, Any]) -> dict[str, Any]:
    """Return a new record dict with 'record_hash' computed and appended.
    Does not mutate the input dict. Any pre-existing 'record_hash' key on
    the input is ignored when computing the hash (excluded, per the rule
    above), then overwritten in the output."""
    record_hash = compute_record_hash(record)
    finalized = dict(record)
    finalized["record_hash"] = record_hash
    return finalized


def verify_record(record: dict[str, Any]) -> bool:
    """Return True iff the record's stored 'record_hash' matches the hash
    recomputed from its other fields."""
    if "record_hash" not in record:
        return False
    expected = compute_record_hash(record)
    return record["record_hash"] == expected


@dataclass
class RunRecordStore:
    """Flat-file, write-once run record storage. One JSON file per
    run_id, named ``<run_id>.json``, inside ``directory``. No database."""

    directory: Path

    def __post_init__(self) -> None:
        self.directory = Path(self.directory)
        self.directory.mkdir(parents=True, exist_ok=True)

    def _path_for(self, run_id: str) -> Path:
        return self.directory / f"{run_id}.json"

    def write(self, record: dict[str, Any]) -> dict[str, Any]:
        """Finalize (compute+attach record_hash) and write a record.

        Raises RunRecordAlreadyExistsError if this run_id has already been
        written. Never overwrites an existing file.
        """
        run_id = record.get("run_id")
        if not run_id or not isinstance(run_id, str):
            raise ValueError("record must have a non-empty string 'run_id'")

        finalized = finalize_record(record)
        path = self._path_for(run_id)
        serialized = canonical_json(finalized)

        try:
            # Exclusive create: fails if the file already exists. This is
            # the write-once enforcement mechanism — no in-place overwrite
            # is possible through this method.
            with open(path, "xb") as fh:
                fh.write(serialized)
        except FileExistsError:
            raise RunRecordAlreadyExistsError(
                f"run record already exists for run_id={run_id!r}; "
                "run records are write-once — write a new record with "
                "'supersedes' set to correct it instead"
            ) from None

        return finalized

    def read(self, run_id: str) -> dict[str, Any]:
        """Load and verify a record by run_id.

        Raises RunRecordIntegrityError if the stored hash does not match
        the recomputed hash (e.g. the file was tampered with or
        corrupted). Raises FileNotFoundError if no such run_id exists.
        """
        path = self._path_for(run_id)
        with open(path, "r", encoding="utf-8") as fh:
            record = json.load(fh)

        if not verify_record(record):
            raise RunRecordIntegrityError(
                f"run record integrity check failed for run_id={run_id!r}: "
                "stored record_hash does not match recomputed hash"
            )
        return record

    def exists(self, run_id: str) -> bool:
        return self._path_for(run_id).exists()

    def list_run_ids(self) -> list[str]:
        return sorted(p.stem for p in self.directory.glob("*.json"))
