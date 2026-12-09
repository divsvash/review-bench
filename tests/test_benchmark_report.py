"""Report generator tests on synthetic run records (no real answers)."""

import json
from pathlib import Path

import pytest

from reviewbench.benchmark.report import ReportError, build_report, main
from reviewbench.run_record import RunRecordStore

SEEDED = "c_aaaa0001"
CLEAN = "c_bbbb0002"
ORDER = [SEEDED, CLEAN]


def _r(num, den):
    return None if den == 0 else f"{num / den:.4f}"


def _metrics(case_id, defect, detected, matched, fp, matched_cat, cat, loc, redundant, malformed):
    pden = matched + fp
    return {
        "case_id": case_id,
        "defect_count": defect,
        "detected_count": detected,
        "matched_count": matched,
        "false_positive_count": fp,
        "matched_and_category_correct_count": matched_cat,
        "category_correct_count": cat,
        "localization_counts": {"exact": loc[0], "partial": loc[1], "file_only": loc[2]},
        "redundant_count": redundant,
        "malformed_record_count": malformed,
        "detection_recall": _r(detected, defect),
        "precision": _r(matched, pden),
        "precision_strict": _r(matched_cat, pden),
        "category_accuracy": _r(cat, detected),
        "localization_accuracy": _r(loc[0], detected),
    }


def _world(tmp_path, *, pooled_override=None):
    store = RunRecordStore(tmp_path / "store")
    campaign = {
        "record_type": "oracle_campaign",
        "run_id": "r_oracle_camp1",
        "schema_version": "1.0",
        "campaign_id": "camp1",
        "backend": "local-subprocess",
        "input_manifest": {},
        "input_manifest_sha256": "x",
        "oracle_results": [
            {"case_id": SEEDED, "expected_pass": False, "observed_pass": False,
             "timed_out": False, "exit_code": 1, "backend": "local-subprocess",
             "command": ["python", "-m", "pytest", "oracle.py"], "stdout": "", "stderr": "",
             "duration_seconds": "1.000000", "python_executable": "python", "python_version": "3.14.4"},
            {"case_id": CLEAN, "expected_pass": True, "observed_pass": True,
             "timed_out": False, "exit_code": 0, "backend": "local-subprocess",
             "command": ["python", "-m", "pytest", "oracle.py"], "stdout": "", "stderr": "",
             "duration_seconds": "0.500000", "python_executable": "python", "python_version": "3.14.4"},
        ],
        "supersedes": None,
    }
    camp_final = store.write(campaign)
    metrics = [
        _metrics(SEEDED, 1, 1, 1, 1, 1, 1, (1, 0, 0), redundant=2, malformed=1),
        _metrics(CLEAN, 0, 0, 0, 2, 0, 0, (0, 0, 0), redundant=0, malformed=0),
    ]
    match_results = [
        {"case_id": SEEDED,
         "per_defect": [{"defect_id": "d1", "detected": True, "matched_finding_id": "f1",
                         "localization_tier": "exact", "category_correct": True}],
         "per_finding": []},
        {"case_id": CLEAN, "per_defect": [], "per_finding": []},
    ]
    case_run_ids = []
    for i, (cid, m, mr) in enumerate(zip(ORDER, metrics, match_results)):
        run_id = f"r_camp1_rev_{cid}"
        case_run_ids.append(run_id)
        store.write({
            "record_type": "case_run", "run_id": run_id, "schema_version": "1.0",
            "campaign_id": "camp1", "reviewer_id": "rev", "adapter_version": "1.0",
            "case_id": cid, "presentation_index": i, "presentation_order": ORDER,
            "schedule_seed": 7, "schedule_algorithm": "random.Random.shuffle-rejection-v1",
            "python_version": "3.14.4", "started_at": "t", "finished_at": "t",
            "execution": {"status": "ok"},
            "oracle_campaign_run_id": "r_oracle_camp1",
            "oracle_campaign_record_hash": camp_final["record_hash"],
            "oracle_case_result": {},
            "scored": True, "raw_output": "[]", "parse_error": None,
            "valid_findings": [], "malformed_records": [],
            "match_result": mr, "metrics": m, "supersedes": None,
        })
    pooled = {
        "case_count": 2,
        "pooled_defect_count": 1, "pooled_detected_count": 1,
        "pooled_matched_count": 1, "pooled_false_positive_count": 3,
        "pooled_matched_and_category_correct_count": 1,
        "pooled_category_correct_count": 1,
        "pooled_localization_counts": {"exact": 1, "partial": 0, "file_only": 0},
        "pooled_redundant_count": 2, "pooled_malformed_record_count": 1,
        "pooled_detection_recall": _r(1, 1), "pooled_precision": _r(1, 4),
        "pooled_precision_strict": _r(1, 4), "pooled_category_accuracy": _r(1, 1),
        "pooled_localization_accuracy": _r(1, 1),
    }
    if pooled_override:
        pooled.update(pooled_override)
    store.write({
        "record_type": "pooled_summary", "run_id": "r_camp1_rev_pooled",
        "schema_version": "1.0", "campaign_id": "camp1", "reviewer_id": "rev",
        "adapter_version": "1.0", "case_run_ids": case_run_ids,
        "schedule_seed": 7, "schedule_algorithm": "random.Random.shuffle-rejection-v1",
        "python_version": "3.14.4",
        "oracle_campaign_run_id": "r_oracle_camp1",
        "oracle_campaign_record_hash": camp_final["record_hash"],
        "pooled": pooled, "supersedes": None,
    })
    return store


def test_report_contents(tmp_path):
    store = _world(tmp_path)
    text = build_report(store, reviewer_id="rev", campaign_id="camp1")
    assert "# Benchmark report — rev" in text
    assert "1.0000 (1/1)" in text  # pooled recall
    assert "0.2500 (1/4)" in text  # pooled precision: 1 matched / (1+2 fp)
    assert "| None |" in text  # clean-case recall/precision undefined (0 denominator)
    assert "denominator is zero" in text
    assert "Redundant and malformed findings never enter it" in text
    assert "never by averaging per-case ratios" in text
    assert "1/0/0" in text  # localization distribution pooled text
    assert "expected" in text.lower() and "pass" in text.lower()
    assert "not a security sandbox" in text
    # Per-case row: redundant 2, malformed 1 for seeded case.
    seeded_line = [l for l in text.splitlines() if SEEDED in l and l.startswith("| 0")][0]
    assert "| 1 | 1 | 2 | 1 |" in seeded_line


def test_report_deterministic(tmp_path):
    store = _world(tmp_path)
    a = build_report(store, reviewer_id="rev", campaign_id="camp1")
    b = build_report(store, reviewer_id="rev", campaign_id="camp1")
    assert a == b


def test_report_rejects_pooled_count_mismatch(tmp_path):
    store = _world(tmp_path, pooled_override={"pooled_matched_count": 99})
    with pytest.raises(ReportError, match="pooled_matched_count"):
        build_report(store, reviewer_id="rev", campaign_id="camp1")


def test_report_rejects_missing_case_record(tmp_path):
    store = _world(tmp_path)
    (tmp_path / "store" / f"r_camp1_rev_{CLEAN}.json").unlink()
    with pytest.raises(ReportError, match="missing"):
        build_report(store, reviewer_id="rev", campaign_id="camp1")


def test_report_rejects_tampered_record(tmp_path):
    store = _world(tmp_path)
    path = tmp_path / "store" / "r_camp1_rev_pooled.json"
    data = json.loads(path.read_text())
    data["pooled"]["pooled_matched_count"] = 42
    path.write_text(json.dumps(data))
    with pytest.raises(ReportError, match="hash verification"):
        build_report(store, reviewer_id="rev", campaign_id="camp1")


def _rewrite(store: RunRecordStore, store_dir, run_id: str, mutate):
    """Rewrite a record hash-validly (unlink + store.write) after mutation."""
    rec = store.read(run_id)
    rec.pop("record_hash", None)
    mutate(rec)
    path = Path(store_dir) / f"{run_id}.json"
    path.unlink()
    return store.write(rec)


def test_report_incomplete_pooled_record_cli_fails_cleanly(tmp_path, capsys):
    store = _world(tmp_path)
    _rewrite(store, tmp_path / "store", "r_camp1_rev_pooled",
             lambda r: r.pop("oracle_campaign_run_id"))
    rc = main(["--store", str(tmp_path / "store"), "--reviewer", "rev",
               "--campaign-id", "camp1"])
    assert rc == 2
    err = capsys.readouterr().err
    assert "report aborted" in err
    assert "Traceback" not in err


def test_report_rejects_metrics_case_mismatch(tmp_path):
    store = _world(tmp_path)
    _rewrite(store, tmp_path / "store", f"r_camp1_rev_{SEEDED}",
             lambda r: r["metrics"].update({"case_id": "c_other"}))
    with pytest.raises(ReportError, match="metrics.case_id"):
        build_report(store, reviewer_id="rev", campaign_id="camp1")


def test_report_rejects_adapter_version_mismatch(tmp_path):
    store = _world(tmp_path)
    _rewrite(store, tmp_path / "store", f"r_camp1_rev_{SEEDED}",
             lambda r: r.update({"adapter_version": "9.9"}))
    with pytest.raises(ReportError, match="adapter_version"):
        build_report(store, reviewer_id="rev", campaign_id="camp1")


def test_report_rejects_wrong_reviewer_identity_in_records(tmp_path):
    # Pooled-level: requested pooled record exists (hash-valid) but its
    # reviewer_id field disagrees — exercises the identity check itself,
    # not the missing-record path.
    store = _world(tmp_path / "a")
    _rewrite(store, tmp_path / "a" / "store", "r_camp1_rev_pooled",
             lambda r: r.update({"reviewer_id": "other"}))
    with pytest.raises(ReportError, match="identity does not match reviewer/campaign"):
        build_report(store, reviewer_id="rev", campaign_id="camp1")

    # Case-level: a case record with a different reviewer_id is rejected.
    store = _world(tmp_path / "b")
    _rewrite(store, tmp_path / "b" / "store", f"r_camp1_rev_{SEEDED}",
             lambda r: r.update({"reviewer_id": "other"}))
    with pytest.raises(ReportError, match="identity does not match reviewer/campaign"):
        build_report(store, reviewer_id="rev", campaign_id="camp1")


def test_report_rejects_wrong_campaign_identity_in_records(tmp_path):
    store = _world(tmp_path / "a")
    _rewrite(store, tmp_path / "a" / "store", "r_camp1_rev_pooled",
             lambda r: r.update({"campaign_id": "other_camp"}))
    with pytest.raises(ReportError, match="identity does not match reviewer/campaign"):
        build_report(store, reviewer_id="rev", campaign_id="camp1")

    store = _world(tmp_path / "b")
    _rewrite(store, tmp_path / "b" / "store", f"r_camp1_rev_{SEEDED}",
             lambda r: r.update({"campaign_id": "other_camp"}))
    with pytest.raises(ReportError, match="identity does not match reviewer/campaign"):
        build_report(store, reviewer_id="rev", campaign_id="camp1")


def test_report_cli_writes_file(tmp_path):
    store = _world(tmp_path)
    out = tmp_path / "report.md"
    rc = main(["--store", str(tmp_path / "store"), "--reviewer", "rev",
               "--campaign-id", "camp1", "--out", str(out)])
    assert rc == 0
    assert "Pooled metrics" in out.read_text()
