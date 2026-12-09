"""Normalization: raw reviewer output -> (valid_findings, malformed_records).

Input contract (v0, minimal — no reviewer adapters exist yet; this module is
adapter-agnostic and simply defines the structured-output contract any
adapter must eventually produce): ``raw_output`` is a JSON string. Its
top-level value must be a JSON array; each element is expected to be an
object with (at minimum) ``file``, ``category``, ``claim_type``,
``claim_text``, and optionally ``line_start``, ``line_end``,
``cited_evidence``, ``confidence``.

Validation order per item: structural shape -> file membership -> line-range
sanity -> category enum -> claim_type enum -> claim_text presence ->
cited_evidence type -> confidence type/normalization. The first failure
decides the MalformedRecord's reason; later checks are not run once an item
is already rejected.

finding_instance assignment: structurally valid items are grouped by their
full substantive-content tuple (file, line_start, line_end, category,
claim_type, claim_text, cited_evidence, confidence) in the order they appear
in the parsed output. Within each group, instances receive ordinal
discriminators "0", "1", "2", ... in that same order. This is deterministic
given a fixed ``raw_output`` string, and is fixed *before* any downstream
shuffling, so finding_id values are stable and order-independent for the
matcher regardless of how the already-normalized list is later reordered.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Optional

from reviewbench.canon import CanonicalizationError, canonical_json
from reviewbench.domain.types import Category, ClaimType, Finding, MalformedRecord


class _RejectItem(Exception):
    """Internal control-flow exception: validation of one item failed."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


def _require_dict(item: Any) -> dict:
    if not isinstance(item, dict):
        raise _RejectItem("unparseable", f"expected an object, got {type(item).__name__}")
    return item


def _require_utf8_encodable(value: str, field: str) -> str:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise _RejectItem(
            "unparseable", f"'{field}' contains a string that is not UTF-8 encodable"
        ) from None
    return value


def _validate_file(item: dict, known_files: frozenset[str]) -> str:
    file = item.get("file")
    if not isinstance(file, str) or not file:
        raise _RejectItem("unparseable", "missing or non-string 'file' field")
    _require_utf8_encodable(file, "file")
    if file not in known_files:
        raise _RejectItem("unknown_file", f"file not present in case: {file!r}")
    return file


def _validate_line_range(item: dict) -> tuple[Optional[int], Optional[int]]:
    has_start = "line_start" in item and item["line_start"] is not None
    has_end = "line_end" in item and item["line_end"] is not None
    if not has_start and not has_end:
        return None, None  # file-only finding
    if has_start != has_end:
        raise _RejectItem(
            "invalid_range",
            "line_start and line_end must both be present or both absent "
            "(file-only findings omit both)",
        )
    start, end = item["line_start"], item["line_end"]
    if not isinstance(start, int) or isinstance(start, bool):
        raise _RejectItem("invalid_range", f"line_start must be an int, got {start!r}")
    if not isinstance(end, int) or isinstance(end, bool):
        raise _RejectItem("invalid_range", f"line_end must be an int, got {end!r}")
    if start <= 0 or end < start:
        raise _RejectItem(
            "invalid_range", f"invalid line range: line_start={start}, line_end={end}"
        )
    return start, end


def _validate_category(item: dict) -> Category:
    raw = item.get("category")
    if not isinstance(raw, str):
        raise _RejectItem("unknown_category", f"category must be a string, got {raw!r}")
    try:
        return Category(raw)
    except ValueError:
        raise _RejectItem("unknown_category", f"unknown category: {raw!r}") from None


def _validate_claim_type(item: dict) -> ClaimType:
    raw = item.get("claim_type")
    if not isinstance(raw, str):
        raise _RejectItem("unknown_claim_type", f"claim_type must be a string, got {raw!r}")
    try:
        return ClaimType(raw)
    except ValueError:
        raise _RejectItem("unknown_claim_type", f"unknown claim_type: {raw!r}") from None


def _validate_claim_text(item: dict) -> str:
    text = item.get("claim_text")
    if not isinstance(text, str) or not text.strip():
        raise _RejectItem("unparseable", "missing or empty 'claim_text'")
    return _require_utf8_encodable(text, "claim_text")


def _validate_cited_evidence(item: dict) -> Optional[str]:
    if "cited_evidence" not in item or item["cited_evidence"] is None:
        return None
    value = item["cited_evidence"]
    if not isinstance(value, str):
        raise _RejectItem(
            "unparseable", f"cited_evidence must be a string or null, got {value!r}"
        )
    return _require_utf8_encodable(value, "cited_evidence")


def _validate_confidence(item: dict) -> Optional[str]:
    """Normalize confidence to a fixed-precision decimal string, or None.

    Per the frozen canonicalization rule, no fractional value may be a
    native JSON float by the time it participates in finding_id hashing.
    A numeric confidence is converted here, once, to a 4-decimal-place
    string; this is the single representation stored on Finding and used
    for hashing — there is no separate numeric-for-display form to keep in
    sync with it.
    """
    if "confidence" not in item or item["confidence"] is None:
        return None
    value = item["confidence"]
    if isinstance(value, bool):
        raise _RejectItem("unparseable", f"confidence must be numeric or a decimal string, got bool {value!r}")
    parsed: float
    if isinstance(value, (int, float)):
        try:
            parsed = float(value)
        except OverflowError:
            raise _RejectItem(
                "unparseable", f"confidence is out of representable range: {value!r}"
            ) from None
    elif isinstance(value, str):
        _require_utf8_encodable(value, "confidence")
        try:
            parsed = float(value)
        except (ValueError, OverflowError):
            raise _RejectItem(
                "unparseable", f"confidence string is not a valid decimal: {value!r}"
            ) from None
    else:
        raise _RejectItem("unparseable", f"confidence must be numeric or a decimal string, got {value!r}")
    if not math.isfinite(parsed):
        raise _RejectItem("unparseable", f"confidence must be finite, got {value!r}")
    if parsed == 0:
        parsed = 0.0  # collapse -0.0 to 0.0000
    return f"{parsed:.4f}"


def _content_key(
    file: str,
    line_start: Optional[int],
    line_end: Optional[int],
    category: Category,
    claim_type: ClaimType,
    claim_text: str,
    cited_evidence: Optional[str],
    confidence: Optional[str],
) -> tuple:
    return (file, line_start, line_end, category.value, claim_type.value, claim_text, cited_evidence, confidence)


def compute_finding_id(
    file: str,
    line_start: Optional[int],
    line_end: Optional[int],
    category: Category,
    claim_type: ClaimType,
    claim_text: str,
    cited_evidence: Optional[str],
    confidence: Optional[str],
    finding_instance: str,
) -> str:
    """The frozen finding_id formula: full 64-char hex SHA-256 digest over
    the substantive fields plus finding_instance. This is the only
    identifier used for matching and deterministic ordering; display_id
    (finding_id[:12]) is derived from it for presentation only and must
    never be used in its place.
    """
    payload = {
        "file": file,
        "line_start": line_start,
        "line_end": line_end,
        "category": category.value,
        "claim_type": claim_type.value,
        "claim_text": claim_text,
        "cited_evidence": cited_evidence,
        "confidence": confidence,
        "finding_instance": finding_instance,
    }
    try:
        digest_input = canonical_json(payload)
    except CanonicalizationError as exc:  # pragma: no cover - defensive
        raise RuntimeError(
            f"internal error: finding_id payload contained a non-canonical "
            f"value: {exc}"
        ) from exc
    return hashlib.sha256(digest_input).hexdigest()


def normalize(
    raw_output: str, known_files: frozenset[str]
) -> tuple[list[Finding], list[MalformedRecord]]:
    """Parse raw reviewer output into (valid_findings, malformed_records).

    A totally unparseable top-level payload (invalid JSON, or valid JSON
    that isn't a list) produces zero findings and a single MalformedRecord
    carrying the whole raw_output as its raw_fragment. A valid empty list
    ``[]`` is distinct from this: it produces ``([], [])`` — legitimate
    "reviewer found nothing", not a parse failure. Callers that also need to
    distinguish these two cases at the run-record level (parse_error field)
    do so by checking whether this function's malformed_records list
    contains an "unparseable" entry whose raw_fragment is the entire
    raw_output — or, more simply, by catching json.JSONDecodeError
    themselves before calling this function if they want a separate
    explicit parse_error field (see run_record module).
    """
    try:
        parsed = json.loads(raw_output)
    except json.JSONDecodeError as exc:
        return [], [
            MalformedRecord(
                raw_fragment=raw_output,
                reason="unparseable",
                detail=f"invalid JSON: {exc}",
            )
        ]

    if not isinstance(parsed, list):
        return [], [
            MalformedRecord(
                raw_fragment=raw_output,
                reason="unparseable",
                detail=f"top-level JSON must be a list, got {type(parsed).__name__}",
            )
        ]

    # First pass: validate each item independently, collecting structurally
    # valid candidates (with their content key) in encounter order, and
    # malformed records for the rest.
    candidates: list[dict] = []
    malformed: list[MalformedRecord] = []

    for item in parsed:
        raw_fragment = json.dumps(item, sort_keys=True, default=str)
        try:
            obj = _require_dict(item)
            file = _validate_file(obj, known_files)
            line_start, line_end = _validate_line_range(obj)
            category = _validate_category(obj)
            claim_type = _validate_claim_type(obj)
            claim_text = _validate_claim_text(obj)
            cited_evidence = _validate_cited_evidence(obj)
            confidence = _validate_confidence(obj)
        except _RejectItem as rej:
            malformed.append(
                MalformedRecord(raw_fragment=raw_fragment, reason=rej.reason, detail=rej.detail)
            )
            continue

        candidates.append(
            {
                "file": file,
                "line_start": line_start,
                "line_end": line_end,
                "category": category,
                "claim_type": claim_type,
                "claim_text": claim_text,
                "cited_evidence": cited_evidence,
                "confidence": confidence,
            }
        )

    # Second pass: assign deterministic ordinal finding_instance values per
    # content-key group, in encounter order.
    group_counts: dict[tuple, int] = {}
    findings: list[Finding] = []
    for cand in candidates:
        key = _content_key(
            cand["file"],
            cand["line_start"],
            cand["line_end"],
            cand["category"],
            cand["claim_type"],
            cand["claim_text"],
            cand["cited_evidence"],
            cand["confidence"],
        )
        instance = str(group_counts.get(key, 0))
        group_counts[key] = group_counts.get(key, 0) + 1

        finding_id = compute_finding_id(
            cand["file"],
            cand["line_start"],
            cand["line_end"],
            cand["category"],
            cand["claim_type"],
            cand["claim_text"],
            cand["cited_evidence"],
            cand["confidence"],
            instance,
        )
        findings.append(
            Finding(
                finding_id=finding_id,
                display_id=finding_id[:12],
                finding_instance=instance,
                file=cand["file"],
                line_start=cand["line_start"],
                line_end=cand["line_end"],
                category=cand["category"],
                claim_type=cand["claim_type"],
                claim_text=cand["claim_text"],
                cited_evidence=cand["cited_evidence"],
                confidence=cand["confidence"],
            )
        )

    return findings, malformed
