"""Whitelist packaging / leak-prevention tests (synthetic fixtures only).

No real ground truth is used here: synthetic private-looking files are
created in tmp directories to prove they cannot enter the package.
"""

import hashlib
import json
from pathlib import Path

import pytest

from reviewbench.dataset.packaging import (
    PackageLeakError,
    export_package,
    generate_unified_diff,
    registry_bytes,
    validate_meta,
    validate_package_tree,
)

CASE_ID = "c_abc123def456"


def _staging(root: Path) -> Path:
    case = root / "cases" / CASE_ID
    (case / "base").mkdir(parents=True)
    (case / "head").mkdir(parents=True)
    (case / "base" / "mod.py").write_text("def f(x):\n    return x + 1\n")
    (case / "head" / "mod.py").write_text("def f(x):\n    return x + 2\n")
    (case / "diff.patch").write_bytes(
        generate_unified_diff("def f(x):\n    return x + 1\n", "def f(x):\n    return x + 2\n", "mod.py")
    )
    (case / "meta.json").write_text(json.dumps({"case_id": CASE_ID, "files": ["mod.py"]}))
    (case / "pr_description.txt").write_text("Change f.\n")
    (root / "registry.jsonl").write_bytes(registry_bytes([CASE_ID]))
    return root


def _tree_hashes(root: Path):
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[str(p.relative_to(root))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def test_export_copies_only_whitelisted_tree(tmp_path):
    staging = _staging(tmp_path / "staging")
    dest = tmp_path / "dataset"
    (dest / "harness").mkdir(parents=True)
    (dest / "harness" / "keep.py").write_text("# harness sentinel\n")
    export_package(staging, dest)
    assert (dest / "harness" / "keep.py").read_text() == "# harness sentinel\n"
    copied = sorted(
        p.relative_to(dest).as_posix() for p in (dest / "cases").rglob("*") if p.is_file()
    )
    assert copied == [
        f"cases/{CASE_ID}/base/mod.py",
        f"cases/{CASE_ID}/diff.patch",
        f"cases/{CASE_ID}/head/mod.py",
        f"cases/{CASE_ID}/meta.json",
        f"cases/{CASE_ID}/pr_description.txt",
    ]
    assert (dest / "registry.jsonl").read_bytes() == registry_bytes([CASE_ID])


@pytest.mark.parametrize(
    "rel",
    [
        "ground_truth.json",
        "oracle_expectations.json",
        "construction_logs/log.txt",
        f"cases/{CASE_ID}/ground_truth.json",
        f"cases/{CASE_ID}/mutation_operator.py",
        f"cases/{CASE_ID}/oracle_test.py",
        f"cases/{CASE_ID}/base/notes.md",
        f"cases/{CASE_ID}/head/secret.txt",
        "mutation_operators/op.py",
        "README.md",
    ],
)
def test_unexpected_files_fail_closed(tmp_path, rel):
    staging = _staging(tmp_path / "staging")
    bad = staging / rel
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_text("private\n")
    dest = tmp_path / "dataset"
    with pytest.raises(PackageLeakError):
        export_package(staging, dest)
    assert not dest.exists()


def test_export_is_deterministic(tmp_path):
    staging = _staging(tmp_path / "staging")
    d1, d2 = tmp_path / "d1", tmp_path / "d2"
    export_package(staging, d1)
    export_package(staging, d2)
    assert _tree_hashes(d1) == _tree_hashes(d2)
    # Re-export over an existing destination is also deterministic.
    export_package(staging, d1)
    assert _tree_hashes(d1) == _tree_hashes(d2)


def test_validate_package_tree_names_unexpected(tmp_path):
    staging = _staging(tmp_path / "staging")
    (staging / "cases" / CASE_ID / "answer_key.json").write_text("{}")
    with pytest.raises(PackageLeakError, match="answer_key"):
        validate_package_tree(staging)


def test_validate_meta_rejects_private_fields():
    with pytest.raises(ValueError):
        validate_meta({"case_id": CASE_ID, "files": ["mod.py"], "category": "logic"}, CASE_ID)
    with pytest.raises(ValueError):
        validate_meta({"case_id": "c_other", "files": ["mod.py"]}, CASE_ID)


def _symlink_or_patch(monkeypatch, target: Path, link: Path, *, is_dir: bool = False):
    """Create a real symlink; where the OS denies it (e.g. Windows
    without privilege), leave a placeholder entry at that path and
    simulate that one path being a symlink so the rejection branch is
    still exercised."""
    cls = type(link)  # concrete path class (e.g. WindowsPath)
    real_is_symlink = cls.is_symlink
    link_str = str(link)

    def fake_is_symlink(self, _real=real_is_symlink, _link=link_str):
        return True if str(self) == _link else _real(self)

    if is_dir:
        moved = link.with_name(link.name + "_real")
        link.rename(moved)
        try:
            link.symlink_to(target, target_is_directory=True)
        except OSError:
            moved.rename(link)
            monkeypatch.setattr(cls, "is_symlink", fake_is_symlink)
    else:
        link.unlink()
        try:
            link.symlink_to(target)
        except OSError:
            link.write_text(target.read_text())
            monkeypatch.setattr(cls, "is_symlink", fake_is_symlink)


def _dest_with_sentinel(tmp_path: Path) -> Path:
    dest = tmp_path / "dataset"
    (dest / "harness").mkdir(parents=True)
    (dest / "harness" / "keep.py").write_text("# harness sentinel\n")
    (dest / "cases" / "c_existing").mkdir(parents=True)
    (dest / "cases" / "c_existing" / "meta.json").write_text("{}\n")
    (dest / "registry.jsonl").write_text('{"case_id":"c_existing"}\n')
    return dest


def test_allowed_base_module_symlink_rejected_and_dest_unchanged(tmp_path, monkeypatch):
    staging = _staging(tmp_path / "staging")
    outside = tmp_path / "private_outside.py"
    outside.write_text("# PRIVATE CONTENT\n")
    link = staging / "cases" / CASE_ID / "base" / "mod.py"
    _symlink_or_patch(monkeypatch, outside, link)
    dest = _dest_with_sentinel(tmp_path)
    before = _tree_hashes(dest)
    with pytest.raises(PackageLeakError, match="symlink"):
        export_package(staging, dest)
    assert _tree_hashes(dest) == before
    assert "PRIVATE CONTENT" not in " ".join(
        p.read_text(errors="ignore") for p in dest.rglob("*") if p.is_file()
    )


def test_allowed_head_module_symlink_rejected_and_dest_unchanged(tmp_path, monkeypatch):
    staging = _staging(tmp_path / "staging")
    outside = tmp_path / "private_outside.py"
    outside.write_text("# PRIVATE CONTENT\n")
    link = staging / "cases" / CASE_ID / "head" / "mod.py"
    _symlink_or_patch(monkeypatch, outside, link)
    dest = _dest_with_sentinel(tmp_path)
    before = _tree_hashes(dest)
    with pytest.raises(PackageLeakError, match="symlink"):
        validate_package_tree(staging)
        export_package(staging, dest)
    assert _tree_hashes(dest) == before


def test_symlinked_directory_rejected_and_dest_unchanged(tmp_path, monkeypatch):
    staging = _staging(tmp_path / "staging")
    outside_dir = tmp_path / "outside_head"
    outside_dir.mkdir()
    (outside_dir / "mod.py").write_text("# PRIVATE CONTENT\n")
    head = staging / "cases" / CASE_ID / "head"
    _symlink_or_patch(monkeypatch, outside_dir, head, is_dir=True)
    dest = _dest_with_sentinel(tmp_path)
    before = _tree_hashes(dest)
    with pytest.raises(PackageLeakError, match="symlink"):
        export_package(staging, dest)
    assert _tree_hashes(dest) == before
    assert "PRIVATE CONTENT" not in " ".join(
        p.read_text(errors="ignore") for p in dest.rglob("*") if p.is_file()
    )


def test_diff_generation_deterministic_and_stable():
    a = "x = 1\n"
    b = "x = 2\n"
    d1 = generate_unified_diff(a, b, "mod.py")
    d2 = generate_unified_diff(a, b, "mod.py")
    assert d1 == d2
    assert d1.startswith(b"--- a/mod.py\n+++ b/mod.py\n")
