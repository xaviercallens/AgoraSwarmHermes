"""Tests of the verification levels (rules 5 and 10), each with controls that must fail."""

from __future__ import annotations

import dataclasses
from itertools import combinations

import pytest

from agora_control.ladder.levels import (
    LEVEL_NAMES,
    TIERS,
    Check,
    format_stamp,
    levels_passed,
    missing_levels,
    needs_escalation,
    parse_stamp,
)
from agora_control.routing import VERIFICATION_LEVELS

PRODUCER = "anthropic"


def check(level: int, family: str = "google", passed: bool = True, **kwargs) -> Check:
    return Check(level=level, verifier="v", family=family, passed=passed, **kwargs)


def review(**kwargs) -> Check:
    fields = {"blind": True, "canary_found": True, **kwargs}
    return check(3, **fields)


def test_level_names_and_tiers() -> None:
    assert LEVEL_NAMES == {
        0: "none",
        1: "exact machine check",
        2: "independent recomputation",
        3: "blind review by another model family",
        4: "human specialist",
    }
    assert TIERS == ("A", "B", "L", "C", "X")


def test_check_defaults_and_frozen() -> None:
    item = check(1)
    assert item.blind is False and item.canary_found is None
    with pytest.raises(dataclasses.FrozenInstanceError):
        item.passed = False  # type: ignore[misc]


@pytest.mark.parametrize(
    "override",
    [
        {"level": 0},
        {"level": 5},
        {"level": True},
        {"level": "1"},
        {"verifier": " "},
        {"verifier": None},
        {"verifier": 3},
        {"family": 3},
        {"family": ""},
        {"family": None},
        {"passed": "False"},
        {"passed": 1},
        {"blind": "no"},
        {"canary_found": "yes"},
        {"canary_found": 0},
    ],
)
def test_check_refuses_malformed_fields(override) -> None:
    fields = {"level": 1, "verifier": "v", "family": "google", "passed": True, **override}
    with pytest.raises(ValueError):
        Check(**fields)


def test_all_levels_pass_and_are_sorted() -> None:
    checks = [check(4, "human"), review(), check(2), check(1, PRODUCER)]
    assert levels_passed(checks, PRODUCER) == (1, 2, 3, 4)
    assert levels_passed(iter(checks), PRODUCER) == (1, 2, 3, 4)
    assert levels_passed([], PRODUCER) == ()


@pytest.mark.parametrize("level", [1, 2, 3, 4])
def test_one_failure_blocks_its_level_only(level) -> None:
    good = [check(1), check(2), review(), check(4, "human")]
    # The failed check blocks even when it would not be eligible to count (producer's family, not blind).
    result = levels_passed([*good, check(level, PRODUCER, passed=False)], PRODUCER)
    assert result == tuple(x for x in (1, 2, 3, 4) if x != level)


@pytest.mark.parametrize(
    "rejected",
    [
        review(family=PRODUCER),
        review(family=" Anthropic "),
        review(blind=False),
        review(canary_found=False),
        review(canary_found=None),
        check(2, PRODUCER),
        check(2, "ANTHROPIC"),
        check(4, "google"),
        check(1, passed=False),
    ],
)
def test_check_that_must_not_count(rejected) -> None:
    assert levels_passed([rejected], PRODUCER) == ()


def test_canary_requirement() -> None:
    no_canary = review(canary_found=None)
    assert levels_passed([no_canary], PRODUCER) == ()
    assert levels_passed([no_canary], PRODUCER, require_canary=False) == (3,)
    # A planted error that was missed is never accepted.
    assert levels_passed([review(canary_found=False)], PRODUCER, require_canary=False) == ()


def test_ineligible_pass_does_not_cancel_an_eligible_one() -> None:
    assert levels_passed([review(canary_found=False), review()], PRODUCER) == (3,)


def test_agreement_is_not_a_higher_level() -> None:
    assert levels_passed([check(2), check(2, "local_open_weight")], PRODUCER) == (2,)


@pytest.mark.parametrize("producer", ["", "  ", None])
def test_levels_passed_refuses_unknown_producer(producer) -> None:
    with pytest.raises(ValueError):
        levels_passed([check(1)], producer)


def test_levels_passed_refuses_bad_arguments() -> None:
    with pytest.raises(ValueError):
        levels_passed([check(1), "passed"], PRODUCER)
    with pytest.raises(ValueError):
        levels_passed([review(canary_found=None)], PRODUCER, require_canary=0)


def test_needs_escalation() -> None:
    assert needs_escalation([check(2), check(2, passed=False)]) is True
    assert needs_escalation([check(1), check(2, passed=False)]) is False
    assert needs_escalation([check(2), check(2)]) is False
    assert needs_escalation([check(2, passed=False), check(2, passed=False)]) is False
    assert needs_escalation([]) is False
    with pytest.raises(ValueError):
        needs_escalation([None])


def test_missing_levels_follows_routing() -> None:
    for kind, required in VERIFICATION_LEVELS.items():
        assert missing_levels([], kind) == required
        assert missing_levels(required, kind) == ()
    assert missing_levels([3], "human") == (4,)
    # A higher level does not replace the required one.
    assert missing_levels([3], "exact") == (1,)


@pytest.mark.parametrize("kind", ["", "Exact", "vote", None, ["exact"]])
def test_missing_levels_refuses_unknown_kind(kind) -> None:
    with pytest.raises(ValueError):
        missing_levels([1], kind)


@pytest.mark.parametrize("levels", [[0], [5], [True], ["1"], [1, 1]])
def test_bad_level_collections_are_refused(levels) -> None:
    with pytest.raises(ValueError):
        missing_levels(levels, "exact")
    with pytest.raises(ValueError):
        format_stamp("B", levels)


def test_format_stamp() -> None:
    assert format_stamp("B", [3, 1]) == "B proposed, levels 1 and 3"
    assert format_stamp("B", []) == "B proposed, no level passed"
    assert format_stamp("A", [1]) == "A proposed, level 1"
    assert format_stamp("X", (1, 2, 3, 4)) == "X proposed, levels 1, 2, 3 and 4"


@pytest.mark.parametrize("tier", ["D", "a", "", "B proposed", "AB", None])
def test_format_stamp_refuses_unknown_tier(tier) -> None:
    with pytest.raises(ValueError):
        format_stamp(tier, [1])


def test_stamp_round_trip() -> None:
    for tier in TIERS:
        for size in range(5):
            for levels in combinations((1, 2, 3, 4), size):
                assert parse_stamp(format_stamp(tier, levels)) == (tier, levels)


def test_parse_french_stamp() -> None:
    assert parse_stamp("B proposé, niveaux 1 et 3") == ("B", (1, 3))
    assert parse_stamp("L proposé, niveau 2") == ("L", (2,))
    assert parse_stamp("C proposé, aucun niveau passé") == ("C", ())
    assert parse_stamp("  A proposé, niveaux 1, 2 et 4\n") == ("A", (1, 2, 4))


@pytest.mark.parametrize(
    "text",
    [
        "B, levels 1 and 3",
        "B, niveaux 1 et 3",
        "B levels 1",
        "B",
        "",
        "B approved, level 1",
        "D proposed, level 1",
        "b proposed, level 1",
        "B proposed, level 0",
        "B proposed, level 5",
        "B proposed, levels 1",
        "B proposed, level 1 and 3",
        "B proposed, levels 3 and 1",
        "B proposed, levels 1 and 1",
        "B proposed, levels 1 et 3",
        "B proposé, levels 1 and 3",
        "B proposed, level 1.",
        "B proposed, level 1 (not reviewed)",
        "not B proposed, level 1",
        "B proposed, level ١",
        None,
        3,
    ],
)
def test_parse_stamp_refuses(text) -> None:
    with pytest.raises(ValueError):
        parse_stamp(text)


@pytest.mark.parametrize(
    ("producer", "reviewer"),
    [
        (" Anthropic ", "anthropic"),
        ("ANTHROPIC", "anthropic"),
        ("\uff41\uff4e\uff54\uff48\uff52\uff4f\uff50\uff49\uff43", "anthropic"),
        ("claude", "anthropic"),
        ("anthropic", "Claude"),
        ("google", "gemini"),
        ("local-open-weight", "local_open_weight"),
        ("local_open_weight", "Local-Open-Weight"),
    ],
)
def test_same_family_written_differently_is_a_self_review(producer, reviewer) -> None:
    assert levels_passed([check(2, reviewer), review(family=reviewer)], producer) == ()


GOOGLE_NAMES = ("google", "Google", "gemini", "agy", "AGY", "ag\uff59")
ANTHROPIC_NAMES = ("anthropic", "claude", "opus", "sonnet", "haiku", "fable", "Fable", "CLAUDE")


@pytest.mark.parametrize(("names", "others"), [(GOOGLE_NAMES, ANTHROPIC_NAMES), (ANTHROPIC_NAMES, GOOGLE_NAMES)])
def test_every_alias_is_the_same_family_as_the_family_itself(names, others) -> None:
    """D7: 'agy' reviewing a 'google' producer is a self-review, whichever alias is used on either side."""
    for producer in names:
        for reviewer in names:
            assert levels_passed([check(2, reviewer), review(family=reviewer)], producer) == (), (producer, reviewer)
        for reviewer in others:  # control: another family still counts
            assert levels_passed([check(2, reviewer), review(family=reviewer)], producer) == (2, 3), (producer, reviewer)


def test_agy_is_not_a_cross_family_reviewer_of_google() -> None:
    assert levels_passed([check(3, "agy", blind=True, canary_found=True)], "google") == ()
    assert levels_passed([check(3, "agy", blind=True, canary_found=True)], "anthropic") == (3,)
    assert levels_passed([check(3, "opus", blind=True, canary_found=True)], "claude") == ()
    assert levels_passed([check(3, "opus", blind=True, canary_found=True)], "agy") == (3,)


@pytest.mark.parametrize(
    "family", ["opus_4", "sonnet5", "haiku_3", "fable_5", "claude_agy", "agy_google", "agy2", "agy_2", "my_agy", "agy2_x"]
)
def test_names_mixing_an_alias_with_more_are_refused(family) -> None:
    with pytest.raises(ValueError):
        check(2, family)


@pytest.mark.parametrize("family", ["pedagogy", "agyx", "magy", "ag", "legacy_ai", "openai", "local_open_weight"])
def test_agy_is_reserved_as_a_word_not_inside_other_words(family) -> None:
    """Control of D7: 'agy' does not swallow unrelated names that merely contain it."""
    assert levels_passed([check(2, family), review(family=family)], "anthropic") == (2, 3)


@pytest.mark.parametrize("family", ["octopus", "pedagogy", "opusculum", "claudette", "geminis", "haikus", "sonnets", "fables"])
def test_short_names_are_reserved_as_whole_tokens_not_as_substrings(family) -> None:
    """R5: 'octopus' contains 'opus' but is a family of its own."""
    assert levels_passed([check(2, family), review(family=family)], "anthropic") == (2, 3)


@pytest.mark.parametrize(
    "family", ["opus_4", "claude_opus", "opus4", "claude-3", "my_gemini_2", "gemini2", "fable_x", "x_haiku", "sonnet_5_x"]
)
def test_a_reserved_token_inside_a_longer_name_is_refused(family) -> None:
    with pytest.raises(ValueError, match="ambiguous"):
        check(2, family)


@pytest.mark.parametrize("family", ["anthropicx", "my_google", "googles", "xanthropic", "anthropic_api"])
def test_anthropic_and_google_keep_the_substring_refusal(family) -> None:
    with pytest.raises(ValueError, match="ambiguous"):
        check(2, family)


@pytest.mark.parametrize("family", ["\ngoogle\t", "\ngoogle", "google\r", "goo\x00gle", "google\u2028", "\u3164google", "a\u2800b", "\ud800x"])
def test_a_control_character_is_refused_before_the_family_is_stripped(family) -> None:
    """R5: validation runs on the raw string, so '\\ngoogle\\t' is not read as 'google'."""
    with pytest.raises(ValueError, match="family"):
        check(2, family)
    with pytest.raises(ValueError, match="family"):
        levels_passed([check(1)], family)
    assert levels_passed([check(2, "google"), review(family="openai")], " Anthropic ") == (2, 3)  # control: spaces are stripped


@pytest.mark.parametrize("empty", ["", b"", bytearray(), "12", b"\x01"])
def test_a_string_is_not_a_collection(empty) -> None:
    """R5: '' was read as an empty collection, b'\\x01' as the level 1."""
    with pytest.raises(ValueError, match="collection"):
        levels_passed(empty, PRODUCER)
    with pytest.raises(ValueError, match="collection"):
        needs_escalation(empty)
    with pytest.raises(ValueError, match="collection"):
        missing_levels(empty, "exact")
    with pytest.raises(ValueError, match="collection"):
        format_stamp("B", empty)
    assert missing_levels((), "exact") == missing_levels([], "exact")  # control: an empty list is a collection
    assert levels_passed((), PRODUCER) == ()


def test_other_identified_families_still_count() -> None:
    assert levels_passed([check(2, "google"), review(family="openai")], "claude") == (2, 3)


@pytest.mark.parametrize(
    "family",
    [
        "unknown",
        "Unknown",
        "none",
        "null",
        "na",
        "n-a",
        "n/a",
        "unspecified",
        "other",
        "tbd",
        "?",
        "anthropic\u200b",
        "anthropic\ufeff",
        "\u0430nthropic",  # Cyrillic first letter
        "gro\u00df",
        "anthropic_",
        "local__open_weight",
        "3",
        "claude-opus",
        "claude_sonnet_5",
        "claude2",
        "google-gemini",
        "anthropic_api",
    ],
)
def test_unidentified_family_is_refused(family) -> None:
    with pytest.raises(ValueError):
        check(2, family)
    with pytest.raises(ValueError):
        levels_passed([check(1)], family)


def test_human_producer() -> None:
    assert levels_passed([check(4, "human")], "human") == (4,)
    assert levels_passed([check(2, "human"), review(family="human")], "human") == ()


@pytest.mark.parametrize(
    ("helper", "args"),
    [
        (levels_passed, (None, PRODUCER)),
        (levels_passed, (check(1), PRODUCER)),
        (needs_escalation, (None,)),
        (missing_levels, (None, "exact")),
        (format_stamp, ("B", None)),
        (format_stamp, ("B", 3)),
    ],
)
def test_non_iterable_argument_is_refused(helper, args) -> None:
    with pytest.raises(ValueError):
        helper(*args)


@pytest.mark.parametrize("verifier", ["v\x00", "v\x00w", "v\n", "v\tw", "v\x7f", "v\u200b", "\u200bv", "a\ufeffb", "a\u00adb", "v\u2028", "v\u2029",
 "v\u202e", "\u2060"] + [" v", "v ", "\u00a0v", "v\u3000", "\u2003v"])
def test_verifier_with_hidden_characters_or_edge_blanks_is_refused(verifier) -> None:
    """D11: a verifier name is shown and compared, so it must not hide anything."""
    with pytest.raises(ValueError, match="verifier"):
        Check(level=1, verifier=verifier, family="google", passed=True)


@pytest.mark.parametrize("verifier", ["v", "qwen2.5-coder:7b", "gpt 5 mini", "mod\u00e8le", "a\u00a0b"])
def test_verifier_names_that_are_visible_stay_accepted(verifier) -> None:
    """Control of D11: an interior space or an accent is not a hidden character."""
    assert Check(level=1, verifier=verifier, family="google", passed=True).verifier == verifier
