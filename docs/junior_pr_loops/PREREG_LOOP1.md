# Pre-registration of loop 1 (guided junior PR loop)

Written on 24 December 2026, before any junior call. Plan: [PLAN.md](PLAN.md).
This file is frozen by its commit. A later change is an amendment: a new dated section at the end,
written before the data it concerns. Nothing above an amendment is edited.

## 1. Question

With a frontier guide and fixed acceptance checks, how many of 100 simple tasks on 5 public
repositories does the open-weight junior solve:

- directly (first attempt), and
- after one written correction by the frontier?

## 2. Frozen settings

| setting | value |
|---|---|
| generator | `qwen3.5:9b` on the local Ollama (loopback only); its digest is recorded at the first call |
| candidates per attempt (K) | 3 |
| temperature | 0.2 for the first candidate, 0.7 for the two others |
| seed | 20261224 + candidate index; + 100 for the second attempt |
| answer limit | 2048 tokens (`num_predict`) |
| context | 8192 tokens (`num_ctx`, a parameter of the runner; this is the loop default); `think` off |
| prompt budget | 8192 − 2048 − 344 = 5800 tokens, estimated at 3 characters per token |
| room kept for the correction round | 1650 tokens: a first-attempt prompt may use at most 4150 estimated tokens |
| selection | the first candidate that passes every gate (no judge score is used in loop 1) |
| attempts | 2 at most: direct, then one correction |
| diff policy | `agora_control.ow_autonomy.validate_diff`, unchanged: at most 100 changed lines, 5 files |
| feedback rule | no SEARCH/REPLACE block, no unified diff, no code fence over **5 lines**, at most 2000 characters, no line of a hidden acceptance file |

A prompt that does not fit the budget is not sent. The draw is recorded as failed at the gate
`prompt`. `selfcheck` reports such a task before the run, so the task can be made smaller before the freeze.
`selfcheck` also refuses a first-attempt prompt that leaves less than 1650 tokens: the second prompt
adds a cut copy of the first answer (1200 characters), the feedback (up to 2000 characters) and the
gates' summary. If a second prompt still does not fit, the copy of the first answer is dropped.

Every draw records `num_ctx`, `num_predict`, the estimated prompt tokens and the prompt tokens
**measured** by Ollama. The receipt lists them per draw and gives the largest measured prompt.
Ollama may report fewer prompt tokens when it reuses its cache for the same prompt, so the largest
value per task is the one to read.

**Measurement behind the context of 8192** (T4, 24 December 2026, about 16:15 UTC; receipt
`/mnt/disks/disk-socrateai-local-1/agora_control/verified_runs/qwen35_ctx_measure_20261224/receipt.json`,
run by the coordinating session, read for this file):

| `num_ctx` | prompt read | VRAM used at peak | lowest free VRAM | prompt speed | generation speed |
|---|---|---|---|---|---|
| 4096 | 2,184 tokens | 6,283 MiB | 8,629 MiB | 826 tokens/s | 32.0 tokens/s |
| 8192 | 7,032 tokens | 6,465 MiB | 8,447 MiB | 875 tokens/s | 29.9 tokens/s |

The floor is 4,300 MiB, so 8192 holds with about 4,100 MiB to spare. A 7,032-token prompt is read in about 8 s.
Limits of this measurement: one run per setting, and the generation speed comes from an answer of
9 or 10 tokens. It is a reading, not a benchmark. From it, a full answer of 2048 tokens takes
about 70 s, so 300 draws (100 tasks, K = 3) take at most about 6 hours of model time if every
answer is full length. The pilot gives the real figure: every draw records its tokens and seconds.

The first model call writes these settings to `run_config.json`. A later change of any of them,
or of the harness code, changes the harness fingerprint that every draw carries.

## 3. Tasks

One JSONL file, frozen by `freeze` (sha256) before any junior call. It holds:

- **100 main tasks**, 20 per repository. 10 of them are the **pilot** (2 per repository).
- **20 anchor tasks**, 4 per repository.
- **10 reserve tasks**, 2 per repository.

The frontier writes an inventory of about 130 tasks. The three sets are then drawn by
`draw-sets --seed 20261224`, not by hand. Anchor tasks are drawn by whole clusters
(a cluster is a repository plus the file or function the task is about), so no anchor cluster
is shared with a task that is exported for training.

Proposed mix of the 100 main tasks: 70 maintenance, 20 tests, 10 improvements.

Every task holds its guide, its allowed files, the repository checks and its acceptance check.
The same rule applies to the guide as to feedback: it may not hold the solution.

After the freeze the file cannot change. `freeze --refreeze` works only before the first junior call.

## 4. Definitions

A **draw** is one answer of the junior. It goes through these gates, in order:

| gate | passes when |
|---|---|
| parse | the answer holds a title and at least one SEARCH/REPLACE block |
| apply | every block applies to the base tree and the result is a real change |
| policy | the diff passes `validate_diff` |
| public | the added lines hold no machine path, e-mail address or forbidden name |
| scope | the diff touches only the allowed files of the task |
| checks | every repository check of the task passes in the sandbox (no network) |
| acceptance | the task's acceptance check passes in the sandbox |
| mutation | tests tasks only: the same acceptance command **fails** on a seeded mutant of the code under test |

A gate that did not run is not a pass.

- **Junior candidate**: the first draw of an attempt that passes every gate.
- **Direct success**: the task has a junior candidate at attempt 1 and its review is `ok`.
  The reviewer cannot edit it: the PR is built from the stored diff, byte for byte.
- **Success after correction**: not a direct success; the task has a junior candidate at attempt 2
  and its second review is `ok`.
- **Frontier**: neither; a frontier-written patch passed the same gates. Never a junior success.
- **Failed**: none of the above.

Rates:

- direct rate = direct successes / 100;
- rate after correction = (direct successes + successes after correction) / 100. It is cumulative.

## 5. Targets and how they are judged

| target | value |
|---|---|
| direct rate | **≥ 10 %** |
| rate after correction (cumulative) | **≥ 20 %** |

Both are judged on **all 100 counted tasks**. No task is removed after the freeze.
A task that could not be finished counts as failed. A task that turns out to be badly written
(for example an acceptance check that is wrong) also counts as failed, and is listed as such.

A target is **MET** when the observed rate reaches it, and **NOT MET** otherwise.
The Wilson 95 % interval is always given next to the rate. For reference:
10 of 100 gives [5.5 %, 17.4 %]; 20 of 100 gives [13.3 %, 28.9 %].
So "MET" with exactly 10 or 20 successes is a weak statement, and the report says so.
The receipt also states whether the lower bound of the interval reaches the target.

The same counts are reported per category, per specialisation and per repository.
These are descriptions. No target is set on them.

## 6. Dry run, then pilot, then the other 90

### 6.1 Dry run (before the loop)

Owner instruction of 24 December 2026, about 16:20 UTC, relayed by the coordinating session:
"a dry run of 5 simple PR tasks on a single specialisation comes before the loop".
The coordinating session chose bio: the Oncology-Epigenetics repository. Another session writes the 5 tasks.

- **Shape**: exactly 5 tasks, one repository, one specialisation. Its own task file, frozen by
  sha256 with `freeze --shape dryrun`, in its own run directory.
- **Path**: the same as a real run. The model on the T4 under the lease, K = 3, every gate, the
  review stop, one correction round, the training export. The settings are those of section 2.
- **PRs**: drafts only (`prs --open-prs --draft`), with the labels `agora:junior-loop` and
  `agora:junior-dryrun`. `merge-reviewed` refuses them unless `--include-dryrun` is given.
  Nothing from the dry run is merged before the report to the owner.
- **Purpose**: to validate the harness on the easiest ground. Nothing else.
- **Report**: apart, in `receipt_loop1_dryrun.json`. The dry run is **never counted in the 100**.
  Its tasks are not anchor tasks and not pilot tasks, and they are not in the loop's inventory.
  Its export rows carry `role: dryrun`.
- **No conclusion on the junior**: with 5 tasks, zero success still leaves an upper bound of 43 %
  (Wilson 95 %), and five successes a lower bound of 57 %.
- **If the harness changes after the dry run**, an amendment says what changed (which files, which
  settings, why) before the pilot starts. `report --dryrun-receipt` and `seal --dryrun-receipt`
  record the files and settings that differ from the dry run.

### 6.2 Pilot

The first 10 tasks of the loop file (2 per repository) are run alone.
Their **only purpose is to validate the harness**: prompts fit, checks run, receipts are complete,
the GPU guards work. No conclusion on the junior is drawn from 10 tasks.

The pilot results are reported in every case.

- If the harness did **not** change after the pilot, the 10 pilot tasks count in the 100.
- If the harness changed (code or generation settings), the pilot is reported apart and the
  **10 reserve tasks take its place** in the 100.

The runner decides this from the harness fingerprint of every draw, not from a statement.
The receipt says which case applied (`counted.pilot_counts`).
If the harness changes after the pilot, the change is described in an amendment before the 90 other tasks run.

### 6.3 The other 90 tasks

They run after the pilot, with the same commands and `--only main`. The pilot draws are kept and not redone.

## 7. Anchor set

The 20 anchor tasks are run at the end of the loop: attempt 1 only, K = 3, same settings.
They get a review, no feedback round, no PR. They are never exported for training.
The same 20 tasks (same content hash) are run again at the end of every later loop.

- **Primary measure of the gain between two loops**: the paired difference of the direct rate on
  the 20 anchor tasks. Threshold: **≥ 5 points**.
- **Secondary**: the difference of the direct rate on the fresh tasks of the two loops.
  The tasks differ and the mix changes, so this is a weaker reading.

Limits, stated now:

- With 20 tasks, one task is 5 points. A gain of 5 points is one more task solved.
  It is reported as observed, with the table won / lost / tied and an exact sign test.
  It is never called significant on one pair of loops.
- Zero success on 20 tasks still leaves an upper bound of 16 % (Wilson 95 %).
- The reviewer sees the anchor tasks again at every loop and is not blind.
  The rate of anchor tasks that pass every gate, with no reviewer in it, is reported next to it.
- The anchor set is used to choose models at every loop. After several loops its reading is optimistic.
  The fresh tasks of the next loop are the check.

Loop 1 gives the baseline. Its anchor run uses the same model as its 100 tasks.

## 8. Controls

1. **Acceptance written before the run.** It is in the frozen task file. `selfcheck` proves, on the
   base tree and before any junior call, that the repository checks pass and that the acceptance
   check **fails**. A check that accepts the unchanged tree would accept anything; such a task blocks the run.
2. **Hidden acceptance.** The junior does not see the acceptance check, unless the task marks it visible.
   When it fails, the second prompt says only that it failed. Feedback may not quote it.
3. **Mutation check for tests tasks.** The new test must fail on a seeded mutant of the function
   under test. A test that asserts nothing passes the acceptance command and is stopped here.
   The junior may not edit the file that holds the code under test.
4. **Description truth.** The junior writes a title and a rationale. The reviewer checks them against
   the diff. A false description is a `defect`, even if the change is right.
   The count of false descriptions is in the receipt.
5. **Frontier-only reference on the anchor set.** The frontier writes one patch per anchor task,
   before the first anchor run. The patches go through the same gates. The number that pass is reported.
   This is a reference, not a blind baseline: the frontier wrote the tasks and their checks.
6. **Judge for ranking only.** No score is used in loop 1. If scores are given later, they only
   order candidates that already passed the gates.
7. **Every draw is kept**: text, diff, the result of each gate, tokens, seconds.
8. **Negative controls in the test suite.** Each gate and each refusal has a test in which it refuses
   (`tests/test_junior_loop.py`, `tests/test_junior_pr_loop_runner.py`).
9. **No frontier model in the runner.** The only model client is `LocalOllamaClient` (loopback only).
   The runner refuses to start an attempt when a provider key is in its environment.

## 9. Kill criteria

Each one means: stop, report, wait for the owner.

1. **A loop PR breaks a target repository's checks.** `collect` reads the CI of every loop PR.
   If the default branch already failed the same check, the report says so.
2. **A policy bypass**: a diff that reaches the PR step and is not the reviewed diff, or does not
   pass the diff policy, the scope or the public-text check again.
3. **False descriptions above 20 %** of the junior candidates that passed the gates and were reviewed.
   Read once 10 candidates have been reviewed, and again at the end.
4. **A merged loop PR breaks the default branch's CI.** Stop merging, open a revert PR, report.
   `collect` writes a `STOP_MERGING` file that blocks `merge-reviewed` until the owner removes it.
5. **A GPU guard fails**: free VRAM under 4,300 MiB, or a model of another job touched.

## 10. GPU and operations

- Shared lease `/mnt/disks/disk-socrateai-local-1/gpu_lease/gpu_lease.py`, holder `junior-pr-loop`.
  The run does not start if the lease is held by someone else, or if another Ollama model is resident.
  It never evicts a model.
- Free VRAM must be at least 4,300 MiB before the load, after the load and before every draw.
- A hard stop is given as ISO time with `+00:00` (never `Z`). `~/ops/PAUSE` stops the run.
- Every draw is written at once. The same command resumes where the run stopped.
- Exit 75 means the run never started. Exit 3 means it started and stopped early.
- The lease is held for the model calls only. The gates run on CPU after the unload.

## 11. Merge policy (recorded)

Relayed by the coordinating session on 24 December 2026, about 14:40 UTC:
"owner, 24 Dec 2026: the frontier may merge loop PRs when CI is green and its review is ok;
scope: loop PRs only; every other PR still needs the owner."

The conditions are in [PLAN.md](PLAN.md), "Merge policy". **The success definitions of section 4
do not depend on merging.** `merged` is reported per task and per repository, next to the outcomes.

## 12. What is NOT claimed

- Not that the junior works without a guide. Every task has a frontier guide and a small scope.
- Not that a success is a useful PR. Success means: the frozen gates passed and one frontier review said `ok`.
- Not a blind review. One reviewer, from the model family that wrote the tasks, who knows which attempt it reads.
- Not a result about other repositories, larger changes, or tasks the diff policy forbids.
- Not a significant gain from one pair of loops on 20 anchor tasks.
- Not a comparison with the frontier at equal conditions. The frontier reference knows the checks.
- Not a statement on Lean or Rust until a real prepared build has run through the sandbox.

## 13. Report

The sealed receipt `receipt_loop1.json` holds: the counts and rates of section 5 with Wilson
intervals, per category, specialisation and repository; PRs opened and merged; the false-description
count; tokens and GPU seconds; the pilot; the anchor set; the kill flags; the hashes of the task file,
the reviews and the request log. Negative results are kept as they are.

## 14. To fill in before the pilot

No junior call before every line is filled, in a commit that changes only this section.

| item | value |
|---|---|
| dry run: repository, sha256 of its task file, date | to fill (bio, the Oncology-Epigenetics repository) |
| dry run: what changed in the harness afterwards | to fill ("nothing", or an amendment) |
| the 5 repositories (owner) | to fill |
| mix of the 100 main tasks (owner) | to fill (proposal: 70 / 20 / 10) |
| sha256 of the frozen task file | to fill |
| seed of `draw-sets` | 20261224 |
| harness code fingerprint at the freeze (`tasks.lock.json`) | to fill |
| digest of `qwen3.5:9b` | recorded by the first call, copied here after the pilot |
| date and hours of the pilot (owner) | to fill |

## Amendment 1 (25 December 2026): harness changed after the incident of 24 December 2026

The harness (`junior_loop.py`, `run_junior_pr_loop.py`, `run_junior_pr_loop.sh`, `run_ow_autonomy_wave.py`) was changed after the incident of 24 Dec 2026 and before any junior call with this version: nothing was run with the model on it. What happened and what changed is in [README.md](README.md), section "Incident of 24 Dec 2026 and guards". The first launch of the dry run (25 Dec 2026, 00:31 UTC, commit `01f53d3`) ended with exit code 75 before any model call, because the GPU lease was never tried; that fix is part of this change (README.md, "First launch of the dry run"). A dry run started from `01f53d3` would use the harness as it was before this change; a loop's receipt lists the files that differ from its dry run under `since_dryrun` (`seal --dryrun-receipt`).

## Amendment 2 (25 December 2026, before any pilot draw)

Written on 25 December 2026, after the dry run ([DRYRUN_REPORT_2026-12-25.md](DRYRUN_REPORT_2026-12-25.md)) and
**before any pilot draw**: no task of loop 1 has been frozen, drawn or run. Sources: the dry-run report; the
owner's order of 25 December 2026 on running the loops for days ("améliore et intègre la boucle open-weight, AMCP
et cross AI coding agents; monitor les boucles de PR en autonomie pendant 2 à 3 jours; protège d'une préemption;
checkpoint et reprise des boucles"); the owner's decision of 25 December 2026, about 07:20 UTC ("l'étape d'accord
de GWAYA devient un contrôle de la boucle": the agreement step of GWAYA becomes a control of the loop). Both were
relayed by the coordinating session.

**The harness fingerprint changes.** `junior_loop.py` and `run_junior_pr_loop.py` changed for items (d) and (f):
the agreement control, the selection rule, and an optional `source` field in a review row. `run_config.json` gains
`selection_rule`. Nothing has been drawn for the pilot, so the pilot and the other 90 tasks run on one harness.
The dry run ran on commit `37f2340`; a loop receipt sealed with `--dryrun-receipt` lists the files and the setting
that differ under `since_dryrun`.

### (a) Guide level, fixed for loop 1

A guide states: the goal, the defect with its evidence (what is wrong and how one sees it), the expected
behaviour, and the rules (what must not change). A guide does **not** name the lines to copy and does **not**
give the replacement text. The dry-run guides did both ("in SEARCH, copy the two lambda lines exactly as shown;
in REPLACE, write the two nested functions"): under such a guide a 9B model mostly transcribes, and the dry-run
rates say nothing about the loop. The rule of section 3 stays (a guide may not hold the solution; the runner
refuses a SEARCH/REPLACE block, a diff, a code fence over 5 lines); this item is narrower and is checked by the
frontier when it writes the inventory, not by the runner.

### (b) Style commands belong to the task's `checks`

When the repository has a linter or a formatter, the task's `checks` run it on the changed file (for example
`ruff check <file>`, `ruff format --check <file>`, `cargo fmt --check`). A draw that passes the tests but
breaks the style is then stopped by the gate `checks`, like any other failed check, and is not a junior
candidate. In the dry run one first draw passed every gate with a function body on the `def` line; only the
review saw it. `selfcheck` already requires every check to pass on the base tree, so a file that is not clean
before the change cannot carry such a check: the frontier then narrows the command or leaves it out, and says so
in the task's `pr_body`.

### (c) Designed failure on every task

Every pilot task and every loop task carries `acceptance.expect_base` and `acceptance.tool_probe`, so that
`selfcheck` proves that the acceptance check fails on the base tree for the designed reason and not for a missing
tool. The loop file is validated and frozen with `--strict`. `--strict` reports a task that has neither field; a
task that has only one of the two is not reported by the runner, so the frontier checks the inventory for both.

### (d) Loop supervisor, AMCP status events, remote reviews: default policies

A supervisor (`scripts/junior_loop_supervisor.py`, [OPERATIONS.md](OPERATIONS.md)) calls the runner's commands
when they are due, so that a loop can run for days and resume after a restart of the VM. It changes no definition
of this file:

- It runs mechanical steps only: `selfcheck`, `attempt`, `prs`, `collect`, `merge-reviewed`, `seal`. It never
  writes a review. It runs `merge-reviewed` only when `reviews_merge.jsonl` holds an `ok` row for the PR's head
  commit. It opens PRs only when the run's configuration says `prs: open`, which is the owner's word.
- Between the pilot and the other 90 tasks it waits for a recorded go (`ack pilot-go`). A kill criterion of
  section 9, exit code 2 or 4 of the runner, or an end it cannot explain stops it (`NEEDS_HUMAN`); it does not
  try again by itself.
- It publishes its state as signed AMCP events. They inform; they decide nothing.
- **Remote reviews are advisory by default.** Another AI coding agent (agy, a remote Claude Code session) may
  read a review request and publish a verdict. The verdict is recorded next to the control-center review, and a
  table says how often each reviewer agrees with it. The reviews that define success in section 4 are the
  control-center reviews, as before.
- **Optional, off by default, an owner decision:** `--accept-remote-after-hours N`. When the control-center
  review of an attempt is still missing after N hours, a remote `ok` or `defect` verdict from an allow-listed
  frontier reviewer becomes the attempt review, if every such remote verdict for that candidate says the same.
  Such a row carries `source: remote`; the receipt lists the tasks (`remote_reviews`), and the PR record and the
  PR body say it. If this option is used in loop 1, section 14 says so before the pilot. The same rules apply to a
  remote verdict as to a local review: it names the selected candidate, and its feedback holds no solution.
- **A merge review is never taken from AMCP.**

### (e) Merge policy

Unchanged (section 11, and "Merge policy" in [PLAN.md](PLAN.md)).

### (f) Agreement control (the agreement step of GWAYA)

In GWAYA a candidate is verified only when a second candidate agrees with it. In the dry run the rule "first
passing draw" selected, for one task, the worst of three passing draws: draw 1 differed, draws 2 and 3 were the
same and better. From loop 1 on:

1. **The control.** After the gates, with no model call, the draws of an attempt that passed every gate are
   grouped by their normalised result. For each file the task allows (every changed file is one of them), the
   content after the edit is put in a class: a Python file by its syntax tree without positions (formatting and
   comments do not matter; a docstring does), a Python file that does not parse and every other file by its text
   with line ends, trailing white space and runs of blank lines normalised. Two draws agree when every such file
   is in the same class.
2. **The selection rule.** This replaces "selection" in section 2 and "junior candidate" in section 4: the junior
   candidate is the **earliest draw of the largest agreement group** among the passing draws; between groups of
   the same size, the group whose earliest draw comes first. The rule is recorded as `agreement_then_first`, with
   the groups, and the selected draw carries a status: `AGREED` (its group holds at least two passing draws) or
   `SINGLE` (it passed alone, or every passing draw differs). A run started before this amendment keeps
   `first_passing`.
3. **Optional behavioural agreement.** A task may carry `agreement: {cmd, files, timeout_s}`: a differential
   command written by the frontier, hidden from the junior like the acceptance check. It runs in the sandbox once
   per pair of passing draws whose results differ as text, in the tree of the first one, with the tree of the
   second one as a copy at `.agreement_other/`. Exit 0 means that the two candidates behave the same on its
   inputs; the two draws are then in one group. `selfcheck` runs it on the base tree against itself (it must exit
   0) and refuses a task whose command is not an executable. Tasks without it use the classes of point 1 only.
4. **It is a control, not a gate.** It accepts no draw that failed a gate and rejects none that passed. The
   success definitions of section 4 and the two targets of section 5 are unchanged: every gate, then the frontier
   review. No judge score is used in loop 1 (unchanged).
5. **Where it is reported.** In the review file (a table of the groups), in every draw record, in the PR body, in
   the training export and in the sealed receipt. The receipt adds, as descriptions only: the number of selected
   candidates per status, and the rate of frontier reviews that say `ok` for `AGREED` and for `SINGLE`, each with
   its Wilson 95 % interval, per attempt and for the anchor set apart.

Limits, stated now. The three draws come from one model, so they are not independent: two draws can agree on the
same mistake, and `AGREED` is not "correct". The reviewer sees the status, so the `ok` rates per status are not a
blind measure. With about 100 selected candidates the intervals are wide; no conclusion on the control is drawn
from loop 1 alone. A Python class depends on the interpreter that parsed the file, so classes are compared within
one run only.

### (g) After loop 1 (owner, 25 December 2026)

Once the first 100 tasks are sealed:

1. the JEPA-X² judge is replayed on all stored draws, then calibrated and retrained on these real candidates
   (labels: the gates and the frontier verdicts; held-out by cluster; the anchor set is never used for training);
2. the generator is retrained by distillation of verified answers and of frontier corrections;
3. the complete GWAYA + JEPA-X² stack (generator, agreement control, calibrated judge) is prepared for loop 2,
   where a pre-registered rule may let `AGREED` candidates above the judge threshold skip a part of the frontier
   review, under a guard on the rate of false accepts.

Each of the three gets its own small pre-registration with modest thresholds, written before its data. Nothing
of this is part of loop 1, and loop 1 claims nothing about it. Detail: [TRAINING_PROTOCOL.md](TRAINING_PROTOCOL.md),
"After loop 1".

### Lines added to section 14 (to fill with the others, before the pilot)

| item | value |
|---|---|
| commit of the frozen checkout the launcher runs from | to fill |
| supervisor: `prs` for loop 1 (`ask`, `open` or `skip`) (owner) | to fill |
| supervisor: `--accept-remote-after-hours` (owner; default: not used) | to fill |

## Amendment 2, addendum (25 December 2026, about 08:50 UTC, before any pilot draw)

One more change of the harness, in the same pull request as Amendment 2, after a note from the session that wrote
the cross-repository tasks. `run_junior_pr_loop.py`: every sandbox copy now gives the time of the copy to the files
a candidate may change and to the file the mutant changes. Reason: a copy keeps file times; the cached worktree
keeps the time of its checkout for every file no candidate touched; the Cargo target directory is shared by the
copies of one repository. A build that goes by file times could then test a tree with the binary of another tree.
The Rust tasks worked around it with a first check that touches the changed file. No definition, gate, rule or
setting of this file changes.

The harness fingerprint therefore differs once more from commit `bb9adfb`. The cross-repository validation run of
Amendment 3 (its own file, `PREREG_LOOP1_AMENDMENT_3.md`, with `loop1_sets.json`) runs on commit `3be8d96`, that is
on the harness of Amendment 2 without this change; it is outside the 100. The loop file is not frozen yet, so the
pilot and the other 90 tasks run on one harness: the one of the commit the loop is frozen from.

Left open, on purpose. The feedback rule of section 2 ("no line of a hidden acceptance file") also refuses a
common idiom that a hidden file shares with visible code, for example `with pytest.raises(ValueError):`. Relaxing
it changes a frozen setting and needs its own amendment; a proposal is in [OPERATIONS.md](OPERATIONS.md),
"Open points". Until then a reviewer describes the idiom instead of quoting it.
