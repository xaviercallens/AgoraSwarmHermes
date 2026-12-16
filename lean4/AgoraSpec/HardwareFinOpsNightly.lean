/-
  AgoraSpec.HardwareFinOpsNightly — Formal Specification of Tesla T4 VRAM Headroom Guard,
  CellGemma/GPU Lease Mutual Exclusion, Nightly 5-Gate Monotone Distillation Ratchet,
  Reachy Mini Non-Clamping CBF Safety, and GCP <= $150/mo FinOps Budget Ceiling.
  Zero `sorry`, zero custom axioms.
-/

namespace AgoraSpec.HardwareFinOpsNightly

-- ============================================================================
-- 1. Tesla T4 VRAM Headroom Guard (>= 4,300 MiB free on 15,360 MiB)
-- ============================================================================

def t4TotalVramMiB : Nat := 15360
def t4MinFreeVramMiB : Nat := 4300

def vramAdmit (usedMiB requestedMiB : Nat) : Bool :=
  decide (usedMiB + requestedMiB + t4MinFreeVramMiB ≤ t4TotalVramMiB)

/-- Theorem 5.1: Admitted T4 GPU allocations never breach the 15,360 MiB ceiling or 4,300 MiB headroom guard. -/
theorem t4_vram_headroom_preserved (usedMiB requestedMiB : Nat)
    (hAdmit : vramAdmit usedMiB requestedMiB = true) :
    usedMiB + requestedMiB ≤ t4TotalVramMiB ∧
    t4TotalVramMiB - (usedMiB + requestedMiB) ≥ t4MinFreeVramMiB := by
  unfold vramAdmit at hAdmit
  unfold t4TotalVramMiB t4MinFreeVramMiB at hAdmit ⊢
  simp only [decide_eq_true_eq] at hAdmit
  omega

-- ============================================================================
-- 2. Nightly GPU Target Selection & CellGemma Lock Mutual Exclusion
-- ============================================================================

inductive NightlyGpuTarget where
  | rtx2070HttpsRelay
  | deferredVramGuard
  | t4SpotLocalLeased
  deriving Repr, DecidableEq

def selectNightlyGpuTarget (cellGemmaLocked : Bool) (t4FreeVramMiB : Nat) : NightlyGpuTarget :=
  if cellGemmaLocked then
    .rtx2070HttpsRelay
  else if t4FreeVramMiB < t4MinFreeVramMiB then
    .deferredVramGuard
  else
    .t4SpotLocalLeased

/-- Theorem 5.2: When the CellGemma lock is active, nightly training NEVER preempts the local T4. -/
theorem cellgemma_lock_prevents_t4_preemption (freeVram : Nat) :
    selectNightlyGpuTarget true freeVram = .rtx2070HttpsRelay := by
  rfl

/-- Theorem 5.3: Local T4 training is selected ONLY when CellGemma is unlocked AND free VRAM >= 4,300 MiB. -/
theorem t4_local_training_requires_unlock_and_headroom (locked : Bool) (freeVram : Nat)
    (h : selectNightlyGpuTarget locked freeVram = .t4SpotLocalLeased) :
    locked = false ∧ freeVram ≥ t4MinFreeVramMiB := by
  unfold selectNightlyGpuTarget at h
  cases locked
  · simp only [Bool.false_eq_true, ↓reduceIte] at h
    by_cases hlt : freeVram < t4MinFreeVramMiB
    · simp [hlt] at h
    · exact ⟨rfl, Nat.le_of_not_lt hlt⟩
  · simp at h

-- ============================================================================
-- 3. Nightly 5-Gate Monotone Distillation Ratchet (with Shuffled Control & P0)
-- ============================================================================

structure NightlyEval5Gate where
  incumbentBps : Nat         -- pass rate in basis points (0..10000)
  candidateBps : Nat
  shuffledControlBps : Nat
  minControlMarginBps : Nat  -- e.g. 800 = 8.00%
  proseDeltaScaled : Nat     -- |wiki_prose_delta| * 10^5
  maxProseDeltaScaled : Nat  -- 200 = 0.002
  p0NormScaled : Nat         -- ||B A V0^T||_F * 10^8
  maxP0Scaled : Nat          -- 1000 = 1e-5
  rankMeScaled : Nat         -- RankMe * 10
  minRankMeScaled : Nat      -- 200 = 20.0
  trapAurocBps : Nat         -- AUROC * 10000
  minTrapAurocBps : Nat      -- 8000 = 0.80
  zeroStubClean : Bool
  deriving Repr, DecidableEq

def nightlyRatchet5GatePromotes (e : NightlyEval5Gate) : Bool :=
  decide (e.incumbentBps < e.candidateBps) &&
  decide (e.shuffledControlBps + e.minControlMarginBps ≤ e.candidateBps) &&
  decide (e.proseDeltaScaled ≤ e.maxProseDeltaScaled ∧ e.p0NormScaled ≤ e.maxP0Scaled) &&
  decide (e.rankMeScaled ≥ e.minRankMeScaled ∧ e.trapAurocBps ≥ e.minTrapAurocBps) &&
  e.zeroStubClean

/-- Theorem 5.4: Promotion guarantees all 5 gates simultaneously (monotone gain, control separation, P0 orthogonality, non-collapse, zero-stub). -/
theorem nightly_ratchet_5gate_sound (e : NightlyEval5Gate)
    (h : nightlyRatchet5GatePromotes e = true) :
    e.incumbentBps < e.candidateBps ∧
    e.shuffledControlBps + e.minControlMarginBps ≤ e.candidateBps ∧
    e.proseDeltaScaled ≤ e.maxProseDeltaScaled ∧
    e.p0NormScaled ≤ e.maxP0Scaled ∧
    e.rankMeScaled ≥ e.minRankMeScaled ∧
    e.trapAurocBps ≥ e.minTrapAurocBps ∧
    e.zeroStubClean = true := by
  unfold nightlyRatchet5GatePromotes at h
  simp only [Bool.and_eq_true, decide_eq_true_eq] at h
  exact ⟨h.1.1.1.1, h.1.1.1.2, h.1.1.2.1, h.1.1.2.2, h.1.2.1, h.1.2.2, h.2⟩

-- ============================================================================
-- 4. Reachy Mini (JEPA-ReachyMini-v1) Non-Clamping CBF Kinematics Safety
-- ============================================================================

structure ReachyCommandScaled where
  absNeckYawDiffDeg : Nat    -- |head_yaw - body_yaw| in degrees (<= 65)
  legStrokeMm : Nat          -- Stewart-Gough leg stroke in mm ([36, 76])
  cbfMinMarginNonNeg : Bool  -- compute_reachy_cbf_margins(q) >= 0.0
  deriving Repr, DecidableEq

def reachyCommandAdmitted (c : ReachyCommandScaled) : Bool :=
  decide (c.absNeckYawDiffDeg ≤ 65) &&
  decide (36 ≤ c.legStrokeMm ∧ c.legStrokeMm ≤ 76) &&
  c.cbfMinMarginNonNeg

/-- Theorem 5.5: No Reachy Mini motion command is issued unless neck coupling <= 65°, leg stroke in [36, 76] mm, and CBF margin >= 0. -/
theorem reachy_cbf_non_clamping_safety (c : ReachyCommandScaled)
    (h : reachyCommandAdmitted c = true) :
    c.absNeckYawDiffDeg ≤ 65 ∧
    36 ≤ c.legStrokeMm ∧
    c.legStrokeMm ≤ 76 ∧
    c.cbfMinMarginNonNeg = true := by
  unfold reachyCommandAdmitted at h
  simp only [Bool.and_eq_true, decide_eq_true_eq] at h
  exact ⟨h.1.1, h.1.2.1, h.1.2.2, h.2⟩

-- ============================================================================
-- 5. GCP Monthly FinOps Budget Conservation (<= $150.00 USD = 15,000 cents)
-- ============================================================================

def gcpMonthlyBudgetCapCents : Nat := 15000

structure GcpMonthlyEstimateCents where
  cloudRunCents : Nat
  spotVmCents : Nat
  diskAndSnapshotCents : Nat
  ephemeralSpotTpuCents : Nat
  idleOnDemandTpuCount : Nat
  unusedStaticIpCount : Nat
  cloudRunTotalServices : Nat
  cloudRunMinZeroServices : Nat
  deriving Repr, DecidableEq

def totalMonthlyCents (est : GcpMonthlyEstimateCents) : Nat :=
  est.cloudRunCents + est.spotVmCents + est.diskAndSnapshotCents + est.ephemeralSpotTpuCents

def gcpFinOpsCompliant (est : GcpMonthlyEstimateCents) : Bool :=
  decide (totalMonthlyCents est ≤ gcpMonthlyBudgetCapCents) &&
  (est.idleOnDemandTpuCount == 0) &&
  (est.unusedStaticIpCount == 0) &&
  (est.cloudRunMinZeroServices == est.cloudRunTotalServices)

/-- Theorem 5.6: FinOps compliance guarantees budget <= $150/mo, 0 idle TPUs, 0 unused static IPs, and 100% Cloud Run scale-to-zero. -/
theorem gcp_finops_compliance_sound (est : GcpMonthlyEstimateCents)
    (h : gcpFinOpsCompliant est = true) :
    totalMonthlyCents est ≤ gcpMonthlyBudgetCapCents ∧
    est.idleOnDemandTpuCount = 0 ∧
    est.unusedStaticIpCount = 0 ∧
    est.cloudRunMinZeroServices = est.cloudRunTotalServices := by
  unfold gcpFinOpsCompliant at h
  simp only [Bool.and_eq_true, decide_eq_true_eq, beq_iff_eq] at h
  exact ⟨h.1.1.1, h.1.1.2, h.1.2, h.2⟩

/-- Concrete verification of the live audited GCP fleet (38/38 Cloud Run at min-instances=0, $118.50 <= $150.00). -/
def auditedFleetEnvelope : GcpMonthlyEstimateCents :=
  { cloudRunCents := 850
    spotVmCents := 3200
    diskAndSnapshotCents := 6800
    ephemeralSpotTpuCents := 1000
    idleOnDemandTpuCount := 0
    unusedStaticIpCount := 0
    cloudRunTotalServices := 38
    cloudRunMinZeroServices := 38 }

theorem audited_fleet_finops_verified :
    gcpFinOpsCompliant auditedFleetEnvelope = true := by
  decide

end AgoraSpec.HardwareFinOpsNightly
