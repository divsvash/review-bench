"""Whitelist packaging for the reviewer-facing dataset package.

A *package tree* (the staging area built by local-only construction)
may contain only:

- ``registry.jsonl``
- ``cases/<case_id>/diff.patch|meta.json|pr_description.txt``
- ``cases/<case_id>/base/<name>.py``
- ``cases/<case_id>/head/<name>.py``

Anything else — ground truth, mutation code, oracle tests/expectations,
logs, stray files — makes validation fail closed with
``PackageLeakError`` naming the offending paths. Export copies only the
whitelisted ``cases/`` subtree and ``registry.jsonl`` into the
destination dataset root (which may also hold harness code; that code
is preserved untouched).

This module contains no case answers and must never learn any: it
operates purely on file paths/shapes.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import shutil
from pathlib import Path

CASE_ID_RE = re.compile(r"c_[0-9a-f]+")
MODULE_RE = re.compile(r"[a-z][a-z0-9_]*\.py")
CASE_FILES = frozenset({"diff.patch", "meta.json", "pr_description.txt"})
META_KEYS = frozenset({"case_id", "files"})


class PackageLeakError(ValueError):
    """An unexpected (potentially private) file is present in a package tree."""


def _is_allowed(rel: Path) -> bool:
    parts = rel.parts
    if parts == ("registry.jsonl",):
        return True
    if len(parts) == 3 and parts[0] == "cases" and CASE_ID_RE.fullmatch(parts[1]):
        return parts[2] in CASE_FILES
    if len(parts) == 4 and parts[0] == "cases" and CASE_ID_RE.fullmatch(parts[1]):
        return parts[2] in ("base", "head") and bool(MODULE_RE.fullmatch(parts[3]))
    return False


def validate_package_tree(root: Path) -> list[Path]:
    """Return sorted allowed relative file paths, or fail closed.

    Symlinks anywhere in the tree (including an allowed filename that
    points outside the staging tree, and symlinked directories) are
    rejected before any file list is built: following them could copy
    private content outside staging into the reviewer package. Allowed
    entries must be regular files.
    """
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise PackageLeakError(f"package tree does not exist or is a symlink: {root}")
    # Walk without following symlinked directories, collecting every
    # entry (files, directories, symlink files, symlink dirs, broken
    # symlinks, non-regular entries) for inspection.
    all_entries: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        for name in dirnames + filenames:
            all_entries.append(Path(dirpath) / name)
    symlinks = sorted(str(p.relative_to(root)) for p in all_entries if p.is_symlink())
    if symlinks:
        raise PackageLeakError(
            "symlinks are not permitted in a package tree (refusing to export): "
            + ", ".join(symlinks)
        )
    non_regular = sorted(
        str(p.relative_to(root))
        for p in all_entries
        if not p.is_dir() and not p.is_file()
    )
    if non_regular:
        raise PackageLeakError(
            "non-regular files in package tree (refusing to export): "
            + ", ".join(non_regular)
        )
    rel_files = sorted(
        p.relative_to(root) for p in all_entries if p.is_file()
    )
    unexpected = [str(p) for p in rel_files if not _is_allowed(p)]
    if unexpected:
        raise PackageLeakError(
            "unexpected files in package tree (refusing to export): "
            + ", ".join(unexpected)
        )
    return rel_files


def export_package(staging: Path, dest_dataset_root: Path) -> Path:
    """Copy a validated package tree into ``dest_dataset_root``.

    Replaces only ``<dest>/cases/`` and ``<dest>/registry.jsonl``;
    sibling content in the destination (e.g. harness code) is preserved.
    """
    staging = Path(staging)
    dest = Path(dest_dataset_root)
    allowed = validate_package_tree(staging)
    if staging.resolve() == dest.resolve():
        raise ValueError("staging and destination must differ")
    cases_dest = dest / "cases"
    if cases_dest.exists():
        if cases_dest.resolve().parent != dest.resolve():
            raise ValueError("refusing to replace a 'cases' path that escapes destination")
        shutil.rmtree(cases_dest)
    for rel in allowed:
        source = staging / rel
        if source.is_symlink() or not source.is_file():
            raise PackageLeakError(
                f"package entry changed or is not a regular file: {rel}"
            )
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    return dest


def generate_unified_diff(base_text: str, head_text: str, filename: str) -> bytes:
    """Deterministic unified diff (no timestamps) for one module file."""
    diff = difflib.unified_diff(
        base_text.splitlines(keepends=True),
        head_text.splitlines(keepends=True),
        fromfile=f"a/{filename}",
        tofile=f"b/{filename}",
        lineterm="\n",
    )
    return "".join(diff).encode("utf-8")


def registry_bytes(case_ids: list[str]) -> bytes:
    lines = []
    for cid in sorted(set(case_ids)):
        if not CASE_ID_RE.fullmatch(cid):
            raise ValueError(f"invalid case_id: {cid!r}")
        lines.append(
            json.dumps({"case_id": cid}, sort_keys=True, separators=(",", ":"))
        )
    return "".join(line + "\n" for line in lines).encode("utf-8")


def validate_meta(meta: object, case_id: str) -> dict:
    """Public meta may carry only neutral fields: case_id and file names."""
    if not isinstance(meta, dict):
        raise ValueError("meta.json must be a JSON object")
    keys = set(meta.keys())
    if keys != META_KEYS:
        raise ValueError(
            f"meta.json keys must be exactly {sorted(META_KEYS)}, got {sorted(keys)}"
        )
    if meta["case_id"] != case_id:
        raise ValueError("meta.json case_id does not match its directory")
    files = meta["files"]
    if (
        not isinstance(files, list)
        or not files
        or files != sorted(files)
        or len(set(files)) != len(files)
        or any(not isinstance(f, str) or not MODULE_RE.fullmatch(f) for f in files)
    ):
        raise ValueError("meta.json files must be a sorted unique list of module filenames")
    return meta
