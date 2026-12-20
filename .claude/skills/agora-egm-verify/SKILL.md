---
name: agora-egm-verify
description: Use when any AI coding session (Claude Code, Antigravity, Codex, OpenCode, Hermes) needs to run independent Google Elephant-Goldfish Model (EGM) verification on CPU dry-run or on the shared GCP Tesla T4 VM via AgoraSwarmHermes Control Center.
---

# Agora EGM Independent Goldfish Verifier (`agora-egm-verify`)

Implements Google's **Elephant-Goldfish Model** (`google/elephant-goldfish-model` v0.2.0, Apache-2.0, Oct 2026) inside AgoraSwarmHermes to satisfy `AGENTS.md` Rule 2 (`Producer != Verifier`) with zero producer-chat contamination.

## 1. When to Use

- After a wave or PR finishes in `SocrateAI-Scientific-QuantumComputing`, `AgoraSwarmHermes`, `HiveMind`, or companion repos, and you need an **independent cold verification** + **dated Drift Report** (`YYYY-MM-DD_EGM_DRIFT_REPORT.md`) + **SHA-256-sealed receipt**.
- Whenever frontier subagent quotas are exhausted and verification should run deterministically + via local open-weight models (`qwen2.5-coder:7b` / `gemma2:9b` / `qwen2.5-coder:1.5b`) on the GCP Tesla T4 VM.

## 2. Hard Invariants (Fail-Closed)

1. **Elephant No-Code Rule**: target repository is opened strictly read-only; pre-run and post-run SHA-256 hashes prove `0` mutations (`EGM_TARGET_REPO_MUTATED` on any drift).
2. **Goldfish Zero-Context Isolation**: producer chat history, transcripts, `LL.md`, and self-audit narratives (`*_audit.md`) are blocked from Goldfish inputs (`EGM_CONTEXT_CONTAMINATION`).
3. **Distinct Model Family**: `--producer-model` and `--verifier-model` MUST belong to different families (e.g. `gemini-2.5-pro` != `qwen2.5-coder:7b`, or `claude-3-7-sonnet` != `qwen2.5-coder:7b`). Same family fails closed (`exit 1`).
4. **T4 Coexistence (`07:00-16:59 UTC`)**: live T4 runs require `>= 7,800 MiB` free VRAM at admission (`>= 4,300 MiB` preserved), `gpu_lease.py` free (`"free": false` blocks), `util <= 15%`, `taskset -c 2-7` on `>= 8`-core hosts, and `HERMES_HOME` on Disk 2. Live busy GPU (`< 4,300 MiB` free) fails closed (`exit 2`) even if `--allow-cpu-dry-run` is set.
5. **No Tier Promotion**: verdicts stay `PASS (proposed — awaiting H-TIER human review)` or `FAIL`.

## 3. Commands

### CPU Dry-Run (Local / CI / Any Time)

```bash
CUDA_VISIBLE_DEVICES="" agora-ctl egm-verify \
  --allow-cpu-dry-run \
  --target-repo /path/to/SocrateAI-Scientific-QuantumComputing \
  --producer-model gemini-2.5-pro \
  --verifier-model qwen2.5-coder:7b \
  --prereg prereg/QC-W25-CODE-AUDIT-COVERAGE95.json \
  --work-dir /tmp/agora_egm_dryrun
```

### Live GCP Tesla T4 VM (`07:00-16:59 UTC`, after owner `H-GCP` approval)

```bash
export AGORA_CONTROL_ROOT="/mnt/disks/disk-socrateai-local-1/agora_control"
export HERMES_HOME="${AGORA_CONTROL_ROOT}/hermes_home"

bash scripts/run_egm_goldfish_t4_when_free.sh \
  --target-repo /mnt/disks/disk-socrateai-local-1/SocrateAI-Scientific-QuantumComputing \
  --producer-model gemini-2.5-pro \
  --verifier-model qwen2.5-coder:7b \
  --prereg prereg/QC-W25-CODE-AUDIT-COVERAGE95.json \
  --min-free-mib 7800 \
  --consecutive-free 2
```

- Pass `--once` in cron to exit `75` immediately if busy or outside `07:00-16:59 UTC`.
- Never pass `--autostop-vm` on the shared `socreateai-agora-hermes-node1` host (reserved exclusively for ephemeral Spot VMs).

## 4. Outputs (Immutable Timestamped Run Dir — `LL-5`)

Each run writes a fresh folder under `<work-dir>/runs/YYYY-MM-DD_egm_goldfish[-N]/`:
- `elephant_spec_manifest.json`
- `YYYY-MM-DD_EGM_DRIFT_REPORT.md`
- `EGM_GOLDFISH_VERIFICATION_REPORT.md`
- `egm_goldfish_verifier_receipt.json` + `.sha256`
