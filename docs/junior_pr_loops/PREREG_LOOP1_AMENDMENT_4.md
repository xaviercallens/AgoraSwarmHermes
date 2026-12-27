# Loop 1 pre-registration: Amendment 4 (25 December 2026, before the loop file is frozen)

Written on 25 December 2026, about 10:15 UTC, for the coordinating session, **before the loop file is frozen and
before any draw of loop 1**. It adds to `PREREG_LOOP1.md` (Amendments 1 and 2 and the addendum) and to
`PREREG_LOOP1_AMENDMENT_3.md`. It changes one setting of section 2 (the room kept for the correction round, see (c)),
what the `apply` gate accepts (the create rule, (a)) and what the `public` gate refuses (a private name inside a
public name, (b)). It changes no success definition, target or kill criterion. The create rule can only raise the
number of draws that pass `apply`; the receipt reports those draws apart, see (a). Amendment 3 (a) says: if the cross-repository validation run
shows a harness defect, the harness is fixed before the loop file is frozen and the change is recorded. That run
showed two defects. This file records the fixes.

## The evidence: the cross-repository validation run

Run directory `junior_loop_L1_crossrepo` (10 tasks, 2 per repository, outside the 100), harness commit `3be8d96`
(code fingerprint `69b6c5314ee6…`, `tasks.lock.json`; fingerprint with the generation settings `cea643baf8f8…`).
The counts below were read from the draw records `draws/<task>/a<attempt>-c<candidate>.json` of that directory.

| | draws | passed every gate | stopped at `apply` | stopped at `parse` | stopped at `checks` | stopped at `acceptance` |
|---|---|---|---|---|---|---|
| attempt 1 (10 tasks, K = 3) | 30 | 15 | 3 | 1 | 8 | 3 |
| attempt 2 (5 tasks, K = 3) | 15 | 4 | 6 | 0 | 5 | 0 |

The brief that asked for this amendment counted 6 of 30 first-attempt draws at `apply` or `parse`. The draw
records hold 4. This file uses the records.

## (a) Edit-format rules, and the create rule

### What the run showed

- **A note of the harness copied as file text.** Six draws stopped at `apply` with "SEARCH text given for a file that
  does not exist": 3 in attempt 1 (2 on `ONC-I01`, 1 on `QC-I02`) and the 3 of `HM-I01` in attempt 2. In all six,
  the SEARCH section is the harness's own note, which the prompt printed *inside* the FILE block of the file to
  create: `(this file does not exist yet: create it with an empty SEARCH section)`. In all six, REPLACE holds a whole
  new file (19 to 56 lines), the file is one the task allows, and the block is the only one for that file.
- **SEARCH taken from the previous answer.** The three draws of `LM-T01` in attempt 2 stopped at `apply` with "SEARCH
  text not found exactly once". The reviewer had asked to replace one of the two examples that the first answer
  added. In all three draws, SEARCH holds lines that the first answer added (draws 1 and 2 copy them, draw 0
  copies them with one symbol changed), not lines of the original file. The first answer was never applied: every
  draw starts from the base commit.
- The `parse` failure (`LM-T01`, attempt 1, draw 2: no edit block) has another cause and is not addressed here.

### The prompt (what the junior is told)

1. The system prompt and every task prompt state the two rules, word for word:
   - "SEARCH must copy text of the ORIGINAL file as shown in this prompt, never text of an earlier answer."
   - "To create a new file, leave SEARCH empty and put the whole file in REPLACE."
2. The correction prompt says that the first answer was not accepted and was NOT applied, and that the files shown
   are the original files. It labels the first answer as "your previous answer (NOT the current file content)". It
   repeats both rules right before the reviewer's feedback.
3. A file that does not exist yet is shown as one line, outside any FILE block. No note is printed inside a FILE
   block any more.
4. The edit format of the night waves (`ow_autonomy.EDIT_FORMAT`) is not changed. The rules are text of the junior
   loop only (`junior_loop.EDIT_RULES`).

### The create rule (decided here)

**Rule.** A block whose file does not exist and whose SEARCH is not empty is read as the creation of that file, with
its REPLACE as the whole content, when all three hold: the file is an allowed file of the task, the block is the only
block for that file in the answer, and REPLACE is not blank. The `apply` gate then records
`created_from_nonempty_search: true` and the file in `created_files`. Every other block with a non-empty SEARCH for a
missing file is refused, as before, and the refusal now says why (not an allowed file, several blocks for it, or a
blank REPLACE).

**Why this choice, and not "keep refusing".** In the six measured cases the junior meant "create this file with this
content" and wrote the whole file. The mistake was in the format, and the format note of the harness caused it.
Refusing it measures the harness's note, not the junior's change. The rule opens no way around a gate. The created
file goes through every later gate unchanged: the diff policy (`validate_diff` is not changed: a regular new file,
at most 100 changed lines and 5 files), the public-text check, the scope, the repository checks, the acceptance
check and the mutation check. The rule is narrow: an allowed file, one block, a non-blank REPLACE. It is opt-in in
`ow_autonomy.apply_edits`, so the night waves keep refusing.

**Known limit.** If a junior writes a fragment as REPLACE for a missing file (for example a piece of its own earlier
answer), the file is created from that fragment. The later gates judge it like any other candidate.

**How it is counted.** A draw that passes through the create rule is counted like any other draw (direct or after
correction). It is the harness reading the junior's text, not a frontier edit. The receipt lists these draws under
`create_rule` (`draws`, `passed`, `by_draw`), so that every rate can be recounted without them. The draws of the
cross-repository run were not run again under this rule. Nothing here says how they would have done.

**Open point: the training export.** `export-training` takes the text of a draw as it was written. A draw that passed
through the create rule would then be a positive example whose SEARCH section is malformed. Before the first export
after loop 1, `TRAINING_PROTOCOL.md` must say whether such a draw is exported as it is, exported with an empty SEARCH,
or not exported. Until then the rows can be found through `create_rule.by_draw`.

**Clearer refusal.** A SEARCH that is not in the file is still refused. The detail now says: "the text is not in the
original file as shown in the prompt (SEARCH must copy that file exactly, never text of an earlier answer)". When an
earlier block of the same answer already changed the file, it says "the file as left by the earlier blocks of this
answer". A SEARCH that matches more than once, up to trailing whitespace, is reported as "not unique".

## (b) The private-name check does not block the target repository's own name

**What happened.** In the cross-repository run, the `prs --open-prs` step refused the two PRs of one target
repository with `forbidden_name`. A private repository name of the owner is a substring of that repository's public
name, and every hit lay inside that public name. This was reported by the coordinating session. The run directory
holds only the PR records of a later `prs` invocation (`invocations.jsonl` lists two `prs` invocations).

**Rule.**

- A private name (of `--private-names-file`, the host name or the VM user) is still found as before:
  case-insensitive, as a plain substring. So a private name glued to other words is still found.
- One occurrence is ignored only when it lies wholly inside an occurrence of a **public name** that stands on token
  boundaries. A token is a run of letters, digits, `-` and `_`. "On token boundaries" means that the public name is
  neither preceded nor followed by one of those characters. Public names are the task's own repository, as
  `owner/name` and as bare `name`, and the repositories listed in the new optional `--public-names-file` (options of
  `attempt`, `frontier` and `prs`; one name per line, `#` starts a comment line; a missing file is refused before
  anything runs).
- The text is refused when any occurrence is not covered. A public name equal to the private name covers nothing.
- On a diff, as before, a private name that already stands in a removed line is the repository's own text. It now
  counts as standing there only when it stands outside the public names. So a removed line that holds the public
  name does not excuse a new standalone private name.
- The rule applies everywhere the check runs: the `public` gate of every draw, the re-check of the diff before a push,
  the PR title, body and commit message, and the review packets sent over AMCP (there with the task's own repository
  only). It changes nothing else. `--open-prs` still needs `--private-names-file`, names are still reported by
  position and never echoed, and paths, e-mail addresses and secrets are checked as before.
- The supervisor does not pass `--public-names-file`. The target repository's own name needs no file.

## (c) Harness fingerprint and settings

- Harness files changed: `junior_loop.py`, `ow_autonomy.py`, `run_junior_pr_loop.py`. Not changed: `scrubber.py`,
  `run_ow_autonomy_wave.py`. Outside the harness files: `junior_loop_review_queue.py` (the review packet, (b)).
- Harness code fingerprints (`junior_loop.harness_fingerprint` over the five harness files):

  | commit | fingerprint |
  |---|---|
  | `3be8d96`, the cross-repository run | `69b6c5314ee6cb88b9050141cb0bafa5449bb049d7d9133621c65989bba65398` |
  | `40813f2`, main before this amendment (the addendum to Amendment 2) | `69139a34a62f1f06527454e42e3a37445999b36903f2133226be4677904231fc` |
  | the commit that holds this amendment | `e24eb520925a44d66c84c9953cf770106a22499708142de3a3259196c69b9c40` |

- The system prompt changed. Its sha256, written to `run_config.json` at the first model call, goes from
  `4b8f5c443b36…` to `8739d5bd6e93…`. So the fingerprint with the generation settings changes too.
- **Setting of section 2 changed:** room kept for the correction round: **1800 tokens** (was 1650). A first-attempt
  prompt may now use at most **4000 estimated tokens** (was 4150). Reason: the correction round now repeats the rules
  and says that the first answer was not applied. Its largest addition, with a full copy of the first answer, feedback
  at its limit and the longest gate summary, grows from 1576 to 1703 estimated tokens. The test
  `test_first_prompt_keeps_room_for_the_largest_correction_round` checks the new value.
- A first-attempt prompt grows by about 127 estimated tokens (system prompt +63, task prompt +64), and by about 148
  when the task has a file to create. Under the old harness, the ten cross-repository first prompts used at most
  2,688 estimated tokens.
- **Consequence.** The prompt and the cap changed, so the 130 records of the loop file pass `selfcheck` again on this
  harness before the freeze.
- The cross-repository run (outside the 100) ran on `3be8d96`. Its results stay as they are: not re-gated, not
  re-counted, reported as Amendment 3 says.
- **Loop 1 is frozen from the commit that holds this amendment** (on `main` once merged). The freeze record carries
  its harness fingerprint. The supervisor's harness check then holds the pilot and the other 90 tasks to it.
