# Pre-registration of loop 2 (guided junior PR loop): DRAFT

Written on 25 December 2026, while loop 1 runs, from [LOOP2_PROPOSAL.md](LOOP2_PROPOSAL.md) and the owner's order of
25 December 2026 (about 22:05 UTC: formatter and auto-fix tools on for loop 2). **This is a draft.** It is frozen
by its own commit only after loop 1 is sealed, after the 10-task check of section 6, and after the lines of section 12
are filled. Until then it may change; after that, a change is a dated amendment at the end, as for loop 1.
Loop 1 is not affected by anything here: [PREREG_LOOP1.md](PREREG_LOOP1.md) and its amendments stay its rules.

## 1. Question

With the harness of loop 2 (section 2) and the same frontier guide and fixed acceptance checks as in loop 1, how many
of 100 new simple tasks on the same 5 public repositories does the open-weight junior solve:

- directly (first attempt), and
- after correction (a mechanical repair or one written correction by the frontier),

and how does its direct rate on the **same 20 anchor tasks as loop 1** change?

## 2. Harness and frozen settings

Everything of section 2 of `PREREG_LOOP1.md` holds (model `qwen3.5:9b`, temperatures 0.2 then 0.7, seed base
20261224, answer limit 2048, context 8192, the prompt budget, the feedback rule, the diff policy), except what the
switches change. The switches are frozen with the task file (`freeze --switches`), see
[IMPLEMENTATION_PLAN_LOOP2.md](IMPLEMENTATION_PLAN_LOOP2.md); for loop 2 they are those of
[loop2_switches.json](loop2_switches.json), unless the check of section 6 says otherwise:

| switch | value for loop 2 | what it changes |
|---|---|---|
| `prompt_heuristics` | on | a final checklist and the conventions of the task's languages, at the end of every prompt |
| `test_skeleton` | on | a tests task with a new test file gets a skeleton made from a test file of the same folder |
| `fewshot` | on | one accepted answer of the same repository and category, from loop 1's training export (frozen with the run) |
| `draws_by_category` | maintenance 3, tests 5, improvements 5 | candidates per attempt |
| `think_for` | none | (measured apart, if at all) |
| `strict_blocks` | on | a block without its own `FILE:` line is attached or refused, never dropped |
| `lint_new_files` | on | a lint allow-list applies to the files of the base tree only |
| `doc_check` | warn | selfcheck warns when a guide asks for a doc comment the acceptance does not test |
| `post_edit_tools` | ruff fix (F401, F841, I001), ruff format, cargo fmt | deterministic tools after the edit, before the gates |
| `self_repair` | 3 mechanical attempts, 5 attempts in all, 1 draw each | attempts 2 to 4 on the output of the visible gates |

The system prompt is the one of loop 1. Seeds: attempt n of a task uses `20261224 + 100 × (n − 1) + candidate`.

## 3. Tasks

One JSONL file, frozen by `freeze --strict --switches` before any junior call, written by the frontier (an
inventory written separately, then `draw-sets`):

- **100 new main tasks**, 20 per repository, 10 of them the pilot (2 per repository), as in loop 1. The mix is the
  owner's (to fill in section 12).
- **The same 20 anchor tasks as loop 1**, unchanged, so that their content hashes are the same (`anchor_gain` pairs
  them by hash). No loop-1 anchor is ever an example or a training row.
- **10 new reserve tasks**, 2 per repository: loop 1's reserve tasks are used by the check of section 6, so they are
  no longer fresh.

A guide follows Amendment 2 (a) of loop 1 (goal, defect and evidence, expected behaviour, rules; no lines to copy and
no replacement text). Style commands stay in the task's `checks`.

## 4. Definitions

A draw goes through the gates of loop 1 (parse, apply, policy, public, scope, checks, acceptance, mutation). With
`post_edit_tools`, the tools run after apply and before the other gates; the draw is gated on the tool-fixed edit
(this decides), and on the model's own edit too (recorded as `raw`).

Attempts of one task: attempt 1 (K draws); when no draw passed every gate and the furthest draw stopped at a gate
whose output the junior may see (`parse`, `apply`, `policy`, `scope`, `checks`), up to 3 mechanical attempts (2 to
4, one draw each, with that output and no reviewer; two attempts in a row with the same output end them); then the
frontier review; then, if the review says `defect`, one attempt with the frontier's written feedback (at most attempt
5, K draws). A draw that stopped at the hidden acceptance check or at the mutation goes to the review with no
mechanical attempt. An anchor task has attempt 1 only.

- **Direct success**: a candidate of attempt 1 passed every gate and the review is `ok`.
- **Success after correction**: not direct; a candidate of a later attempt passed every gate and its review is
  `ok`. It is `corrected` with `corrected_by: mechanical` (a mechanical attempt, no reviewer feedback) or
  `corrected_by: frontier` (after the frontier's feedback).
- **Frontier** and **failed**: as in loop 1.

## 5. Targets (unchanged)

| target | value |
|---|---|
| direct rate | **≥ 10 %** |
| rate after correction (direct + both kinds of corrected, cumulative) | **≥ 20 %** |

Judged on the 100 counted tasks, with the Wilson 95 % interval, as in section 5 of loop 1.

**Reported next to them, with no target:** success after mechanical repair only; success after the frontier's
feedback; per attempt (1 to 5) the draws, the passing draws and the model seconds; why the repairs stopped; and
**"junior alone" against "junior + tools"**: draws passing every gate without and with the tools, and the direct
successes whose reviewed candidate also passed without the tools. A success that needed the tools is a success of
"junior + tools", and the report says so.

## 6. The 10-task check before loop 2

Run **before** the loop-2 inventory is frozen, after loop 1 is sealed.

- **Tasks:** the 10 reserve tasks of loop 1 (`RS-M13`, `RS-T10`, `QC-M01`, `QC-T10`, `ONC-M11`, `ONC-M14`, `LM-M03`,
  `LM-M08`, `HM-I04`, `HM-M02`): frozen and validated, never run, never used for training. Each arm freezes these 10
  rows **without their `set` key** (so they are main tasks) and with `--shape free`: a run of reserve rows counts no
  task (`counted_tasks` counts the main set), and the runner of arm 0 cannot be changed. The two arms use the same
  file.
- **Arm 0:** the loop-1 harness at commit `171fbb13`, frozen without switches (the settings of loop 1).
- **Arm 1:** this harness with [loop2_switches.json](loop2_switches.json); its few-shot file is loop 1's training
  export. No example comes from a task's own cluster (the rule of `choose_fewshot`), so a loop-1 task that shares a
  cluster with one of the 10 is never shown for it.
- **Same** model and digest, same seed base, same hard limits, the same review rubric. Each arm in its own run
  directory. Both arms go the whole path (attempt 1, the mechanical attempts for arm 1, the review, the feedback
  attempt, the second review).
- **Blind review:** for each task and arm the coordinating session writes one file under a random name, with the
  guide, the selected candidate's title and description and its final diff only (the table of draws, the agreement
  groups, the earlier attempts and the tools' records are left out: their size or their content gives the arm away);
  the reviewer writes the rows against those names, and the session maps them back. The reviewer is not told which
  arm a file comes from. A task with no candidate in one arm is reviewed as such in that arm only.
- **Reported per arm:** direct success after review, success after mechanical repair, after the frontier's feedback,
  false descriptions, model seconds (the sum over the draws) with the lease seconds beside them, and for arm 1 "junior
  alone" against "junior + tools".
- **Decision rule, fixed now (modest):** loop 2 uses arm 1 if arm 1 has **at least as many direct successes after
  review** as arm 0, **no more false descriptions**, and **at most twice the model seconds** of arm 0 (the lease
  seconds, which also count the loads of the model, are reported and decide nothing). Otherwise loop 2 uses arm 0
  (the harness of loop 1 with no switch), unless the owner names switches to drop, in an amendment written before the
  loop-2 file is frozen.
- With 10 tasks nothing is proven: one task is 10 points. The check only chooses the harness of loop 2.
- **PRs:** only the successes of arm 1 are opened as PRs (loop label, the owner's merge policy). Arm 0 is recorded
  only.

## 7. Anchor set: the primary measure of the gain

The 20 anchor tasks of loop 1 run at the end of loop 2: attempt 1 only, K by category, the same switches as the loop,
no mechanical attempt, no feedback round, no PR, never exported for training. The primary measure is the paired
difference of the direct rate between the sealed receipts of loop 1 and loop 2 (`gain`): threshold **+5 points**
(one task of 20), with the table won / lost / tied and an exact sign test, never called significant on one pair of
loops. The secondary measure is the direct rate on the fresh tasks.

What the gain measures, said now: the generator is **not retrained** between loops 1 and 2, so a gain on the anchors
is a gain of the harness (prompt, draws, tools, few-shot), not of the model. The direct rate of the anchors "junior
alone" (without the tools) is reported next to it.

## 8. Controls

Those of section 8 of loop 1, plus:

1. **Loop 1 unchanged.** A test holds the prompts, the system prompt and the `run_config.json` dictionary of a run
   frozen without switches to their values before this work.
2. **Hidden output never reaches the junior.** A mechanical attempt gets only the output of the allow-listed gates;
   a text that holds a line of a hidden file is withheld (tested on the prompts themselves).
3. **Tools never rewrite untouched code.** A tool runs on an existing file only when its base version is clean for
   that tool; only the changed files are copied back; ruff's unsafe fixes are not used.
4. **Few-shot hygiene.** An example is never an anchor or reserve task, never a task of their clusters, never the
   task itself, and never holds a line of a hidden file of the task.
5. **Every attempt is kept**, with its prompt, its draws, the gates, tokens and seconds, and the decision that
   ended the mechanical attempts (`repairs/<task>.json`).

## 9. Kill criteria

Unchanged: section 9 of `PREREG_LOOP1.md` (with Amendment 5 (a): a check that GitHub stopped itself is not a failed
check).

## 10. GPU and operations

As in loop 1 (lease, VRAM floor 4,300 MiB, PAUSE file, hard stops, the supervisor). The mechanical attempts run in
the same runner command as attempt 1 (the supervisor shows them as the step `repair-1-<set>` when only they are left),
with no frontier wait between them; the review comes after them. The GPU budget of loop 2 is the owner's (section
12); the check of section 6 gives its first estimate.

## 11. What is NOT claimed

Everything of section 12 of loop 1, and:

- not that the model improved: no retraining between loops 1 and 2;
- not that a "junior + tools" success is a success of the model alone (both are reported);
- not that the mechanical attempts help on hidden checks: they never see them.

The **generator** is not trained for loop 2. A LoRA distillation is planned after loops 1 and 2, with its own
pre-registration (anchor and reserve sets held out, threshold +5 points of direct success on the anchors). The judge
(JEPA-X²) is replayed and calibrated on loop 1's stored draws first (Amendment 2 (g) of loop 1); it orders passing
draws only, if it is used at all.

## 12. To fill in before the freeze

| item | value |
|---|---|
| loop 1 sealed: receipt sha256 | to fill |
| the 10-task check: run directories, results per arm, decision | to fill |
| harness commit and fingerprint at the freeze (`tasks.lock.json`) | to fill |
| sha256 of the switch file and of the few-shot file (`switches_sha256`, `fewshot.sha256` of the lock) | to fill |
| the inventory of 100 new tasks: sha256, mix (owner) | to fill |
| sha256 of the frozen loop-2 task file | to fill |
| digest of `qwen3.5:9b` (the same as loop 1, or an amendment) | to fill |
| GPU budget and hours (owner) | to fill |
| supervisor: `prs` (`ask`, `open` or `skip`) and remote reviews (owner) | to fill |

## 13. Owner decisions of 26 December 2026 (before the freeze)

The owner, on 26 December 2026 at about 15:45 UTC, after the results of loop 1 (44 direct successes, 17 after
correction, 39 frontier patches out of 100; false descriptions 19 of 99, which the owner judged good):
"optimise pour réduire le temps avec un peu moins de PRs comme on a des bons résultats. L'objectif est de 20 % en
mode open weights autonome". These decisions change the draft above; the text above is kept as it was written.

| # | Decision | Replaces |
|---|---|---|
| a | **50 counted tasks**, not 100: in each repository the 2 pilot tasks and the 8 other main tasks with the smallest sha256 of `"20261226-loop2-cut"`, a NUL byte and the task id. 25 maintenance, 16 tests, 9 improvements. The 50 other written tasks are not run (a pool for a later loop). The 10 reserve tasks are not run. The 20 anchor tasks of loop 1 run as in section 7. | the 100 tasks of sections 1 and 3 |
| b | **Primary target (owner): at least 20 % of the 50 tasks solved in autonomous open-weight mode**: a task counts when a candidate written by the junior, with no feedback from the frontier (attempt 1, or a mechanical repair round of section 2), passes every gate and the frontier's review. Wilson 95 % interval. The targets of section 5 and the anchor measure of section 7 are still reported. | none (new) |
| c | **No 10-task check** (section 6 is not run): loop 2 runs with every switch of `loop2_switches.json`. The pilot (10 tasks) checks the harness: a defect there is fixed and written as an amendment before the other tasks run. | section 6 |
| d | **No escalation patches**: a task that fails twice is reported as failed; `ack escalation-closed` is given as soon as the main set is finished. Fewer PRs to merge. | the optional frontier patches |
| e | **A failed check of the default branch after a loop merge is re-run once on the same commit before kill criterion 4 is read**. If the re-run passes, the failure is recorded as flaky and merging goes on; if it fails again, criterion 4 applies unchanged (stop, revert PR, report). Lesson of 26 December: a concurrency soak test of HiveMind failed once on a merge commit and passed on the re-run. | the reading of criterion 4 in section 9 |

Expected cost: about half the GPU time and half the PRs of loop 1.
