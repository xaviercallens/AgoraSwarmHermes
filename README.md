# AgoraSwarmHermes

[![CI](https://github.com/xaviercallens/AgoraSwarmHermes/actions/workflows/agora-ci.yml/badge.svg)](https://github.com/xaviercallens/AgoraSwarmHermes/actions/workflows/agora-ci.yml)
[![Lean 4 Tier-A Certified](https://img.shields.io/badge/Lean_4_v4.34.0--rc2-44_Theorems_%7C_0_sorry-blue)](lean4/AGORA_SPEC_CERTIFICATE.json)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**AgoraSwarmHermes** is a neuro-symbolic multi-agent control center for scientific computing, formal mathematics, systems engineering, and autonomous AI research across **Linux**, **macOS**, and **Google Cloud Platform (GCP)**.

It unifies **Hermes Agent**, **Claude Code**, **Google Antigravity (`agy`)**, **OpenCode**, **CAS (Coding Agent System)**, **Claude Squad (`cs`)**, **`xclaurst`**, and **`xdeer-flow`** behind:
1. **Fail-Closed Elenchus Epistemic Guardrails** (`Tier X < C < L < B < A`, anti-wind-egg checks, statement-lock anti-substitution verification, `E5` absence-check enforcement, and an append-only defect ratchet),
2. **A 44-Theorem Lean 4 Formal Specification (`0 sorry`)** sealed by a cryptographic SHA-256 certificate ([`lean4/AGORA_SPEC_CERTIFICATE.json`](lean4/AGORA_SPEC_CERTIFICATE.json)),
3. **Progressive `10% -> 20% -> 30% -> 40%` Open-Weight Cascade Routing** (`Turn 1: JEPA-X specialist -> Turn 2: GWAYA repair -> Turn 3: Gwen open-weight last resort -> Turn 4: Frontier fallback`) across `simple -> facile -> moyen` curricula via **HiveMind OpenRouter** & local Tesla T4 (`>= 4,300 MiB` VRAM guard + Spot VM fallback),
4. **A Quad-Store Compiled Scientific Second Brain** combining an immutable-raw **Karpathy / Spisak LLM Wiki**, **Redis Streams** short-term memory (`agora:stm:conversations`, `agora:stm:cascade_traces`) with zero-trust secret scrubbing, **1536-dim InfoNCE / ChromaDB** retrieval, and **Neo4j Cypher** knowledge-graph export via `agora-brain-mcp`,
5. **Nocturnal Dream Consolidation, `P0` Null-Space QLoRA & Verifier-Reward RL (`Kernel-GRPO` + `Cascade-DPO`)** (`Lesson I4` strict separation between generative code/proof SFT and critique DPO).

---

## Architecture

```mermaid
flowchart TD
    Human["Human Principal (Goals G0-G5 & Tier-A Statement Adequacy)"]
    PR["GitHub PR Task Contracts + AMCP CloudEvents 1.0 (HMAC-SHA256 / Kafka)"]

    subgraph Cockpits["Layer 1 — Multi-Harness Agent Cockpits (Isolated Git Worktrees)"]
        Hermes["Hermes Agent Supervisor"]
        CAS["CAS (Rust MIT Factory)"]
        CS["Claude Squad (tmux TUI)"]
        Agents["Claude Code | agy | OpenCode | xclaurst | xdeer-flow"]
    end

    subgraph Router["Layer 2 — Progressive 10% -> 40% Neuro-Symbolic Router"]
        Local["Open-Weight Swarm: Gwen / GWAYA / JEPA-X / JEPA-X^2 / JEPA-LeanLM"]
        Frontier["Frontier Tribunal (Producer != Verifier): Claude Ultra <-> Gemini / Carbon"]
        T4Guard["Tesla T4 Guard (>= 4,300 MiB free) + Ephemeral Spot VM Fallback"]
    end

    subgraph Elenchus["Layer 3 — Fail-Closed Elenchus Gate & Oracles"]
        Gate["Statement-Lock + Anti-Wind-Egg + GWAYA Zero-Stub AST + E5 Absence Check"]
        Oracles["Deterministic Oracles: Lean 4 Kernel | Cargo/Verus | Exact SymPy Q + Neg Ctrl | Pytest/ASAN"]
        Ratchet["Append-Only Defect Corpus Ratchet (corpus/manifest.json)"]
    end

    subgraph Brain["Layer 4 & 5 — Quad-Store Second Brain & Nightly P0 Distillation"]
        Scrubber["Zero-Trust Secret & PII Scrubber"]
        Stores["Immutable raw/ + Compiled LLM Wiki | Redis STM | 1536-d Vector | Neo4j Cypher"]
        Nightly["Nightly REM Loop: Lesson-I4 Split + P0 Null-Space LoRA + 5-Gate Promotion Ratchet"]
    end

    Human --> PR --> Cockpits
    Cockpits --> Router
    Local --- T4Guard
    Router --> Gate --> Oracles --> Ratchet
    Oracles --> Scrubber --> Stores --> Nightly --> Local
```

---

## Formal Specification in Lean 4 (44 Theorems, `0 sorry`, Tier A)

All core invariants of **AgoraSwarmHermes** are formalized and kernel-checked in Lean 4 (`leanprover/lean4:v4.34.0-rc2`, zero external dependencies) under [`lean4/`](lean4/), audited via `#print axioms` in [`lean4/AgoraSpec.lean`](lean4/AgoraSpec.lean), and bound to source and `.olean` SHA-256 digests in [`lean4/AGORA_SPEC_CERTIFICATE.json`](lean4/AGORA_SPEC_CERTIFICATE.json).

| Lean 4 Module | Theorems | Key Verified Invariants |
| :--- | :---: | :--- |
| [`AgoraSpec/EpistemicElenchus.lean`](lean4/AgoraSpec/EpistemicElenchus.lean) | **11** | Strict hierarchy `X < C < L < B < A`; LLM outputs capped at `X`; Tier A kernel + standard-axiom soundness; constructive CryptoShield (`0 Classical.choice`); Tier B failing negative control; `E5` refusal on `0` subjects or missing tool; **`statement_lock_blocks_theorem_substitution`** |
| [`AgoraSpec/Routing4060.lean`](lean4/AgoraSpec/Routing4060.lean) | **13** | **`progressive_ramp_10_20_30_40_monotone`**; **`gwen_strictly_last_resort_in_openweight_cascade`**; **`curriculum_difficulty_order_strict`** (`simple < facile < moyen`); **`grpo_verifier_reward_strict_separation`**; `40%` local ratio (`3:2` bound); strict `Producer != Verifier`; **Lesson I4** adapter disjointness; TSV-M `> 6` specialists |
| [`AgoraSpec/SecondBrainWiki.lean`](lean4/AgoraSpec/SecondBrainWiki.lean) | **5** | SHA-256 immutability of `raw/` (single & batch); Tier A/B wiki pages require cryptographic oracle receipts; `/second-brain-lint` soundness; zero-secret ingestion guard |
| [`AgoraSpec/GovernanceAmcp.lean`](lean4/AgoraSpec/GovernanceAmcp.lean) | **8** | Human sovereignty over `dev.decision` events; AMCP event acceptance (the signature check is an input of the model; the code uses HMAC-SHA256); **Rule R-82** path firewall (`/opt/hivemind/t4`, `.claude/settings.json`, `raw/`, `corpus/manifest.json`); append-only manifest monotonicity; mandatory kill criterion per goal |
| [`AgoraSpec/HardwareFinOpsNightly.lean`](lean4/AgoraSpec/HardwareFinOpsNightly.lean) | **7** | Tesla T4 `>= 4,300 MiB` free VRAM preservation; exclusive GPU lease non-preemption; 5-gate nightly promotion ratchet; Reachy Mini non-clamping CBF safety; GCP `<= $150/mo` FinOps & `min-instances=0` compliance |
| **Total (`AgoraSpec.lean`)** | **44** | **`0 sorryAx`, `0` custom axioms (`{Classical.choice, Quot.sound, propext}` only)** |

Verify the certificate or rebuild from source:

```bash
# Independent cryptographic verification (< 1s)
agora-ctl lean-cert-verify

# Full rebuild via Lean 4 kernel + axiom footprint audit
agora-ctl lean-certify
```

---

## Empirical 5-Scenario Validation (`Open-Weight` vs `Frontier Carbon`)

[`scripts/run_5scenario_socrate_hermes_validation.py`](scripts/run_5scenario_socrate_hermes_validation.py) validates 5 real micro-changes inside isolated Git worktrees across scientific and systems repositories, then benchmarks single-shot (`Pass@1`) local open-weight models (`Gwen`, `GWAYA`, `JEPA-LeanLM`) against `Carbon` (`gemini-4-carbon-high`) under live Elenchus + domain-oracle gating. Full machine-readable telemetry is archived in [`artifacts/socrate_hermes_5scenario_eval.json`](artifacts/socrate_hermes_5scenario_eval.json).

### 1. Isolated Worktree Micro-Change Validation (`5/5 PASS`)

| Scenario | Target Domain & Repository | Deterministic Oracle | Verdict |
| :--- | :--- | :--- | :---: |
| **`S1_Lean4_Math`** | Lean 4 telescoping energy lemma (`triangular-universal-optimality-lean`) | `lean` kernel + `#print axioms` + `expected_signature` lock | **PASS (Tier A)** |
| **`S2_Rust_SUNDIALS`** | `SerialVector::max_abs_diff` (`rusty-SUNDIALS`) | `cargo test -p nvector` + `rustc --test` | **PASS** |
| **`S3_Physics_DualScale`** | Fricke orbifold exact identity (`DualScaleSimulator`) | SymPy exact `Rational(1, 16)` + failing `Rational(1, 12)` negative control | **PASS (Tier B)** |
| **`S4_Security_PersonaShield`** | URL-decoded path traversal & SSRF guard (`xPersonaShield`) | `pytest` (6/6 traversal payloads blocked) | **PASS** |
| **`S5_AI_SocrateHermes_10pct`** | Stage-1 `10%` deterministic canary scheduler (`AgoraSwarmHermes`) | Exact `10/100 (10.0%)` slot verification | **PASS** |

### 2. Model Evaluation & Live Guardrail Findings

During evaluation, a concurrent nocturnal Lean 4 proving job (**Leech M4**) held the local Tesla T4 at `1,619 MiB` free VRAM (`< 4,300 MiB` guard). `wait_for_t4_or_spot_fallback` waited `15.08s`, refused to evict or starve the active T4 workload, emitted the ephemeral Spot T4 fallback command (`~$0.16/h`), and executed the benchmark in **zero-new-VRAM coexistence mode** (`:8294` warm resident slot + `-ngl 0` CPU inference):

| Model | Tier / Family | Validated Pass Rate (`Pass@1`) | Key Empirical Observation |
| :--- | :--- | :---: | :--- |
| **`gemini-4-carbon-high`** | Frontier (`Carbon`) | **`5/5 (100.0%)`** | Passed all 5 Elenchus gates and domain oracles |
| **`gwaya-qwen2.5-coder-3b-q4_k_m`** | Open-Weight (`GWAYA` 3B) | **`3/4 (75.0%)`** | Solved `S2` (Rust), `S3` (SymPy exact physics), and `S5` (`10%` canary) on first shot |
| **`qwen2.5-coder-7b` (`:8294` warm)** | Open-Weight (`Gwen` 7B) | **`3/5 (60.0%)`** | Solved `S2`, `S3`, `S5` (`1.3–3.7s`); Lean 3 `begin..end` drift on `S1` caught by Lean 4 kernel |
| **`jepa-leanlm-v2-1.5b-q8_0`** | Open-Weight (`JEPA-X` 1.5B) | **`1/2 (50.0%)`** | Solved `S5`; attempted theorem mutation on `S1` **caught live by `ELENCHUS_STATEMENT_SUBSTITUTION`** |
| **Aggregate Open-Weight (`Pass@1`)** | Local `$0` marginal cost | **`7/11 (63.6%)`** | **`0` silent false positives**: 100% of open-weight misses (`4/11`) were deterministically blocked and routed to repair/Frontier |

### 3. Nocturnal 10-Scenario / 10-Repo Campaign (`10% -> 20% -> 30% -> 40%` Ramp + Dream LoRA/RL)

[`scripts/run_nocturnal_10scenario_campaign.py`](scripts/run_nocturnal_10scenario_campaign.py) (archived in [`artifacts/nocturnal_10scenario_dream_rl_report.json`](artifacts/nocturnal_10scenario_dream_rl_report.json)) executes 10 scenarios across **10 distinct repositories** in `simple -> facile -> moyen` curriculum order using the strict cascade **`JEPA-X` (Turn 1) -> `GWAYA` (Turn 2) -> `Gwen` (Turn 3 last resort) -> `Frontier` (Turn 4)**:

- **Open-Weight Cascade Solve Rate:** **`9/10 (90.0%)`** (`JEPA-X`: `3` Turn-1 wins; `GWAYA`: `5` Turn-2 verifier-guided repair wins including all 3 Lean 4 kernel proofs; `Gwen` last resort: `1` Turn-3 Rust rescue win; `Frontier`: `1` Turn-4 escalation on multi-pass URL traversal after our 6s sandbox caught an open-weight infinite `while` loop).
- **Progressive Ramp Transitions:** Automatically promoted `10% -> 20% -> 30% -> 40%` across curriculum checkpoints.
- **Redis STM & Dream LoRA/RL Consolidation:** Scrubbed turns & RL traces recorded to `agora:stm:conversations` and `agora:stm:cascade_traces`; compiled **10 Tier-A/B Wiki pages**, **`P0` Null-Space QLoRA SFT datasets** (`||B A_proj V_0^T||_F = 1.03e-15`), **10 `Kernel-GRPO` rollout groups**, and **8 `Cascade-DPO` preference pairs** (`agora-ctl dream-verify`, [`scripts/launch_dream_lora_rl_training.py`](scripts/launch_dream_lora_rl_training.py)).

### 4. P0 Null-Space Proxy Step on a Free Tesla T4 (`agora-ctl t4-exec`)

When nocturnal jobs leave the Tesla T4 free (admission threshold per job, `>= 4,300 MiB` free VRAM kept, see [`AgoraSpec/HardwareFinOpsNightly.lean`](lean4/AgoraSpec/HardwareFinOpsNightly.lean)), [`src/agora_control/loops/t4_gpu_execution.py`](src/agora_control/loops/t4_gpu_execution.py) and [`scripts/run_gcp_t4_gpu_execution.sh`](scripts/run_gcp_t4_gpu_execution.sh) run a **P0 null-space proxy step** for each job family (`jepa_x`, `gwaya`, `gwen`, `quantumlm`, `biolm`) under an exclusive `gpu_lease`.

**What the job is:** a 2,048-parameter adapter (`B` 64×16, `A` 16×64, projected by `P0 = I - V_0^T V_0`) trained for `--steps` steps on 64-dim hashed character-trigram features of the job's SFT/RL rows. **No base model is loaded, no quantization is applied, and no ratchet is evaluated.** The model names in the plan (`model_declared`, e.g. Qwen2.5-Coder 1.5B/3B/7B) only say which family the data was prepared for; every receipt records `model_loaded: null`, `trained_params`, `quantization_applied: "none"` and `ratchet: not_evaluated`. A run takes about a second and some 20 MiB of CUDA.

**What a receipt guarantees** (audit of 26 Dec 2026):

- `execution_backend: cuda_t4` only when every job ran on torch CUDA with a peak CUDA allocation above 0 on a device whose CUDA name is a Tesla T4 (another GPU is labelled `cuda:<its name>`). Without CUDA torch the run is `not_run` (exit 2) and nothing runs. `--allow-cpu-fallback` runs a CPU check that trains nothing; it is reported `not_run`, never `pass`.
- Every metric in a receipt is measured in that run or `null`: losses, P0 leakage, adapter norm and peak CUDA on CUDA; example counts and the feature margin from the job's rows. No metric is a literal or is derived from literal rewards. The CPU fallback's 16×16 P0 check is a synthetic self-check and is labelled as such.
- A run is `pass` only when every requested job ran and passed its checks. Skipped jobs are listed (`jobs_skipped`); a partial `--job all` is `fail`, and a run where every job was skipped is `not_run`. A job that raises ends the run with status `error`, and the receipt is still written.
- The P0 check uses an absolute bound (`||B A P0 V_0^T||_F < 1e-5`). It can give a false `fail` when the adapter norm grows (about ≥ 32 steps on ≥ 500 rows); a bound relative to the adapter norm is proposed for later.
- Each run writes a **new** receipt, `nightly/receipts/t4_exec/t4_exec_<job>_<UTC stamp>_<sha8>.json`, which is never overwritten. It holds start and end UTC, duration, torch and CUDA versions, VRAM sampled during each job, and the sha256 of every training file.
- The T4 PR watcher ([`scripts/t4_pr_watcher.py`](scripts/t4_pr_watcher.py)) admits each job with its own VRAM need (7,800 MiB for `gwen`, `quantumlm`, `biolm` and EGM) and checks that torch CUDA is available in its interpreter before any GPU job. If either fails, or the preflight times out, the job is `not_run` or waits, and the PR keeps its attempt; the watcher comments once per head. A job that times out is marked `error` and the pass goes on. The watcher posts its own verdict and a short summary, and never posts `pass` when a job used a fallback or ran off a Tesla T4. A lease lockfile left by a killed run (dead pid) is reclaimed.

```bash
# 1. Check free VRAM and the safe PyTorch memory cap (nvidia-smi only, no CUDA context):
agora-ctl t4-exec --mode check

# 2. Show the plan: declared families, datasets and checkpoint directories:
agora-ctl t4-exec --mode plan --job all

# 3. Run the proxy step for every family (CUDA required; exit 0 pass, 1 fail, 2 not_run):
./scripts/run_gcp_t4_gpu_execution.sh --job all --steps 32
```

The former `--with-full-quantumlm-7b` flag was removed: it trained no LLM at all, because the chained QuantumComputing script ran without `--with-hf-nf4`. For an LLM run, call that repository's `scripts/run_agora_t4_quantum_pr.sh --with-hf-nf4` directly.

---

## Repository Structure

```text
AgoraSwarmHermes/
├── AGENTS.md                        # Non-negotiable Elenchus, VRAM, Disk-2 & FinOps agent rules
├── GOALS.md / goals/goals.yaml      # Goal Register (G0-G5) with mandatory kill criteria
├── CITATION.cff / LICENSE           # Citation metadata & MIT License
├── configs/                         # Hermes (Linux/macOS), CAS, Claude Squad & 40/60 routing profiles
├── corpus/                          # Planted defect fixtures (E1-E6) & append-only manifest.json
├── lean4/                           # 40-theorem Lean 4 spec + AGORA_SPEC_CERTIFICATE.json
├── workflows/                       # PR swarm, M0 absence sweep, Leech M4 night & REM distillation workflows
├── scripts/                         # Disk-2 cockpit installer, opt-in Elenchus hooks & 5-scenario benchmark
├── artifacts/                       # Empirical 5-scenario Open-Weight vs Carbon evaluation JSON
├── src/agora_control/
│   ├── cli.py                       # `agora-ctl` unified CLI
│   ├── config.py / doctor.py        # Multi-OS path resolution, Rule R-82 firewall & T4 VRAM doctor
│   ├── elenchus_gate.py             # Statement-lock, anti-wind-egg, zero-stub AST & E5 absence gate
│   ├── ratchet.py / scrubber.py     # Append-only defect ratchet & zero-trust secret/PII scrubber
│   ├── routing.py                   # Neuro-symbolic router, Lesson I4 split & cross-family advisor
│   ├── integrations/                # Lean 4 kernel/cert, JEPA-LeanLM (:8094/:8096), Redis STM, AMCP/Kafka, Git worktrees
│   ├── loops/                       # Maieutics-Elenchus repair, 10%->40% ramp, PR swarm & Nightly REM loops
│   └── second_brain/                # Karpathy/Spisak LLM Wiki engine, Neo4j Cypher compiler & MCP server
└── tests/                           # Unit, tamper-control & live integration suite (>= 95% coverage)
```

---

## Quickstart

### 1. Install

```bash
git clone https://github.com/xaviercallens/AgoraSwarmHermes.git
cd AgoraSwarmHermes
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### 2. Run Core `agora-ctl` Commands

```bash
# Inspect hardware health, T4 VRAM headroom (>= 4,300 MiB), and local daemons
agora-ctl doctor

# Validate Goal Register (G0-G5) and kill criteria
agora-ctl goals

# Run the Elenchus append-only defect ratchet (planted defects + clean controls + E5 self-test)
agora-ctl ratchet --all

# Verify the 40-theorem Lean 4 cryptographic certificate
agora-ctl lean-cert-verify

# Route a task under the neuro-symbolic open-weight + cross-family advisor policy
agora-ctl route "Prove theorem scaled_riesz_defect_telescope in Lean 4 with omega" --risk medium

# Run fail-closed Elenchus + secret + zero-stub gate on target files
agora-ctl gate src/agora_control/elenchus_gate.py lean4/AgoraSpec.lean

# Start the unified JSON-RPC 2.0 MCP server for Claude Code / agy / OpenCode / Hermes
agora-ctl mcp

# Fidelity tests for one node of a Lean proof (definitions to read, totalisation traps, mutants, replay, comparison table, record); see docs/NODE_FIDELITY.md
agora-ctl node defs FILE.lean --root THEOREM

# Hourly improvement loop (open-weight junior fixes one linter finding) and its listener (verifies and merges inside the owner's dated policy); see docs/HOURLY_IMPROVE.md
agora-ctl autonomy status
```

### 3. Run the Verification Suite

```bash
CUDA_VISIBLE_DEVICES="" pytest -v --cov=agora_control --cov-fail-under=95
```

---

## Ecosystem & License Notes

- **Core License:** `AgoraSwarmHermes` is released under the [MIT License](LICENSE).
- **External TUI Boundary:** [`configs/claude-squad.config.json`](configs/claude-squad.config.json) configures the optional external `cs` (`Claude Squad`) terminal multiplexer as an isolated standalone binary; no AGPL-3.0 code is linked or vendored in this repository.
- **Sister Repositories:**
  - [HiveMind](https://github.com/xaviercallens/HiveMind) — OpenRouter & distributed volunteer GPU swarm (`hivemind/jepa-leanlm-v3`, `hivemind/deepseek-lean`, `hivemind/goedel-lean`)
  - [AMCP](https://github.com/xaviercallens/amcp) — Agent Mesh Communication Protocol (Java framework, `CloudEvents 1.0`)
  - [GWAYA-GwenLayaOpenModel](https://github.com/xaviercallens/GWAYA-GwenLayaOpenModel) — Open-weight coding & neuro-symbolic model family
  - [xclaurst](https://github.com/xaviercallens/xclaurst) & [xdeer-flow](https://github.com/xaviercallens/xdeer-flow) — Rust coding harness & deep scientific research workflows
