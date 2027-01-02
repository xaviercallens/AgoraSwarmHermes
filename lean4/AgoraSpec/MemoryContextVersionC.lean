/-
  AgoraSpec.MemoryContextVersionC — End-to-End Formal Specification for Version C
  ("Light Sovereign Multi-Project" 4-Plane Memory, RunuX/rusty-leveldb Single-Writer Broker,
  AttentionMatter v2 Context Compression, Python/Rust/Lean 4 Multi-Resolution Code Memory,
  Cross-Agent Handoff Isolation, and IP / Scientific License (SSRL-1.0) & CLA Governance).

  Designed for both `AgoraSwarmHermes` (`AgoraSpec`) and `HiveMind` integration.
  Pure Core Lean 4, zero `sorry`, zero `admit`, zero `native_decide`, zero custom axioms.
-/

namespace AgoraSpec.MemoryContextVersionC

/- =========================================================================================
   PILLAR 1 — RUNUX + RUSTY-LEVELDB SINGLE-WRITER BROKER (FS2 LOCK, CAPABILITY, MVCC, CRC)
   ========================================================================================= -/

/-- Discrete state of the RunuX-mediated `rusty-leveldb` single-writer KV broker.
    `committedLog` stores `(seq, key, value)` newest-first (LSM-tree sequence order). -/
structure RunuxKvBrokerState where
  writerHolders : Nat
  lastNonce : Nat
  expectedSpecDigest : Nat
  committedLog : List (Nat × Nat × Nat)
  deriving Repr, DecidableEq

/-- Signed RunuX capability write frame (mirrors `AEGIS-JEPA-X` `FastMcpActuatorBroker`). -/
structure RunuxWriteFrame where
  nonce : Nat
  specDigest : Nat
  hmacValid : Bool
  crc32cValid : Bool
  seq : Nat
  key : Nat
  val : Nat
  deriving Repr, DecidableEq

/-- Capability & integrity admission predicate for the RunuX KV broker. -/
def runuxWriteAdmissible (st : RunuxKvBrokerState) (f : RunuxWriteFrame) : Bool :=
  f.hmacValid &&
  f.crc32cValid &&
  (f.specDigest == st.expectedSpecDigest) &&
  decide (f.nonce > st.lastNonce) &&
  decide (st.writerHolders ≤ 1)

/-- Operations handled sequentially by the single-writer RunuX KV broker daemon. -/
inductive BrokerOp where
  | acquireWriter
  | releaseWriter
  | submitWrite (frame : RunuxWriteFrame)
  deriving Repr, DecidableEq

/-- Single-step transition of the RunuX KV broker preserving `fs2` exclusive writer lock. -/
def stepBroker (st : RunuxKvBrokerState) (op : BrokerOp) : RunuxKvBrokerState :=
  match op with
  | .acquireWriter =>
    if st.writerHolders == 0 then { st with writerHolders := 1 } else st
  | .releaseWriter =>
    { st with writerHolders := 0 }
  | .submitWrite f =>
    if runuxWriteAdmissible st f then
      { st with
        lastNonce := f.nonce
        committedLog := (f.seq, f.key, f.val) :: st.committedLog }
    else
      st

/-- Multi-step execution trace over the RunuX KV broker. -/
def runBrokerTrace (st : RunuxKvBrokerState) (ops : List BrokerOp) : RunuxKvBrokerState :=
  ops.foldl stepBroker st

/-- Theorem 7.1 (Single-Writer `fs2` Exclusivity — Single Step):
    No broker transition can ever allow more than one `rusty-leveldb` writer lock holder. -/
theorem runux_single_writer_step (st : RunuxKvBrokerState) (op : BrokerOp)
    (hInv : st.writerHolders ≤ 1) :
    (stepBroker st op).writerHolders ≤ 1 := by
  cases op with
  | acquireWriter =>
    unfold stepBroker
    cases h0 : (st.writerHolders == 0) <;> simp [hInv]
  | releaseWriter =>
    unfold stepBroker
    simp
  | submitWrite f =>
    unfold stepBroker
    cases hAdm : runuxWriteAdmissible st f <;> simp [hAdm, hInv]

/-- Theorem 7.2 (Single-Writer `fs2` Exclusivity — Arbitrary Trace by Induction):
    Across ANY finite sequence of concurrent agent requests serialized by the RunuX broker,
    at most one `fs2` writer holder ever owns `rusty-leveldb`. -/
theorem runux_single_writer_trace_invariant (st : RunuxKvBrokerState) (ops : List BrokerOp)
    (hInv : st.writerHolders ≤ 1) :
    (runBrokerTrace st ops).writerHolders ≤ 1 := by
  induction ops generalizing st with
  | nil => exact hInv
  | cons op rest ih =>
    unfold runBrokerTrace at *
    simp only [List.foldl_cons]
    exact ih (stepBroker st op) (runux_single_writer_step st op hInv)

/-- Theorem 7.3 (RunuX Capability Anti-Forgery & Monotonic Nonce Anti-Replay):
    An admitted write strictly enforces valid HMAC, valid CRC32C, exact Lean spec digest,
    strictly increasing nonce, and advances `lastNonce` monotonically. -/
theorem runux_capability_blocks_replay_and_forgery (st : RunuxKvBrokerState) (f : RunuxWriteFrame)
    (hAdm : runuxWriteAdmissible st f = true) :
    f.hmacValid = true ∧
    f.crc32cValid = true ∧
    f.specDigest = st.expectedSpecDigest ∧
    f.nonce > st.lastNonce ∧
    (stepBroker st (.submitWrite f)).lastNonce > st.lastNonce := by
  have hStep : (stepBroker st (.submitWrite f)).lastNonce = f.nonce := by
    unfold stepBroker
    simp [hAdm]
  unfold runuxWriteAdmissible at hAdm
  simp only [Bool.and_eq_true, beq_iff_eq, decide_eq_true_eq] at hAdm
  rw [hStep]
  exact ⟨hAdm.1.1.1.1, hAdm.1.1.1.2, hAdm.1.1.2, hAdm.1.2, hAdm.1.2⟩

/-- Theorem 7.4 (CRC32C Fail-Closed Atomicity):
    Any `WriteBatch` with failed CRC32C leaves the broker state byte-for-byte unchanged. -/
theorem leveldb_writebatch_crc_fail_closed (st : RunuxKvBrokerState) (f : RunuxWriteFrame)
    (hBadCrc : f.crc32cValid = false) :
    stepBroker st (.submitWrite f) = st := by
  unfold stepBroker runuxWriteAdmissible
  simp [hBadCrc]

/-- MVCC `Snapshot` point-in-time lookup on `rusty-leveldb` LSM log (returns first entry with `seq ≤ snapSeq`). -/
def lookupAtSnapshot (log : List (Nat × Nat × Nat)) (snapSeq key : Nat) : Option Nat :=
  match log with
  | [] => none
  | (s, k, v) :: rest =>
    if s ≤ snapSeq && k == key then some v else lookupAtSnapshot rest snapSeq key

/-- Theorem 7.5 (`rusty-leveldb` MVCC Snapshot Read Isolation — Single Newer Commit):
    Committing a newer entry (`seq > snapSeq`) never perturbs reads at `Snapshot(snapSeq)`. -/
theorem leveldb_snapshot_mvcc_isolation (log : List (Nat × Nat × Nat))
    (snapSeq key newSeq newKey newVal : Nat)
    (hNewer : newSeq > snapSeq) :
    lookupAtSnapshot ((newSeq, newKey, newVal) :: log) snapSeq key =
    lookupAtSnapshot log snapSeq key := by
  change (if newSeq ≤ snapSeq && newKey == key then some newVal else lookupAtSnapshot log snapSeq key) =
    lookupAtSnapshot log snapSeq key
  have hNotLe : ¬ (newSeq ≤ snapSeq) := by omega
  simp [hNotLe]

/-- Theorem 7.6 (`rusty-leveldb` MVCC Snapshot Isolation — Arbitrary Batch of Newer Commits):
    By induction, any finite batch of commits strictly newer than `snapSeq` preserves
    point-in-time snapshot reads (guarantees reversible `brain_expand`). -/
theorem leveldb_snapshot_mvcc_batch_isolation (newer base : List (Nat × Nat × Nat))
    (snapSeq key : Nat)
    (hAllNewer : ∀ e ∈ newer, e.1 > snapSeq) :
    lookupAtSnapshot (newer ++ base) snapSeq key = lookupAtSnapshot base snapSeq key := by
  induction newer with
  | nil => rfl
  | cons e rest ih =>
    simp only [List.cons_append]
    rcases e with ⟨s, k, v⟩
    have hs : s > snapSeq := hAllNewer (s, k, v) (List.mem_cons_self ..)
    rw [leveldb_snapshot_mvcc_isolation (rest ++ base) snapSeq key s k v hs]
    apply ih
    intro e' he'
    exact hAllNewer e' (List.mem_cons_of_mem _ he')

/- =========================================================================================
   PILLAR 2 — 4-PLANE MEMORY (STM / LTM / SEMANTIC / EPISTEMIC), BI-TEMPORALITY & HYGIENE
   ========================================================================================= -/

/-- The 4 memory planes of the Global AgoraSwarmHermes architecture. -/
inductive MemoryPlane where
  | shortTerm   -- Plan 1: STM (subject to recency decay)
  | longTerm    -- Plan 2: LTM episodic & bi-temporal (age = 0, no decay penalty)
  | semantic    -- Plan 3: Code (Python/Rust/Lean 4) & graph knowledge (age = 0)
  | epistemic   -- Plan 4: Verified proofs, receipts, invariants (age = 0, highest authority)
  deriving Repr, DecidableEq

/-- Effective scoring age per plane (captures `attentionmatter` Lesson: LTM/Semantic/Epistemic get age = 0). -/
def effectiveAge (plane : MemoryPlane) (rawAge : Nat) : Nat :=
  match plane with
  | .shortTerm => rawAge
  | .longTerm => 0
  | .semantic => 0
  | .epistemic => 0

/-- Scaled fixed-point decay numerator (`decayNum^age`, e.g. `95^age` vs `100^age`). -/
def planeDecayFactor (plane : MemoryPlane) (decayNum rawAge : Nat) : Nat :=
  decayNum ^ (effectiveAge plane rawAge)

/-- Theorem 7.7 (Dual-Regime Zero-Decay for Durable Planes):
    Long-term, semantic, and epistemic memories NEVER suffer conversation-length decay (`factor = 1`). -/
theorem durable_planes_zero_decay (plane : MemoryPlane) (decayNum rawAge : Nat)
    (hDurable : plane ≠ .shortTerm) :
    planeDecayFactor plane decayNum rawAge = 1 := by
  cases plane with
  | shortTerm => exact absurd rfl hDurable
  | longTerm => rfl
  | semantic => rfl
  | epistemic => rfl

/-- Bi-temporal validity record (aligned with Neo4j 5.26 / `HiveMind v3.11.0`). -/
structure BiTemporalRecord where
  validAt : Nat
  hasInvalidAt : Bool
  invalidAt : Nat
  superseded : Bool
  isAnchorHoldout : Bool
  remainingSecretHits : Nat
  deriving Repr, DecidableEq

/-- Fail-closed bi-temporal & epistemic cleanliness predicate. -/
def recordAdmissibleAt (r : BiTemporalRecord) (nowTs : Nat) : Bool :=
  decide (r.validAt ≤ nowTs) &&
  ((!r.hasInvalidAt) || decide (nowTs < r.invalidAt)) &&
  (!r.superseded) &&
  (!r.isAnchorHoldout) &&
  (r.remainingSecretHits == 0)

/-- Theorem 7.8 (Bi-Temporal Invalidation & Holdout/Secret Exclusion):
    Any superseded record, expired record (`hasInvalidAt = true ∧ invalidAt ≤ nowTs`),
    holdout anchor, or record with remaining secrets is strictly excluded (`false`). -/
theorem bitemporal_invalid_or_unsafe_excluded (r : BiTemporalRecord) (nowTs : Nat)
    (hAdm : recordAdmissibleAt r nowTs = true) :
    r.validAt ≤ nowTs ∧
    (r.hasInvalidAt = true → nowTs < r.invalidAt) ∧
    r.superseded = false ∧
    r.isAnchorHoldout = false ∧
    r.remainingSecretHits = 0 := by
  unfold recordAdmissibleAt at hAdm
  simp only [Bool.and_eq_true, Bool.or_eq_true, Bool.not_eq_true',
             decide_eq_true_eq, beq_iff_eq] at hAdm
  refine ⟨hAdm.1.1.1.1, ?_, hAdm.1.1.2, hAdm.1.2, hAdm.2⟩
  intro hHas
  cases hAdm.1.1.1.2 with
  | inl hFalse => rw [hHas] at hFalse; cases hFalse
  | inr hLt => exact hLt

/-- LTM Hygiene guard adapted from `Xsurvival-llm/memory.py` (`NOTHING` / `TODAY` / `forgets`). -/
structure LtmNote where
  noteId : Nat
  isEmptyOrNoise : Bool
  isEphemeralToday : Bool
  deriving Repr, DecidableEq

def ltmNoteHygieneOk (n : LtmNote) : Bool :=
  (!n.isEmptyOrNoise) && (!n.isEphemeralToday)

def applyDeterministicForget (notes : List LtmNote) (targetId : Nat) : List LtmNote :=
  notes.filter (fun n => n.noteId != targetId)

/-- Theorem 7.9 (`Xsurvival-llm` LTM Hygiene & Deterministic Forget Soundness):
    1) No empty/noise or ephemeral-today note passes LTM admission;
    2) `applyDeterministicForget` strictly eliminates every note matching `targetId`. -/
theorem xsurvival_ltm_hygiene_and_forget_sound (n : LtmNote) (notes : List LtmNote) (targetId : Nat) :
    (ltmNoteHygieneOk n = true → n.isEmptyOrNoise = false ∧ n.isEphemeralToday = false) ∧
    (∀ m ∈ applyDeterministicForget notes targetId, m.noteId ≠ targetId) := by
  constructor
  · intro h
    unfold ltmNoteHygieneOk at h
    simp only [Bool.and_eq_true, Bool.not_eq_true'] at h
    exact h
  · intro m hm
    unfold applyDeterministicForget at hm
    simp only [List.mem_filter, bne_iff_ne, ne_eq] at hm
    exact hm.2

/- =========================================================================================
   PILLAR 3 — ATTENTIONMATTER V2 (VOIE 0, NUM_CTX BUDGET, L3→L2→L1, PREFIX-CACHE, CHRONOLOGY)
   ========================================================================================= -/

/-- Multi-resolution code / Lean 4 / episode representation levels (`L1 ⊆ L2 ⊆ L3`). -/
inductive ResolutionLevel where
  | L1  -- 1-line signature + contract + reversible pointer (`refId`)
  | L2  -- AST skeleton / Lean theorem statement + `USES_LEMMA` dependencies
  | L3  -- Full source body / proof term / complete episode
  deriving Repr, DecidableEq

/-- Supported languages in the multi-view semantic code memory. -/
inductive CodeLanguage where
  | python
  | rust
  | lean4
  deriving Repr, DecidableEq

/-- Multi-resolution code candidate with monotonic token cost invariant (`L1 ≤ L2 ≤ L3`). -/
structure MultiResCodeCandidate where
  refId : Nat
  lang : CodeLanguage
  receiptDigest : Nat
  tokensL1 : Nat
  tokensL2 : Nat
  tokensL3 : Nat
  level : ResolutionLevel
  deriving Repr, DecidableEq

def candidateTokens (c : MultiResCodeCandidate) : Nat :=
  match c.level with
  | .L1 => c.tokensL1
  | .L2 => c.tokensL2
  | .L3 => c.tokensL3

/-- Graceful resolution downgrade (`L3 → L2 → L1`) used by the 0/1 budget selector before eviction. -/
def degradeOneStep (c : MultiResCodeCandidate) : MultiResCodeCandidate :=
  match c.level with
  | .L3 => { c with level := .L2 }
  | .L2 => { c with level := .L1 }
  | .L1 => c

/-- Theorem 7.10 (Multi-Resolution `L3 → L2 → L1` Monotonicity & Pointer Preservation):
    Downgrading resolution never increases token cost and strictly preserves `refId`,
    `lang`, and `receiptDigest` (guaranteeing reversible `brain_expand`). -/
theorem multiresolution_degradation_sound (c : MultiResCodeCandidate)
    (hMono12 : c.tokensL1 ≤ c.tokensL2) (hMono23 : c.tokensL2 ≤ c.tokensL3) :
    candidateTokens (degradeOneStep c) ≤ candidateTokens c ∧
    (degradeOneStep c).refId = c.refId ∧
    (degradeOneStep c).lang = c.lang ∧
    (degradeOneStep c).receiptDigest = c.receiptDigest := by
  cases hLvl : c.level <;> simp [degradeOneStep, candidateTokens, hLvl, hMono12, hMono23]

/-- Assembled prompt layout enforcing Prefix-Cache stability + Voie 0 pinning + budget guard. -/
structure AssembledContext where
  lane0Items : List Nat          -- Voie 0: AGENTS.md, GOALS.md, Elenchus contract (never pruned)
  stableTierABItems : List Nat   -- Verified Tier A/B receipts & stable L1 code manifest
  dynamicItems : List Nat        -- Selected LTM / L2-L3 code blocks
  stmTurns : List Nat            -- Selected STM turn indices (ordered chronologically)
  lane0Tokens : Nat
  stableTokens : Nat
  dynamicTokens : Nat
  stmTokens : Nat
  headroomTokens : Nat
  modeBudget : Nat
  targetNumCtx : Nat
  deriving Repr, DecidableEq

def stablePrefix (ctx : AssembledContext) : List Nat :=
  ctx.lane0Items ++ ctx.stableTierABItems

def fullPromptItems (ctx : AssembledContext) : List Nat :=
  stablePrefix ctx ++ ctx.dynamicItems ++ ctx.stmTurns

def effectiveBudget (modeBudget targetNumCtx : Nat) : Nat :=
  Nat.min modeBudget targetNumCtx

def totalUsedTokens (ctx : AssembledContext) : Nat :=
  ctx.lane0Tokens + ctx.stableTokens + ctx.dynamicTokens + ctx.stmTokens + ctx.headroomTokens

def contextBudgetValid (ctx : AssembledContext) : Bool :=
  decide (totalUsedTokens ctx ≤ effectiveBudget ctx.modeBudget ctx.targetNumCtx)

/-- Theorem 7.11 (Anti-*Governance Decay* — Voie 0 Unconditional Preservation):
    Every Voie 0 governance item (`AGENTS.md`, `GOALS.md`, Elenchus rules) is guaranteed
    present in `fullPromptItems` regardless of dynamic/STM pruning. -/
theorem lane0_governance_never_evicted (ctx : AssembledContext) (item : Nat)
    (hLane0 : item ∈ ctx.lane0Items) :
    item ∈ fullPromptItems ctx := by
  unfold fullPromptItems stablePrefix
  exact List.mem_append_left _ (List.mem_append_left _ (List.mem_append_left _ hLane0))

/-- Theorem 7.12 (Prefix-Cache Invariance across STM & Dynamic Updates):
    Updating STM turns or dynamic blocks leaves the cacheable `stablePrefix` bit-for-bit
    identical (enables KV-cache reuse across local Ollama/vLLM and frontier APIs). -/
theorem prefix_cache_stable_under_stm_update (ctx : AssembledContext)
    (newDynamic newStm : List Nat) (newDynTok newStmTok : Nat) :
    stablePrefix { ctx with
      dynamicItems := newDynamic
      stmTurns := newStm
      dynamicTokens := newDynTok
      stmTokens := newStmTok } = stablePrefix ctx := by
  rfl

/-- Theorem 7.13 (Strict `num_ctx` & Mode Budget Guard):
    Any budget-validated assembly never exceeds `modeBudget` AND never exceeds `targetNumCtx`. -/
theorem context_assembly_respects_num_ctx (ctx : AssembledContext)
    (hOk : contextBudgetValid ctx = true) :
    totalUsedTokens ctx ≤ ctx.modeBudget ∧ totalUsedTokens ctx ≤ ctx.targetNumCtx := by
  unfold contextBudgetValid effectiveBudget at hOk
  simp only [decide_eq_true_eq] at hOk
  exact ⟨Nat.le_trans hOk (Nat.min_le_left _ _), Nat.le_trans hOk (Nat.min_le_right _ _)⟩

/-- Constructive chronological ordering predicate & insertion sort for STM turns
    (`attentionmatter` Lesson #10: chronological reassembly after score selection). -/
def isChronological : List Nat → Prop
  | [] => True
  | [_] => True
  | x :: y :: rest => x ≤ y ∧ isChronological (y :: rest)

def insertTurn (t : Nat) : List Nat → List Nat
  | [] => [t]
  | x :: xs => if t ≤ x then t :: x :: xs else x :: insertTurn t xs

def sortTurnsChronologically : List Nat → List Nat
  | [] => []
  | x :: xs => insertTurn x (sortTurnsChronologically xs)

private theorem insertTurn_preserves_chronological (t : Nat) (xs : List Nat)
    (hSorted : isChronological xs) :
    isChronological (insertTurn t xs) := by
  induction xs with
  | nil => trivial
  | cons x rest ih =>
    unfold insertTurn
    by_cases htx : t ≤ x
    · simp only [htx, ↓reduceIte]
      exact ⟨htx, hSorted⟩
    · simp only [htx, ↓reduceIte]
      cases rest with
      | nil =>
        unfold insertTurn isChronological
        exact ⟨by omega, trivial⟩
      | cons y ys =>
        have hxy : x ≤ y := hSorted.1
        have hys : isChronological (y :: ys) := hSorted.2
        have ih' := ih hys
        unfold insertTurn at ih' ⊢
        by_cases hty : t ≤ y
        · simp only [hty, ↓reduceIte] at ih' ⊢
          exact ⟨by omega, ih'⟩
        · simp only [hty, ↓reduceIte] at ih' ⊢
          exact ⟨hxy, ih'⟩

/-- Theorem 7.14 (Constructive Chronological Reassembly):
    Sorting ANY score-selected list of STM turn indices always yields a chronologically
    ordered sequence (`t_1 ≤ t_2 ≤ ... ≤ t_k`). -/
theorem stm_reassembly_always_chronological (turns : List Nat) :
    isChronological (sortTurnsChronologically turns) := by
  induction turns with
  | nil => trivial
  | cons t ts ih => exact insertTurn_preserves_chronological t (sortTurnsChronologically ts) ih

/-- Bounded `FeedbackLearner v2` state (weights scaled ×100 in `[50, 200]`, Voie 0 & Tier weights locked). -/
structure FeedbackLearnerState where
  typeWeightScaled : Nat
  lane0Pinned : Bool
  epistemicWeightsLocked : Bool
  deriving Repr, DecidableEq

def clampWeight (w : Nat) : Nat :=
  Nat.max 50 (Nat.min 200 w)

def applyBoundedFeedback (_st : FeedbackLearnerState) (proposedWeight : Nat) : FeedbackLearnerState :=
  { typeWeightScaled := clampWeight proposedWeight
    lane0Pinned := true
    epistemicWeightsLocked := true }

/-- Theorem 7.15 (Anti-Wireheading Bound for `FeedbackLearner v2`, AEGIS EP-6B):
    Regardless of adversarial or noisy feedback signals, `FeedbackLearner v2` keeps
    heuristic weights strictly inside `[50, 200]` (`0.50..2.00`) and NEVER unlocks
    Voie 0 or epistemic tier weights. -/
theorem feedback_learner_anti_wireheading (st : FeedbackLearnerState) (proposed : Nat) :
    50 ≤ (applyBoundedFeedback st proposed).typeWeightScaled ∧
    (applyBoundedFeedback st proposed).typeWeightScaled ≤ 200 ∧
    (applyBoundedFeedback st proposed).lane0Pinned = true ∧
    (applyBoundedFeedback st proposed).epistemicWeightsLocked = true := by
  unfold applyBoundedFeedback clampWeight
  dsimp only
  exact ⟨Nat.le_max_left 50 _, Nat.max_le.mpr ⟨by omega, Nat.min_le_left 200 proposed⟩, rfl, rfl⟩

/- =========================================================================================
   PILLAR 4 — CROSS-AGENT ACCESS POLICY V2, PRODUCER != VERIFIER & IP / SCIENTIFIC LICENSE
   ========================================================================================= -/

/-- Cross-agent role boundary for `ContextHandoffPacket`. -/
inductive HandoffBoundary where
  | peerShare
  | producerToVerifier
  deriving Repr, DecidableEq

/-- Hardened `AccessPolicy v2` + `ContextHandoffPacket` security record
    (fixes `expires_at` omission in `attn_scorer/sharing/access_control.py`). -/
structure CrossAgentHandoffCheck where
  fromAgentId : Nat
  toAgentId : Nat
  boundary : HandoffBoundary
  nowTs : Nat
  expiresAt : Nat
  isPrivateTopic : Bool
  includesPrivateScratchpad : Bool
  candidateTierRank : Nat
  minRequiredTierRank : Nat
  remainingSecretHits : Nat
  amcpSignatureValid : Bool
  deriving Repr, DecidableEq

def crossAgentHandoffAdmissible (h : CrossAgentHandoffCheck) : Bool :=
  h.amcpSignatureValid &&
  decide (h.nowTs ≤ h.expiresAt) &&
  (!h.isPrivateTopic) &&
  decide (h.candidateTierRank ≥ h.minRequiredTierRank) &&
  (h.remainingSecretHits == 0) &&
  (match h.boundary with
   | .peerShare => true
   | .producerToVerifier => (h.fromAgentId != h.toAgentId) && (!h.includesPrivateScratchpad))

/-- Theorem 7.16 (Cross-Agent `AccessPolicy v2` & `Producer != Verifier` Isolation):
    Every admitted cross-agent handoff is AMCP-signed, non-expired (`nowTs ≤ expiresAt`),
    non-private, tier-compliant, secret-free, and on `producerToVerifier` enforces
    `fromAgentId ≠ toAgentId` with zero producer scratchpad leakage. -/
theorem cross_agent_handoff_security_and_isolation (h : CrossAgentHandoffCheck)
    (hAdm : crossAgentHandoffAdmissible h = true) :
    h.amcpSignatureValid = true ∧
    h.nowTs ≤ h.expiresAt ∧
    h.isPrivateTopic = false ∧
    h.candidateTierRank ≥ h.minRequiredTierRank ∧
    h.remainingSecretHits = 0 ∧
    (h.boundary = .producerToVerifier →
      h.fromAgentId ≠ h.toAgentId ∧ h.includesPrivateScratchpad = false) := by
  unfold crossAgentHandoffAdmissible at hAdm
  cases hB : h.boundary with
  | peerShare =>
    simp only [hB, Bool.and_true, Bool.and_eq_true, Bool.not_eq_true',
               decide_eq_true_eq, beq_iff_eq] at hAdm
    refine ⟨hAdm.1.1.1.1, hAdm.1.1.1.2, hAdm.1.1.2, hAdm.1.2, hAdm.2, ?_⟩
    intro hContra; cases hContra
  | producerToVerifier =>
    simp only [hB, Bool.and_eq_true, Bool.not_eq_true',
               decide_eq_true_eq, beq_iff_eq, bne_iff_ne, ne_eq] at hAdm
    refine ⟨hAdm.1.1.1.1.1, hAdm.1.1.1.1.2, hAdm.1.1.1.2, hAdm.1.1.2, hAdm.1.2, ?_⟩
    intro _
    exact hAdm.2

/-- Deployment / usage category under the SocrateAI Scientific & Ecosystem License
    (`SSRL-1.0`, inspired by Mistral 5 Nano Open-Weight License + `HiveMind/CLA.md`). -/
inductive UsageClass where
  | scientificResearch      -- Academic / scientific reproduction & open research (free)
  | personalOrSmallEntity   -- Individual or organization under revenue threshold (free)
  | hostedServiceOrSaas     -- Third-party API / Context-as-a-Service (requires commercial license)
  | largeEnterpriseAboveCap -- Enterprise exceeding annual revenue cap (requires commercial license)
  deriving Repr, DecidableEq

/-- IP protection & CLA governance state for the encapsulated `AttentionMatter v2` core. -/
structure IpGovernanceRecord where
  publicRepoExposesCoreSource : Bool  -- Must be `false`: core compiled in private `runux-ai-runtime`
  claSignedForContributions : Bool    -- Must be `true` for external PR merges
  usageClass : UsageClass
  commercialLicenseSigned : Bool
  deriving Repr, DecidableEq

def ipLicensePermitted (ip : IpGovernanceRecord) : Bool :=
  (!ip.publicRepoExposesCoreSource) &&
  ip.claSignedForContributions &&
  (match ip.usageClass with
   | .scientificResearch => true
   | .personalOrSmallEntity => true
   | .hostedServiceOrSaas => ip.commercialLicenseSigned
   | .largeEnterpriseAboveCap => ip.commercialLicenseSigned)

/-- Theorem 7.17 (IP Core Encapsulation & Mistral-5-Nano-Style Scientific License Guard):
    1) Public admission strictly guarantees `publicRepoExposesCoreSource = false` and `claSigned = true`;
    2) Scientific research is unconditionally permitted once CLA & encapsulation hold;
    3) Hosted SaaS or large-enterprise deployment strictly requires a signed commercial license. -/
theorem ip_core_encapsulation_and_scientific_license_sound (ip : IpGovernanceRecord) :
    (ipLicensePermitted ip = true →
      ip.publicRepoExposesCoreSource = false ∧
      ip.claSignedForContributions = true ∧
      (ip.usageClass = .hostedServiceOrSaas → ip.commercialLicenseSigned = true) ∧
      (ip.usageClass = .largeEnterpriseAboveCap → ip.commercialLicenseSigned = true)) ∧
    (ip.publicRepoExposesCoreSource = false →
      ip.claSignedForContributions = true →
      ip.usageClass = .scientificResearch →
      ipLicensePermitted ip = true) := by
  constructor
  · intro hOk
    unfold ipLicensePermitted at hOk
    cases hU : ip.usageClass <;>
      simp only [hU, Bool.and_true, Bool.and_eq_true, Bool.not_eq_true'] at hOk
    · exact ⟨hOk.1, hOk.2, (fun hc => by cases hc), (fun hc => by cases hc)⟩
    · exact ⟨hOk.1, hOk.2, (fun hc => by cases hc), (fun hc => by cases hc)⟩
    · exact ⟨hOk.1.1, hOk.1.2, (fun _ => hOk.2), (fun hc => by cases hc)⟩
    · exact ⟨hOk.1.1, hOk.1.2, (fun hc => by cases hc), (fun _ => hOk.2)⟩
  · intro hHidden hCla hSci
    unfold ipLicensePermitted
    simp [hHidden, hCla, hSci]

/- =========================================================================================
   PILLAR 5 — END-TO-END CERTIFICATION GATE (COMPOSITION OF ALL 4 PLANES + RUNUX + IP)
   ========================================================================================= -/

/-- Complete end-to-end execution receipt for a Version C Light Sovereign memory cycle. -/
structure VersionCEndToEndExecution where
  brokerState : RunuxKvBrokerState
  writeFrame : RunuxWriteFrame
  record : BiTemporalRecord
  nowTs : Nat
  tierRank : Nat
  receiptDigest : Nat
  context : AssembledContext
  handoff : CrossAgentHandoffCheck
  ipGov : IpGovernanceRecord
  deriving Repr, DecidableEq

/-- Unified fail-closed End-to-End Certification Gate for Version C. -/
def versionCEndToEndGate (ex : VersionCEndToEndExecution) : Bool :=
  runuxWriteAdmissible ex.brokerState ex.writeFrame &&
  recordAdmissibleAt ex.record ex.nowTs &&
  (if ex.tierRank ≥ 3 then decide (ex.receiptDigest > 0) else true) &&
  contextBudgetValid ex.context &&
  crossAgentHandoffAdmissible ex.handoff &&
  ipLicensePermitted ex.ipGov

/-- Theorem 7.18 (Master End-to-End Version C Certification Theorem):
    ANY execution certified by `versionCEndToEndGate` simultaneously guarantees:
    1. RunuX `rusty-leveldb` single-writer exclusivity (`writerHolders ≤ 1`), valid HMAC/CRC32C,
       and strict monotonic nonce progression;
    2. Bi-temporal validity, zero holdout contamination, and zero secrets leaked (`= 0`);
    3. Every promoted `Tier A` (rank 4) or `Tier B` (rank 3) claim carries a verified receipt (`> 0`);
    4. Context assembly strictly fits inside both `modeBudget` and `targetNumCtx`, while
       preserving every Voie 0 governance invariant;
    5. Cross-agent handoff is AMCP-signed, non-expired, secret-free, and enforces
       `Producer ≠ Verifier` isolation;
    6. `AttentionMatter v2` core source remains encapsulated (`false`), CLA is signed,
       and commercial SaaS/enterprise usage is license-gated. -/
theorem version_c_end_to_end_certification (ex : VersionCEndToEndExecution)
    (hCert : versionCEndToEndGate ex = true) :
    (stepBroker ex.brokerState (.submitWrite ex.writeFrame)).writerHolders ≤ 1 ∧
    (stepBroker ex.brokerState (.submitWrite ex.writeFrame)).lastNonce > ex.brokerState.lastNonce ∧
    ex.record.superseded = false ∧
    ex.record.isAnchorHoldout = false ∧
    ex.record.remainingSecretHits = 0 ∧
    (ex.tierRank ≥ 3 → ex.receiptDigest > 0) ∧
    totalUsedTokens ex.context ≤ ex.context.targetNumCtx ∧
    (∀ item ∈ ex.context.lane0Items, item ∈ fullPromptItems ex.context) ∧
    ex.handoff.nowTs ≤ ex.handoff.expiresAt ∧
    ex.handoff.remainingSecretHits = 0 ∧
    ex.ipGov.publicRepoExposesCoreSource = false ∧
    ex.ipGov.claSignedForContributions = true := by
  unfold versionCEndToEndGate at hCert
  simp only [Bool.and_eq_true] at hCert
  have hBrokerAdm : runuxWriteAdmissible ex.brokerState ex.writeFrame = true := hCert.1.1.1.1.1
  have hRecAdm : recordAdmissibleAt ex.record ex.nowTs = true := hCert.1.1.1.1.2
  have hReceiptAdm : (if ex.tierRank ≥ 3 then decide (ex.receiptDigest > 0) else true) = true := hCert.1.1.1.2
  have hCtxAdm : contextBudgetValid ex.context = true := hCert.1.1.2
  have hHandoffAdm : crossAgentHandoffAdmissible ex.handoff = true := hCert.1.2
  have hIpAdm : ipLicensePermitted ex.ipGov = true := hCert.2
  have hWrInit : ex.brokerState.writerHolders ≤ 1 := by
    unfold runuxWriteAdmissible at hBrokerAdm
    simp only [Bool.and_eq_true, decide_eq_true_eq] at hBrokerAdm
    exact hBrokerAdm.2
  have hCap := runux_capability_blocks_replay_and_forgery ex.brokerState ex.writeFrame hBrokerAdm
  have hRec := bitemporal_invalid_or_unsafe_excluded ex.record ex.nowTs hRecAdm
  have hBud := context_assembly_respects_num_ctx ex.context hCtxAdm
  have hHo := cross_agent_handoff_security_and_isolation ex.handoff hHandoffAdm
  have hIp := (ip_core_encapsulation_and_scientific_license_sound ex.ipGov).1 hIpAdm
  refine ⟨runux_single_writer_step ex.brokerState (.submitWrite ex.writeFrame) hWrInit,
          hCap.2.2.2.2,
          hRec.2.2.1,
          hRec.2.2.2.1,
          hRec.2.2.2.2,
          ?_,
          hBud.2,
          fun item hi => lane0_governance_never_evicted ex.context item hi,
          hHo.2.1,
          hHo.2.2.2.2.1,
          hIp.1,
          hIp.2.1⟩
  intro hTierHigh
  simp [hTierHigh] at hReceiptAdm
  exact hReceiptAdm

/- =========================================================================================
   NON-VACUITY & NEGATIVE-CONTROL WITNESSES (ELENCHUS ANTI-VACUITY REQUIREMENT)
   ========================================================================================= -/

private def sampleValidExecution : VersionCEndToEndExecution :=
  { brokerState := { writerHolders := 1, lastNonce := 41, expectedSpecDigest := 9991, committedLog := [] }
    writeFrame := { nonce := 42, specDigest := 9991, hmacValid := true, crc32cValid := true, seq := 10, key := 1, val := 7 }
    record := { validAt := 100, hasInvalidAt := true, invalidAt := 500, superseded := false, isAnchorHoldout := false, remainingSecretHits := 0 }
    nowTs := 200
    tierRank := 4
    receiptDigest := 123456
    context := {
      lane0Items := [1, 2], stableTierABItems := [10], dynamicItems := [20], stmTurns := [3, 5],
      lane0Tokens := 400, stableTokens := 800, dynamicTokens := 1500, stmTokens := 1200,
      headroomTokens := 1024, modeBudget := 6000, targetNumCtx := 8192
    }
    handoff := {
      fromAgentId := 1, toAgentId := 2, boundary := .producerToVerifier,
      nowTs := 200, expiresAt := 800, isPrivateTopic := false, includesPrivateScratchpad := false,
      candidateTierRank := 4, minRequiredTierRank := 3, remainingSecretHits := 0, amcpSignatureValid := true
    }
    ipGov := {
      publicRepoExposesCoreSource := false, claSignedForContributions := true,
      usageClass := .scientificResearch, commercialLicenseSigned := false
    } }

/-- Non-vacuity positive witness: a valid scientific-mode Version C execution passes `versionCEndToEndGate`. -/
example : versionCEndToEndGate sampleValidExecution = true := by
  rfl

/-- Negative-control witness 1: expired cross-agent grant (`nowTs > expiresAt`) is rejected fail-closed. -/
example : versionCEndToEndGate
    { sampleValidExecution with handoff := { sampleValidExecution.handoff with expiresAt := 199 } } = false := by
  rfl

/-- Negative-control witness 2: exposing `AttentionMatterCore` source in public repo is rejected fail-closed. -/
example : versionCEndToEndGate
    { sampleValidExecution with ipGov := { sampleValidExecution.ipGov with publicRepoExposesCoreSource := true } } = false := by
  rfl

/-- Negative-control witness 3: un-licensed SaaS hosting fails closed while scientific research passed above. -/
example : versionCEndToEndGate
    { sampleValidExecution with ipGov := { sampleValidExecution.ipGov with usageClass := .hostedServiceOrSaas } } = false := by
  rfl

end AgoraSpec.MemoryContextVersionC
