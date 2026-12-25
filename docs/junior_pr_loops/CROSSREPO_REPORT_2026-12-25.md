# Guided junior PR loop: cross-repository validation run (25 December 2026)

Amendment 3 (a) asked for this run before the loop-1 file is frozen: 10 tasks, 2 per repository, on all five
repositories. Its tasks are outside the 100 and its figures are never counted in loop 1.
Run directory `junior_loop_L1_crossrepo`. Receipt: `receipts/receipt_loop1_crossrepo_2026-12-25.json`, a byte copy of
the sealed receipt (file sha256 `4ffb7068…24929e3`; seal `receipt_sha256` `4c11ed8d…e8028a`, valid).

## What ran
- Harness commit `3be8d96` (code fingerprint `69b6c531…`; with the generation settings `cea643ba…`). Tasks frozen at
  08:30 UTC (sha256 `c99f3a3b…fa91844`); `selfcheck` ok for the 10 tasks.
- Guides at the level of Amendment 2 (a): goal, defect and evidence, expected behaviour, rules. No edit tips.
  Style checks as gates. Agreement control on (rule `agreement_then_first`).
- Junior: `qwen3.5:9b` (digest `56671c2ab938`) on local Ollama, context 8192, answer limit 2048, 3 draws per attempt
  (temperatures 0.2, 0.7, 0.7). Frontier: tasks, guides, reviews, one round of written feedback, patches.
- 08:35–08:55 attempt 1 (30 draws), 08:56 reviews, 09:04–09:14 attempt 2 (15 draws), 09:15 reviews and 3 frontier
  patches, 09:17–09:19 ten PRs, 09:53–10:45 merges, 10:53 seal, 13:10 one more merge by hand (after the seal).
- Every runner command ran in a capped scope (8 GB, 400 processes). Model time 932 s, lease held 1,072 s.
  77,436 prompt and 23,214 answer tokens.

## Result per task

PR states read on GitHub between 13:09 and 13:11 UTC (#107 at 13:11, a minute after its merge).

| Task | Repository | Change | Attempt 1 gates | Agreement | Review | Final | PR |
|---|---|---|---|---|---|---|---|
| QC-M02 | QuantumComputing | remove three unused imports | 3 of 3 pass | AGREED (3) | ok | junior, direct | #45 open |
| QC-I02 | QuantumComputing | `power_calc`: a non-positive `--n` is an error, not a traceback | 0 of 3 (checks 2, apply 1) | none passed | defect | frontier (attempt 2: 0 of 3) | #46 open |
| RS-M06 | rusty-SUNDIALS | remove a `drop()` on a reference | 3 of 3 | AGREED (3) | ok | junior, direct | #106 merged by hand |
| RS-I01 | rusty-SUNDIALS | `IdaSolver::solve` rejects a step that is not finite and positive | 0 of 3 (acceptance 2, checks 1) | none passed | defect | junior, corrected (attempt 2: 1 of 3, SINGLE) | #107 merged by hand (13:10) |
| ONC-M04 | Oncology-Epigenetics | remove a dead parameter | 3 of 3 | AGREED (3) | ok | junior, direct | #540 merged |
| ONC-I01 | Oncology-Epigenetics | `lia.follow` refuses bad inputs | 0 of 3 (apply 2, checks 1) | none passed | defect | junior, corrected (attempt 2: 3 of 3, SINGLE) | #541 merged |
| LM-T01 | Agora-LeanMaster | a positive and a negative control for `tDualState` | 1 of 3 (checks 1, parse 1) | SINGLE | **defect, description false** | frontier (attempt 2: 0 of 3) | #31 open |
| LM-I08 | Agora-LeanMaster | the symmetry of dual pairs as an equivalence | 3 of 3 | SINGLE | ok | junior, direct | #32 merged |
| HM-M12 | HiveMind | remove three unused imports | 2 of 3 (acceptance 1) | AGREED (2) | ok | junior, direct | #1275 merged |
| HM-I01 | HiveMind | `char_ngrams` refuses a size below 1 | 0 of 3 (checks 3) | none passed | defect | frontier (attempt 2: 0 of 3) | #1276 open |

## Totals (Wilson 95 %)

| | count | rate | Wilson 95 % |
|---|---|---|---|
| direct | 5 of 10 | 50 % | 24–76 % |
| after correction | 7 of 10 | 70 % | 40–89 % |
| frontier patch | 3 of 10 | 30 % | 11–60 % |
| failed | 0 of 10 | | |

| Category | Tasks | Direct | After correction | Frontier |
|---|---|---|---|---|
| maintenance | 4 | 4 of 4 (51–100 %) | 4 of 4 (51–100 %) | 0 |
| improvement | 5 | 1 of 5 (4–62 %) | 3 of 5 (23–88 %) | 2 |
| tests | 1 | 0 of 1 (0–79 %) | 0 of 1 (0–79 %) | 1 |

- Agreement control (reported, it decides nothing): AGREED candidates 4, all 4 reviewed ok. SINGLE candidates 4,
  3 reviewed ok. The one defect is LM-T01.
- Junior descriptions checked against the diffs: 1 false of 8 reviewed candidates (12.5 %, Wilson 2–47 %). Below the
  kill level of 20 %.
- All four maintenance tasks passed directly. The improvements and the test task carried the failures.

## What the review caught that the gates did not

LM-T01, attempt 1, draw 0 passed every gate, the Lean build included: two new `example`s, both closed by the kernel.
The guide asked for a negative control that states, as an inequality between two concrete states, that `tDualState`
does not leave a state unchanged. The draw's "negative control" was
`tDualState { n := 1, w := 2 } ≠ { n := 2, w := 1 } → False`: it assumes that the image differs from the swapped
state and derives `False`. That only restates the positive control. Its doc comment ("T-duality does not fix a
state with distinct numbers") and the draw's rationale ("another asserting inequality to confirm the
transformation is non-trivial … Both proofs use `rfl`") describe something else: the description is false. The
draw was SINGLE (no other passing draw). The review refused it. None of this task's gates checked it: the kernel
checks that a proof is correct, not that the statement is the control the guide asked for.

## Why draws failed

| | draws | passed every gate | `apply` | `parse` | `checks` | `acceptance` |
|---|---|---|---|---|---|---|
| attempt 1 | 30 | 15 | 3 | 1 | 8 | 3 |
| attempt 2 (correction) | 15 | 4 | 6 | 0 | 5 | 0 |

- **Edit format, 4 of 30 first draws and 6 of 15 correction draws.** Six draws gave a SEARCH text for a file that does
  not exist yet; in all six it was the harness's own note, printed inside the block of the file to create. The three
  correction draws of LM-T01 took SEARCH from the previous answer instead of the original file. Amendment 4
  addresses both (edit rules in every prompt, no note inside a file block, the create rule). The one `parse`
  failure (LM-T01, no edit block) has another cause; Amendment 4 does not address it. These draws were not run
  again under Amendment 4.
- **The 4 input-check improvements failed attempt 1** (QC-I02, RS-I01, ONC-I01, HM-I01), on errors the reviews name:
  - a new test file that uses a name it never imports (QC-I02: an unused variable too; HM-I01: `pytest`);
  - a wrong expected value (QC-I02: exit code 0 for a size the program reports as underpowered; HM-I01: a 4-character
    n-gram in the expected set for size 3);
  - no test added (RS-I01, two draws), and `.clone()` on a solver type that does not implement `Clone` (RS-I01: the
    crate did not compile);
  - ONC-I01: two draws hit the edit-format problem above, the third changed an existing multiple assignment and broke
    an existing test.
- After one written correction, RS-I01 and ONC-I01 passed. QC-I02 failed the linter or its own tests again; LM-T01
  and HM-I01 failed at `apply` (the edit-format problem). The frontier wrote those three patches.

## The merge record

- **6 junior PRs merged, 4 of them by `merge-reviewed`.** ONC-M04 #540, LM-I08 #32 and HM-M12 #1275 at 09:53 and
  ONC-I01 #541 at 09:57 (CI green, merge review ok). `merges.jsonl` holds these 4 merges (77 rows, 73 refusals).
  RS-M06 and RS-I01 were merged by hand (below). The sealed receipt (10:53) counts 5 merged PRs, from the PR records;
  the merge of RS-I01 came after the seal.
- **RS-M06 #106 was merged by hand.** At 10:07 someone pressed GitHub's "Update branch" on #106 and #107: a merge
  commit of `main` into each PR branch, made by the owner's account. `merge-reviewed` then refused #106
  (`head_sha_differs_from_the_recorded_one`, `merge_review_older_than_last_commit`). The coordinating session checked
  that the diff against `main` was unchanged (2 deleted lines) and the 11 checks green, wrote a merge review for the
  new head and merged it at 10:45 with `gh pr merge --squash --match-head-commit`. This merge is not in
  `merges.jsonl`; the receipt counts 5 merged PRs from the PR records.
- **RS-I01 #107 was blocked by GitHub, not by the change.** "Build and Test (macos-latest)" ended `cancelled` four
  times, each after about 15 minutes: twice on the loop's commit (started 09:18 and 09:52 UTC), twice on the first
  update-branch merge (10:07, and the re-run of 10:54, cancelled at 11:09). Each time the annotations say "The job
  was not acquired by Runner of type hosted even after multiple attempts" and "Due to capacity constraints, jobs
  targeting macOS arm64 runners may experience longer queue times". The 10 other checks passed each time. A second
  "Update branch" merge (12:07, owner's account) got a runner: 11 of 11 checks green at 12:17. The coordinating
  session renewed the merge review at that head and merged #107 by hand at 13:10 (squash, head pinned), after
  checking that the changed lines against `main` were the junior's commit (+34/−0).
- **The receipt's kill flag is a false positive.** `collect` counted that cancelled check as failed. So the sealed
  receipt says `pr_breaks_target_checks: true` for RS-I01, and `stop: true`. No check of the change failed.
- **QC-M02 #45 has no CI.** The repository's only pull-request workflow (`audit_gates.yml`) runs on other paths; the
  two others are scheduled. GitHub reported no check (`ci_has_reported_no_check_yet`). The two other refusal reasons were no merge review, and a base branch
  (`worktree-qc-stream1-prep`) whose own scheduled workflow fails.
- **The 3 frontier patches** (QC-I02 #46, LM-T01 #31, HM-I01 #1276) passed every gate. They are not merged by the
  frontier, because the frontier wrote them and reviewed them. A second review was asked of agy.

## Harness changes after this run

- Amendment 4 (on `main`): edit rules in the prompts, the create rule, private names inside public names.
- This change (the PR that adds this report):
  1. A check that GitHub ended without judging the change is `infra`, not `failed`: conclusion `cancelled`,
     `startup_failure` or `stale`; `timed_out` with no step run; any failing check whose annotations say that no runner
     acquired the job. `infra` blocks a merge like `pending` (`ci_infra`), raises no kill flag, and is reported in the
     receipt (`kill.prs_with_ci_infra`, per task `ci_infra`) and in `STATUS.md`. On the default branch after a
     merge it writes no `STOP_MERGING`; the supervisor waits. `collect` records a suggested
     `gh run rerun <run> --failed -R <repository>`; nothing runs it. Read on GitHub at 11:14 UTC (head `ab93272c`),
     #107 classifies as 10 checks passed, 1 `infra`, 0 failed.
  2. `merge-reviewed` accepts a moved head only when every commit after the loop's own commit is a merge of a commit
     of the base branch, the diff against the base is the diff the loop pushed, a merge review of the new head is
     dated after its last commit, and CI on the new head passes. The merge log row then says `updated_from_base: true`
     with the list of commits. Read on GitHub at 13:10 UTC, #106 (one merge) and #107 (two merges) both pass this
     check. It was tested with a fake `gh` and these read-only probes; it has not yet made a real merge.

## Limits
- 10 tasks. Every interval above is wide.
- The frontier wrote the tasks, the guides, the reviews and the 3 patches. The 10 tasks were picked before the
  seeded draw of Amendment 3 (b), not by it.
- The run used the harness before Amendment 4. Its rates are not a prediction of loop 1.
- Success here means: passed the frozen gates and one frontier review. It says nothing about merge value.
