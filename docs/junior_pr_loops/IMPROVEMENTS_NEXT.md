# What loops 1 and 2 taught, and what to try next (v1.0.0, 26 December 2026)

Each lesson below has the evidence it rests on (files of the runs and of the control center, counted on
26 December 2026, about 21:00 UTC), what v1.0.0 already changes, and a proposed next fix or experiment. Loop 1 is
sealed (100 counted tasks: 44 direct, 17 after correction, 39 frontier patches; 76 of 100 PRs merged at the time
of writing). Loop 2 was in its pilot (10 tasks; 6 direct after attempt 1, 4 waiting for attempt 2). Nothing below
is a result of loop 2: its numbers are partial.

Repository labels: HM HiveMind, LM LeanMaster, ONC Oncology, QC QuantumComputing, RS rusty-SUNDIALS.

## 1. False alarms of kill criterion 4

**Evidence.** Two `STOP_MERGING` of loop 1 were not caused by the loop. (a) HM-M13 (a renamed loop variable): one
concurrency soak test of 7,976 failed on its merge commit and passed when the same job was re-run on the same
commit. (b) QC-M10: the failing check was a scheduled QC workflow that had failed on every run
since the day before, because a repository setting forbids Actions to open PRs. `collect` reads every merged PR
again at each pass, so the QC stop came back: the stand-alone lifter recorded 17 lifts of the same stop in 3.5 hours.

**In v1.0.0.** `collect --kill4-preexisting` (a check that also failed on the merge commit's first parent is
recorded as pre-existing) and `--kill4-rerun` (one re-run of the failed jobs before STOP, owner decision (e) of
PREREG_LOOP2); the owner policy's `known_failures` with `known-failure-stop` for a scheduled workflow that never ran
on the parent. All off by default (OPERATIONS.md section 12).

**Next.** Read a stop once per merge commit: record the verdict on the PR record and do not write the same
`STOP_MERGING` again for a failure that the owner already covered with `kill-override`. Pre-register, before loop 3,
which of the three rules are on.

## 2. Repositories that require up-to-date branches

**Evidence.** RS requires branches to be up to date. Every merge put the other RS loop PRs behind; on 26 December
the stand-alone updater made 4 branch updates and 5 carry-overs of an `ok` merge row, and refused one carry-over
because the change differed. At the time of writing, 5 RS PRs showed a head moved after the loop's push.

**In v1.0.0.** The supervisor plans the runner's `update-branch` (setting `strict_update_repos`): one update at a
time and the carry-over only when the changed lines equal those at the reviewed head, file by file. The live tool's
diff comparison dropped lines that start with `---` or `+++`; the new one does not.

**Next.** Order merges of a strict repository by the age of their `ok` row, and measure the time from `ok` to
merge per repository; if it stays above an hour, ask the owner whether the loop's PRs may be merged through a merge
queue instead.

## 3. macOS runners

**Evidence.** The RS default branch had a `Build and Test (macos-latest)` check stopped by GitHub's infrastructure
(no runner) after 3 loop merges (RS-M01, RS-M03, RS-M05, `STATUS.md` of loop 1). Each blocked the next RS merge
until someone re-ran it by hand; the supervisor only suggests `gh run rerun`.

**Next.** Let `collect` re-run an `infra` job of the default branch once, by the same rule as kill criterion 4
(one re-run, recorded), behind a setting. Count the hours lost per repository to `infra` checks in the receipt.

## 4. Repositories whose loop PRs get no CI

**Evidence.** QC runs no CI for the paths the loop touches. `merge-reviewed` refused those PRs
(`ci_has_reported_no_check_yet`); 18 PRs were merged by a hand script (16 QC, 1 LM, 1 ONC). That script did not
read `STOP_MERGING` at first: 12 PRs were merged by hand while a stop was in force (the control center's own fault,
written in the loop-1 notes, then fixed).

**In v1.0.0.** The owner policy's `no_ci_repos` with `merge-reviewed --owner-policy` (30-minute grace, passing
sandbox gates, `ok` row); `hand-merge-no-ci` refuses while `STOP_MERGING` exists and reads it before every merge.

**Next.** Ask the owner to add a minimal CI to QC for the loop's paths (the loop's own checks), and drop the
`no_ci_repos` entry afterwards.

## 5. Few-shot cap

**Evidence.** Loop 2's frozen few-shot file has 48 rows: 32 maintenance, 12 tests, 4 improvements. Its guides are
longer than `FEWSHOT_MAX_GUIDE_CHARS = 1500` in 7 maintenance rows and in **every** tests and improvement row
(tests 1,801 to 2,541 characters). So the switch `fewshot` gave no example at all to tests and improvement tasks.
The answer cap (2,400) also leaves out 5 tests rows and 1 improvement row.

**In v1.0.0.** Switch `fewshot_guide_cut` (a long guide is shown cut at the cap, with a mark).

**Next.** A paired comparison on the anchor set: the same tasks with `fewshot_guide_cut` on and off, same seeds,
the anchor gain as in PREREG_LOOP2 section 7. Only then decide whether it goes into loop 3's switches.

## 6. Mechanical self-repair, still untested live

**Evidence.** Loop 2 runs with `self_repair` (up to 3 mechanical attempts). In its pilot, the repair decision ran
for all 10 tasks and found **no** repair due: 6 tasks had a passing draw, and the 4 others failed only on the hidden
acceptance check, which repair may not show (`repairs/*.json` of loop 2). So the repair rounds themselves have not
run on a real task yet.

**Next.** Count repair rounds in loop 2's receipt; if they stay near zero, test repair on purpose before loop 3: a
small set of tasks whose failure is on a visible gate (lint, format, a visible test), run with and without repair.

## 7. Visible checks that miss mechanical faults

**Evidence.** The 4 failing pilot tasks of loop 2 failed on the hidden acceptance check with messages such as
`FAIL[lint]` (a lint rule still reported), `FAIL[doc]` (a doc comment missing) and `FAIL[own-test]` (the new test
file has no passing test). Those are mechanical faults that a visible check could have shown, and repair could then
have fixed without the frontier.

**Next.** When writing a task, move every mechanical part of the acceptance (lint, format, doc comment present,
"the new test runs") into a visible check, and keep hidden only what judges the behaviour. Add a `selfcheck` warning
for an acceptance message tag that names a mechanical rule.

## 8. False descriptions found only at the merge review

**Evidence.** Loop 1 ended at 19 false descriptions of 99 reviewed candidates (19.2 %, kill line above 20 %). Two
of them (LM-T04, RS-M03) were found only at the merge review, by the night reviewer, after the attempt review had
judged the description true; attempt rows are append-only, so the run's own records still count them as true.

**Next.** Make the attempt review read the PR text the loop will publish (title, body), not only the draw's
rationale; and let the receipt take a later merge-review finding into the false-description count (a correction
row, never an edit of the attempt row).

## 9. The parked-session problem and the night reviewer

**Evidence.** Nine night-reviewer sessions ran on 26 December (total cost 14.64 USD, from 0.53 to 3.45 USD per
session; one ended with an API error); the 8 recorded launches reached the 24-hour cap at 13:47 UTC. Several
sessions had 1 or 2 items. After the cap was reached, merge reviews of loop 1 waited from 15:47 UTC until the end of
the evening (up to 15 PRs at a time): the cap counts sessions, not work, and the control-center session was parked meanwhile.

**In v1.0.0.** The night reviewer is a tested library with the same limits as options (`--max-per-day`,
`--max-per-key`, `--wait-minutes`), and kill criterion 3 stops merging by default.

**Next.** Launch on the amount of work, not only on the time waited: wait until N items (for example 5) or 2 hours,
whichever comes first, and give the cap in items per day. Report in `STATUS.md` when the cap holds work back.

## 10. Judge rescoring and calibration

**Evidence.** The JEPA-X² judge ranks candidates only; it was calibrated on benchmark near-misses, not on loop
candidates (TRAINING_PROTOCOL.md section 2). The replay and calibration on loop-1 draws (LOOP2_PROPOSAL.md, step E1)
has no result in this repository yet. Meanwhile the agreement control of loop 1 recorded 53 `AGREED` and 59 `SINGLE`
selected candidates.

**Next.** Run step E1 on the sealed loop-1 draws (AUROC with a bootstrap interval, shuffled-label control, inside
the `AGREED` and `SINGLE` groups) before any judge training, and keep the judge for ranking only until it is MET.

## 11. Generator LoRA after loops 1 and 2

**Evidence.** Loop 1 gives at most 61 junior-written accepted answers (44 direct, 17 corrected) and 39 frontier
patches, before the held-out split by cluster; loop 2 adds at most 50 counted tasks. The owner kept loop 2 without
generator training (LOOP2_PROPOSAL.md, E2).

**Next.** One LoRA run on loops 1 and 2 together, after loop 2 is sealed, with the anchor set as the primary
measure (PREREG_LOOP2 section 7) and a no-training control on the same anchor run; nothing promoted without a gain
whose interval excludes zero.

## 12. WSP-0: negative

**Evidence.** WSP0_REPORT_2026-12-26.md: only 11 of 528 loop-1 junior draws failed on a "blocker" that a weight
edit could plausibly remove (repetition loop, run-on to the token cap, missing edit format). A perfect edit would
gain less than one point of draws; most failures are conventions, policy or skill.

**Next.** No weight-space programming in the loop. Keep the cheap controls that need no weight change (repetition
penalty, a stop at the token cap, constrained edit format) as candidate switches, each measured on the anchor set.
