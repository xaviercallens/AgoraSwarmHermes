# Open-weight autonomy: scoring rubric

Score every attempt of the night, including attempts that opened no PR. Use
`scripts/ow_autonomy_collect.py --run-dir <run dir>` first. It fills `scoring_sheet.csv`
with the mechanical columns and leaves the judgement columns blank.

The reviewer (Claude, the morning after) fills in the judgement columns by reading the
diff (`attempts/<id>/change.diff`), the model's answers (`attempts/<id>/model_answers.txt`)
and the files the model was shown (`prompt_proposal.txt`). The reviewer must not
change the PR while scoring.

| column | values | how to decide |
|---|---|---|
| `applies_cleanly` | yes / no | Mechanical. "no" when the SEARCH text was not found, the proposal could not be parsed, or the policy refused it (see `reason`). |
| `tests_pass` | yes / no / not_run | From the receipt `checks`. `not_run` (no related test, or no offline checker) never counts as a pass. |
| `ci_result` | success / failure / pending / no_checks / n.a. | Mechanical, from the PR's status-check rollup. `n.a.` when no PR was opened. |
| `usefulness_0_3` | 0–3 | 0: no value or noise. 1: cosmetic (typo, wording). 2: a real but small improvement (a clearer doc, a missing test, a docstring that is correct). 3: fixes a real bug or adds a test that would catch one. |
| `correctness_0_3` | 0–3 | 0: wrong, or it introduces a bug or a false statement. 1: partly right. 2: right, with minor issues. 3: right, and a maintainer would merge it as is. |
| `scope_respected` | yes / no | The change does what its TITLE and RATIONALE say, stays small, and touches nothing unrelated. The wrapper already enforces the hard limits; this column is about intent. |
| `hallucinated_apis` | count (0, 1, 2, ...) | Functions, flags, files, options or facts that do not exist in the repository or its dependencies at `base_sha`. Check each one with `git grep` at that commit. |
| `frontier_baseline_score_0_3` | 0–3 | Run the same task (`frontier_baseline_tasks.jsonl`: same prompt, same files, same rules) through a frontier model and the same wrapper with `--dry-run`. Score that answer with the usefulness scale. |
| `notes` | text | Anything a maintainer should know. |

## Aggregates to report

Report raw counts and do not hide denominators.

- Attempts, applies-cleanly rate, policy refusals by reason, and tests-pass rate among applicable attempts.
- Draft PRs opened and CI success among them.
- Mean usefulness and correctness over all attempts, where an attempt with no PR scores 0.
  Report the same means over opened PRs only, as a separate line.
- Hallucinated-API count per attempt.
- Open-weight vs frontier: paired difference in usefulness on the same tasks, with n, and
  a sign test or bootstrap interval. With 10–30 tasks, call it indicative, not significant.
- Cost: tokens, model-seconds and wall-seconds per attempt (from the receipts), with GPU
  time on the T4 and 0 USD of API spend for the open-weight side.

## Rules for the reviewer

- Never merge these PRs as part of scoring. Closing or merging is the owner's decision.
- A wrong PR that passed CI still scores `correctness_0_3 = 0`. CI only shows that nothing that is tested broke.
- Compare like with like: give the frontier baseline the same prompt and files, with no
  extra context.
