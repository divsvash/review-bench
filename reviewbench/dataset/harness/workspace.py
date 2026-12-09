"""Case workspace materialization.

A case directory contains ``base/`` and ``head/`` trees. Materializing
copies one selected variant into a fresh destination directory so each
execution (construction verification or benchmark-time oracle run)
starts from an untouched copy. This module knows nothing about which
cases are defective or clean.
"""

from __future__ import annotations

import shutil
from pathlib import Path

ALLOWED_VARIANTS = ("base", "head")


def list_case_ids(dataset_root: Path) -> list[str]:
    cases_dir = Path(dataset_root) / "cases"
    if not cases_dir.is_dir():
        return []
    return sorted(p.name for p in cases_dir.iterdir() if p.is_dir())


def case_variant_files(case_dir: Path, variant: str) -> list[str]:
    if variant not in ALLOWED_VARIANTS:
        raise ValueError(f"variant must be one of {ALLOWED_VARIANTS}, got {variant!r}")
    variant_dir = Path(case_dir) / variant
    if not variant_dir.is_dir():
        raise ValueError(f"case variant directory does not exist: {variant_dir}")
    return sorted(
        str(p.relative_to(variant_dir)) for p in variant_dir.rglob("*") if p.is_file()
    )


def materialize(case_dir: Path, variant: str, dest: Path) -> Path:
    """Copy ``case_dir/<variant>`` to a fresh ``dest`` (must not exist)."""
    if variant not in ALLOWED_VARIANTS:
        raise ValueError(f"variant must be one of {ALLOWED_VARIANTS}, got {variant!r}")
    src = Path(case_dir) / variant
    if not src.is_dir():
        raise ValueError(f"case variant directory does not exist: {src}")
    dest = Path(dest)
    if dest.exists():
        raise FileExistsError(f"workspace destination already exists: {dest}")
    shutil.copytree(src, dest)
    return dest
