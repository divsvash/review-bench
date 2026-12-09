"""Oracle execution harness tests with synthetic cases (no real answers)."""

import os
import textwrap
from pathlib import Path

import pytest

from reviewbench.dataset.harness.execution_oracle import (
    BACKEND_NAME,
    OracleMismatchError,
    run_oracle,
    verify_expectation,
)
from reviewbench.dataset.harness.workspace import materialize


def _case(tmp_path: Path, head_body: str) -> Path:
    case = tmp_path / "case"
    (case / "base").mkdir(parents=True)
    (case / "head").mkdir(parents=True)
    (case / "base" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (case / "head" / "calc.py").write_text(head_body)
    return case


def _oracle(tmp_path: Path, body: str) -> Path:
    tests = tmp_path / "oracle_tests"
    tests.mkdir(exist_ok=True)
    path = tests / "synthetic_oracle_test.py"
    path.write_text(textwrap.dedent(body))
    return path


def test_backend_is_explicit_local_subprocess():
    assert BACKEND_NAME == "local-subprocess"


def test_passing_oracle_against_good_head(tmp_path):
    case = _case(tmp_path, "def add(a, b):\n    return a + b\n")
    oracle = _oracle(tmp_path, """
        from calc import add
        def test_add():
            assert add(2, 3) == 5
    """)
    ws = materialize(case, "head", tmp_path / "ws")
    result = run_oracle(oracle_test=oracle, workspace=ws)
    assert result.backend == "local-subprocess"
    assert result.passed and result.exit_code == 0 and not result.timed_out
    verify_expectation(result, expected_pass=True, context="synthetic good")


def test_failing_oracle_against_defective_head_and_mismatch_raises(tmp_path):
    case = _case(tmp_path, "def add(a, b):\n    return a - b\n")
    oracle = _oracle(tmp_path, """
        from calc import add
        def test_add():
            assert add(2, 3) == 5
    """)
    ws = materialize(case, "head", tmp_path / "ws")
    result = run_oracle(oracle_test=oracle, workspace=ws)
    assert not result.passed and result.exit_code != 0
    verify_expectation(result, expected_pass=False, context="synthetic defective")
    with pytest.raises(OracleMismatchError, match="synthetic defective"):
        verify_expectation(result, expected_pass=True, context="synthetic defective")


def test_oracle_runs_on_base_variant_too(tmp_path):
    case = _case(tmp_path, "def add(a, b):\n    return a - b\n")
    oracle = _oracle(tmp_path, """
        from calc import add
        def test_add():
            assert add(2, 3) == 5
    """)
    ws = materialize(case, "base", tmp_path / "ws")
    result = run_oracle(oracle_test=oracle, workspace=ws)
    verify_expectation(result, expected_pass=True, context="synthetic base")


def test_timeout_is_reported_and_fails_verification(tmp_path):
    case = _case(tmp_path, "def add(a, b):\n    return a + b\n")
    oracle = _oracle(tmp_path, """
        import time
        def test_slow():
            time.sleep(5)
    """)
    ws = materialize(case, "head", tmp_path / "ws")
    result = run_oracle(oracle_test=oracle, workspace=ws, timeout_seconds=0.3)
    assert result.timed_out and result.exit_code is None
    with pytest.raises(OracleMismatchError):
        verify_expectation(result, expected_pass=False, context="timeout")


def test_environment_allowlist_scrubs_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("RB_SECRET_TOKEN", "should-not-leak")
    case = _case(tmp_path, "def add(a, b):\n    return a + b\n")
    oracle = _oracle(tmp_path, """
        import os
        def test_env():
            assert "RB_SECRET_TOKEN" not in os.environ
            assert os.environ.get("PYTHONDONTWRITEBYTECODE") == "1"
            assert os.environ.get("PYTHONPATH")
    """)
    ws = materialize(case, "head", tmp_path / "ws")
    result = run_oracle(oracle_test=oracle, workspace=ws)
    verify_expectation(result, expected_pass=True, context="env scrub")


def test_materialize_fresh_copy_and_variant_validation(tmp_path):
    case = _case(tmp_path, "def add(a, b):\n    return a + b\n")
    ws = materialize(case, "head", tmp_path / "ws")
    (case / "head" / "calc.py").write_text("def add(a, b):\n    return 999\n")
    assert "return a + b" in (ws / "calc.py").read_text()  # copy unaffected
    with pytest.raises(FileExistsError):
        materialize(case, "head", tmp_path / "ws")
    with pytest.raises(ValueError):
        materialize(case, "sideways", tmp_path / "ws2")


def test_missing_oracle_or_workspace_rejected(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    with pytest.raises(ValueError):
        run_oracle(oracle_test=tmp_path / "nope.py", workspace=ws)
