import hashlib

import pytest

from reviewbench.domain.metrics import CaseMetrics, LocalizationCounts
from reviewbench.domain.outcomes import (
    MatchResult,
    PerDefectOutcome,
    PerFindingOutcome,
)
from reviewbench.domain.types import (
    Category,
    ClaimType,
    Defect,
    Finding,
    LocalizationTier,
)


def _fid(seed="a"):
    return hashlib.sha256(seed.encode()).hexdigest()


def _finding_kwargs(**over):
    fid = _fid()
    base = dict(
        finding_id=fid,
        display_id=fid[:12],
        finding_instance="0",
        file="src/parse.py",
        line_start=41,
        line_end=41,
        category=Category.BOUNDARY,
        claim_type=ClaimType.STATIC_OBSERVATION,
        claim_text="claim",
        cited_evidence=None,
        confidence=None,
    )
    base.update(over)
    return base


@pytest.mark.parametrize(
    "over",
    [
        dict(line_start=10, line_end=None),
        dict(line_start=None, line_end=10),
        dict(line_start=10, line_end=5),
        dict(line_start=0, line_end=0),
        dict(line_start=True, line_end=True),
        dict(line_start=1.5, line_end=2.5),
        dict(display_id="wrongwrong12"),
        dict(finding_id="not-hex"),
        dict(finding_id="A" * 64),
        dict(finding_instance=""),
        dict(finding_instance="-1"),
        dict(file=""),
        dict(category="boundary"),
        dict(claim_type="static_observation"),
        dict(claim_text="   "),
        dict(confidence=0.5),
        dict(confidence="0.85"),
        dict(confidence="nan"),
        dict(cited_evidence=42),
    ],
)
def test_finding_rejects_impossible_states(over):
    with pytest.raises(ValueError):
        Finding(**_finding_kwargs(**over))


def test_finding_accepts_file_only_and_valid_confidence():
    f = Finding(**_finding_kwargs(line_start=None, line_end=None, confidence="0.8500"))
    assert f.is_file_only()
    assert f.confidence == "0.8500"


def _defect_kwargs(**over):
    base = dict(
        defect_id="d1", category=Category.BOUNDARY, file="src/parse.py",
        line_start=41, line_end=41,
    )
    base.update(over)
    return base


@pytest.mark.parametrize(
    "over",
    [
        dict(category=Category.UNSPECIFIED),
        dict(category="boundary"),
        dict(line_start=1.5, line_end=2.5),
        dict(line_start=True, line_end=True),
        dict(line_start=0),
        dict(line_start=10, line_end=5),
        dict(defect_id=""),
        dict(file=""),
    ],
)
def test_defect_rejects_invalid_states(over):
    with pytest.raises(ValueError):
        Defect(**_defect_kwargs(**over))


def test_per_finding_rejects_unknown_status():
    with pytest.raises(ValueError, match="status"):
        PerFindingOutcome(finding_id=_fid(), status="bogus", matched_defect_id=None, tier=None)
    with pytest.raises(ValueError, match="status"):
        PerFindingOutcome(
            finding_id=_fid(), status="bogus",
            matched_defect_id="d1", tier=LocalizationTier.EXACT,
        )


def test_match_result_rejects_duplicate_finding_ids():
    fid = _fid("dup")
    with pytest.raises(ValueError, match="duplicate finding"):
        MatchResult(
            "c1", (),
            (
                PerFindingOutcome(fid, "false_positive", None, None),
                PerFindingOutcome(fid, "false_positive", None, None),
            ),
        )


def test_match_result_rejects_dangling_matched_id():
    with pytest.raises(ValueError):
        MatchResult(
            "c1",
            (PerDefectOutcome("d1", True, _fid("missing"), LocalizationTier.EXACT, True),),
            (),
        )


def test_match_result_rejects_multiple_matches_for_one_defect():
    f1, f2 = _fid("one"), _fid("two")
    with pytest.raises(ValueError):
        MatchResult(
            "c1",
            (PerDefectOutcome("d1", True, f1, LocalizationTier.EXACT, True),),
            (
                PerFindingOutcome(f1, "matched", "d1", LocalizationTier.EXACT),
                PerFindingOutcome(f2, "matched", "d1", LocalizationTier.EXACT),
            ),
        )


def test_match_result_rejects_matched_for_undetected_defect():
    fid = _fid("x")
    with pytest.raises(ValueError):
        MatchResult(
            "c1",
            (PerDefectOutcome("d1", False, None, None, None),),
            (PerFindingOutcome(fid, "matched", "d1", LocalizationTier.EXACT),),
        )


def test_case_metrics_rejects_impossible_counts_and_ratios():
    base = dict(
        case_id="c1", defect_count=1, detected_count=1, matched_count=1,
        false_positive_count=0, matched_and_category_correct_count=1,
        category_correct_count=1,
        localization_counts=LocalizationCounts(1, 0, 0),
        redundant_count=0, malformed_record_count=0,
        detection_recall=1.0, precision=1.0, precision_strict=1.0,
        category_accuracy=1.0, localization_accuracy=1.0,
    )
    CaseMetrics(**base)  # valid baseline
    for over in [
        dict(detection_recall=42.0),
        dict(detection_recall=None),
        dict(matched_count=-1),
        dict(matched_count=True),
        dict(detected_count=2),
        dict(localization_counts=LocalizationCounts(0, 0, 0)),
        dict(precision_strict=0.5),
        dict(malformed_record_count=-3),
        dict(case_id=""),
    ]:
        with pytest.raises(ValueError):
            CaseMetrics(**{**base, **over})


def test_localization_counts_validation_and_add():
    with pytest.raises(ValueError):
        LocalizationCounts(-1, 0, 0)
    with pytest.raises(ValueError):
        LocalizationCounts(True, 0, 0)
    assert LocalizationCounts(1, 2, 3) + LocalizationCounts(1, 1, 1) == LocalizationCounts(2, 3, 4)
    with pytest.raises(TypeError):
        LocalizationCounts(1, 0, 0) + 5  # type: ignore[operator]
