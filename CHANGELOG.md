# Changelog

All notable changes of AgoraSwarmHermes (ASH). Earlier releases (v0.1.0 to v0.9.0) are described by their tags and
pull requests on GitHub.

## Unreleased

### Added
- **Fast reviews between agy and Claude Code** (skill `agora-fast-review` with `agora_review.py`, `docs/REVIEW_LESSONS.md`): one queue for seven repositories, one
  code per commit, a claim of 2 hours so that two verifiers do not do the same work, the exact diff since the last verdict, and pull requests in conflict sent back
  first. Works with `gh` alone; prints by default, posts only with `--post`, never merges or approves. Ten lessons drawn from 22 coded verdicts.
- **Goal `G6` and loop `L-LADDER-01`: verification ladder and producer/verifier router.** `docs/PLAN_VERIFICATION_LADDER.md` turns the proposal of 30 Dec 2026
  into eight work packages in two lots, with a specification per module; `configs/loops/verification_ladder_loop.yaml` fixes who produces and who verifies
  (Claude Code and agy, never the same family) and the stop criteria. The modules follow in the next bullet. No tier is set.
- **Verification ladder modules and `agora-ctl ladder` commands** (`agora_control.ladder`): levels and proposed-tier stamps, review scope, blind pack, canary, review capacity, scoreboard and producer/verifier pairing, plus abstention in the router (`route_task(..., allow_abstain=True)`); `agora-ctl ladder stamp | scope | pack | verify-pack | canary-seal | canary-reveal | capacity | scoreboard` expose them (exit 0 accepted, 1 refused, 2 invalid input), and the `agora_task` block accepts an optional `verification_kind`. No tier is set.
- **Ladder dispatch: routing from the task card and pairing in `agora-ctl loop plan`.** The `agora_task` block accepts the optional `task_type` and `review_dir` (they need `verification_kind`); `route_task(..., task_type=...)` takes the specialist from the card and keeps the keywords as the fallback (`specification`, `hand_proof` and `final_audit` go straight to the frontier; default `None` changes nothing); `loop plan` adds an advisory `verification` block with the required levels and the `plan_pair` decision, and reads review events with `--review-ledger FILE` (an unusable ledger is exit 2, with or without `verification_kind`). The block never changes `plan.accepted` or the exit code of a plan. No tier is set. Invalid YAML, a duplicate key or a misspelt optional field in the contract is exit 2. A protected `review_dir` rejects the plan like a protected touched path. A `final_audit` is never reported as queued.
- **`agora-ctl ladder canary-status` and the age of the review queue in `ladder capacity`.** `canary-status --ledger FILE [--verifier NAME [--min-found 2] [--window 5]]` prints the detection rates and, for a verifier, whether it may review alone (exit 1 if not) with its number of closed lots. `capacity` gains `--now-utc` and `--max-days`: with either one it also answers `overdue`; without them both new fields are `null` and the exit code is unchanged. No tier is set.
- **AMCP share: answers linked to their request, and a fast `pull`.** `agora_share.py publish --reply-to EVENT_ID` signs the id of the event answered as `in_reply_to`; `inbox --replies-to EVENT_ID` lists only its answers, and `inbox` shows the link. Over GCS, `pull` reads the one object named after the event id (measured: 5.8 s, against more than 110 s for a listing of the whole prefix) and lists the prefix only when that object is missing or fails its signature. Events without the new key are read as before. `docs/REMOTE_SESSIONS.md` says when to use it; the skills are left for a separate change.

### Fixed
- `agora-ctl --help` no longer raises `TypeError`: two help texts had an unescaped `%`.

### Security
- **The statement lock now covers definitions** (`agora_control.lean_lock`): a candidate could keep the text of a theorem, replace a definition behind it by something trivial, and get Tier A from `verify_lean_file`. The
  caller now gives the definitions (`expected_context`); without them, a candidate that declares its own definitions for a locked statement gets no tier. Lean comments are read as Lean reads them (nested, and not
  inside strings): a `sorry` between two strings, or a theorem inside a nested comment, could escape the gate (corpus entry `E7`).
- **AMCP events: the reader checks the lifetime itself.** A signed event with a lifetime over one hour (or NaN), dated more than 30 s in the future, or from an unknown kind of sender was accepted, although the Lean model
  says otherwise for the lifetime. Same limits as HiveMind's transport.

- **The coach obeys `auto_merge_eligible`**: it never read the marker and merged contracts that say `false` (DualScale-OptDL #49 and #53). Without a clear `true` inside the contract it now verifies and leaves the merge to the owner.
  Lean kept in a `.txt` file, or renamed to another suffix, counts as code.

### Added
- **AMCP statements apart from their proofs** (`comparator/`): three statements a human can read on one page, compared with the Lean proofs by `lake comparator` in CI, with three negative controls.
- **KEPA T4 jobs** (`t4_job: kepa_k2_seeds | kepa_k2_knee`, design PR 86): the T4 PR watcher runs KEPA's `scripts/run_k2_t4.sh` from a clone pinned on the commit and script hash of `config/kepa_t4_pin.json`, with the fixed parameters of `agora_control.kepa_t4.KEPA_JOBS` (nothing from the PR body). No start after 15:10 UTC, 4,300 MiB VRAM floor, 4 h timeout. Its verdict is never `pass` without CUDA on a Tesla T4 in the script's `env.json` and every expected epoch completed.
- **KEPA step job `kepa_energie`** (KEPA PR 37 and 38): the pin file can give a job its own commit and script (`jobs` entry) and ask the watcher to fetch (with tags) and check out that commit, detached, before the hash check. The job runs KEPA's `scripts/run_energie_t4.sh` (pilot of amendment 2 to H5, then the E8/Leech second moment), starts no later than 12:00 UTC, and passes only on a Tesla T4 with CUDA and every required step (`tests`, `dump_g1..3`, `analyse`, `second_moment`) written with exit 0. The comment carries a whitelisted summary of the pilot (tier X) and of the second moment.
- **Modest night-dream promotion gates** (owner, 29 Dec 2026): ties with the incumbent pass, shuffled-control margin 0.02 (was 0.08), trap AUROC 0.60 (was 0.80); the margin stays positive, so an adapter no better than shuffled-label training is still refused. A night whose adapters were trained and judged now ends `ok` (`promotion`: none/some/all) instead of `degraded`; the strict defaults stay for other callers.
- **Dream export** (`agora-ctl autonomy export-dream`): the hourly loop's passing answers become supervised examples and a passing answer against a failing one on the same finding a preference pair, appended once to the night dream's training sets (tier C: deterministic gates, no proof). The loop now saves each attempt's prompt.
- **Policy settings `ignore_ci` and `public_only`** (owner, 28 Dec 2026): GitHub CI is not considered, the sandboxed checks of the listener and the coach decide; the hourly loop works on public repositories only.
- **Pre-registrations are structuring for the coach**: a file whose name says pre-registration, protocol or amendment (or a `prereg/` folder) needs the owner's word; on 28 Dec the coach merged HiveMind #1288, a pre-registration, because documentation does not count in the size rule.
- **Fixes after the first live passes**: a dry run of the listener or the coach no longer writes decisions (the first dry run had filled the ledger with 17 rows the live coach would have taken as done); `agora-ctl autonomy void` retracts rows without erasing them; dry-run attempts use no tries; a file where the junior failed twice is skipped for a week; checks that GitHub never started for a billing reason count as no CI, so the coach's own checks apply.
- **Coach calibration** (after a dry run on 17 real pull requests): the size limit counts only lines of code (400 lines, 15 code files; data, receipts and documentation do not count), and one pass posts at most 5 new comments, the rest at the next passes.
- **Coach for pull requests of other projects** (`agora_control/hourly_improve/coach.py`, run by `agora-ctl autonomy listen`): pull requests that ask for it (label `agora:review` or an
  `agora_task:` block) are verified; structuring or large ones are sent back with the rules (label `agora:changes-requested`), private paths in a public description are removed, a branch behind
  its base is updated, and small green ones are merged at the pinned head. AgoraSwarmHermes is review-only. Every decision of the loop, the listener and the coach goes, scrubbed, to the Redis
  short-term memory read by the night dream; the junior does not run in the dream window (00:00 to 05:00 UTC by default).
- **Hourly improvement loop and listener** (`agora-ctl autonomy …`, `src/agora_control/hourly_improve/`, `docs/HOURLY_IMPROVE.md`): once an hour, one of the ten most recently pushed repositories gets a draft
  pull request in which a local open-weight junior fixes **one linter finding** (rules whose safe fix cannot change behaviour); the title and body are generated from the finding and the diff, never from
  the model's words (lesson of the 21 December wave, 3 false descriptions out of 3). A listener re-verifies each such pull request on its own (recorded head, text and diff, linter, sandboxed checks, CI,
  cool-down, caps) and merges inside the owner's dated policy; it watches the default branch after each merge and stops everything if it turns red. Kill switches: `STOP`, `~/ops/PAUSE`,
  `~/ops/NO_AUTONOMY`. Frozen, research-ledger and verifier repositories are excluded by default; physical-safety repositories are draft-only. 100 % coverage; a dry run on real repositories passed.
- **Node fidelity tools** (`agora-ctl node …`, `src/agora_control/node_fidelity/`, `docs/NODE_FIDELITY.md`): count the local definitions a human must read
  for a set of Lean statements; list totalisation traps (junk values) with a guard check for named functions; run preregistered mutants on a copy of a
  Lake project (predictions compared with outcomes, negative control, hash pin, removed-name case not counted as a kill); compare a replayed result with its
  reference; prepare the statement-comparison table with the source column left empty; check the node record (`palier` never set by a tool, credited level
  human only, verifier of another model family, append-only). Tried with real Lean 4.34 on a small project; not yet at Mathlib scale.

## v1.0.0 (26 December 2026): first stable release of ASH and its control center

The guided junior PR loops ran for days on five public repositories (loop 1 sealed: 100 counted tasks, 44 direct,
17 after correction, 39 frontier patches; loop 2 in its pilot). This release puts the control center's tools into
the repository and turns the lessons of loops 1 and 2 into settings. **Every behaviour change is off by default**:
a run frozen or registered before v1.0.0 keeps its behaviour on this harness (golden and differential tests in
`tests/test_junior_loop_v1_settings.py`; `loop2_switches.json` still gives the lock of loop 2).

### Added
- **Control center** (`src/agora_control/control_center/`, `scripts/control_center.py`, unit templates in
  `deploy/control_center/`, OPERATIONS.md section 11): validated append of review rows checked by the run's frozen
  harness; the review claim; the night reviewer (headless frontier session with deny rules, time limit, budget
  cap, tamper check; kill criterion 3 read as a rate with the merge-review findings, which stops merging by
  default); one `update-branch` at a time on strict repositories with a carry-over of `ok` merge rows when the
  changed lines are unchanged; merge rows for validated frontier patches; a hand merge for no-CI repositories that
  refuses while `STOP_MERGING` exists; the lift of a stop caused only by failures of the owner policy's allow-list
  (empty by default). The owner's authorisation is an option with an end date.
- **Owner policy file** (`control_center.policy`): `no_ci_repos` and `known_failures` (by workflow and job), each
  entry with who approved it, when and until when, optionally for named runs.
- **Runner** `update-branch` sub-command, planned by the supervisor with the setting `strict_update_repos`.
- Docs: `docs/junior_pr_loops/IMPROVEMENTS_NEXT.md` (twelve lessons of loops 1 and 2, with evidence and the next
  fix or experiment) and `docs/junior_pr_loops/JUNIOR_MODE_T4.md` (a proposal for a continuous junior mode on the
  T4); OPERATIONS.md section 12 (the new settings).

### Changed (behind settings, off by default)
- `freeze --loop-size N`: a loop of 20 to 100 main tasks keeps the shape `loop` (loop 2 has 50).
- Switch `fewshot_guide_cut`: a few-shot guide longer than 1,500 characters is shown cut instead of left out.
- Kill criterion 4: `collect --kill4-preexisting` (a failure of the same workflow and job already present on the
  merge commit's first parent is recorded, not a break) and `--kill4-rerun` (one re-run of the failed jobs before
  `STOP_MERGING`, followed by check identity; only a SUCCESS re-run passes; 180 minutes from the first failed
  reading at most; owner decision (e) of PREREG_LOOP2); `merge-reviewed --kill4-preexisting` reads the default
  branch the same way, only when its head is one of the run's own merge commits.
- `merge-reviewed --owner-policy`: a PR of an owner-listed no-CI repository with no check at all is merged on its
  `ok` merge row and passing sandbox gates, 30 minutes after its head was pushed, unless the repository shows CI
  for PRs.

### Fixed
- The diff comparison of the live strict-branch updater and frontier-row tools dropped every line starting with
  `---` or `+++` (a removed Lean comment `-- x` is the diff line `--- x`) and lost the file names; the library
  compares the changed lines file by file, in order, and refuses a file without a patch (replayed read-only on
  loop 1: 39 of 39 frontier PRs equal their validated patches, 6 of 6 carried-over rows equal their reviewed
  change). The live copies outside the repository were not changed.

### T4 execution receipts (PR #55)
- **Honest T4 receipts** (`agora-ctl t4-exec`): the device is labelled from what ran (`cuda_t4` only when every
  job's own metrics show the CUDA backend and a CUDA peak above 0); a declared model is kept apart from a loaded
  one, and `model_loaded` is `null` because the P0 null-space proxy step loads no model; the literal ratchet inputs
  are gone and the ratchet is `not_evaluated`; each run writes its own immutable receipt instead of overwriting one
  file.
- **T4 PR watcher**: a torch CUDA preflight before any GPU job (no CUDA: `not_run`, no job, no lease, no receipt),
  per-job VRAM admission (each job's own need, 7,800 MiB for the GPU jobs, so that 4,300 MiB stay free), and
  timeouts that neither hang a head nor abort the pass.

### Known limits
- An EGM refusal race can still spend one of the T4 PR watcher's attempts.
- A direct `t4-exec` on a CUDA GPU that is not a T4 can report `pass`; the receipt then carries the real device
  name.
- The night reviewer's deny rules match command text and cannot block every shell write; the wrapper's tamper and
  ledger checks catch changes to the review files only (OPERATIONS.md section 11, residual risk).

### Version
- The package version is 1.0.0 everywhere it is written (`pyproject.toml`, `agora_control.__version__`,
  `CITATION.cff`); before this release they said 0.5.0, 0.1.0 and 0.2.0.
