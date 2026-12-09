"""Human-readable benchmark reports from immutable run records.

Reads a pooled-summary record through ``RunRecordStore.read`` (which
hash-verifies every record), resolves its six case records and the
oracle campaign record, independently recomputes pooled counts and
ratios from the case records, and renders Markdown. Any reference or
count inconsistency raises ``ReportError`` — a report is never emitted
from unverified or inconsistent records.

Generated reports are LOCAL artifacts: per-case oracle outcomes reveal
seeded-vs-clean status. Never write them into tracked repository paths.

Trust boundary: pooled aggregates are independently recomputed from
the counts in hash-verified case records. Per-case metrics are *not*
re-derived from findings or match results — hash-verified case records
are the trust boundary for per-case counts.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from reviewbench.run_record import RunRecordIntegrityError, RunRecordStore


class ReportError(ValueError):
    """Run records are missing, inconsistent, or fail verification."""


def _ratio(num: int, den: int) -> str | None:
    return None if den == 0 else f"{num / den:.4f}"


def _check_ratio(stored, num: int, den: int, label: str) -> None:
    expected = _ratio(num, den)
    if stored != expected:
        raise ReportError(
            f"{label}: stored ratio {stored!r} != recomputed {expected!r} ({num}/{den})"
        )


def _fmt_ratio(stored: str | None, num: int, den: int, den_label: str) -> str:
    if den == 0:
        return f"None (undefined: {den_label} = 0)"
    return f"{stored} ({num}/{den})"


def _load_verified(store: RunRecordStore, run_id: str) -> dict:
    try:
        return store.read(run_id)
    except FileNotFoundError as exc:
        raise ReportError(f"missing run record: {run_id}") from exc
    except RunRecordIntegrityError as exc:
        raise ReportError(f"record failed hash verification: {run_id}") from exc


def _build_report_impl(store: RunRecordStore, *, reviewer_id: str, campaign_id: str) -> str:
    pooled_id = f"r_{campaign_id}_{reviewer_id}_pooled"
    pooled = _load_verified(store, pooled_id)
    if pooled.get("record_type") != "pooled_summary":
        raise ReportError(f"{pooled_id} is not a pooled_summary record")
    if pooled.get("reviewer_id") != reviewer_id or pooled.get("campaign_id") != campaign_id:
        raise ReportError(f"{pooled_id} identity does not match reviewer/campaign")

    campaign = _load_verified(store, pooled["oracle_campaign_run_id"])
    if campaign.get("record_type") != "oracle_campaign":
        raise ReportError("referenced oracle campaign record has wrong type")
    if campaign.get("campaign_id") != campaign_id:
        raise ReportError("oracle campaign_id mismatch")
    if campaign.get("record_hash") != pooled.get("oracle_campaign_record_hash"):
        raise ReportError("pooled record references a different campaign hash")
    oracle_by_case = {e["case_id"]: e for e in campaign.get("oracle_results", [])}

    case_records = []
    for run_id in pooled.get("case_run_ids", []):
        rec = _load_verified(store, run_id)
        if rec.get("record_type") != "case_run":
            raise ReportError(f"{run_id} is not a case_run record")
        if rec.get("reviewer_id") != reviewer_id or rec.get("campaign_id") != campaign_id:
            raise ReportError(f"{run_id} identity does not match reviewer/campaign")
        if rec.get("scored") is not True or rec.get("metrics") is None:
            raise ReportError(f"{run_id} is not a scored case record")
        if rec["metrics"].get("case_id") != rec.get("case_id"):
            raise ReportError(
                f"{run_id}: metrics.case_id {rec['metrics'].get('case_id')!r} "
                f"!= record case_id {rec.get('case_id')!r}"
            )
        if rec.get("adapter_version") != pooled.get("adapter_version"):
            raise ReportError(
                f"{run_id}: adapter_version {rec.get('adapter_version')!r} "
                f"!= pooled adapter_version {pooled.get('adapter_version')!r}"
            )
        if rec.get("oracle_campaign_record_hash") != campaign["record_hash"]:
            raise ReportError(f"{run_id} references a different oracle campaign")
        if rec.get("case_id") not in oracle_by_case:
            raise ReportError(f"{run_id} has no oracle result for its case")
        case_records.append(rec)
    if not case_records:
        raise ReportError("pooled record references no case records")
    indexes = sorted(r["presentation_index"] for r in case_records)
    if indexes != list(range(len(case_records))):
        raise ReportError("case presentation indexes are not a complete 0..n-1 set")
    case_records.sort(key=lambda r: r["presentation_index"])
    seeds = {r["schedule_seed"] for r in case_records}
    orders = {tuple(r["presentation_order"]) for r in case_records}
    if len(seeds) != 1 or len(orders) != 1:
        raise ReportError("case records disagree on schedule seed/order")

    # Independently recompute pooled counts/ratios from case records.
    def total(getter) -> int:
        return sum(getter(r["metrics"]) for r in case_records)

    sums = {
        "pooled_defect_count": total(lambda m: m["defect_count"]),
        "pooled_detected_count": total(lambda m: m["detected_count"]),
        "pooled_matched_count": total(lambda m: m["matched_count"]),
        "pooled_false_positive_count": total(lambda m: m["false_positive_count"]),
        "pooled_matched_and_category_correct_count": total(
            lambda m: m["matched_and_category_correct_count"]
        ),
        "pooled_category_correct_count": total(lambda m: m["category_correct_count"]),
        "pooled_redundant_count": total(lambda m: m["redundant_count"]),
        "pooled_malformed_record_count": total(lambda m: m["malformed_record_count"]),
    }
    loc_sums = {
        k: total(lambda m, k=k: m["localization_counts"][k])
        for k in ("exact", "partial", "file_only")
    }
    p = pooled["pooled"]
    for key, expected in sums.items():
        if p.get(key) != expected:
            raise ReportError(f"pooled {key}: stored {p.get(key)!r} != recomputed {expected}")
    if p.get("pooled_localization_counts") != loc_sums:
        raise ReportError("pooled localization counts != recomputed sums")
    if p.get("case_count") != len(case_records):
        raise ReportError("pooled case_count mismatch")

    prec_den = sums["pooled_matched_count"] + sums["pooled_false_positive_count"]
    _check_ratio(p["pooled_detection_recall"], sums["pooled_detected_count"], sums["pooled_defect_count"], "pooled_detection_recall")
    _check_ratio(p["pooled_precision"], sums["pooled_matched_count"], prec_den, "pooled_precision")
    _check_ratio(p["pooled_precision_strict"], sums["pooled_matched_and_category_correct_count"], prec_den, "pooled_precision_strict")
    _check_ratio(p["pooled_category_accuracy"], sums["pooled_category_correct_count"], sums["pooled_detected_count"], "pooled_category_accuracy")
    _check_ratio(p["pooled_localization_accuracy"], loc_sums["exact"], sums["pooled_detected_count"], "pooled_localization_accuracy")

    first = case_records[0]
    lines: list[str] = []
    lines.append(f"# Benchmark report — {reviewer_id}")
    lines.append("")
    lines.append(f"- Campaign: `{campaign_id}` (oracle campaign record `{campaign['run_id']}`, hash `{campaign['record_hash']}`)")
    lines.append(f"- Adapter version: `{pooled['adapter_version']}`")
    lines.append(f"- Schedule: seed `{first['schedule_seed']}`, algorithm `{first['schedule_algorithm']}`, Python `{pooled['python_version']}`")
    lines.append(f"- Presentation order: {', '.join(first['presentation_order'])}")
    lines.append(f"- Pooled record: `{pooled['run_id']}` (hash `{pooled['record_hash']}`)")
    lines.append("")
    lines.append("## Pooled metrics (from summed counts, never averaged case ratios)")
    lines.append("")
    lines.append("| Metric | Ratio | Numerator | Denominator |")
    lines.append("|---|---|---|---|")
    lines.append(f"| Detection recall | {_fmt_ratio(p['pooled_detection_recall'], sums['pooled_detected_count'], sums['pooled_defect_count'], 'seeded defects')} | {sums['pooled_detected_count']} detected | {sums['pooled_defect_count']} seeded defects |")
    lines.append(f"| Precision | {_fmt_ratio(p['pooled_precision'], sums['pooled_matched_count'], prec_den, 'matched + false positives')} | {sums['pooled_matched_count']} matched | {prec_den} matched + false positives |")
    lines.append(f"| Precision (strict) | {_fmt_ratio(p['pooled_precision_strict'], sums['pooled_matched_and_category_correct_count'], prec_den, 'matched + false positives')} | {sums['pooled_matched_and_category_correct_count']} matched & category-correct | {prec_den} matched + false positives |")
    lines.append(f"| Category accuracy | {_fmt_ratio(p['pooled_category_accuracy'], sums['pooled_category_correct_count'], sums['pooled_detected_count'], 'detected defects')} | {sums['pooled_category_correct_count']} category-correct | {sums['pooled_detected_count']} detected |")
    lines.append(f"| Localization accuracy | {_fmt_ratio(p['pooled_localization_accuracy'], loc_sums['exact'], sums['pooled_detected_count'], 'detected defects')} | {loc_sums['exact']} exact | {sums['pooled_detected_count']} detected |")
    lines.append("")
    lines.append(
        f"Pooled counts: redundant = {sums['pooled_redundant_count']}, "
        f"malformed records = {sums['pooled_malformed_record_count']}, "
        f"false positives = {sums['pooled_false_positive_count']}, "
        f"localization (exact/partial/file-only) = {loc_sums['exact']}/{loc_sums['partial']}/{loc_sums['file_only']}."
    )
    lines.append("")
    lines.append("## Per-case results (presentation order)")
    lines.append("")
    lines.append("| # | Case | Defects | Detected | Matched | FP | Redundant | Malformed | Recall | Precision | Localization E/P/F | Category |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for rec in case_records:
        m = rec["metrics"]
        per_defect = rec["match_result"]["per_defect"]
        if per_defect:
            cat = "correct" if per_defect[0]["category_correct"] else "wrong"
            detected = "yes" if per_defect[0]["detected"] else "no"
            cat_cell = f"{detected}/{cat}"
        else:
            cat_cell = "— (clean)"
        loc = m["localization_counts"]
        lines.append(
            f"| {rec['presentation_index']} | `{rec['case_id']}` | {m['defect_count']} | {m['detected_count']} "
            f"| {m['matched_count']} | {m['false_positive_count']} | {m['redundant_count']} | {m['malformed_record_count']} "
            f"| {_ratio(m['detected_count'], m['defect_count']) or 'None'} "
            f"| {_ratio(m['matched_count'], m['matched_count'] + m['false_positive_count']) or 'None'} "
            f"| {loc['exact']}/{loc['partial']}/{loc['file_only']} | {cat_cell} |"
        )
    lines.append("")
    lines.append("## Oracle campaign outcomes")
    lines.append("")
    lines.append("| Case | Expected | Observed | Exit | Timed out | Duration (s) |")
    lines.append("|---|---|---|---|---|---|")
    for entry in campaign["oracle_results"]:
        lines.append(
            f"| `{entry['case_id']}` | {'pass' if entry['expected_pass'] else 'fail'} "
            f"| {'pass' if entry['observed_pass'] else 'fail'} | {entry['exit_code']} "
            f"| {entry['timed_out']} | {entry['duration_seconds']} |"
        )
    lines.append("")
    lines.append(
        f"Backend: `{campaign['backend']}` (restricted local subprocess; not a security sandbox). "
        f"Oracle python: `{campaign['oracle_results'][0]['python_version']}`. "
        f"Campaign hash: `{campaign['record_hash']}`."
    )
    lines.append("")
    lines.append("## How to read these numbers")
    lines.append("")
    lines.append("- `None` means the denominator is zero — the metric is **undefined**, not a zero score.")
    lines.append("- Recall denominator = seeded defects (0 on clean cases, hence undefined there by design).")
    lines.append("- Precision denominator = matched findings + false positives. **Redundant and malformed findings never enter it.**")
    lines.append("- Category accuracy and localization accuracy are undefined when nothing was detected (denominator 0).")
    lines.append("- Pooled metrics are computed from summed counts across cases, never by averaging per-case ratios.")
    lines.append("- Clean cases have undefined recall/category/localization metrics by design; their signal is false positives.")
    lines.append("")
    lines.append("Case record hashes: " + ", ".join(f"`{r['run_id']}`=`{r['record_hash']}`" for r in case_records))
    lines.append("")
    return "\n".join(lines)


def build_report(store: RunRecordStore, *, reviewer_id: str, campaign_id: str) -> str:
    """Build a report, converting structural record defects (missing keys,
    wrong types in hash-valid records) into clean ``ReportError`` failures
    instead of uncaught ``KeyError``/``TypeError`` tracebacks."""
    try:
        return _build_report_impl(store, reviewer_id=reviewer_id, campaign_id=campaign_id)
    except ReportError:
        raise
    except (KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ReportError(
            f"record is structurally incomplete or invalid ({type(exc).__name__}: {exc})"
        ) from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="reviewbench-report")
    parser.add_argument("--store", required=True, type=Path)
    parser.add_argument("--reviewer", required=True)
    parser.add_argument("--campaign-id", required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    try:
        text = build_report(
            RunRecordStore(args.store), reviewer_id=args.reviewer, campaign_id=args.campaign_id
        )
    except (ReportError, OSError, ValueError) as exc:
        print(f"report aborted: {exc}", file=sys.stderr)
        return 2
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
