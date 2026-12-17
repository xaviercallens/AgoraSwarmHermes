# Independent `T1-Verifier` Audit Report — `AgoraSpec.QuantumVerificationGate` (Lean 4 Module 6, 56 Total Theorems)

- **Audit Role:** Independent `T1-Verifier` (`AGENTS.md` Rule 2: `Producteur ≠ Vérificateur`; `GEMINI.md` default verifier role)
- **Repository & Branch:** `AgoraSwarmHermes` (`feat/lean4-quantum-verification-spec-56thms`)
- **Audit Timestamp (UTC):** `2026-12-17T07:00:00Z`
- **Lean Toolchain:** `leanprover/lean4:v4.34.0-rc2` (`commit 6a10ac8c22beadecabdbb0919c2b50214762f91d`, Release)
- **Verdict:** **`PASS (proposed tier A — awaiting H-TIER)`**

---

## 1. Scope & Read-Only Integrity Check

The following 5 submitted artifacts were audited in strict read-only mode (only `lean4/AGORA_SPEC_CERTIFICATE.json` was re-sealed via `agora_control.cli lean-certify` and verified via `lean-cert-verify` after running the live `pytest` suite):

| Artifact | SHA-256 Digest | Role |
|---|---|---|
| `lean4/AgoraSpec/QuantumVerificationGate.lean` | `2fad17a1e9dce38aa47a3226a01f2018aa30cdcc07c2dcd573f54e3b12124de5` | Module 6: 12 constructive Lean 4 theorems (+ 1 private helper theorem) |
| `lean4/AgoraSpec.lean` | `aec14c46204df18c6b6af8231b5e4595a27062332a9b074023daf071614dcfeb` | Umbrella specification importing all 6 modules and running `#print axioms` across all 56 public theorems |
| `.lake/build/lib/lean/AgoraSpec/QuantumVerificationGate.olean` | `d35f0ab439b1ffb023dff20aa1aba54c5146371868e203164164c5229d8b9e2a` | Compiled Lean 4 binary artifact (bit-for-bit deterministic on replay) |
| `lean4/AGORA_SPEC_CERTIFICATE.json` | `029314aec674d5d38f39f3832af3f9fc1b6bb511bce1a593d52f9a4436db1e0a` *(canonical body digest)* | Cryptographic specification certificate (`56` theorems, `10` sources, `7` `.olean` files) |
| `tests/test_quantum_verification_gate_lean.py` & `tests/test_lean4_certificate.py` | Verified via `agora_control.cli gate` & `pytest` | Positive + negative-control + tamper-detection test suites |

---

## 2. Kernel Replay & Second-Path `CoreM` `Environment` Axiom Audit

1. **CLI Kernel Replay (`lake build` + `lake env lean AgoraSpec.lean`):**
   - `lake build` succeeded cleanly (`9 jobs`, exit code `0`).
   - `lake env lean AgoraSpec.lean` elaborated all 6 modules (`11 + 13 + 5 + 8 + 7 + 12 = 56` public theorems) with `0` `sorry`, `0` `admit`, `0` `sorryAx`, `0` `native_decide` (`Lean.ofReduceBool`), `0` `Lean.trustCompiler`, and `0` custom `axiom` declarations.
2. **Independent Second-Path Kernel `Environment` Inspection (`import Lean` + `Lean.collectAxioms`):**
   - Rather than relying solely on text parsing of `#print axioms`, an ephemeral `CoreM` metaprogram imported `AgoraSpec` directly into Lean's `Environment` and traversed all `264` theorem/sub-lemma `ConstantInfo.thmInfo` entries under `AgoraSpec.*` (`34` under `AgoraSpec.QuantumVerificationGate.*`) and all `ConstantInfo.axiomInfo` entries:
     - `customAxioms = 0`
     - `forbiddenAxiomUses = 0` (`0` `sorryAx`, `0` `Lean.ofReduceBool`, `0` `Lean.trustCompiler`)
     - `qvgClassicalUses = 0` (**all 12 public theorems in `AgoraSpec.QuantumVerificationGate` are purely constructive**, depending exclusively on subsets of `{propext, Quot.sound}` without `Classical.choice`).

### Exact Axiom Footprint of All 12 `AgoraSpec.QuantumVerificationGate` Theorems

| # | Theorem | Exact Kernel Axiom Footprint | Constructive (`0 Classical.choice`) |
|---|---|---|---|
| 6.1 | `quantum_gate_accepts_implies_full_hygiene` | `[propext]` | Yes |
| 6.2 | `quantum_gate_e5_rejects_empty_benchmark` | `[propext]` | Yes |
| 6.3 | `quantum_gate_rejects_length_confounded` | `[propext]` | Yes |
| 6.4 | `quantum_gate_rejects_escaped_negative_control` | `[propext]` | Yes |
| 6.5 | `transpiler_folding_gate_blocks_opt2_on_noise_bench` | `[propext, Quot.sound]` | Yes |
| 6.6 | `cat_1d_saturation_monotone_in_distance` | `[]` *(depends on no axioms)* | Yes |
| 6.7 | `cat_1d_saturation_obstruction_forces_2d_code` | `[]` *(depends on no axioms)* | Yes |
| 6.8 | `dual_scale_minimax_dominates_single_regime` | `[propext, Quot.sound]` | Yes |
| 6.9 | `certified_quantum_pruning_zero_false_rejection` | `[]` *(depends on no axioms)* | Yes |
| 6.10 | `underestimated_eps_permits_false_rejection` | `[]` *(depends on no axioms)* | Yes |
| 6.11 | `quantum_swarm_wave_soundness` | `[propext]` | Yes |
| 6.12 | `lesson_i4_quantum_sft_excludes_turn1_failures` | `[propext]` | Yes |

---

## 3. Line-by-Line Statement Fidelity, Domain Grounding & Counterfactual Mutation Audit

### 3.1 Mathematical & Physical Statement Fidelity

- **Zero Wind-Eggs / Vacuity Check:** Verified line by line (`1..261`). `0` occurrences of `Prop := True`, `: True :=`, tautological conclusions, or contradictory hypotheses. Positive witness `cleanState` evaluates `acceptQuantumArtifact cleanState == true` inside the kernel.
- **Exact Mann–Whitney $U$ Length-Deconfounding Guard (`absDiffNat`, Theorems 6.1–6.4):**
  - Because tie weights in Mann–Whitney $U$ contribute $\frac{1}{2}$, $2U = \sum_{i,j} (2\,\mathbf{1}[L_i^+ > L_j^-] + \mathbf{1}[L_i^+ = L_j^-]) \in [0, 2 N_+ N_-]$ is always an exact non-negative integer (`Nat`).
  - `absDiffNat a b` (`if a ≥ b then a - b else b - a`) avoids Lean `Nat` truncated-subtraction underflow in both directions ($2U > N_+ N_-$ and $2U < N_+ N_-$) and satisfies the exact identity $|2U - N_+ N_-| = 2 N_+ N_- |\mathrm{AUROC}_{\mathrm{len}} - \frac{1}{2}|$ (independently cross-checked across 16 tied and non-tied synthetic length distributions in Python).
  - Enforcing `nPos > 0 ∧ nNeg > 0` (Theorem 6.2, Rule E5) blocks the degenerate $0/0$ empty-benchmark case where `absDiffNat 0 0 = 0 ≤ 0` would otherwise pass vacuously.
- **Boson-4 Noise-Aware Transpiler Folding Guard (`admissibleTranspilerOpt`, Theorem 6.5):**
  - Faithfully models the empirical `NC-AB-TUT-07` finding (`T9`, `2 - Boson 4 tutorial.ipynb`): Qiskit `optimization_level = 2` algebraically folds $Z^{2k} \to I$ and $R_Z(2\pi m) \to I$, collapsing simulated phase/rotation error channels; requiring `optLevel == 0` whenever `isNoiseCharacterization = true` blocks every `optLevel ≥ 1`.
- **1D Repetition-Cat Bit-Flip Saturation Cliff (`rep1dBitFlipFloor`, `requiresHigherDimCode`, Theorems 6.6–6.7):**
  - `rep1dBitFlipFloor d pSatScaled = d * (d - 1) * pSatScaled` matches the repetition-cat saturation floor `d * (d - 1) * p_x_sat` in `run_hackathon_devoxx_anb_examples.py` (line 490), proved monotonically non-decreasing in $d$ (`d1 ≤ d2`).
  - At `d = 23, pSatScaled = 200`, `23 * 22 * 200 = 101200 > 97084` (`true`), whereas at `d = 19, pSatScaled = 10`, `19 * 18 * 10 = 3420 ≤ 97084` (`false`).
- **Dual-Scale Minimax Dominance (`selectDualScaleMinimax`, Theorem 6.8):**
  - Universally dominates `selectSingleRegimeGreedy` in worst-case cost `Nat.max c1 c2` for all `(a1, a2), (b1, b2) ∈ Nat²`, and achieves strict inequality (`8 < 100`) on the `secp256k1` percentage-scaled witness `(8, 8)` vs `(4, 100)` (`7.80%` Dual-Scale worst-case error vs `100%` degraded-regime failure in `out_hackathon_devoxx_anb_examples.json` lines 884–890).
- **Certified Ball/Interval Branch Pruning (`pruneQuantumBranch`, Theorems 6.9–6.10):**
  - Under `eps ≥ 0`, `Int.natAbs (eHat - eTrue) ≤ Int.natAbs eps`, and `eTrue = eTarget`, `pruneQuantumBranch eHat eTarget eps = false` holds over arbitrary-precision `Int` (zero overflow, zero false rejection), paired with the explicit negative-control witness (`eHat = 10, eTrue = 0, eTarget = 0, epsClaimed = 5`) where an underestimated radius falsely prunes the true branch.
- **Swarm Governance & Lesson I4 SFT Hygiene (`admissibleQuantumSwarmWave`, `admitQuantumSftRecord`, Theorems 6.11–6.12):**
  - Enforces `producerModel ≠ verifierModel`, `preregSealedBeforeCode = true`, fail-closed human-gate blocking (`crossesHumanGate = true ∧ humanApproved = false → false`), and biconditional exclusion of Turn-1 failure traces from positive generative SFT shards (`ok = true ∧ fail = false`).

### 3.2 Non-Blocking Documentation Notes (Logged for Transparency)

1. **Docstring unit-exponent typo above Theorem 6.7 (lines 133–135, comment-only):** The formal statement `requiresHigherDimCode 23 200 97084 = true ∧ requiresHigherDimCode 19 10 97084 = false` is exact and invariant under positive homogeneous rescaling. Against the `secp256k1` per-operation budget `target_per_op_error_budget = 9.70843044e-11` (`out_hackathon_devoxx_anb_examples.json` line 879), the integer `gateBudgetScaled = 97084` corresponds to scaling by **`10^15`** (`10` $\leftrightarrow 10^{-14}$ as in `p_x_sat = 1.0e-14`, and `200` $\leftrightarrow 2 \times 10^{-13}$), whereas the prose doc-comment writes `10^11` (`2e-9` / `1e-10`). This affects prose commentary only and does not alter any definition, theorem statement, or proof.
2. **Precondition `_hEps : eps ≥ 0` in Theorem 6.9:** `pruneQuantumBranch` evaluates `Int.natAbs eps`; the theorem signature explicitly includes `_hEps : eps ≥ 0` so the contract applies strictly to valid non-negative ball radii.

### 3.3 Counterfactual Mutation Suite (6/6 Rejected by Lean 4 Kernel)

Six independent counterfactual mutations were executed in an isolated auto-cleaned `/tmp` directory via `lake env lean`:

| Mutation ID | Mutated Target in Ephemeral Copy | Kernel Exit Code | Kernel Rejection Reason |
|---|---|---|---|
| **M1** | `requiresHigherDimCode 23 200 97084 = true` $\to$ `22` (`22*21*200 = 92400 ≤ 97084`) | `rc = 1` | `Tactic decide proved that the proposition ... is false` |
| **M2** | `pruneQuantumBranch eHat eTarget eps = false` $\to$ `= true` in Theorem 6.9 | `rc = 1` | `Type mismatch` |
| **M3** | `(hOpt : optLevel ≥ 1)` $\to$ `(hOpt : optLevel ≥ 0)` in Theorem 6.5 | `rc = 1` | `Tactic decide proved that the proposition ... is false` |
| **M4** | Removed Mann–Whitney `absDiffNat` clause from `acceptQuantumArtifact` | `rc = 1` | Projection / proof failure in `quantum_gate_accepts_implies_full_hygiene` & `6.3` |
| **M5** | `oraclePassed && !isTurn1Failure` $\to$ `oraclePassed && isTurn1Failure` | `rc = 1` | `unsolved goals` in Theorem 6.12 |
| **M6** | Weakened `w.producerModel ≠ w.verifierModel` to tautology in `admissibleQuantumSwarmWave` | `rc = 1` | `Application type mismatch` in Theorem 6.11 |

---

## 4. Mandatory `AgoraSwarmHermes` 4-Gate Verification (`AGENTS.md` Rule 6)

All 4 gates were executed on CPU (`CUDA_VISIBLE_DEVICES=""`):

1. **Gate 1 — Defect Ratchet (`agora_control.cli ratchet --all`):**
   - `all_passed: true`, `entries_checked: 8` (`8/8`), `e5_absence_verified: true`, `self_test_passed: true`.
2. **Gate 2 — Fail-Closed Static Elenchus/GWAYA Gate (`agora_control.cli gate` on the 4 Lean/Python files):**
   - `status: "pass"`, `exit_code: 0`, `subjects_scanned: 4`, `penalty_energy: 0.0`, `findings: []` (`0` findings).
3. **Gate 3 — Full Pytest Suite & Coverage (`pytest --cov=agora_control --cov-fail-under=95 -q`):**
   - `51 passed, 3 skipped`, `0` failures, total coverage **`96.54%`** (`>= 95.00%` threshold).
4. **Gate 4 — Cryptographic Certificate Re-Seal & Independent Verification (`lean-certify` & `lean-cert-verify`):**
   - `valid: true`, `errors: []`, `theorems_verified: 56`, `source_files_verified: 10`, `olean_files_verified: 7`, `certificate_sha256: "029314aec674d5d38f39f3832af3f9fc1b6bb511bce1a593d52f9a4436db1e0a"`.

---

## 5. Branch Disjointness & Lexical Hygiene

- **Disjointness vs Open PRs #7 and #8:**
  - PR #7 (`feat/quantum-roadmap-2h-swarm-orchestrator`, 4 files) and PR #8 (`feat/quantum-examples-corpus-and-15pair-auroc`, 4 files) share **`0` overlapping files** with `git status --short` on `feat/lean4-quantum-verification-spec-56thms`.
- **Lexical Hygiene:**
  - Scanned all submitted files for the `AGENTS.md` Section 2 prohibited overclaiming lexicon (French and English variants): **`0` violations** across all submitted files.

---

## 6. Independent Verifier Verdict

**`PASS (proposed tier A — awaiting H-TIER)`**

All 12 theorems in `AgoraSpec.QuantumVerificationGate` (bringing `AgoraSpec` to 56 kernel-checked theorems) compile cleanly under Lean `4.34.0-rc2` with `0` `sorry`, `0` `native_decide`, `0` custom axioms, purely constructive axiom footprints inside `{propext, Quot.sound}`, `6/6` counterfactual mutation rejections, and `4/4` passing `AgoraSwarmHermes` control gates (`96.54%` coverage). Promotion to Tier A remains gated on human statement-adequacy sign-off (`H-TIER`).
