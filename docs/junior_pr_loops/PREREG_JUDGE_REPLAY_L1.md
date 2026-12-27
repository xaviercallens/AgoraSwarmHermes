# Pre-registration: replay of the JEPA-X² judge on the draws of loop 1

Written on 27 December 2026, **before any judge score of a loop 1 draw exists**. It covers steps 1 to 3 of section 5.1 of
[TRAINING_PROTOCOL.md](TRAINING_PROTOCOL.md): replay, labels, calibration reading. No training. The judge is used for
ranking only: this run sets no threshold and changes no draw, selection, label or receipt of loop 1.

The runner refuses to score unless this file and the code are in a commit that is on the remote and are unchanged since.

## 1. Question

The judge is a set of DPO adapters on `Qwen/Qwen2.5-Coder-7B-Instruct` (NF4). It was trained and measured on benchmark
near-misses of equal length. **Does its score separate the junior's accepted candidates from its failed ones on real loop
tasks, and does it say more than the length of the change does?**

## 2. Data

The training export of loop 1 (anchor tasks were never written to it), pinned by SHA-256:

| file | SHA-256 |
|---|---|
| `train.jsonl` | `49ec152099e1bf65e20d24ea4787a749fd38fdc0aafd9bdf11519199392aa83a` |
| `heldout.jsonl` | `0cc6c1120e55d3dc71d074b7439d20f7d4fe02807ac0585547ca2d15f6f7955e` |

507 rows. What happens to each:

| rows | n | use |
|---|---|---|
| frontier patches (`frontier_final`) | 39 | left out: not junior candidates |
| junior, passed the gates, not reviewed (`gates_pass_unreviewed`) | 115 | scored last, for the score file of section 5.1 step 1; no label, **in no AUROC** |
| junior, label 0, no diff (parse 9, apply 13) | 22 | left out: there is no change to score |
| junior, label 1 | 61 | analysed |
| junior, label 0, with a diff (acceptance 106, checks 102, review 38, policy 17, public 7) | 270 | analysed |

Analysed: **331 rows, 61 positive and 270 negative, 100 tasks, 86 clusters** (repository and target file). All reviews are
`control-center`. No row is left out for its length and none is cut (section 4).

## 3. The judge

One adapter per language, chosen from the task's **target file**, so it is the same for every draw of a task:

| target file | adapter | seed | its benchmark verdict | rows (positive / negative) |
|---|---|---|---|---|
| `.lean` | lean4 | 3 | MET, small gain over the base (+0.03) | 10 / 32 |
| `.rs` | rust | 2 | **NOT_MET** (one seed of three improves) | 18 / 54 |
| Python in the Oncology repository | bio | 1 | MET | 4 / 72 |
| every other Python or Markdown file | quantum | 3 | MET | 29 / 112 |

- **Seed rule**, the one already used to pick the served adapters: highest inner-validation AUROC, ties to the lowest seed.
  The weights are pinned by SHA-256 in `src/agora_control/judge_replay.py`.
- There is no adapter for general Python. The quantum adapter stands in for it: 90 of its 141 rows are not from the quantum
  repository. This is a use outside its domain.
- The bio adapter was trained on some functions of the Oncology repository. Two tasks (`ONC-I02`, `ONC-I03`, 11 draws) work on
  a file that holds two of them. They stay in; a reading without them is reported.

## 4. Rendering and limit

Chosen from the training format and from token counts, not from any score:

- **Prompt**: the senior's task statement, the list of files to change, and an opening code fence. The same text for both
  attempts: no reviewer feedback, no earlier answer, no gate output, no format rules.
- **Completion** (the scored part): the new text of the changed hunks, that is, the added lines and the three context lines git
  keeps around them, without the removed lines. This keeps the 10 draws that only delete lines.
- **Score**: mean log-probability per completion token, adapter on. Higher is better. It is the quantity of the judge's
  benchmark receipts.
- The files shown to the junior are **not** in the prompt. The judge's training prompts hold a request only, and copied
  context would raise the mean of any draw that repeats it.
- **Limit: 3,072 tokens**, refused above, never cut. The longest draw has 2,210, so nothing is lost. A limit of 1,024 would
  drop 158 of the 331 rows, and mostly failed ones. The judge was trained at 512 tokens or less, and 284 rows are longer: most of this
  measurement is outside its training length. The rows of at most 1,024 tokens are reported apart.

## 5. Arms

| arm | what |
|---|---|
| `judge` | the adapter of the task |
| `base` | the same model, same prompt, adapter off |
| `length_tokens`, `length_diff_chars` | no model: shorter is better, in completion tokens or in diff characters |
| shuffled labels | the judge's scores with the labels shuffled inside each adapter, 10,000 times |

## 6. Primary metric and rule

**AUROC over the (positive, negative) pairs scored by the same adapter** (4,828 pairs). The 95 % interval is the percentile
interval of 10,000 bootstrap resamples of the 86 clusters, seed 20261227; every arm uses the same resamples, so differences
are paired. A tie counts one half.

This changes the frame proposed for this run (AUROC over all pairs) for one reason: the four adapters have different score
levels, and the share of positives goes from 4 of 76 (bio) to 18 of 72 (rust). Over all pairs, a constant shift between two
adapters would count as signal or hide it. The AUROC over all 16,470 pairs is reported next to it.

| verdict | when |
|---|---|
| **MET** | judge AUROC ≥ 0.65, **and** its lower bound > 0.50, **and** its point estimate > the stronger of the two length controls |
| **NOT_MET** | otherwise |
| **VOID** | the instrument check fails (section 8), a labelled row has no score, or the mean AUROC under shuffled labels is not within 0.02 of 0.50 |

How a verdict is read, fixed now:

- MET, and the interval of *judge − base* above 0: the DPO training adds a signal on real candidates.
- MET, and that interval holds 0: a likelihood score has a signal; that the DPO training adds to it is **not shown**.
- NOT_MET because of the length control only: the judge follows the labels, but no more than the length does.

## 7. What was known when this was written

No judge or base score of a loop draw. These numbers use labels and lengths only, and were computed first because they decide
how strict the rule is:

- median completion: 168 tokens for label 1, 482 for label 0;
- **length alone gives 0.722 [0.627, 0.804] in tokens and 0.711 [0.613, 0.792] in diff characters** on the primary pairs
  (0.733 and 0.725 on all pairs). So the bar the judge must pass is 0.722, not 0.65;
- inside one task the length does the opposite: 0.40 (73 pairs). What length sees is mostly **which task is hard**;
- length-matched pairs (completions within a factor of 1.25): 550 pairs, length alone 0.556 [0.474, 0.638];
- among reviewed candidates (61 `ok`, 38 `defect`) diff length gives 0.68;
- 21 (task, attempt) groups hold both labels. The first draw is the good one in 16; a random pick would give 9.0;
- one failed draw has the same text as the accepted draw of its task (`QC-M12`). It stays in, as a tie.

## 8. Instrument check, before any loop draw

Three stored benchmark items per adapter (the first by key), with known judge and base scores, are scored first. Every value
must be within 0.05 of the stored one. If not, the run stops, no loop draw is scored, and the verdict is VOID.
A synthetic text a little longer than the longest draw is scored next, to see the memory peak.

## 9. Reported only

None of these can change the verdict:

1. AUROC over all pairs, and over pairs of the same repository;
2. *judge − base* and *judge − length*, with paired intervals;
3. AUROC over the length-matched pairs: the direct reading of "beyond length";
4. the harder question, `ok` against `defect` among the 99 reviewed candidates, inside and across adapters;
5. between tasks (every draw gets the mean score of its task) against within a task (same attempt, 30 pairs; all attempts, 73);
6. in the 21 mixed groups, whether the judge's first choice is good more often than the first draw. The unreviewed draws have no
   label and are left out, which favours the first draw: when several draws pass, only the selected one is labelled;
7. inside `AGREED` and inside `SINGLE`;
8. the held-out split alone, each repository, each adapter, rows of at most 1,024 tokens, without the two tasks of section 3.

## 10. How decidable this is

Simulation with the real labels, adapters and clusters, invented normal scores, 300 runs per line, 30 % of the variance shared
inside a cluster (without it the numbers move by at most 0.03):

| true AUROC of the judge | mean half-width of the interval | chance of MET |
|---|---|---|
| 0.50 | 0.09 | 0 % |
| 0.65 | 0.09 | 7 % |
| 0.70 | 0.08 | 32 % |
| 0.75 | 0.08 | 75 % |
| 0.80 | 0.07 | 98 % |

- The rule tells a useful judge (0.80) from chance. **It cannot tell a judge of 0.70 from the length control**: NOT_MET would then
  not mean "no signal", and the lower bound against 0.50 is the reading to look at.
- MET asks for a point estimate above the length control, not for a significant difference. *Judge − length* is reported with
  its interval; if the interval holds 0, "better than length" is an observation on these rows, not a general result.

For the parts, at a true AUROC of 0.65:

| part | positive / negative | clusters | mean half-width | chance that the interval stays above 0.50 | decidable |
|---|---|---|---|---|---|
| review `ok` against `defect` | 61 / 38 | 71 | 0.11 | 70 % | weakly |
| `SINGLE` | 25 / 30 | 37 | 0.14 | 52 % | no |
| `AGREED` | 36 / 8 | 40 | 0.21 | 22 % | no |
| held-out split | 13 / 58 | 18 | 0.16 | 41 % | no |
| each repository | 6 to 17 / 43 to 74 | 14 to 20 | 0.15 to 0.24 | 32 to 48 % | no |

- Within a task (30 pairs of the same attempt, 21 groups): **not decidable**. The first draw is good in 16 of 21, so the judge
  could win at most 5 groups. Yet this is the use a ranking judge has in the loop. A MET verdict would not show that the
  judge picks the right draw of a task.

## 11. Run

Runner `scripts/run_judge_replay_l1.py`, model process `scripts/judge_replay_worker.py`, statistics
`src/agora_control/judge_replay.py`. T4 under the shared lease (holder `judge-replay-l1`), parts of at most 40 minutes, the
lease released in between, the junior loops first. Free memory is polled twice a second; under 4,300 MiB the model process is killed.
Labelled draws are scored first, ordered by adapter and name. Every score is written at once to a checkpoint, so a stopped part
resumes. A score is never computed again and never corrected.

The verdict is computed once, from the full checkpoint. Anything computed later that is not in section 9 is labelled *post hoc*.

## 12. What follows

- **MET** gives the owner a reason to consider the judge as a ranking input, and a retraining with its own pre-registration.
  It allows no filter, no threshold and no lighter review.
- **NOT_MET** is recorded as it is. The judge stays out of the selection, and length has to be controlled in any later training
  set made from this export.
