"""WP7: producer and verifier pairing."""

from __future__ import annotations

import dataclasses

import pytest

from agora_control.ladder import pairing
from agora_control.ladder.pairing import TaskCard, check_families, plan_pair


def card(task_type="specification", verification_kind="review", repo="demo", review_dir="reviews/lot1"):
    return TaskCard(task_type, verification_kind, repo, review_dir)


LEAN = ("tactic_battery", "local_prover", "agy", "claude")
CODE = ("local_coder", "agy", "claude")

# (task_type, verification_kind) -> (producers, verifier, family); every other combination is refused.
ROUTES = {
    ("lean_proof", "exact"): (LEAN, "exact_oracle", "exact_checker"),
    ("code_with_tests", "exact"): (CODE, "exact_oracle", "exact_checker"),
}
for _kind in ("review", "human"):
    ROUTES[("specification", _kind)] = (("claude",), "agy", "google")
    ROUTES[("hand_proof", _kind)] = (("claude",), "agy", "google")
for _kind in ("recompute", "review", "human"):
    ROUTES[("recompute", _kind)] = (("agy",), "claude", "anthropic")
    ROUTES[("literature", _kind)] = (("agy",), "claude", "anthropic")
for _kind in ("review", "human"):
    ROUTES[("final_audit", _kind)] = ((), "agy", "google")


@pytest.mark.parametrize("kind", ["exact", "recompute", "review", "human"])
@pytest.mark.parametrize("task_type", pairing.TASK_TYPES)
def test_full_matrix(task_type, kind):
    audit = "anthropic" if task_type == "final_audit" else None
    if (task_type, kind) not in ROUTES:
        with pytest.raises(ValueError):
            plan_pair(card(task_type, kind), 0, producer_family_for_audit=audit)
        return
    decision = plan_pair(card(task_type, kind), 0, producer_family_for_audit=audit)
    assert (decision.producers, decision.verifier, decision.verifier_family) == ROUTES[(task_type, kind)]
    level3 = kind in ("review", "human")
    assert decision.blind_pack_required is level3
    assert decision.canary_required is level3
    assert decision.human_review_after is (kind == "human")
    expected_signal = "exact_verifier_verdict" if kind == "exact" else "verifier_disagreement"
    assert decision.escalation_signal == expected_signal
    assert decision.review_dir == "reviews/lot1"
    assert decision.queued is False
    assert decision.reason


@pytest.mark.parametrize("family,verifier", [("anthropic", "agy"), ("google", "claude")])
def test_final_audit_takes_the_opposite_family(family, verifier):
    decision = plan_pair(card("final_audit"), 0, producer_family_for_audit=family)
    assert decision.verifier == verifier
    assert decision.verifier_family != family


@pytest.mark.parametrize("family", [None, "", "local_open_weight", "claude", "Anthropic"])
def test_final_audit_refuses_missing_or_unknown_family(family):
    with pytest.raises(ValueError, match="producer family"):
        plan_pair(card("final_audit"), 0, producer_family_for_audit=family)


@pytest.mark.parametrize("family", ["google", "anthropic", "", "local_open_weight"])
def test_audit_family_refused_on_other_tasks(family):
    with pytest.raises(ValueError, match="only for final_audit"):
        plan_pair(card(), 0, producer_family_for_audit=family)


@pytest.mark.parametrize("family", [["google"], 5])
def test_final_audit_refuses_non_string_family(family):
    with pytest.raises(ValueError, match="producer family"):
        plan_pair(card("final_audit"), 0, producer_family_for_audit=family)


@pytest.mark.parametrize("name", ["task_type", "verification_kind", "repo", "review_dir"])
@pytest.mark.parametrize("value", [None, "", "  ", 5, ["exact"], {}])
def test_refuses_missing_or_non_string_card_field(name, value):
    with pytest.raises(ValueError, match=f"{name} is required"):
        plan_pair(dataclasses.replace(card(), **{name: value}), 0)


def test_agent_family_table():
    assert pairing.AGENT_FAMILIES == {
        "tactic_battery": "deterministic_tactics",
        "local_prover": "local_open_weight",
        "local_coder": "local_open_weight",
        "agy": "google",
        "claude": "anthropic",
        "exact_oracle": "exact_checker",
    }


def test_final_audit_checks_the_audited_family(monkeypatch):
    monkeypatch.setitem(pairing.AUDIT_REVIEWERS, "anthropic", "claude")
    with pytest.raises(ValueError, match="share"):
        plan_pair(card("final_audit"), 0, producer_family_for_audit="anthropic")


@pytest.mark.parametrize("kind", ["vote", "Exact"])
def test_refuses_unknown_kind(kind):
    with pytest.raises(ValueError, match="verification_kind"):
        plan_pair(card(verification_kind=kind), 0)


def test_refuses_unknown_task_type():
    with pytest.raises(ValueError, match="task_type"):
        plan_pair(card(task_type="poetry"), 0)


@pytest.mark.parametrize("repo", [" demo", "demo ", "../x", "a\\..\\x", "a\nb", "a\u200bb"])
def test_refuses_bad_repo(repo):
    with pytest.raises(ValueError, match="repo"):
        plan_pair(card(repo=repo), 0)


@pytest.mark.parametrize(
    "review_dir",
    [".", "/abs", "a/../b", "..\\x", "C:\\x", "a/b:c", " /abs", " ../x", "a/.. /b", "a /b", "~/x"]
    + [".git", "a/.GIT", "-rf", "a/-x", "a\0b", "a\nb", "a\u200bb"],
)
def test_refuses_bad_review_dir(review_dir):
    with pytest.raises(ValueError, match="review_dir"):
        plan_pair(card(review_dir=review_dir), 0)


def test_returns_the_normalised_review_dir():
    assert plan_pair(card(review_dir="reviews\\lot1//"), 0).review_dir == "reviews/lot1"
    assert plan_pair(card(repo="owner/name"), 0).review_dir == "reviews/lot1"


BAD_COUNTS = [-1, float("nan"), float("inf"), 1.5, True, None, "5"]


@pytest.mark.parametrize("pending,limit", [(bad, 2) for bad in BAD_COUNTS] + [(5, bad) for bad in BAD_COUNTS])
def test_refuses_bad_counts(pending, limit):
    with pytest.raises(ValueError, match=">= 0"):
        plan_pair(card(), pending, limit)


def test_queue_limit():
    below = plan_pair(card(), 1)
    assert not below.queued and below.producers == ("claude",)
    for task_type, kind in (("specification", "review"), ("lean_proof", "exact")):
        full = plan_pair(card(task_type, kind), 2)
        assert full.queued and full.producers == ()
        assert "Queued" in full.reason
    assert plan_pair(card(), 0, max_pending_reviews=0).queued


def test_full_queue_does_not_hide_a_bad_card():
    with pytest.raises(ValueError):
        plan_pair(card(task_type="poetry"), 99)


def test_check_families_rejects_shared_family_anywhere_in_cascade():
    check_families(("claude",), "google")
    with pytest.raises(ValueError, match="share"):
        check_families(("local_coder", "agy"), "google")
    with pytest.raises(ValueError, match="share"):
        check_families((), "google", "google")
    with pytest.raises(ValueError, match="unknown producer"):
        check_families(("nobody",), "google")


def test_plan_pair_checks_families_before_answering(monkeypatch):
    monkeypatch.setitem(pairing.REVIEW_PAIRS, "specification", ("claude", "claude"))
    with pytest.raises(ValueError, match="share"):
        plan_pair(card(), 0)


@pytest.mark.parametrize("value", [card(), plan_pair(card(), 0)])
def test_records_are_frozen(value):
    with pytest.raises(dataclasses.FrozenInstanceError):
        value.review_dir = "elsewhere"
