"""Per-defect and per-finding outcomes, and MatchResult.

Detection, localization, and category-classification are kept as
independent fields on PerDefectOutcome — never collapsed into a single
TP/FP/FN classification. A defect can be ``detected=True`` with
``category_correct=False`` (correctly located, wrong category); that must
never be reducible to a single pass/fail bit anywhere in this schema or in
downstream reporting.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional

from reviewbench.domain.types import LocalizationTier

FindingStatus = Literal["matched", "redundant", "false_positive"]


@dataclass(frozen=True, slots=True)
class PerDefectOutcome:
    defect_id: str
    detected: bool
    matched_finding_id: Optional[str]
    localization_tier: Optional[LocalizationTier]
    category_correct: Optional[bool]

    def __post_init__(self) -> None:
        if not self.detected:
            # An undetected defect has no classification or localization
            # outcome to be right or wrong about — these must be None
            # (never False/None-coerced-to-zero), per the frozen spec.
            if self.matched_finding_id is not None:
                raise ValueError(
                    "matched_finding_id must be None when detected=False"
                )
            if self.localization_tier is not None:
                raise ValueError(
                    "localization_tier must be None when detected=False"
                )
            if self.category_correct is not None:
                raise ValueError(
                    "category_correct must be None when detected=False"
                )
        else:
            if self.matched_finding_id is None:
                raise ValueError(
                    "matched_finding_id must be set when detected=True"
                )
            if self.localization_tier is None:
                raise ValueError(
                    "localization_tier must be set when detected=True"
                )
            if self.category_correct is None:
                raise ValueError(
                    "category_correct must be set (True/False) when "
                    "detected=True"
                )


@dataclass(frozen=True, slots=True)
class PerFindingOutcome:
    """``matched_defect_id``/``tier`` identify which defect this finding was
    eligible for and at what tier.

    - status == "matched": both set (the defect it won, and at what tier).
    - status == "redundant": both set (it was eligible for the same defect,
      at some tier, but lost the ranking to another finding). Redundant
      findings are never counted as matches or as false positives.
    - status == "false_positive": both None (no eligible defect existed at
      all — wrong file, or right file with no overlap/tolerance/file-only
      eligibility).
    """

    finding_id: str
    status: FindingStatus
    matched_defect_id: Optional[str]
    tier: Optional[LocalizationTier]

    def __post_init__(self) -> None:
        paired = (self.matched_defect_id is None) == (self.tier is None)
        if not paired:
            raise ValueError(
                "matched_defect_id and tier must be both set or both None"
            )
        if self.status == "false_positive" and self.matched_defect_id is not None:
            raise ValueError(
                "matched_defect_id and tier must be None when "
                "status='false_positive'"
            )
        if self.status in ("matched", "redundant") and self.matched_defect_id is None:
            raise ValueError(
                f"matched_defect_id and tier must be set when status={self.status!r}"
            )


@dataclass(frozen=True, slots=True)
class MatchResult:
    case_id: str
    per_defect: tuple[PerDefectOutcome, ...]
    per_finding: tuple[PerFindingOutcome, ...]
