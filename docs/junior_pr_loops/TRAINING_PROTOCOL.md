# Training protocol between two loops

Status: protocol. No training has been run. Each step below needs its own small pre-registration,
its own PR with a `t4_job` contract, and its own GPU slot. Nothing here is started by the loop runner.

The owner's order: after each 100 tasks, retrain (distillation, self-improvement, the
reinforcement-learning principle), measure the gain against a threshold of 5 points, start a new loop.

## 1. The data: `--export-training`

`scripts/run_junior_pr_loop.py seal --export-training` (or `export-training`) writes
`training_export/train.jsonl`, `heldout.jsonl` and `manifest.json`.

One row = (task prompt, candidate, label, source):

| `label_kind` | `source` | `label` | what it is |
|---|---|---|---|
| `junior_success` | junior | 1 | a junior candidate that passed every gate and whose review is `ok` |
| `junior_failure` | junior | 0 | a junior draw that failed; `failed_gate` names the gate, or `review` |
| `frontier_final` | frontier | 1 | the frontier's final patch for a task the junior failed twice |
| `gates_pass_unreviewed` | junior | null | a draw that passed the gates but was not the one reviewed |

Each row also holds the system prompt, the full user prompt of that attempt, the model's text, the
diff, the judge score if one was recorded, and `has_frontier_feedback` (true for the second attempt).
Since Amendment 2 of the pre-registration it also holds `agreement_status` (`AGREED`, `SINGLE`, or null for a
draw that failed a gate), `agreement_group_size`, and `review_source` (`control-center` or `remote`).
The agreement status changes no label: it is a control of the loop, not a gate.

Rules built into the export:

- **The anchor set is never exported.** The manifest counts the anchor tasks it left out.
- **The split is by task cluster.** A cluster is a repository plus the file or function of the task.
  Its hash decides `train` or `heldout` (20 % held out). One cluster is never on both sides.
- An acceptance check that was hidden from the junior is not in any prompt, so it is not in the export.
- The export is written once, into a new directory.

Known limits of this data:

- After one loop it is small: 100 tasks, 3 to 6 draws each. Count the positives before choosing a method.
- `gates_pass_unreviewed` rows have no label. Do not treat them as positives.
- The reviewer is one frontier session, not blind. A `review` label is a judgement.
- A frontier patch written as a unified diff is not in the junior's answer format.
  For distillation, the frontier should write its patches as `.proposal` files (SEARCH/REPLACE).

Lesson I4 applies: the generation set (answers to imitate) and the judge set (candidates to
tell apart) are two separate datasets. They are built from the same export and never mixed.

## 2. Judge: recalibration, then training, on real candidates

Today's diagnostics (HiveMind `docs/JUNIOR_COMPANION_DIAGNOSTICS_AND_PROPOSALS_2026-12-24.md`):
the judge ranks, it does not filter. It was calibrated on benchmark near-misses, not on what it serves.
Until this step is done and MET, the judge is used for ranking only.

- **Data**: junior rows with label 0 or 1, from `train.jsonl`. Held-out: `heldout.jsonl`.
- **Step A, recalibration (no training)**: score the real candidates with the current judge.
  Report AUROC on the held-out clusters with a bootstrap interval, and a shuffled-label control.
- **Step B, training**: only if step A shows the scores carry signal, or to give them signal.
  One variable per night. Controls: the base judge and a shuffled-label judge, scored by the same function.
- **What it must show before it may filter**: on fresh candidates of the next loop, at a threshold
  fixed in advance, the judge rejects wrong candidates without rejecting a candidate that passed the
  gates and the review. Until then `select_candidate` uses it for ranking only, and the runner has no option to do more.

The judge and the generator do not fit on the T4 together with the 4,300 MiB floor
(about 7,000 MiB and 6,300 MiB). The judge therefore scores after the generator is unloaded.
The runner takes the scores from a JSONL file (`--judge-scores`): `{task_id, attempt, candidate, score}`.

## 3. Generator: distillation and self-improvement

- **Distillation of frontier corrections**: `frontier_final` rows. The junior learns the answer the
  frontier gave where the junior failed twice.
- **Self-improvement**: `junior_success` rows. The junior learns from its own verified successes
  (first-attempt prompts, and second-attempt prompts with the feedback in them).
- **Reinforcement-learning principle**: the reward is "passed every gate and the review".
  The simplest use is filtered imitation: train on rewarded answers only.
  A second use is preference pairs: for one prompt, a rewarded answer against a failed one.
  Start with the first. Add the second only with its own pre-registration.

Each run states in advance: base model and digest, data files with their sha256, one changed
variable, the seed, the stop rule, and the two controls below.

- **Control 1, base model**: the untrained `qwen3.5:9b`, same prompts, same seeds.
- **Control 2, shuffled data**: the same training with answers shuffled across prompts.
  A gain that the shuffled model also shows is not a gain of the training.

## 4. Evaluation: the anchor set, threshold +5 points

A candidate model is evaluated on the 20 anchor tasks, with the loop's settings (K = 3, attempt 1 only).
It runs in its own run directory, on a task file that holds only the anchor tasks:

```bash
scripts/run_junior_pr_loop.sh freeze --tasks anchors.jsonl --shape free --run-dir <runs>/junior_loop_L1_candidate_A
scripts/run_junior_pr_loop.sh selfcheck --run-dir <runs>/junior_loop_L1_candidate_A
scripts/run_junior_pr_loop.sh attempt --attempt 1 --model <candidate tag> --hard-stop <ISO +00:00> --run-dir <runs>/junior_loop_L1_candidate_A
# the frontier reviews, then:
scripts/run_junior_pr_loop.sh seal --run-dir <runs>/junior_loop_L1_candidate_A
scripts/run_junior_pr_loop.py gain --previous <runs>/junior_loop_L1/receipt_loop1.json \
    --current <runs>/junior_loop_L1_candidate_A/receipt_loop1.json
```

`gain` checks both seals and that the two receipts ran the same anchor tasks (same content hashes).
It prints the paired table (won, lost, tied), the gain in points and an exact sign test.

- **Primary**: gain on the anchor set **≥ 5 points** against the model of the loop just finished.
  With 20 tasks this is one more task solved. Report it as observed. Do not call it significant.
- **Guard**: the candidate must not do worse than the base model on the held-out clusters of the export.
- **Secondary**: the direct rate on the fresh tasks of the next loop.

What happens next is the owner's decision, taken before the next freeze:

- gain MET: the candidate becomes the model of the next loop;
- gain NOT MET: the result is recorded as negative and kept. The next loop runs with the current
  model, or with the candidate if the owner says so, and its pre-registration states which.

The anchor set chooses models at every loop, so its reading drifts upward over time.
The fresh tasks of each new loop are the independent check. If the two disagree for two loops in a
row, draw a new anchor set from a new inventory and say so in the pre-registration.

## 5. After loop 1 (owner, 25 December 2026)

Order of the owner, recorded in Amendment 2 (g) of [PREREG_LOOP1.md](PREREG_LOOP1.md). It starts once the
first 100 tasks are sealed (`receipt_loop1.json`) and the export is written. Nothing below is started by the
runner or by the supervisor. Each step has its own small pre-registration, written before its data is read,
with modest thresholds, its own PR with a `t4_job` contract and its own GPU slot.

### 5.1 Judge: replay, calibration, retraining

1. **Replay.** The JEPA-X² judge scores every stored junior draw of loop 1 that reached the gates: the passing
   ones and the failed ones, all attempts. The generator is unloaded first (section 2: the two do not fit on the
   T4 together). The scores go into a JSONL file `{task_id, attempt, candidate, score}`; no draw, selection or
   receipt of loop 1 is changed.
2. **Labels.** 1 for a candidate that passed every gate and whose frontier review is `ok`; 0 for a draw that
   failed a gate or whose review is `defect`. A draw that passed the gates and was not reviewed has no label and
   is not used as a positive. A row whose `review_source` is `remote` is reported apart.
3. **Calibration (no training).** On the held-out clusters: AUROC with a bootstrap interval, a shuffled-label
   control, and the reliability of the score at the thresholds that would be used. Next to it, the two readings
   that need no judge: the `ok` rate of `AGREED` and of `SINGLE` candidates from the receipt (section
   `agreement`), and the judge's AUROC inside each of the two groups.
4. **Retraining.** Only after step 3 is written down. One variable per run; controls: the base judge and a
   judge trained on shuffled labels, scored by the same function. Held-out by cluster. **The anchor set is
   never used for training**, here or anywhere.

### 5.2 Generator: distillation

Sections 3 and 4 apply. Data: `junior_success` rows (verified answers of the junior) and `frontier_final` rows
(frontier corrections written as `.proposal` files). Evaluation on the anchor set, threshold +5 points, with the
guard on the held-out clusters. Whether `AGREED` successes are weighted differently from `SINGLE` ones is a
variable of that pre-registration, not a default.

### 5.3 The complete stack for loop 2

Loop 2 is prepared with the three parts together: the generator (retrained or not, by the result of 5.2), the
agreement control (unchanged, or with the behavioural form on more tasks), and the calibrated judge.

The pre-registration of loop 2 **may** hold a rule that lets a candidate skip a part of the frontier review
when it is `AGREED` **and** its judge score is above a threshold fixed in advance. Such a rule needs, written
before loop 2 starts:

- the threshold, chosen on loop 1 data only, and the part of the review that is skipped;
- **a guard on false accepts**: a random sample of the skipped candidates is still reviewed in full by the
  frontier (the sample size and the draw are fixed in advance), and a false-accept rate above the stated bound
  ends the rule for the rest of the loop;
- what the two targets mean under the rule, so that a success with a lighter review is counted apart;
- the kill criteria of section 9 of the loop 1 pre-registration, unchanged.

Until such a pre-registration is merged, every candidate gets the full frontier review, and the judge is used
for ranking only.

## 6. What is not done here

- No adapter is trained, exported or served by this repository's runner.
- No threshold of the judge is set. No rule lets a candidate skip a review.
- The judge has not been replayed on the dry-run draws: 18 draws on the 5 easiest tasks calibrate nothing.
- No Qwen 4 work: deferred by the owner.
