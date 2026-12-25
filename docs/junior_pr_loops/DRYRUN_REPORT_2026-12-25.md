# Guided junior PR loop: dry-run report (25 December 2026)

Owner order (24–25 Dec): before loop 1, a dry run of 5 simple PR tasks on one specialisation. Chosen: bio, the
Oncology-Epigenetics repository. The dry run validates the harness on the easiest ground. Its tasks are outside the 100 and its
figures are never counted in loop 1. Receipt: `receipts/receipt_loop1_dryrun_2026-12-25.json` (sha256 `8c73e5b7…bb446`).

## What ran
- Harness commit `37f2340` (frozen checkout). Tasks frozen with sha256 `c4596e4c…e8f747`; `selfcheck` ok for the 5 tasks.
- Junior: `qwen3.5:9b` on local Ollama, context 8192, answer limit 2048, 3 draws per task. Frontier: guide, review, one round of
  written feedback (no code).
- 25 Dec 06:12–06:18 UTC attempt 1 (15 draws), review, 06:39 attempt 2 (3 draws), 06:40 five draft PRs.

## Result

| Task | Category | Change | Attempt 1 | Review | Final | Draft PR |
|---|---|---|---|---|---|---|
| ONC-M01 | maintenance | delete an unused import alias | 3 of 3 draws pass the gates | ok | junior, direct | #532 |
| ONC-M02 | maintenance | delete an unused import in a test file | 3 of 3 | ok | junior, direct | #533 |
| ONC-M05 | maintenance | delete an unused local list | 3 of 3 | ok | junior, direct | #534 |
| ONC-M10 | maintenance | two lambda assignments become nested functions | 3 of 3 | defect: body on the `def` line | junior, after one correction | #535 |
| ONC-T04 | tests | new test file for three Brier-score helpers (mutant killed) | 3 of 3 | ok | junior, direct | #536 |

- **Direct success 4 of 5** (Wilson 95 %: 38–96 %). **After correction 5 of 5** (57–100 %). Frontier patches 0, failed 0.
- Junior descriptions checked against the diffs: 0 false of 6.
- Cost: 200 s of model time (lease held 216 s), 18,786 prompt and 5,577 answer tokens. Largest prompt 1,484 tokens.
- No kill criterion met. Every runner command ran in a capped scope (8 GB, 400 processes).

## What this does and does not show
- It shows that the whole path works on real hardware and a real repository: freeze, selfcheck, generation under the lease,
  gates in the sandbox, review files, feedback round, draft PRs with an honest "who produced this change" section, training export
  (18 rows).
- It does **not** predict the loop's rates. These were the 5 easiest tasks of the easiest repository, and each guide ended with a
  tip naming the lines to copy and what to leave out. Under such guides a 9B model mostly transcribes.

## What the dry run found
1. **Lease bug (fixed in `37f2340`).** The first launch (commit `01f53d3`, 00:31 UTC) made 0 draws: a lease wait of 0 seconds never
   tried to take the lease. A fake clock in the tests had hidden it.
2. **First-passing selection can pick the worst passing draw.** For ONC-M10 the first draw passed every gate but put the function
   body on the `def` line; draws 2 and 3 were written as the guide asked. The gates did not see the difference; the review did.
3. **Guides were too explicit** to measure the junior (see above).
4. Before the dry run, a test of the harness against a local shallow clone caused the incident of 24 Dec (see the README). The
   guards added since then were active in this run.

## Changes proposed before the pilot (each recorded in the pre-registration before any pilot draw)
- **Guide level fixed for loop 1:** a guide states the goal, the defect with its evidence, the expected behaviour and the rules. It
  does not name the lines to copy or the replacement text.
- **Order passing draws before selecting one:** a style check on the changed lines (the repository's own linter and formatter
  where they exist) as an extra gate; the judge only as a tie-break, and recorded.
- **`expect_base` and `tool_probe`** on every pilot task, so that `selfcheck` proves the acceptance fails for the designed reason.
- The 5 dry-run task ids stay out of the loop-1 file (enforced by the runner).
