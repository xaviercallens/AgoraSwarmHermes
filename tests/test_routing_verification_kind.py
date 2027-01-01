"""Tests for the verification-kind field of the router (proposal of 2026-12-30)."""

from __future__ import annotations

import pytest

from agora_control.routing import RoutingTelemetry, route_task


def test_default_call_is_unchanged() -> None:
    dec = route_task("Write a python cli that parses json")
    assert dec.verification_kind == "unspecified"
    assert dec.verification_levels_required == ()
    assert dec.escalation_signal == "repair_turns"
    assert dec.queued_for_review_capacity is False
    assert "Verification:" not in dec.rationale


@pytest.mark.parametrize(
    ("kind", "levels", "signal"),
    [
        ("exact", (1,), "exact_verifier_verdict"),
        ("recompute", (2,), "repair_turns"),
        ("review", (3,), "repair_turns"),
        ("human", (3, 4), "repair_turns"),
    ],
)
def test_verification_kind_sets_levels_and_signal(kind: str, levels: tuple[int, ...], signal: str) -> None:
    dec = route_task("Prove this lean4 lemma about nat", verification_kind=kind)  # type: ignore[arg-type]
    assert dec.verification_kind == kind
    assert dec.verification_levels_required == levels
    assert dec.escalation_signal == signal
    assert dec.queued_for_review_capacity is False
    # Producer != Verifier is untouched by the new field.
    assert dec.producer_family != dec.verifier_family


def test_unknown_verification_kind_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown verification_kind"):
        route_task("anything", verification_kind="vote")  # type: ignore[arg-type]


def test_negative_counts_are_refused() -> None:
    with pytest.raises(ValueError, match=">= 0"):
        route_task("anything", verification_kind="review", pending_reviews=-1)


def test_review_capacity_queues_and_is_not_counted_as_a_call() -> None:
    tel = RoutingTelemetry()
    below = route_task("python script", verification_kind="review", pending_reviews=1, telemetry=tel)
    assert below.queued_for_review_capacity is False
    assert tel.total_calls == 1

    at_limit = route_task("python script", verification_kind="review", pending_reviews=2, telemetry=tel)
    assert at_limit.queued_for_review_capacity is True
    assert "Queued" in at_limit.rationale
    assert tel.total_calls == 1  # the queued task made no call

    custom = route_task("python script", verification_kind="review", pending_reviews=2, max_pending_reviews=5)
    assert custom.queued_for_review_capacity is False


def test_pending_reviews_ignored_without_verification_kind() -> None:
    # Negative control: the capacity rule only applies to tasks that declare how they are verified.
    dec = route_task("python script", pending_reviews=99)
    assert dec.queued_for_review_capacity is False


def test_accepted_ratio_counts_verdicts_not_calls() -> None:
    tel = RoutingTelemetry()
    assert tel.accepted_local_ratio == 0.0
    assert not tel.meets_accepted_target()

    # Ten local calls, one accepted; two frontier calls, both accepted.
    for _ in range(10):
        tel.record(tier="local_open_weight", model="m", domain="d")
    for _ in range(2):
        tel.record(tier="frontier_subscription", model="f", domain="d")
    tel.record_outcome(tier="local_open_weight", accepted=True)
    for _ in range(9):
        tel.record_outcome(tier="local_open_weight", accepted=False)
    for _ in range(2):
        tel.record_outcome(tier="frontier_subscription", accepted=True)

    assert tel.meets_target()  # 10 of 12 calls are local
    assert tel.accepted_total == 3
    assert tel.accepted_local_ratio == pytest.approx(1 / 3)
    assert not tel.meets_accepted_target()  # but only 1 of 3 accepted results is local
    assert tel.rejected_local == 9 and tel.rejected_frontier == 0

    tel.record_outcome(tier="frontier_subscription", accepted=False)
    assert tel.rejected_frontier == 1
    tel.record_outcome(tier="local_open_weight", accepted=True)
    assert tel.meets_accepted_target()  # 2 of 4


@pytest.mark.parametrize("pending, limit", [(2, 2), (9, 2), (0, 0)])
def test_a_final_audit_is_never_queued_and_other_types_still_are(pending, limit):
    telemetry = RoutingTelemetry()
    args = {"verification_kind": "review", "pending_reviews": pending, "max_pending_reviews": limit}
    audit = route_task("audit the lot", task_type="final_audit", telemetry=telemetry, **args)
    assert audit.queued_for_review_capacity is False and "Queued" not in audit.rationale
    assert telemetry.total_calls == 1  # not queued, so its call is counted
    for task_type in ("literature", "specification", None):
        assert route_task("write it", task_type=task_type, **args).queued_for_review_capacity is True


@pytest.mark.parametrize("pending, limit", [(-1, 2), (True, 2), (0, -1), (1.5, 2)])
def test_a_final_audit_still_has_its_counts_checked(pending, limit):
    with pytest.raises(ValueError):
        route_task("x", task_type="final_audit", verification_kind="review", pending_reviews=pending, max_pending_reviews=limit)
