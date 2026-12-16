"""Core 40/60 Maieutics-Elenchus Loop: Local Specialist -> Deterministic Oracle -> 3-Turn Repair -> Frontier Tribunal -> Distillation."""

from __future__ import annotations

from dataclasses import dataclass
import datetime
from pathlib import Path
from typing import Callable, Literal

from agora_control.elenchus_gate import GateResult, check_lean_source, check_python_source, check_rust_source
from agora_control.routing import RouteDecision, RoutingTelemetry, route_task
from agora_control.second_brain.tri_store import DistillationPair, enqueue_distillation_pair


LanguageKind = Literal["lean4", "python", "rust"]
GeneratorFn = Callable[[str, str, int], str]
AdvisorReviewFn = Callable[[str, str, str], tuple[bool, str]]


@dataclass(frozen=True)
class LoopOutcome:
    """Auditable result of one Maieutics-Elenchus cycle."""

    solved: bool
    solved_by_tier: Literal["local_open_weight", "frontier_subscription", "unsolved"]
    turns_used: int
    route: RouteDecision
    final_code: str
    gate_result: GateResult
    advisor_verdict: bool
    advisor_notes: str
    distillation_captured: bool


def _evaluate_candidate(code: str, language: LanguageKind) -> GateResult:
    if language == "lean4":
        findings = check_lean_source(code, filename="<candidate.lean>")
    elif language == "python":
        findings = check_python_source(code, filename="<candidate.py>")
    else:
        findings = check_rust_source(code, filename="<candidate.rs>")
    blocking = [f for f in findings if f.severity == "block"]
    if blocking:
        return GateResult(status="fail", subjects_scanned=1, findings=tuple(findings), penalty_energy=1_000_000.0)
    return GateResult(status="pass", subjects_scanned=1, findings=tuple(findings), penalty_energy=0.0)


def _format_trace(result: GateResult) -> str:
    return "; ".join(f"[{f.code} L{f.line}] {f.message}" for f in result.findings)


def run_maieutics_elenchus_loop(
    *,
    prompt: str,
    language: LanguageKind,
    local_generator: GeneratorFn,
    frontier_generator: GeneratorFn,
    advisor_reviewer: AdvisorReviewFn | None = None,
    epistemic_risk: Literal["low", "medium", "high"] = "medium",
    max_local_turns: int = 3,
    telemetry: RoutingTelemetry | None = None,
    distill_jsonl_path: Path | None = None,
    redis_url: str | None = None,
) -> LoopOutcome:
    """Execute the small-first 2-3 turn verifier repair loop with automatic distillation capture on escalation."""
    route = route_task(prompt, epistemic_risk=epistemic_risk, telemetry=telemetry)
    last_code = ""
    last_trace = ""
    last_gate = GateResult(status="not_run", subjects_scanned=0, findings=(), penalty_energy=1_000_000.0)
    turns_used = 0
    solved_by: Literal["local_open_weight", "frontier_subscription", "unsolved"] = "unsolved"

    # Phase 1: Local Open-Weight Maieutics + Oracle-Guided Repair (HM-S36-01 / $ralph)
    if route.execution_tier == "local_open_weight":
        for turn in range(1, max_local_turns + 1):
            turns_used = turn
            candidate = local_generator(prompt, last_trace, turn)
            gate = _evaluate_candidate(candidate, language)
            last_code = candidate
            last_gate = gate
            if gate.status == "pass":
                solved_by = "local_open_weight"
                break
            last_trace = _format_trace(gate)

    # Phase 2: Frontier Escalation (captures failed local attempt + oracle trace -> verified solution for distillation!)
    distill_captured = False
    failed_local_attempt = last_code if solved_by == "unsolved" else ""
    failed_local_trace = last_trace

    if solved_by == "unsolved":
        turns_used += 1
        if telemetry is not None and route.execution_tier == "local_open_weight":
            telemetry.record(tier="frontier_subscription", model=route.verifier_advisor_model, domain=route.domain, escalated=True)
        frontier_code = frontier_generator(prompt, failed_local_trace, turns_used)
        frontier_gate = _evaluate_candidate(frontier_code, language)
        last_code = frontier_code
        last_gate = frontier_gate
        if frontier_gate.status == "pass":
            solved_by = "frontier_subscription"

    # Phase 3: Independent Cross-Family Elenchus Advisor Audit (Producer != Verifier)
    advisor_ok = True
    advisor_notes = "No external advisor reviewer configured; deterministic gate passed."
    if solved_by != "unsolved" and advisor_reviewer is not None:
        advisor_ok, advisor_notes = advisor_reviewer(prompt, last_code, route.verifier_advisor_model)
        if not advisor_ok:
            solved_by = "unsolved"

    # Phase 4: Capture verified pair into stm:distill:queue (Lesson I4 separated by sub_role)
    if solved_by != "unsolved" and distill_jsonl_path is not None:
        sub_role = "review_dpo" if route.sub_role == "reviewer" else "code_or_proof"
        pair = DistillationPair(
            domain=route.domain,
            sub_role=sub_role,
            user_prompt=prompt,
            assistant_solution=last_code,
            rejected_attempt=failed_local_attempt,
            oracle_trace=failed_local_trace,
            epistemic_tier="B" if last_gate.status == "pass" else "X",
            source_harness=solved_by,
            created_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
        enqueue_distillation_pair(pair, jsonl_path=distill_jsonl_path, redis_url=redis_url)
        distill_captured = True

    return LoopOutcome(
        solved=(solved_by != "unsolved"),
        solved_by_tier=solved_by,
        turns_used=turns_used,
        route=route,
        final_code=last_code,
        gate_result=last_gate,
        advisor_verdict=advisor_ok,
        advisor_notes=advisor_notes,
        distillation_captured=distill_captured,
    )
