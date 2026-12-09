"""Benchmark coordinator: oracle campaign, reviewer sessions, scoring,
immutable run records.

Trust boundary: only the coordinator reads private ground truth,
oracle expectations, and oracle tests. Adapters receive ``CaseInput``
only. The oracle is executed **once per campaign per case** against the
shipped ``head/`` during campaign initialization (seeded heads must
fail, clean heads must pass); the verified results are persisted as a
single hashed campaign record, and every case-run record references
that record and its hash. There is no per-reviewer oracle re-execution.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from reviewbench.benchmark.adapters import (
    AdapterBudget,
    AdapterResult,
    AlwaysFlagEverything,
    AlwaysFlagNothing,
    ManualCaptureAdapter,
    ReviewerAdapter,
)
from reviewbench.benchmark.cases import load_case, load_case_ids
from reviewbench.benchmark.scheduler import Schedule, build_schedule
from reviewbench.dataset.harness.execution_oracle import (
    OracleMismatchError,
    run_oracle,
    verify_expectation,
)
from reviewbench.dataset.harness.workspace import materialize
from reviewbench.domain.metrics import CaseMetrics
from reviewbench.domain.types import Category, Defect
from reviewbench.match import match
from reviewbench.metrics import compute_case_metrics, compute_pooled_metrics
from reviewbench.normalize import normalize
from reviewbench.canon import canonical_json
from reviewbench.run_record import RunRecordStore

SCHEMA_VERSION = "1.0"
# Identity recorded when no adapter instance could be constructed to
# supply one. Documented sentinel — never invented per-run.
UNAVAILABLE_REVIEWER_ID = "unavailable"
UNAVAILABLE_ADAPTER_VERSION = "unavailable"
_CAMPAIGN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")


class BenchmarkAbortError(RuntimeError):
    """Infrastructure failure: the session/campaign stops, unscored beyond
    any failure record already persisted. Never converted to a score."""


@dataclass(frozen=True)
class PrivateExpectation:
    case_id: str
    status: str  # "seeded" | "clean"
    category: str | None
    defect_id: str | None
    file: str | None
    line_start: int | None
    line_end: int | None
    pair_id: str | None
    oracle_test_file: str


def load_private_expectations(private_dir: Path) -> dict[str, PrivateExpectation]:
    path = Path(private_dir) / "ground_truth" / "ground_truth.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, PrivateExpectation] = {}
    for row in rows:
        exp = PrivateExpectation(
            case_id=row["case_id"],
            status=row["status"],
            category=row["category"],
            defect_id=row["defect_id"],
            file=row["file"],
            line_start=row["line_start"],
            line_end=row["line_end"],
            pair_id=row["pair_id"],
            oracle_test_file=row["oracle_test_file"],
        )
        if exp.case_id in out:
            raise ValueError(f"duplicate ground-truth case_id: {exp.case_id}")
        out[exp.case_id] = exp
    return out


def _pair_groups(expectations: dict[str, PrivateExpectation]) -> list[tuple[str, ...]]:
    by_pair: dict[str, list[str]] = {}
    for exp in expectations.values():
        if exp.pair_id:
            by_pair.setdefault(exp.pair_id, []).append(exp.case_id)
    return [tuple(sorted(ids)) for ids in by_pair.values() if len(ids) == 2]


def _validate_campaign_id(campaign_id: str) -> str:
    if not _CAMPAIGN_RE.fullmatch(campaign_id or ""):
        raise ValueError(f"invalid campaign_id: {campaign_id!r}")
    return campaign_id


def _oracle_entry(result, expected_pass: bool, case_id: str) -> dict:
    return {
        "case_id": case_id,
        "expected_pass": expected_pass,
        "observed_pass": result.passed,
        "timed_out": result.timed_out,
        "exit_code": result.exit_code,
        "backend": result.backend,
        "command": list(result.command),
        "stdout": result.stdout,
        "stderr": result.stderr,
        "duration_seconds": f"{result.duration_seconds:.6f}",
        "python_executable": sys.executable,
        "python_version": sys.version.split()[0],
    }


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _input_manifest(
    *,
    dataset_root: Path,
    private_dir: Path,
    case_ids: list[str],
    expectations: dict[str, PrivateExpectation],
) -> dict:
    """Canonical manifest of every input the oracle campaign depends on."""
    cases: dict[str, dict[str, str]] = {}
    for case_id in case_ids:
        case_dir = Path(dataset_root) / "cases" / case_id
        meta = json.loads((case_dir / "meta.json").read_text(encoding="utf-8"))
        entry: dict[str, str] = {}
        for name in ("diff.patch", "pr_description.txt", "meta.json"):
            entry[name] = _sha256_file(case_dir / name)
        for filename in meta["files"]:
            entry[f"base/{filename}"] = _sha256_file(case_dir / "base" / filename)
            entry[f"head/{filename}"] = _sha256_file(case_dir / "head" / filename)
        cases[case_id] = entry
    oracle_files = sorted({expectations[cid].oracle_test_file for cid in case_ids})
    return {
        "registry.jsonl": _sha256_file(Path(dataset_root) / "registry.jsonl"),
        "ground_truth.json": _sha256_file(
            Path(private_dir) / "ground_truth" / "ground_truth.json"
        ),
        "cases": cases,
        "oracle_tests": {
            name: _sha256_file(Path(private_dir) / "oracle_tests" / name)
            for name in oracle_files
        },
    }


def _manifest_digest(manifest: dict) -> str:
    return hashlib.sha256(canonical_json(manifest)).hexdigest()


def _flatten_manifest(manifest: dict, prefix: str = "") -> dict[str, str]:
    flat: dict[str, str] = {}
    for key, value in manifest.items():
        path = f"{prefix}{key}" if not prefix else f"{prefix}.{key}"
        if isinstance(value, dict):
            flat.update(_flatten_manifest(value, path))
        else:
            flat[path] = value
    return flat


def ensure_oracle_campaign(
    *,
    campaign_id: str,
    dataset_root: Path,
    private_dir: Path,
    store: RunRecordStore,
    expectations: dict[str, PrivateExpectation] | None = None,
    timeout_seconds: float = 10.0,
) -> dict:
    """Run (once) and persist the per-campaign oracle verification.

    Idempotent per campaign_id *for identical inputs*: an existing
    campaign record is read back (hash-verified by the store) and
    reused only if the recomputed canonical input manifest (registry,
    every case file, ground truth, every oracle test) exactly matches
    the stored manifest. Any difference rejects reuse loudly — the
    existing campaign is never silently rerun or replaced. Any oracle
    mismatch raises before anything is persisted.
    """
    _validate_campaign_id(campaign_id)
    run_id = f"r_oracle_{campaign_id}"
    if expectations is None:
        expectations = load_private_expectations(private_dir)
    case_ids = load_case_ids(dataset_root)
    if set(case_ids) != set(expectations):
        raise BenchmarkAbortError(
            f"ground truth cases {sorted(expectations)} != registry {case_ids}"
        )
    manifest = _input_manifest(
        dataset_root=Path(dataset_root),
        private_dir=Path(private_dir),
        case_ids=case_ids,
        expectations=expectations,
    )
    if store.exists(run_id):
        existing = store.read(run_id)
        if existing.get("record_type") != "oracle_campaign":
            raise BenchmarkAbortError(f"run_id {run_id} exists but is not an oracle campaign")
        stored = existing.get("input_manifest")
        if stored != manifest:
            stored_flat = _flatten_manifest(stored) if isinstance(stored, dict) else {}
            current_flat = _flatten_manifest(manifest)
            differing = sorted(
                k for k in set(stored_flat) | set(current_flat)
                if stored_flat.get(k) != current_flat.get(k)
            )
            raise BenchmarkAbortError(
                f"oracle campaign {campaign_id} inputs differ from the stored "
                f"campaign (changed: {', '.join(differing) or 'manifest missing'}); "
                "refusing reuse — use a new campaign_id"
            )
        return existing
    entries: list[dict] = []
    for case_id in case_ids:
        exp = expectations[case_id]
        expected_pass = exp.status == "clean"
        oracle_test = Path(private_dir) / "oracle_tests" / exp.oracle_test_file
        with tempfile.TemporaryDirectory(prefix="rb_oracle_") as td:
            ws = materialize(Path(dataset_root) / "cases" / case_id, "head", Path(td) / "ws")
            result = run_oracle(oracle_test=oracle_test, workspace=ws, timeout_seconds=timeout_seconds)
        try:
            verify_expectation(result, expected_pass=expected_pass, context=f"oracle campaign {campaign_id} case {case_id}")
        except OracleMismatchError as exc:
            raise BenchmarkAbortError(str(exc)) from exc
        entries.append(_oracle_entry(result, expected_pass, case_id))
    record = {
        "record_type": "oracle_campaign",
        "run_id": run_id,
        "schema_version": SCHEMA_VERSION,
        "campaign_id": campaign_id,
        "backend": "local-subprocess",
        "input_manifest": manifest,
        "input_manifest_sha256": _manifest_digest(manifest),
        "oracle_results": entries,
        "supersedes": None,
    }
    return store.write(record)


def _ratio_str(value: float | None) -> str | None:
    return None if value is None else f"{value:.4f}"


def _finding_dict(f) -> dict:
    return {
        "finding_id": f.finding_id,
        "display_id": f.display_id,
        "finding_instance": f.finding_instance,
        "file": f.file,
        "line_start": f.line_start,
        "line_end": f.line_end,
        "category": f.category.value,
        "claim_type": f.claim_type.value,
        "claim_text": f.claim_text,
        "cited_evidence": f.cited_evidence,
        "confidence": f.confidence,
    }


def _match_dict(mr) -> dict:
    return {
        "case_id": mr.case_id,
        "per_defect": [
            {
                "defect_id": pd.defect_id,
                "detected": pd.detected,
                "matched_finding_id": pd.matched_finding_id,
                "localization_tier": pd.localization_tier.value if pd.localization_tier else None,
                "category_correct": pd.category_correct,
            }
            for pd in mr.per_defect
        ],
        "per_finding": [
            {
                "finding_id": pf.finding_id,
                "status": pf.status,
                "matched_defect_id": pf.matched_defect_id,
                "tier": pf.tier.value if pf.tier else None,
            }
            for pf in mr.per_finding
        ],
    }


def _case_metrics_dict(m: CaseMetrics) -> dict:
    return {
        "case_id": m.case_id,
        "defect_count": m.defect_count,
        "detected_count": m.detected_count,
        "matched_count": m.matched_count,
        "false_positive_count": m.false_positive_count,
        "matched_and_category_correct_count": m.matched_and_category_correct_count,
        "category_correct_count": m.category_correct_count,
        "localization_counts": {
            "exact": m.localization_counts.exact,
            "partial": m.localization_counts.partial,
            "file_only": m.localization_counts.file_only,
        },
        "redundant_count": m.redundant_count,
        "malformed_record_count": m.malformed_record_count,
        "detection_recall": _ratio_str(m.detection_recall),
        "precision": _ratio_str(m.precision),
        "precision_strict": _ratio_str(m.precision_strict),
        "category_accuracy": _ratio_str(m.category_accuracy),
        "localization_accuracy": _ratio_str(m.localization_accuracy),
    }


def _parse_error(raw_output: str, malformed_count: int, finding_count: int) -> str | None:
    try:
        parsed = json.loads(raw_output)
    except json.JSONDecodeError as exc:
        return f"invalid JSON: {exc}"
    if not isinstance(parsed, list):
        return f"top-level JSON must be a list, got {type(parsed).__name__}"
    return None


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class SessionConfig:
    campaign_id: str
    seed: int
    dataset_root: Path
    private_dir: Path
    store: RunRecordStore
    timeout_seconds: float | None = 120.0
    clock: Callable[[], datetime] = _now


def run_session(config: SessionConfig, adapter_factory: Callable[[], ReviewerAdapter]) -> dict:
    """Run one reviewer over all six cases. Returns the pooled record.

    Aborts (after persisting a failure record for the affected case)
    on adapter failure; oracle mismatch aborts during campaign init,
    before any case runs.
    """
    expectations = load_private_expectations(config.private_dir)
    campaign = ensure_oracle_campaign(
        campaign_id=config.campaign_id,
        dataset_root=config.dataset_root,
        private_dir=config.private_dir,
        store=config.store,
        expectations=expectations,
    )
    campaign_run_id = campaign["run_id"]
    campaign_hash = campaign["record_hash"]
    oracle_by_case = {e["case_id"]: e for e in campaign["oracle_results"]}
    case_ids = load_case_ids(config.dataset_root)
    if set(case_ids) != set(expectations):
        raise BenchmarkAbortError("ground truth cases do not match registry")
    schedule: Schedule = build_schedule(case_ids, _pair_groups(expectations), config.seed)
    budget = AdapterBudget(timeout_seconds=config.timeout_seconds)
    case_metrics_list: list[CaseMetrics] = []
    case_run_ids: list[str] = []
    reviewer_id: str | None = None
    adapter_version: str | None = None

    for index, case_id in enumerate(schedule.order):
        exp = expectations[case_id]
        case_input = load_case(config.dataset_root, case_id)
        started = config.clock()
        rid: object = UNAVAILABLE_REVIEWER_ID
        ver: object = UNAVAILABLE_ADAPTER_VERSION
        result: AdapterResult
        try:
            adapter = adapter_factory()  # fresh instance per case: stateless
            rid = getattr(adapter, "reviewer_id", None)
            ver = getattr(adapter, "adapter_version", None)
            if not isinstance(rid, str) or not rid or not isinstance(ver, str) or not ver:
                raise ValueError(
                    "adapter must expose non-empty reviewer_id and adapter_version"
                )
            if reviewer_id is not None and (rid != reviewer_id or ver != adapter_version):
                raise BenchmarkAbortError(
                    f"adapter identity changed mid-session on case {case_id}: "
                    f"expected reviewer_id={reviewer_id!r} adapter_version={adapter_version!r}, "
                    f"got reviewer_id={rid!r} adapter_version={ver!r}"
                )
            if reviewer_id is None:
                reviewer_id = rid
                adapter_version = ver
            result = adapter.review(case_input, budget)
            if not isinstance(result, AdapterResult):
                raise TypeError(
                    f"adapter.review must return AdapterResult, got {type(result).__name__}"
                )
        except Exception as exc:
            finished = config.clock()
            duration = (finished - started).total_seconds()
            rec_rid = rid if isinstance(rid, str) and rid else (reviewer_id or UNAVAILABLE_REVIEWER_ID)
            rec_ver = ver if isinstance(ver, str) and ver else (adapter_version or UNAVAILABLE_ADAPTER_VERSION)
            failure = {
                "record_type": "case_run",
                "run_id": f"r_{config.campaign_id}_{rec_rid}_{case_id}",
                "schema_version": SCHEMA_VERSION,
                "campaign_id": config.campaign_id,
                "reviewer_id": rec_rid,
                "adapter_version": rec_ver,
                "case_id": case_id,
                "presentation_index": index,
                "presentation_order": list(schedule.order),
                "schedule_seed": schedule.seed,
                "schedule_algorithm": schedule.algorithm,
                "python_version": schedule.python_version,
                "started_at": started.isoformat(),
                "finished_at": finished.isoformat(),
                "execution": {
                    "status": "crash",
                    "budget_timeout_seconds": (
                        None if budget.timeout_seconds is None else f"{budget.timeout_seconds:.6f}"
                    ),
                    "duration_seconds": f"{duration:.6f}",
                    "detail": f"{type(exc).__name__}: {exc}",
                    "metadata": {},
                },
                "oracle_campaign_run_id": campaign_run_id,
                "oracle_campaign_record_hash": campaign_hash,
                "oracle_case_result": oracle_by_case[case_id],
                "supersedes": None,
                "scored": False,
                "raw_output": "",
                "parse_error": None,
                "valid_findings": [],
                "malformed_records": [],
                "match_result": None,
                "metrics": None,
            }
            config.store.write(failure)
            raise BenchmarkAbortError(
                f"adapter execution failed on case {case_id}: {type(exc).__name__}: {exc}"
            ) from exc
        run_id = f"r_{config.campaign_id}_{reviewer_id}_{case_id}"
        finished = config.clock()
        duration = (finished - started).total_seconds()

        base_record = {
            "record_type": "case_run",
            "run_id": run_id,
            "schema_version": SCHEMA_VERSION,
            "campaign_id": config.campaign_id,
            "reviewer_id": reviewer_id,
            "adapter_version": adapter_version,
            "case_id": case_id,
            "presentation_index": index,
            "presentation_order": list(schedule.order),
            "schedule_seed": schedule.seed,
            "schedule_algorithm": schedule.algorithm,
            "python_version": schedule.python_version,
            "started_at": started.isoformat(),
            "finished_at": finished.isoformat(),
            "execution": {
                "status": result.status,
                "budget_timeout_seconds": (
                    None if budget.timeout_seconds is None else f"{budget.timeout_seconds:.6f}"
                ),
                "duration_seconds": f"{duration:.6f}",
                "detail": result.detail,
                "metadata": dict(result.metadata),
            },
            "oracle_campaign_run_id": campaign_run_id,
            "oracle_campaign_record_hash": campaign_hash,
            "oracle_case_result": oracle_by_case[case_id],
            "supersedes": None,
        }

        if result.status != "ok":
            failure = {
                **base_record,
                "scored": False,
                "raw_output": result.raw_output,
                "parse_error": None,
                "valid_findings": [],
                "malformed_records": [],
                "match_result": None,
                "metrics": None,
            }
            config.store.write(failure)
            raise BenchmarkAbortError(
                f"adapter {reviewer_id} failed on case {case_id}: status={result.status} detail={result.detail}"
            )

        findings, malformed = normalize(result.raw_output, frozenset(case_input.head_files.keys()))
        defects = (
            [Defect(exp.defect_id, Category(exp.category), exp.file, exp.line_start, exp.line_end)]
            if exp.status == "seeded"
            else []
        )
        match_result = match(case_id, findings, defects)
        metrics = compute_case_metrics(
            case_id, match_result, defect_count=len(defects), malformed_record_count=len(malformed)
        )
        record = {
            **base_record,
            "scored": True,
            "raw_output": result.raw_output,
            "parse_error": _parse_error(result.raw_output, len(malformed), len(findings)),
            "valid_findings": [_finding_dict(f) for f in findings],
            "malformed_records": [
                {"raw_fragment": m.raw_fragment, "reason": m.reason, "detail": m.detail}
                for m in malformed
            ],
            "match_result": _match_dict(match_result),
            "metrics": _case_metrics_dict(metrics),
        }
        config.store.write(record)
        case_metrics_list.append(metrics)
        case_run_ids.append(run_id)

    assert reviewer_id is not None and adapter_version is not None
    pooled = compute_pooled_metrics(reviewer_id, case_metrics_list)
    pooled_record = {
        "record_type": "pooled_summary",
        "run_id": f"r_{config.campaign_id}_{reviewer_id}_pooled",
        "schema_version": SCHEMA_VERSION,
        "campaign_id": config.campaign_id,
        "reviewer_id": reviewer_id,
        "adapter_version": adapter_version,
        "case_run_ids": case_run_ids,
        "schedule_seed": schedule.seed,
        "schedule_algorithm": schedule.algorithm,
        "python_version": schedule.python_version,
        "oracle_campaign_run_id": campaign_run_id,
        "oracle_campaign_record_hash": campaign_hash,
        "pooled": {
            "case_count": pooled.case_count,
            "pooled_defect_count": pooled.pooled_defect_count,
            "pooled_detected_count": pooled.pooled_detected_count,
            "pooled_matched_count": pooled.pooled_matched_count,
            "pooled_false_positive_count": pooled.pooled_false_positive_count,
            "pooled_matched_and_category_correct_count": pooled.pooled_matched_and_category_correct_count,
            "pooled_category_correct_count": pooled.pooled_category_correct_count,
            "pooled_localization_counts": {
                "exact": pooled.pooled_localization_counts.exact,
                "partial": pooled.pooled_localization_counts.partial,
                "file_only": pooled.pooled_localization_counts.file_only,
            },
            "pooled_redundant_count": pooled.pooled_redundant_count,
            "pooled_malformed_record_count": pooled.pooled_malformed_record_count,
            "pooled_detection_recall": _ratio_str(pooled.pooled_detection_recall),
            "pooled_precision": _ratio_str(pooled.pooled_precision),
            "pooled_precision_strict": _ratio_str(pooled.pooled_precision_strict),
            "pooled_category_accuracy": _ratio_str(pooled.pooled_category_accuracy),
            "pooled_localization_accuracy": _ratio_str(pooled.pooled_localization_accuracy),
        },
        "supersedes": None,
    }
    return config.store.write(pooled_record)


def main(argv: list[str] | None = None) -> int:
    repo_root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(prog="reviewbench-benchmark")
    parser.add_argument("--dataset-root", type=Path, default=repo_root / "reviewbench" / "dataset")
    parser.add_argument("--private-dir", type=Path, required=True)
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--campaign-id", required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--timeout-seconds", type=float, default=120.0)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--reviewer", choices=["always_flag_nothing", "always_flag_everything"])
    group.add_argument("--manual-manifest", type=Path)
    parser.add_argument("--reviewer-id")
    parser.add_argument("--adapter-version", default="1.0")
    parser.add_argument("--operator-id")
    parser.add_argument("--manual-source")
    args = parser.parse_args(argv)

    if args.manual_manifest:
        if not args.reviewer_id or not args.operator_id or not args.manual_source:
            parser.error("--manual-manifest requires --reviewer-id, --operator-id, --manual-source")
        manifest = json.loads(args.manual_manifest.read_text(encoding="utf-8"))
        raw_by_case = {str(k): str(v) for k, v in manifest["raw_output_by_case"].items()}
        factory = lambda: ManualCaptureAdapter(  # noqa: E731
            reviewer_id=args.reviewer_id,
            adapter_version=args.adapter_version,
            raw_output_by_case=raw_by_case,
            operator_id=args.operator_id,
            source_interface=args.manual_source,
            model_version=manifest.get("model_version", ""),
            capture_timestamp=manifest.get("capture_timestamp", ""),
        )
        timeout = None  # manual capture: no artificial hard timeout
    elif args.reviewer == "always_flag_nothing":
        factory = AlwaysFlagNothing
        timeout = args.timeout_seconds
    else:
        factory = AlwaysFlagEverything
        timeout = args.timeout_seconds

    config = SessionConfig(
        campaign_id=args.campaign_id,
        seed=args.seed,
        dataset_root=args.dataset_root,
        private_dir=args.private_dir,
        store=RunRecordStore(args.store),
        timeout_seconds=timeout,
    )
    try:
        pooled = run_session(config, factory)
    except (BenchmarkAbortError, OracleMismatchError, ValueError, OSError) as exc:
        print(f"benchmark aborted: {exc}", file=sys.stderr)
        return 2
    print(f"pooled run record: {pooled['run_id']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
