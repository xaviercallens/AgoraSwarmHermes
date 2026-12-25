# Loop 2 of the guided junior PR loop: proposal (25 December 2026, while loop 1 runs)

Owner's request (25 Dec, ~21:50 UTC): propose improvements for the next loop, with retraining of the models if needed,
prompt engineering with heuristics, an attempt loop of 2 to 5, and a selection of 10 PRs to check the gains before
loop 2. This file is a proposal: nothing here changes loop 1, whose harness stays frozen until it is sealed.

## What loop 1 shows so far (attempt 1 of the 100 main tasks, before the correction round)

- Direct success after review: 44 of 100 (pilot 5 of 10, other tasks 39 of 90). Target 10 %.
- 300 first-attempt draws: 150 pass every gate. First gate that stops the others: acceptance 65, checks 58, policy 12,
  parse 6, apply 5, public text 4.
- By category, draws passing every gate: maintenance 100 of 144, tests 25 of 99, improvements 25 of 57.
- Causes read in the first failing gate (counts of draws): hidden behaviour test failed 32, unused import (F401) 22,
  more than 100 changed lines 12, rustfmt layout 11, clippy 10, E402 / E741 / W29x 10, an edit block without its own
  `FILE:` line 5, a machine path in text 4, `pytest` used without import 4, unused variable 3, compile error 2.
- Review: 10 of 66 selected candidates had a false description (15 %); the review also caught a linter finding hidden by
  an added call, and a missing doc comment that the acceptance did not check.
- Harness defects found: blocks without their own `FILE:` line are dropped silently; a crate-wide clippy allow-list
  hides findings in new test files; the selection rule cannot prefer a draw that carries a required doc comment.

So most losses are mechanical (imports, size, format, lint, edit format), not reasoning. The cheapest gains come from
the harness and the prompt, before any retraining.

## Proposals, cheapest first

### A. Fix the three harness defects (no model change)
1. An edit block without its own `FILE:` line is attached to the previous `FILE:` or refused with a visible reason,
   never dropped; the prompt states the rule.
2. Lint allow-lists of a gate apply to the files of the base tree only; new files are checked with the default rules.
3. Acceptance checks of tasks that ask for a doc comment check its presence (task-writing rule, checked by `selfcheck`).

### B. A mechanical self-repair loop: attempts 2 to 5
Today one correction round follows the frontier's review. Proposed, per task, up to 5 attempts:
- **Attempts 2 to 4, mechanical, no frontier:** when a draw fails a gate whose output is not hidden (apply, parse,
  policy, checks: ruff, clippy, rustfmt, pytest of the repository's own tests, compile errors), the junior gets the gate
  output verbatim (trimmed to the failing lines) and the original file again, and tries once more. Hidden acceptance
  output is never shown: a draw that fails only the hidden acceptance goes straight to the frontier.
- **Attempt 5 (or earlier), frontier:** the review and written feedback, as today.
- Every attempt is recorded; success is still defined by all gates plus the frontier review. New reported measures:
  success after mechanical repair only, and after frontier feedback.
- Stop early when two consecutive attempts fail on the same output (no progress).

### C. Prompt engineering with heuristics (all deterministic, chosen per task category and language)
1. A short checklist at the end of every prompt: every name used is imported, no unused import or variable, at most
   100 changed lines, one `FILE:` line before each block, SEARCH copied from the original file, an empty SEARCH for a
   new file, no absolute paths in code or tests.
2. For tests tasks: a minimal skeleton of a test file of this repository (header line, the import block the repository
   uses, one empty test function), taken from an existing test file of the same folder, so the junior fills in tests
   instead of inventing the frame.
3. For Rust: the rustfmt rules that cost the most (line width 100, method chains broken before the dot, struct literal
   on one line when it fits) and the clippy lints seen in loop 1, in one paragraph.
4. For Lean: the local conventions (doc comment on every new declaration, `example` for controls, where to place them).
5. One few-shot example per category: a successful loop-1 diff of the same repository and category, chosen by a fixed
   rule (most similar first file, never an anchor task), shown with its guide.
6. Draws: K from 3 to 5 for tests and improvements (where 25 of 99 and 25 of 57 draws passed), 3 for maintenance.
7. Optional, measured apart: "thinking" mode of qwen3.5:9b for improvements only (slower; kept only if it helps).

### D. Deterministic tools after the junior's edit (decided by the owner, reported separately)
`ruff check --fix --select F401,F841,I` and `ruff format`, `cargo fmt` on the changed files only, run by the harness
after applying the junior's edit and before the gates. It would remove most format and unused-import failures. It
changes what is measured ("junior plus formatter"), so it is an owner decision: either on for loop 2 with both
measures reported (before and after the tools), or off.

### E. Retraining (only where loop-1 data supports it)
1. **Judge (JEPA-X²): yes, after loop 1 is sealed** (Amendment 2 (g)). Replay the judge on every stored draw, then
   calibrate it, and retrain it if the data allow, on these real candidates: labels from the gates and the frontier
   verdicts, held-out by task cluster, anchors never used. Use in loop 2: order the passing draws (and break ties in the
   agreement control); never accept or reject on its own. Report AUROC on the held-out part with a cluster bootstrap.
2. **Generator (qwen3.5:9b): not yet.** Loop 1 yields about 100 verified answers, a few dozen corrections and frontier
   patches: too few for a distillation that would beat prompt changes. Proposed instead: collect loops 1 and 2, then a
   small LoRA distillation pre-registered with the reserve and anchor sets held out, and a modest threshold (+5 points
   of direct success on the anchors). Before that, measure A + B + C.

## Checking the gains before loop 2: 10 PRs

- **The 10 reserve tasks of loop 1** (2 per repository: `RS-M13`, `RS-T10`, `QC-M01`, `QC-T10`, `ONC-M11`, `ONC-M14`,
  `LM-M03`, `LM-M08`, `HM-I04`, `HM-M02`). They are frozen and validated, never run, and never used for training, so
  both arms see them fresh.
- **Two arms, same tasks, same seeds:** arm 0 = the loop-1 harness and prompt (commit `171fbb13`); arm 1 = loop-1 plus
  A + B + C (and D in a third arm if the owner wants it). Same model, same review rubric; the reviewer does not see the
  arm when reviewing (draws shuffled, arm label hidden).
- **Reported per arm:** direct success, success after mechanical repair, after frontier feedback, false descriptions,
  GPU seconds. With 10 tasks nothing is proven: this check only decides whether loop 2 uses arm 1. Rule (modest,
  fixed before the run): use arm 1 if it does at least as well as arm 0 on direct success after review, has no more
  false descriptions, and costs at most twice the GPU time. The gain itself is measured in loop 2 on the 20 anchors
  (target +5 points), as the pre-registration of loop 1 says.
- **PRs:** only arm 1's successful answers are opened as PRs (loop label, owner's merge policy). Arm 0 is recorded only.

## Order of work

1. Let loop 1 finish (correction round, anchors, PRs, merges) and seal it.
2. Implement A, B, C (and D behind a switch) in one AgoraSwarmHermes PR with tests; write the loop-2 pre-registration.
3. Run the 10-task check (two arms, reserve tasks), review, decide.
4. Replay and calibrate the judge on loop-1 draws (E1) in parallel; no generator training yet (E2).
5. Write the loop-2 inventory (100 new tasks + the same 20 anchors), freeze, run.
