# Agora-Hermes Control Center — Shared Agent Rules (`AGENTS.md`)

1. **Elenchus Epistemic Hierarchy (`X < C < L < B < A`):**
   - Every LLM output (local or frontier) starts at **Tier X (Maieutics)** and can **never** self-promote.
   - **Tier B** requires deterministic exact arithmetic ($\mathbb{Q}/\mathbb{Z}$) **or validated ball/interval
     arithmetic** (Arb, `python-flint`: every operation carries a rigorous enclosure, and the statement's
     enclosure must exclude the alternative) + a negative control demonstrated to fail. Float64
     outward-rounded intervals do not qualify and stay at Tier X.
   - **Tier A** requires Lean 4 kernel compilation, `0 sorry`, axiom footprint inside `{propext, Classical.choice, Quot.sound}` (or pure constructive `0 Classical.choice` for CryptoShield), non-vacuity (`elenchus_check`), and human statement-adequacy approval.
2. **Fail-Closed & Absence-Check Rule (`E5`):**
   - Any check whose pass condition is an absence of findings MUST assert `subjects_scanned > 0`. Missing toolchains return exit code `2` (`not_run`), never `0` (`clean`).
3. **Rule R-82 (Human Boundary):**
   - Agents NEVER edit `.claude/settings.json`, NEVER install their own blocking hooks, NEVER weaken or delete entries from `corpus/manifest.json` (append-only), NEVER mutate `agora-wiki/raw/`, and NEVER emit `io.hivemind.amcp.dev.decision`.
4. **Hardware, Storage & FinOps Guards:**
   - NEVER touch `/opt/hivemind/t4/`.
   - Maintain `>= 4,300 MiB` free VRAM on Tesla T4; acquire `gpu_lease.py` before exclusive GPU jobs; run CPU tests with `CUDA_VISIBLE_DEVICES=""`.
   - Keep all stores, worktrees, caches, and checkpoints on Disk 2 (`/mnt/disks/disk-socrateai-local-1/agora_control/`) or `/mnt/data` on `xavkal-svr2`.
   - Enforce GCP monthly budget ceiling `<= $150 USD` (`d1_cost_estimate.py`, `38/38` Cloud Run at `min-instances=0`, Spot VMs/TPUs only).
5. **40 % Local Open-Weight Routing & Lesson I4:**
   - Route `>= 40 %` of eligible calls to local/swarm open-weight specialists (`JEPA-X`, `GWEN`, `GWAYA`, `DeepSeek-Lean`, `Goedel-Lean`) first with a 2–3 turn oracle repair loop before escalating to Frontier (`Claude Ultra` / `Gemini Ultra`).
   - Strictly separate generative code/proof LoRA datasets from verbose review/critique DPO datasets (**Lesson I4**).
6. **Ratchet Before Commit:**
   - Run `agora-ctl ratchet --all` and `CUDA_VISIBLE_DEVICES="" uv run pytest --cov=agora_control --cov-fail-under=95` before any commit.

## Measurement honesty (see `docs/LL.md`)

- No literal constants inside a score; incumbent, candidate and control share one scoring function.
- No promotion without held-out cases; no experiment before the oracle self-check passes.
- A run writes only to a new directory; back up anything a manual run can overwrite.
- Report the gain against the base model and against the control, with a confidence interval.
