"""Verification levels and the stamp written next to a tier (rules 5 and 10).

Specification: docs/PLAN_VERIFICATION_LADDER.md, work package 1. Every function is pure.
Nothing here sets an epistemic tier: a stamp only says which checks a *proposed* tier went through.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import re
import unicodedata

from agora_control.ladder._validate import require_name, require_text
from agora_control.routing import VERIFICATION_LEVELS

LEVEL_NAMES: dict[int, str] = {
    0: "none",
    1: "exact machine check",
    2: "independent recomputation",
    3: "blind review by another model family",
    4: "human specialist",
}
TIERS: tuple[str, ...] = ("A", "B", "L", "C", "X")
HUMAN_FAMILY = "human"
# Levels that a check made by the producer's own family can never reach.
_CROSS_FAMILY_LEVELS = (2, 3)
# A family name is a plain ASCII identifier once normalised.
_FAMILY_PATTERN = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*")
# Words that say the family is not identified.
_PLACEHOLDER_FAMILIES = frozenset({"unknown", "none", "null", "na", "n_a", "unspecified", "other", "tbd"})
# Model names and tools commonly written in place of their family.
_FAMILY_ALIASES = {
    "claude": "anthropic",
    "opus": "anthropic",
    "sonnet": "anthropic",
    "haiku": "anthropic",
    "fable": "anthropic",
    "gemini": "google",
    "agy": "google",  # the Gemini command-line agent
}
# 'anthropic' and 'google' are refused anywhere inside a longer name ('anthropic_api').
_RESERVED_SUBSTRINGS = ("anthropic", "google")
# The short model and tool names are reserved as whole tokens (split on '_' and on digit boundaries), so that
# 'opus_4' and 'claude_opus' are refused while 'octopus' and 'pedagogy' are families of their own.
_RESERVED_TOKENS = frozenset(_FAMILY_ALIASES)
_TOKEN = re.compile(r"[a-z]+|[0-9]+")


def _is_level(value: object) -> bool:
    """True for a level a check can reach (1 to 4). Level 0 means that no check was made."""
    return type(value) is int and value != 0 and value in LEVEL_NAMES


def _family(name: object) -> str:
    """Normalise a family name, so that one family cannot look like two. Unidentified names are refused."""
    if not isinstance(name, str):
        raise ValueError(f"family must be a string, got {name!r}")
    require_text(name, "family")  # on the raw string: a control or invisible character is not stripped away
    # lower(), not casefold(): casefold would turn some non-ASCII letters into ASCII ones.
    family = unicodedata.normalize("NFKC", name).strip().lower().replace("-", "_")
    if not _FAMILY_PATTERN.fullmatch(family) or family in _PLACEHOLDER_FAMILIES:
        raise ValueError(f"family is not identified: {name!r}")
    if family not in _FAMILY_ALIASES and family not in _FAMILY_ALIASES.values() and (
        any(word in family for word in _RESERVED_SUBSTRINGS)
        or any(token in _RESERVED_TOKENS for token in _TOKEN.findall(family))
    ):
        raise ValueError(f"ambiguous family name, give the family itself: {name!r}")
    return _FAMILY_ALIASES.get(family, family)


@dataclass(frozen=True)
class Check:
    """One check made on one result. Malformed fields are refused at construction."""

    level: int
    verifier: str
    family: str
    passed: bool
    blind: bool = False
    canary_found: bool | None = None  # None: the batch held no canary (planted error)

    def __post_init__(self) -> None:
        if not _is_level(self.level):
            raise ValueError(f"level must be an integer from 1 to 4, got {self.level!r}")
        require_name(self.verifier, "verifier")
        _family(self.family)
        if type(self.passed) is not bool or type(self.blind) is not bool:
            raise ValueError("passed and blind must be booleans")
        if self.canary_found is not None and type(self.canary_found) is not bool:
            raise ValueError(f"canary_found must be True, False or None, got {self.canary_found!r}")


def _as_tuple(values: object) -> tuple:
    """Read a collection argument, refusing a value that cannot be iterated and a string (``""`` is not a collection)."""
    if isinstance(values, (str, bytes, bytearray)):
        raise ValueError(f"expected a collection, got {values!r}")
    try:
        iterator = iter(values)  # type: ignore[call-overload]
    except TypeError:
        raise ValueError(f"expected a collection, got {values!r}") from None
    return tuple(iterator)


def _as_checks(checks: Iterable[Check]) -> tuple[Check, ...]:
    items = _as_tuple(checks)
    for item in items:
        if not isinstance(item, Check):
            raise ValueError(f"not a Check: {item!r}")
    return items


def _counts(check: Check, producer: str, require_canary: bool) -> bool:
    """Whether a passed check is eligible to establish its level."""
    family = _family(check.family)
    if check.level in _CROSS_FAMILY_LEVELS and family == producer:
        return False
    if check.level == 3:
        canary_ok = check.canary_found is True or (check.canary_found is None and not require_canary)
        return check.blind and canary_ok
    if check.level == 4:
        return family == HUMAN_FAMILY
    return True


def levels_passed(checks: Iterable[Check], producer_family: str, require_canary: bool = True) -> tuple[int, ...]:
    """Sorted levels passed. Any failed check of a level blocks that level, whoever made it.

    Several passed checks of one level give that level only once: agreement is not a proof.
    """
    items = _as_checks(checks)
    producer = _family(producer_family)
    if type(require_canary) is not bool:
        raise ValueError(f"require_canary must be a boolean, got {require_canary!r}")
    failed = {c.level for c in items if not c.passed}
    passed = {c.level for c in items if c.passed and _counts(c, producer, require_canary)}
    return tuple(sorted(passed - failed))


def needs_escalation(checks: Iterable[Check]) -> bool:
    """True as soon as two checks of the same level disagree."""
    items = _as_checks(checks)
    passed = {c.level for c in items if c.passed}
    failed = {c.level for c in items if not c.passed}
    return bool(passed & failed)


def _as_levels(levels: Iterable[int]) -> tuple[int, ...]:
    """Validate a collection of passed levels and return it sorted. Duplicates are refused."""
    items = _as_tuple(levels)
    for item in items:
        if not _is_level(item):
            raise ValueError(f"level must be an integer from 1 to 4, got {item!r}")
    if len(set(items)) != len(items):
        raise ValueError(f"duplicate level in {items!r}")
    return tuple(sorted(items))


def missing_levels(levels: Iterable[int], verification_kind: str) -> tuple[int, ...]:
    """Levels required for this kind of task (routing.VERIFICATION_LEVELS) that were not passed."""
    have = _as_levels(levels)
    if not isinstance(verification_kind, str) or verification_kind not in VERIFICATION_LEVELS:
        raise ValueError(f"unknown verification kind: {verification_kind!r}")
    return tuple(level for level in VERIFICATION_LEVELS[verification_kind] if level not in have)


def format_stamp(tier: str, levels: Iterable[int]) -> str:
    """Stamp of a proposed tier, for example 'B proposed, levels 1 and 3'."""
    if tier not in TIERS:
        raise ValueError(f"unknown tier: {tier!r} (allowed: {', '.join(TIERS)})")
    have = [str(level) for level in _as_levels(levels)]
    if not have:
        return f"{tier} proposed, no level passed"
    if len(have) == 1:
        return f"{tier} proposed, level {have[0]}"
    return f"{tier} proposed, levels {', '.join(have[:-1])} and {have[-1]}"


# word for "proposed" -> (no level, one level, several levels, last separator)
_STAMP_WORDS: dict[str, tuple[str, str, str, str]] = {
    "proposed": ("no level passed", "level", "levels", "and"),
    "proposé": ("aucun niveau passé", "niveau", "niveaux", "et"),
}


def parse_stamp(text: str) -> tuple[str, tuple[int, ...]]:
    """Read an English or French stamp back as (tier, levels).

    Only the exact canonical forms are read. A stamp without 'proposed' / 'proposé' is refused,
    because no AI sets a tier.
    """
    if not isinstance(text, str):
        raise ValueError(f"stamp must be a string, got {text!r}")
    for proposed, (none, one, several, last) in _STAMP_WORDS.items():
        pattern = (
            rf"([{''.join(TIERS)}]) {proposed}, "
            rf"(?:{none}|{one} ([1-4])|{several} ([1-4](?:, [1-4])*) {last} ([1-4]))"
        )
        match = re.fullmatch(pattern, text.strip())
        if match is None:
            continue
        tier, single, head, tail = match.groups()
        if single is not None:
            return tier, (int(single),)
        if head is None:
            return tier, ()
        levels = [int(item) for item in (*head.split(", "), tail)]
        if any(a >= b for a, b in zip(levels, levels[1:])):
            raise ValueError(f"levels must be strictly increasing in stamp: {text!r}")
        return tier, tuple(levels)
    raise ValueError(f"not a verification stamp of a proposed tier: {text!r}")
