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


# ---------------------------------------------------------------- exact family names and a real bool (D2, D8)

from agora_control.routing import pick_cross_family_advisor  # noqa: E402

WRONG_FAMILIES = ["Anthropic", "claude", "GOOGLE", " google", "google\n", "gemini", "", "local_open_weight", None, 1, b"google", ["google"]]


@pytest.mark.parametrize("family", WRONG_FAMILIES)
@pytest.mark.parametrize("risk", ["low", "medium", "high"])
def test_prefer_frontier_family_must_be_exact_at_every_risk_level(family, risk):
    telemetry = RoutingTelemetry()
    with pytest.raises(ValueError, match="prefer_frontier_family"):
        route_task(MATCH, epistemic_risk=risk, prefer_frontier_family=family, telemetry=telemetry)
    assert telemetry.total_calls == 0  # nothing is counted for a refused call


@pytest.mark.parametrize(
    ("family", "model", "verifier"),
    [("anthropic", "claude-ultra", "google"), ("google", "gemini-ultra", "anthropic")],
)
def test_a_valid_frontier_family_keeps_its_route_and_its_opposite_verifier(family, model, verifier):
    decision = route_task(MATCH, epistemic_risk="high", prefer_frontier_family=family)
    assert (decision.primary_model, decision.producer_family, decision.verifier_family) == (model, family, verifier)


@pytest.mark.parametrize("family", ["Anthropic", "claude", "GOOGLE", "", " anthropic", None, 1, ("google",)])
def test_the_advisor_is_picked_only_for_an_exact_family(family):
    with pytest.raises(ValueError, match="producer_family"):
        pick_cross_family_advisor(family)


def test_the_advisor_keeps_its_three_accepted_families():
    assert pick_cross_family_advisor("anthropic") == ("google", "gemini-ultra")
    assert pick_cross_family_advisor("google") == ("anthropic", "claude-ultra")
    assert pick_cross_family_advisor("local_open_weight") == ("anthropic", "claude-ultra")


@pytest.mark.parametrize("value", [1, 0, "True", "yes", None, [], 1.0, (True,)])
def test_allow_abstain_must_be_a_real_bool(value):
    telemetry = RoutingTelemetry()
    with pytest.raises(ValueError, match="allow_abstain"):
        route_task(NO_MATCH, allow_abstain=value, telemetry=telemetry)
    assert telemetry.total_calls == 0


def test_allow_abstain_true_and_false_keep_their_behaviour():
    assert route_task(NO_MATCH, allow_abstain=True).abstained is True
    assert route_task(NO_MATCH, allow_abstain=False).abstained is False
