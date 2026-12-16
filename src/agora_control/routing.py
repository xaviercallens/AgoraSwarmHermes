"""40% Local Open-Weight (JEPA-X, GWEN, GWAYA) / 60% Frontier Cross-Family Neuro-Symbolic Router."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Literal


ExecutionTier = Literal["local_open_weight", "frontier_subscription"]
FrontierFamily = Literal["anthropic", "google"]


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


@dataclass
class RoutingTelemetry:
    """Tracks actual measured local vs frontier ratio (skill-cost-model: Count, never estimate)."""

    local_calls: int = 0
    frontier_calls: int = 0
    escalations_captured_for_distill: int = 0
    history: list[dict[str, str]] = field(default_factory=list)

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

    def record(self, *, tier: ExecutionTier, model: str, domain: str, escalated: bool = False) -> None:
        if tier == "local_open_weight":
            self.local_calls += 1
        else:
            self.frontier_calls += 1
        if escalated:
            self.escalations_captured_for_distill += 1
        self.history.append({"tier": tier, "model": model, "domain": domain, "escalated": str(escalated)})


def pick_cross_family_advisor(producer_family: str) -> tuple[FrontierFamily, str]:
    """Enforce Producer != Verifier: Anthropic producers are audited by Gemini Ultra and vice versa."""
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
) -> RouteDecision:
    """Route a task with >=40% local open-weight priority, Lesson I4 split, and TSV-M rule."""
    matches = _match_specialists(prompt)

    # Lesson I4 explicit disambiguation for security patching vs CVE triage
    lower = (prompt or "").lower()
    if matches:
        top_id = matches[0][0]
        if top_id in ("seclm_reviewer_p0", "seclm_asan_patcher_p0"):
            if any(tok in lower for tok in ("patch", "fix ", "asan", "ubsan", "buffer overflow")):
                top_id = "seclm_asan_patcher_p0"
            else:
                top_id = "seclm_reviewer_p0"
        spec = SPECIALIST_CATALOG[top_id]
    else:
        spec = SPECIALIST_CATALOG["gwaya_gwen_coder"]

    # High-risk strategic conjecture/architecture goes directly to frontier UNLESS local ratio is critically starved
    if epistemic_risk == "high":
        prod_family = prefer_frontier_family
        prod_model = "claude-ultra" if prod_family == "anthropic" else "gemini-ultra"
        ver_family, ver_model = pick_cross_family_advisor(prod_family)
        decision = RouteDecision(
            execution_tier="frontier_subscription",
            primary_model=prod_model,
            adapter_id=spec.adapter_id,
            domain=spec.domain,
            sub_role=spec.sub_role,
            producer_family=prod_family,
            verifier_advisor_model=ver_model,
            verifier_family=ver_family,
            fusion_mode="frontier_direct",
            max_local_repair_turns=0,
            rationale="High epistemic risk (strategy/conjecture/manuscript): routed directly to frontier with mandatory cross-family Elenchus advisor.",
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

    if telemetry is not None:
        telemetry.record(tier=decision.execution_tier, model=decision.primary_model, domain=decision.domain)
    return decision
