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
        if not isinstance(self.defect_id, str) or not self.defect_id.strip():
            raise ValueError("PerDefectOutcome.defect_id must be a non-empty string")
        if type(self.detected) is not bool:
            raise ValueError("PerDefectOutcome.detected must be a bool")
        if self.matched_finding_id is not None and (
            not isinstance(self.matched_finding_id, str) or not self.matched_finding_id.strip()
        ):
            raise ValueError("matched_finding_id must be a non-empty string or None")
        if self.localization_tier is not None and not isinstance(
            self.localization_tier, LocalizationTier
        ):
            raise ValueError("localization_tier must be a LocalizationTier or None")
        if self.category_correct is not None and type(self.category_correct) is not bool:
            raise ValueError("category_correct must be a bool or None")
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
        if self.status not in ("matched", "redundant", "false_positive"):
            raise ValueError(f"invalid PerFindingOutcome.status: {self.status!r}")
        if not isinstance(self.finding_id, str) or not self.finding_id.strip():
            raise ValueError("PerFindingOutcome.finding_id must be a non-empty string")
        if self.matched_defect_id is not None and (
            not isinstance(self.matched_defect_id, str) or not self.matched_defect_id.strip()
        ):
            raise ValueError("matched_defect_id must be a non-empty string or None")
        if self.tier is not None and not isinstance(self.tier, LocalizationTier):
            raise ValueError("tier must be a LocalizationTier or None")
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

    def __post_init__(self) -> None:
        if not isinstance(self.case_id, str) or not self.case_id.strip():
            raise ValueError("MatchResult.case_id must be a non-empty string")
        # Normalize list inputs to tuples; reject other containers.
        for name in ("per_defect", "per_finding"):
            value = getattr(self, name)
            if isinstance(value, list):
                object.__setattr__(self, name, tuple(value))
            elif not isinstance(value, tuple):
                raise ValueError(f"MatchResult.{name} must be a tuple")
        defect_ids = [pd.defect_id for pd in self.per_defect]
        if len(set(defect_ids)) != len(defect_ids):
            raise ValueError("MatchResult has duplicate defect_id values")
        finding_ids = [pf.finding_id for pf in self.per_finding]
        if len(set(finding_ids)) != len(finding_ids):
            raise ValueError("MatchResult has duplicate finding_id values")
        defects_by_id = {pd.defect_id: pd for pd in self.per_defect}
        findings_by_id = {pf.finding_id: pf for pf in self.per_finding}
        matched_per_defect: dict[str, int] = {}
        for pf in self.per_finding:
            if pf.status == "false_positive":
                continue
            assert pf.matched_defect_id is not None  # enforced by PerFindingOutcome
            defect = defects_by_id.get(pf.matched_defect_id)
            if defect is None:
                raise ValueError(
                    f"finding {pf.finding_id!r} references unknown defect "
                    f"{pf.matched_defect_id!r}"
                )
            if not defect.detected:
                raise ValueError(
                    f"finding {pf.finding_id!r} references undetected defect "
                    f"{pf.matched_defect_id!r}"
                )
            if pf.status == "matched":
                matched_per_defect[pf.matched_defect_id] = (
                    matched_per_defect.get(pf.matched_defect_id, 0) + 1
                )
                if defect.matched_finding_id != pf.finding_id:
                    raise ValueError(
                        f"matched finding {pf.finding_id!r} does not correspond to "
                        f"defect {defect.defect_id!r} matched_finding_id"
                    )
                if defect.localization_tier != pf.tier:
                    raise ValueError(
                        f"matched finding {pf.finding_id!r} tier does not match "
                        f"defect {defect.defect_id!r} localization_tier"
                    )
            else:  # redundant
                if defect.matched_finding_id == pf.finding_id:
                    raise ValueError("redundant finding cannot be the matched finding")
        for pd in self.per_defect:
            count = matched_per_defect.get(pd.defect_id, 0)
            if pd.detected:
                if count != 1:
                    raise ValueError(
                        f"detected defect {pd.defect_id!r} must have exactly one "
                        f"matched finding, found {count}"
                    )
                assert pd.matched_finding_id is not None
                winner = findings_by_id.get(pd.matched_finding_id)
                if winner is None or winner.status != "matched":
                    raise ValueError(
                        f"defect {pd.defect_id!r} matched_finding_id has no "
                        "corresponding matched PerFindingOutcome"
                    )
            elif count:
                raise ValueError(f"undetected defect {pd.defect_id!r} has a matched finding")
