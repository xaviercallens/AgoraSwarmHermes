# Guided junior PR loops: how to run

- Plan: [PLAN.md](PLAN.md). Pre-registration of loop 1: [PREREG_LOOP1.md](PREREG_LOOP1.md).
- After a loop: [TRAINING_PROTOCOL.md](TRAINING_PROTOCOL.md). Reviewing: [REVIEW_RUBRIC.md](REVIEW_RUBRIC.md).
- Running a loop for days (supervisor, restart of the VM, AMCP status, reviews by other agents): [OPERATIONS.md](OPERATIONS.md).
- Code: `src/agora_control/junior_loop.py` (rules, no subprocess), `scripts/run_junior_pr_loop.py` (runner),
  `scripts/run_junior_pr_loop.sh` (launcher: a capped cgroup and a cleared environment).
- It reuses the open-weight autonomy waves (`docs/ow_autonomy/README.md`): the SEARCH/REPLACE path,
  `validate_diff`, the network-less sandbox, the loopback-only `LocalOllamaClient`. None of them is weakened.

The harness was changed after the incident of 24 Dec 2026: see [Incident of 24 Dec 2026 and guards](#incident-of-24-dec-2026-and-guards).
The dry run of 25 Dec 2026 ran on commit `37f2340` ([DRYRUN_REPORT_2026-12-25.md](DRYRUN_REPORT_2026-12-25.md)).
The harness changed again after it: the agreement control and the review `source` (Amendment 2 of the pre-registration).
Nothing has been run with the real model on this version of the harness.

## The task file

One JSON object per line. Example with two invented tasks: [example_tasks.jsonl](example_tasks.jsonl).

| key | meaning |
|---|---|
| `id` | short name, letters, digits, `.`, `_`, `-` |
| `loop` | 1 to 10 |
| `repo`, `base_branch`, `base_sha` | target repository, its branch (default `main`), the full base commit |
| `category` | `maintenance`, `tests` or `improvement` |
| `specialisation` | `lean`, `rust`, `bio`, `quantum` or `python` |
| `set`, `pilot` | `main` (default), `anchor` or `reserve`; `pilot: true` for a pilot task. Written by `draw-sets`. In a dry-run file: leave `set` out, or write `dryrun` |
| `allowed_files` | 1 to 5 files the junior may change. Each must be allowed by the diff policy |
| `context_files` | optional `{path, lines}` excerpts shown to the junior, to keep the prompt small. `lines` is `[start, end]` or several ranges `[[s1, e1], [s2, e2]]` (1-based, in file order, not overlapping, at most 8) |
| `guide` | what to change and why. No solution in it (same rule as feedback) |
| `checks` | the repository's own checks: `{name, cmd, timeout_s}`. `cmd` is a list, not a shell line. `name` is cut at 60 characters; it is the label in the PR's table of checks, so keep the first 60 characters distinct |
| `acceptance` | `{cmd, files, visible, timeout_s, expect_base, tool_probe}`. `files` are written into the sandbox only. Hidden unless `visible: true`. `expect_base` and `tool_probe` are optional: see "The designed failure" below |
| `mutation` | needed for `tests`: `{path, search, replace}`, a seeded mutant of the code under test. `path` may be an allowed file: see "Controls in the file of the code under test" below |
| `pr_title`, `pr_body` | written by the frontier. The runner adds who produced the change, the checks and the contract |
| `cluster` | repository plus file or function; default `<repo>::<first allowed file>`. Used for the anchor set and the training split |
| `prepare`, `prepared_dirs` | trusted set-up commands on the base tree, and the directories they build (linked into the sandbox) |
| `env` | extra variables for the sandbox. No provider key name, no `PATH`, no `HOME` |
| `tools` | optional `{name: absolute path}`: the task's own executables. `{name}` as a whole argument of a command is replaced by the path |
| `agreement` | optional `{cmd, files, timeout_s}`: a behavioural agreement check, hidden from the junior. See "The agreement control" below |

**Tools per task.** A repository may need its own interpreter or toolchain. `"tools": {"python": "<venv>/bin/python"}`
makes `{python}` mean that interpreter in the task's `checks`, `acceptance`, `tool_probe` and `prepare` commands.
Without it, `{python}` is `--test-python` (default `~/venv/bin/python`). A placeholder other than `{python}` must be
defined in `tools`, or the file is refused. `selfcheck` refuses a task when a tool path, or the program of a check,
of a probe or of the acceptance check, is not an executable on the machine: nothing is run for that task.
The sandbox has no network, a temporary `HOME` and `PYTHONPATH=<tree>:<tree>/src`.

**The designed failure.** `selfcheck` needs the acceptance check to fail on the base tree. A check also fails when
its tool is missing, and that proves nothing. Two optional fields close this gap:

- `acceptance.expect_base`: a regex, or a list of regexes. When the check fails on the base tree, every one must match
  its output (stdout and stderr together, the last 20,000 characters, multi-line search). Without a match the task is
  refused with "acceptance fails on the base tree for another reason than the designed one".
  A regex that matches an empty output is refused in the file.
- `acceptance.tool_probe`: a command (a list of strings), or a list of commands, that must succeed on the base tree
  before the acceptance check runs. Example: `["{python}", "-m", "ruff", "--version"]`.

Both are hidden from the junior. Old task files stay valid. `validate --strict` and `freeze --strict` print a warning
for each task that has neither, and `freeze --strict` writes the list into `tasks.lock.json`. It is a warning, not a refusal.
Without `expect_base`, `selfcheck` still refuses a check that ends with return code 126 or 127 (command not found).

**Controls in the file of the code under test.** In a Lean module the controls sit next to the definitions, so a
`tests` task may have to edit the file that the mutant changes. `mutation.path` may therefore be an allowed file.
The rule is then: the mutation's `search` text is the region the candidate must leave alone. After the candidate's
edit it must still be in the file exactly once. If it is not (rewritten, removed or repeated), no mutant is made,
the `mutation` gate is recorded as `not_run`, and a gate that did not run never passes. Make `search` as long as the
region to protect. When `mutation.path` is not an allowed file, nothing changes: a `search` text that does not
apply is a defect of the task and the gate is `failed`.

**The agreement control.** After the gates, the draws of an attempt that passed every gate are grouped by their
normalised result, with no model call. For each allowed file, the content after the edit is put in a class: a Python
file (`.py`, `.pyi`) by its syntax tree without positions, so formatting and comments do not matter (a docstring does);
a Python file that does not parse and every other file by its text with line ends, trailing white space and runs of
blank lines normalised. Two draws agree when every allowed file is in the same class. The selected candidate is the
earliest draw of the largest group; between groups of the same size, the group whose earliest draw comes first
(`rule: agreement_then_first`). Its status is `AGREED` (at least two passing draws in its group) or `SINGLE`.
The control accepts and rejects nothing: a draw that failed a gate is never selected, a draw that passed is never
refused, and the review decides as before. A run whose `run_config.json` has no `selection_rule` was started before
the control and keeps `first_passing`. With `--judge-scores` the old rule `judge_ranked` applies and the groups are
still recorded (no score is used in loop 1).

A task may add a **behavioural** check, the form GWAYA uses: `"agreement": {"cmd": [...], "files": {...}, "timeout_s": 120}`.
`cmd` is a differential command written by the frontier. It runs in the sandbox once per pair of passing draws whose
results differ as text: the working directory is the tree of the first candidate, and the tree of the second one is
a throw-away copy at `.agreement_other/` (a dot directory, so test collectors skip it). `files` are written into the
first tree only, like acceptance files. Exit 0 means "same behaviour on the inputs the command generates": the two
draws are then in one group. Any other end, a timeout included, means "different". Each pair result is kept in the
selection record; the groups are the connected components of "agree". `selfcheck` runs the command on the base tree
against a copy of itself, where it must exit 0, and refuses a task whose command is not an executable.
The command and its files are hidden like the acceptance check: never in a prompt, a review file or a PR, and
feedback that quotes one of their lines (25 characters or more) is refused.

**File times in a sandbox copy.** Checks run on a copy of the cached worktree, and the copy keeps file times.
A file no candidate touched keeps the time of the worktree's checkout, which can be older than the last build of
another tree in a build directory the copies share (the Cargo target directory is one per repository). A tool that
goes by file times would then test this tree with that binary. Every copy therefore gives the time of the copy to
the task's allowed files and to the file its mutant changes; a task needs no `touch` check for them. Other files
keep their times: a task whose result depends on another file that differs between two base commits of one
repository must still say so in its checks.

The prompt holds the guide, the context files and the allowed files. It must fit the context:
`--num-ctx` (default 8192) minus `--num-predict` (default 2048) minus a margin gives a budget of
5800 estimated tokens, of which 1800 are kept for the correction round (1650 before Amendment 4). Use `context_files` with
line ranges to show a part of a large file. Several ranges of one file are shown as several blocks, each with
its own line numbers. `selfcheck` reports a task whose prompt is too large, and a range that starts after the last line.

## Commands

All of them take `--loop N` or `--run-dir DIR` (default
`/mnt/disks/disk-socrateai-local-1/agora_control/verified_runs/junior_loop_L<N>`), `--cache`,
and most take `--only all|main|pilot|anchor|reserve`, `--task-ids a,b` and `--dry-run`.
`--remote-base` is `https://github.com` by default. A local path or a `file://` URL is refused unless
`--allow-local-remote` is given (tests).

| command | what it does | changes |
|---|---|---|
| `draw-sets --inventory F --out T --seed S` | draws anchor, reserve and pilot from an inventory. `--dryrun-receipt R`: refuses an inventory that holds a task id of the dry run | writes T once |
| `validate --tasks T` | checks the file, prints its sha256. `--strict`, `--dryrun-receipt R` as for `freeze` | nothing |
| `freeze --tasks T` | copies T into the run directory, locks its sha256. `--shape dryrun` for the 5-task dry run. `--strict`: warns about tasks without `expect_base` and `tool_probe`. `--dryrun-receipt R`: refuses a loop file that holds a task id of the dry run. Freezing the same file again does nothing, unless the harness code changed and the junior was not called yet: the lock is then renewed and `selfcheck` is to run again | run directory |
| `prepare` | runs the tasks' `prepare` commands on the base tree (network allowed) | cache |
| `selfcheck` | tools are there, checks pass, tool probes succeed, acceptance fails for the designed reason, mutant applies, an agreement check exits 0 on base against base, prompt fits: on the base tree | `selfcheck.json` |
| `attempt --attempt 1 --hard-stop ISO` | K draws per task, then the gates, then the agreement control, then the review files. Stops | draws, selections, review files |
| `attempt --attempt 2 --hard-stop ISO` | one more round for tasks reviewed `defect`, with the feedback | same |
| `frontier --patches DIR` | applies `<task id>.patch` or `<task id>.proposal` through the same gates | `draws/<task>/frontier.json` |
| `prs` | lists the PRs that would be opened | nothing |
| `prs --open-prs --private-names-file F` | pushes branches and opens PRs (`--draft` for drafts; the dry run needs it) | target repositories |
| `collect` | reads state and CI of the loop's PRs | PR records |
| `merge-reviewed --loop N` | merges loop PRs that meet every condition | target repositories, `merges.jsonl` |
| `report` | metrics so far | `report.json` |
| `seal [--export-training]` | final receipt, once | `receipt_loop<N>.json` |
| `export-training [--out DIR]` | training rows, split by cluster | new directory |
| `gain --previous R1 --current R2` | paired change on the anchor set of two sealed receipts | prints, or `--out` |

`--dry-run` lists what the command would do and changes nothing.
For `attempt` it calls no model, takes no lease and clones nothing.

Exit codes: `0` done. `2` refused (bad input, changed frozen file, missing or wrong reviews, a local remote).
`3` started and stopped early: run the same command again. `4` a git, gh, rsync or prepare command did not end
in time and its process group was killed: do **not** run the command again before the two checks of the
incident section. `75` never started (PAUSE file, GPU lease
held by someone else, another Ollama model resident, VRAM under the floor, hard stop past).

`seal` and `report` take `--dryrun-receipt R`. The receipt then says what changed in the harness since the dry run,
and the command is refused when a task id of the dry run is in the loop: a dry-run task is never counted.

**Switches of loop 2.** `freeze --switches FILE` (and `validate --switches FILE`) reads a JSON object of switches and
refuses an unknown one. `freeze` writes them into `tasks.lock.json` with the task file; they cannot change after the
first model call (`--refreeze` before it). The first model call copies them into `run_config.json`. A run frozen
without `--switches` has every switch off: the harness of loop 1. The switches of loop 2 are in
[loop2_switches.json](loop2_switches.json); what each one does: [IMPLEMENTATION_PLAN_LOOP2.md](IMPLEMENTATION_PLAN_LOOP2.md).

## Launch commands

Use the launcher. It starts the runner inside a capped cgroup
(`systemd-run --user --scope -p MemoryMax=8G -p TasksMax=400`; change with `JUNIOR_LOOP_MEM`, `JUNIOR_LOOP_TASKS`)
and clears the environment, so no provider key can reach the run.
Set a hard stop in UTC with `+00:00`. Stop everything with `touch ~/ops/PAUSE`.

First the dry run of 5 tasks (one repository, one specialisation), in its own run directory.
Every command of the dry run names that directory with `--run-dir`.

```bash
cd <AgoraSwarmHermes checkout>
D=/mnt/disks/disk-socrateai-local-1/agora_control/verified_runs/junior_loop_L1_dryrun
T=/mnt/disks/disk-socrateai-local-1/junior_loops/loop1/dryrun_tasks.jsonl

scripts/run_junior_pr_loop.sh validate  --tasks $T --shape dryrun
scripts/run_junior_pr_loop.sh freeze    --tasks $T --shape dryrun --run-dir $D
scripts/run_junior_pr_loop.sh prepare   --run-dir $D                 # only if a task has `prepare` commands
scripts/run_junior_pr_loop.sh selfcheck --run-dir $D
scripts/run_junior_pr_loop.sh attempt   --run-dir $D --attempt 1 --hard-stop 2026-12-25T04:30:00+00:00 --dry-run
scripts/run_junior_pr_loop.sh attempt   --run-dir $D --attempt 1 --hard-stop 2026-12-25T04:30:00+00:00
#   read $D/reviews/attempt1/<task id>.md; write one row per task into $D/reviews_attempt1.jsonl
#   (start from $D/reviews_attempt1.template.jsonl; format in REVIEW_RUBRIC.md)
scripts/run_junior_pr_loop.sh attempt   --run-dir $D --attempt 2 --hard-stop 2026-12-25T04:30:00+00:00
#   read $D/reviews/attempt2/<task id>.md; write $D/reviews_attempt2.jsonl
scripts/run_junior_pr_loop.sh frontier  --run-dir $D --patches <dir with frontier patches>   # optional
scripts/run_junior_pr_loop.sh prs       --run-dir $D                 # list only
scripts/run_junior_pr_loop.sh prs       --run-dir $D --open-prs --draft --private-names-file <private_names.txt>
scripts/run_junior_pr_loop.sh collect   --run-dir $D
scripts/run_junior_pr_loop.sh seal      --run-dir $D --export-training     # writes receipt_loop1_dryrun.json
```

A dry-run PR is a draft with the labels `agora:junior-loop` and `agora:junior-dryrun`.
`merge-reviewed` refuses it unless `--include-dryrun` is given.

Then the loop:

```bash
cd <AgoraSwarmHermes checkout>
R=/mnt/disks/disk-socrateai-local-1/agora_control/verified_runs/junior_loop_L1

# once, CPU only
scripts/run_junior_pr_loop.sh draw-sets --inventory <inventory.jsonl> --out <tasks_L1.jsonl> --seed 20261224
scripts/run_junior_pr_loop.sh freeze    --tasks <tasks_L1.jsonl>
scripts/run_junior_pr_loop.sh prepare   --loop 1
scripts/run_junior_pr_loop.sh selfcheck --loop 1

# (a) the pilot of 10
scripts/run_junior_pr_loop.sh attempt --loop 1 --attempt 1 --only pilot --hard-stop 2026-12-26T04:30:00+00:00
#   the frontier writes $R/reviews_attempt1.jsonl (rows for the 10 pilot tasks)
scripts/run_junior_pr_loop.sh attempt --loop 1 --attempt 2 --only pilot --hard-stop 2026-12-26T04:30:00+00:00
#   the frontier writes $R/reviews_attempt2.jsonl
scripts/run_junior_pr_loop.sh report  --loop 1

# (b) the full loop (the pilot draws are kept and not redone)
scripts/run_junior_pr_loop.sh attempt --loop 1 --attempt 1 --only main --hard-stop 2026-12-27T04:30:00+00:00
#   the frontier adds the rows of the other 90 tasks to $R/reviews_attempt1.jsonl
scripts/run_junior_pr_loop.sh attempt --loop 1 --attempt 2 --only main --hard-stop 2026-12-27T04:30:00+00:00
#   the frontier adds its rows to $R/reviews_attempt2.jsonl
scripts/run_junior_pr_loop.sh frontier --loop 1 --patches <dir with frontier patches>
scripts/run_junior_pr_loop.sh attempt  --loop 1 --attempt 1 --only anchor --hard-stop 2026-12-27T04:30:00+00:00
#   the frontier adds the 20 anchor rows to $R/reviews_attempt1.jsonl
scripts/run_junior_pr_loop.sh prs      --loop 1                    # list only
gh repo list <owner> --visibility private --limit 300 --json name -q '.[].name' > <private_names.txt>
scripts/run_junior_pr_loop.sh prs      --loop 1 --open-prs --private-names-file <private_names.txt>
scripts/run_junior_pr_loop.sh collect  --loop 1
scripts/run_junior_pr_loop.sh seal     --loop 1 --export-training --dryrun-receipt $D/receipt_loop1_dryrun.json
```

If the harness changed after the pilot, also run the reserve tasks
(`--only reserve`, attempts 1 and 2) before `seal`: they take the place of the pilot tasks.

Merging is a separate step for the frontier session (see [PLAN.md](PLAN.md)):

```bash
#   the frontier writes $R/reviews_merge.jsonl after reading each PR and its CI
scripts/run_junior_pr_loop.sh merge-reviewed --loop 1 --dry-run
scripts/run_junior_pr_loop.sh merge-reviewed --loop 1 --max-merges 5
scripts/run_junior_pr_loop.sh collect        --loop 1   # also checks the default branch after each merge
```

## Files of one loop

In the run directory:

- `tasks.frozen.jsonl`, `tasks.lock.json`: the frozen task file and its sha256.
- `selfcheck.json`, `prepare.json`, `run_config.json` (the generation settings of the first run).
- `invocations.jsonl`: one row per command that worked on the cache (clone, sandbox, push), with the resource
  caps it ran under. `resource_caps` is also in `tasks.lock.json`, `selfcheck.json`, `prepare.json`, each phase
  summary, each draw (`gate_caps`), `report.json` and the sealed receipt.
- `requests.jsonl`: every model request (endpoint, model asked and returned, tokens, seconds, seed).
- `prompts/<task>/a<attempt>.txt`: the exact prompt.
- `draws/<task>/a<attempt>-c<i>.json`: one file per draw: text, diff, each gate, commands with their
  output tail, tokens, seconds, seed, model digest, harness fingerprint. `frontier.json` for a frontier patch.
- `selection/a<attempt>/<task>.json`: the selected candidate, the rule, the agreement groups, the status of the
  selected draw and the pair results of a behavioural check. Each draw file holds `result_classes` and its own
  `agreement` record. `reviews/attempt<N>/<task>.md` (with the table of the groups), `reviews_attempt<N>.template.jsonl`.
- `reviews_attempt<N>.jsonl`, `reviews_merge.jsonl`: written by the frontier. A review row may carry
  `"source": "remote"` when it was taken from a signed AMCP verdict of another AI coding agent (off by default,
  see [OPERATIONS.md](OPERATIONS.md)); the receipt (`remote_reviews`), the PR record and the PR body then say so.
- `prs/<task>.json` and `.body.md`, `pr_state.json` (the caps), `merges.jsonl` (chained log).
- `phases/*.json`: one summary per model phase (lease seconds, stops, VRAM).
- `report.json`, `receipt_loop<N>.json` (sealed), `training_export/`. The receipt's `agreement` section is
  reported only: selected candidates per status, and the rate of `ok` reviews for `AGREED` and for `SINGLE`
  with Wilson intervals. An older receipt has no such section and stays valid.
  The sealed receipt keeps the state at the seal. A merge made later is in `merges.jsonl` and in a later `report`.

Written only by a run with switches (loop 2, [IMPLEMENTATION_PLAN_LOOP2.md](IMPLEMENTATION_PLAN_LOOP2.md)):

- `fewshot.frozen.jsonl`: the past successes of `freeze --fewshot-file` (its sha256 is in the lock).
- With `self_repair`: `draws/<task>/a1r<r>-c<i>.json` and `prompts/<task>/a1r<r>.txt` for the mechanical attempt
  r + 1 (attempts 2 to 4), and `repairs/<task>.json`, the decision after each round of attempt 1 (due or not, and
  why). `selection/a1/<task>.json` is written when the mechanical attempts are over and names the round it selects
  from (`repair_round`). Every draw records its `physical_attempt` (1 to 5), which also sets its seed.
- In a draw: `prompt_extras` (what the switches added to its prompt), `post_edit_tools` and `raw` (the tools that
  ran after the edit, and the gates of the model's own edit), `attached_blocks` on the gate `parse`. In the receipt:
  `switches`, `post_edit_tools` ("junior alone" and "junior + tools") and `self_repair`.

Written by the loop supervisor, when one watches the run ([OPERATIONS.md](OPERATIONS.md)); the runner reads none of them:

- `supervisor_config.json`, `supervisor_state.json`, `supervisor_events.jsonl` (chained log), `supervisor.lock`,
  `STATUS.md`, `supervisor/logs/<n>-<step>.log` (the runner's output of each step), `supervisor/outbox/` (AMCP events
  not yet published).
- `review_requests/` (the packets published for other reviewers) and `reviews_remote/` (their verdicts, the refused
  ones, the reviewer agreement table). A remote verdict is advisory unless the owner's optional policy is on.

## Limits known today

- Checks run with `--test-python` unless the task names its own interpreter in `tools`. The sandbox has no network.
- A build that needs more than the launcher's caps (8 GB, 400 processes and threads) is killed inside the scope.
  Raise `JUNIOR_LOOP_MEM` or `JUNIOR_LOOP_TASKS` for such a repository; the receipts record the caps that were used.
- A prepared directory (for example `.lake`) is linked into every sandbox copy and is writable.
  A candidate's build writes into it. This is tested with a toy command only.
- The sandbox copies the whole tree for every draw that reaches the checks. A large repository makes this slow.
- The public-text check knows machine paths, e-mail addresses, the secret patterns of
  `agora_control.scrubber`, the host name, the VM user and the names in `--private-names-file`. It knows nothing else.
  A private name that stands only inside a public repository name (the task's own, or one of `--public-names-file`)
  is not refused (Amendment 4 (b)).
- GitHub has not been asked whether it accepts the loop's commits with an empty e-mail field.
  `prs --commit-email` gives a fallback. An address given there is published.
- The merge command was tested against a fake `gh` only.

## Incident of 24 Dec 2026 and guards

**What happened.** The repository cache cloned with `git clone --no-checkout --filter=blob:none <remote>`.
On 24 Dec 2026 a helper session ran `selfcheck` with `--remote-base` set to a local directory whose repository
was a **shallow** clone. A partial clone from a local shallow source fetches missing objects from that source,
and each fetch started another one (git fetch, sh, git-upload-pack, pack-objects, and again). There were about
1,050 `git`, 524 `git-upload-pack` and 524 `sh` processes and 11 GB of memory, twice (16:28 and 18:03 UTC).
The kernel killed services of other sessions for lack of memory, the VM was restarted, and the NVIDIA driver
could then not initialise the T4. One `git pack-objects` left behind by a stopped run used a core for 4.7 hours.
git on the VM is 2.34.1, which has no switch to forbid these fetches (`GIT_NO_LAZY_FETCH` came later).
No junior model was called that day, and nothing was pushed. The default remote, `https://github.com`, serves
complete repositories and is not believed to take this path.

**What now prevents it.**

1. **Local remotes are refused.** A `--remote-base` that is not plainly a network address (`https://`, `http://`,
   `ssh://`, `git://`, `host:path`) counts as local: a path, a `file://` URL, anything unknown. It is refused
   unless `--allow-local-remote` is given. With the flag, the source must be a complete repository: a shallow clone
   (`.git/shallow`, or `shallow` in a bare repository) or a partial clone (`remote.*.promisor`,
   `remote.*.partialclonefilter`, `extensions.partialclone`) is refused before any git command starts, with a
   message that names this incident. A local source is cloned whole, never with `--filter`, and with
   `--reject-shallow`, so git refuses a shallow source too. A cached clone is checked against the `origin` it really
   fetches from. The same guard is in `RepoCache.ensure`, which the night waves share
   (`run_ow_autonomy_wave.py wave --allow-local-remote`, used by tests only).
   For an `https` remote the clone command is the same as before.
2. **Every run is capped.** `scripts/run_junior_pr_loop.sh` starts the runner with
   `systemd-run --user --scope --quiet -p MemoryMax=${JUNIOR_LOOP_MEM:-8G} -p TasksMax=${JUNIOR_LOOP_TASKS:-400}`,
   and keeps `env -i`, `taskset` and `-I`. A runaway command then hits the cap of its own run, not the memory of
   the VM. Without a working `systemd-run --user` the launcher prints a warning and falls back to `prlimit --nproc`
   (the user's processes at that moment plus `JUNIOR_LOOP_TASKS`), with no memory cap. The runner does not take the
   launcher's word: it reads `pids.max` and `memory.max` of its own cgroup and writes `resource_caps` into every
   record (see `invocations.jsonl` above). A command that works on the cache outside a capped cgroup logs a warning.
3. **No orphan.** Every git, gh, rsync, prepare and sandbox command runs in its own session with a timeout. On
   timeout, and when the runner is interrupted (Ctrl-C, SIGTERM, SIGHUP), the whole process group is killed, not the
   first process only. A clone that failed or was killed is removed, so the next run does not take it for a good one.
   The launcher turns off git's background garbage collection for the run (`gc.autoDetach=false`). When a command
   started by the launcher ends, anything still in its scope is killed and logged.
4. **A timeout is not retried blindly.** A git, gh, rsync or prepare command that times out ends the whole command
   with exit code `4`. Before running anything again, read:
   `pgrep -c git` and `sudo -n journalctl -k --since "-20 min" | grep -i -E "oom|Killed process"`.

**Also changed then** (found while writing the first real tasks; described in "The task file" above): `selfcheck`
tells a missing tool from the designed failure (`tools`, `tool_probe`, `expect_base`, `--strict`); `context_files`
takes several ranges per file; a mutation may target an allowed file; `--dryrun-receipt` keeps the dry run's tasks
out of a loop.

**What these guards do not do.** They do not make a partial clone from a shallow source safe: they refuse it.
The cap bounds one run; several runs at once each get their own 8 GB. The `prlimit` fallback caps processes only.
A runner killed with SIGKILL cannot clean up: what it started stays inside the capped scope until it ends.

## First launch of the dry run (25 Dec 2026): the GPU lease was never tried

On 25 Dec 2026 at 00:31 UTC the first `attempt` of the dry run, started from commit `01f53d3`, ended at once with
exit code `75` and no draw. Its phase summary says `never_started: "GPU lease busy: {'free': True}"`.
No model call was made. Cause: `Lease.acquire` compared the elapsed time with the allowed wait *before* its first
try. The runner allows a wait of 0, the clock had moved between two readings, so nothing was tried and a free lease
was reported as busy. The earlier tests replaced the whole `Lease` class and never ran that loop.

Fix: one acquisition is always tried. With a positive wait (the night waves) it is tried again every 30 s, at the
same moments as before. `tests/test_junior_loop_lease.py` runs the real class with the real clock on a lease module
and a state file of its own, and the start path of `attempt` through it. The pid written into the lease is the
runner's own.

