/-
  AgoraSpec.Routing4060 — Formal Specification of the >=40% Local Open-Weight Split
  (JEPA-X, GWEN, GWAYA), Producer != Verifier Cross-Family Advisor, Lesson I4 Adapter Split,
  Bounded 3-Turn Verifier Repair Loop (HM-S36-01), and TSV-M Whitening above N=6 Specialists.
  Zero `sorry`, zero custom axioms.
-/

namespace AgoraSpec.Routing4060

/-- Exact integer check that local open-weight calls meet the >= 40% target (no float rounding drift). -/
def meetsLocal40Pct (localCalls frontierCalls : Nat) : Bool :=
  decide (localCalls + frontierCalls > 0 ∧ localCalls * 100 ≥ (localCalls + frontierCalls) * 40)

/-- Theorem 2.1: If `meetsLocal40Pct` holds, total calls > 0 and local share is >= 40%. -/
theorem local_ratio_40pct_bound (localCalls frontierCalls : Nat)
    (h : meetsLocal40Pct localCalls frontierCalls = true) :
    localCalls + frontierCalls > 0 ∧
    localCalls * 100 ≥ (localCalls + frontierCalls) * 40 := by
  unfold meetsLocal40Pct at h
  simp only [decide_eq_true_eq] at h
  exact h

/-- Theorem 2.2: Exact arithmetic threshold equivalence — 40% holds iff `3 * localCalls ≥ 2 * frontierCalls`. -/
theorem local_40pct_iff_3_to_2 (localCalls frontierCalls : Nat) :
    localCalls * 100 ≥ (localCalls + frontierCalls) * 40 ↔
    3 * localCalls ≥ 2 * frontierCalls := by
  omega

/-- Concrete verification of the 10-scenario fleet baseline (5 local / 5 frontier -> 50% >= 40%). -/
theorem ten_scenarios_baseline_meets_40pct :
    meetsLocal40Pct 5 5 = true := by
  decide

/-- Model family enumeration for Producer != Verifier separation. -/
inductive ModelFamily where
  | localOpenWeight
  | anthropicClaude
  | googleGemini
  deriving Repr, DecidableEq

/-- Independent cross-family Elenchus advisor selection. -/
def crossFamilyVerifier : ModelFamily → ModelFamily
  | .localOpenWeight => .anthropicClaude
  | .anthropicClaude => .googleGemini
  | .googleGemini => .anthropicClaude

/-- Theorem 2.3 (Producer != Verifier): No model family ever serves as its own sole Elenchus advisor. -/
theorem producer_neq_verifier_strict (p : ModelFamily) :
    crossFamilyVerifier p ≠ p := by
  cases p <;> decide

/-- Lesson I4 strict separation between concise code/proof synthesis and verbose review/DPO critique. -/
inductive TaskSubRole where
  | conciseCodeOrProof
  | verboseReviewDpo
  deriving Repr, DecidableEq

inductive SecurityAdapter where
  | seclmAsanPatcherP0
  | seclmReviewerP0
  deriving Repr, DecidableEq

def routeSecurityLessonI4 : TaskSubRole → SecurityAdapter
  | .conciseCodeOrProof => .seclmAsanPatcherP0
  | .verboseReviewDpo => .seclmReviewerP0

/-- Theorem 2.4 (Lesson I4): Patch synthesis and CVE DPO review always map to strictly disjoint adapters. -/
theorem lesson_i4_strict_adapter_disjointness :
    routeSecurityLessonI4 .conciseCodeOrProof ≠ routeSecurityLessonI4 .verboseReviewDpo := by
  decide

/-- Scaling rule E_CPU_4: uniform linear T23 averaging dilutes beyond N = 6 specialists. -/
inductive FusionStrategy where
  | singleSpecialist
  | uniformLinearT23
  | sparseTopK_TSVM
  deriving Repr, DecidableEq

def selectFusionStrategy (numSpecialists : Nat) : FusionStrategy :=
  if numSpecialists ≤ 1 then
    .singleSpecialist
  else if numSpecialists ≤ 6 then
    .uniformLinearT23
  else
    .sparseTopK_TSVM

/-- Theorem 2.5 (E_CPU_4): Whenever more than 6 specialists are active, Sparse Top-k + TSV-M is mandatory. -/
theorem tsv_m_required_above_six_specialists (n : Nat) (h : n > 6) :
    selectFusionStrategy n = .sparseTopK_TSVM := by
  unfold selectFusionStrategy
  have h1 : ¬ (n ≤ 1) := by omega
  have h6 : ¬ (n ≤ 6) := by omega
  simp [h1, h6]

/-- Bounded 2–3 turn local verifier repair loop before frontier escalation (HM-S36-01 / $ralph). -/
def totalLoopTurns (maxLocalTurns : Nat) (solvedLocally : Bool) (localTurnsUsed : Nat) : Nat :=
  if solvedLocally then localTurnsUsed else maxLocalTurns + 1

/-- Theorem 2.6: Total loop iterations are strictly bounded by `maxLocalTurns + 1`. -/
theorem repair_loop_bounded_termination (maxLocalTurns localTurnsUsed : Nat)
    (solvedLocally : Bool) (hBound : localTurnsUsed ≤ maxLocalTurns) :
    totalLoopTurns maxLocalTurns solvedLocally localTurnsUsed ≤ maxLocalTurns + 1 := by
  unfold totalLoopTurns
  cases solvedLocally
  · simp
  · simp; omega

/-- SocrateHermes Progressive Open-Weight Ramp Stages: Stage 1 (10%), Stage 2 (25%), Stage 3 (40%). -/
def meetsRampPct (pct localCalls frontierCalls : Nat) : Bool :=
  decide (localCalls + frontierCalls > 0 ∧ localCalls * 100 ≥ (localCalls + frontierCalls) * pct)

def meetsStage1_10Pct (localCalls frontierCalls : Nat) : Bool :=
  meetsRampPct 10 localCalls frontierCalls

/-- Theorem 2.7: Stage-1 SocrateHermes start rule guarantees >= 10% open-weight generation (`9 * local >= frontier`). -/
theorem stage1_10pct_start_sound (localCalls frontierCalls : Nat)
    (h : meetsStage1_10Pct localCalls frontierCalls = true) :
    localCalls + frontierCalls > 0 ∧
    localCalls * 100 ≥ (localCalls + frontierCalls) * 10 ∧
    9 * localCalls ≥ frontierCalls := by
  unfold meetsStage1_10Pct meetsRampPct at h
  simp only [decide_eq_true_eq] at h
  refine ⟨h.1, h.2, ?_⟩
  omega

/-- Theorem 2.8: Monotone ramp implication — meeting Stage 3 (40%) implies Stage 2 (25%), which implies Stage 1 (10%). -/
theorem progressive_ramp_10_25_40_monotone (localCalls frontierCalls : Nat)
    (h40 : meetsRampPct 40 localCalls frontierCalls = true) :
    meetsRampPct 25 localCalls frontierCalls = true ∧
    meetsStage1_10Pct localCalls frontierCalls = true := by
  unfold meetsStage1_10Pct meetsRampPct at *
  simp only [decide_eq_true_eq] at *
  refine ⟨⟨h40.1, ?_⟩, ⟨h40.1, ?_⟩⟩ <;> omega

/-- Theorem 2.9: Four-stage nocturnal ramp monotonicity (40% -> 30% -> 20% -> 10%). -/
theorem progressive_ramp_10_20_30_40_monotone (localCalls frontierCalls : Nat)
    (h40 : meetsRampPct 40 localCalls frontierCalls = true) :
    meetsRampPct 30 localCalls frontierCalls = true ∧
    meetsRampPct 20 localCalls frontierCalls = true ∧
    meetsRampPct 10 localCalls frontierCalls = true := by
  unfold meetsRampPct at *
  simp only [decide_eq_true_eq] at *
  refine ⟨⟨h40.1, ?_⟩, ⟨h40.1, ?_⟩, ⟨h40.1, ?_⟩⟩ <;> omega

/-- Open-weight cascade stages: JEPA-X specialist (Turn 1) -> GWAYA repair (Turn 2) -> Gwen last resort (Turn 3) -> Frontier (Turn 4). -/
inductive CascadeTier where
  | jepaX_Specialist
  | gwaya_Repair
  | gwen_OpenWeightLastResort
  | frontier_Fallback
  deriving Repr, DecidableEq

def selectCascadeWinner (jepaOk gwayaOk gwenOk : Bool) : CascadeTier :=
  if jepaOk then .jepaX_Specialist
  else if gwayaOk then .gwaya_Repair
  else if gwenOk then .gwen_OpenWeightLastResort
  else .frontier_Fallback

/-- Theorem 2.10: Gwen is invoked as open-weight winner iff both JEPA-X and GWAYA failed and Gwen passed (strict last resort before Frontier). -/
theorem gwen_strictly_last_resort_in_openweight_cascade (jepaOk gwayaOk gwenOk : Bool) :
    selectCascadeWinner jepaOk gwayaOk gwenOk = .gwen_OpenWeightLastResort ↔
    (jepaOk = false ∧ gwayaOk = false ∧ gwenOk = true) := by
  cases jepaOk <;> cases gwayaOk <;> cases gwenOk <;> decide

/-- Curriculum difficulty progression: simple -> facile -> moyen. -/
inductive CurriculumDifficulty where
  | simple
  | facile
  | moyen
  deriving Repr, DecidableEq

def difficultyRank : CurriculumDifficulty → Nat
  | .simple => 1
  | .facile => 2
  | .moyen => 3

/-- Theorem 2.11: Strict curriculum ordering `simple < facile < moyen`. -/
theorem curriculum_difficulty_order_strict :
    difficultyRank .simple < difficultyRank .facile ∧
    difficultyRank .facile < difficultyRank .moyen := by
  decide

/-- Integer-scaled (x10) Verifier-in-the-Loop RL reward: -10 (Elenchus fail), -5 (Oracle fail), +2 (Tier C), +10 (Tier A/B). -/
def verifierRewardScaled10 (elenchusOk oracleOk tierAB : Bool) : Int :=
  if !elenchusOk then -10
  else if !oracleOk then -5
  else if tierAB then 10
  else 2

/-- Theorem 2.12: Any Tier A/B verified rollout strictly dominates any unverified rollout by margin >= 15 (i.e. >= 1.5 in R) for GRPO/DPO. -/
theorem grpo_verifier_reward_strict_separation (eFail oFail : Bool)
    (hRejected : eFail = false ∨ oFail = false) :
    verifierRewardScaled10 true true true - verifierRewardScaled10 eFail oFail false ≥ 15 := by
  cases eFail <;> cases oFail <;> simp [verifierRewardScaled10] at * <;> omega

end AgoraSpec.Routing4060
