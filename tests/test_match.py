import random

import pytest

from reviewbench.domain.types import Category, ClaimType, Defect, Finding, LocalizationTier
from reviewbench.match import match


def _finding(
    finding_id: str,
    file: str = "src/parse.py",
    line_start: int | None = 41,
    line_end: int | None = 41,
    category: Category = Category.BOUNDARY,
    finding_instance: str = "0",
    display_id: str | None = None,
) -> Finding:
    return Finding(
        finding_id=finding_id,
        display_id=display_id if display_id is not None else finding_id[:12],
        finding_instance=finding_instance,
        file=file,
        line_start=line_start,
        line_end=line_end,
        category=category,
        claim_type=ClaimType.STATIC_OBSERVATION,
        claim_text="some claim",
        cited_evidence=None,
        confidence=None,
    )


def _defect(
    defect_id: str = "d_001",
    file: str = "src/parse.py",
    line_start: int = 41,
    line_end: int = 41,
    category: Category = Category.BOUNDARY,
) -> Defect:
    return Defect(defect_id=defect_id, category=category, file=file, line_start=line_start, line_end=line_end)


def _hex_id(seed: str) -> str:
    # deterministic fake 64-hex-char id for test fixtures
    import hashlib

    return hashlib.sha256(seed.encode()).hexdigest()


# --- basic eligibility and tiers --------------------------------------------


def test_exact_line_match_is_exact_tier_and_detected():
    d = _defect(line_start=41, line_end=41)
    f = _finding(_hex_id("a"), line_start=41, line_end=41)
    result = match("c1", [f], [d])
    assert result.per_defect[0].detected is True
    assert result.per_defect[0].localization_tier == LocalizationTier.EXACT
    assert result.per_defect[0].category_correct is True


def test_wrong_file_is_ineligible_false_positive():
    d = _defect(file="src/parse.py")
    f = _finding(_hex_id("a"), file="src/other.py")
    result = match("c1", [f], [d])
    assert result.per_defect[0].detected is False
    assert result.per_finding[0].status == "false_positive"


def test_within_tolerance_gap_is_partial():
    d = _defect(line_start=41, line_end=41)
    f = _finding(_hex_id("a"), line_start=43, line_end=43)  # gap of 2
    result = match("c1", [f], [d])
    assert result.per_defect[0].detected is True
    assert result.per_defect[0].localization_tier == LocalizationTier.PARTIAL


def test_beyond_tolerance_gap_is_ineligible():
    d = _defect(line_start=41, line_end=41)
    f = _finding(_hex_id("a"), line_start=50, line_end=50)  # gap of 9
    result = match("c1", [f], [d])
    assert result.per_defect[0].detected is False
    assert result.per_finding[0].status == "false_positive"


def test_file_only_finding_eligible_same_file():
    d = _defect(file="src/parse.py", line_start=41, line_end=41)
    f = _finding(_hex_id("a"), line_start=None, line_end=None)
    result = match("c1", [f], [d])
    assert result.per_defect[0].detected is True
    assert result.per_defect[0].localization_tier == LocalizationTier.FILE_ONLY


def test_file_only_finding_never_gets_exact_or_partial_tier():
    # Even when the file contains only the defect's lines, a file-only
    # finding must receive the file_only tier, never exact/partial.
    d = _defect(line_start=1, line_end=5)
    f = _finding(_hex_id("a"), line_start=None, line_end=None)
    result = match("c1", [f], [d])
    assert result.per_defect[0].localization_tier == LocalizationTier.FILE_ONLY


def test_category_mismatch_detected_true_category_correct_false():
    d = _defect(category=Category.BOUNDARY)
    f = _finding(_hex_id("a"), category=Category.LOGIC)
    result = match("c1", [f], [d])
    assert result.per_defect[0].detected is True
    assert result.per_defect[0].category_correct is False


def test_clean_control_case_all_findings_false_positive():
    f1 = _finding(_hex_id("a"))
    f2 = _finding(_hex_id("b"), line_start=100, line_end=100)
    result = match("c1", [f1, f2], [])
    assert result.per_defect == ()
    assert all(pf.status == "false_positive" for pf in result.per_finding)


# --- selection: tier weight then finding_id tie-break -----------------------


def test_line_based_match_always_outranks_file_only_for_same_defect():
    d = _defect(line_start=41, line_end=41)
    file_only = _finding(_hex_id("aaa"), line_start=None, line_end=None)
    partial = _finding(_hex_id("zzz"), line_start=43, line_end=43)  # within tolerance
    result = match("c1", [file_only, partial], [d])
    assert result.per_defect[0].matched_finding_id == partial.finding_id
    assert result.per_defect[0].localization_tier == LocalizationTier.PARTIAL


def test_tie_break_by_ascending_finding_id_when_tiers_equal():
    d = _defect(line_start=41, line_end=41)
    low_id = _hex_id("0000")
    high_id = _hex_id("ffff")
    ids_sorted = sorted([low_id, high_id])
    f_low = _finding(ids_sorted[0], line_start=41, line_end=41)
    f_high = _finding(ids_sorted[1], line_start=41, line_end=41)
    result = match("c1", [f_high, f_low], [d])  # order shouldn't matter
    assert result.per_defect[0].matched_finding_id == ids_sorted[0]
    # the loser is redundant, not false_positive
    loser = [pf for pf in result.per_finding if pf.finding_id == ids_sorted[1]][0]
    assert loser.status == "redundant"


def test_display_id_never_used_for_tie_break():
    # Construct two findings whose display_id ordering is the OPPOSITE of
    # their finding_id ordering, and confirm the matcher still selects by
    # the full finding_id, not display_id.
    d = _defect(line_start=41, line_end=41)
    fid_a = _hex_id("alpha")
    fid_b = _hex_id("beta")
    ids_sorted = sorted([fid_a, fid_b])
    winner_id, loser_id = ids_sorted[0], ids_sorted[1]
    # Deliberately give the winner a display_id that sorts AFTER the
    # loser's display_id, to prove display_id isn't consulted.
    # Finding now enforces display_id == finding_id[:12] at construction,
    # so tamper post-construction (frozen dataclass) — the matcher must
    # still ignore display_id entirely.
    f_winner = _finding(winner_id, line_start=41, line_end=41)
    f_loser = _finding(loser_id, line_start=41, line_end=41)
    object.__setattr__(f_winner, "display_id", "zzzzzzzzzzzz")
    object.__setattr__(f_loser, "display_id", "000000000000")
    result = match("c1", [f_winner, f_loser], [d])
    assert result.per_defect[0].matched_finding_id == winner_id


# --- duplicates / redundant classification ----------------------------------


def test_three_identical_location_findings_one_matched_two_redundant():
    d = _defect(line_start=41, line_end=41)
    ids = sorted([_hex_id("p"), _hex_id("da"), _hex_id("db")])
    findings = [_finding(i, line_start=41, line_end=41) for i in ids]
    result = match("c1", findings, [d])
    statuses = {pf.finding_id: pf.status for pf in result.per_finding}
    matched = [fid for fid, s in statuses.items() if s == "matched"]
    redundant = [fid for fid, s in statuses.items() if s == "redundant"]
    assert len(matched) == 1
    assert len(redundant) == 2
    assert matched[0] == ids[0]  # lowest finding_id wins


def test_multi_hunk_eligible_findings_still_produce_exactly_one_match():
    # Two findings from "different hunks" (different exact lines) both
    # eligible for the SAME single defect via the tolerance window — the
    # case-level invariant must hold regardless of how many distinct
    # locations produced eligible findings.
    d = _defect(line_start=41, line_end=41)
    ids = sorted([_hex_id("hunkA"), _hex_id("hunkB")])
    f_from_hunk_a = _finding(ids[0], line_start=41, line_end=41)       # exact
    f_from_hunk_b = _finding(ids[1], line_start=43, line_end=43)       # partial, within tolerance
    result = match("c1", [f_from_hunk_a, f_from_hunk_b], [d])
    matched = [pf for pf in result.per_finding if pf.status == "matched"]
    redundant = [pf for pf in result.per_finding if pf.status == "redundant"]
    assert len(matched) == 1
    assert len(redundant) == 1
    # exact tier (hunk A) outranks partial tier (hunk B) regardless of id order
    assert matched[0].finding_id == f_from_hunk_a.finding_id


# --- order independence -----------------------------------------------------


def test_match_is_independent_of_input_order():
    d = _defect(line_start=41, line_end=41)
    ids = sorted([_hex_id(f"f{i}") for i in range(6)])
    findings = [_finding(i, line_start=41 if n % 2 == 0 else 100, line_end=41 if n % 2 == 0 else 100)
                for n, i in enumerate(ids)]
    baseline = match("c1", findings, [d])
    shuffled = list(findings)
    rng = random.Random(42)
    for _ in range(5):
        rng.shuffle(shuffled)
        result = match("c1", shuffled, [d])
        assert result.per_defect == baseline.per_defect
        assert result.per_finding == baseline.per_finding


# --- multi-defect guard ------------------------------------------------------


def test_multi_defect_raises_not_implemented_error():
    d1 = _defect(defect_id="d1")
    d2 = _defect(defect_id="d2", line_start=100, line_end=100)
    f = _finding(_hex_id("a"))
    with pytest.raises(NotImplementedError, match="general bipartite solver"):
        match("c1", [f], [d1, d2])


def test_gap_before_defect_within_and_beyond_tolerance():
    d = _defect(line_start=41, line_end=41)
    within = match("c1", [_finding(_hex_id("a"), line_start=39, line_end=39)], [d])
    assert within.per_defect[0].detected is True
    assert within.per_defect[0].localization_tier == LocalizationTier.PARTIAL
    beyond = match("c1", [_finding(_hex_id("a"), line_start=38, line_end=38)], [d])
    assert beyond.per_defect[0].detected is False
    assert beyond.per_finding[0].status == "false_positive"


def test_gap_exactly_three_after_defect_is_ineligible():
    d = _defect(line_start=41, line_end=41)
    result = match("c1", [_finding(_hex_id("a"), line_start=44, line_end=44)], [d])
    assert result.per_defect[0].detected is False


def test_iou_exactly_point_eight_is_exact_tier():
    # overlap 4 (41-44), union 5 (41-45) -> IoU 0.8
    d = _defect(line_start=41, line_end=44)
    f = _finding(_hex_id("a"), line_start=41, line_end=45)
    result = match("c1", [f], [d])
    assert result.per_defect[0].localization_tier == LocalizationTier.EXACT


def test_iou_just_below_point_eight_is_partial():
    # overlap 4, union 6 -> 0.667
    d = _defect(line_start=41, line_end=44)
    f = _finding(_hex_id("a"), line_start=41, line_end=46)
    result = match("c1", [f], [d])
    assert result.per_defect[0].localization_tier == LocalizationTier.PARTIAL


def test_overlapping_non_exact_range_is_partial():
    # overlap 3 (41-43), union 5 (41-45) -> 0.6, eligible overlap
    d = _defect(line_start=41, line_end=45)
    f = _finding(_hex_id("a"), line_start=41, line_end=43)
    result = match("c1", [f], [d])
    assert result.per_defect[0].detected is True
    assert result.per_defect[0].localization_tier == LocalizationTier.PARTIAL


def test_seeded_defect_with_zero_findings_is_missed():
    result = match("c1", [], [_defect()])
    assert result.per_defect[0].detected is False
    assert result.per_finding == ()


def test_redundant_loser_keeps_its_tier():
    d = _defect(line_start=41, line_end=41)
    f_exact = _finding(_hex_id("exact"), line_start=41, line_end=41)
    f_partial = _finding(_hex_id("partial"), line_start=43, line_end=43)
    result = match("c1", [f_partial, f_exact], [d])
    loser = [pf for pf in result.per_finding if pf.finding_id == f_partial.finding_id][0]
    assert loser.status == "redundant"
    assert loser.tier == LocalizationTier.PARTIAL


def test_duplicate_finding_id_rejected_at_entry():
    f = _finding(_hex_id("a"))
    with pytest.raises(ValueError, match="duplicate finding_id"):
        match("c1", [f, f], [_defect()])


def test_clean_control_outcomes_sorted_by_finding_id():
    fa = _finding(_hex_id("clean_a"))
    fb = _finding(_hex_id("clean_b"), line_start=100, line_end=100)
    expected_order = sorted([fa.finding_id, fb.finding_id])
    result = match("c1", [fb, fa], [])
    assert [pf.finding_id for pf in result.per_finding] == expected_order
    assert result == match("c1", [fa, fb], [])


def test_multi_defect_guard_is_not_a_bare_assertion():
    # Running with -O (which strips `assert`) must not silently disable the
    # guard — it must be a real exception, not an assert statement.
    d1 = _defect(defect_id="d1")
    d2 = _defect(defect_id="d2", line_start=100, line_end=100)
    try:
        match("c1", [], [d1, d2])
    except NotImplementedError as exc:
        assert "not implemented in v0" in str(exc)
    else:
        pytest.fail("expected NotImplementedError")
