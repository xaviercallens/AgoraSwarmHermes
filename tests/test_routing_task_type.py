"""Routing from the task card: `route_task(..., task_type=...)` (ladder follow-up to WP7)."""

from __future__ import annotations

import inspect
import subprocess
import sys

import pytest

from agora_control.ladder import pairing
from agora_control.routing import (
    SPECIALIST_CATALOG,
    TASK_TYPE_SPECIALISTS,
    TASK_TYPES,
    RoutingTelemetry,
    route_task,
)

LOCAL_MAP = {
    "lean_proof": "lean4_prover_p0",
    "code_with_tests": "gwaya_gwen_coder",
    "literature": "wiki_summarizer_local",
    "recompute": "gwaya_gwen_coder",
}
FRONTIER_ONLY = ("specification", "hand_proof", "final_audit")
# A prompt that keywords send to Lean, one to nothing, one to two domains at once.
LEAN_PROMPT = "prove this lemma in Lean 4 with mathlib"
NO_MATCH = "please water the plants tomorrow"
TWO_DOMAINS = "fix the rust cargo build and simulate the hamiltonian with sundials"


def test_signature_defaults_are_pinned():
    params = inspect.signature(route_task).parameters
    assert params["task_type"].default is None
    assert params["task_type"].kind is inspect.Parameter.KEYWORD_ONLY
    assert params["allow_abstain"].default is False  # unchanged


def test_the_task_types_are_shared_not_copied():
    assert pairing.TASK_TYPES is TASK_TYPES
    assert set(TASK_TYPE_SPECIALISTS) == set(TASK_TYPES)
    assert {k: v for k, v in TASK_TYPE_SPECIALISTS.items() if v is not None} == LOCAL_MAP
    assert all(name in SPECIALIST_CATALOG for name in LOCAL_MAP.values())


@pytest.mark.parametrize("first", ["agora_control.routing", "agora_control.ladder.pairing", "agora_control.cli"])
def test_no_import_cycle_whichever_module_comes_first(first):
    code = f"import {first}; import agora_control.routing as r, agora_control.ladder.pairing as p; assert p.TASK_TYPES is r.TASK_TYPES"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize("task_type,adapter", sorted(LOCAL_MAP.items()))
@pytest.mark.parametrize("risk", ["low", "medium"])
def test_local_specialist_comes_from_the_card_not_from_the_prompt(task_type, adapter, risk):
    for prompt in (NO_MATCH, LEAN_PROMPT, TWO_DOMAINS, ""):
        decision = route_task(prompt, epistemic_risk=risk, task_type=task_type)
        spec = SPECIALIST_CATALOG[adapter]
        assert decision.execution_tier == "local_open_weight"
        assert decision.adapter_id == adapter
        assert (decision.domain, decision.sub_role, decision.primary_model) == (spec.domain, spec.sub_role, spec.openrouter_model)
        assert decision.fusion_mode == "single_specialist"  # the keywords of a second domain are not read
        assert decision.max_local_repair_turns == 3
        assert decision.abstained is False
        assert f"task_type={task_type}" in decision.rationale and adapter in decision.rationale
        assert "task card" in decision.rationale


def test_control_without_a_card_the_same_prompts_follow_their_keywords():
    # If the mapping tests above passed only by chance, these would not differ from them.
    assert route_task(LEAN_PROMPT).adapter_id == "lean4_prover_p0"
    assert route_task(NO_MATCH).adapter_id == "gwaya_gwen_coder"
    assert route_task(TWO_DOMAINS).fusion_mode == "sparse_topk_tsvm"
    assert route_task(LEAN_PROMPT, task_type="literature").adapter_id == "wiki_summarizer_local"
    assert "task card" not in route_task(LEAN_PROMPT).rationale


@pytest.mark.parametrize("task_type", sorted(LOCAL_MAP))
def test_high_risk_keeps_the_frontier_branch_and_still_names_the_card_specialist(task_type):
    decision = route_task(NO_MATCH, epistemic_risk="high", task_type=task_type)
    assert decision.execution_tier == "frontier_subscription"
    assert decision.fusion_mode == "frontier_direct"
    assert decision.adapter_id == LOCAL_MAP[task_type]
    assert decision.max_local_repair_turns == 0
    assert "High epistemic risk" in decision.rationale and "task card" in decision.rationale


@pytest.mark.parametrize("risk", ["low", "medium", "high"])
@pytest.mark.parametrize("task_type", FRONTIER_ONLY)
def test_types_without_a_local_specialist_go_straight_to_the_frontier(task_type, risk):
    for prompt in (NO_MATCH, LEAN_PROMPT):
        decision = route_task(prompt, epistemic_risk=risk, task_type=task_type)
        assert decision.execution_tier == "frontier_subscription"
        assert decision.fusion_mode == "frontier_direct"
        assert decision.producer_family == "anthropic" and decision.primary_model == "claude-ultra"
        assert (decision.verifier_family, decision.verifier_advisor_model) == ("google", "gemini-ultra")
        assert (decision.adapter_id, decision.domain, decision.sub_role) == ("", "", "")
        assert decision.max_local_repair_turns == 0
        assert decision.abstained is False
        assert f"task_type={task_type}" in decision.rationale and "no local specialist" in decision.rationale
        assert decision.verifier_family != decision.producer_family


def test_medium_risk_frontier_only_does_not_claim_high_risk():
    assert "High epistemic risk" not in route_task("x", task_type="hand_proof").rationale
    assert "High epistemic risk" in route_task("x", task_type="hand_proof", epistemic_risk="high").rationale


def test_frontier_only_follows_the_preferred_family():
    decision = route_task("x", task_type="specification", prefer_frontier_family="google")
    assert (decision.primary_model, decision.verifier_family, decision.verifier_advisor_model) == ("gemini-ultra", "anthropic", "claude-ultra")


def test_frontier_only_is_counted_as_a_frontier_call():
    telemetry = RoutingTelemetry()
    route_task("x", task_type="final_audit", telemetry=telemetry)
    route_task("x", task_type="lean_proof", telemetry=telemetry)
    assert (telemetry.frontier_calls, telemetry.local_calls) == (1, 1)
    assert telemetry.history[0]["domain"] == ""


@pytest.mark.parametrize("task_type", TASK_TYPES)
def test_a_card_is_never_unmatched_so_abstention_does_not_apply(task_type):
    decision = route_task(NO_MATCH, allow_abstain=True, task_type=task_type)
    assert decision.abstained is False and decision.fusion_mode != "abstain"
    assert decision.rationale.count("Abstained") == 0
    # Control: the same prompt abstains without a card.
    assert route_task(NO_MATCH, allow_abstain=True).abstained is True
    assert route_task(NO_MATCH, allow_abstain=True, task_type=None).abstained is True


@pytest.mark.parametrize("bad", ["", " lean_proof", "Lean_Proof", "lean-proof", "unknown", "lean_proof\n", 3, 1.5, True, b"lean_proof", ["lean_proof"], ("lean_proof",), {"lean_proof"}, {}])
def test_unknown_task_type_is_refused_whatever_the_other_arguments(bad):
    with pytest.raises(ValueError, match="task_type"):
        route_task(LEAN_PROMPT, task_type=bad)
    with pytest.raises(ValueError, match="task_type"):
        route_task(NO_MATCH, task_type=bad, allow_abstain=True, epistemic_risk="high")


def test_a_string_subclass_is_not_a_task_type():
    class Name(str):
        pass

    with pytest.raises(ValueError, match="task_type"):
        route_task("x", task_type=Name("lean_proof"))


@pytest.mark.parametrize(
    "prompt",
    [LEAN_PROMPT, NO_MATCH, TWO_DOMAINS, "", "audit this CVE and patch the buffer overflow", "fix the asan report", "write a python script", "summarize the wiki"],
)
@pytest.mark.parametrize("kwargs", [
    {},
    {"epistemic_risk": "high"},
    {"epistemic_risk": "low"},
    {"allow_abstain": True},
    {"allow_abstain": True, "epistemic_risk": "high"},
    {"prefer_frontier_family": "google", "epistemic_risk": "high"},
    {"verification_kind": "exact"},
    {"verification_kind": "review", "pending_reviews": 2},
    {"verification_kind": "human", "allow_abstain": True},
])
def test_default_is_byte_for_byte_the_behaviour_without_the_argument(prompt, kwargs):
    without = route_task(prompt, **kwargs)
    assert route_task(prompt, task_type=None, **kwargs) == without
    assert repr(route_task(prompt, task_type=None, **kwargs)) == repr(without)
    assert "task card" not in without.rationale


def test_abstaining_and_high_risk_defaults_are_the_known_ones():
    assert route_task(NO_MATCH, allow_abstain=True, task_type=None).fusion_mode == "abstain"
    high = route_task(NO_MATCH, epistemic_risk="high", task_type=None)
    assert (high.fusion_mode, high.adapter_id) == ("frontier_direct", "gwaya_gwen_coder")


def test_the_card_composes_with_a_verification_kind_and_a_full_queue():
    telemetry = RoutingTelemetry()
    decision = route_task("x", task_type="lean_proof", verification_kind="exact", telemetry=telemetry)
    assert decision.verification_levels_required == (1,)
    assert decision.escalation_signal == "exact_verifier_verdict"
    assert decision.adapter_id == "lean4_prover_p0"
    assert decision.rationale.index("task card") < decision.rationale.index("Verification: exact")
    assert telemetry.total_calls == 1
    queued = route_task("x", task_type="specification", verification_kind="review", pending_reviews=2, telemetry=telemetry)
    assert queued.queued_for_review_capacity is True
    assert telemetry.total_calls == 1  # a queued task makes no call


def test_a_bad_verification_kind_is_still_refused_with_a_card():
    with pytest.raises(ValueError, match="verification_kind"):
        route_task("x", task_type="lean_proof", verification_kind="vote")
