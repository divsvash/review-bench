"""Metric result types.

Every ratio field is ``float | None`` explicitly, so "undefined because the
denominator is zero" is enforced by the type itself (callers must handle
None), never silently coerced to 0.0 or 1.0.

CaseMetrics retains the underlying counts (not just the derived ratios) so
that ``compute_pooled_metrics`` can sum counts across a reviewer's cases and
compute pooled ratios once from the sums — never by averaging per-case
ratios, which would be mathematically wrong given per-case denominators
differ.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True, slots=True)
class LocalizationCounts:
    exact: int
    partial: int
    file_only: int

    def total(self) -> int:
        return self.exact + self.partial + self.file_only

    def __add__(self, other: "LocalizationCounts") -> "LocalizationCounts":
        return LocalizationCounts(
            exact=self.exact + other.exact,
            partial=self.partial + other.partial,
            file_only=self.file_only + other.file_only,
        )


@dataclass(frozen=True, slots=True)
class CaseMetrics:
    case_id: str

    # Detection (recall). None/None for a clean-control case — there is no
    # recall denominator for a case with zero ground-truth defects.
    defect_count: Optional[int]
    detected_count: Optional[int]

    # Precision
    matched_count: int
    false_positive_count: int

    # Precision_strict: matched AND category_correct
    matched_and_category_correct_count: int

    # Category accuracy (denominator = detected_count)
    category_correct_count: int

    # Localization (denominator = detected_count)
    localization_counts: LocalizationCounts

    # Reported separately; never enter precision/recall denominators.
    redundant_count: int
    malformed_record_count: int

    # Derived ratios — None exactly when the corresponding denominator is 0.
    detection_recall: Optional[float]
    precision: Optional[float]
    precision_strict: Optional[float]
    category_accuracy: Optional[float]
    localization_accuracy: Optional[float]


@dataclass(frozen=True, slots=True)
class PooledMetrics:
    """Pooled across one reviewer's own set of cases. Never pools across
    multiple reviewers — that aggregation is out of scope for this
    function and must never be introduced here."""

    reviewer_id: str
    case_count: int

    pooled_defect_count: int
    pooled_detected_count: int
    pooled_matched_count: int
    pooled_false_positive_count: int
    pooled_matched_and_category_correct_count: int
    pooled_category_correct_count: int
    pooled_localization_counts: LocalizationCounts
    pooled_redundant_count: int
    pooled_malformed_record_count: int

    pooled_detection_recall: Optional[float]
    pooled_precision: Optional[float]
    pooled_precision_strict: Optional[float]
    pooled_category_accuracy: Optional[float]
    pooled_localization_accuracy: Optional[float]
