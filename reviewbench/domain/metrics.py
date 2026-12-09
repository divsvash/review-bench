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


def _require_nonneg_int(value: object, name: str) -> int:
    if type(value) is not int or value < 0:  # type: ignore[operator]
        raise ValueError(f"{name} must be a non-negative int (not bool)")
    return value  # type: ignore[return-value]


def _check_ratio(value: object, numerator: int, denominator: int, name: str) -> None:
    if denominator == 0:
        if value is not None:
            raise ValueError(f"{name} must be None when its denominator is 0")
        return
    if value is None or type(value) is bool or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number when its denominator is non-zero")
    if value != numerator / denominator:
        raise ValueError(f"{name} must equal {numerator}/{denominator}")


@dataclass(frozen=True, slots=True)
class LocalizationCounts:
    exact: int
    partial: int
    file_only: int

    def __post_init__(self) -> None:
        _require_nonneg_int(self.exact, "LocalizationCounts.exact")
        _require_nonneg_int(self.partial, "LocalizationCounts.partial")
        _require_nonneg_int(self.file_only, "LocalizationCounts.file_only")

    def total(self) -> int:
        return self.exact + self.partial + self.file_only

    def __add__(self, other: object) -> "LocalizationCounts":
        if not isinstance(other, LocalizationCounts):
            return NotImplemented
        return LocalizationCounts(
            exact=self.exact + other.exact,
            partial=self.partial + other.partial,
            file_only=self.file_only + other.file_only,
        )


@dataclass(frozen=True, slots=True)
class CaseMetrics:
    case_id: str

    # Detection (recall). For a clean-control case computed with
    # defect_count=0 this is 0/0 (detected_count=0, recall None); both
    # fields are None only when defect_count is genuinely unknown (None).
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

    def __post_init__(self) -> None:
        if not isinstance(self.case_id, str) or not self.case_id.strip():
            raise ValueError("CaseMetrics.case_id must be a non-empty string")
        if (self.defect_count is None) != (self.detected_count is None):
            raise ValueError("defect_count and detected_count must be both None or both set")
        if self.defect_count is not None:
            _require_nonneg_int(self.defect_count, "defect_count")
            _require_nonneg_int(self.detected_count, "detected_count")
            if self.detected_count > self.defect_count:  # type: ignore[operator]
                raise ValueError("detected_count cannot exceed defect_count")
        _require_nonneg_int(self.matched_count, "matched_count")
        _require_nonneg_int(self.false_positive_count, "false_positive_count")
        _require_nonneg_int(
            self.matched_and_category_correct_count, "matched_and_category_correct_count"
        )
        _require_nonneg_int(self.category_correct_count, "category_correct_count")
        _require_nonneg_int(self.redundant_count, "redundant_count")
        _require_nonneg_int(self.malformed_record_count, "malformed_record_count")
        if not isinstance(self.localization_counts, LocalizationCounts):
            raise ValueError("localization_counts must be a LocalizationCounts")
        if self.matched_and_category_correct_count > self.matched_count:
            raise ValueError("matched_and_category_correct_count cannot exceed matched_count")
        detected = self.detected_count or 0
        if self.detected_count is not None:
            if self.category_correct_count > detected:
                raise ValueError("category_correct_count cannot exceed detected_count")
            if self.localization_counts.total() != detected:
                raise ValueError("localization_counts total must equal detected_count")
        elif self.category_correct_count > self.localization_counts.total():
            # detected is suppressed to None, but raw counts are retained.
            raise ValueError("category_correct_count cannot exceed localization total")
        precision_denominator = self.matched_count + self.false_positive_count
        _check_ratio(
            self.detection_recall,
            self.detected_count or 0,
            self.defect_count or 0,
            "detection_recall",
        )
        _check_ratio(self.precision, self.matched_count, precision_denominator, "precision")
        _check_ratio(
            self.precision_strict,
            self.matched_and_category_correct_count,
            precision_denominator,
            "precision_strict",
        )
        _check_ratio(self.category_accuracy, self.category_correct_count, detected, "category_accuracy")
        _check_ratio(
            self.localization_accuracy,
            self.localization_counts.exact,
            detected,
            "localization_accuracy",
        )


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

    def __post_init__(self) -> None:
        if not isinstance(self.reviewer_id, str) or not self.reviewer_id.strip():
            raise ValueError("PooledMetrics.reviewer_id must be a non-empty string")
        for name in (
            "case_count",
            "pooled_defect_count",
            "pooled_detected_count",
            "pooled_matched_count",
            "pooled_false_positive_count",
            "pooled_matched_and_category_correct_count",
            "pooled_category_correct_count",
            "pooled_redundant_count",
            "pooled_malformed_record_count",
        ):
            _require_nonneg_int(getattr(self, name), name)
        if not isinstance(self.pooled_localization_counts, LocalizationCounts):
            raise ValueError("pooled_localization_counts must be a LocalizationCounts")
        if self.pooled_detected_count > self.pooled_defect_count:
            raise ValueError("pooled_detected_count cannot exceed pooled_defect_count")
        if self.pooled_matched_and_category_correct_count > self.pooled_matched_count:
            raise ValueError("pooled matched-and-category-correct cannot exceed pooled matched")
        if self.pooled_category_correct_count > self.pooled_detected_count:
            raise ValueError("pooled_category_correct_count cannot exceed pooled_detected_count")
        if self.pooled_localization_counts.total() != self.pooled_detected_count:
            raise ValueError("pooled localization total must equal pooled_detected_count")
        precision_denominator = self.pooled_matched_count + self.pooled_false_positive_count
        _check_ratio(
            self.pooled_detection_recall,
            self.pooled_detected_count,
            self.pooled_defect_count,
            "pooled_detection_recall",
        )
        _check_ratio(
            self.pooled_precision,
            self.pooled_matched_count,
            precision_denominator,
            "pooled_precision",
        )
        _check_ratio(
            self.pooled_precision_strict,
            self.pooled_matched_and_category_correct_count,
            precision_denominator,
            "pooled_precision_strict",
        )
        _check_ratio(
            self.pooled_category_accuracy,
            self.pooled_category_correct_count,
            self.pooled_detected_count,
            "pooled_category_accuracy",
        )
        _check_ratio(
            self.pooled_localization_accuracy,
            self.pooled_localization_counts.exact,
            self.pooled_detected_count,
            "pooled_localization_accuracy",
        )
