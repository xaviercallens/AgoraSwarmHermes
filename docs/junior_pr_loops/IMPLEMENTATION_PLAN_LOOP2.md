# Loop 2 of the guided junior PR loop: implementation plan (25 December 2026)

Owner's order (25 Dec 2026, about 22:05 UTC): formatter and auto-fix tools are **on** for loop 2; add loop 2 to the
roadmap and the TODO list; write an implementation plan; implement the improvements of
[LOOP2_PROPOSAL.md](LOOP2_PROPOSAL.md) from the simplest heuristic to the most complex workflow; one branch, one PR,
one commit per stage.

Loop 1 is running while this is written. Nothing here changes loop 1: its run was frozen on harness `d3886c84…`
from a checkout that stays as it is, and the supervisor's checkout is updated only after loop 1 is sealed.

## How every change is switched

Every new behaviour is off unless the run says otherwise. The run says so in one place:

- `freeze --switches FILE` reads a JSON object of switches, refuses an unknown key or a bad value, and writes the
  switches into `tasks.lock.json` (`switches`, `switches_sha256`) with the task file. Like the task file, the
  switches cannot change after the first model call; before it, `--refreeze` replaces them.
- At the first model call they are copied into `run_config.json` (`switches`). A run frozen without `--switches`
  (loop 1, and every run before this change) has no `switches` key anywhere: its `run_config.json` stays the same
  dictionary as today, so its configuration fingerprint does not move, and every switch reads as off.
- `selfcheck`, the prompts and the supervisor read the switches from the lock, so they are known before
  `run_config.json` exists.
- Nothing is a new task field: the anchor and reserve tasks keep their content hash (`anchor_gain` pairs the anchor
  set of two loops by that hash).
- The system prompt does not change. New text goes into the user prompt.

The switches of loop 2 (arm 1 of the check below) are in [loop2_switches.json](loop2_switches.json):

| switch | loop 1 | loop 2 | stage |
|---|---|---|---|
| `prompt_heuristics` | `false` | `true` | 1 |
| `test_skeleton` | `false` | `true` | 2 |
| `fewshot` | `false` | `true` (with `freeze --fewshot-file`) | 2 |
| `draws_by_category` | none: K = 3 everywhere | `{"maintenance": 3, "tests": 5, "improvement": 5}` | 3 |
| `think_for` | `[]` | `[]` (optional, measured apart) | 3 |
| `strict_blocks` | `false` | `true` | 4 |
| `lint_new_files` | `false` | `true` | 4 |
| `doc_check` | `"off"` | `"warn"` | 4 |
| `post_edit_tools` | `[]` | `["ruff_fix", "ruff_format", "cargo_fmt"]` | 5 |
| `self_repair` | none | `{"max_mechanical": 3, "max_total": 5, "draws": 1}` | 6 |

Goldens: a test fixes the prompts (first attempt and correction), the system prompt hash and the `run_config.json`
dictionary of toy tasks as they were on `main` before this work. With every switch off they must not move.

## Stages, simplest first (one commit each, with its tests)

### Stage 0: this plan, the roadmap and the TODO list
No code.

### Stage 1: prompt heuristics (C1, C3, C4), switch `prompt_heuristics`
- A **checklist** at the end of every task prompt (first attempt, mechanical repair, correction): every name used is
  imported; no unused import or variable; at most 100 changed lines; one `FILE:` line before **each** block; SEARCH
  copied from the original file; an empty SEARCH for a new file; no absolute paths in code or tests.
- **Conventions per language**, chosen from the allowed files (and the specialisation):
  - Rust: rustfmt with a line width of 100, method chains broken before the dot, a struct literal on one line when it
    fits; the clippy lints seen in loop 1: `needless_range_loop`, `useless_vec`, `collapsible_else_if`,
    `redundant_clone`, `approx_constant`.
  - Lean: a doc comment on every new declaration, `example` for controls, the placement rules, never `sorry` or
    `native_decide`.
  - Python: the loop-1 causes that the checklist does not name (imports at the top of the file, no `l`, `O` or `I`
    as a name, no trailing white space, `import pytest` when `pytest` is used).
- The prompt budget checks stay. `build_prompt` reports the tokens the heuristics add; `selfcheck` records them per
  task (`prompt_extras`), and so does every draw.
- **Measured** (stage 1, estimated tokens at 3 characters per token, the runner's own estimate): the checklist alone
  adds 173; with the Python conventions 280, Lean 287, Rust 394. Added to the first-attempt prompts that loop 1's
  `selfcheck.json` recorded for its 130 tasks (read only): the largest goes from 3,167 to 3,447 estimated tokens, under
  the cap of 4,000 (5,800 minus the 1,800 kept for the correction round); no task goes over.

### Stage 2: test skeleton and one few-shot example (C2, C5), switches `test_skeleton`, `fewshot`
- **Skeleton** (tests tasks whose test file does not exist yet): taken mechanically from an existing test file of the
  same folder at the base commit (the first one by name): its header line (a licence or module comment), its import
  block reduced to the names the tests actually use, and one empty test function. Python and Rust; other languages get
  none.
- **Few-shot**: at most one example per prompt, from a JSONL of past successes frozen with the run
  (`freeze --fewshot-file`, copied into the run directory with its sha256). Fixed rule: same repository and category;
  never a task of the anchor or reserve set, never the task itself (same id, same content hash or same cluster); the
  example whose first file path shares the most leading folders with the task's first file, then the same file name,
  then the smallest task id. A row without a role is refused. An example that holds a line of a hidden file of the
  task is skipped. It is shown with its guide, as SEARCH/REPLACE text (the format the junior writes).
- When a prompt does not fit, the example is dropped first, then the skeleton; the draw records what was dropped.

### Stage 3: draws per category (C6), switches `draws_by_category`, `think_for`
- K per task from its category; seeds and temperatures by the same rule as loop 1 (`draw_params`), candidates past
  the third get the last temperature.
- The per-task K is used by the planning of draws, the selection, the PR body, the dry-run listing and the supervisor
  (which reads it from the lock).
- `think_for`: Ollama's `think` for the listed categories only (off by default; recorded per draw).

### Stage 4: harness fixes (A1 to A3)
- **A1, `strict_blocks`.** A SEARCH/REPLACE block without its own `FILE:` line is attached to the previous `FILE:`
  line when nothing but blank lines or code fences stands between the two blocks; otherwise the draw is refused at the
  gate `parse` with the reason. Invariant in strict mode: as many edits as SEARCH markers, or a refusal. A run frozen
  without the switch keeps the old parser (the night waves keep it too). A block that is not closed before the next
  one starts, or that is cut at the end of the answer, is refused too. A `FILE:` line is found as the default parser
  finds it (anywhere in the line), with markdown around it removed (`### FILE: a.py`, `1. FILE: a.py`,
  `**FILE:** a.py`), so strict parsing never refuses a block the default parser reads with its own `FILE:` line; a
  divider is a whole `=======` line; a code fence between two blocks whose info string names another file makes the
  second block ambiguous. On loop 1's 548 stored draw texts (26 Dec, 08:59 UTC): 519 parse with the default parser,
  3 of them fail strict parsing (the 3 unclosed blocks below), and 1 is read differently (LM-M10 a1-c0, where the
  default parser took the end of a 25-character `=====` docstring underline for the divider).
  **Read on loop 1's stored draws** (read only, 26 Dec 2026, 07:50 UTC, after its attempt 2): of 468 junior draws
  (300 at attempt 1, 168 at attempt 2), 10 had a block ignored without a word (25 blocks). In 7 of them (22 blocks)
  the block had no `FILE:` line of its own: strict parsing attaches it. In 3 (3 blocks) a block was not closed (cut
  at the end, or not closed before the next one): strict parsing refuses the draw at `parse`. None of the 10 passed
  every gate (8 stopped at `acceptance`, 2 at `apply`). Apart from them, 8 draws with a block the parser could not
  read were already refused at `parse`, with the reason. The dry run had 1 silent draw, the cross-repository run none.
- **A2, `lint_new_files`.** A check whose command carries a lint allow-list (`-A <lint>` after `--` for clippy) is run a
  second time when the edit creates a file: the allowed lints become warnings (`-W`), `-D warnings` is dropped, the
  lint levels are capped at warnings (`--cap-lints warn`, so a crate that denies warnings still compiles its library and
  lints the new file) and the output is JSON. The pass is decided on the parsed diagnostics: a warning or an error
  whose primary span lies in a created file fails the gate `checks`; a non-zero exit caused only by lints of base
  files does not; a timeout, or a non-zero exit with no diagnostic or with a compile error, checked nothing and fails.
  Findings in files of the base tree stay allowed. (Loop 2's Rust tasks carry no clippy allow-list, and no crate root
  of their repository denies warnings at their base commit.) Tested with a fake `cargo` on a toy crate whose library carries the allowed lint, and
  once with the real `cargo clippy` (see stage 5, "Real tools, once").
- **A3, `doc_check`.** `selfcheck` warns (`warn`) or refuses (`refuse`) a task whose guide asks for a doc comment or a
  docstring while its acceptance check tests none (a heuristic on the texts; configurable). An anchor or a reserve
  task is never refused: the frozen sets cannot be edited.

### Stage 5: deterministic tools after the edit (D), switch `post_edit_tools`
- After the junior's edit and before the gates: `ruff check --fix --select F401,F841,I001` and `ruff format` on the
  changed Python files, `cargo fmt` for the changed Rust files. Only the changed files; only tools present in the
  task's own environment (`{python} -m ruff`, the task's `{cargo}`); a time limit; no network (the sandbox).
- A tool runs on an existing file only when the base version of that file is already clean for that tool (a new file
  always qualifies); otherwise it is skipped with the reason, so that a tool never rewrites code the junior did not
  touch.
- `selfcheck` refuses a task when a switched-on tool that would run on one of its files is not in its environment
  (`{python} -m ruff` or `tools.ruff`; `tools.cargo`, or `cargo` on the sandbox's PATH when the task's `env` names a
  `CARGO_` variable): a tool must never do nothing in silence. A probe that fails during a run is tried again for the
  next draw. A tool that does not end normally (ruff check: an exit other than 0 or 1; ruff format and cargo fmt: not
  0; a timeout) is recorded as `error` with every run's exit code (one per crate for cargo fmt), and what that run
  changed is dropped; the PR line says "error". On loop 2's five task files (read only, 26 Dec): every task with a
  Python file finds ruff 0.17.8 in its own environment (HM 21, LM 11, ONC 22, QC 22, RS 7 tasks) and every task with a
  Rust file finds `cargo fmt` (RS 15 tasks, `tools.cargo`). The tools run in a throw-away copy and only the changed files are copied back (`cargo fmt` also formats
  other modules).
- Two measures per draw: the gates on the raw edit (under `raw`) and on the tool-fixed edit (the draw's own fields:
  success counts on it). The receipt reports "junior alone" and "junior + tools" side by side (also for the anchor
  set); the PR body says which tools ran and which changed the diff. Only the files a tool was allowed to change and
  did change are copied back (`cargo fmt` formats the whole crate in the copy).
- **Real tools, once** (26 Dec 2026, scratch directory, fake model): real `cargo fmt` and `cargo clippy` (1.96) and
  real ruff (0.17.8) through the runner. The new test file was formatted; a `lib.rs` that was not rustfmt-clean at the
  base was edited by the junior, skipped by `cargo fmt` and not copied back; the second clippy pass reported
  `needless_range_loop` on the new file only (the same lint in `lib.rs` stayed allowed); ruff removed an unused
  import and reformatted a signature, so the draw passed with the tools and failed without them. The test suite
  itself uses fake `cargo` and `ruff` executables.
- Ruff marks the fix of F841 unsafe. The owner's command is run as written, without `--unsafe-fixes`: an unused
  variable is left to the gate `checks` and to the mechanical repair.

### Stage 6: mechanical self-repair, attempts 2 to 5 (B), switch `self_repair`
- Layout: the mechanical attempts are rounds inside the first review round. Draw files `a1-c*` (attempt 1), then
  `a1r1-c*`, `a1r2-c*`, `a1r3-c*` (attempts 2 to 4); `a2-c*` stays the frontier-feedback attempt (attempt 5 at
  most). Each draw records its physical attempt (1 to 5), which also sets its seed.
- After attempt 1, when no draw passed every gate and the furthest draw failed a gate whose output is not hidden
  (allow-list: `parse`, `apply`, `policy`, `scope`, `checks`; `acceptance` only when the task shows it), the junior
  gets that output, cut to the failing lines (at most about 1,500 tokens, taken from the whole output at gate time),
  with the original files again. A draw that fails only the hidden acceptance or the mutation goes straight to the
  frontier review. Two rounds in a row with the same normalised output stop the repair. A line of a hidden file is
  never sent (fail-closed backstop).
- `selection/a1/<task>.json` is written only when the repair rounds end; it names the round of the selected draw.
  The frontier review, the feedback and the second review keep their files and their rules.
- Outcomes do not change: a success after a mechanical repair is `corrected` with `corrected_by: mechanical`; after
  the frontier's feedback `corrected_by: frontier`. The receipt reports both apart, with tokens and GPU seconds of
  every round. The PR body and the commit message say which one it was.
- Supervisor: a new step `repair-<set>` runs the same runner command while repair rounds are due, with no frontier
  wait in between; the review item appears only when the rounds of the set are over.
- The anchor set keeps attempt 1 only (its direct rate is the primary measure of the gain).

### Stage 7: draft pre-registration of loop 2
`PREREG_LOOP2.md`: tasks, anchors, the 10-task check, targets, what is reported, kill criteria.

## The gain check before loop 2 (10 tasks)

On the 10 reserve tasks of loop 1 (never run, never used for training), frozen as main rows (`set` removed,
`--shape free`: a run of reserve rows counts nothing): arm 0 = the loop-1 harness at commit `171fbb13` with the loop-1
settings; arm 1 = this harness with [loop2_switches.json](loop2_switches.json). Same model, same seeds, the same review
rubric, the reviewer blind to the arm (a file with the guide, the description and the final diff only). Arm 1 is used
for loop 2 if it does at least as well as arm 0 on direct success after review, has no more false descriptions, and
costs at most twice the model seconds.
With 10 tasks nothing is proven: the check only decides which harness loop 2 uses. Details: `PREREG_LOOP2.md`.

## What stays for later

- The judge (JEPA-X²): replay and calibration on the stored loop-1 draws after loop 1 is sealed (Amendment 2 (g)).
- The generator: a LoRA distillation after loops 1 and 2, pre-registered with the anchor and reserve sets held out
  and a modest threshold (+5 points of direct success on the anchors). Not in loop 2.
- A tool that blinds the review of the two arms (today a procedure in `PREREG_LOOP2.md`).
- The supervisor's checkout is moved to the merged `main` only after loop 1 is sealed.
