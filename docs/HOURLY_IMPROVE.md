# Hourly improvement loop and the listener

`agora-ctl autonomy …` runs two things on the VM: a **loop** that, once an hour, improves one of the most recently pushed repositories of the owner through a draft
pull request written by the local open-weight junior, and a **listener** that re-verifies those pull requests on its own and merges them inside the owner's dated policy.
It exists to test the approach of the guided junior loops (100 and 50 tasks) in continuous operation, with no frontier model in the loop.

## What the night of 21 December 2026 taught, and what changed

The first open-weight autonomy wave (`docs/ow_autonomy/EVAL_2026-12-21.md`) let the model choose what to improve and describe its change. All 3 pull requests it opened
carried a **false description** ("Fix typo" on a change that fixes no typo), and its targets were cosmetic. Merging such pull requests, however well they pass tests, would merge
claims nobody checked. So this loop differs on three points:

| 21 December wave | This loop |
|---|---|
| the model picks the improvement | **a linter finds it** (ruff, a few rules whose safe fix cannot change what a program does: F541, E703, PIE790, C408) |
| the model writes the title and the rationale | **title and body are generated** from the linter's finding, the diff and the checks; nothing the model wrote is quoted |
| a human or a frontier model reviews later | **the listener re-verifies** on its own, then merges inside the owner's policy |

## One hourly run

1. Guards: `STOP` in the state directory, `~/ops/PAUSE`, `~/ops/NO_AUTONOMY`, any provider key in the environment, the dated policy, the daily cap of pull requests, the number of open ones.
2. The ten most recently pushed repositories (not forks, not archived), minus the **excluded** ones, minus those with an open hourly pull request or at their daily cap, least recently tried first.
   Excluded by default: HiveMind (frozen for deployments), AgoraSwarmHermes (the verifier does not improve itself), the bot-game repositories, and the research repositories whose scripts, receipts and
   hashes are cited (`DEFAULT_EXCLUDED` in `policy.py`). Physical-safety repositories are **draft-only**: verified, never merged by the listener.
3. In a clean checkout: no `SHA256SUMS` (a repository that pins every file by hash would fail its own check); ruff finds one untried finding of an allowed rule, with a fix ruff calls safe, in a Python
   file that is not `__init__.py` and not under a frozen path (`verify*`, `receipts`, `artifacts`, `prereg`, `repro`, `results`, `data`, …).
4. The GPU lease, no other Ollama model resident (it is never evicted), the model loaded, free VRAM at least 4,300 MiB. The junior (`qwen3.5:9b` by default) gets the finding and the lines around it and
   returns SEARCH/REPLACE text. Two draws; the model is unloaded and the lease released at the end.
5. Gates on each draw, in this order: the answer edits only the file the linter named; the edit applies; the diff policy of the wave (no CI or dependency files, no secrets, at most 20 changed lines, one file);
   the linter no longer reports the finding; the allowed-rule findings in the file went down; the repository's own ruff findings in the file went down (nothing new); the sandboxed checks of the wave
   (`py_compile`, related tests, no network) pass. A draw that fails any gate is recorded with its reason.
6. A passing draw becomes a commit by `ow-autonomy-hourly`, a branch `auto/ow-<date>-<n>`, and a **draft** pull request labelled `open-weight-autonomy` and `agora:hourly-improve`. The title, body and diff
   are checked for a machine path, a home path or an e-mail address before anything is pushed.
7. Everything is written to the append-only ledger (`ledger.jsonl`).

## The listener

Every ten minutes, for each open pull request with the label: it must be in the ledger (a foreign label is ignored); its head must be the recorded commit on the recorded base; its text must be the recorded
text; its diff must be the recorded diff and pass the diff policy; the linter must report the recorded finding on the base commit and no longer on the head, with no new finding; the sandboxed checks
must pass on its own copy; CI must be green, or the repository must have reported no CI after a grace period; the cool-down (30 minutes by default) must have passed; the daily caps must hold.
Then it posts a verification comment, marks the pull request ready and merges with `--match-head-commit` (squash if the repository allows it), never with `--admin`. The expensive checks are kept per head
commit, so a pull request waiting for CI is not re-verified every ten minutes. A result is written to the ledger only when it changes.

After each merge the listener watches the default branch: a failed run that follows the merge, where the run before it was not failed, writes `STOP` and ends all merging until the owner removes it.

## The coach: pull requests from other projects

Other sessions and projects (agy, other Claude sessions, Hermes, the junior loops) send pull requests to the owner's repositories. A pull request asks for the coach
with the label `agora:review` or with an `agora_task:` block in its body; anything else is left alone. The coach then, in this order:

| Finding | What the coach does |
|---|---|
| structuring files (CI, deployment, dependencies and toolchains, agent rules, roadmap, licence, schemas, `.claude/`, `.agents/`) | no merge; asks for the owner's word; label `agora:changes-requested` |
| more than 400 changed lines of code or 15 code files (data, receipts and documentation do not count) | no merge; asks to split it or to ask the owner |
| a secret, or a machine path, home path or e-mail address added to a public repository | no merge; says where |
| such a path in the description of a public repository | **replaces it** (the only text the coach edits) |
| CI failed | no merge; names the failing checks |
| behind its base | **asks GitHub to update the branch**, then waits |
| conflicts | no merge; asks to merge the base and resolve them |
| CI running, no CI yet within the grace period, cool-down | waits |
| no CI after the grace period | documentation merges; Python runs the sandboxed checks on the coach's own copy; anything else cannot be verified and is not merged |
| Lean in a `.txt` file (declarations seen in the diff), or a `.lean` file renamed to another suffix | counts it as code; without CI it cannot be verified and is not merged |
| a contract (`agora_task:`) whose own YAML does not say `auto_merge_eligible: true` once, or any marker that is not `true` | verifies, says so once per head, **does not merge**: the owner merges |
| otherwise | merges at the pinned head and posts what it checked |

Every comment ends with the rules it applies (one concern per pull request, size limits, structuring files need the owner, no private text in a public repository, tests and green CI, a
description that says what the diff does). One comment per head and verdict, at most 5 new comments per pass. AgoraSwarmHermes itself is **review-only** (the verifier does not merge changes to itself), and so are the
draft-only repositories; the coach coaches them but never merges. The coach does not read the meaning of a change: a pull request whose description is false but whose diff is small and green
would be merged. That is the limit of a verifier without a model, and the reason why the size and structure rules are strict.

## Short-term memory and the night dream

Every decision of the loop, the listener and the coach is written, scrubbed, to the Redis stream `agora:stm:conversations` (harnesses `agora_hourly_improve`, `agora_listener`, `agora_coach`),
which the night dream reads to build its training sets. Writing is best effort: Redis being down never stops a decision, and the ledger stays the record.

The policy keeps the T4 for the night retraining: no junior run between `dream_hours_utc` (default 00:00 to 05:00 UTC). The dream itself (`scripts/run_cron_agora_dream_posttrain.sh`) is
scheduled by the operator in that window; the listener and the coach, which need no GPU, keep working.

## Owner settings of 28 December 2026

`ignore_ci: true`: GitHub CI is not considered at all (private repositories cannot start jobs); the listener's and the coach's own sandboxed checks decide, so code other than Python and documentation is never merged by the coach. `public_only: true`: the hourly loop opens pull requests in public repositories only.

## Files, switches, policy

State directory `agora_control/hourly/`: `policy.json` (the owner's, required), `ledger.jsonl`, `last_run.json`, `listener_status.json`, `requests.jsonl` (every model call), `runs/<id>/` (answers and pull
request bodies), `STOP`. Stop everything: `touch ~/ops/PAUSE`, or `touch ~/ops/NO_AUTONOMY`, or write `STOP`. The policy has an end date (`authorised_until`, required): after it nothing runs and nothing merges.

```bash
agora-ctl autonomy policy-init --approved-by "the owner, instruction of 28 December 2026" --until 2027-01-27T00:00:00+00:00 --ruff-bin /path/to/ruff
agora-ctl autonomy hourly-run --dry-run     # everything except the push
agora-ctl autonomy listen --dry-run         # the loop's PRs, then the coach for the other projects; decide, change nothing (--skip-coach: the loop's only)
agora-ctl autonomy status
```

The units that run them hourly and every ten minutes are templates in `deploy/autonomy/`.

## What this does not do, and what has not been tried

- The junior only fixes what a linter reports. It does not choose, design or write tests; the target is deliberately modest. The value of this loop is the **validation of the approach**
  (find, edit, verify, merge on its own), not the size of the improvements.
- The rule set is Python-only and small. A repository with no finding in those rules gets no pull request. Rust, Lean and documentation have no discoverer yet.
- The related tests run with the wave's Python (`~/venv`), not each repository's own environment; a test that needs a missing package fails on the base too and the pull request is not opened (fail closed).
- Verification is independent of the loop's code path but **not of its author**: both parts were written together and use the same fakes in their tests. A second reader should read `runner.py` and `listener.py`.
- The listener merges on deterministic checks and CI; no model reads the diff. For rules that cannot change behaviour this is the intended trade; a wider rule set would need a reviewer.
- Measured so far: a dry run on real repositories (the junior produced valid edits and the gates rejected its bad draws); the first live results are in the ledger.
