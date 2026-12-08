import json

import pytest

from reviewbench.canon import canonical_json
from reviewbench.run_record import (
    RunRecordAlreadyExistsError,
    RunRecordIntegrityError,
    RunRecordStore,
    compute_record_hash,
    finalize_record,
    verify_record,
)


def _sample_record(run_id: str = "r_2026-12-03T00-00-00Z_c1_reviewer_x_0") -> dict:
    return {
        "run_id": run_id,
        "schema_version": "1.0",
        "dataset_version": "0.1.0",
        "case_id": "c1",
        "reviewer_id": "reviewer_x",
        "raw_output": "[]",
        "parse_error": None,
        "valid_findings": [],
        "malformed_records": [],
        "supersedes": None,
    }


# --- canonical hashing --------------------------------------------------


def test_record_hash_excludes_record_hash_field_itself():
    record = _sample_record()
    h1 = compute_record_hash(record)
    # Including a (wrong) record_hash key must not change the computed hash,
    # since it is excluded entirely before hashing, not merely ignored-if-null.
    record_with_bogus_hash = dict(record, record_hash="sha256:deadbeef")
    h2 = compute_record_hash(record_with_bogus_hash)
    assert h1 == h2


def test_finalize_record_attaches_matching_hash():
    record = _sample_record()
    finalized = finalize_record(record)
    assert finalized["record_hash"] == compute_record_hash(record)
    assert verify_record(finalized) is True


def test_record_hash_is_deterministic_regardless_of_key_order():
    record = _sample_record()
    reordered = {k: record[k] for k in reversed(list(record.keys()))}
    assert compute_record_hash(record) == compute_record_hash(reordered)


def test_canonical_serialization_stability_for_hashing_input():
    record_a = _sample_record()
    record_b = {k: record_a[k] for k in reversed(list(record_a.keys()))}
    payload_a = {k: v for k, v in record_a.items() if k != "record_hash"}
    payload_b = {k: v for k, v in record_b.items() if k != "record_hash"}
    assert canonical_json(payload_a) == canonical_json(payload_b)


# --- tamper detection --------------------------------------------------


def test_verify_record_fails_on_missing_hash():
    record = _sample_record()
    assert verify_record(record) is False


def test_verify_record_fails_on_tampered_field():
    record = finalize_record(_sample_record())
    tampered = dict(record)
    tampered["reviewer_id"] = "someone_else"
    assert verify_record(tampered) is False


def test_verify_record_fails_on_single_character_mutation():
    record = finalize_record(_sample_record())
    tampered = dict(record)
    tampered["case_id"] = record["case_id"] + "x"
    assert verify_record(tampered) is False


# --- write-once / read-back / tampering on disk -------------------------


def test_write_then_read_round_trip(tmp_path):
    store = RunRecordStore(directory=tmp_path)
    record = _sample_record()
    written = store.write(record)
    loaded = store.read(record["run_id"])
    assert loaded == written
    assert verify_record(loaded) is True


def test_write_once_rejects_second_write_same_run_id(tmp_path):
    store = RunRecordStore(directory=tmp_path)
    record = _sample_record()
    store.write(record)
    with pytest.raises(RunRecordAlreadyExistsError):
        store.write(record)


def test_write_once_rejects_even_a_modified_payload_for_same_run_id(tmp_path):
    store = RunRecordStore(directory=tmp_path)
    run_id = "r_dup"
    store.write(_sample_record(run_id=run_id))
    modified = _sample_record(run_id=run_id)
    modified["raw_output"] = "[1,2,3]"
    with pytest.raises(RunRecordAlreadyExistsError):
        store.write(modified)


def test_read_raises_integrity_error_on_corrupted_file(tmp_path):
    store = RunRecordStore(directory=tmp_path)
    record = _sample_record()
    store.write(record)
    path = tmp_path / f"{record['run_id']}.json"
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    on_disk["reviewer_id"] = "tampered"
    path.write_text(json.dumps(on_disk), encoding="utf-8")
    with pytest.raises(RunRecordIntegrityError):
        store.read(record["run_id"])


def test_read_raises_integrity_error_on_truncated_file(tmp_path):
    store = RunRecordStore(directory=tmp_path)
    record = _sample_record()
    store.write(record)
    path = tmp_path / f"{record['run_id']}.json"
    original = path.read_text(encoding="utf-8")
    path.write_text(original[: len(original) // 2], encoding="utf-8")
    with pytest.raises((RunRecordIntegrityError, json.JSONDecodeError)):
        store.read(record["run_id"])


# --- supersession ---------------------------------------------------------


def test_supersession_never_overwrites_old_record(tmp_path):
    store = RunRecordStore(directory=tmp_path)
    original = _sample_record(run_id="r_original")
    store.write(original)

    correction = _sample_record(run_id="r_correction")
    correction["supersedes"] = "r_original"
    store.write(correction)

    # old record is untouched and still independently valid
    old_loaded = store.read("r_original")
    assert old_loaded["supersedes"] is None
    assert verify_record(old_loaded) is True

    new_loaded = store.read("r_correction")
    assert new_loaded["supersedes"] == "r_original"
    assert verify_record(new_loaded) is True

    # both are retrievable; nothing was deleted or edited in place
    assert set(store.list_run_ids()) == {"r_original", "r_correction"}
