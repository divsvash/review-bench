"""Metric computation: per-case and pooled, with frozen null-denominator
semantics.

Rule (frozen, applied uniformly): a ratio metric is None whenever its
denominator is zero. A zero numerator with a nonzero denominator is a
normal 0.0, not None — only a zero *denominator* triggers None. Raw counts
(localization distribution, redundant_count, malformed_record_count) are
always defined and never subject to this rule, since they are counts, not
ratios.

Pooled metrics are computed by summing the underlying counts across a
reviewer's own cases first, then dividing once — never by averaging
per-case ratios (mathematically wrong, since per-case denominators differ).
compute_pooled_metrics operates over exactly one reviewer's cases; it never
pools across multiple reviewers.
"""

from __future__ import annotations

from reviewbench.domain.metrics import CaseMetrics, LocalizationCounts, PooledMetrics
from reviewbench.domain.outcomes import MatchResult
from reviewbench.domain.types import LocalizationTier


def _ratio(numerator: int, denominator: int) -> float | None:
    if denominator == 0:
        return None
    return numerator / denominator


def compute_case_metrics(
    case_id: str,
    match_result: MatchResult,
    defect_count: int | None,
    malformed_record_count: int,
) -> CaseMetrics:
    """Compute per-case metrics from a MatchResult.

    ``defect_count``: the number of ground-truth defects in this case (1 for
    a v0 seeded case, 0 for a clean-control case). Pass ``None`` only if the
    case's defect count is genuinely unknown/inapplicable — for v0, callers
    should always pass an explicit int (1 or 0); a clean-control case's
    detection_recall will correctly come out as None because its
    denominator (defect_count=0) is zero, not because defect_count itself
    was omitted. Cases with ``defect_count=None`` cannot be pooled
    (see ``compute_pooled_metrics``).
    """
    if case_id != match_result.case_id:
        raise ValueError(
            f"case_id {case_id!r} does not match MatchResult.case_id "
            f"{match_result.case_id!r}"
        )
    if type(malformed_record_count) is not int or malformed_record_count < 0:
        raise ValueError("malformed_record_count must be a non-negative int (not bool)")
    if defect_count is not None:
        if type(defect_count) is not int or defect_count not in (0, 1):
            raise ValueError("v0 defect_count must be 0 or 1")
        if defect_count != len(match_result.per_defect):
            raise ValueError(
                "defect_count must equal the number of per-defect outcomes "
                f"({defect_count} != {len(match_result.per_defect)})"
            )
    detected_count: int | None
    if defect_count is None:
        detected_count = None
    else:
        detected_count = sum(1 for pd in match_result.per_defect if pd.detected)

    category_correct_count = sum(
        1 for pd in match_result.per_defect if pd.category_correct is True
    )

    loc_exact = sum(
        1 for pd in match_result.per_defect if pd.localization_tier == LocalizationTier.EXACT
    )
    loc_partial = sum(
        1 for pd in match_result.per_defect if pd.localization_tier == LocalizationTier.PARTIAL
    )
    loc_file_only = sum(
        1 for pd in match_result.per_defect if pd.localization_tier == LocalizationTier.FILE_ONLY
    )
    localization_counts = LocalizationCounts(exact=loc_exact, partial=loc_partial, file_only=loc_file_only)

    matched_count = sum(1 for pf in match_result.per_finding if pf.status == "matched")
    false_positive_count = sum(1 for pf in match_result.per_finding if pf.status == "false_positive")
    redundant_count = sum(1 for pf in match_result.per_finding if pf.status == "redundant")

    # matched_and_category_correct_count: a matched finding's category
    # correctness is recorded on its corresponding per_defect outcome, not
    # on the per_finding outcome itself — look it up via matched_finding_id.
    matched_defect_by_finding_id = {
        pd.matched_finding_id: pd for pd in match_result.per_defect if pd.detected
    }
    matched_and_category_correct_count = sum(
        1
        for pf in match_result.per_finding
        if pf.status == "matched"
        and matched_defect_by_finding_id.get(pf.finding_id) is not None
        and matched_defect_by_finding_id[pf.finding_id].category_correct is True
    )

    precision_denominator = matched_count + false_positive_count

    detection_recall = (
        _ratio(detected_count, defect_count)
        if defect_count is not None and detected_count is not None
        else None
    )
    precision = _ratio(matched_count, precision_denominator)
    precision_strict = _ratio(matched_and_category_correct_count, precision_denominator)
    category_accuracy = (
        _ratio(category_correct_count, detected_count) if detected_count is not None else None
    )
    localization_accuracy = (
        _ratio(localization_counts.exact, detected_count) if detected_count is not None else None
    )

    return CaseMetrics(
        case_id=case_id,
        defect_count=defect_count,
        detected_count=detected_count,
        matched_count=matched_count,
        false_positive_count=false_positive_count,
        matched_and_category_correct_count=matched_and_category_correct_count,
        category_correct_count=category_correct_count,
        localization_counts=localization_counts,
        redundant_count=redundant_count,
        malformed_record_count=malformed_record_count,
        detection_recall=detection_recall,
        precision=precision,
        precision_strict=precision_strict,
        category_accuracy=category_accuracy,
        localization_accuracy=localization_accuracy,
    )


def compute_pooled_metrics(reviewer_id: str, cases: list[CaseMetrics]) -> PooledMetrics:
    """Pool metrics across one reviewer's own cases by summing underlying
    counts first, then computing ratios once. Never averages per-case
    ratios. Never pools across multiple reviewers (callers must invoke this
    once per reviewer, over that reviewer's own case list only).

    Cases with unknown (``None``) defect/detected counts are rejected:
    silently treating them as zero would include their category/localization
    numerators while excluding their denominators, producing impossible
    pooled ratios.
    """
    for c in cases:
        if c.defect_count is None or c.detected_count is None:
            raise ValueError(
                f"cannot pool case {c.case_id!r} with unknown defect/detected count"
            )
    pooled_defect_count = sum(c.defect_count for c in cases if c.defect_count is not None)
    pooled_detected_count = sum(c.detected_count for c in cases if c.detected_count is not None)
    pooled_matched_count = sum(c.matched_count for c in cases)
    pooled_false_positive_count = sum(c.false_positive_count for c in cases)
    pooled_matched_and_category_correct_count = sum(
        c.matched_and_category_correct_count for c in cases
    )
    pooled_category_correct_count = sum(c.category_correct_count for c in cases)
    pooled_localization_counts = LocalizationCounts(0, 0, 0)
    for c in cases:
        pooled_localization_counts = pooled_localization_counts + c.localization_counts
    pooled_redundant_count = sum(c.redundant_count for c in cases)
    pooled_malformed_record_count = sum(c.malformed_record_count for c in cases)

    pooled_precision_denominator = pooled_matched_count + pooled_false_positive_count

    pooled_detection_recall = _ratio(pooled_detected_count, pooled_defect_count)
    pooled_precision = _ratio(pooled_matched_count, pooled_precision_denominator)
    pooled_precision_strict = _ratio(
        pooled_matched_and_category_correct_count, pooled_precision_denominator
    )
    pooled_category_accuracy = _ratio(pooled_category_correct_count, pooled_detected_count)
    pooled_localization_accuracy = _ratio(pooled_localization_counts.exact, pooled_detected_count)

    return PooledMetrics(
        reviewer_id=reviewer_id,
        case_count=len(cases),
        pooled_defect_count=pooled_defect_count,
        pooled_detected_count=pooled_detected_count,
        pooled_matched_count=pooled_matched_count,
        pooled_false_positive_count=pooled_false_positive_count,
        pooled_matched_and_category_correct_count=pooled_matched_and_category_correct_count,
        pooled_category_correct_count=pooled_category_correct_count,
        pooled_localization_counts=pooled_localization_counts,
        pooled_redundant_count=pooled_redundant_count,
        pooled_malformed_record_count=pooled_malformed_record_count,
        pooled_detection_recall=pooled_detection_recall,
        pooled_precision=pooled_precision,
        pooled_precision_strict=pooled_precision_strict,
        pooled_category_accuracy=pooled_category_accuracy,
        pooled_localization_accuracy=pooled_localization_accuracy,
    )
