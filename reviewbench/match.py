"""Single-defect matcher (v0).

Frozen interface: ``match(findings, defects) -> MatchResult`` is written to
remain stable if a future dataset requires multiple defects per case — only
this module's internal implementation would be swapped for a general
bipartite solver. For v0, where every case has at most one ground-truth
defect, a general solver is unneeded machinery; this module raises
NotImplementedError rather than silently running an inapplicable algorithm
if ever given more than one defect.

Eligibility (frozen):
  - A finding is eligible for a defect only if they share the same file.
  - A line-based finding (has a line range) is eligible if its range
    overlaps the defect's range, or the gap between them is <= tolerance
    T=2 lines.
  - A file-only finding (no line range) is eligible unconditionally, given
    the same file.

Tiers and weights (frozen, fixed integers — not continuous IoU):
  - exact = 3: line_start/line_end match exactly, or line-range IoU >= 0.8.
  - partial = 2: eligible but not exact.
  - file_only = 1: no line range supplied.
A line-based match (weight 2 or 3) always outranks a file-only match
(weight 1) for the same defect, by construction of these integers.

Selection (frozen, deterministic, order-independent):
  Among eligible findings for the (single) defect, rank by
  (-tier_weight, finding_id) ascending and select the first. finding_id is
  the full 64-character SHA-256 digest (never display_id) — this is both
  the tie-break key and what makes the result independent of input order,
  since it is fixed per finding before any shuffling.

Complexity: O(m log m) where m = number of findings (one sort) — not
O(n^3) Hungarian/Kuhn-Munkres, which this v0 scope does not need.
"""

from __future__ import annotations

from reviewbench.domain.outcomes import MatchResult, PerDefectOutcome, PerFindingOutcome
from reviewbench.domain.types import TIER_WEIGHT, Defect, Finding, LocalizationTier

_LINE_TOLERANCE = 2
_EXACT_IOU_THRESHOLD = 0.8


def _edge_eligible(f: Finding, d: Defect) -> bool:
    if f.file != d.file:
        return False
    if f.is_file_only():
        return True
    # f has a concrete line range at this point.
    overlap_lo = max(f.line_start, d.line_start)
    overlap_hi = min(f.line_end, d.line_end)
    if overlap_lo <= overlap_hi:
        return True
    if f.line_end < d.line_start:
        gap = d.line_start - f.line_end
    else:
        gap = f.line_start - d.line_end
    return gap <= _LINE_TOLERANCE


def _line_iou(f: Finding, d: Defect) -> float:
    overlap_lo = max(f.line_start, d.line_start)
    overlap_hi = min(f.line_end, d.line_end)
    overlap = max(0, overlap_hi - overlap_lo + 1)
    union_lo = min(f.line_start, d.line_start)
    union_hi = max(f.line_end, d.line_end)
    union = union_hi - union_lo + 1
    if union <= 0:
        return 0.0
    return overlap / union


def _tier(f: Finding, d: Defect) -> LocalizationTier:
    if f.is_file_only():
        return LocalizationTier.FILE_ONLY
    if f.line_start == d.line_start and f.line_end == d.line_end:
        return LocalizationTier.EXACT
    if _line_iou(f, d) >= _EXACT_IOU_THRESHOLD:
        return LocalizationTier.EXACT
    return LocalizationTier.PARTIAL


def match(
    case_id: str, findings: list[Finding], defects: list[Defect]
) -> MatchResult:
    """Match valid findings against ground-truth defects for one case.

    ``findings`` must contain only well-formed Finding objects (the output
    of ``normalize()``'s first return value) — malformed records are never
    accepted here and this function has no code path that inspects or
    filters for malformed-ness, because that type never reaches it.
    """
    seen_finding_ids: set[str] = set()
    for f in findings:
        if f.finding_id in seen_finding_ids:
            raise ValueError(f"duplicate finding_id in input: {f.finding_id!r}")
        seen_finding_ids.add(f.finding_id)

    if len(defects) > 1:
        raise NotImplementedError(
            "v0 matcher supports at most one defect per case; "
            "multi-defect cases require a general bipartite solver "
            "(not implemented in v0)"
        )

    per_defect: list[PerDefectOutcome] = []
    per_finding: list[PerFindingOutcome] = []

    if not defects:
        # Clean-control case: no defect to match against. Every well-formed
        # finding is, by definition, a false positive (there is nothing it
        # could be eligible for).
        for f in findings:
            per_finding.append(
                PerFindingOutcome(
                    finding_id=f.finding_id,
                    status="false_positive",
                    matched_defect_id=None,
                    tier=None,
                )
            )
        per_finding.sort(key=lambda o: o.finding_id)
        return MatchResult(case_id=case_id, per_defect=tuple(), per_finding=tuple(per_finding))

    defect = defects[0]
    eligible = [f for f in findings if _edge_eligible(f, defect)]

    if not eligible:
        per_defect.append(
            PerDefectOutcome(
                defect_id=defect.defect_id,
                detected=False,
                matched_finding_id=None,
                localization_tier=None,
                category_correct=None,
            )
        )
        matched_finding_ids: set[str] = set()
    else:
        # Deterministic, order-independent selection: rank by
        # (-tier_weight, finding_id ascending). finding_id is the full
        # 64-char digest, fixed per finding regardless of input order.
        ranked = sorted(
            eligible,
            key=lambda f: (-TIER_WEIGHT[_tier(f, defect)], f.finding_id),
        )
        winner = ranked[0]
        winner_tier = _tier(winner, defect)
        category_correct = winner.category == defect.category

        per_defect.append(
            PerDefectOutcome(
                defect_id=defect.defect_id,
                detected=True,
                matched_finding_id=winner.finding_id,
                localization_tier=winner_tier,
                category_correct=category_correct,
            )
        )
        matched_finding_ids = {winner.finding_id}

        for loser in ranked[1:]:
            per_finding.append(
                PerFindingOutcome(
                    finding_id=loser.finding_id,
                    status="redundant",
                    matched_defect_id=defect.defect_id,
                    tier=_tier(loser, defect),
                )
            )

        per_finding.append(
            PerFindingOutcome(
                finding_id=winner.finding_id,
                status="matched",
                matched_defect_id=defect.defect_id,
                tier=winner_tier,
            )
        )

    eligible_ids = {f.finding_id for f in eligible}
    for f in findings:
        if f.finding_id in eligible_ids:
            continue  # already recorded as matched/redundant above
        per_finding.append(
            PerFindingOutcome(
                finding_id=f.finding_id,
                status="false_positive",
                matched_defect_id=None,
                tier=None,
            )
        )

    # Sort per_finding by finding_id for a deterministic, order-independent
    # output ordering (the set of outcomes is already order-independent by
    # construction; this additionally makes the returned sequence itself
    # independent of input order, which simplifies equality assertions).
    per_finding.sort(key=lambda o: o.finding_id)

    return MatchResult(case_id=case_id, per_defect=tuple(per_defect), per_finding=tuple(per_finding))
