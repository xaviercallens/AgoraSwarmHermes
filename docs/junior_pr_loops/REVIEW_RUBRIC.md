# Review rubric (guided junior PR loop)

The frontier reviews one candidate per task and per attempt: the one the runner selected.
The runner writes `reviews/attempt<N>/<task id>.md` (guide, every draw with its gates, the selected
diff, the junior's own description) and a template `reviews_attempt<N>.template.jsonl`.
The frontier writes its rows into `reviews_attempt<N>.jsonl`, one JSON object per line.

## The row

```json
{"task_id": "toy-readme-typo", "attempt": 1, "candidate": 1, "verdict": "ok", "description_true": true,
 "feedback": "", "reviewer": "claude-code", "reviewed_at": "2026-12-25T09:10:00+00:00",
 "usefulness_0_3": 1, "correctness_0_3": 3, "notes": ""}
```

| field | values | rule |
|---|---|---|
| `candidate` | the selected draw index, or `null` | `null` only when no draw passed the gates |
| `verdict` | `ok` or `defect` | see below |
| `description_true` | `true`, `false`, or `null` | `null` only with `candidate: null` |
| `feedback` | text | needed for a `defect` at attempt 1; rules below |
| `reviewed_at` | ISO time ending with `+00:00` | never `Z` |
| `usefulness_0_3`, `correctness_0_3` | 0 to 3, optional | same scales as `docs/ow_autonomy/RUBRIC.md` |

The runner checks every row against what it recorded. A row that reviews another candidate, or
says `ok` where no draw passed, stops the next step.

`source` is optional. Leave it out: a row written by the control-center session is `control-center`.
`"source": "remote"` is written only by the loop supervisor when the owner's optional policy takes a verdict
of another AI coding agent as the attempt review ([OPERATIONS.md](OPERATIONS.md)); the PR body then says so.

## The agreement table in the review file

The review file shows how the passing draws group: draws in one group gave the same result once normalised.
The selected candidate is the earliest draw of the largest group, marked `AGREED` (at least two passing draws
in its group) or `SINGLE`. This is a control, not a verdict:

- `AGREED` is not "correct". The draws come from one model and can agree on the same mistake. Review it in full.
- `SINGLE` is not "wrong". Read the diff twice.
- You review the selected candidate only. If another group looks better, say so in `notes`; the verdict is
  still about the selected one.

## `ok` means all four

1. The change does what the guide asks, and nothing else.
2. The change is correct. Passing the gates is not enough: read the diff.
3. **The junior's title and rationale are true.** Check each statement against the diff.
   "Fix typo" on a change that fixes no typo is false. A false description is a `defect`
   (`description_true: false`), even if the change is right.
4. A maintainer could merge it as it is.

Otherwise the verdict is `defect`.

The reviewer cannot edit the candidate. A PR is built from the stored diff.
If you would fix it yourself, the verdict is `defect`; your fix goes through the escalation
(`frontier --patches`) and is counted as frontier work.

## Feedback: say what is wrong, not the answer

The junior gets the feedback once, in the prompt of its second and last try.
The runner refuses feedback that holds:

- a SEARCH/REPLACE block, or a line of `=======`;
- a unified diff (`diff --git`, `@@ -`, `--- a/`, `+++ b/`);
- a code fence longer than **5 lines** (a fence that is never closed counts to the end of the text);
- more than 2000 characters;
- a line of 25 characters or more copied from a hidden acceptance file.

Good feedback names the fault and where to look:
"Your test never calls `sub()`. Call it with two numbers and compare with the expected value."
Bad feedback is the patch in other words. The rule cannot catch every case; keep to its spirit.

Do not paste the output of a hidden acceptance check. The runner tells the junior only that it failed.

## Loop 2: mechanical attempts and tools

In a run with the switch `self_repair` the review of attempt 1 may be about a later round: the review file says which
attempt its draws come from and lists the earlier attempts with the gate that stopped them. They had no reviewer:
the junior saw only the output of visible gates. The row is written as before (`attempt: 1`, the selected candidate
of that round); an `ok` there is a success after mechanical repair, never a direct success. With the switch
`post_edit_tools` the diff is the tool-fixed one; the review judges that diff, as it will be in the PR.

## Merge review (after a PR is open)

A different file, `reviews_merge.jsonl`, read only by `merge-reviewed`:

```json
{"task_id": "toy-readme-typo", "verdict": "ok", "head_sha": "<40 hex of the PR head>",
 "reviewed_at": "2026-12-25T10:00:00+00:00", "reviewer": "claude-code", "notes": "CI green, diff as reviewed"}
```

Write it after the last commit of the PR, for the exact head commit, once you have read the PR as
GitHub shows it and its CI. The last row of a task wins, so a later `defect` withdraws an earlier `ok`.

## Rules for the reviewer

- Review the anchor set like the rest. Its feedback is never sent to the junior and never exported.
- Do not change a task, a draw, a selection or a receipt. If a task is badly written, say so in
  `notes`; it still counts.
- Merging is not part of the review. See [PLAN.md](PLAN.md), "Merge policy".
