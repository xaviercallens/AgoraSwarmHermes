"""Abstention of the router (ladder plan, WP7)."""

from __future__ import annotations

import pytest

from agora_control.routing import RoutingTelemetry, route_task

NO_MATCH = "please water the plants tomorrow"
MATCH = "prove this lemma in Lean 4"


def test_abstains_without_match_and_counts_nothing():
    telemetry = RoutingTelemetry()
    decision = route_task(NO_MATCH, allow_abstain=True, telemetry=telemetry)
    assert decision.abstained is True
    assert decision.primary_model == ""
    assert decision.fusion_mode == "abstain"
    assert (decision.adapter_id, decision.domain, decision.sub_role) == ("", "", "")
    assert (decision.producer_family, decision.verifier_advisor_model) == ("", "")
    assert decision.max_local_repair_turns == 0
    assert (decision.execution_tier, decision.verifier_family) == ("local_open_weight", "anthropic")
    assert telemetry.total_calls == 0
    assert telemetry.history == []


def test_empty_prompt_abstains():
    assert route_task("", allow_abstain=True).abstained is True


def test_default_still_goes_to_coder_and_is_counted():
    telemetry = RoutingTelemetry()
    decision = route_task(NO_MATCH, telemetry=telemetry)
    assert decision.abstained is False
    assert decision.adapter_id == "gwaya_gwen_coder"
    assert telemetry.total_calls == 1


def test_match_is_unchanged_by_the_flag():
    telemetry = RoutingTelemetry()
    with_flag = route_task(MATCH, allow_abstain=True, telemetry=telemetry)
    assert with_flag == route_task(MATCH)
    assert with_flag.abstained is False
    assert telemetry.total_calls == 1


def test_high_risk_without_match_abstains():
    telemetry = RoutingTelemetry()
    decision = route_task(NO_MATCH, epistemic_risk="high", allow_abstain=True, telemetry=telemetry)
    assert decision.abstained is True
    assert decision.primary_model == ""
    assert telemetry.total_calls == 0


@pytest.mark.parametrize("prompt,allow", [(MATCH, True), (NO_MATCH, False)])
def test_high_risk_still_goes_to_the_frontier(prompt, allow):
    telemetry = RoutingTelemetry()
    decision = route_task(prompt, epistemic_risk="high", allow_abstain=allow, telemetry=telemetry)
    assert decision.abstained is False
    assert decision.primary_model == "claude-ultra"
    assert telemetry.total_calls == 1


def test_abstention_keeps_the_verification_levels():
    decision = route_task(NO_MATCH, allow_abstain=True, verification_kind="human")
    assert decision.abstained is True
    assert decision.verification_levels_required == (3, 4)


@pytest.mark.parametrize("kwargs", [{"verification_kind": "vote"}, {"verification_kind": "exact", "pending_reviews": -1}])
def test_abstention_does_not_bypass_refusals(kwargs):
    with pytest.raises(ValueError):
        route_task(NO_MATCH, allow_abstain=True, **kwargs)


@pytest.mark.parametrize("name", ["pending_reviews", "max_pending_reviews"])
@pytest.mark.parametrize("value", [-1, float("nan"), float("inf"), 1.5, True, None, "5"])
def test_route_task_refuses_bad_counts(name, value):
    with pytest.raises(ValueError, match=">= 0"):
        route_task(MATCH, verification_kind="review", **{name: value})


def test_allow_abstain_is_keyword_only():
    with pytest.raises(TypeError):
        route_task(NO_MATCH, True)  # type: ignore[misc]
