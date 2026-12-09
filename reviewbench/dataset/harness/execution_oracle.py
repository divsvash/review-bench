"""Explicit restricted local subprocess oracle execution.

Backend (fixed, the only one): ``local-subprocess``. The oracle test is
run with the current Python interpreter via ``python -m pytest`` in a
fresh workspace copy, with a timeout and an explicit environment
allowlist. There is no Docker backend and no automatic fallback or
backend auto-detection.

This is **not a security sandbox**: the oracle test and the case code
run as the current OS user with that user’s filesystem access. The
environment allowlist limits inherited variables; it does not isolate
the process. Only run oracle tests and case code you trust as code.

Oracle truth is independent of reviewer findings: expected outcomes
are supplied by the caller (from local-only ground truth at benchmark
time) and compared here; a mismatch raises ``OracleMismatchError``
loudly instead of being recorded as a pass.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

BACKEND_NAME = "local-subprocess"

# Only these inherited environment variables are passed to the child.
# PYTHONPATH/DONTWRITEBYTECODE are set explicitly per run (below).
ENV_ALLOWLIST = ("PATH", "PATHEXT", "SystemRoot", "SYSTEMROOT", "WINDIR", "TEMP", "TMP")

DEFAULT_TIMEOUT_SECONDS = 10.0


class OracleMismatchError(RuntimeError):
    """Observed oracle outcome disagrees with the expected outcome."""


@dataclass(frozen=True)
class OracleResult:
    backend: str
    command: tuple[str, ...]
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool
    duration_seconds: float

    @property
    def passed(self) -> bool:
        return not self.timed_out and self.exit_code == 0

    def provenance(self) -> dict[str, object]:
        return {
            "backend": self.backend,
            "command": list(self.command),
            "exit_code": self.exit_code,
            "timed_out": self.timed_out,
            "duration_seconds": self.duration_seconds,
            "python_executable": sys.executable,
            "python_version": sys.version.split()[0],
        }


def build_env(workspace: Path) -> dict[str, str]:
    env = {k: os.environ[k] for k in ENV_ALLOWLIST if k in os.environ}
    env["PYTHONPATH"] = str(workspace)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def run_oracle(
    *, oracle_test: Path, workspace: Path, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
) -> OracleResult:
    oracle_test = Path(oracle_test)
    workspace = Path(workspace)
    if not oracle_test.is_file():
        raise ValueError(f"oracle test does not exist: {oracle_test}")
    if not workspace.is_dir():
        raise ValueError(f"workspace does not exist: {workspace}")
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")
    command = (
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        str(oracle_test),
    )
    start = time.monotonic()
    try:
        proc = subprocess.run(
            list(command),
            cwd=str(workspace),
            env=build_env(workspace),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
        duration = time.monotonic() - start
        return OracleResult(
            backend=BACKEND_NAME,
            command=command,
            exit_code=proc.returncode,
            stdout=proc.stdout or "",
            stderr=proc.stderr or "",
            timed_out=False,
            duration_seconds=duration,
        )
    except subprocess.TimeoutExpired as exc:
        duration = time.monotonic() - start
        stdout = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return OracleResult(
            backend=BACKEND_NAME,
            command=command,
            exit_code=None,
            stdout=stdout,
            stderr=stderr,
            timed_out=True,
            duration_seconds=duration,
        )


def verify_expectation(
    result: OracleResult, *, expected_pass: bool, context: str = ""
) -> OracleResult:
    """Fail loudly (raise) when the observed outcome disagrees."""
    if result.timed_out or result.passed != expected_pass:
        where = f" [{context}]" if context else ""
        raise OracleMismatchError(
            f"oracle outcome mismatch{where}: expected_pass={expected_pass}, "
            f"observed passed={result.passed} timed_out={result.timed_out} "
            f"exit_code={result.exit_code}\n--- stdout ---\n{result.stdout[-2000:]}"
            f"\n--- stderr ---\n{result.stderr[-2000:]}"
        )
    return result
