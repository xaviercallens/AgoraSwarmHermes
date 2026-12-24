# Guided junior PR loops: how to run

- Plan: [PLAN.md](PLAN.md). Pre-registration of loop 1: [PREREG_LOOP1.md](PREREG_LOOP1.md).
- After a loop: [TRAINING_PROTOCOL.md](TRAINING_PROTOCOL.md). Reviewing: [REVIEW_RUBRIC.md](REVIEW_RUBRIC.md).
- Code: `src/agora_control/junior_loop.py` (rules, no subprocess), `scripts/run_junior_pr_loop.py` (runner),
  `scripts/run_junior_pr_loop.sh` (launcher with a cleared environment).
- It reuses the open-weight autonomy waves (`docs/ow_autonomy/README.md`): the SEARCH/REPLACE path,
  `validate_diff`, the network-less sandbox, the loopback-only `LocalOllamaClient`. None of them is weakened.

Nothing has been run with the real model yet.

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
| `context_files` | optional `{path, lines: [start, end]}` excerpts shown to the junior, to keep the prompt small |
| `guide` | what to change and why. No solution in it (same rule as feedback) |
| `checks` | the repository's own checks: `{name, cmd, timeout_s}`. `cmd` is a list, not a shell line |
| `acceptance` | `{cmd, files, visible, timeout_s}`. `files` are written into the sandbox only. Hidden unless `visible: true` |
| `mutation` | needed for `tests`: `{path, search, replace}`, a seeded mutant of the code under test |
| `pr_title`, `pr_body` | written by the frontier. The runner adds who produced the change, the checks and the contract |
| `cluster` | repository plus file or function; default `<repo>::<first allowed file>`. Used for the anchor set and the training split |
| `prepare`, `prepared_dirs` | trusted set-up commands on the base tree, and the directories they build (linked into the sandbox) |
| `env` | extra variables for the sandbox. No provider key name, no `PATH`, no `HOME` |

`{python}` in a command is replaced by `--test-python` (default `~/venv/bin/python`).
The sandbox has no network, a temporary `HOME` and `PYTHONPATH=<tree>:<tree>/src`.

The prompt holds the guide, the context files and the allowed files. It must fit the context:
`--num-ctx` (default 8192) minus `--num-predict` (default 2048) minus a margin gives a budget of
5800 estimated tokens, of which 1650 are kept for the correction round. Use `context_files` with
line ranges to show a part of a large file. `selfcheck` reports a task whose prompt is too large.

## Commands

All of them take `--loop N` or `--run-dir DIR` (default
`/mnt/disks/disk-socrateai-local-1/agora_control/verified_runs/junior_loop_L<N>`), `--cache`,
and most take `--only all|main|pilot|anchor|reserve`, `--task-ids a,b` and `--dry-run`.

| command | what it does | changes |
|---|---|---|
| `draw-sets --inventory F --out T --seed S` | draws anchor, reserve and pilot from an inventory | writes T once |
| `validate --tasks T` | checks the file, prints its sha256 | nothing |
| `freeze --tasks T` | copies T into the run directory, locks its sha256. `--shape dryrun` for the 5-task dry run | run directory |
| `prepare` | runs the tasks' `prepare` commands on the base tree (network allowed) | cache |
| `selfcheck` | checks pass, acceptance fails, mutant applies, prompt fits: on the base tree | `selfcheck.json` |
| `attempt --attempt 1 --hard-stop ISO` | K draws per task, then the gates, then the review files. Stops | draws, selections, review files |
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

Exit codes: `0` done. `2` refused (bad input, changed frozen file, missing or wrong reviews).
`3` started and stopped early: run the same command again. `75` never started (PAUSE file, GPU lease
held by someone else, another Ollama model resident, VRAM under the floor, hard stop past).

## Launch commands

Use the launcher: it clears the environment, so no provider key can reach the run.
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
- `requests.jsonl`: every model request (endpoint, model asked and returned, tokens, seconds, seed).
- `prompts/<task>/a<attempt>.txt`: the exact prompt.
- `draws/<task>/a<attempt>-c<i>.json`: one file per draw: text, diff, each gate, commands with their
  output tail, tokens, seconds, seed, model digest, harness fingerprint. `frontier.json` for a frontier patch.
- `selection/a<attempt>/<task>.json`, `reviews/attempt<N>/<task>.md`, `reviews_attempt<N>.template.jsonl`.
- `reviews_attempt<N>.jsonl`, `reviews_merge.jsonl`: written by the frontier.
- `prs/<task>.json` and `.body.md`, `pr_state.json` (the caps), `merges.jsonl` (chained log).
- `phases/*.json`: one summary per model phase (lease seconds, stops, VRAM).
- `report.json`, `receipt_loop<N>.json` (sealed), `training_export/`.
  The sealed receipt keeps the state at the seal. A merge made later is in `merges.jsonl` and in a later `report`.

## Limits known today

- Checks run with `--test-python`, not with each repository's own environment. The sandbox has no network.
- A prepared directory (for example `.lake`) is linked into every sandbox copy and is writable.
  A candidate's build writes into it. This is tested with a toy command only.
- The sandbox copies the whole tree for every draw that reaches the checks. A large repository makes this slow.
- The public-text check knows machine paths, e-mail addresses, the secret patterns of
  `agora_control.scrubber`, the host name, the VM user and the names in `--private-names-file`. It knows nothing else.
- GitHub has not been asked whether it accepts the loop's commits with an empty e-mail field.
  `prs --commit-email` gives a fallback. An address given there is published.
- The merge command was tested against a fake `gh` only.
