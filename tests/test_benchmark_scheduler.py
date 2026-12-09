import sys

import pytest

from reviewbench.benchmark.scheduler import build_schedule

CASES = [f"c_{i:08x}" for i in range(6)]
PAIRS = [(CASES[0], CASES[1]), (CASES[2], CASES[3])]


def test_schedule_is_deterministic_for_same_seed():
    a = build_schedule(CASES, PAIRS, seed=42)
    b = build_schedule(CASES, PAIRS, seed=42)
    assert a == b
    assert a.seed == 42
    assert a.algorithm == "random.Random.shuffle-rejection-v1"
    assert a.python_version == sys.version.split()[0]
    assert sorted(a.order) == sorted(CASES)


def test_paired_cases_never_adjacent_across_seeds():
    for seed in range(200):
        schedule = build_schedule(CASES, PAIRS, seed=seed)
        pos = {cid: i for i, cid in enumerate(schedule.order)}
        for x, y in PAIRS:
            assert abs(pos[x] - pos[y]) > 1, f"seed {seed}: {x},{y} adjacent in {schedule.order}"


def test_schedule_rejects_invalid_inputs():
    with pytest.raises(ValueError):
        build_schedule([], [], seed=1)
    with pytest.raises(ValueError):
        build_schedule(CASES, [("nope", CASES[0])], seed=1)
