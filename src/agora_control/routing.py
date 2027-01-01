"""40% Local Open-Weight (JEPA-X, GWEN, GWAYA) / 60% Frontier Cross-Family Neuro-Symbolic Router."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import re
from typing import Literal


ExecutionTier = Literal["local_open_weight", "frontier_subscription"]
FrontierFamily = Literal["anthropic", "google"]
# How the result of a task can be checked (proposal of 2026-12-30, docs/PROPOSAL_VERIFICATION_LADDER_ROUTER.md):
#   exact     -> a deterministic oracle decides (Lean kernel, comparator, sandboxed tests, exact arithmetic)
#   recompute -> an independent recomputation with another tool or code
#   review    -> a blind review by another model family
#   human     -> a human specialist, after the cross-family review
VerificationKind = Literal["exact", "recompute", "review", "human"]
VERIFICATION_LEVELS: dict[str, tuple[int, ...]] = {
    "exact": (1,),
    "recompute": (2,),
    "review": (3,),
    "human": (3, 4),
}
DEFAULT_MAX_PENDING_REVIEWS = 2
# Types of task a task card can name (also exported as ladder.pairing.TASK_TYPES).
TASK_TYPES: tuple[str, ...] = (
    "recompute",
    "code_with_tests",
    "lean_proof",
    "literature",
    "specification",
    "hand_proof",
    "final_audit",
)
# Specialist chosen from the task card; None means no local specialist exists: the task goes straight to the frontier.
TASK_TYPE_SPECIALISTS: dict[str, str | None] = {
    "lean_proof": "lean4_prover_p0",
    "code_with_tests": "gwaya_gwen_coder",
    "literature": "wiki_summarizer_local",
    "recompute": "gwaya_gwen_coder",
    "specification": None,
    "hand_proof": None,
    "final_audit": None,
}


@dataclass(frozen=True)
class SpecialistProfile:
    """Registered local/swarm open-weight specialist on HiveMind OpenRouter / local Ollama."""

    adapter_id: str
    domain: str
    sub_role: str
    openrouter_model: str
    ollama_tag: str
    keywords: tuple[str, ...]
    vram_mib: int = 0
    local_priority: float = 1.0


SPECIALIST_CATALOG: dict[str, SpecialistProfile] = {
    "lean4_trap_scorer_p0": SpecialistProfile(
        adapter_id="lean4_trap_scorer_p0",
        domain="lean4",
        sub_role="trap_scorer",
        openrouter_model="hivemind/jepa-leanlm-edge",
        ollama_tag="jepa-leanlm-v2-infonce:latest",
        keywords=("trap score", "epistemic trap", "wind-egg", "premise retrieval", "rerank", "rankme"),
        vram_mib=0,
    ),
    "lean4_prover_p0": SpecialistProfile(
        adapter_id="lean4_prover_p0",
        domain="lean4",
        sub_role="prover",
        openrouter_model="hivemind/jepa-leanlm-v3",
        ollama_tag="callensxavier/jepa-leanlm:v3",
        keywords=("lean4", "lean 4", "mathlib", "theorem ", "lemma ", ":= by", "sorry", "omega", "linarith", "minif2f"),
        vram_mib=4700,
    ),
    "seclm_asan_patcher_p0": SpecialistProfile(
        adapter_id="seclm_asan_patcher_p0",
        domain="security",
        sub_role="patcher",
        openrouter_model="hivemind/jepa-seclm",
        ollama_tag="hivemind-jepa-seclm:v2",
        keywords=("asan", "ubsan", "patch", "fix vulnerability", "buffer overflow", "use-after-free", "cwe-787", "cwe-416"),
        vram_mib=4700,
    ),
    "seclm_reviewer_p0": SpecialistProfile(
        adapter_id="seclm_reviewer_p0",
        domain="security",
        sub_role="reviewer",
        openrouter_model="hivemind/jepa-seclm",
        ollama_tag="hivemind-jepa-seclm:v2",
        keywords=("cve", "cwe", "security review", "triage", "audit", "cryptoshield", "personashield", "ssrf"),
        vram_mib=4700,
    ),
    "rust_verus_p0": SpecialistProfile(
        adapter_id="rust_verus_p0",
        domain="rust_verus",
        sub_role="verifier",
        openrouter_model="hivemind/jepa-rustlm",
        ollama_tag="hivemind-jepa-rustlm:v2",
        keywords=("rust", "verus", "vstd", "cargo", "ensures", "requires", "borrow checker", "no_std", "runux", "fenris"),
        vram_mib=4700,
    ),
    "physlm_sundials_p0": SpecialistProfile(
        adapter_id="physlm_sundials_p0",
        domain="physics",
        sub_role="conservation_ode",
        openrouter_model="hivemind/jepa-physlm",
        ollama_tag="hivemind-jepa-physlm:v2",
        keywords=("sundials", "cvode", "ode", "hamiltonian", "k3", "tadpole", "navier-stokes", "enstrophy", "symplectic", "robertson"),
        vram_mib=4700,
    ),
    "biolm_genomics_p0": SpecialistProfile(
        adapter_id="biolm_genomics_p0",
        domain="biology",
        sub_role="genomics_tda",
        openrouter_model="hivemind/jepa-biolm",
        ollama_tag="hivemind-jepa-biolm:v2",
        keywords=("biopython", "gudhi", "betti", "oncology", "epigenetic", "methylation", "genomic", "organon", "orgabench"),
        vram_mib=4700,
    ),
    "quantum_p0": SpecialistProfile(
        adapter_id="quantum_p0",
        domain="quantum",
        sub_role="circuits_qec_qutip",
        openrouter_model="hivemind/jepa-quantumlm",
        ollama_tag="hivemind-jepa-quantumlm:v2",
        keywords=("qiskit", "stim", "qutip", "qubit", "golay", "majorana", "qec", "cptp", "unitary", "stabilizer"),
        vram_mib=4700,
    ),
    "gwaya_gwen_coder": SpecialistProfile(
        adapter_id="gwaya_gwen_coder",
        domain="general_code",
        sub_role="code_synthesis",
        openrouter_model="hivemind/coder",
        ollama_tag="qwen2.5-coder:7b-instruct",
        keywords=("python", "pytest", "gwaya", "gwen", "refactor", "script", "fastapi", "cli", "json"),
        vram_mib=4700,
    ),
    "wiki_summarizer_local": SpecialistProfile(
        adapter_id="wiki_summarizer_local",
        domain="second_brain",
        sub_role="wiki_compile",
        openrouter_model="hivemind/qwen35-core",
        ollama_tag="qwen3:8b",
        keywords=("wiki", "second-brain", "ingest", "summarize", "obsidian", "index.md", "log.md", "qmd"),
        vram_mib=5200,
    ),
}


@dataclass(frozen=True)
class RouteDecision:
    """Deterministic neuro-symbolic routing plan with Producer != Verifier guarantee."""

    execution_tier: ExecutionTier
    primary_model: str
    adapter_id: str
    domain: str
    sub_role: str
    producer_family: str
    verifier_advisor_model: str
    verifier_family: FrontierFamily
    fusion_mode: str  # "single_specialist" | "sparse_topk_tsvm" | "frontier_direct"
    max_local_repair_turns: int
    rationale: str
    # "unspecified" keeps the behaviour of callers that do not say how the result is checked.
    verification_kind: str = "unspecified"
    verification_levels_required: tuple[int, ...] = ()
    # "exact_verifier_verdict" when an oracle decides; otherwise the repair-turn budget.
    escalation_signal: str = "repair_turns"
    # True when the repository already has as many lots waiting for review as allowed:
    # the task must wait, the router does not open new production work.
    queued_for_review_capacity: bool = False
    # True when the caller allowed abstention and no specialist matched: no model is named.
    abstained: bool = False


@dataclass
class RoutingTelemetry:
    """Tracks actual measured local vs frontier ratio (skill-cost-model: Count, never estimate)."""

    local_calls: int = 0
    frontier_calls: int = 0
    escalations_captured_for_distill: int = 0
    history: list[dict[str, str]] = field(default_factory=list)
    # Outcomes decided by a verifier, counted, never estimated. A call that no verifier judged is in neither.
    accepted_local: int = 0
    accepted_frontier: int = 0
    rejected_local: int = 0
    rejected_frontier: int = 0

    @property
    def total_calls(self) -> int:
        return self.local_calls + self.frontier_calls

    @property
    def local_ratio(self) -> float:
        if self.total_calls == 0:
            return 0.0
        return self.local_calls / self.total_calls

    def meets_target(self, target_local_ratio: float = 0.40) -> bool:
        return self.total_calls > 0 and self.local_ratio >= target_local_ratio

    @property
    def accepted_total(self) -> int:
        return self.accepted_local + self.accepted_frontier

    @property
    def accepted_local_ratio(self) -> float:
        """Share of verifier-accepted results that came from a local model (0.0 when nothing was accepted)."""
        if self.accepted_total == 0:
            return 0.0
        return self.accepted_local / self.accepted_total

    def meets_accepted_target(self, target_local_ratio: float = 0.40) -> bool:
        return self.accepted_total > 0 and self.accepted_local_ratio >= target_local_ratio

    def record_outcome(self, *, tier: ExecutionTier, accepted: bool) -> None:
        """Record the verdict of a verifier on one result."""
        if tier == "local_open_weight":
            if accepted:
                self.accepted_local += 1
            else:
                self.rejected_local += 1
        elif accepted:
            self.accepted_frontier += 1
        else:
            self.rejected_frontier += 1

    def record(self, *, tier: ExecutionTier, model: str, domain: str, escalated: bool = False) -> None:
        if tier == "local_open_weight":
            self.local_calls += 1
        else:
            self.frontier_calls += 1
        if escalated:
            self.escalations_captured_for_distill += 1
        self.history.append({"tier": tier, "model": model, "domain": domain, "escalated": str(escalated)})


def check_review_counts(pending_reviews: int, max_pending_reviews: int) -> None:
    """Refuse anything but plain non-negative integers: NaN or infinity would never fill the queue."""
    for value in (pending_reviews, max_pending_reviews):
        if type(value) is not int or value < 0:
            raise ValueError(f"pending_reviews and max_pending_reviews must be integers >= 0: got {value!r}")


# Exact spellings: "Anthropic", "claude" or " google" are refused, never normalised, because a silent
# guess could pair a producer with a verifier of its own family.
_FRONTIER_FAMILIES = ("anthropic", "google")
_LOCAL_FAMILY = "local_open_weight"


def _require_family(value: object, name: str, allowed: tuple[str, ...]) -> str:
    if type(value) is not str or value not in allowed:
        raise ValueError(f"{name} must be exactly one of {list(allowed)}: got {value!r}")
    return value


def pick_cross_family_advisor(producer_family: str) -> tuple[FrontierFamily, str]:
    """Enforce Producer != Verifier: Anthropic producers are audited by Gemini Ultra and vice versa.

    Only ``"anthropic"``, ``"google"`` and ``"local_open_weight"`` are accepted; anything else is a ``ValueError``.
    """
    _require_family(producer_family, "producer_family", (*_FRONTIER_FAMILIES, _LOCAL_FAMILY))
    if producer_family == "anthropic":
        return "google", "gemini-ultra"
    if producer_family == "google":
        return "anthropic", "claude-ultra"
    # Local open-weight producer -> default high-rigor cross-check with Claude Ultra
    return "anthropic", "claude-ultra"


def _match_specialists(prompt: str) -> list[tuple[str, int]]:
    text = (prompt or "").lower()
    scores: list[tuple[str, int]] = []
    for aid, spec in SPECIALIST_CATALOG.items():
        hits = 0
        for kw in spec.keywords:
            if len(kw) <= 4 and kw.isalnum():
                if re.search(rf"\b{re.escape(kw)}\b", text):
                    hits += 1
            elif kw in text:
                hits += 1
        if hits > 0:
            scores.append((aid, hits))
    scores.sort(key=lambda item: (-item[1], item[0]))
    return scores


def route_task(
    prompt: str,
    *,
    epistemic_risk: Literal["low", "medium", "high"] = "medium",
    telemetry: RoutingTelemetry | None = None,
    target_local_ratio: float = 0.40,
    prefer_frontier_family: FrontierFamily = "anthropic",
    verification_kind: VerificationKind | None = None,
    pending_reviews: int = 0,
    max_pending_reviews: int = DEFAULT_MAX_PENDING_REVIEWS,
    allow_abstain: bool = False,
    task_type: str | None = None,
) -> RouteDecision:
    """Route a task with >=40% local open-weight priority, Lesson I4 split, and TSV-M rule.

    With ``allow_abstain=True`` a prompt that matches no specialist abstains, even at high epistemic risk.
    ``prefer_frontier_family`` must be exactly ``"anthropic"`` or ``"google"`` and ``allow_abstain`` a real
    ``bool``; anything else is a ``ValueError``, whatever the risk level.

    With ``task_type`` (one of ``TASK_TYPES``, otherwise ``ValueError``) the specialist comes from the task card
    (``TASK_TYPE_SPECIALISTS``) and the prompt keywords are not read; ``specification``, ``hand_proof`` and
    ``final_audit`` have no local specialist and go straight to the frontier, whatever ``epistemic_risk`` says.
    ``allow_abstain`` only applies when no ``task_type`` is given. Without ``task_type`` nothing changes.
    """
    _require_family(prefer_frontier_family, "prefer_frontier_family", _FRONTIER_FAMILIES)
    if type(allow_abstain) is not bool:
        raise ValueError(f"allow_abstain must be True or False: got {allow_abstain!r}")
    if task_type is not None and (type(task_type) is not str or task_type not in TASK_TYPES):
        raise ValueError(f"task_type must be None or one of {list(TASK_TYPES)}: got {task_type!r}")
    # A task card names the specialist itself; the keywords are only the fallback when there is no card.
    card_specialist = TASK_TYPE_SPECIALISTS[task_type] if task_type is not None else None
    matches = [] if task_type is not None else _match_specialists(prompt)

    # Lesson I4 explicit disambiguation for security patching vs CVE triage
    lower = (prompt or "").lower()
    if card_specialist is not None:
        spec: SpecialistProfile | None = SPECIALIST_CATALOG[card_specialist]
    elif task_type is not None:
        spec = None  # no local specialist for this type of task
    elif matches:
        top_id = matches[0][0]
        if top_id in ("seclm_reviewer_p0", "seclm_asan_patcher_p0"):
            if any(tok in lower for tok in ("patch", "fix ", "asan", "ubsan", "buffer overflow")):
                top_id = "seclm_asan_patcher_p0"
            else:
                top_id = "seclm_reviewer_p0"
        spec = SPECIALIST_CATALOG[top_id]
    else:
        spec = SPECIALIST_CATALOG["gwaya_gwen_coder"]

    # Abstention comes first: an unmatched prompt names no model, whatever its risk. A task card is never unmatched.
    if allow_abstain and task_type is None and not matches:
        ver_family, _ = pick_cross_family_advisor("local_open_weight")
        decision = RouteDecision(
            execution_tier="local_open_weight",
            primary_model="",
            adapter_id="",
            domain="",
            sub_role="",
            producer_family="",
            verifier_advisor_model="",
            verifier_family=ver_family,
            fusion_mode="abstain",
            max_local_repair_turns=0,
            rationale="Abstained: no specialist keyword matched; no model is called.",
            abstained=True,
        )
    # High-risk strategic conjecture/architecture goes directly to frontier UNLESS local ratio is critically starved
    elif epistemic_risk == "high" or spec is None:
        prod_family = prefer_frontier_family
        prod_model = "claude-ultra" if prod_family == "anthropic" else "gemini-ultra"
        ver_family, ver_model = pick_cross_family_advisor(prod_family)
        decision = RouteDecision(
            execution_tier="frontier_subscription",
            primary_model=prod_model,
            adapter_id=spec.adapter_id if spec is not None else "",
            domain=spec.domain if spec is not None else "",
            sub_role=spec.sub_role if spec is not None else "",
            producer_family=prod_family,
            verifier_advisor_model=ver_model,
            verifier_family=ver_family,
            fusion_mode="frontier_direct",
            max_local_repair_turns=0,
            rationale=(
                "High epistemic risk (strategy/conjecture/manuscript): routed directly to frontier with mandatory cross-family Elenchus advisor."
                if epistemic_risk == "high"
                else f"Task type {task_type} has no local specialist: routed directly to frontier with mandatory cross-family Elenchus advisor."
            ),
        )
    else:
        distinct_domains = {SPECIALIST_CATALOG[aid].domain for aid, _ in matches}
        fusion_mode = "sparse_topk_tsvm" if len(distinct_domains) >= 2 else "single_specialist"
        ver_family, ver_model = pick_cross_family_advisor("local_open_weight")
        decision = RouteDecision(
            execution_tier="local_open_weight",
            primary_model=spec.openrouter_model,
            adapter_id=spec.adapter_id,
            domain=spec.domain,
            sub_role=spec.sub_role,
            producer_family="local_open_weight",
            verifier_advisor_model=ver_model,
            verifier_family=ver_family,
            fusion_mode=fusion_mode,
            max_local_repair_turns=3,
            rationale=(
                f"Local-first maieutics (target >= {int(target_local_ratio * 100)}%) via {spec.adapter_id} "
                f"({spec.openrouter_model}); mode={fusion_mode}; 3-turn oracle repair before frontier escalation."
            ),
        )

    if task_type is not None:
        decision = replace(
            decision,
            rationale=decision.rationale
            + (
                f" Specialist taken from the task card (task_type={task_type}): {spec.adapter_id}."
                if spec is not None
                else f" Task card (task_type={task_type}) names no local specialist."
            ),
        )

    if verification_kind is not None:
        if verification_kind not in VERIFICATION_LEVELS:
            raise ValueError(f"unknown verification_kind: {verification_kind!r}")
        check_review_counts(pending_reviews, max_pending_reviews)
        # A final audit opens no production work, so a full review queue does not hold it back (WP7).
        queued = pending_reviews >= max_pending_reviews and task_type != "final_audit"
        note = f" Verification: {verification_kind} (levels {list(VERIFICATION_LEVELS[verification_kind])})."
        if queued:
            note += (
                f" Queued: {pending_reviews} lots already wait for review (limit {max_pending_reviews});"
                " no new production work is opened."
            )
        decision = replace(
            decision,
            verification_kind=verification_kind,
            verification_levels_required=VERIFICATION_LEVELS[verification_kind],
            escalation_signal="exact_verifier_verdict" if verification_kind == "exact" else "repair_turns",
            queued_for_review_capacity=queued,
            rationale=decision.rationale + note,
        )

    # A queued or abstained task makes no model call, so it is not counted as one.
    if telemetry is not None and not (decision.queued_for_review_capacity or decision.abstained):
        telemetry.record(tier=decision.execution_tier, model=decision.primary_model, domain=decision.domain)
    return decision
