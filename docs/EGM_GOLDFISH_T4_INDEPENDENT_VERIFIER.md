# Elephant-Goldfish Model (EGM) Independent Verifier on GCP Tesla T4

- **Repository**: `xaviercallens/AgoraSwarmHermes` (Hermes Control Center)
- **Served Goals (`GOALS.md`)**: `G0` (Fleet Disk & T4 VRAM Hygiene), `G2` (Elenchus Fail-Closed Guardrail & `E5` Absence Rule), `G4` (Multi-Harness Swarm `Producer != Verifier` Tribunal)
- **Literature Basis (Tier L)**:
  - Brian Suchy, Jim Quinn, Elise Ewing, Oliver Newth & Dave Rensin, *Introducing the Elephant-Goldfish Model plugin: scaling design-driven AI software development*, Google Open Source Blog, 2026-10-22 (`https://opensource.googleblog.com/2026/10/introducing-elephant-goldfish-model-plugin.html`)
  - Official Apache-2.0 reference implementation: `google/elephant-goldfish-model` (v0.2.0, `https://github.com/google/elephant-goldfish-model`)
  - Dave Rensin, *Elephants, Goldfish, and the New Golden Age of Software Engineering*, 2026-04-27 (`https://research.google/pubs/elephants-goldfish-and-the-new-golden-age-of-software-engineering/`)
- **Epistemic Status**: `proposed (awaiting H-TIER / H-GCP human review)` — this module **never** self-promotes epistemic tiers and **never** crosses human gates (`H-TIER`, `H-GCP`, `H-EXT`, `H-PUB`).

---

## 1. Motivation & Problem Statement

In multi-agent scientific software workflows (such as `SocrateAI-Scientific-QuantumComputing` Waves 19–25 / PR `#29`), frontier subagent quotas can be temporarily exhausted while rigorous **independent verification** (`AGENTS.md` Rule 2: `Producer != Verifier`) remains mandatory.

Google's **Elephant-Goldfish Model (EGM)** directly addresses confirmation bias and context-collapse blind spots by separating work into three strict roles:

| EGM Role | Context Boundary | Responsibility in AgoraSwarmHermes |
|---|---|---|
| **Elephant** | Context-rich architectural memory (`prereg/*.json`, `GOALS.md`, file SHA-256 locks); **No Code rule** | Builds an immutable `elephant_spec_manifest.json` from checked-in specs, target files, and objective oracle commands without mutating the target repo. |
| **Goldfish** | **Zero-context, stateless** cold reviewers; **NO producer chat history, transcripts, `LL.md` rationalizations, or self-audit narratives** | Runs the 5-stage EGM adversarial review (`zoom_out_1`, `comprehension`, `antagonistic_critique`, `zoom_out_2`, `readiness_go_nogo`) + objective deterministic oracles + T4 open-weight LLM critic (`keep_alive=0`, distinct model family). |
| **Human (`H-TIER` / `H-GCP`)** | Final executive reviewer | Inspects the dated drift report and SHA-256-sealed receipt; decides tier promotion, fixes, or merge. *"A review does not replace tests or human judgment."* |

---

## 2. Hard Invariants (Fail-Closed)

1. **Fresh Stateless Context Enforcement (Google EGM Hard Stop)**:
   - Every Goldfish pass receives a fresh `goldfish_session_id`, an empty conversation history (`context: []`), and an input bundle verified by `validate_goldfish_context_isolation()`.
   - Any inclusion of forbidden producer-context keys/markers (`chat_history`, `producer_reasoning`, `transcript.jsonl`, `*_audit.md`, `LL.md`) raises a blocking **`EGM_CONTEXT_CONTAMINATION`** finding and aborts the review.
2. **Producer ≠ Verifier Model-Family Separation (`AGENTS.md` Rule 2)**:
   - `enforce_distinct_verifier_family(producer_model, verifier_model)` compares canonical model families (`gemini`, `claude`, `gpt/codex`, `qwen`, `gemma`, `llama`, `deepseek`, `deterministic_oracle`).
   - Identical model families fail closed with **`EGM_PRODUCER_VERIFIER_COLLISION`** (`exit_code=1`).
3. **Elenchus Absence Rule (`E5`)**:
   - `subjects_scanned == 0` (no specs or target files scanned), missing CUDA/GPU when `--require-cuda` is set, or `< 4,300 MiB` free VRAM on a live GPU returns `status="not_run"` (`exit_code=2`), **never** a vacuous `pass`.
4. **GCP NVIDIA Tesla T4 (`SM 7.5` Turing, `15,360 MiB`) Coexistence & Auto-Stop Guards (`G0`, `R-82`)**:
   - **VRAM cap**: `<= 4,800 MiB` per process, preserving **`>= 4,300 MiB`** free VRAM headroom at all times (`min_free_mib = 7800` at waiter admission).
   - **Precision**: `FP16 + NF4` (`bf16=False`, no native BF16 on `SM 7.5`).
   - **Ollama residency**: every `/api/chat` request sets `"keep_alive": 0` and `"options": {"temperature": 0.0}` so the T4 releases VRAM immediately after each stateless Goldfish pass.
   - **Exclusive GPU lease**: acquires `gpu_lease.py` (when installed) + Disk-2 atomic PID lockfile (`O_CREAT | O_EXCL`) and releases in `finally`.
   - **CPU pinning**: `taskset -c 2-7` (leaves core `0` untouched for `AutoevolveAI`).
   - **Path firewall (`R-82`)**: refuses any output, cache, or lock touching `/opt/hivemind/t4`, `.claude/settings.json`, `agora-wiki/raw`, or `corpus/manifest.json`.
   - **Target repository immutability**: captures pre-run and post-run SHA-256 fingerprints of target files; fails closed (`EGM_TARGET_REPO_MUTATED`) if any file in the audited repo changed during verification.
   - **Optional ephemeral Spot VM auto-stop**: `--autostop-vm` wraps execution with `vm_autostop_guard.sh` on `EXIT/INT/TERM` (disabled by default on shared always-on hosts).

---

## 3. Five-Stage Goldfish Protocol & EGM Drift Report

1. **Stage 1 (`stage1_zoom_out_architecture`)**: Boundary, scope, protected-path firewall (`R-82`), and repository structure audit.
2. **Stage 2 (`stage2_comprehension_check`)**: Parses `prereg/*.json`, confirms explicit hypotheses, negative controls, stop criteria, and literature citations; fails on ambiguous or empty specs.
3. **Stage 3 (`stage3_antagonistic_critique`)**:
   - Static Elenchus/GWAYA gate on target Python/Lean/Rust files (`sorry`, `admit`, `todo!`, `pass` stubs, secret leaks, forbidden epistemic wording).
   - Independent deterministic oracle replay (`CUDA_VISIBLE_DEVICES=""`) inside the target repository (e.g., `lint_forbidden_wording.py`, `repro_ab_claims.py`, `sorry_grep.py`, `statement_lock.py`, `pytest tests/unit/ tests/integration/`) plus independent mathematical spot-checks (exact E8 zero-multiplier LUT residual bound + exact binomial repetition-code tail).
   - Live T4 Goldfish open-weight LLM adversarial critique (when `--mode t4-gpu` is active and GPU admission passes), sending isolated cold prompts with `keep_alive=0` to a distinct model family (e.g., `qwen2.5-coder:7b` / `gemma2:9b` / `qwen2.5-coder:1.5b`).
4. **Stage 4 (`stage4_second_zoom_out`)**: Epistemic hygiene cross-check — verifies zero unauthorized tier promotions, negative controls executed, and forbidden vocabulary absent.
5. **Stage 5 (`stage5_readiness_go_nogo`)**: Strict Go/No-Go synthesis aggregating all 5 cold passes + drift report + target-repo immutability proof.
6. **Phase 3 (`run_egm_drift_report`)**: Compares checked-in `prereg/*.json` targets & archived `verification/*.sha256` sidecars against live files and replayed metrics, emitting `YYYY-MM-DD_EGM_DRIFT_REPORT.md` + `EGM_GOLDFISH_VERIFICATION_REPORT.md` + `egm_goldfish_verifier_receipt.json` + `.sha256`.

---

## 4. Usage on GCP Tesla T4 VM (after `H-GCP` Approval)

### Local / CI Zero-GPU Dry-Run (CPU only)

```bash
CUDA_VISIBLE_DEVICES="" python3 scripts/run_egm_goldfish_t4_verifier.py \
  --allow-cpu-dry-run \
  --target-repo ../SocrateAI-Scientific-QuantumComputing \
  --producer-model gemini-2.5-pro \
  --verifier-model qwen2.5-coder:7b \
  --prereg prereg/QC-W25-CODE-AUDIT-COVERAGE95.json \
  --work-dir /tmp/agora_egm_dryrun
```

### Live Shared GCP Tesla T4 VM (Wait-Until-Free Wrapper)

```bash
bash scripts/run_egm_goldfish_t4_when_free.sh \
  --target-repo /mnt/disks/disk-socrateai-local-1/SocrateAI-Scientific-QuantumComputing \
  --producer-model gemini-2.5-pro \
  --verifier-model qwen2.5-coder:7b \
  --prereg prereg/QC-W25-CODE-AUDIT-COVERAGE95.json \
  --min-free-mib 7800 \
  --consecutive-free 2
```

### Unified `agora-ctl` CLI

```bash
agora-ctl egm-verify \
  --allow-cpu-dry-run \
  --target-repo ../SocrateAI-Scientific-QuantumComputing \
  --producer-model gemini-2.5-pro \
  --verifier-model qwen2.5-coder:7b
```

---

## 5. Kill Criteria & Non-Goals

- **Kill criterion**: If a planted defect (context contamination, producer==verifier family collision, SHA-256 sidecar mismatch, forbidden wording, or busy T4 `< 4,300 MiB` free VRAM) is NOT rejected with a non-zero exit code, halt and reject the PR.
- **Non-goals**: Never executes automatic code repairs, never writes into the audited target repository, never promotes tiers, and never starts a GCP VM autonomously.
