"""Core domain types: Finding, MalformedRecord, Defect, and the closed
enumerations the frozen specification defines.

Category taxonomy (frozen, closed set of 5 values): the four defect
categories from the v0 taxonomy, plus ``unspecified`` — which the frozen
specification explicitly adds for (a) the always-flag-everything degenerate
baseline, and (b) any reviewer that declines to classify. ``unspecified`` is
a valid category; it is defined to never equal a real defect's category, so
a finding category of ``unspecified`` can never be ``category_correct``.
Any category string outside this set of 5 is unknown and must become a
MalformedRecord with reason "unknown_category" — it is never accepted as a
sixth valid value.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional


class Category(str, Enum):
    BOUNDARY = "boundary"
    LOGIC = "logic"
    RESOURCE_LIFECYCLE = "resource_lifecycle"
    EXCEPTION_HANDLING = "exception_handling"
    UNSPECIFIED = "unspecified"


class ClaimType(str, Enum):
    STATIC_OBSERVATION = "static_observation"
    TEST_EXECUTION = "test_execution"
    REPRODUCIBLE_BEHAVIOR = "reproducible_behavior"
    PRODUCTION_IMPACT = "production_impact"


class LocalizationTier(str, Enum):
    EXACT = "exact"
    PARTIAL = "partial"
    FILE_ONLY = "file_only"


# Fixed, integer tier weights (frozen). A line-based match (exact or partial)
# always outranks a file-only match for the same defect, by construction of
# these integers, not by numeric coincidence.
TIER_WEIGHT: dict[LocalizationTier, int] = {
    LocalizationTier.EXACT: 3,
    LocalizationTier.PARTIAL: 2,
    LocalizationTier.FILE_ONLY: 1,
}

# Malformed-record reasons (frozen, closed set).
MALFORMED_REASONS = frozenset(
    {
        "unknown_file",
        "invalid_range",
        "unknown_category",
        "unknown_claim_type",
        "unparseable",
    }
)


@dataclass(frozen=True, slots=True)
class Finding:
    """A single normalized, well-formed reviewer finding.

    Carries no ``status`` field — status (matched/redundant/false_positive)
    is assigned entirely by the matcher as output, never stored on the
    Finding itself. A Finding is only ever constructed by the normalizer
    after full validation; malformed input never becomes a Finding (see
    MalformedRecord).

    ``line_start``/``line_end`` are both None for a file-only finding (no
    line range supplied), or both set as a valid 1-indexed, inclusive range
    (``line_start <= line_end``) for a line-based finding. There is no
    partially-specified state — the normalizer rejects that as malformed
    ("invalid_range").

    ``confidence`` is already a fixed-precision decimal string (or None) by
    the time it reaches this type, per the frozen no-native-float
    canonicalization rule — never a native float.
    """

    finding_id: str  # full 64-char lowercase hex SHA-256 digest
    display_id: str  # finding_id[:12] — display only, never used in matching
    finding_instance: str
    file: str
    line_start: Optional[int]
    line_end: Optional[int]
    category: Category
    claim_type: ClaimType
    claim_text: str
    cited_evidence: Optional[str]
    confidence: Optional[str]

    def is_file_only(self) -> bool:
        return self.line_start is None


@dataclass(frozen=True, slots=True)
class MalformedRecord:
    """A reviewer-output item that failed normalization validation.

    Never constructed as, or convertible to, a Finding. Never passed to the
    matcher. Counted and reported separately; never silently converted into
    a false positive.
    """

    raw_fragment: str
    reason: str  # one of MALFORMED_REASONS
    detail: str

    def __post_init__(self) -> None:
        if self.reason not in MALFORMED_REASONS:
            raise ValueError(
                f"invalid MalformedRecord.reason: {self.reason!r}; "
                f"must be one of {sorted(MALFORMED_REASONS)}"
            )


@dataclass(frozen=True, slots=True)
class Defect:
    """A ground-truth defect. Always carries a concrete line range (ground
    truth is authored with a known location — unlike a Finding, a Defect is
    never file-only)."""

    defect_id: str
    category: Category
    file: str
    line_start: int
    line_end: int

    def __post_init__(self) -> None:
        if self.line_start <= 0 or self.line_end < self.line_start:
            raise ValueError(
                f"invalid Defect line range: "
                f"line_start={self.line_start}, line_end={self.line_end}"
            )
