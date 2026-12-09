# ReviewBench v0 Dataset

Six controlled review cases: four seeded-defect cases (one per frozen
category: `boundary`, `logic`, `resource_lifecycle`,
`exception_handling`) and two clean controls mechanically derived from
two of the seeded cases by removing the injected defect. Two seeded
cases are unpaired. This is a smoke-test-sized benchmark: it supports
no category-level statistical conclusions or reliability estimates.

## Layout (reviewer-facing, in this repository)

```
reviewbench/dataset/
  cases/<case_id>/
    base/<module>.py      the PR's base version of the module
    head/<module>.py      the PR's head version presented for review
    diff.patch            deterministic unified diff base -> head
    meta.json             neutral fields only: case_id, files
    pr_description.txt    neutral PR description
  registry.jsonl          case_ids, sorted
  harness/                workspace materialization + oracle execution
  packaging.py            whitelist validation and deterministic export
```

Case IDs are opaque hex strings carrying no category or pairing
information. `meta.json` contains exactly `case_id` and `files`;
descriptions are written to be equivalent and neutral for paired
variants (identical text, identical base).

## What is NOT in this repository

Ground truth (categories, defect locations, pairing, expected oracle
outcomes), mutation operators/scripts, oracle tests, and construction
logs live in a **local-only directory outside the repository**
(`../reviewbench-private/` in the construction workspace). They are
never committed, never packaged for reviewers, and never referenced by
case artifacts. The private directory is not a second repository.

## Packaging and leakage prevention

Construction happens in a private staging tree. `packaging.py`
validates the tree against an explicit whitelist
(`registry.jsonl`, `cases/<id>/{diff.patch,meta.json,pr_description.txt}`,
`cases/<id>/{base,head}/*.py`) and **fails closed** listing any
unexpected file; only whitelisted files are exported into
`reviewbench/dataset/`. Tests prove private-looking artifacts
(ground-truth files, mutation scripts, oracle tests, logs) cannot pass
validation, and that export is byte-deterministic.

Residual leakage, honestly stated: a paired clean/defective pair
necessarily differs in exactly the defect hunk, and both variants share
base and description. If one reviewer sees both variants of a pair
they may recognize the pairing despite stateless per-case presentation
and randomized, non-adjacent ordering. Pairing trades this leakage for
a controlled comparison; it does not eliminate it.

## Oracle execution

- Backend: **explicit restricted local subprocess only**
  (`harness/execution_oracle.py`, `BACKEND_NAME = "local-subprocess"`).
  Fixed interpreter (`sys.executable -m pytest`), per-run timeout,
  explicit environment allowlist (`PATH`, `SystemRoot`, etc. plus
  per-run `PYTHONPATH`), fresh workspace copy per execution (via
  `harness/workspace.py`). No Docker backend, no auto-detection, no
  fallback.
- **This is not a security sandbox.** Oracle tests and case code run
  as the current user with that user’s filesystem access. Only run
  code you trust as code.
- One oracle test function per defect, kept private. At construction
  each oracle was run 3× against base (must pass), defective head
  (must fail), and clean/refactored head (must pass); logs are private.
  At benchmark time the oracle is re-run once per case and the harness
  **fails loudly** (`OracleMismatchError`) if the observed outcome
  disagrees with the privately held expectation. Oracle truth is
  independent of reviewer findings.

## Provenance

Deterministic construction: fixed case sources, fixed diff generation
(`difflib`, no timestamps), sorted registry, whitelist export. Source
hashes and per-run oracle provenance (command, exit status, captured
output, backend, versions, durations) are recorded in private
construction logs, not in this package.
