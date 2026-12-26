# Junior mode on the T4: a proposal (v1.0.0, not built)

Owner's order of 26 December 2026: propose a junior mode for when the T4 is free for it. Today the open-weight
junior only works inside a loop: 50 or 100 tasks written by the frontier, frozen, run in phases, reviewed in batches.
Junior mode is the next step: the junior takes small tasks as they come, tries them alone, and a frontier reviews
afterwards, without a session watching. This page proposes how; nothing here is built yet, and every number to be
reached is a target, not a result.

## 1. Stack

| part | what | GPU |
|---|---|---|
| generator | `qwen3.5:9b` (GWAYA) through local Ollama, with the switches of v0.9.0 that loop 2 runs (`docs/junior_pr_loops/loop2_switches.json`: prompt heuristics, test skeleton, few-shot, draws per category, strict blocks, lint allow-list for new files, doc check, post-edit tools, mechanical self-repair) and, after their anchor comparison, the v1.0.0 switches | about 6,300 to 6,500 MiB (6,465 MiB measured at `num_ctx` 8192, PREREG_LOOP1.md) |
| judge | JEPA-X², ranking only until its calibration on loop candidates is MET (TRAINING_PROTOCOL.md section 2) | about 7,000 MiB (TRAINING_PROTOCOL.md) |
| gates | the loop's sandbox gates (parse, apply, policy, public, scope, checks, acceptance, mutation), unchanged | CPU |

The T4 has 15,360 MiB and the floor of **4,300 MiB free** is kept at all times (AGENTS.md). Generator and judge
together would leave less than the floor, so they never run at once: the generator is unloaded before the judge
scores, as in the loops. One model resident at a time, through the shared GPU lease.

## 2. Task intake

- **Source.** Issues or PRs of the five loop repositories carrying a label such as `agora:junior`, put there by
  the owner, a frontier session or a maintainer. Nothing else is taken: no scan of open issues, no task invented by
  the junior.
- **Shape.** The loop's task schema (`junior_loop.parse_task`): one small change, the files the junior may edit,
  the repository's checks, a task-specific **acceptance check**, a guide of at most 4,000 characters. A labelled issue
  without this becomes a task only when a frontier session writes it (the "task writer" step); until then it waits.
- **Size.** Maintenance, tests and small improvements, as in the loops. A task whose guide asks for more than the
  allowed files, or whose acceptance cannot be written, is sent back with a note.
- **Lesson 7 of IMPROVEMENTS_NEXT.md.** Every mechanical part of the acceptance (lint, format, doc comment, "the
  new test runs") is a visible check, so that self-repair can act on it; only the behaviour stays hidden.

## 3. Autonomous attempt

One task at a time, from intake to a draft PR, with no frontier call:

1. K draws (per category, as in loop 2), the post-edit tools (`ruff --fix`, `ruff format`, `cargo fmt`), the gates.
2. Mechanical self-repair on the visible gates' output (up to 3 rounds), then the agreement control picks a
   candidate; the judge only orders candidates that already passed.
3. A **draft** PR with the label `agora:junior`, its title and body written from the candidate, checked by the
   public-text gate (no machine path, home path, e-mail, secret or private name). If nothing passed, the task is
   recorded as failed and the issue gets a short note; no PR.

The tools are the loop's tools; nothing gives the junior a shell, the network or write access outside its sandbox.

## 4. Review and merge

- **Asynchronous frontier review** by the night reviewer (OPERATIONS.md section 11): it reads each draft PR as
  GitHub shows it, writes an attempt row (with feedback when it is a defect) and a merge row through the validated
  append. A defect with feedback gives the junior one feedback attempt, as in the loops.
- **Merge** only on an `ok` merge row for the PR's current head **and** green CI (or the owner policy's no-CI rule),
  by the supervisor's `merge-reviewed`, under the owner's policy for that repository; one merge per repository
  at a time, the default branch read after each (kill criterion 4 with the v1.0.0 re-run rule). A false description
  is a defect, never merged.
- The owner may keep a repository on "draft only": the junior's PRs there are never merged automatically.

## 5. GPU sharing

- **The lease.** Every junior GPU step takes the shared GPU lease for its whole duration and releases it after
  unloading the model; no step starts without it, and none while free VRAM would fall under 4,300 MiB.
- **Windows.** The junior runs only in the windows the owner gives (`gpu_window_utc`, for example a night window),
  and only when no training or verification run holds the lease.
- **Preemption by HiveMind services.** A HiveMind inference service that needs the GPU wins: the junior's step
  stops at its next draw boundary (the runner's hard stop), unloads, releases the lease and resumes later where it
  stopped (the supervisor reads what is done from the run's files). A junior step never waits on the GPU while
  holding it.
- **Budget.** A daily cap of GPU minutes for the junior, reported next to the lease seconds.

## 6. Metrics

Reported per day and per 50 tasks, with Wilson 95 % intervals:

- **Autonomous success** (target **at least 20 %**, the owner's target for loop 2): a task whose candidate, written by
  the junior with no frontier feedback (attempt 1 or a mechanical repair round), passes every gate and the frontier's
  review.
- **After feedback**: the same with the one feedback attempt.
- **False descriptions** among reviewed candidates, with the stop line of kill criterion 3 (above 20 %), counted
  with the merge-review findings too (lesson 8).
- **Cost per merged PR**: GPU minutes, frontier review cost (the night reviewer's `total_cost_usd`) and the owner's
  minutes, per merged PR.
- Also: time from intake to merge, PRs reverted, kill criteria met, the anchor set re-run each week (the measure of
  gain, as in PREREG_LOOP2 section 7).

## 7. Kill switches

- `~/ops/PAUSE` and a junior-mode switch file (for example `~/ops/NO_JUNIOR_MODE`): nothing new starts; a running
  step stops at its next boundary.
- `STOP_MERGING` in the junior-mode run directory: nothing is merged (kill criteria 3 and 4, or the owner).
- Automatic stop (`NEEDS_HUMAN`) on: a policy bypass, a merged PR that breaks a default branch after its one re-run,
  false descriptions above 20 %, free VRAM under the floor, an out-of-memory kill.
- The owner's authorisation has an end date (`--authorised-until`); after it, nothing runs.

## 8. Staged rollout

| stage | what runs | what is published | move on when |
|---|---|---|---|
| 0. shadow | intake, attempts, gates and reviews on labelled tasks | nothing: draft PRs are not opened, results stay in the run directory | 2 weeks or 50 tasks, no policy bypass, false descriptions under 20 %, the T4 floor never crossed |
| 1. limited | draft PRs on 2 repositories, at most 5 open, merges by the owner only | draft PRs | autonomous success interval above 10 %, no revert, the owner agrees |
| 2. normal | the five repositories, `merge-reviewed` under the owner's policy | PRs, merges | the owner's word; stage 1's numbers hold for another 50 tasks |

Each stage is pre-registered (what is measured, the stop lines) before it starts, like the loops. Going back one
stage needs no decision: any kill criterion does it.
