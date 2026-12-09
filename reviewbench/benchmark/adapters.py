"""Reviewer adapter contract and deterministic baselines.

An adapter sees exactly one ``CaseInput`` per invocation and returns
raw reviewer output (a JSON-array string for ``normalize()``) plus an
explicit execution status. Adapters are trusted in-process components:
they are not given private-directory paths or data, but the contract
cannot and does not prevent filesystem access. No sandbox/process
isolation is claimed for adapters.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Literal, Protocol

AdapterStatus = Literal["ok", "timeout", "crash", "unavailable"]


@dataclass(frozen=True)
class CaseInput:
    """The complete, controlled reviewer-visible input for one case."""

    case_id: str
    base_files: dict[str, str]
    head_files: dict[str, str]
    diff_patch: str
    pr_description: str


@dataclass(frozen=True)
class AdapterBudget:
    # Seconds an adapter that can genuinely enforce a limit should use.
    # In-process adapters cannot hard-terminate themselves; for them this
    # is a reporting budget only. None means no budget claimed (manual).
    timeout_seconds: float | None = 120.0


@dataclass(frozen=True)
class AdapterResult:
    status: AdapterStatus
    raw_output: str = ""
    detail: str = ""
    # Free-form string metadata for records (e.g. manual-capture provenance).
    metadata: dict[str, str] = field(default_factory=dict)


class ReviewerAdapter(Protocol):
    reviewer_id: str
    adapter_version: str

    def review(self, case: CaseInput, budget: AdapterBudget) -> AdapterResult: ...


class AlwaysFlagNothing:
    reviewer_id = "always_flag_nothing"
    adapter_version = "1.0"

    def review(self, case: CaseInput, budget: AdapterBudget) -> AdapterResult:
        return AdapterResult(status="ok", raw_output="[]")


_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
_FILE_RE = re.compile(r"^\+\+\+ b/(.+)$")


class AlwaysFlagEverything:
    """Emit three identical findings per diff hunk.

    The three copies are identical in every substantive field; the
    frozen normalizer assigns them distinct ``finding_instance``
    values ("0", "1", "2") exactly as for any duplicated reviewer
    output. No scoring is special-cased here or downstream.
    """

    reviewer_id = "always_flag_everything"
    adapter_version = "1.0"

    def review(self, case: CaseInput, budget: AdapterBudget) -> AdapterResult:
        findings: list[dict[str, object]] = []
        current_file: str | None = None
        for line in case.diff_patch.splitlines():
            file_match = _FILE_RE.match(line)
            if file_match:
                current_file = file_match.group(1)
                continue
            hunk_match = _HUNK_RE.match(line)
            if hunk_match and current_file is not None:
                start = int(hunk_match.group(1))
                count = int(hunk_match.group(2)) if hunk_match.group(2) else 1
                line_start = start if count > 0 else max(start + 1, 1)
                line_end = line_start + (count - 1) if count > 0 else line_start
                item = {
                    "file": current_file,
                    "line_start": line_start,
                    "line_end": line_end,
                    "category": "unspecified",
                    "claim_type": "static_observation",
                    "claim_text": "Potential issue in the changed lines.",
                }
                findings.extend(dict(item) for _ in range(3))
        import json

        return AdapterResult(status="ok", raw_output=json.dumps(findings))


class ManualCaptureAdapter:
    """Adapter over manually captured reviewer output.

    The operator runs the reviewer out-of-band (e.g. an interactive UI),
    captures its raw output, and supplies it here keyed by case_id.
    Capture is separately timed by the coordinator and carries explicit
    provenance metadata; manual runs are labelled by their own
    ``reviewer_id`` and are never pooled with automated reviewers.
    """

    def __init__(
        self,
        *,
        reviewer_id: str,
        adapter_version: str,
        raw_output_by_case: dict[str, str],
        operator_id: str,
        source_interface: str,
        model_version: str = "",
        capture_timestamp: str = "",
    ) -> None:
        self.reviewer_id = reviewer_id
        self.adapter_version = adapter_version
        self._raw_by_case = dict(raw_output_by_case)
        self._metadata = {
            "capture_kind": "manual",
            "operator_id": operator_id,
            "source_interface": source_interface,
            "model_version": model_version,
            "capture_timestamp": capture_timestamp or _now_iso(),
        }

    def review(self, case: CaseInput, budget: AdapterBudget) -> AdapterResult:
        if case.case_id not in self._raw_by_case:
            return AdapterResult(
                status="crash",
                detail=f"manual capture missing for case {case.case_id}",
                metadata=dict(self._metadata),
            )
        return AdapterResult(
            status="ok",
            raw_output=self._raw_by_case[case.case_id],
            metadata=dict(self._metadata),
        )


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def measure_call(fn, *args, **kwargs):
    """Run ``fn`` and return (result, duration_seconds)."""
    start = time.monotonic()
    result = fn(*args, **kwargs)
    return result, time.monotonic() - start
