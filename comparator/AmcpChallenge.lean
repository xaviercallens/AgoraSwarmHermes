/-
Three statements about AMCP events, without their proofs.
-/

/-!
# What a reader has to read

Who may send what, and when a reader accepts an event. Each `sorry` is deliberate: the proofs are in
`lean4/AgoraSpec/GovernanceAmcp.lean`, and `lake comparator` checks that they prove exactly these statements, from these
definitions (`README.md` in this directory). Nothing imports this file.
-/

namespace AgoraSpec.GovernanceAmcp

/-- The kinds of participant. -/
inductive ParticipantKind where
  | humanResearcher
  | aiAgent
  | beeSpecialist
  | gpuProducer
  deriving Repr, DecidableEq

/-- The kinds of event. -/
inductive AmcpEventKind where
  | proposal
  | reviewRequest
  | review
  | decision
  | beeReport
  | taskClaim
  deriving Repr, DecidableEq

/-- Who may send what: a decision comes from a human, anything else from anyone. -/
def canEmitEvent (k : ParticipantKind) (e : AmcpEventKind) : Bool :=
  match e with
  | .decision => k == .humanResearcher
  | _ => true

/-- What a reader knows about a received event. Times are in seconds. `signatureValid` is an input: the signature
algorithm is not modelled. -/
structure AmcpVerificationInput where
  signatureValid : Bool
  kidKnown : Bool
  issuedAt : Nat
  ttlSeconds : Nat
  nowTs : Nat
  sender : ParticipantKind
  eventKind : AmcpEventKind
  deriving Repr, DecidableEq

/-- When a reader accepts an event. -/
def amcpAccepts (v : AmcpVerificationInput) : Bool :=
  v.signatureValid &&
  v.kidKnown &&
  decide (v.ttlSeconds > 0 ∧ v.ttlSeconds ≤ 3600) &&
  decide (v.nowTs ≤ v.issuedAt + v.ttlSeconds) &&
  canEmitEvent v.sender v.eventKind

/-- Only a human can send a decision. -/
theorem human_only_decision_sovereignty (k : ParticipantKind)
    (h : canEmitEvent k .decision = true) :
    k = .humanResearcher := sorry

/-- An accepted event is signed with a known key, has a lifetime of at most one hour, has not expired, and comes from a
sender who may send it. -/
theorem amcp_accepts_implies_full_security (v : AmcpVerificationInput)
    (h : amcpAccepts v = true) :
    v.signatureValid = true ∧
    v.kidKnown = true ∧
    v.ttlSeconds > 0 ∧
    v.ttlSeconds ≤ 3600 ∧
    v.nowTs ≤ v.issuedAt + v.ttlSeconds ∧
    canEmitEvent v.sender v.eventKind = true := sorry

/-- An event with an invalid signature is refused. -/
theorem amcp_rejects_forged_signature (v : AmcpVerificationInput)
    (hForged : v.signatureValid = false) :
    amcpAccepts v = false := sorry

end AgoraSpec.GovernanceAmcp
