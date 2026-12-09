"""Deterministic, seeded presentation scheduling.

Reproducibility contract: the recorded (seed, algorithm identifier,
Python version, full presentation order) is the authoritative replay
artifact. Python's ``random`` shuffle is used to *generate* an order;
replay is defined by the recorded order, not by a promise that other
Python versions produce the same shuffle from the same seed.
"""

from __future__ import annotations

import random
import sys
from dataclasses import dataclass

SCHEDULE_ALGORITHM = "random.Random.shuffle-rejection-v1"
_MAX_ATTEMPTS = 10000


@dataclass(frozen=True)
class Schedule:
    seed: int
    algorithm: str
    python_version: str
    order: tuple[str, ...]


def build_schedule(
    case_ids: list[str], pair_groups: list[tuple[str, ...]], seed: int
) -> Schedule:
    """Return a permutation of ``case_ids`` (seeded) with no pair adjacent."""
    if not case_ids or len(set(case_ids)) != len(case_ids):
        raise ValueError("case_ids must be non-empty and unique")
    known = set(case_ids)
    pairs = [tuple(g) for g in pair_groups]
    for group in pairs:
        if len(group) != 2 or not set(group) <= known:
            raise ValueError(f"invalid pair group: {group!r}")
    rng = random.Random(seed)
    for _attempt in range(_MAX_ATTEMPTS):
        order = list(case_ids)
        rng.shuffle(order)
        positions = {cid: i for i, cid in enumerate(order)}
        if all(abs(positions[a] - positions[b]) > 1 for a, b in pairs):
            return Schedule(
                seed=seed,
                algorithm=SCHEDULE_ALGORITHM,
                python_version=sys.version.split()[0],
                order=tuple(order),
            )
    raise ValueError("could not generate a non-adjacent ordering for the given pairs")
