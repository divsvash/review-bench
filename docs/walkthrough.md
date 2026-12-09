# Two-Minute Walkthrough Script

Read aloud at a natural pace (~140 words/minute ⇒ ≈280 words; spoken
script below is ~250 words, ≈1:50). Bracketed items are screen actions,
not narration. The Proofline segment is spoken **only if** a real
dogfood review exists in `docs/proofline-dogfood.md`; otherwise skip it.

## Storyboard

| Time | On screen | Narration |
|---|---|---|
| 0:00–0:15 | Repo tree + README header | Script ¶1 |
| 0:15–0:45 | One case: base, head, diff | Script ¶2 |
| 0:45–1:10 | Coordinator run for `always_flag_everything` (pre-generated store) | Script ¶3 |
| 1:10–1:35 | Generated report: pooled table + per-case table | Script ¶4 |
| 1:35–1:50 | Limitations (dataset README) + dogfood doc if real | Script ¶5 |

## Script

¶1 “ReviewBench asks a narrow question: when a reviewer claims a pull
request is defective, can we verify that claim independently? Reviewer
output is treated as claims, normalized, matched against ground truth,
and scored. Separately, private oracle tests are executed against the
code — execution evidence, not opinion.”

¶2 [open a case diff] “Six cases: four seeded defects, one per frozen
category, and two clean controls mechanically derived by removing the
defect. Reviewers see only base, head, diff, and a neutral description.
Categories, locations, pairing, and oracle tests stay in a private
directory outside the repo.”

¶3 [run/point at the pre-generated records] “The coordinator is frozen
infrastructure: a seeded, non-adjacent presentation order; one oracle
campaign bound by an input-manifest hash; fresh adapters per case; and
immutable, hash-verified run records.”

¶4 [report tables] “The baselines bracket the design space. Flagging
nothing scores zero recall. Flagging everything detects all four
defects, but at precision four-thirteenths, with nine false positives
and eight redundant findings — and strict precision zero, because it
never classifies a category. Undefined metrics are shown as undefined,
not zero.”

¶5 “Honest limits: six cases support no statistical claims; the oracle
is a restricted local subprocess, not a sandbox; and paired variants
can be recognized if a reviewer sees both. [Only with a real review:]
Finally, Proofline dogfooded this very repository’s PR — unscored, and
kept entirely separate from these benchmark numbers.”

## Commands shown (all real, pre-run for the recording)

```bash
python -m pytest -q
python -m reviewbench.benchmark.coordinator \
  --private-dir ../reviewbench-private --store ../run-stores/demo \
  --campaign-id camp_demo --seed 42 --reviewer always_flag_everything
python -m reviewbench.benchmark.report \
  --store ../run-stores/demo --reviewer always_flag_everything \
  --campaign-id camp_demo
```
