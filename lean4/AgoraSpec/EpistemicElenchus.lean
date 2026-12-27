/-
  AgoraSpec.EpistemicElenchus — Formal Specification of the Elenchus Epistemic Hierarchy,
  Fail-Closed Gate, E5 Absence-Check Guard, Transitive Ledger Soundness & Constructive Mode.
  Zero `sorry`, zero custom axioms.
-/

namespace AgoraSpec.EpistemicElenchus

/-- Strict 5-level Elenchus epistemic hierarchy: X < C < L < B < A. -/
inductive EpistemicTier where
  | X  -- Exploratory (floats, sampling, LLM output — may steer, never support)
  | C  -- Conjecture (unverified proposal or reduction)
  | L  -- Literature (quoted theorem statement with hypotheses)
  | B  -- Exact arithmetic (deterministic Q/Z + negative control demonstrated to fail)
  | A  -- Kernel-verified (Lean 4, 0 sorry, clean axiom footprint, non-vacuous)
  deriving Repr, DecidableEq

def tierRank : EpistemicTier → Nat
  | .X => 0
  | .C => 1
  | .L => 2
  | .B => 3
  | .A => 4

def tierLe (t₁ t₂ : EpistemicTier) : Prop := tierRank t₁ ≤ tierRank t₂
def tierLt (t₁ t₂ : EpistemicTier) : Prop := tierRank t₁ < tierRank t₂

/-- Strict chain ordering: X < C < L < B < A. -/
theorem tier_chain_strict :
    tierLt .X .C ∧ tierLt .C .L ∧ tierLt .L .B ∧ tierLt .B .A := by
  simp [tierLt, tierRank]

/-- Transitivity of the epistemic tier order. -/
theorem tier_le_trans (a b c : EpistemicTier)
    (h1 : tierLe a b) (h2 : tierLe b c) : tierLe a c := by
  unfold tierLe at *
  omega

/-- Evidence kind caps the maximum legal tier (Elenchus §The four instruments). -/
inductive EvidenceKind where
  | llmOutput
  | conjecture
  | citation
  | exactArithmetic
  | ballArithmetic
  | lean4Kernel
  deriving Repr, DecidableEq

structure ProofGateReport where
  sorryCount : Nat
  customAxiomCount : Nat
  vacuityAuditPassed : Bool
  stubPenalty : Nat
  usesClassicalChoice : Bool
  negativeControlFailed : Bool
  deriving Repr, DecidableEq

def qualifiesTierA (r : ProofGateReport) (constructiveOnly : Bool) : Bool :=
  (r.sorryCount == 0) &&
  (r.customAxiomCount == 0) &&
  r.vacuityAuditPassed &&
  (r.stubPenalty == 0) &&
  ((!constructiveOnly) || (!r.usesClassicalChoice))

def qualifyTier (kind : EvidenceKind) (r : ProofGateReport) (constructiveOnly : Bool) : EpistemicTier :=
  match kind with
  | .llmOutput => .X
  | .conjecture => if r.stubPenalty == 0 then .C else .X
  | .citation => if r.stubPenalty == 0 then .L else .X
  | .exactArithmetic => if (r.stubPenalty == 0) && r.negativeControlFailed then .B else .X
  | .ballArithmetic => if (r.stubPenalty == 0) && r.negativeControlFailed then .B else .X
  | .lean4Kernel => if qualifiesTierA r constructiveOnly then .A else .X

/-- Theorem 1.1: Any LLM output (local or frontier) is unconditionally capped at Tier X. -/
theorem llm_output_capped_at_X (r : ProofGateReport) (c : Bool) :
    qualifyTier .llmOutput r c = .X := by
  rfl

/-- Theorem 1.2: Tier A promotion requires 0 sorry, 0 custom axioms, non-vacuity, and 0 stub penalty. -/
theorem tierA_requires_kernel_and_axioms_clean (r : ProofGateReport) (c : Bool)
    (h : qualifiesTierA r c = true) :
    r.sorryCount = 0 ∧
    r.customAxiomCount = 0 ∧
    r.vacuityAuditPassed = true ∧
    r.stubPenalty = 0 := by
  unfold qualifiesTierA at h
  simp only [Bool.and_eq_true, beq_iff_eq] at h
  exact ⟨h.1.1.1.1, h.1.1.1.2, h.1.1.2, h.1.2⟩

/-- Theorem 1.3: Constructive mode (CryptoShield) forbids Classical.choice for Tier A. -/
theorem constructive_crypto_forbids_classical_choice (r : ProofGateReport)
    (h : qualifiesTierA r true = true) :
    r.usesClassicalChoice = false := by
  unfold qualifiesTierA at h
  simp only [Bool.and_eq_true, Bool.or_eq_true, Bool.not_eq_true', beq_iff_eq] at h
  cases h2 : r.usesClassicalChoice
  · rfl
  · simp [h2] at h

/-- Theorem 1.4: Tier B exact arithmetic strictly requires a negative control demonstrated to fail. -/
theorem tierB_requires_negative_control_failure (r : ProofGateReport) (c : Bool)
    (h : qualifyTier .exactArithmetic r c = .B) :
    r.negativeControlFailed = true ∧ r.stubPenalty = 0 := by
  unfold qualifyTier at h
  cases hs : (r.stubPenalty == 0) <;> cases hn : r.negativeControlFailed <;> simp [hs, hn] at h
  exact ⟨rfl, beq_iff_eq.mp hs⟩

/-- Theorem 1.4b: validated ball arithmetic (Arb) reaches Tier B on exactly the terms of exact
arithmetic, and on no weaker ones: the negative control must still be demonstrated to fail. -/
theorem tierB_ball_requires_negative_control_failure (r : ProofGateReport) (c : Bool)
    (h : qualifyTier .ballArithmetic r c = .B) :
    r.negativeControlFailed = true ∧ r.stubPenalty = 0 := by
  unfold qualifyTier at h
  cases hs : (r.stubPenalty == 0) <;> cases hn : r.negativeControlFailed <;> simp [hs, hn] at h
  exact ⟨rfl, beq_iff_eq.mp hs⟩

/-- Non-vacuity witness for 1.4b: Tier B by ball arithmetic is actually reachable, so the theorem
above constrains a non-empty set of reports rather than holding vacuously. -/
example : qualifyTier .ballArithmetic
    { sorryCount := 0, customAxiomCount := 0, vacuityAuditPassed := true, stubPenalty := 0,
      usesClassicalChoice := false, negativeControlFailed := true } false = .B := by
  rfl

/-- ... and it is not reachable without the negative control, so the hypothesis does real work. -/
example : qualifyTier .ballArithmetic
    { sorryCount := 0, customAxiomCount := 0, vacuityAuditPassed := true, stubPenalty := 0,
      usesClassicalChoice := false, negativeControlFailed := false } false = .X := by
  rfl

/-- Theorem 1.4c: the two computational instruments are interchangeable for tier purposes, so no
claim can be promoted by relabelling an exact computation as a ball computation or the reverse. -/
theorem ball_and_exact_arithmetic_qualify_alike (r : ProofGateReport) (c : Bool) :
    qualifyTier .ballArithmetic r c = qualifyTier .exactArithmetic r c := by
  rfl

/-- Gate status & Elenchus Absence-Check Rule E5 (never report clean when 0 subjects scanned or tool missing). -/
inductive GateStatus where
  | pass
  | fail
  | notRun
  deriving Repr, DecidableEq

def gateExitCode : GateStatus → Nat
  | .pass => 0
  | .fail => 1
  | .notRun => 2

def evaluateGateE5 (toolAvailable : Bool) (subjectsScanned blockingFindings : Nat) : GateStatus :=
  if !toolAvailable || subjectsScanned == 0 then
    .notRun
  else if blockingFindings > 0 then
    .fail
  else
    .pass

/-- Theorem 1.5 (Rule E5): Zero scanned subjects ALWAYS yields `notRun` (exit code 2), never `pass`. -/
theorem absence_check_e5_refuses_zero_subjects (toolAvail : Bool) (findings : Nat) :
    evaluateGateE5 toolAvail 0 findings = .notRun ∧
    gateExitCode (evaluateGateE5 toolAvail 0 findings) = 2 := by
  unfold evaluateGateE5 gateExitCode
  cases toolAvail <;> simp

/-- Theorem 1.6 (Rule E5): Missing toolchain ALWAYS yields `notRun` (exit code 2), never `pass`. -/
theorem absence_check_e5_refuses_missing_tool (scanned findings : Nat) :
    evaluateGateE5 false scanned findings = .notRun ∧
    gateExitCode (evaluateGateE5 false scanned findings) = 2 := by
  unfold evaluateGateE5 gateExitCode
  simp

/-- Theorem 1.7: A passing gate guarantees tool availability, >= 1 subject scanned, and 0 blocking findings. -/
theorem gate_pass_guarantees_evidence (toolAvail : Bool) (scanned findings : Nat)
    (h : evaluateGateE5 toolAvail scanned findings = .pass) :
    toolAvail = true ∧ scanned > 0 ∧ findings = 0 := by
  unfold evaluateGateE5 at h
  cases toolAvail
  · simp at h
  · cases scanned with
    | zero => simp at h
    | succ n =>
      cases findings with
      | zero => exact ⟨rfl, Nat.succ_pos n, rfl⟩
      | succ f => simp at h

/-- Theorem 1.8: Transitive ledger soundness — a 2-hop dependency chain caps the derived claim's tier. -/
theorem ledger_transitive_tier_cap (tClaim tMid tBase : EpistemicTier)
    (h1 : tierLe tClaim tMid) (h2 : tierLe tMid tBase) :
    tierLe tClaim tBase :=
  tier_le_trans tClaim tMid tBase h1 h2

/-- Statement-Lock Guard (Leech M4 prover incident): a candidate proof is rejected if its signature digest differs from the target signature, even when `sorryCount = 0`. -/
def statementLockedQualifiesTierA (targetSigHash candidateSigHash : Nat) (r : ProofGateReport) (constructiveOnly : Bool) : Bool :=
  (targetSigHash == candidateSigHash) && qualifiesTierA r constructiveOnly

/-- Theorem 1.9 (Anti-Substitution Lock): Proving a different theorem (`candidateSigHash ≠ targetSigHash`) NEVER qualifies for Tier A, even if the substituted theorem compiles cleanly. -/
theorem statement_lock_blocks_theorem_substitution (targetSigHash candidateSigHash : Nat)
    (r : ProofGateReport) (c : Bool)
    (hSub : targetSigHash ≠ candidateSigHash) :
    statementLockedQualifiesTierA targetSigHash candidateSigHash r c = false := by
  unfold statementLockedQualifiesTierA
  have hbeq : (targetSigHash == candidateSigHash) = false := beq_false_of_ne hSub
  simp [hbeq]

end AgoraSpec.EpistemicElenchus
