"""Canonical JSON serialization, per the frozen run-record integrity rules.

Rules (frozen specification):
  - json.dumps with sort_keys=True, ensure_ascii=False, separators=(",", ":")
  - UTF-8 encoded
  - No field is ever a native JSON float. Any fractional value must already
    be represented as a fixed-precision decimal *string* before it reaches
    this function. This module enforces that by raising if it encounters a
    float anywhere in the object graph, rather than silently serializing one
    (which would make hash values depend on platform/library float-repr
    behavior and break reproducibility).
"""

from __future__ import annotations

import json
from typing import Any


class CanonicalizationError(ValueError):
    """Raised when an object cannot be canonically serialized (e.g. contains
    a native float, which is forbidden by the frozen serialization rule)."""


def _reject_floats(obj: Any, path: str = "$") -> None:
    """Recursively walk ``obj`` and raise if any native float is found.

    Note: ``bool`` is a subclass of ``int`` in Python and is not a float, so
    booleans are permitted and unaffected by this check.
    """
    if isinstance(obj, float):
        raise CanonicalizationError(
            f"native float found at {path}: {obj!r} — fractional values must "
            "be encoded as fixed-precision decimal strings before "
            "canonicalization, never as native JSON floats"
        )
    if isinstance(obj, dict):
        for key, value in obj.items():
            if not isinstance(key, str):
                raise CanonicalizationError(
                    f"non-string key found at {path}: {key!r}"
                )
            _reject_floats(value, f"{path}.{key}")
    elif isinstance(obj, (list, tuple)):
        for index, item in enumerate(obj):
            _reject_floats(item, f"{path}[{index}]")


def canonical_json(obj: Any) -> bytes:
    """Serialize ``obj`` to canonical JSON bytes.

    Raises CanonicalizationError if ``obj`` contains a native float anywhere
    in its structure.
    """
    _reject_floats(obj)
    try:
        text = json.dumps(
            obj,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as exc:
        raise CanonicalizationError(
            f"object is not canonically JSON-serializable: {exc}"
        ) from exc
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise CanonicalizationError(
            f"object contains a string that is not UTF-8 encodable: {exc}"
        ) from exc
