# ReviewBench

A controlled benchmark for evaluating **code reviewers** — human or
automated — on seeded defects in pull requests. It measures whether a
reviewer detects a defect, localizes it, classifies its category, and
supports the claim, while distinguishing defective code from clean
code. It does **not** measure real-world defect rates.

**Reviewer claims vs. execution evidence.** Reviewer output is treated
as untrusted claims, normalized into a frozen finding schema, matched
against ground truth, and scored with frozen formulas. Independently,
a private oracle test is executed against each case: oracle truth
comes from execution, never from what a reviewer said. The oracle runs
once per campaign (not per reviewer), is hash-bound to its exact
inputs, and a mismatch aborts the campaign before any scoring.

## Repository map

| Path | Contents |
|---|---|
| `reviewbench/` (top level) | Frozen evaluator core: normalization, matching, metrics, canonical hashing, immutable run records (Milestone 1) |
| `reviewbench/dataset/` | Six public reviewer-facing cases + generic harness/packaging (Milestone 2); no answers inside |
| `reviewbench/benchmark/` | Reviewer adapters, seeded scheduler, coordinator, report generator (Milestones 4–5) |
| `docs/benchmark.md` | Execution design, failure semantics, run-record schema, baseline results |
| `docs/proofline-dogfood.md` | Unscored Proofline dogfood on this repo’s own PR (separate from benchmark scoring) |
| `docs/walkthrough.md` | Two-minute narrated-walkthrough script |
| `tests/` | Evaluator, dataset, oracle, packaging, and benchmark tests |

Ground truth, oracle tests/expectations, and construction artifacts
live in a **local-only sibling directory outside this repository** and
are never committed or packaged for reviewers.

## Setup

Requires Python 3.14+ (verified on 3.14.4) and `pytest` (the oracle
subprocess invokes `python -m pytest`). Run everything from the repo
root; there is no build step.

```bash
git clone https://github.com/divsvash/review-bench.git
cd review-bench
pip install pytest
python -m pytest -q            # 223 tests: evaluator, dataset, oracle, benchmark
python -m pytest tests/test_dataset.py tests/test_packaging.py -q   # public-data validation only
```

Public dataset validation (structure, reproducible diffs, packaging
leak-prevention) runs without private artifacts. **Controlled scoring
requires the private directory** (ground truth + oracle tests), which
only the benchmark authors hold:

```bash
python -m reviewbench.benchmark.coordinator \
  --private-dir ../reviewbench-private --store ../run-stores/m5 \
  --campaign-id camp_example --seed 42 --reviewer always_flag_everything
python -m reviewbench.benchmark.report \
  --store ../run-stores/m5 --reviewer always_flag_everything \
  --campaign-id camp_example --out ../benchmark-reports/everything.md
```

Generated reports and run stores are local artifacts (per-case tables
reveal seeded/clean status) and are gitignored. This is why a public
clone can validate the dataset and run the full test suite, but cannot
rerun controlled scoring: the answer key is deliberately not public.

## Baseline evidence (pooled, reproducible)

Deterministic baselines over all six cases (seed 42, fresh campaign):

| Reviewer | Recall | Precision | Notes |
|---|---|---|---|
| `always_flag_nothing` | 0.0000 (0/4) | None (0/0) | Undefined ≠ zero; see `docs/benchmark.md` |
| `always_flag_everything` | 1.0000 (4/4) | 0.3077 (4/13) | 9 FP, 8 redundant, strict precision 0.0000 |

Pooled metrics are computed from summed counts, never averaged ratios.
Redundant and malformed findings never enter precision denominators.

## Limitations

- **Six cases** (4 seeded, 2 clean): a smoke benchmark. No
  category-level statistical claims, confidence intervals, or
  reliability estimates are supported.
- The oracle executes via a **restricted local subprocess** — it is
  explicitly **not a security sandbox**; in-process adapters are
  trusted components.
- Paired clean/defective variants necessarily differ in the defect
  hunk; a reviewer seeing both may recognize the pairing despite
  stateless, randomized, non-adjacent presentation.
- Reproduction verified on Python 3.14 / Windows; run-record hashes
  include timestamps by design.

## Milestone status

M1 evaluator core ✅ · M2 dataset (6 cases, private ground truth) ✅ ·
M3 oracle/fixture acceptance ✅ · M4 adapters + controlled execution ✅ ·
M5 submission readiness (reports, docs, walkthrough) ✅ committed;
Proofline dogfood review — still pending (see `docs/proofline-dogfood.md`).
