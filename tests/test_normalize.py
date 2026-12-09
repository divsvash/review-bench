import hashlib
import json

import pytest

from reviewbench.normalize import compute_finding_id, normalize
from reviewbench.domain.types import Category, ClaimType

KNOWN_FILES = frozenset({"src/parse.py", "src/other.py"})


def _finding_dict(**overrides):
    base = {
        "file": "src/parse.py",
        "line_start": 41,
        "line_end": 41,
        "category": "boundary",
        "claim_type": "static_observation",
        "claim_text": "loop will skip the last element when input is empty",
    }
    base.update(overrides)
    return base


# --- legitimate empty output vs parse failure -------------------------------


def test_legitimate_empty_list_is_not_a_parse_failure():
    findings, malformed = normalize("[]", KNOWN_FILES)
    assert findings == []
    assert malformed == []


def test_invalid_json_is_malformed_unparseable():
    findings, malformed = normalize("not json at all {{{", KNOWN_FILES)
    assert findings == []
    assert len(malformed) == 1
    assert malformed[0].reason == "unparseable"
    assert malformed[0].raw_fragment == "not json at all {{{"


def test_non_list_top_level_is_malformed_unparseable():
    findings, malformed = normalize(json.dumps({"findings": []}), KNOWN_FILES)
    assert findings == []
    assert len(malformed) == 1
    assert malformed[0].reason == "unparseable"


# --- per-field validation / malformed reasons -------------------------------


def test_unknown_file_is_malformed():
    raw = json.dumps([_finding_dict(file="src/not_in_case.py")])
    findings, malformed = normalize(raw, KNOWN_FILES)
    assert findings == []
    assert len(malformed) == 1
    assert malformed[0].reason == "unknown_file"


def test_invalid_line_range_start_greater_than_end():
    raw = json.dumps([_finding_dict(line_start=10, line_end=5)])
    findings, malformed = normalize(raw, KNOWN_FILES)
    assert findings == []
    assert malformed[0].reason == "invalid_range"


def test_invalid_line_range_one_sided():
    raw = json.dumps([_finding_dict(line_start=10, line_end=None)])
    findings, malformed = normalize(raw, KNOWN_FILES)
    assert findings == []
    assert malformed[0].reason == "invalid_range"


def test_file_only_finding_is_valid_with_both_lines_absent():
    item = _finding_dict()
    del item["line_start"]
    del item["line_end"]
    raw = json.dumps([item])
    findings, malformed = normalize(raw, KNOWN_FILES)
    assert malformed == []
    assert len(findings) == 1
    assert findings[0].line_start is None
    assert findings[0].line_end is None


def test_unknown_category_is_malformed():
    raw = json.dumps([_finding_dict(category="not_a_real_category")])
    findings, malformed = normalize(raw, KNOWN_FILES)
    assert findings == []
    assert malformed[0].reason == "unknown_category"


def test_unspecified_category_is_valid_per_frozen_spec():
    # 'unspecified' was explicitly added to the frozen taxonomy for the
    # degenerate baseline and for reviewers that decline to classify. It
    # must be accepted, not treated as malformed.
    raw = json.dumps([_finding_dict(category="unspecified")])
    findings, malformed = normalize(raw, KNOWN_FILES)
    assert malformed == []
    assert len(findings) == 1
    assert findings[0].category == Category.UNSPECIFIED


def test_unknown_claim_type_is_malformed():
    raw = json.dumps([_finding_dict(claim_type="not_a_real_claim_type")])
    findings, malformed = normalize(raw, KNOWN_FILES)
    assert findings == []
    assert malformed[0].reason == "unknown_claim_type"


def test_missing_claim_text_is_malformed_unparseable():
    item = _finding_dict()
    del item["claim_text"]
    raw = json.dumps([item])
    findings, malformed = normalize(raw, KNOWN_FILES)
    assert findings == []
    assert malformed[0].reason == "unparseable"


def test_non_object_item_is_malformed_unparseable():
    raw = json.dumps(["just a string, not an object"])
    findings, malformed = normalize(raw, KNOWN_FILES)
    assert findings == []
    assert malformed[0].reason == "unparseable"


# --- confidence normalization ------------------------------------------------


def test_confidence_numeric_normalized_to_fixed_decimal_string():
    raw = json.dumps([_finding_dict(confidence=0.85)])
    findings, malformed = normalize(raw, KNOWN_FILES)
    assert malformed == []
    assert findings[0].confidence == "0.8500"
    assert isinstance(findings[0].confidence, str)


def test_confidence_string_normalized_consistently():
    raw = json.dumps([_finding_dict(confidence="0.85")])
    findings, _ = normalize(raw, KNOWN_FILES)
    assert findings[0].confidence == "0.8500"


def test_confidence_absent_is_none():
    raw = json.dumps([_finding_dict()])
    findings, _ = normalize(raw, KNOWN_FILES)
    assert findings[0].confidence is None


def test_confidence_invalid_type_is_malformed():
    raw = json.dumps([_finding_dict(confidence=[1, 2])])
    findings, malformed = normalize(raw, KNOWN_FILES)
    assert findings == []
    assert malformed[0].reason == "unparseable"


# --- finding_id: full digest, stability, instance discriminator ------------


def test_finding_id_is_full_64_char_hex_digest():
    raw = json.dumps([_finding_dict()])
    findings, _ = normalize(raw, KNOWN_FILES)
    fid = findings[0].finding_id
    assert len(fid) == 64
    assert all(c in "0123456789abcdef" for c in fid)


def test_display_id_is_12_char_prefix_of_finding_id():
    raw = json.dumps([_finding_dict()])
    findings, _ = normalize(raw, KNOWN_FILES)
    f = findings[0]
    assert f.display_id == f.finding_id[:12]
    assert len(f.display_id) == 12


def test_finding_id_stable_across_repeated_normalization():
    raw = json.dumps([_finding_dict()])
    findings1, _ = normalize(raw, KNOWN_FILES)
    findings2, _ = normalize(raw, KNOWN_FILES)
    assert findings1[0].finding_id == findings2[0].finding_id


def test_identical_content_distinct_instances_get_distinct_finding_ids():
    # Two findings, identical in every substantive field, appearing twice
    # in the raw output. They must receive distinct finding_instance values
    # ("0", "1") and therefore distinct finding_ids.
    item = _finding_dict()
    raw = json.dumps([item, dict(item)])
    findings, malformed = normalize(raw, KNOWN_FILES)
    assert malformed == []
    assert len(findings) == 2
    assert findings[0].finding_instance == "0"
    assert findings[1].finding_instance == "1"
    assert findings[0].finding_id != findings[1].finding_id


def test_distinct_content_does_not_share_instance_counter():
    item_a = _finding_dict(line_start=10, line_end=10)
    item_b = _finding_dict(line_start=20, line_end=20)
    raw = json.dumps([item_a, item_b])
    findings, _ = normalize(raw, KNOWN_FILES)
    # Each is the first (and only) of its own content group.
    assert findings[0].finding_instance == "0"
    assert findings[1].finding_instance == "0"
    assert findings[0].finding_id != findings[1].finding_id


def test_compute_finding_id_matches_normalize_output():
    raw = json.dumps([_finding_dict()])
    findings, _ = normalize(raw, KNOWN_FILES)
    f = findings[0]
    recomputed = compute_finding_id(
        f.file,
        f.line_start,
        f.line_end,
        f.category,
        f.claim_type,
        f.claim_text,
        f.cited_evidence,
        f.confidence,
        f.finding_instance,
    )
    assert recomputed == f.finding_id


# --- first-failure validation order -----------------------------------------


def _raw_with_confidence_literal(literal: str) -> str:
    return (
        '[{"file":"src/parse.py","line_start":41,"line_end":41,'
        '"category":"boundary","claim_type":"static_observation",'
        f'"claim_text":"x","confidence":{literal}}}]'
    )


def test_huge_integer_confidence_rejects_only_that_item():
    raw = _raw_with_confidence_literal("9" * 400)
    sibling = _raw_with_confidence_literal("0.5")[1:-1]
    raw = raw[:-1] + "," + sibling + "]"
    findings, malformed = normalize(raw, KNOWN_FILES)
    assert len(findings) == 1 and findings[0].confidence == "0.5000"
    assert len(malformed) == 1 and malformed[0].reason == "unparseable"


@pytest.mark.parametrize("literal", ['"nan"', '"inf"', '"-inf"', "NaN", "Infinity", "1e400"])
def test_nonfinite_confidence_is_malformed(literal):
    findings, malformed = normalize(_raw_with_confidence_literal(literal), KNOWN_FILES)
    assert findings == []
    assert malformed[0].reason == "unparseable"


def test_negative_zero_confidence_collapses_to_zero():
    raw = json.dumps([_finding_dict(confidence=-0.0)])
    findings, _ = normalize(raw, KNOWN_FILES)
    assert findings[0].confidence == "0.0000"


def test_lone_surrogate_claim_text_rejects_only_that_item():
    bad = (
        '{"file":"src/parse.py","line_start":41,"line_end":41,'
        '"category":"boundary","claim_type":"static_observation",'
        '"claim_text":"\\ud800"}'
    )
    good = json.dumps(_finding_dict(claim_text="ok item"))
    findings, malformed = normalize(f"[{bad},{good}]", KNOWN_FILES)
    assert len(findings) == 1 and findings[0].claim_text == "ok item"
    assert len(malformed) == 1 and malformed[0].reason == "unparseable"


def test_finding_id_golden_vector():
    # Expected digest from literally-specified canonical bytes, hashed
    # directly — not via compute_finding_id/canonical_json/normalize internals.
    canonical_bytes = (
        b'{"category":"boundary","cited_evidence":null,'
        b'"claim_text":"loop will skip the last element when input is empty",'
        b'"claim_type":"static_observation","confidence":null,'
        b'"file":"src/parse.py","finding_instance":"0",'
        b'"line_end":41,"line_start":41}'
    )
    expected = hashlib.sha256(canonical_bytes).hexdigest()
    raw = json.dumps([_finding_dict()])
    findings, _ = normalize(raw, KNOWN_FILES)
    assert findings[0].finding_id == expected


def test_unknown_file_reported_even_if_other_fields_also_invalid():
    # file check happens before category check; an item with both an
    # unknown file and an unknown category should be reported for the
    # earlier failure (unknown_file), not a later one.
    raw = json.dumps(
        [_finding_dict(file="src/not_in_case.py", category="bogus_category")]
    )
    findings, malformed = normalize(raw, KNOWN_FILES)
    assert malformed[0].reason == "unknown_file"
