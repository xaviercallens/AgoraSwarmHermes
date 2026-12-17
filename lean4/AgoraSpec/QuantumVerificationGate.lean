/-
  AgoraSpec.QuantumVerificationGate — Formal Specification of the Quantum Artifact &
  Benchmark Elenchus Admission Gate (Rule E5 + Mann-Whitney U Length-Confounding Guard),
  Noise-Aware Transpiler Folding Gate (Boson-4 Z^{2k} -> I Obstruction),
  1D Biased-Cat Bit-Flip Saturation Monotonicity & 2D Code Threshold Obstruction,
  Dual-Scale Minimax Regime Dominance, Certified Ball/Interval Branch Pruning,
  Producer != Verifier + Human-Gate Quantum Swarm Sovereignty, and Lesson I4 SFT Hygiene.
  Zero `sorry`, zero custom axioms, 100% constructive core Lean 4.
-/

namespace AgoraSpec.QuantumVerificationGate

-- ============================================================================
-- 1. Quantum Artifact & Benchmark Elenchus Admission Gate
-- ============================================================================

/-- Exact natural-number absolute difference `|a - b|` without integer sign drift. -/
def absDiffNat (a b : Nat) : Nat :=
  if a ≥ b then a - b else b - a

/-- Complete audit record for a quantum verification artifact and benchmark evaluation. -/
structure QuantumAuditState where
  leanZeroSorry : Bool
  standardAxiomsOnly : Bool
  oraclePassed : Bool
  negControlRejected : Bool
  nPos : Nat
  nNeg : Nat
  twiceMannWhitneyU : Nat      -- 2 * U in [0, 2 * nPos * nNeg] for code-length score
  maxLengthBiasScaled : Nat    -- maximum allowed |2 * U - nPos * nNeg|
  deriving Repr, DecidableEq

/-- Fail-closed Elenchus admission gate for quantum artifacts and benchmark suites.
    Requires 0 sorry, standard axioms only, passing domain oracle, rejected negative control,
    Rule E5 non-empty benchmark classes (`nPos > 0 ∧ nNeg > 0`), and bounded code-length bias. -/
def acceptQuantumArtifact (s : QuantumAuditState) : Bool :=
  s.leanZeroSorry &&
  s.standardAxiomsOnly &&
  s.oraclePassed &&
  s.negControlRejected &&
  decide (s.nPos > 0 ∧ s.nNeg > 0) &&
  decide (absDiffNat s.twiceMannWhitneyU (s.nPos * s.nNeg) ≤ s.maxLengthBiasScaled)

/-- Theorem 6.1: Accepting a quantum artifact implies full Lean, oracle, negative-control, and E5 non-empty hygiene. -/
theorem quantum_gate_accepts_implies_full_hygiene (s : QuantumAuditState)
    (h : acceptQuantumArtifact s = true) :
    s.leanZeroSorry = true ∧
    s.standardAxiomsOnly = true ∧
    s.oraclePassed = true ∧
    s.negControlRejected = true ∧
    s.nPos > 0 ∧
    s.nNeg > 0 := by
  unfold acceptQuantumArtifact at h
  simp only [Bool.and_eq_true, decide_eq_true_eq] at h
  exact ⟨h.1.1.1.1.1, h.1.1.1.1.2, h.1.1.1.2, h.1.1.2, h.1.2.1, h.1.2.2⟩

/-- Theorem 6.2 (Rule E5): Any benchmark with zero positive or zero negative tasks is unconditionally rejected. -/
theorem quantum_gate_e5_rejects_empty_benchmark (s : QuantumAuditState)
    (hEmpty : s.nPos = 0 ∨ s.nNeg = 0) :
    acceptQuantumArtifact s = false := by
  unfold acceptQuantumArtifact
  have hNot : ¬ (s.nPos > 0 ∧ s.nNeg > 0) := by
    intro hBoth
    cases hEmpty with
    | inl hPos =>
      have h0 : (0 : Nat) > 0 := hPos ▸ hBoth.1
      exact Nat.lt_irrefl 0 h0
    | inr hNeg =>
      have h0 : (0 : Nat) > 0 := hNeg ▸ hBoth.2
      exact Nat.lt_irrefl 0 h0
  have hDec : decide (s.nPos > 0 ∧ s.nNeg > 0) = false := decide_eq_false hNot
  simp [hDec]

/-- Theorem 6.3 (Negative Control): Length-confounded benchmark splits exceeding `maxLengthBiasScaled` are rejected. -/
theorem quantum_gate_rejects_length_confounded (s : QuantumAuditState)
    (hBias : absDiffNat s.twiceMannWhitneyU (s.nPos * s.nNeg) > s.maxLengthBiasScaled) :
    acceptQuantumArtifact s = false := by
  unfold acceptQuantumArtifact
  have hNot : ¬ (absDiffNat s.twiceMannWhitneyU (s.nPos * s.nNeg) ≤ s.maxLengthBiasScaled) :=
    Nat.not_le_of_gt hBias
  have hDec : decide (absDiffNat s.twiceMannWhitneyU (s.nPos * s.nNeg) ≤ s.maxLengthBiasScaled) = false :=
    decide_eq_false hNot
  simp [hDec]

/-- Theorem 6.4 (Negative Control): An escaped negative control (`negControlRejected = false`) forces rejection. -/
theorem quantum_gate_rejects_escaped_negative_control (s : QuantumAuditState)
    (hEscaped : s.negControlRejected = false) :
    acceptQuantumArtifact s = false := by
  unfold acceptQuantumArtifact
  simp [hEscaped]

-- ============================================================================
-- 2. Noise-Aware Transpiler Gate & Biased-Cat 1D Saturation Obstruction
-- ============================================================================

/-- Noise-aware transpiler optimization gate: characterization circuits strictly require `optLevel == 0`
    so algebraic folding (e.g. Boson-4 `Z^{2k} -> I` at `optLevel = 2`) cannot erase physical noise channels. -/
def admissibleTranspilerOpt (isNoiseCharacterization : Bool) (optLevel : Nat) : Bool :=
  if isNoiseCharacterization then optLevel == 0 else decide (optLevel ≤ 3)

/-- Theorem 6.5: Any nonzero transpiler optimization level (`optLevel >= 1`, including `optLevel = 2`)
    is blocked on noise-characterization benchmarks. -/
theorem transpiler_folding_gate_blocks_opt2_on_noise_bench (optLevel : Nat)
    (hOpt : optLevel ≥ 1) :
    admissibleTranspilerOpt true optLevel = false := by
  unfold admissibleTranspilerOpt
  have hNe : optLevel ≠ 0 := by
    intro hZero
    rw [hZero] at hOpt
    exact absurd hOpt (by decide)
  simp [beq_false_of_ne hNe]

/-- Scaled logical bit-flip floor `d * (d - 1) * p_sat` of a 1D repetition cat code of distance `d`
    once physical bit-flip error saturates at floor `pSatScaled` (cosmic-ray / non-exponential regime). -/
def rep1dBitFlipFloor (d pSatScaled : Nat) : Nat :=
  d * (d - 1) * pSatScaled

/-- Theorem 6.6: Under physical bit-flip saturation, the 1D repetition-cat logical error floor grows
    monotonically with code distance `d` (preventing 1D distance scaling from suppressing saturated bit-flips). -/
theorem cat_1d_saturation_monotone_in_distance (d1 d2 pSat : Nat)
    (hLe : d1 ≤ d2) :
    rep1dBitFlipFloor d1 pSat ≤ rep1dBitFlipFloor d2 pSat := by
  unfold rep1dBitFlipFloor
  have hSub : d1 - 1 ≤ d2 - 1 := Nat.sub_le_sub_right hLe 1
  have hPair : d1 * (d1 - 1) ≤ d2 * (d2 - 1) := Nat.mul_le_mul hLe hSub
  exact Nat.mul_le_mul hPair (Nat.le_refl pSat)

/-- Predicate detecting when the 1D repetition-cat saturated bit-flip floor breaches the per-gate logical
    error budget, forcing migration to a 2D / LDPC-cat code with `d_X >= 3`. -/
def requiresHigherDimCode (d pSatScaled gateBudgetScaled : Nat) : Bool :=
  decide (rep1dBitFlipFloor d pSatScaled > gateBudgetScaled)

/-- Theorem 6.7: On `secp256k1` scaled units (`10^11`: `gateBudgetScaled = 97084`), saturation at
    `pSatScaled = 200` (`2e-9`) with `d = 23` breaches the 1D budget (`101200 > 97084`), whereas
    `pSatScaled = 10` (`1e-10`) with `d = 19` stays within budget (`3420 <= 97084`). -/
theorem cat_1d_saturation_obstruction_forces_2d_code :
    requiresHigherDimCode 23 200 97084 = true ∧
    requiresHigherDimCode 19 10 97084 = false := by
  decide

-- ============================================================================
-- 3. Dual-Scale Minimax Dominance, Certified Quantum Pruning & Swarm Sovereignty
-- ============================================================================

/-- Worst-case overhead across nominal Regime 1 and saturated Regime 2. -/
def dualRegimeWorstCost (c1 c2 : Nat) : Nat :=
  Nat.max c1 c2

/-- Dual-Scale Minimax selector picking the architecture with smaller worst-case cost across both regimes. -/
def selectDualScaleMinimax (a1 a2 b1 b2 : Nat) : Nat × Nat :=
  if dualRegimeWorstCost a1 a2 ≤ dualRegimeWorstCost b1 b2 then (a1, a2) else (b1, b2)

/-- Single-regime greedy selector optimizing Regime 1 (`a1 <= b1`) while ignoring Regime 2 saturation. -/
def selectSingleRegimeGreedy (a1 a2 b1 b2 : Nat) : Nat × Nat :=
  if a1 ≤ b1 then (a1, a2) else (b1, b2)

/-- Theorem 6.8: Selecting the Dual-Scale Minimax architecture achieves worst-case cost `<=` the
    single-regime greedy choice for all `(a1, a2)`, `(b1, b2)`, with strict `<` (`8 < 100`) on the
    concrete `secp256k1` percentage-scaled witness `(8, 8)` vs `(4, 100)`. -/
theorem dual_scale_minimax_dominates_single_regime (a1 a2 b1 b2 : Nat) :
    dualRegimeWorstCost (selectDualScaleMinimax a1 a2 b1 b2).1 (selectDualScaleMinimax a1 a2 b1 b2).2 ≤
      dualRegimeWorstCost (selectSingleRegimeGreedy a1 a2 b1 b2).1 (selectSingleRegimeGreedy a1 a2 b1 b2).2 ∧
    dualRegimeWorstCost (selectDualScaleMinimax 8 8 4 100).1 (selectDualScaleMinimax 8 8 4 100).2 <
      dualRegimeWorstCost (selectSingleRegimeGreedy 8 8 4 100).1 (selectSingleRegimeGreedy 8 8 4 100).2 := by
  refine ⟨?_, by decide⟩
  unfold selectDualScaleMinimax selectSingleRegimeGreedy
  by_cases hMin : dualRegimeWorstCost a1 a2 ≤ dualRegimeWorstCost b1 b2
  · by_cases hGreedy : a1 ≤ b1
    · simp [hMin, hGreedy]
    · simp [hMin, hGreedy]
  · have hGt : dualRegimeWorstCost b1 b2 ≤ dualRegimeWorstCost a1 a2 :=
      Nat.le_of_lt (Nat.gt_of_not_le hMin)
    by_cases hGreedy : a1 ≤ b1
    · simp [hMin, hGreedy, hGt]
    · simp [hMin, hGreedy]

/-- Ball/interval-certified branch pruning rule: prune candidate target `eTarget` only when its distance
    from certified estimate `eHat` strictly exceeds certified error radius `eps` (`eps >= 0`). -/
def pruneQuantumBranch (eHat eTarget eps : Int) : Bool :=
  decide (Int.natAbs (eHat - eTarget) > Int.natAbs eps)

/-- Theorem 6.9: Whenever `|eHat - eTrue| <= eps` (`eps >= 0`), a branch matching the true value
    (`eTrue = eTarget`) is NEVER falsely pruned (`pruneQuantumBranch eHat eTarget eps = false`). -/
theorem certified_quantum_pruning_zero_false_rejection (eHat eTrue eTarget eps : Int)
    (_hEps : eps ≥ 0)
    (hCert : Int.natAbs (eHat - eTrue) ≤ Int.natAbs eps)
    (hMatch : eTrue = eTarget) :
    pruneQuantumBranch eHat eTarget eps = false := by
  unfold pruneQuantumBranch
  subst hMatch
  have hNot : ¬ (Int.natAbs (eHat - eTrue) > Int.natAbs eps) := Nat.not_lt_of_ge hCert
  exact decide_eq_false hNot

/-- Theorem 6.10 (Negative Control): An uncertified / underestimated error bar (`epsClaimed = 5` when
    `eHat = 10`, `eTrue = 0`, `eTarget = 0`) falsely rejects the true target branch. -/
theorem underestimated_eps_permits_false_rejection :
    let eHat : Int := 10
    let eTrue : Int := 0
    let eTarget : Int := 0
    let epsClaimed : Int := 5
    eTrue = eTarget ∧
    Int.natAbs (eHat - eTrue) > Int.natAbs epsClaimed ∧
    pruneQuantumBranch eHat eTarget epsClaimed = true := by
  decide

/-- Governance metadata for a multi-agent quantum research wave. -/
structure QuantumSwarmWave where
  producerModel : String
  verifierModel : String
  preregSealedBeforeCode : Bool
  crossesHumanGate : Bool
  humanApproved : Bool
  deriving Repr, DecidableEq

/-- Swarm wave admission guard enforcing `Producer != Verifier`, pre-registration before code,
    and human approval on any human-gated boundary (`H-TIER`, `H-GO-3`, `H-GCP`, `H-EXT`, `H-PUB`). -/
def admissibleQuantumSwarmWave (w : QuantumSwarmWave) : Bool :=
  decide (w.producerModel ≠ w.verifierModel) &&
  w.preregSealedBeforeCode &&
  !(w.crossesHumanGate && !w.humanApproved)

private theorem quantum_swarm_blocks_unapproved_human_gate (w : QuantumSwarmWave)
    (hCross : w.crossesHumanGate = true)
    (hUnapproved : w.humanApproved = false) :
    admissibleQuantumSwarmWave w = false := by
  unfold admissibleQuantumSwarmWave
  simp [hCross, hUnapproved]

/-- Theorem 6.11: Admissible quantum swarm waves enforce strict `producerModel != verifierModel`,
    pre-registered protocols before code, and block every unapproved human-gate crossing. -/
theorem quantum_swarm_wave_soundness (w : QuantumSwarmWave) :
    (admissibleQuantumSwarmWave w = true →
      w.producerModel ≠ w.verifierModel ∧
      w.preregSealedBeforeCode = true) ∧
    (w.crossesHumanGate = true → w.humanApproved = false →
      admissibleQuantumSwarmWave w = false) := by
  refine ⟨?_, quantum_swarm_blocks_unapproved_human_gate w⟩
  intro hAdm
  unfold admissibleQuantumSwarmWave at hAdm
  simp only [Bool.and_eq_true, decide_eq_true_eq] at hAdm
  exact ⟨hAdm.1.1, hAdm.1.2⟩

/-- Lesson I4 SFT corpus hygiene gate for `JEPA-QuantumLM`: positive SFT admits ONLY oracle-verified
    rollouts and strictly excludes Turn-1 failure traces (which belong exclusively to DPO negatives / Turn-2 repair). -/
def admitQuantumSftRecord (oraclePassed isTurn1Failure : Bool) : Bool :=
  oraclePassed && !isTurn1Failure

/-- Theorem 6.12 (Lesson I4): A quantum rollout enters the SFT positive shard iff its oracle check passed
    and it is not a Turn-1 failure trace. -/
theorem lesson_i4_quantum_sft_excludes_turn1_failures (ok fail : Bool) :
    admitQuantumSftRecord ok fail = true ↔ (ok = true ∧ fail = false) := by
  constructor
  · intro h
    cases ok <;> cases fail <;> simp [admitQuantumSftRecord] at h ⊢
  · intro ⟨hOk, hFail⟩
    subst hOk
    subst hFail
    rfl

end AgoraSpec.QuantumVerificationGate
