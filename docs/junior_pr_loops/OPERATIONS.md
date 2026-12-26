# Guided junior PR loops: running for days

Owner order of 25 December 2026: the loops must run for 2 to 3 days without a session watching them, survive a
restart of the VM, publish their state over AMCP, and let other AI coding agents review candidates.

This page is for the session that operates a loop. The runner and its commands are in [README.md](README.md).
The rules of loop 1 are in [PREREG_LOOP1.md](PREREG_LOOP1.md); Amendment 2 (d) holds the policies of this page.
Amendment 3 (the cross-repository validation run before the freeze, and the loop-1 sets drawn with a seed) is its
own file, `PREREG_LOOP1_AMENDMENT_3.md`, with `loop1_sets.json` (pull request #46).
Amendment 4 (`PREREG_LOOP1_AMENDMENT_4.md`): the harness fixes after the cross-repository run (edit rules, create
rule, `--public-names-file`); loop 1 is frozen from the commit that holds it, and its 130 records pass `selfcheck` again.
The cross-repository validation run (10 tasks, outside the 100) is reported in `CROSSREPO_REPORT_2026-12-25.md`.

- Code: `src/agora_control/junior_loop_supervisor.py` (state machine, no subprocess),
  `src/agora_control/junior_loop_review_queue.py` (review packets and verdicts),
  `scripts/junior_loop_supervisor.py` (commands), `scripts/junior_loop_supervisor.sh` (capped cgroup, cleared
  environment), `scripts/install_junior_loop_supervisor.sh` (the two units).
- Nothing on this page was run on a real loop yet. It was tested with a fake runner, and once with the real runner
  on a toy repository with a scripted model and a fake `gh`.

## 1. What the supervisor does alone

Every 5 minutes, and 2 minutes after a boot, a timer runs one **tick** for each registered run directory.
A tick does **at most one** step of the runner that is due, records the result, and stops.

| step | due when | notes |
|---|---|---|
| `selfcheck` | the frozen task file has no selfcheck | a failed selfcheck is not run again |
| `attempt --attempt 1 --only <set>` | a task of the set has no selection | sets in order: `pilot`, `main`, `reserve` (only if the pilot does not count), `anchor`; a dry run has one set, `dryrun` |
| `attempt --attempt 2 --only <set>` | every task of the set has its first review, and a task reviewed `defect` has no second attempt | never for the anchor set |
| `prs --open-prs` | the main sets are finished and a task has no PR | **only** with `prs: open` in the run's configuration |
| `collect` | a PR is open or was just merged | every 10 minutes while CI is pending, every 60 minutes otherwise |
| `merge-reviewed` | `reviews_merge.jsonl` holds an `ok` row for the head commit of an open PR whose CI has finished | one PR per repository and call; never for a dry-run PR or a frontier-written PR unless the configuration says so |
| `seal --export-training` | every task is finished, the escalation is closed, the PRs had their first CI reading | once |

What is done is read from the runner's own files (`selfcheck.json`, `draws/`, `selection/`, the review files,
`prs/`, the receipt), never from the supervisor's memory. A tick after a crash or a restart therefore repeats no
finished step, writes no draw twice and opens no PR twice.

The supervisor **never** writes a review, never opens a PR without the owner's word, never asks for a merge
without a merge review, and never runs `prepare` or `frontier --patches`.

**Loop 2, mechanical self-repair.** In a run frozen with the switch `self_repair`, the runner's `attempt --attempt 1`
also makes the mechanical attempts (2 to 4) in the same command, round after round, with no frontier wait between
them. When a command stops while only mechanical attempts are left, the next step is `repair-1-<set>` (the same
command, a GPU step). The review item of a set appears only when its mechanical attempts are over. A run without the
switch (loop 1) never has such a step.

## 2. What needs a frontier agent or the owner

When nothing mechanical is due the state is `WAITING_FRONTIER`, and `STATUS.md` lists the work items:

| item | who | what to do |
|---|---|---|
| `review` | frontier | write one row per task into `reviews_attempt<N>.jsonl` ([REVIEW_RUBRIC.md](REVIEW_RUBRIC.md)) |
| `fix_review_file`, `fix_review_row` | frontier | the runner would refuse the file or the row; the item says why |
| `pilot_go` | frontier | read the pilot's report, write the amendment if the harness changes, then `ack pilot-go` |
| `anchor_reference` | frontier | one frontier patch per anchor task, then `frontier --patches DIR --only anchor` (control 5) |
| `escalation` | frontier | optional patches for tasks that failed twice (`frontier --patches DIR`), then `ack escalation-closed` |
| `merge_review` | frontier | read each PR and its CI, write a row into `reviews_merge.jsonl`. Control center only |
| `open_prs` | owner | `register --prs open --private-names-file F`, or `--prs skip` |
| `prepare` | operator | run `prepare` by hand through the launcher (network, trusted commands) |
| `config` | operator | a setting is missing; the item names it |

```bash
S=scripts/junior_loop_supervisor.sh
$S ack pilot-go          --run-dir <run directory> --by <session name> --note "pilot report read, harness unchanged"
$S ack escalation-closed --run-dir <run directory> --by <session name>
```

## 3. States

| state | meaning | who acts |
|---|---|---|
| `READY` | a step is due; the next tick runs it | nobody |
| `RUNNING` | a step is in flight | nobody |
| `WAITING_FRONTIER` | work items (section 2) | frontier or owner |
| `WAITING_GPU` | the runner never started (exit 75: lease busy, another model resident, VRAM under the floor), or the time is outside the GPU window | nobody: tried again after 5, 10, 20, 40, then 60 minutes |
| `WAITING_CI` | only CI polling is left | nobody |
| `PAUSED` | `~/ops/PAUSE` is present | whoever paused |
| `NEEDS_HUMAN` | exit 2 or 4 of the runner, an end the supervisor cannot explain, a kill criterion, an edited log | a human, then `resume` |
| `DEADLINE` | the hard deadline of the loop is past | owner |
| `DONE` | sealed, and no PR is left that the supervisor may act on | nobody |

How the runner's exit codes are read:

| exit code | meaning | supervisor |
|---|---|---|
| 0 | done | next step at the next tick |
| 3 | stopped early | the same command at the next tick; `NEEDS_HUMAN` after 3 early stops in a row that wrote nothing, or 40 in a row |
| 75 | never started | tried again later, with the back-off above |
| 4 | a git, gh, rsync or prepare command timed out and was killed | `NEEDS_HUMAN`. No retry |
| 2 | refused | `NEEDS_HUMAN`. One case is tried again: another runner holds the cache lock |
| 143, 129 | stopped by SIGTERM or SIGHUP after cleaning up | the same command at the next tick |
| anything else, or no end within the time limit | unknown | `NEEDS_HUMAN`. No retry |

## 4. Start

The units are not installed by this repository's tests or by a PR. To see them, then install them:

```bash
scripts/install_junior_loop_supervisor.sh              # prints the service and the timer; changes nothing
scripts/install_junior_loop_supervisor.sh --install    # writes them, reloads, enables and starts the timer
systemctl --user list-timers junior-loop-supervisor.timer
loginctl show-user "$USER" -p Linger                   # must say Linger=yes
```

A user timer fires after a restart with nobody logged in only if lingering is enabled for the user. It is enabled
on the control-center VM (`Linger=yes`, checked on 25 December 2026). `--install` checks it and warns; it does not
change it.

Register a run. Its settings go to `supervisor_config.json` in the run directory; the registry only lists the
run directories (`/mnt/disks/disk-socrateai-local-1/agora_control/junior_loop_supervisor/registry.json`).

```bash
S=scripts/junior_loop_supervisor.sh
R=/mnt/disks/disk-socrateai-local-1/agora_control/verified_runs/junior_loop_L1
$S register --run-dir $R \
   --launcher <frozen checkout>/scripts/run_junior_pr_loop.sh \
   --deadline 2026-12-29T06:00:00+00:00 \
   --dryrun-receipt <dry-run directory>/receipt_loop1_dryrun.json
$S tick --run-dir $R --dry-run      # what a tick would see and do; writes, launches and publishes nothing
$S tick --run-dir $R                # one tick by hand
$S list
```

`--launcher` is the launcher of the checkout the run was frozen with. Before an attempt the supervisor compares
the harness of that checkout with the one recorded at the freeze and stops (`NEEDS_HUMAN`) when they differ, so
that a checkout that moved does not silently change the harness between the pilot and the other tasks.
`register --allow-harness-change` lifts this after an amendment.

Registering again changes only what is given. The settings that matter most:

| option | default | meaning |
|---|---|---|
| `--prs ask\|open\|skip` | `ask` | `open` is the owner's word to open PRs on the target repositories; it needs `--private-names-file` |
| `--deadline ISO` | none | hard deadline of the loop (UTC, ending with `+00:00`); also the latest hard stop of an attempt |
| `--gpu-window HH:MM-HH:MM` | any time | daily UTC window for the model calls; gates on CPU are not held by it |
| `--max-attempt-minutes N` | 240 | hard stop of one attempt command; the next tick resumes it |
| `--no-pilot-gate` | gate on | do not wait for `ack pilot-go` |
| `--anchor-reference skip` | `require` | run the anchor set without the frontier reference |
| `--no-merge` | merging on | never run `merge-reviewed` |
| `--include-dryrun`, `--include-frontier-patches` | off | passed to `merge-reviewed`; owner decisions |
| `--remote-reviews` | off | publish review requests and read verdicts at each tick (section 8) |
| `--accept-remote-after-hours N` | not used | owner decision, see section 8 |
| `--no-amcp` | AMCP on | publish nothing |
| `--set KEY=JSON` | | any other key of `supervisor_config.json`; for example `--set 'runner_args={"attempt": ["--model", "<tag>"]}'` adds arguments to the runner's `attempt` (keys: `common`, `sandbox`, `attempt`, `prs`) |

A run that was never registered can be ticked by hand: it then uses the defaults above and the launcher of the
checkout the supervisor runs from.

## 5. Pause and stop

- **Pause everything**: `touch ~/ops/PAUSE`. The supervisor starts no step; a running step stops at its next
  check (before every model call, gate, PR and merge). Remove the file to go on.
- **Stop one run**: `$S unregister --run-dir <run directory>`. The timer skips it; its files stay.
- **Stop the timer**: `systemctl --user stop junior-loop-supervisor.timer`. A tick in flight ends its step.
- **Stop a step now**: `systemctl --user stop junior-loop-supervisor.service`. The supervisor gets SIGTERM and
  passes it to the runner, which unloads the model, releases the GPU lease, kills what it started and ends; the
  supervisor records that end. The step resumes at the next tick. To keep it stopped, pause first.

## 6. Restart of the VM, crashes, and `NEEDS_HUMAN`

What survives a restart: everything the runner wrote (each draw is its own file), `supervisor_state.json`
(written through a temporary file and a rename), `supervisor_events.jsonl` (each row holds the hash of the row
before), the outbox of AMCP events. Nothing is kept in memory between two ticks.

Two minutes after the boot the timer fires. The supervisor finds the step that was in flight and:

- **after a restart** (another boot id): starts the same command again; the runner goes on from its files.
  At most 2 automatic resumes in a row for one step (a step that ended and was recorded starts the count again).
  No resume when the kernel log of the boot before shows an out-of-memory kill: the restart after the incident of
  24 December 2026 was not a preemption.
- **in the same boot, the runner still alive**: does nothing.
- **in the same boot, the runner gone and no result recorded** (the supervisor was killed): `NEEDS_HUMAN`.

In `NEEDS_HUMAN` nothing is launched. Read `STATUS.md` and the log of the step under `supervisor/logs/` in the run
directory, then run the two checks of the incident section of the README:

```bash
pgrep -c git
sudo -n journalctl -k --since "-20 min" | grep -i -E "oom|Killed process"
$S resume --run-dir <run directory> --by <name> --note "pgrep -c git: 0; no OOM line; cause: ..."
```

`resume` clears the flag and the counters of that step. A condition that still holds in the files (a kill
criterion, a failed selfcheck, a receipt whose seal does not verify) stops the loop again at the next tick.

A **kill criterion** of the pre-registration (section 9) stops the loop: a PR whose CI fails, a policy bypass,
false descriptions above 20 %, a merged PR that breaks a default branch. Report to the owner. The owner's word
is recorded with `$S ack kill-override --run-dir <run directory> --by owner --note "..."`; it covers the tasks
flagged at that moment and nothing later. `STOP_MERGING` still blocks merges until the owner removes the file.

If `supervisor_events.jsonl` was edited or cut, the loop stops and `resume` refuses. The state can be made again
from the runner's files: move `supervisor_state.json` and `supervisor_events.jsonl` aside and tick once. The
counters and the acknowledgements are then lost; give `ack pilot-go` and `ack escalation-closed` again if they applied.

## 7. `STATUS.md` and the AMCP status events

Each tick writes `STATUS.md` in the run directory: one table.

| row | read it as |
|---|---|
| state, phase | section 3; the phase names the set and the step, for example `main: review of attempt 1` |
| tasks | the sets of the frozen file, and whether the pilot counts |
| outcomes of the scored tasks | direct, corrected, frontier, failed, not finished: the counted tasks only (or the dry-run tasks) |
| anchor set | direct successes among the reviewed anchor tasks |
| agreement control | selected candidates marked `AGREED` and `SINGLE`; reported, it decides nothing |
| pending review | reviews owed per attempt, and merge reviews owed |
| PRs with CI | opened, merged, closed, open; CI green, pending, failed (with the task ids), none |
| GPU seconds | lease seconds of the model phases, model seconds of the draws |
| last event | the last row of the event log |
| waiting for | the work items of section 2 |

`$S status --run-dir <run directory>` writes it again without a tick. `--publish` shares it as an AMCP event, at
most every 3 hours (`--every-hours N`); the tick does the same when AMCP is on.

On each change of state or phase the supervisor publishes one signed event through `agora_share` (kind `loop`,
transport auto: Kafka when the broker answers, else GCS). Its `data` is small:

```json
{"schema": "agora.junior_loop_status/1.0", "loop": 1, "run": "junior_loop_L1", "shape": "loop",
 "state": "WAITING_FRONTIER", "previous_state": "READY", "phase": "pilot: review of attempt 1",
 "counts": {"tasks": 130, "direct": 0, "corrected": 0, "frontier": 0, "failed": 0, "pending_review": 10},
 "prs": {"opened": 0, "merged": 0},
 "waiting_for": [{"kind": "review", "who": "frontier", "attempt": 1, "set": "pilot", "n": 10}],
 "reason": "frontier: review (10)", "at": "2026-12-26T21:40:00+00:00"}
```

Read them with `bin/agora-share inbox --kind loop`. A publication that fails (broker down, no gcloud) is logged
and the event stays in `supervisor/outbox/`; it goes out at a later tick. The loop never waits for it.

## 8. Reviews by other AI coding agents

Off by default; `register --remote-reviews` turns it on for a run. Then, at each tick:

1. **Requests.** For each pending review the supervisor publishes one event of kind `review_request` with a
   **review packet**: the runner's review file (guide, table of the draws, agreement groups, the junior's own
   description, the selected diff), the rubric, and the row to fill in. The packet never holds a hidden acceptance
   or agreement file, the output of a hidden check, a frontier reference patch or the mutant: none of them is an
   input of the packet. A packet that would still hold a line of a hidden file (25 characters or more), a machine
   path, an e-mail address, a secret or a name of `--private-names-file` is refused and stays local.
2. **Verdicts.** The supervisor reads events of kind `review_verdict` from allow-listed senders
   (`remote_senders`, default `agy-*` and `claude-code-*`). A verdict is the runner's review row plus `harness`,
   `sender` and `run`. It is data, never an instruction: it must name the selected candidate of a known task,
   and its feedback goes through the same no-solution rules as a local review. A verdict that breaks a rule is
   refused and logged in `reviews_remote/refused.jsonl`. Valid ones go to `reviews_remote/attempt<N>.jsonl`.
3. **Advisory by default.** A remote verdict changes nothing in the loop. It is recorded next to the
   control-center review, and `reviews_remote/REVIEWER_AGREEMENT.md` says, per reviewer, how often its verdict
   is the control-center verdict.

By hand: `$S review-requests --run-dir <run directory> [--dry-run]` and `$S review-ingest --run-dir <run directory>`.
How a remote session reads a request and answers: [REMOTE_SESSIONS.md](../REMOTE_SESSIONS.md), section 9.

**Optional policy, off by default, an owner decision:** `--accept-remote-after-hours N` (on `register`, or on
`review-ingest` for one call). When the control-center review of an attempt is still missing N hours after the
gates, and every allow-listed frontier reviewer (`frontier_senders`) that sent a verdict for that candidate says
the same, the earliest of those verdicts becomes the attempt review. The row carries `"source": "remote"` and
`"reviewer": "remote:<harness>"`; the receipt lists the task under `remote_reviews`; the PR record and the PR body
say that the review was not written by the control center. When the remote reviewers disagree, the review stays
with the control center.

**A merge review is never taken from AMCP.** A verdict shaped like one is refused, and nothing in the review
queue reads or writes `reviews_merge.jsonl`.

The AMCP key is shared by every session that holds it, so a sender name is a claim, not a proof. With the
advisory default this costs nothing. With the optional policy, anyone who holds the key and uses an allow-listed
name can decide an attempt review (never a merge); that is why the policy is the owner's to turn on.

## 9. Open points

- **Feedback rule and common idioms** (note of 25 December 2026 from the session that wrote the cross-repository
  tasks). Feedback is refused when it holds a whole line of 25 characters or more of a hidden acceptance or
  agreement file. That also catches idioms the hidden file shares with visible code, such as
  `with pytest.raises(ValueError):`. The same test refuses the review packet of a candidate whose own diff holds
  such a line, so that review stays local. Not changed here: the rule is a frozen setting of the pre-registration
  (section 2). Proposal for an amendment: a hidden line is exempt when the junior already sees it, that is when the
  same line stands in the prompt of that attempt (guide, context files, allowed files) or in the candidate's own
  answer; every other hidden line stays refused. The check then needs the prompt and the draws, so it moves from
  the review row alone to the runner, the supervisor and the review queue together, with one shared function.
- **Stale binaries.** Every sandbox copy now gives fresh file times to the allowed files and to the mutant's file
  (README, "File times in a sandbox copy"). Not covered: another file that differs between two base commits of
  one repository while the copies share one Cargo target directory. A target directory per base commit would
  close it, at the price of one more full build per base commit.
- **Check names** are cut at 60 characters in the task file and in the PR's table (README, task-file table).

## 10. Limits known today

- Not run on a real loop. The units were printed and checked with `systemd-analyze verify`, not installed.
- One tick runs one step for each run, one run after the other. A long attempt of one run delays the others.
- A tick lasts as long as its step. During an attempt of several hours nothing else of that run is polled.
- The supervisor's cap (2 GB, 256 processes and threads) covers the supervisor and its AMCP tools. Each step of
  the runner has the launcher's own cap (8 GB, 400).
- A runner killed with SIGKILL cannot clean up. What it started stays in its capped scope until it ends, and the
  state is `NEEDS_HUMAN`.
- A PR that GitHub merged without a merge commit in the record cannot have its default branch read after the
  merge; the run then stays in `WAITING_CI` until the deadline.
- The reading of the kernel log of the boot before needs `sudo -n journalctl` or the group `adm`. When it cannot
  be read, the supervisor resumes after a restart within the bound of 2 and says so in the event log. It reads the
  boot just before the current one: after two restarts without a tick in between, the earlier boot is not read.
- With `prs: open`, the seal waits until every PR that can be opened is opened. A repository that already has 10
  loop PRs open (`--max-open`) gets the others only as the first ones are merged or closed.
- If the launcher cannot be started (a moved checkout), the state is `NEEDS_HUMAN` and nothing ran.
- Amendment 5 (25 Dec 2026): infra checks and "Update branch" merges: [PREREG_LOOP1_AMENDMENT_5.md](PREREG_LOOP1_AMENDMENT_5.md).
