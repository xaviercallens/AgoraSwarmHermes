"""WP7: pick the producer cascade and the verifier of a task (ladder plan, section WP7).

The producer and the verifier are never of the same family. When an exact oracle exists, the
oracle is the only verifier and no judge model can accept a result. Nothing here calls a model
and nothing here sets an epistemic tier. In doubt, the input is refused.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath

from agora_control.ladder._validate import require_repo, require_text
from agora_control.routing import DEFAULT_MAX_PENDING_REVIEWS, VERIFICATION_LEVELS, check_review_counts

# Defined in routing, which this module imports (the reverse would be an import cycle); re-exported here.
from agora_control.routing import TASK_TYPES as TASK_TYPES

# Family of every producer and verifier this module can name.
AGENT_FAMILIES: dict[str, str] = {
    "tactic_battery": "deterministic_tactics",
    "local_prover": "local_open_weight",
    "local_coder": "local_open_weight",
    "agy": "google",
    "claude": "anthropic",
    "exact_oracle": "exact_checker",
}

# Cheapest first.
EXACT_CASCADES: dict[str, tuple[str, ...]] = {
    "lean_proof": ("tactic_battery", "local_prover", "agy", "claude"),
    "code_with_tests": ("local_coder", "agy", "claude"),
}

# Without an exact oracle: (producer, reviewer).
REVIEW_PAIRS: dict[str, tuple[str, str]] = {
    "specification": ("claude", "agy"),
    "hand_proof": ("claude", "agy"),
    "recompute": ("agy", "claude"),
    "literature": ("agy", "claude"),
}

# Their verifier re-reads the work (level 3, blind pack and canary), so "recompute" is refused: it would
# drop both. "literature" keeps it: the verifier checks citations, which is a recomputation.
REREAD_TASKS: tuple[str, ...] = ("specification", "hand_proof", "final_audit")

# The only producer families a final audit accepts, with the reviewer of the opposite family.
AUDIT_REVIEWERS: dict[str, str] = {"anthropic": "agy", "google": "claude"}


@dataclass(frozen=True)
class TaskCard:
    """What is known about a task before anyone works on it."""

    task_type: str
    verification_kind: str
    repo: str
    review_dir: str


@dataclass(frozen=True)
class PairDecision:
    """Who produces, who verifies, and under which review rules."""

    producers: tuple[str, ...]
    escalation_signal: str
    verifier: str
    verifier_family: str
    review_dir: str
    blind_pack_required: bool
    canary_required: bool
    queued: bool
    reason: str
    # A human specialist looks after the cross-family reviewer, never instead of it.
    human_review_after: bool = False


def check_families(producers: tuple[str, ...], verifier_family: str, audited_family: str | None = None) -> None:
    """Refuse a pairing where any producer (or the audited author) shares the verifier's family."""
    try:
        agents = list(producers)
    except TypeError:
        raise ValueError(f"producers must be a sequence of agent names: got {producers!r}") from None
    if not agents and not isinstance(producers, (tuple, list)):  # '' and {} are not 'no producer'
        raise ValueError(f"producers must be a tuple or a list when empty: got {producers!r}")
    if not isinstance(verifier_family, str):
        raise ValueError(f"verifier_family must be a string: got {verifier_family!r}")
    families = []
    for agent in agents:
        if not isinstance(agent, str) or agent not in AGENT_FAMILIES:
            raise ValueError(f"unknown producer: {agent!r}")
        families.append(AGENT_FAMILIES[agent])
    if audited_family is not None:
        families.append(audited_family)
    if verifier_family in families:
        raise ValueError(f"producer and verifier share the family {verifier_family!r}")


def check_review_dir(directory: str) -> str:
    """Return the normalised POSIX form of a directory inside the repository, or refuse."""
    text = require_text(directory, "review_dir")  # a non-string or a hidden or filler character: ValueError
    path = PurePosixPath(text.replace("\\", "/"))
    bad_part = any(
        part != part.strip()
        or not part.isprintable()
        or ":" in part
        or part.startswith(("~", "-"))
        or part == ".."
        or part.lower() == ".git"
        for part in path.parts
    )
    if path.is_absolute() or not path.parts or bad_part:
        raise ValueError(f"review_dir must be a relative directory inside the repository: {directory!r}")
    return path.as_posix()


_check_review_dir = check_review_dir  # the former private name


def _check_card(card: TaskCard) -> str:
    """Refuse a bad card; return the normalised review directory."""
    if not isinstance(card, TaskCard):
        raise ValueError(f"card must be a TaskCard: got {type(card).__name__}")
    for name in ("task_type", "verification_kind", "repo", "review_dir"):
        value = getattr(card, name)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} is required and must be a string: got {value!r}")
    if card.verification_kind not in VERIFICATION_LEVELS:
        raise ValueError(f"unknown verification_kind: {card.verification_kind!r}")
    if card.task_type not in TASK_TYPES:
        raise ValueError(f"unknown task_type: {card.task_type!r}")
    exact = card.verification_kind == "exact"
    if exact != (card.task_type in EXACT_CASCADES):
        raise ValueError(f"no route for task_type {card.task_type!r} with verification_kind {card.verification_kind!r}")
    if card.verification_kind == "recompute" and card.task_type in REREAD_TASKS:
        raise ValueError(f"{card.task_type} is re-read, not recomputed: verification_kind must be 'review' or 'human'")
    require_repo(card.repo, "repo")  # the rule of review_capacity: name or owner/name, never a path
    return _check_review_dir(card.review_dir)


def plan_pair(
    card: TaskCard,
    pending_reviews: int,
    max_pending_reviews: int = DEFAULT_MAX_PENDING_REVIEWS,
    producer_family_for_audit: str | None = None,
) -> PairDecision:
    """Return the producer cascade and the verifier of a task, or refuse with ValueError."""
    review_dir = _check_card(card)
    check_review_counts(pending_reviews, max_pending_reviews)

    audited_family: str | None = None
    producers: tuple[str, ...] = ()
    signal = "verifier_disagreement"
    if card.task_type == "final_audit":
        if not isinstance(producer_family_for_audit, str) or producer_family_for_audit not in AUDIT_REVIEWERS:
            raise ValueError(
                f"final_audit needs the producer family, one of {sorted(AUDIT_REVIEWERS)}: "
                f"got {producer_family_for_audit!r}"
            )
        audited_family = producer_family_for_audit
        verifier = AUDIT_REVIEWERS[audited_family]
        reason = f"Final audit of {audited_family} work by the opposite family; nothing new is produced."
    elif producer_family_for_audit is not None:
        raise ValueError("producer_family_for_audit is only for final_audit")
    elif card.verification_kind == "exact":
        producers = EXACT_CASCADES[card.task_type]
        verifier = "exact_oracle"
        signal = "exact_verifier_verdict"
        reason = "Exact oracle decides: cheapest producer first, escalate on its verdict only; no judge model accepts."
    else:
        producer, verifier = REVIEW_PAIRS[card.task_type]
        producers = (producer,)
        reason = f"No exact oracle: {producer} produces, {verifier} of another family verifies."

    verifier_family = AGENT_FAMILIES[verifier]
    check_families(producers, verifier_family, audited_family)

    levels = VERIFICATION_LEVELS[card.verification_kind]
    # A final audit produces nothing, so a full review queue does not hold it back.
    queued = pending_reviews >= max_pending_reviews and card.task_type != "final_audit"
    if queued:
        producers = ()
        reason += (
            f" Queued: {pending_reviews} lots already wait for review (limit {max_pending_reviews});"
            " no producer is named."
        )
    return PairDecision(
        producers=producers,
        escalation_signal=signal,
        verifier=verifier,
        verifier_family=verifier_family,
        review_dir=review_dir,
        blind_pack_required=3 in levels,
        canary_required=3 in levels,
        queued=queued,
        reason=reason,
        human_review_after=4 in levels,
    )
