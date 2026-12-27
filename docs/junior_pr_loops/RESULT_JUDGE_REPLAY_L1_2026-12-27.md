# Result: replay of the JEPA-X² judge on the draws of loop 1

Rules: [PREREG_JUDGE_REPLAY_L1.md](PREREG_JUDGE_REPLAY_L1.md), pushed in commit `09afc10` before the first score.
Receipt: [receipt_judge_replay_L1_2026-12-27.json](receipts/receipt_judge_replay_L1_2026-12-27.json) (sealed, one line per scored draw).

## Verdict: NOT_MET

The judge does not rank the junior's real candidates usefully. **Its order is inverted: it prefers the failed ones.** This
is consistent with a score that rises with the length of the change, when long changes fail more often. The DPO training changes nothing measurable: the
adapter ranks like the untrained base model.

| arm (primary: 4,828 pairs scored by the same adapter) | AUROC | 95 % interval |
|---|---|---|
| judge | **0.271** | 0.190 to 0.368 |
| base model, adapter off | 0.266 | 0.189 to 0.360 |
| length only, shorter is better (tokens) | 0.722 | 0.627 to 0.804 |
| length only, shorter is better (diff characters) | 0.711 | 0.613 to 0.792 |
| shuffled labels | 0.500 | 0.412 to 0.590 |
| *judge − base* | +0.005 | −0.024 to +0.033 |
| *judge − length (tokens)* | −0.451 | −0.598 to −0.279 |

The rule asked for at least 0.65, a lower bound above 0.50 and a point estimate above 0.722. None of the three holds.
The receipt's automatic sentence says "no signal of the judge is shown". That sentence was written for a judge near 0.50; the
interval here lies wholly **under** 0.50.

The instrument was right: the 12 stored benchmark items came back within 0.00003 of their stored scores before any draw was scored.

## Reported only

| reading | pairs | judge | base | length (tokens) |
|---|---|---|---|---|
| over all pairs | 16,470 | 0.292 [0.215, 0.369] | 0.266 | 0.733 |
| completions of similar length (factor 1.25) | 550 | 0.441 [0.316, 0.599] | 0.472 | 0.556 |
| review `ok` against `defect` (61 / 38) | 729 | 0.283 [0.175, 0.405] | 0.293 | 0.700 |
| the same, over all pairs | 2,318 | 0.290 [0.196, 0.387] | 0.287 | 0.677 |
| between tasks (mean score of the task) | 4,755 | 0.263 [0.178, 0.361] | 0.260 | 0.761 |
| within a task, same attempt | 30 | 0.600 [0.375, 0.806] | 0.600 | 0.367 |
| within a task, all attempts | 73 | 0.473 [0.312, 0.627] | 0.541 | 0.397 |
| rows of at most 1,024 tokens | 1,810 | 0.362 [0.233, 0.497] | 0.364 | 0.600 |
| held-out split (13 / 58) | 215 | 0.242 [0.053, 0.509] | 0.270 | 0.709 |
| `AGREED` (36 / 8) | 288 | 0.227 [0.070, 0.421] | 0.325 | 0.611 |
| `SINGLE` (25 / 30) | 750 | 0.479 [0.322, 0.640] | 0.424 | 0.578 |
| adapter quantum | 3,248 | 0.234 [0.134, 0.347] | 0.234 | 0.750 |
| adapter Rust | 972 | 0.367 [0.226, 0.498] | 0.345 | 0.625 |
| adapter Lean | 320 | 0.603 [0.387, 0.851] | 0.597 | 0.511 |
| adapter bio (4 positives) | 288 | 0.000 | 0.000 | 0.962 |

- **Choice inside a task** (21 groups with both labels): the judge's first choice is good in 12, the base model's in 11, the first
  draw in 16, a random pick in 9.0. The judge wins 2 groups against the draw order and loses 6 (sign test 0.29).
- By repository the judge gives 0.27 (HiveMind), 0.53 (LeanMaster), 0.00 (Oncology), 0.26 (QuantumComputing), 0.40 (rusty-SUNDIALS).
- Without the two tasks that overlap the bio training data: 0.274.

Two items that step 3 of section 5.1 of the protocol asks for, not listed in section 9 of the pre-registration:

- `ok` rate of the reviewed candidates, no judge needed (main tasks of the export): `AGREED` 36 of 44, 82 % [68, 90];
  `SINGLE` 25 of 55, 45 % [33, 58] (Wilson 95 %).
- Reliability of the score at a threshold: **not measured**. No threshold is set, and the order is inverted.

## Post hoc, after the verdict (three readings, computed once from the receipt)

- Inside each adapter the judge's score follows the completion length: rank correlation 0.61 (bio), 0.33 (Lean), 0.69 (quantum), 0.69
  (Rust). This is consistent with length driving the inversion; it does not prove it. Length also goes with the type of change: the
  4 bio positives are all maintenance tasks, and the long completions include whole new test files.
- The judge and the base model order the rows almost alike: rank correlation 0.93 to 0.94.
- The difference *adapter − base*, used as the score, is no better: 0.309 [0.224, 0.402], and 0.434 [0.321, 0.574] at similar length.

## What this does not show

- Reversing the sign of the score is not a finding. It gives 0.73, which is what length gives, and at similar length the interval holds 0.50.
- Not that the judge fails on its benchmark. There the candidates have equal length and at most 512 tokens; here 284 of 331 rows are longer.
- Not that every way to show a change to the judge fails. One rendering was tested, without the shown files. Another one needs its own
  pre-registration and fresh draws.
- The scored text holds unchanged context lines that the junior did not write, and in a short edit they are the larger part. Accepted
  candidates are mostly short, so their score is partly a score of existing repository code. This limits what the result says about the
  judge in general, not the verdict on the registered score.
- Two thirds of the primary pairs (3,248 of 4,828) come from the quantum adapter, and 90 of its 141 rows are outside the quantum
  repository. The inversion is not uniform: Lean gives 0.603 [0.387, 0.851], undecided.
- Within a task, `AGREED`, `SINGLE`, held-out, single repositories: not decidable at these sizes, as registered.
- Length is not a filter either: it mostly sees which task is hard. Inside a task it points the other way (0.37 to 0.40).

## What follows

- The judge stays out of the selection. A mean log-probability score given to `--judge-scores` could prefer longer drafts.
- A later judge trained on this export has to control for length (matched pairs, or pairs inside a task). Loop 1 gives only 73
  such within-task pairs, from 29 tasks.

## Run

Tesla T4, one part, 27 December 2026, 10:40 to 10:57 UTC, 16.8 minutes under the lease. 446 draws scored (331 labelled, 115 unreviewed
that enter no figure above). Lowest free memory 8,457 MiB (floor 4,300). Longest draw 2,210 tokens, none refused or cut.
