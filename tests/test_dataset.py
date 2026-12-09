"""Public structural validation of the shipped v0 dataset.

These tests deliberately encode no per-case answers (no categories,
pairings, defect locations, or expected oracle outcomes). Pairing is
checked only as an aggregate shape derived from public artifacts.
"""

import json
from pathlib import Path

import pytest

from reviewbench.dataset.harness.workspace import case_variant_files, list_case_ids
from reviewbench.dataset.packaging import generate_unified_diff, validate_meta

DATASET_ROOT = Path(__file__).resolve().parent.parent / "reviewbench" / "dataset"
CASES_ROOT = DATASET_ROOT / "cases"

FORBIDDEN_TOKENS = [
    "boundary",
    "logic",
    "resource_lifecycle",
    "exception_handling",
    "defect",
    "seeded",
    "oracle",
    "ground_truth",
    "ground truth",
    "mutation",
    "pairing",
    "paired",
]


def _case_ids():
    return list_case_ids(DATASET_ROOT)


def test_exactly_six_cases():
    ids = _case_ids()
    assert len(ids) == 6
    assert len(set(ids)) == 6


def test_registry_matches_case_directories():
    lines = (DATASET_ROOT / "registry.jsonl").read_text(encoding="utf-8").splitlines()
    registry_ids = [json.loads(line)["case_id"] for line in lines if line.strip()]
    assert registry_ids == _case_ids()
    assert registry_ids == sorted(registry_ids)


@pytest.mark.parametrize("case_id", _case_ids())
def test_each_case_structure_and_meta(case_id):
    case = CASES_ROOT / case_id
    meta = json.loads((case / "meta.json").read_text(encoding="utf-8"))
    validate_meta(meta, case_id)
    base_files = case_variant_files(case, "base")
    head_files = case_variant_files(case, "head")
    assert base_files == head_files == meta["files"]
    assert (case / "pr_description.txt").read_text(encoding="utf-8").strip()
    diff = (case / "diff.patch").read_bytes()
    assert diff  # every shipped case is a non-empty PR diff
    regenerated = generate_unified_diff(
        (case / "base" / meta["files"][0]).read_text(encoding="utf-8"),
        (case / "head" / meta["files"][0]).read_text(encoding="utf-8"),
        meta["files"][0],
    )
    assert diff == regenerated


def test_no_case_directory_contains_unexpected_files():
    case_files = {"diff.patch", "meta.json", "pr_description.txt"}
    for case in CASES_ROOT.iterdir():
        assert case.is_dir()
        for entry in case.iterdir():
            if entry.is_dir():
                assert entry.name in ("base", "head")
                assert all(p.suffix == ".py" for p in entry.iterdir())
            else:
                assert entry.name in case_files


def test_public_artifacts_contain_no_private_tokens():
    for case in CASES_ROOT.iterdir():
        for path in case.rglob("*"):
            if path.is_file():
                text = path.read_text(encoding="utf-8").lower()
                for token in FORBIDDEN_TOKENS:
                    assert token not in text, f"{token!r} leaked in {path}"


def test_pairing_shape_is_two_pairs_and_two_unpaired():
    # Derive pairing purely from public artifacts: identical base tree +
    # identical PR description. Assert only the aggregate shape.
    groups: dict[tuple[bytes, bytes], list[str]] = {}
    for case_id in _case_ids():
        case = CASES_ROOT / case_id
        meta_files = case_variant_files(case, "base")
        base_bytes = b"".join((case / "base" / f).read_bytes() for f in meta_files)
        key = (base_bytes, (case / "pr_description.txt").read_bytes())
        groups.setdefault(key, []).append(case_id)
    assert sorted(len(v) for v in groups.values()) == [1, 1, 2, 2]
    for members in groups.values():
        if len(members) == 2:
            a, b = members
            module = case_variant_files(CASES_ROOT / a, "head")[0]
            assert (CASES_ROOT / a / "head" / module).read_bytes() != (
                CASES_ROOT / b / "head" / module
            ).read_bytes()
