import pytest

from reviewbench.domain.metrics import CaseMetrics, LocalizationCounts
from reviewbench.domain.outcomes import MatchResult, PerDefectOutcome, PerFindingOutcome
from reviewbench.domain.types import LocalizationTier
from reviewbench.metrics import compute_case_metrics, compute_pooled_metrics


def _hex_id(seed: str) -> str:
    import hashlib

    return hashlib.sha256(seed.encode()).hexdigest()


# --- the frozen §4 worked example -------------------------------------------
# Seeded case, one defect. One finding achieves exact localization but the
# wrong category; a second, unrelated finding is a false positive.


def test_frozen_example_arithmetic():
    matched_id = _hex_id("matched")
    fp_id = _hex_id("fp")

    match_result = MatchResult(
        case_id="c_7f0a2d91",
        per_defect=(
            PerDefectOutcome(
                defect_id="d_001",
                detected=True,
                matched_finding_id=matched_id,
                localization_tier=LocalizationTier.EXACT,
                category_correct=False,
            ),
        ),
        per_finding=(
            PerFindingOutcome(finding_id=matched_id, status="matched", matched_defect_id="d_001", tier=LocalizationTier.EXACT),
            PerFindingOutcome(finding_id=fp_id, status="false_positive", matched_defect_id=None, tier=None),
        ),
    )

    metrics = compute_case_metrics("c_7f0a2d91", match_result, defect_count=1, malformed_record_count=0)

    assert metrics.detection_recall == 1.0
    assert metrics.localization_counts.exact == 1
    assert metrics.localization_counts.partial == 0
    assert metrics.localization_counts.file_only == 0
    assert metrics.localization_accuracy == 1.0
    assert metrics.category_accuracy == 0.0
    assert metrics.precision == 0.5
    assert metrics.precision_strict == 0.0  # denominator=2, nonzero -> 0.0, not None
    assert metrics.redundant_count == 0
    assert metrics.false_positive_count == 1
    assert metrics.matched_count == 1


# --- null-denominator behavior -----------------------------------------------


def test_clean_control_case_has_no_recall_and_empty_findings_yields_null_precision():
    match_result = MatchResult(case_id="c_clean", per_defect=(), per_finding=())
    metrics = compute_case_metrics("c_clean", match_result, defect_count=0, malformed_record_count=0)
    assert metrics.detection_recall is None  # 0/0 denominator: no defects in this case
    assert metrics.precision is None  # 0 matched + 0 false_positive: undefined
    assert metrics.precision_strict is None
    assert metrics.category_accuracy is None  # 0 detected: undefined
    assert metrics.localization_accuracy is None


def test_clean_control_with_false_positive_has_defined_precision_of_zero():
    fp_id = _hex_id("fp")
    match_result = MatchResult(
        case_id="c_clean",
        per_defect=(),
        per_finding=(PerFindingOutcome(finding_id=fp_id, status="false_positive", matched_defect_id=None, tier=None),),
    )
    metrics = compute_case_metrics("c_clean", match_result, defect_count=0, malformed_record_count=0)
    assert metrics.precision == 0.0  # denominator=1, nonzero -> defined, not null
    assert metrics.detection_recall is None  # still no defects in this case


def test_seeded_case_no_detection_recall_is_zero_not_null():
    match_result = MatchResult(
        case_id="c_seeded",
        per_defect=(
            PerDefectOutcome(
                defect_id="d_001", detected=False, matched_finding_id=None, localization_tier=None, category_correct=None
            ),
        ),
        per_finding=(),
    )
    metrics = compute_case_metrics("c_seeded", match_result, defect_count=1, malformed_record_count=0)
    assert metrics.detection_recall == 0.0  # defined: 0/1, denominator nonzero
    assert metrics.category_accuracy is None  # 0 detected -> undefined
    assert metrics.localization_accuracy is None


def test_malformed_count_reported_but_never_in_precision_denominator():
    fp_id = _hex_id("fp")
    match_result = MatchResult(
        case_id="c1",
        per_defect=(),
        per_finding=(PerFindingOutcome(finding_id=fp_id, status="false_positive", matched_defect_id=None, tier=None),),
    )
    metrics = compute_case_metrics("c1", match_result, defect_count=0, malformed_record_count=5)
    assert metrics.malformed_record_count == 5
    assert metrics.precision == 0.0  # denominator is 1 (fp only); malformed count plays no role


# --- pooled metrics: aggregate counts first, never average ratios ----------


def test_pooled_metrics_aggregates_counts_not_ratios():
    # Case A: 1/1 detected, precision 1/1 = 1.0
    matched_a = _hex_id("a_matched")
    result_a = MatchResult(
        case_id="a",
        per_defect=(
            PerDefectOutcome(
                defect_id="d_a", detected=True, matched_finding_id=matched_a,
                localization_tier=LocalizationTier.EXACT, category_correct=True,
            ),
        ),
        per_finding=(
            PerFindingOutcome(finding_id=matched_a, status="matched", matched_defect_id="d_a", tier=LocalizationTier.EXACT),
        ),
    )
    metrics_a = compute_case_metrics("a", result_a, defect_count=1, malformed_record_count=0)

    # Case B: 0/1 detected, one false positive -> precision 0/1 = 0.0
    fp_b = _hex_id("b_fp")
    result_b = MatchResult(
        case_id="b",
        per_defect=(
            PerDefectOutcome(
                defect_id="d_b", detected=False, matched_finding_id=None, localization_tier=None, category_correct=None
            ),
        ),
        per_finding=(
            PerFindingOutcome(finding_id=fp_b, status="false_positive", matched_defect_id=None, tier=None),
        ),
    )
    metrics_b = compute_case_metrics("b", result_b, defect_count=1, malformed_record_count=2)

    pooled = compute_pooled_metrics("reviewer_x", [metrics_a, metrics_b])

    # Naive average of ratios would give (1.0 + 0.0)/2 = 0.5 for both
    # recall and precision. Correct pooled values, from summed counts:
    #   recall: (1 detected) / (2 defects) = 0.5  -- coincidentally equal here
    #   precision: (1 matched) / (1 matched + 1 false_positive) = 0.5
    # So instead assert against the summed counts directly, which is the
    # actual thing being tested (not the coincidental ratio value).
    assert pooled.pooled_defect_count == 2
    assert pooled.pooled_detected_count == 1
    assert pooled.pooled_matched_count == 1
    assert pooled.pooled_false_positive_count == 1
    assert pooled.pooled_detection_recall == 0.5
    assert pooled.pooled_precision == 0.5
    assert pooled.pooled_malformed_record_count == 2  # reported, not in any denominator


def test_pooled_metrics_distinguishes_from_naive_ratio_averaging():
    # Case A: precision 1/2 (1 matched, 1 fp). Case B: precision 1/1 (1 matched, 0 fp).
    # Naive average of ratios = (0.5 + 1.0)/2 = 0.75
    # Correct pooled = (1+1) matched / ((1+1) matched + (1+0) fp) = 2/3
    matched_a = _hex_id("ma")
    fp_a = _hex_id("fa")
    result_a = MatchResult(
        case_id="a",
        per_defect=(
            PerDefectOutcome(defect_id="d_a", detected=True, matched_finding_id=matched_a,
                              localization_tier=LocalizationTier.EXACT, category_correct=True),
        ),
        per_finding=(
            PerFindingOutcome(finding_id=matched_a, status="matched", matched_defect_id="d_a", tier=LocalizationTier.EXACT),
            PerFindingOutcome(finding_id=fp_a, status="false_positive", matched_defect_id=None, tier=None),
        ),
    )
    matched_b = _hex_id("mb")
    result_b = MatchResult(
        case_id="b",
        per_defect=(
            PerDefectOutcome(defect_id="d_b", detected=True, matched_finding_id=matched_b,
                              localization_tier=LocalizationTier.EXACT, category_correct=True),
        ),
        per_finding=(
            PerFindingOutcome(finding_id=matched_b, status="matched", matched_defect_id="d_b", tier=LocalizationTier.EXACT),
        ),
    )
    ma = compute_case_metrics("a", result_a, defect_count=1, malformed_record_count=0)
    mb = compute_case_metrics("b", result_b, defect_count=1, malformed_record_count=0)
    assert ma.precision == 0.5
    assert mb.precision == 1.0

    pooled = compute_pooled_metrics("reviewer_x", [ma, mb])
    assert pooled.pooled_precision == pytest.approx(2 / 3)
    assert pooled.pooled_precision != 0.75  # would be the (wrong) naive average


def _ratio_or_none(num, den):
    return None if den == 0 else num / den


def _case_metrics(case_id, *, defect, detected, matched, fp, matched_cat, cat_correct, exact):
    loc = LocalizationCounts(exact=exact, partial=detected - exact, file_only=0)
    pden = matched + fp
    return CaseMetrics(
        case_id=case_id,
        defect_count=defect,
        detected_count=detected,
        matched_count=matched,
        false_positive_count=fp,
        matched_and_category_correct_count=matched_cat,
        category_correct_count=cat_correct,
        localization_counts=loc,
        redundant_count=0,
        malformed_record_count=0,
        detection_recall=_ratio_or_none(detected, defect),
        precision=_ratio_or_none(matched, pden),
        precision_strict=_ratio_or_none(matched_cat, pden),
        category_accuracy=_ratio_or_none(cat_correct, detected),
        localization_accuracy=_ratio_or_none(exact, detected),
    )


def test_pooled_recall_from_summed_counts_not_ratio_average():
    a = _case_metrics("a", defect=4, detected=1, matched=1, fp=0, matched_cat=0, cat_correct=0, exact=0)
    b = _case_metrics("b", defect=1, detected=1, matched=1, fp=0, matched_cat=1, cat_correct=1, exact=1)
    pooled = compute_pooled_metrics("r", [a, b])
    assert pooled.pooled_detection_recall == pytest.approx(2 / 5)
    assert pooled.pooled_detection_recall != pytest.approx((0.25 + 1.0) / 2)


def test_pooled_category_accuracy_from_summed_counts_not_ratio_average():
    a = _case_metrics("a", defect=4, detected=4, matched=4, fp=0, matched_cat=1, cat_correct=1, exact=4)
    b = _case_metrics("b", defect=1, detected=1, matched=1, fp=0, matched_cat=1, cat_correct=1, exact=1)
    pooled = compute_pooled_metrics("r", [a, b])
    assert pooled.pooled_category_accuracy == pytest.approx(2 / 5)
    assert pooled.pooled_category_accuracy != pytest.approx((0.25 + 1.0) / 2)


def test_pooled_localization_accuracy_from_summed_counts_not_ratio_average():
    a = _case_metrics("a", defect=4, detected=4, matched=4, fp=0, matched_cat=1, cat_correct=1, exact=1)
    b = _case_metrics("b", defect=1, detected=1, matched=1, fp=0, matched_cat=1, cat_correct=1, exact=1)
    pooled = compute_pooled_metrics("r", [a, b])
    assert pooled.pooled_localization_accuracy == pytest.approx(2 / 5)
    assert pooled.pooled_localization_accuracy != pytest.approx((0.25 + 1.0) / 2)


def test_pooled_precision_strict_from_summed_counts_not_ratio_average():
    a = _case_metrics("a", defect=4, detected=4, matched=4, fp=0, matched_cat=1, cat_correct=1, exact=4)
    b = _case_metrics("b", defect=1, detected=1, matched=1, fp=0, matched_cat=1, cat_correct=1, exact=1)
    pooled = compute_pooled_metrics("r", [a, b])
    assert pooled.pooled_precision_strict == pytest.approx(2 / 5)
    assert pooled.pooled_precision_strict != pytest.approx((0.25 + 1.0) / 2)


def test_pooled_all_clean_null_denominators():
    clean_empty = compute_case_metrics(
        "c1", MatchResult("c1", (), ()), defect_count=0, malformed_record_count=0
    )
    fp_id = _hex_id("clean_fp")
    clean_fp = compute_case_metrics(
        "c2",
        MatchResult("c2", (), (PerFindingOutcome(fp_id, "false_positive", None, None),)),
        defect_count=0,
        malformed_record_count=0,
    )
    pooled = compute_pooled_metrics("r", [clean_empty, clean_fp])
    assert pooled.pooled_defect_count == 0
    assert pooled.pooled_detection_recall is None
    assert pooled.pooled_category_accuracy is None
    assert pooled.pooled_localization_accuracy is None
    assert pooled.pooled_precision == 0.0
    assert pooled.pooled_precision_strict == 0.0


def test_pooled_empty_list_all_null():
    pooled = compute_pooled_metrics("r", [])
    assert pooled.case_count == 0
    assert pooled.pooled_detection_recall is None
    assert pooled.pooled_precision is None
    assert pooled.pooled_category_accuracy is None


def test_pooled_rejects_unknown_defect_count_case():
    unknown = CaseMetrics(
        case_id="u", defect_count=None, detected_count=None, matched_count=0,
        false_positive_count=0, matched_and_category_correct_count=0,
        category_correct_count=0, localization_counts=LocalizationCounts(0, 0, 0),
        redundant_count=0, malformed_record_count=0, detection_recall=None,
        precision=None, precision_strict=None, category_accuracy=None,
        localization_accuracy=None,
    )
    with pytest.raises(ValueError, match="unknown defect"):
        compute_pooled_metrics("r", [unknown])


def test_compute_case_metrics_validates_inputs():
    matched_id = _hex_id("m")
    mr = MatchResult(
        "c_inner",
        (PerDefectOutcome("d1", True, matched_id, LocalizationTier.EXACT, True),),
        (PerFindingOutcome(matched_id, "matched", "d1", LocalizationTier.EXACT),),
    )
    with pytest.raises(ValueError, match="does not match"):
        compute_case_metrics("c_outer", mr, defect_count=1, malformed_record_count=0)
    with pytest.raises(ValueError, match="must equal"):
        compute_case_metrics("c_inner", mr, defect_count=0, malformed_record_count=0)
    with pytest.raises(ValueError, match="0 or 1"):
        compute_case_metrics("c_inner", mr, defect_count=5, malformed_record_count=0)
    with pytest.raises(ValueError, match="non-negative int"):
        compute_case_metrics("c_inner", mr, defect_count=1, malformed_record_count=-1)
    with pytest.raises(ValueError, match="0 or 1"):
        compute_case_metrics("c_inner", mr, defect_count=True, malformed_record_count=0)


def test_redundant_excluded_from_precision_denominator():
    matched_id, red_id = _hex_id("rm"), _hex_id("rr")
    mr = MatchResult(
        "c1",
        (PerDefectOutcome("d1", True, matched_id, LocalizationTier.EXACT, True),),
        (
            PerFindingOutcome(matched_id, "matched", "d1", LocalizationTier.EXACT),
            PerFindingOutcome(red_id, "redundant", "d1", LocalizationTier.PARTIAL),
        ),
    )
    metrics = compute_case_metrics("c1", mr, defect_count=1, malformed_record_count=0)
    assert metrics.redundant_count == 1
    assert metrics.precision == 1.0
    assert metrics.localization_counts.exact == 1
    assert metrics.localization_counts.partial == 0
