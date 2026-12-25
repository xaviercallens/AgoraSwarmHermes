# Guided junior PR loops: the plan

Owner order of 24 December 2026. Status of this page: plan. Nothing has been run.
No junior call, no GPU, no PR on a target repository.

## The goal

Ten loops of 100 simple PRs on 5 recent public repositories.
The repositories match the four specialisations: Lean, Rust, bio and quantum.
The work goes from maintenance, to tests, to improvements.

The **junior** does the work. It is the open-weight pair: the GWAYA generator
(`qwen3.5:9b` on the local Ollama) and the JEPA-X² judge.
The **frontier** (a Claude Code session) guides, then verifies and corrects.

Targets for one loop:

- **10 %** of the tasks succeed directly;
- **20 %** succeed after one correction (this count includes the direct ones).

After each loop the junior is retrained on what the loop produced.
The gain is then measured against a threshold of **5 points**. Then a new loop starts.
After loop 1 (owner, 25 Dec 2026): the judge is replayed and calibrated on the stored draws, the generator is distilled, and the full GWAYA + JEPA-X² stack is prepared for loop 2 ([TRAINING_PROTOCOL.md](TRAINING_PROTOCOL.md), section 5).

## Why "guided"

The unguided night of 21 December gave 3 one-line README PRs.
All three descriptions were false (`docs/ow_autonomy/EVAL_2026-12-21.md`).
The model chose its own task, and nothing checked what it claimed.

So in this plan the frontier chooses the task and writes, before the run:

- a **guide**: what to change and why;
- the **files** the junior may change (a small scope);
- the repository's own **checks**;
- an **acceptance check** for this task. The junior does not see it, unless the task says so.

The junior still only writes text. The runner does everything else.

## Roles

| who | does | never does |
|---|---|---|
| owner | chooses the 5 repositories, the pace, the merge policy; reads the receipts; merges everything that is not a loop PR | |
| frontier (Claude Code) | writes the task file; reviews every selected candidate; writes feedback (no code); writes a patch when the junior failed twice; may merge a loop PR under the conditions below | edit a junior candidate; change the task file after the freeze |
| junior generator (`qwen3.5:9b`) | writes SEARCH/REPLACE blocks, a title and a rationale | run a shell, git or gh; see the hidden acceptance check |
| junior judge (JEPA-X²) | gives a score per candidate, used for ranking only | accept or reject a candidate |
| runner (`scripts/run_junior_pr_loop.py`) | builds the diff, runs the gates, keeps every draw, opens PRs with `--open-prs`, writes the receipts | call a frontier model; merge (only `merge-reviewed` merges, and only on request) |

## One task, step by step

1. **Attempt 1 (direct).** The junior answers 3 times (K = 3). Each answer goes through the gates:
   parse → apply → diff policy → public-text check → scope → repository checks → acceptance
   → mutation (tests tasks only). Every answer is kept, with the gate that stopped it.
   **Agreement control** (owner, 25 Dec 2026; the agreement step of GWAYA): the answers that passed every gate
   are grouped by their normalised result, and the junior's candidate is the earliest answer of the largest
   group, marked `AGREED` or `SINGLE`. It is a control: it accepts and rejects nothing
   ([PREREG_LOOP1.md](PREREG_LOOP1.md), Amendment 2 (f)).
2. **Review.** The runner stops. It writes one review file per task.
   The frontier writes `ok` or `defect` with feedback. Rubric: [REVIEW_RUBRIC.md](REVIEW_RUBRIC.md).
   **Direct success** = every gate passed and the review is `ok`.
3. **Attempt 2 (after correction).** For a failed or defective task, the junior gets one more round.
   The prompt now holds the reviewer's feedback. The feedback may not hold the solution:
   the runner refuses a SEARCH/REPLACE block, a diff, or a code fence longer than 5 lines.
   **Success after correction** = every gate passed and the second review is `ok`.
4. **Escalation.** What is left is marked `frontier`. The frontier may write a patch.
   The patch goes through the same gates. It is never counted as a junior success.
5. **PR.** Only with `--open-prs`, and only for a task that passed the gates and the review.
   The PR body says who produced the change: junior direct, junior after one correction, or frontier.

The reviewer cannot edit a junior candidate. A PR is built from the stored diff of the candidate.
The runner checks that the staged diff is the same, byte for byte. Otherwise it stops and flags it.

## The three phases

Maintenance first, then tests, then improvements. The mix moves over the ten loops.
This is a proposal. The owner sets the mix of each loop before its freeze.

| loops | maintenance | tests | improvements |
|---|---|---|---|
| 1 to 3 | 70 | 20 | 10 |
| 4 to 6 | 30 | 50 | 20 |
| 7 to 10 | 20 | 30 | 50 |

- **Maintenance**: a typo, a broken link, a stale sentence, a wrong example, a missing docstring.
- **Tests**: one new unit test for a function that has none. The test must fail on a seeded mutant.
- **Improvements**: a clearer error message, a type hint, a small and obvious bug.

Because the mix changes, the rate on fresh tasks is not comparable from loop to loop.
The gain is therefore measured on the **anchor set**: the same 20 tasks at the end of every loop.

A task must fit the fixed diff policy (`validate_diff`, unchanged): no CI file, no dependency or
toolchain file, no secret, no data or binary file, at most 100 changed lines and 5 files.
A dependency bump is not a task for this loop.

## The repositories are a parameter

The task file names the repository and the base commit of every task.
The runner has no list of repositories. The owner chooses 5 public ones before loop 1.
A proposal can come from `scripts/run_ow_autonomy_wave.py freeze` (the 5 most recently pushed).

Every target repository is public. Nothing the runner writes into a PR may hold a VM path, a home
path, a secret, an e-mail address or a private repository name. The runner redacts tool output,
then checks the title, the body and the commit message again, and refuses the PR on any hit.
Commits are made with an empty e-mail field.

Lean and Rust tasks need a prepared build (Mathlib cache, crates). The task lists `prepare`
commands. They run once on the base tree, with network, before the sandbox is used.
This path is tested with a toy command only. No real Lean or Rust build has gone through it yet.

## Order of loop 1: dry run, then pilot, then the other 90

Owner instruction of 24 December 2026, about 16:20 UTC, relayed by the coordinating session:
a dry run of 5 simple PR tasks on a single specialisation comes before the loop.

1. **Dry run**: 5 tasks, one repository, one specialisation. The coordinating session chose bio
   (the Oncology-Epigenetics repository). It has its own task file and its own run directory.
   It takes the same full path as a real run: the model on the T4 under the lease, every gate,
   the review stop, one correction round, the export. Its PRs are **drafts** with the labels
   `agora:junior-loop` and `agora:junior-dryrun`.
   It only validates the harness on the easiest ground. Its results are reported apart and are
   **never counted in the 100**. Its tasks are not anchors and not pilot tasks.
   Nothing from the dry run is merged before the report to the owner:
   `merge-reviewed` refuses a dry-run PR unless `--include-dryrun` is given.
2. **Pilot**: 10 tasks of the loop file, 2 per repository.
3. **The other 90 tasks**, then the anchor set.

If the harness changes after the dry run, the change is written down before the pilot: which files,
which settings, and why. `report --dryrun-receipt` lists the files and settings that differ.
The harness fixes after the cross-repository validation run (edit rules, create rule, private names inside public
names; loop 1 is frozen from the commit that holds them) are in [PREREG_LOOP1_AMENDMENT_4.md](PREREG_LOOP1_AMENDMENT_4.md).

## One loop, step by step

| step | command | who | GPU |
|---|---|---|---|
| dry run of 5 tasks, in its own run directory | `freeze --shape dryrun`, then the steps below | frontier, junior | yes |
| inventory of about 130 tasks | (by hand, into a JSONL file) | frontier | no |
| draw the anchor, reserve and pilot sets | `draw-sets --seed 20261224` | runner | no |
| freeze the task file (sha256) | `freeze` | runner | no |
| prepared builds | `prepare` | runner | no |
| check every task on the base tree | `selfcheck` | runner | no |
| pilot: 10 tasks, attempt 1 | `attempt --attempt 1 --only pilot` | runner + junior | yes |
| review, attempt 2, review | | frontier, junior | yes |
| the other 90 tasks, same steps | `attempt ... --only main` | | yes |
| frontier patches for what is left | `frontier --patches DIR` | frontier, runner | no |
| PRs | `prs --open-prs` | runner | no |
| anchor set, attempt 1, review | `attempt --attempt 1 --only anchor` | junior, frontier | yes |
| receipt | `seal --export-training` | runner | no |
| retraining | see [TRAINING_PROTOCOL.md](TRAINING_PROTOCOL.md) | separate jobs | yes |

The GPU lease is held only while the model answers. The gates run on CPU after the model is unloaded.
All commands and options: [README.md](README.md).

## PR flow

- Branch `agora/junior/L<loop>-<task id>`, label `agora:junior-loop` (created if missing).
- At most 100 PRs per loop, 20 per repository, and 10 open at the same time per repository
  (`--max-loop-prs`, `--max-per-repo`, `--max-open`).
- The runner never pushes to a branch that already exists. It never pushes to the default branch.
- The anchor set never gets a PR.
- A dry-run task gets a draft PR only (`prs --open-prs --draft`), with the extra label `agora:junior-dryrun`.
- Commands that open PRs never merge.

## Merge policy

Relayed by the coordinating session on 24 December 2026, about 14:40 UTC:

> Owner, 24 Dec 2026: the frontier may merge loop PRs when CI is green and its review is ok.
> Scope: loop PRs only. Every other PR still needs the owner.

The default stays: the runner never merges. One explicit command does it, for the frontier session:
`scripts/run_junior_pr_loop.py merge-reviewed --loop N [--dry-run]`.

It merges a PR only when **all** of this holds:

1. the PR carries the label `agora:junior-loop`;
2. its head branch is `agora/junior/L<loop>-<task>`, created by this loop and recorded with its head commit;
3. the frontier wrote a merge review `ok` for that task and that commit, **after** the last commit of the PR
   (`reviews_merge.jsonl`);
4. every CI check of the PR has finished and none failed, with at least one success.
   A repository with no CI at all is merged on the recorded sandbox checks and acceptance, and the log says so.
   A check that GitHub ended without judging the change (`cancelled`, `startup_failure`, `stale`, `timed_out`
   before any step, or annotated "not acquired by Runner") is `infra`: no merge on it (`ci_infra`), no kill flag;
   `collect` records a suggested `gh run rerun <run> --failed`, and nothing runs it;
5. the PR head is still the recorded commit (`gh pr merge --match-head-commit`), or every commit after it is a merge
   of a commit of the base branch (GitHub's "Update branch"), the diff against the base is the diff the loop pushed,
   and the merge review of item 3 is for the new head. The log row then says `updated_from_base: true`;
6. the PR is not a draft and GitHub reports it mergeable;
7. the loop still counts the task as a success of the kind written in the PR;
8. the default branch's own CI is not failing, not running and not stopped by GitHub infrastructure.

It uses a merge method the repository allows (squash if allowed, else merge commit, else rebase).
It never uses `--admin` or `--auto`. It never force-pushes.
It deletes nothing, except its own merged branch when `--delete-merged-branch` is given.
It respects `~/ops/PAUSE`. It makes at most `--max-merges` merges per call (default 5), and one per
repository per call: the next one waits for the default branch's CI.
Every merge and every refusal, with its reasons, goes into `merges.jsonl` (each row holds the hash of the row before).

A PR of the dry run is refused in every case, unless `--include-dryrun` is given.

Two choices made here, for the owner to confirm:

- A PR **written by the frontier** is not merged by the frontier's own review. It waits for the owner.
  `--include-frontier-patches` lifts this.
- PRs of a loop are opened **ready for review**, because a draft cannot be merged. `prs --draft` opens
  drafts instead. The dry run opens drafts only.

## What the owner decides

- the 5 repositories of loop 1, and whether they change between loops;
- the pace: how many GPU hours per day or night, and when;
- the mix of categories per loop (the table above is a proposal);
- whether the frontier may also merge frontier-written loop PRs;
- whether a retrained model is used for the next loop when the gain is under the threshold;
- when to stop.

## Stop conditions

See [PREREG_LOOP1.md](PREREG_LOOP1.md), "Kill criteria". In short: a loop PR that breaks a target
repository's checks, a policy bypass, more than 20 % false descriptions, or a merged loop PR that
breaks a default branch. Each one means: stop, report, wait for the owner.

`touch ~/ops/PAUSE` stops the runner before the next model call, gate, PR or merge.

## What this plan does not claim

- That the junior can do this. Loop 1 measures it. A negative result is kept and published.
- That a PR that passed the gates and one review is worth merging. Merge value is the owner's call.
- That the retraining will help. Each training step has its own pre-registration.
