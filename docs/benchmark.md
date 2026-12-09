# Controlled Benchmark Execution (Milestone 4)

## Flow

```
registry ─► loader (CaseInput) ─► adapter (fresh instance per case)
                                   │ raw output
private GT ─► coordinator ─────────┴─► normalize ─► match ─► metrics ─► run record
     │
     └─► oracle campaign (once per campaign, persisted) ──referenced by──► case records
```

## Oracle campaign lifecycle

The oracle runs **once per benchmark campaign per case**, against the
shipped `head/`, during campaign initialization — not per reviewer
session. Seeded heads must fail their oracle; clean heads must pass.
Any mismatch aborts campaign initialization before any reviewer case
runs. The six verified results (command, exit code, stdout/stderr,
duration, backend, interpreter provenance) are persisted as one hashed
`oracle_campaign` run record (`r_oracle_<campaign_id>`), together with
a canonical input manifest (SHA-256 of `registry.jsonl`, every case
file, `ground_truth.json`, and every oracle test) and its digest.
Re-running a campaign reuses that record — without re-execution — only
if the recomputed manifest exactly matches the stored one; any input
difference is rejected loudly and the campaign is never silently
rerun or replaced under the same ID. Every case-run record embeds its case’s oracle entry
plus `oracle_campaign_run_id` and `oracle_campaign_record_hash`.
Adapters never receive oracle tests, expectations, or results.

## Adapter contract and trust boundary

Adapters implement `review(case: CaseInput, budget) -> AdapterResult`
(`reviewer_id`, `adapter_version`, status `ok|timeout|crash|unavailable`,
raw JSON-array output for the frozen normalizer). `CaseInput` contains
only `case_id`, base/head file texts, `diff_patch`, and
`pr_description`. Adapters are **trusted in-process components**: they
are not given private paths or data, but the contract does not prevent
filesystem access and is not a sandbox. A fresh adapter instance is
created per case so no cross-case state can carry over by construction
of the coordinator (in-process code could still misbehave — that is a
trust assumption, documented rather than disguised).

Budgets: automated adapters get a 120s budget where they can genuinely
enforce it; in-process adapters make no hard-termination claim; manual
capture has no artificial timeout. Durations are always measured and
recorded by the coordinator.

## Scheduling

Explicit integer `--seed` (required). Order = rejection-sampled
`random.Random(seed).shuffle` (`random.Random.shuffle-rejection-v1`)
accepting only permutations where paired cases are never adjacent.
Each record stores seed, algorithm identifier, Python version, full
presentation order, and presentation index. **The recorded order is
the authoritative replay artifact**; no cross-Python-version shuffle
reproducibility is promised.

## Baselines

- `always_flag_nothing` → `[]`.
- `always_flag_everything` → three identical findings per diff hunk
  (`category="unspecified"`); the normalizer assigns instances
  `0/1/2`, the matcher matches at most one per defect, the rest are
  redundant — ordinary pipeline, no special-cased scoring.

Both run over the real six-case dataset as deterministic reviewers.

## Failure semantics

Infrastructure failures are never converted into scores:

- Adapter `timeout|crash|unavailable` → unscored failure record
  persisted, session aborted.
- Oracle mismatch → campaign aborts before scoring.
- Malformed reviewer output → scored normally (findings + malformed
  counts are reviewer-quality signal handled by the frozen normalizer).
- Duplicate run for the same campaign+reviewer+case → refused
  (store-level write-once is the backstop).
- Serialization/persistence errors propagate loudly after in-memory
  preflight hashing.

## Run records

Case records: reviewer/adapter identity+version, campaign, schedule
(seed/algorithm/Python version/order/index), timestamps, execution
metadata (status, budget, duration as 6dp string, manual-capture
provenance when present), raw output, `parse_error`, valid findings,
malformed records, oracle reference (above), match result, metrics
(counts exact; ratios as 4dp decimal strings or null), `scored` flag.
Pooled-summary record: counts summed by the frozen pooled metrics,
referencing all six case-run IDs. All records are canonical-hash
write-once files via `RunRecordStore`; corrections are new records
with `supersedes` set. Timestamps make hashes run-specific —
determinism means identical findings/metrics/order, not identical
complete records. Manual and automated runs use distinct
`reviewer_id`s and are never pooled as equivalent capabilities.

## Proofline status

Deferred. A scriptable Proofline API exists (patch-review endpoint:
GitHub-known base commit + unified diff, token scopes
`reviews:request`/`reviews:read`), but no credentials, SDK, or CLI are
present in this environment, and input-equivalence (`pr_description`
has no patch-API field) plus finding-schema mapping
(`risk_domain`→category, `evidence_class`→claim type) are unresolved.
No speculative adapter is implemented; a manual-capture adapter with
explicit provenance (operator pseudonymous ID, capture timestamp,
source interface, reviewer identity, model/version when known) is
provided instead. See the M4 plan discussions in project history.

## Running

```bash
python -m reviewbench.benchmark.coordinator \
  --private-dir <local-private-dir> --store <run-record-dir> \
  --campaign-id <id> --seed <int> --reviewer always_flag_nothing
# manual: --manual-manifest <json> --reviewer-id <id> --operator-id <id> --manual-source <interface>
```

The private directory is required at runtime (coordinator-side only)
and is never readable by adapters through the coordinator’s interface.

Worked baseline invocation (authors, with local private directory):

```bash
python -m reviewbench.benchmark.coordinator \
  --private-dir ../reviewbench-private --store /path/to/run-stores/m5 \
  --campaign-id camp_example --seed 42 --reviewer always_flag_everything

python -m reviewbench.benchmark.report \
  --store /path/to/run-stores/m5 --reviewer always_flag_everything \
  --campaign-id camp_example --out /path/to/benchmark-reports/everything.md
```

Reports are local artifacts: per-case tables disclose seeded/clean
status through oracle outcomes, so generated reports and run stores
stay outside tracked paths (`benchmark-reports/`, `run-stores/` are
gitignored). The report generator hash-verifies every record it reads
and independently recomputes pooled counts/ratios, refusing
inconsistent records. Its trust boundary is explicit: pooled
aggregates are recomputed from hash-verified case-record counts;
per-case metrics are not re-derived from findings or match results.

## Baseline results (pooled, reproducible evidence)

Fresh campaign runs of the two deterministic baselines over all six
cases (seed 42; full per-case reports held locally, outside the repo):

| Reviewer | Recall | Precision | Strict precision | Category acc. | Localization acc. |
|---|---|---|---|---|---|
| `always_flag_nothing` | 0.0000 (0/4) | None (0/0) | None (0/0) | None (0/0) | None (0/0) |
| `always_flag_everything` | 1.0000 (4/4) | 0.3077 (4/13) | 0.0000 (0/13) | 0.0000 (0/4) | 0.0000 (0/4) |

`always_flag_everything` also produced 9 false positives and 8
redundant findings. `None` means a zero denominator (undefined), not a
zero score. Full methodology: [dataset README](../reviewbench/dataset/README.md);
submission evidence: [Proofline dogfood](proofline-dogfood.md) (separate,
unscored).
