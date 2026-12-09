# Proofline Dogfood — Unscored, Separate from the Benchmark

**Status: PENDING — not yet run.**

## Purpose and separation

This records a Proofline review of **ReviewBench’s own pull request**:
dogfooding the tool on the submission repository itself. It is
**not** one of the six controlled benchmark cases, it receives no
controlled-case inputs, it does not enter the benchmark run store or
pooled metrics, and its findings are **never scored** by the frozen
evaluator. It must not be pooled or compared with automated/manual
controlled reviewer results.

## Intended route

Manual GitHub integration: open the ReviewBench PR, trigger Proofline
through its normal GitHub integration/UI, then capture the resulting
review here with explicit provenance. No scripted Proofline adapter is
implemented (see `docs/benchmark.md` “Proofline status”) and no API
capabilities are assumed.

## Evidence to capture (fill in only from a real run)

- PR URL: _pending_
- Reviewed head SHA: _pending_ (full SHA of the PR head commit Proofline reviewed)
- Review status: _pending_
- Review identifier/link: _pending_
- Date (UTC): _pending_
- Trigger method (e.g. GitHub UI / CLI / API, with tool version if known): _pending_
- Findings (count + IDs/links as issued): _pending_
- Human disposition per finding (accepted / fixed in `<commit>` / disputed / deferred, with one-line rationale): _pending_

## Current blocker

As of this record, no Proofline CLI/SDK, credentials, or organization
configuration are present in the working environment (checked without
printing any secret values), and no dogfood PR has been opened for
this purpose. Completing this section requires the repository owner to
connect Proofline to `divsvash/review-bench` (or perform the review
manually in the Proofline UI) and to approve pushing a branch/opening
the PR. Until a real review exists, this page intentionally contains
no findings, identifiers, or results.
