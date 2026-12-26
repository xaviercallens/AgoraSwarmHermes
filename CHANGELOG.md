# Changelog

All notable changes of AgoraSwarmHermes (ASH). Earlier releases (v0.1.0 to v0.9.0) are described by their tags and
pull requests on GitHub.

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

### Version
- The package version is 1.0.0 everywhere it is written (`pyproject.toml`, `agora_control.__version__`,
  `CITATION.cff`); before this release they said 0.5.0, 0.1.0 and 0.2.0.
