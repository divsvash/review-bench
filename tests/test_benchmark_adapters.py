import json

from reviewbench.benchmark.adapters import (
    AdapterBudget,
    AlwaysFlagEverything,
    AlwaysFlagNothing,
    CaseInput,
    ManualCaptureAdapter,
)
from reviewbench.domain.types import Category, Defect
from reviewbench.match import match
from reviewbench.normalize import normalize

DIFF = """--- a/calc.py
+++ b/calc.py
@@ -1,3 +1,3 @@
 def add(a, b):
-    return a + b
+    return a - b
     return a
@@ -10,2 +10,2 @@
-x = 1
+y = 2
"""


def _case(diff=DIFF):
    return CaseInput(
        case_id="c_test",
        base_files={"calc.py": "def add(a, b):\n    return a + b\n"},
        head_files={"calc.py": "def add(a, b):\n    return a - b\n"},
        diff_patch=diff,
        pr_description="Refactor add.",
    )


def test_case_input_has_no_private_fields():
    assert set(CaseInput.__dataclass_fields__) == {
        "case_id", "base_files", "head_files", "diff_patch", "pr_description"
    }


def test_always_flag_nothing_returns_empty_list():
    adapter = AlwaysFlagNothing()
    result = adapter.review(_case(), AdapterBudget())
    assert result.status == "ok"
    assert result.raw_output == "[]"
    findings, malformed = normalize(result.raw_output, frozenset({"calc.py"}))
    assert findings == [] and malformed == []


def test_always_flag_everything_three_identical_per_hunk():
    adapter = AlwaysFlagEverything()
    result = adapter.review(_case(), AdapterBudget())
    assert result.status == "ok"
    raw = json.loads(result.raw_output)
    assert len(raw) == 6  # 2 hunks x 3 identical
    findings, malformed = normalize(result.raw_output, frozenset({"calc.py"}))
    assert malformed == []
    assert len(findings) == 6
    # Identical content in each hunk group: instances 0,1,2 in order.
    assert [f.finding_instance for f in findings[:3]] == ["0", "1", "2"]
    assert [f.finding_instance for f in findings[3:]] == ["0", "1", "2"]
    assert len({f.finding_id for f in findings}) == 6
    assert all(f.category == Category.UNSPECIFIED for f in findings)


def test_always_flag_everything_exactly_one_match_rest_redundant():
    adapter = AlwaysFlagEverything()
    result = adapter.review(_case(), AdapterBudget())
    findings, _ = normalize(result.raw_output, frozenset({"calc.py"}))
    defect = Defect("d1", Category.LOGIC, "calc.py", 2, 2)
    outcome = match("c_test", findings, [defect])
    statuses = [pf.status for pf in outcome.per_finding]
    assert statuses.count("matched") == 1
    # First hunk's 3 findings are eligible for the defect: 1 matched + 2 redundant.
    first_hunk = [pf for pf in outcome.per_finding if pf.tier is not None]
    assert len(first_hunk) == 3
    assert sum(1 for pf in first_hunk if pf.status == "redundant") == 2
    assert statuses.count("false_positive") == 3


def test_manual_adapter_missing_case_is_crash_not_empty():
    adapter = ManualCaptureAdapter(
        reviewer_id="manual_reviewer",
        adapter_version="1.0",
        raw_output_by_case={"other_case": "[]"},
        operator_id="op_1",
        source_interface="web-ui",
        model_version="model-x 1.0",
        capture_timestamp="2026-01-01T00:00:00+00:00",
    )
    result = adapter.review(_case(), AdapterBudget(timeout_seconds=None))
    assert result.status == "crash"
    assert result.raw_output == ""
    assert result.metadata["operator_id"] == "op_1"
    assert result.metadata["model_version"] == "model-x 1.0"


def test_manual_adapter_returns_captured_output():
    adapter = ManualCaptureAdapter(
        reviewer_id="manual_reviewer",
        adapter_version="1.0",
        raw_output_by_case={"c_test": "[]"},
        operator_id="op_1",
        source_interface="web-ui",
    )
    result = adapter.review(_case(), AdapterBudget(timeout_seconds=None))
    assert result.status == "ok" and result.raw_output == "[]"
    assert result.metadata["capture_kind"] == "manual"
