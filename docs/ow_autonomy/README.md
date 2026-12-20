# Open-weight autonomy waves (night of 2026-12-21)

**Question.** Can a local open-weight model on the Tesla T4 run unattended, with no
frontier model at any step, and propose and implement small improvement PRs on the 5
most recently pushed `xaviercallens` repositories? The morning after, Claude scores every
attempt with [RUBRIC.md](RUBRIC.md) and reruns the same tasks with a frontier model as a
baseline.

## Who does what

| step | done by |
|---|---|
| choose up to 3 files to read (from the README and the file tree) | **model** (text only) |
| propose one small change as `TITLE` / `RATIONALE` / SEARCH-REPLACE blocks | **model** (text only) |
| turn the blocks into file contents and a `git diff` | wrapper (`scripts/run_ow_autonomy_wave.py`) |
| check the diff against the fixed policy | wrapper (`agora_control.ow_autonomy.validate_diff`) |
| run the checks in a sandbox with no network | wrapper |
| commit, push `auto/ow-<night>-<n>`, open a **draft** PR | wrapper (git/gh) |

The model never gets a shell, git, gh or tools. One repair round is allowed: the
wrapper's error message (for example "SEARCH text not found" or "CI file is off limits")
goes back to the model once.

**Why SEARCH/REPLACE and not a unified diff.** A 7B model often writes wrong hunk
headers, so asking for raw unified diffs gives mostly unappliable patches and tests
nothing interesting. The model quotes the lines to replace, and the wrapper computes
the real unified diff (`git diff --cached`). The policy check runs on that computed
diff.

## No frontier model, by construction

- **No Hermes.** The Hermes agent is not used for generation. Its shared `config.yaml`
  defaults to `anthropic/claude-opus-4.6` through OpenRouter with `provider: auto`,
  fallback providers and MOA slots. It is also a tool-calling agent with shell access,
  which would break both rules of this experiment. Running `hermes setup` would rewrite
  the shared config used by the deployed control center, so the wave uses a small local
  loop instead.
- **Loopback only.** The only model client is `LocalOllamaClient`. It refuses any base
  URL that is not plain-HTTP loopback (`127.0.0.1`, `localhost`, `::1`), and checks again
  on every request. It bypasses HTTP proxies and fails if Ollama answers with a different
  model name.
- **Every request is logged** to `requests.jsonl` with the requested model, the returned
  model, prompt and completion tokens, seconds and prompt SHA-256.
- **Allowlisted environment.** `scripts/run_ow_autonomy_wave.sh` starts the job with
  `env -i` and an allowlist. The wave refuses to start (exit 3) if any provider-key-like
  variable (`ANTHROPIC_*`, `OPENAI_*`, `GEMINI_*`, `OPENROUTER_*`, ...) is present.

## Diff policy (deterministic; each rule has a negative-control test)

The wrapper refuses a diff that:

- touches CI or build files: `.github/`, `.gitlab-ci.yml`, `.circleci/`, `Jenkinsfile`,
  pre-commit, Dockerfiles, `Makefile`;
- touches dependency or toolchain files: `pyproject.toml`, `requirements*`, `setup.*`,
  lockfiles, `Cargo.*`, `package*.json`, `go.*`, `lean-toolchain`, `lakefile.*`,
  `.gitmodules`;
- touches secret-like files (`.env*`, keys, credential/secret files) or data and binary
  files (`csv`, `parquet`, model weights, archives, images, `data/`, `corpus/`, ...);
- deletes, renames or copies a file, changes a file mode, or contains a symlink, a
  binary patch, an absolute path, `..` or `.git`;
- changes more than **100 lines** or more than **5 files**;
- adds a line matching `agora_control.scrubber.scan_secrets`.

## Checks (run by the wrapper, in a sandbox with no network)

Model-written code is untrusted. The checks run on a throwaway copy of the patched tree,
under `unshare -rn` (no network namespace), with an allowlisted environment, a temporary
`HOME` (so the gh token is not reachable), `CUDA_VISIBLE_DEVICES=""`, and a timeout that
kills the whole process group. The commit is built from the validated git index, not
from the tree the tests ran in. Before committing, the wrapper checks that the index
still matches the validated diff exactly.

| changed files | checks | PR allowed when |
|---|---|---|
| docs only (`.md .rst .txt .tex .bib .cff`) | none | always (shown as "docs-only") |
| `.py` | `py_compile`, then `pytest` on related tests (changed test files, `test_<stem>.py`) | no failure; if no related test exists, `py_compile` passed and the PR says so |
| `.rs` | `cargo fetch` (network, Cargo.lock unchanged), then `cargo check --offline --all-targets` in the sandbox | passed |
| `.sh` / `.json .yaml .toml` | `bash -n` / parse | passed |
| `.lean` and other code | none available offline | **never**: recorded as `not_run`, no PR |

A failed test is rerun on the unpatched tree to tell a regression from a failure that
was already there. Either way, no PR is opened.

## Caps and git rules

- At most **2 PRs per repository** and **10 per night**, shared by the three waves under
  `flock` (`night_state.json`). At most 2 attempts per repository per wave (6 per night), and per-wave PR budgets of 4 / 3 / 3, so wave 1 cannot use up the night before the HiveMind wave 2 runs.
- Branches are named `auto/ow-<YYYYMMDD>-<n>` and checked against a regex. The wrapper
  pushes with an explicit refspec, never with `--force`, and refuses if the remote branch
  already exists. It never pushes to `main` and never merges.
- Commits are authored `ow-autonomy (<model>)` and carry no Claude trailer. Git hooks
  are off for the commit and the push (`core.hooksPath=/dev/null`, `--no-verify`).
- An `@` in model text gets a zero-width space after it in the PR title, PR body and
  commit message, so `@pytest.fixture` notifies nobody.
- `.cargo/` config is off limits, so the model cannot set `rustc-wrapper` or `linker`.
  `cargo fetch` runs on the base-SHA tree only.

**Known limitation.** Related Python tests run with `~/venv` (Python 3.10, scientific
stack), not with each repository's own dependencies, and the sandbox has no network,
so nothing can be installed. A test that needs a missing package fails on the base tree
too. The receipt then shows `baseline_rc` != 0 and no PR is opened (fail closed). That is
a limit of the environment, not of the model.
- Each PR is a draft labelled `open-weight-autonomy`. Its body starts with "Authored
  autonomously by an open-weight model (<model>), not reviewed" and lists the model
  digest, the prompt SHA-256 and the check results.

## GPU and time rules

- Before each wave the job takes the shared lease
  `/mnt/disks/disk-socrateai-local-1/gpu_lease/gpu_lease.py` as holder `ow-autonomy`.
  It waits at most 30 minutes, then skips the wave.
- If an Ollama model is already resident, the wave waits up to 10 minutes for it to
  expire, then skips. It never evicts or shares another job's model.
- After loading the model, free VRAM must be at least 4,300 MiB. This is checked again
  before every attempt.
- Requests use `keep_alive: 20m`. The model is unloaded with `keep_alive: 0` at the end
  of the wave. If the unload fails, the wave keeps the lease, so `ExecStopPost` (which
  acts only when the holder is `ow-autonomy`) unloads the model and then releases the
  lease. `ExecStopPost` also runs when the wave is killed.
- `~/ops/PAUSE` is checked by the launcher, at wave start and before every attempt.
- Each wave stops at start + 75 minutes and never after 04:40 UTC. Dream post-training
  starts at 04:45.

## Models

| wave | timer (UTC) | model | why |
|---|---|---|---|
| 1 | 00:35 | `qwen2.5-coder:7b-instruct` (digest `dae161e27b0e`) | strongest general coding model that fits the T4 with 4,300 MiB headroom |
| 2 | 02:05 | `callensxavier/jepa-x-swarm:v2` (HiveMind JEPA-X swarm, 7.6B qwen2) | the HiveMind model on the same tasks |
| 3 | 03:35 | `qwen2.5-coder:7b-instruct` | second pass of the base coder |

Models that were ruled out:

- `gpt-oss:20b` (13 GB) breaks the 4,300 MiB headroom.
- `deepseek-r1:14b` (9 GB) is a slow reasoning model with marginal headroom.
- The 1.5B and 3B HiveMind dream models are too small for repository edits.

All waves use `num_ctx` 12288 and `num_predict` 2048.

## Files of one night

These live in `verified_runs/ow_autonomy_<night>/`:

- `manifest.json`: the frozen repository list. `repo_list_raw.json` is the `gh repo list`
  snapshot it was frozen from.
- `requests.jsonl`: every model request.
- `night_state.json`: the PR caps, the branch counter and the titles already tried.
- `attempts/<id>.json`: one receipt per attempt (repo, base SHA, model and digest,
  tokens, seconds, files shown, prompt hash, diff stats, checks, outcome, PR URL or
  reason).
- `attempts/<id>/`: `prompt_pick.txt`, `prompt_proposal.txt`, `model_answers.txt`,
  `change.diff`, `pr_body.md`.
- `wave<k>_summary.json` and `logs/wave<k>.log`.

## Commands

```bash
# freeze (done once, before the night)
python3 -I scripts/run_ow_autonomy_wave.py freeze --snapshot <raw.json> --out <run>/manifest.json
# one wave by hand (what the timers run)
scripts/run_ow_autonomy_wave.sh 1 20261221
# morning: collect PRs + CI, build the scoring sheet and the frontier baseline task list
python3 -I scripts/ow_autonomy_collect.py --run-dir <run>
# stop everything
touch ~/ops/PAUSE
systemctl --user stop ow-autonomy-w{1,2,3}-20261221.timer
```
