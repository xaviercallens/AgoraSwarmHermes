"""WP7: producer and verifier pairing."""

from __future__ import annotations

import dataclasses
import inspect
from pathlib import Path

import pytest

from agora_control.ladder import pairing
from agora_control.ladder.pairing import TaskCard, check_families, check_review_dir, plan_pair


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


# ---------------------------------------------------------------- repository name, final audit in a full queue, wrong types

@pytest.mark.parametrize(
    "repo",
    ["/abs/path", "/", "-rf", "-x/name", "owner/-name", "owner/name/extra", "./demo", "owner/.", "a b", "a\tb", "a\0b", "é/x", "a//b", "a/", "/a"],
)
def test_refuses_a_repo_that_is_a_path_or_an_option(repo):
    with pytest.raises(ValueError, match="repo"):
        plan_pair(card(repo=repo), 0)


@pytest.mark.parametrize("repo", ["demo", "owner/name", "a.b_c-d/e.f", "x", "a-b"])
def test_accepts_a_plain_repository_name(repo):  # control of the repository rule
    assert plan_pair(card(repo=repo), 0).verifier == "agy"


def test_pairing_and_review_capacity_share_one_repository_rule():
    from agora_control.ladder import review_capacity

    for repo in ("/abs", "-x", "owner/-x", "a/../b", "owner/name", "demo"):
        try:
            review_capacity.pending([], repo)
            capacity_accepts = True
        except ValueError:
            capacity_accepts = False
        try:
            plan_pair(card(repo=repo), 0)
            pairing_accepts = True
        except ValueError:
            pairing_accepts = False
        assert capacity_accepts == pairing_accepts, repo


@pytest.mark.parametrize("audited,verifier", [("anthropic", "agy"), ("google", "claude")])
@pytest.mark.parametrize("kind", ["review", "human"])
@pytest.mark.parametrize("pending", [2, 3, 99])
def test_final_audit_is_not_queued_when_the_review_queue_is_full(audited, verifier, kind, pending):
    full = plan_pair(card("final_audit", kind), pending, producer_family_for_audit=audited)
    assert full.queued is False and full.verifier == verifier and full.producers == ()
    assert "Queued" not in full.reason and "queue" not in full.reason.lower()
    empty = plan_pair(card("final_audit", kind), 0, producer_family_for_audit=audited)
    assert empty.queued is False and empty.reason == full.reason


def test_final_audit_in_a_queue_with_no_room_is_not_queued_and_still_checks_the_counts():
    assert plan_pair(card("final_audit", "review"), 0, max_pending_reviews=0, producer_family_for_audit="anthropic").queued is False
    with pytest.raises(ValueError, match=">= 0"):
        plan_pair(card("final_audit", "review"), -1, producer_family_for_audit="anthropic")


def test_every_other_task_is_still_queued_when_the_queue_is_full():  # control of the final-audit exception
    for task_type, kind in (("specification", "review"), ("hand_proof", "human"), ("recompute", "recompute"),
                            ("literature", "review"), ("lean_proof", "exact"), ("code_with_tests", "exact")):
        assert plan_pair(card(task_type, kind), 2).queued is True, task_type


@pytest.mark.parametrize("wrong", [None, 5, "card", ("specification", "review", "demo", "reviews/lot1"), {"task_type": "x"}, object()])
def test_a_card_that_is_not_a_task_card_is_refused_with_value_error(wrong):
    with pytest.raises(ValueError, match="TaskCard"):
        plan_pair(wrong, 0)


def test_a_task_card_subclass_is_still_accepted():  # control of the type check
    class Mine(TaskCard):
        pass

    assert plan_pair(Mine("specification", "review", "demo", "reviews/lot1"), 0).verifier == "agy"


@pytest.mark.parametrize("producers", ["", {}, set(), b""])
def test_check_families_refuses_an_empty_non_sequence(producers):
    """R6: '' was read as an empty cascade."""
    with pytest.raises(ValueError, match="tuple or a list"):
        check_families(producers, "google")
    check_families((), "google")  # control: an empty tuple or list is an empty cascade
    check_families([], "google")


@pytest.mark.parametrize("family", [None, 5, b"google", ["google"], object()])
def test_check_families_refuses_a_verifier_family_that_is_not_a_string(family):
    """R6: None never shares a family, so the check passed silently."""
    with pytest.raises(ValueError, match="verifier_family"):
        check_families(("claude",), family)
    with pytest.raises(ValueError, match="verifier_family"):
        check_families((), family, "google")
    check_families(("claude",), "google")  # control


def test_plan_pair_default_queue_limit_is_pinned():
    """The plan (WP7): two lots waiting for review close the production queue."""
    assert inspect.signature(plan_pair).parameters["max_pending_reviews"].default == 2


@pytest.mark.parametrize("producers", [None, 5, object(), [["claude"]], [{"a": 1}], [["agy"], "claude"], [None], [5]])
def test_check_families_refuses_wrong_typed_producers_with_value_error(producers):
    with pytest.raises(ValueError):
        check_families(producers, "google")
    check_families(["claude"], "google")  # control: a list of names is as good as a tuple


@pytest.mark.parametrize("value", ["reviews/\u2800", "reviews/a\u3164b", "\u3164", None, 3, Path("reviews"), b"reviews", ["reviews"]])
def test_check_review_dir_refuses_fillers_and_non_strings_with_value_error(value):
    with pytest.raises(ValueError, match="review_dir"):
        check_review_dir(value)
    assert check_review_dir("reviews//t1/") == "reviews/t1"
