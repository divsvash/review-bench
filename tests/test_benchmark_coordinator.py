"""End-to-end coordinator tests on a synthetic mini-dataset + private fixtures."""

import itertools
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from reviewbench.benchmark.adapters import (
    AdapterResult,
    AlwaysFlagEverything,
    AlwaysFlagNothing,
    CaseInput,
    ManualCaptureAdapter,
)
from reviewbench.benchmark.coordinator import (
    BenchmarkAbortError,
    SessionConfig,
    load_private_expectations,
    run_session,
)
from reviewbench.dataset.packaging import generate_unified_diff, registry_bytes
from reviewbench.run_record import RunRecordAlreadyExistsError, RunRecordStore

SEEDED = "c_aaaa0001"
CLEAN = "c_bbbb0002"
THIRD = "c_cccc0003"
BASE = "def add(a, b):\n    return a + b\n"
DEFECTIVE = "def add(a, b):\n    return a - b\n"
CLEAN_HEAD = "def _sum(a, b):\n    return a + b\n\n\ndef add(a, b):\n    return _sum(a, b)\n"
ORACLE = "from calc import add\n\n\ndef test_add_oracle():\n    assert add(2, 3) == 5\n    assert add(-1, 1) == 0\n"


def _write_case(root: Path, case_id: str, head: str):
    case = root / "cases" / case_id
    (case / "base").mkdir(parents=True)
    (case / "head").mkdir(parents=True)
    (case / "base" / "calc.py").write_text(BASE)
    (case / "head" / "calc.py").write_text(head)
    (case / "diff.patch").write_bytes(generate_unified_diff(BASE, head, "calc.py"))
    (case / "meta.json").write_text(
        json.dumps({"case_id": case_id, "files": ["calc.py"]}, sort_keys=True, indent=2) + "\n"
    )
    (case / "pr_description.txt").write_text("Refactor add.\n")


def _world(tmp_path: Path, oracle_text: str = ORACLE):
    dataset = tmp_path / "dataset"
    _write_case(dataset, SEEDED, DEFECTIVE)
    _write_case(dataset, CLEAN, CLEAN_HEAD)
    _write_case(dataset, THIRD, CLEAN_HEAD)
    (dataset / "registry.jsonl").write_bytes(registry_bytes([SEEDED, CLEAN, THIRD]))
    private = tmp_path / "private"
    (private / "ground_truth").mkdir(parents=True)
    (private / "oracle_tests").mkdir(parents=True)
    gt = [
        {"case_id": SEEDED, "status": "seeded", "category": "logic", "defect_id": "d_1",
         "file": "calc.py", "line_start": 2, "line_end": 2, "pair_id": "pair_x",
         "oracle_test_file": "seeded_oracle_test.py"},
        {"case_id": CLEAN, "status": "clean", "category": None, "defect_id": None,
         "file": "calc.py", "line_start": None, "line_end": None, "pair_id": "pair_x",
         "oracle_test_file": "seeded_oracle_test.py"},
        {"case_id": THIRD, "status": "clean", "category": None, "defect_id": None,
         "file": "calc.py", "line_start": None, "line_end": None, "pair_id": None,
         "oracle_test_file": "seeded_oracle_test.py"},
    ]
    (private / "ground_truth" / "ground_truth.json").write_text(json.dumps(gt))
    (private / "oracle_tests" / "seeded_oracle_test.py").write_text(oracle_text)
    store = RunRecordStore(tmp_path / "runs")
    return dataset, private, store


def _config(tmp_path, dataset, private, store, campaign="camp1"):
    times = itertools.count()
    base_time = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def clock():
        return base_time + timedelta(seconds=next(times))

    return SessionConfig(
        campaign_id=campaign,
        seed=7,
        dataset_root=dataset,
        private_dir=private,
        store=store,
        timeout_seconds=120.0,
        clock=clock,
    )


class RecordingNothing(AlwaysFlagNothing):
    def __init__(self, sink):
        self._sink = sink

    def review(self, case: CaseInput, budget):
        self._sink.append(case)
        return super().review(case, budget)


def test_nothing_session_end_to_end(tmp_path):
    dataset, private, store = _world(tmp_path)
    seen: list[CaseInput] = []
    pooled = run_session(_config(tmp_path, dataset, private, store), lambda: RecordingNothing(seen))

    # Adapter saw only CaseInput, with no private fields.
    assert len(seen) == 3
    for case in seen:
        assert set(CaseInput.__dataclass_fields__) == {
            "case_id", "base_files", "head_files", "diff_patch", "pr_description"
        }

    ids = store.list_run_ids()
    assert len(ids) == 5  # oracle campaign + 3 case runs + pooled
    campaign = store.read("r_oracle_camp1")
    assert campaign["record_type"] == "oracle_campaign"
    assert len(campaign["oracle_results"]) == 3

    for case_id in (SEEDED, CLEAN):
        rec = store.read(f"r_camp1_always_flag_nothing_{case_id}")
        assert rec["scored"] is True
        assert rec["oracle_campaign_run_id"] == "r_oracle_camp1"
        assert rec["oracle_campaign_record_hash"] == campaign["record_hash"]
        assert rec["oracle_case_result"]["case_id"] == case_id
        assert rec["presentation_order"] is not None
        assert rec["schedule_seed"] == 7
    seeded_rec = store.read(f"r_camp1_always_flag_nothing_{SEEDED}")
    assert seeded_rec["metrics"]["detection_recall"] == "0.0000"
    clean_rec = store.read(f"r_camp1_always_flag_nothing_{CLEAN}")
    assert clean_rec["metrics"]["detection_recall"] is None
    assert clean_rec["metrics"]["precision"] is None
    assert pooled["pooled"]["pooled_detection_recall"] == "0.0000"
    assert pooled["pooled"]["case_count"] == 3


def test_everything_session_redundant_and_fp(tmp_path):
    dataset, private, store = _world(tmp_path)
    run_session(_config(tmp_path, dataset, private, store), AlwaysFlagEverything)
    seeded_rec = store.read(f"r_camp1_always_flag_everything_{SEEDED}")
    assert seeded_rec["metrics"]["matched_count"] == 1
    assert seeded_rec["metrics"]["redundant_count"] == 2
    assert seeded_rec["metrics"]["false_positive_count"] == 0
    clean_rec = store.read(f"r_camp1_always_flag_everything_{CLEAN}")
    assert clean_rec["metrics"]["matched_count"] == 0
    assert clean_rec["metrics"]["false_positive_count"] >= 3
    assert clean_rec["metrics"]["redundant_count"] == 0


def test_adapter_crash_aborts_with_unscored_record(tmp_path):
    dataset, private, store = _world(tmp_path)

    class Crashing(AlwaysFlagNothing):
        def review(self, case, budget):
            return AdapterResult(status="crash", detail="boom")

    with pytest.raises(BenchmarkAbortError, match="crash"):
        run_session(_config(tmp_path, dataset, private, store), Crashing)
    ids = store.list_run_ids()
    assert len(ids) == 2  # campaign + 1 failure record; second case never ran
    failure_id = [i for i in ids if not i.startswith("r_oracle")][0]
    rec = store.read(failure_id)
    assert rec["scored"] is False
    assert rec["metrics"] is None
    assert rec["execution"]["status"] == "crash"


def test_oracle_mismatch_aborts_campaign_before_cases(tmp_path):
    bad_oracle = "from calc import add\n\n\ndef test_add_oracle():\n    assert add(2, 3) == -1\n"
    dataset, private, store = _world(tmp_path, oracle_text=bad_oracle)
    with pytest.raises(BenchmarkAbortError, match="oracle"):
        run_session(_config(tmp_path, dataset, private, store), AlwaysFlagNothing)
    assert store.list_run_ids() == []


def test_duplicate_session_refused_and_campaign_reused(tmp_path):
    dataset, private, store = _world(tmp_path)
    cfg = _config(tmp_path, dataset, private, store)
    run_session(cfg, AlwaysFlagNothing)
    # Unchanged inputs: the persisted campaign is reused (its results
    # are identical, not re-executed), then the duplicate case run is
    # refused by the write-once store.
    cfg2 = _config(tmp_path, dataset, private, store)
    with pytest.raises(RunRecordAlreadyExistsError):
        run_session(cfg2, AlwaysFlagNothing)
    assert len(store.list_run_ids()) == 5


def test_campaign_manifest_reuse_and_changed_input_rejection(tmp_path):
    import hashlib

    from reviewbench.benchmark.coordinator import ensure_oracle_campaign
    from reviewbench.canon import canonical_json

    dataset, private, store = _world(tmp_path)
    first = ensure_oracle_campaign(
        campaign_id="camp1", dataset_root=dataset, private_dir=private, store=store
    )
    assert first["input_manifest_sha256"] == hashlib.sha256(
        canonical_json(first["input_manifest"])
    ).hexdigest()
    assert first["input_manifest"]["cases"][SEEDED]["head/calc.py"]

    # Unchanged inputs: exact reuse, same hash and results.
    second = ensure_oracle_campaign(
        campaign_id="camp1", dataset_root=dataset, private_dir=private, store=store
    )
    assert second["record_hash"] == first["record_hash"]
    assert second["oracle_results"] == first["oracle_results"]

    # Changed head content under the same campaign ID: reject, no rerun.
    seeded_head = dataset / "cases" / SEEDED / "head" / "calc.py"
    seeded_head.write_text(seeded_head.read_text() + "# changed\n")
    with pytest.raises(BenchmarkAbortError, match="inputs differ"):
        ensure_oracle_campaign(
            campaign_id="camp1", dataset_root=dataset, private_dir=private, store=store
        )
    assert store.read("r_oracle_camp1")["record_hash"] == first["record_hash"]


def test_campaign_rejects_changed_oracle_test(tmp_path):
    from reviewbench.benchmark.coordinator import ensure_oracle_campaign

    dataset, private, store = _world(tmp_path)
    ensure_oracle_campaign(
        campaign_id="camp1", dataset_root=dataset, private_dir=private, store=store
    )
    oracle = private / "oracle_tests" / "seeded_oracle_test.py"
    oracle.write_text(oracle.read_text() + "# changed\n")
    with pytest.raises(BenchmarkAbortError, match="inputs differ"):
        ensure_oracle_campaign(
            campaign_id="camp1", dataset_root=dataset, private_dir=private, store=store
        )


def test_campaign_rejects_changed_ground_truth(tmp_path):
    from reviewbench.benchmark.coordinator import ensure_oracle_campaign

    dataset, private, store = _world(tmp_path)
    ensure_oracle_campaign(
        campaign_id="camp1", dataset_root=dataset, private_dir=private, store=store
    )
    gt_path = private / "ground_truth" / "ground_truth.json"
    rows = json.loads(gt_path.read_text())
    rows[0]["category"] = "boundary"
    gt_path.write_text(json.dumps(rows))
    with pytest.raises(BenchmarkAbortError, match="inputs differ"):
        ensure_oracle_campaign(
            campaign_id="camp1", dataset_root=dataset, private_dir=private, store=store
        )


def test_malformed_output_is_scored_not_infra_failure(tmp_path):
    dataset, private, store = _world(tmp_path)

    class Malformed(AlwaysFlagNothing):
        reviewer_id = "malformed_reviewer"

        def review(self, case, budget):
            return AdapterResult(status="ok", raw_output="not json at all")

    run_session(_config(tmp_path, dataset, private, store), Malformed)
    seeded = store.read(f"r_camp1_malformed_reviewer_{SEEDED}")
    assert seeded["scored"] is True
    assert seeded["metrics"]["malformed_record_count"] == 1
    assert seeded["parse_error"] is not None


def test_manual_session_provenance_recorded(tmp_path):
    dataset, private, store = _world(tmp_path)
    factory = lambda: ManualCaptureAdapter(  # noqa: E731
        reviewer_id="manual_reviewer",
        adapter_version="1.0",
        raw_output_by_case={SEEDED: "[]", CLEAN: "[]", THIRD: "[]"},
        operator_id="op_42",
        source_interface="web-ui",
        model_version="model-x 2.0",
        capture_timestamp="2026-01-02T00:00:00+00:00",
    )
    cfg = _config(tmp_path, dataset, private, store)
    cfg.timeout_seconds = None
    run_session(cfg, factory)
    rec = store.read(f"r_camp1_manual_reviewer_{SEEDED}")
    assert rec["execution"]["metadata"]["operator_id"] == "op_42"
    assert rec["execution"]["metadata"]["model_version"] == "model-x 2.0"
    assert rec["execution"]["budget_timeout_seconds"] is None


def test_adapter_exception_produces_unscored_failure_and_aborts(tmp_path):
    dataset, private, store = _world(tmp_path)
    calls: list[str] = []

    class Exploding(AlwaysFlagNothing):
        reviewer_id = "exploding_reviewer"

        def review(self, case, budget):
            calls.append(case.case_id)
            raise RuntimeError("kaboom")

    with pytest.raises(BenchmarkAbortError, match="RuntimeError"):
        run_session(_config(tmp_path, dataset, private, store), Exploding)
    assert len(calls) == 1  # later cases never executed
    ids = store.list_run_ids()
    assert len(ids) == 2  # campaign + failure record, no pooled
    failure_id = [i for i in ids if not i.startswith("r_oracle")][0]
    rec = store.read(failure_id)
    assert rec["scored"] is False
    assert rec["metrics"] is None
    assert rec["valid_findings"] == []
    assert rec["execution"]["status"] == "crash"
    assert "RuntimeError: kaboom" in rec["execution"]["detail"]
    assert rec["reviewer_id"] == "exploding_reviewer"


def test_adapter_construction_exception_uses_unavailable_identity(tmp_path):
    dataset, private, store = _world(tmp_path)

    def bad_factory():
        raise RuntimeError("factory boom")

    with pytest.raises(BenchmarkAbortError, match="factory boom"):
        run_session(_config(tmp_path, dataset, private, store), bad_factory)
    ids = store.list_run_ids()
    assert len(ids) == 2
    failure_id = [i for i in ids if not i.startswith("r_oracle")][0]
    assert "unavailable" in failure_id
    rec = store.read(failure_id)
    assert rec["reviewer_id"] == "unavailable"
    assert rec["adapter_version"] == "unavailable"
    assert rec["scored"] is False
    assert "factory boom" in rec["execution"]["detail"]


def test_inconsistent_adapter_identity_aborts_without_pooled(tmp_path):
    dataset, private, store = _world(tmp_path)
    counter = {"n": 0}

    def factory():
        counter["n"] += 1
        adapter = AlwaysFlagNothing()
        if counter["n"] > 1:
            adapter.reviewer_id = "someone_else"  # instance attribute shadows class attr
        return adapter

    with pytest.raises(BenchmarkAbortError, match="identity changed"):
        run_session(_config(tmp_path, dataset, private, store), factory)
    ids = store.list_run_ids()
    # campaign + first ok case + identity-failure record; no pooled summary.
    assert len(ids) == 3
    assert not any(i.endswith("_pooled") for i in ids)
    failure_id = [i for i in ids if "someone_else" in i][0]
    rec = store.read(failure_id)
    assert rec["scored"] is False
    assert "identity changed" in rec["execution"]["detail"]


def test_load_private_expectations_shape(tmp_path):
    _, private, _ = _world(tmp_path)
    exps = load_private_expectations(private)
    assert exps[SEEDED].category == "logic"
    assert exps[CLEAN].status == "clean"
