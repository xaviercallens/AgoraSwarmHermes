# JEPA-SecLM — Tesla T4 P0 Proxy Step & Zero-GPU CPU Inference Requirements (2026-12-26, amended 2026-12-27)

> **Status:** Prepared by Antigravity (`agy`), awaiting owner review & merge (`H-GCP`, `H-TIER`). Research & defensive security engineering only. Producer != Verifier: independent V2 verification required before any checkpoint promotion.
> **Machine-readable manifest:** [`workflows/seclm_t4_gpu_demand_manifest.yaml`](../workflows/seclm_t4_gpu_demand_manifest.yaml)
> **Pre-registration:** `SocrateAI-Scientific-CryptoShield/prereg/JEPA-SECLM-T4-01.json` (`sha256: 641943538f9430a9a56e27595d746db3cfd46c0d6f1d8aa993381f080ea05ca5`)

## 1. Workloads Summary

| Workload ID | Priority | Hardware | Peak VRAM | Free VRAM Floor | Entrypoint |
| :--- | :---: | :--- | :---: | :---: | :--- |
| **`seclm-p1-p0-proxy-ker-v0-t4`** *(P0 null-space proxy step, no base model; see the note below)* | `P1` | Tesla T4 (`15,360 MiB`, `SM 7.5`, FP16 autocast, `bf16=false`) | some `20 MiB` (starts at `>= 7,800 MiB` free) | `>= 4,300 MiB` | `agora-ctl t4-exec --mode execute --job seclm` |
| **`seclm-p1-cpu-native-scorer`** | `P1` | CPU-only (pure Python stdlib, `< 20 MiB` RAM) | `0 MiB` | `15,360 MiB` | `socrate-crypto jepa-sec --eval-heldout --backend cpu-native` |
| **`seclm-p2-gguf-q4km-cpu-ollama`** *(not ready: needs a 7B adapter that does not exist)* | `P2` | CPU-only (`Ollama`, `OLLAMA_NUM_GPU=0`, `keep_alive=0`) | `0 MiB` | `15,360 MiB` | `bash scripts/deploy_jepa_seclm_cpu.sh --mode ollama --model hivemind-jepa-seclm:v4` |

**Note (27 Dec 2026) on the T4 workload:** `agora-ctl t4-exec --job seclm` (job id `dream-job-6-jepa-seclm-p0-proxy-ker-v0`) is a P0 null-space proxy step: a 2,048-parameter adapter (`B` 64x16, `A` 16x64) on 64-dim hashed features. It loads no base model, applies no NF4 and evaluates no ratchet. It measures no AUROC, so it is no evidence for or against H2 or H3 of the pre-registration. The 7B DPO training that H2 describes is not implemented in this repository. The `20 MiB` figure is the one `README.md` gives for this kind of run; it was not measured for this job.

## 2. Dataset Lineage & Split Isolation (`SocrateAI-Scientific-CryptoShield` PR #58)

- **Unified Corpus (`272` `#![no_std]` Rust candidates, `68` disjoint tasks, `15` security families, `272/272` `rustc`-compiled, `0` comments):**
  - Train-only SFT (`68` passing rows, `0` test rows): `artifacts/jepa_seclm/lora_sft_seclm.jsonl` (`bec8d7fe6f2802da9e4ea35ec557931ee57c98385008d771a313bc9de7fc86b9`)
  - Train-only DPO (`136` chosen/rejected pairs, `0` test rows): `artifacts/jepa_seclm/rl_dpo_seclm_pairs.jsonl` (`101eec03b291262d5b3669b3a22d11073fdbcdbecc152f1febc6965297195f53`)
  - Held-out Eval (`136` unseen candidates across `34` unseen tasks, `0` train rows): `artifacts/jepa_seclm/heldout_seclm_eval.json` (`8fae92c726b24ab2357c1c184d3fdcd3ce3c4cede7292c63e711742089576f96`)
- **Anti-Verification-Facade & Anti-Silent-CPU-Fallback Guardrails (`LL-42-e` / `LL-43`):**
  - `t4_gpu_execution.py` reports `not_run` (exit 2) whenever a job ran without CUDA, with or without `--allow-cpu-fallback`. This rule comes from PR #55 and is not changed here.
  - Daytime window only (`07:00–16:59 UTC`), exclusive `gpu_lease.py`, zero writes to protected paths (`/opt/hivemind/t4/`, `.claude/settings.json`, `agora-wiki/raw/`, `corpus/manifest.json`).
- **Immediate CPU Baseline (`seclm-p1-cpu-native-scorer`):** Already verified at **`0.7026` held-out AUROC** (`+0.1529` over NC1 length baseline `0.5497`, NC2 shuffled control `0.5495`, $P_0$ residual `9.32e-18`, `0 MiB` GPU VRAM), with weak families (`hybrid_kem 0.4444`, `dec2026_dual_kem 0.5000`, `dec2026_fault_guards 0.5000`, `pki_tls 0.5556`) disclosed verbatim. They motivate a 7B DPO training, which is not implemented here.
