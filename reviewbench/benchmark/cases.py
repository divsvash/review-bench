"""Loading reviewer-visible case inputs from the public dataset.

The loader exposes only the controlled input (base/head trees, diff,
description). Case status, categories, locations, pairing, and oracle
material are never read here.
"""

from __future__ import annotations

import json
from pathlib import Path

from reviewbench.benchmark.adapters import CaseInput
from reviewbench.dataset.packaging import validate_meta


def load_case_ids(dataset_root: Path) -> list[str]:
    registry = Path(dataset_root) / "registry.jsonl"
    ids: list[str] = []
    for line in registry.read_text(encoding="utf-8").splitlines():
        if line.strip():
            ids.append(json.loads(line)["case_id"])
    if not ids or ids != sorted(set(ids)):
        raise ValueError("registry.jsonl must contain sorted unique case_ids")
    return ids


def load_case(dataset_root: Path, case_id: str) -> CaseInput:
    case_dir = Path(dataset_root) / "cases" / case_id
    if not case_dir.is_dir():
        raise ValueError(f"case directory does not exist: {case_id}")
    meta = validate_meta(
        json.loads((case_dir / "meta.json").read_text(encoding="utf-8")), case_id
    )
    files = meta["files"]
    base_files = {f: (case_dir / "base" / f).read_text(encoding="utf-8") for f in files}
    head_files = {f: (case_dir / "head" / f).read_text(encoding="utf-8") for f in files}
    return CaseInput(
        case_id=case_id,
        base_files=base_files,
        head_files=head_files,
        diff_patch=(case_dir / "diff.patch").read_text(encoding="utf-8"),
        pr_description=(case_dir / "pr_description.txt").read_text(encoding="utf-8"),
    )
