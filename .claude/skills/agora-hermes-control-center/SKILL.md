---
name: agora-hermes-control-center
description: Use when any AI coding session (Claude Code, Antigravity, Gemini CLI, Codex, OpenCode, Hermes) interacts with the AgoraSwarmHermes Control Center, dispatches PR tasks via agora_task, coordinates shared GCP Tesla T4 GPU jobs (07-16 UTC), or hands off independent verification (Producer != Verifier).
---

# Agora-Hermes Control Center — Universal AI Session Skill

Use this skill whenever a coding session needs to coordinate with **AgoraSwarmHermes** (`xaviercallens/AgoraSwarmHermes`) or share the GCP Tesla T4 host (`socreateai-agora-hermes-node1`).

## 1. Non-Negotiable Environment & Hardware Rules

1. **Disk-2 `HERMES_HOME` (before any Hermes CLI call)**:
   ```bash
   export AGORA_CONTROL_ROOT="/mnt/disks/disk-socrateai-local-1/agora_control"
   export HERMES_HOME="${AGORA_CONTROL_ROOT}/hermes_home"
   ```
   Never leave Hermes writing to `~/.hermes` on the root disk.
2. **Shared GCP Tesla T4 (`15,360 MiB`, `SM 7.5`) Coexistence**:
   - **Daytime interactive/PR window**: **`07:00-16:59 UTC` only**. `17:00-07:00 UTC` belongs to the night queue (`17:00-04:30`) and dream post-training crons (`04:45-07:00`), which take no lease — do **not** launch GPU jobs then.
   - **Exclusive lease**: acquire before any exclusive GPU job and release in `finally` / `trap`:
     ```bash
     python3 /mnt/disks/disk-socrateai-local-1/gpu_lease/gpu_lease.py status
     # Held lease prints: "free": false
     python3 /mnt/disks/disk-socrateai-local-1/gpu_lease/gpu_lease.py acquire --holder <session> --purpose <task> --ttl 1800 --pid $$
     python3 /mnt/disks/disk-socrateai-local-1/gpu_lease/gpu_lease.py release --holder <session>
     ```
   - **VRAM & CPU**: preserve **`>= 4,300 MiB`** free VRAM at all times (`<= 4,800 MiB` cap), use `FP16 + NF4` (`bf16=False`), pin CPU with `taskset -c 2-7` on `>= 8`-core hosts (never touch core `0`).
   - **Forbidden actions**: never touch `/opt/hivemind/t4/`, `.claude/settings.json`, `agora-wiki/raw/`, or delete from `corpus/manifest.json` (Rule `R-82`). Never unload another session's Ollama model or stop Ollama. **Never stop or delete `socreateai-agora-hermes-node1`.**
   - **Emergency stop**: `touch ~/ops/PAUSE`.

## 2. PR Contract (`agora_task`) & `agora:t4` Watcher

Include this YAML block in the PR body (watched repos: `AgoraSwarmHermes`, `HiveMind`, or any federated SocrateAI repo):

```yaml
agora_task:
  id: T4-<YYYYMMDD>-<topic>
  goal_id: G4                    # must exist in AgoraSwarmHermes goals/goals.yaml (G0..G6)
  repo: xaviercallens/<repo>
  domain: quantum_computing      # or ml_training | lean4 | general_code
  target_epistemic_tier: B       # Tier A always requires explicit human merge (H-TIER)
  execution_mode: single_harness # single_harness | cas_factory | cs_interactive (xdeer_research refused)
  preferred_harness: claude      # auto | hermes | claude | agy | opencode | agora-code
  t4_job: quantumlm              # optional, GPU allowlist: jepa_x | gwaya | gwen | quantumlm | biolm
  touched_paths: ["path/to/file.py"]
  auto_merge_eligible: false
```

- **Dry-run contract validation**: `agora-ctl loop plan --pr-body body.md` (requires PR #26 merged; exit `0` accepted, `1` rejected, `2` invalid).
- **Label `agora:t4`**: apply **only when the owner explicitly asks for a T4 GPU run** (`H-GCP`). The PR watcher (`scripts/t4_pr_watcher.py`, cron every 15 min, `07:00-16:59 UTC`) executes `agora-ctl t4-exec --job <t4_job>` from the watcher's checkout once per head commit and posts the JSON receipt as a PR comment. It never executes untrusted PR code, never merges, and never pushes.

## 3. Core `agora-ctl` Commands

- `agora-ctl doctor` — Disk, T4 VRAM headroom, installed harnesses, local services.
- `agora-ctl goals` — Validate and display `goals/goals.yaml`.
- `agora-ctl route "<prompt>" --risk medium` — 40% local open-weight routing policy (`JEPA-X -> GWAYA -> Gwen`).
- `agora-ctl gate <files...>` — Fail-closed Elenchus/GWAYA static & secret gate (`E5`: exit `2` if 0 subjects).
- `agora-ctl ratchet --all` — Append-only defect corpus ratchet (mandatory before commit).
- `agora-ctl egm-verify --allow-cpu-dry-run --target-repo <path>` — Google Elephant-Goldfish Model (EGM) independent verification (see skill `agora-egm-verify`).
- `agora-ctl t4-exec --mode check|plan|execute --job <job>` — Free-T4 `P0` Null-Space LoRA/DPO runner.
- `agora-ctl wiki lint` / `query` / `ingest` — Second Brain compiled scientific wiki.

## 4. Producer != Verifier & Pre-Commit Discipline

- **Never validate your own proof or code as sole verifier**: hand off to a distinct model family (e.g. Claude Code producer -> Antigravity / Qwen-T4 Goldfish verifier, or Antigravity producer -> Claude Code / Qwen-T4 Goldfish verifier) via `agora-egm-verify`.
- **Before committing in `AgoraSwarmHermes`**:
  ```bash
  agora-ctl ratchet --all
  CUDA_VISIBLE_DEVICES="" uv run -p 3.11 --extra dev pytest --cov=agora_control --cov-fail-under=95
  ```
  *(Use Python 3.11 or 3.12; Python 3.14 breaks on an existing argparse `%` help string.)*
- **Human sovereignty (`H-TIER`, `H-GCP`, `H-EXT`, `H-PUB`)**: never self-promote epistemic tiers, never auto-merge, never force-push, and report negative or fail-closed outcomes verbatim.
