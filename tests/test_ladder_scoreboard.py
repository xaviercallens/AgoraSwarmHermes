"""Tests of the scoreboard (WP6). Each refusal has a case that must be rejected."""

from __future__ import annotations

import inspect
import json
import os
import re

import pytest

from agora_control.ladder import scoreboard as sb
from agora_control.routing import VERIFICATION_LEVELS


def make_row(**changes):
    row = {
        "model": "gwaya",
        "family": "local_open_weight",
        "task_type": "lean_proof",
        "verification_kind": "exact",
        "accepted": True,
        "canary_found": None,
        "cost_usd": 0.0,
        "utc": "2026-12-31T10:00:00Z",
    }
    row.update(changes)
    return row


BAD_CHANGES = [
    {"cost_usd": -0.01},
    {"cost_usd": float("nan")},
    {"cost_usd": float("inf")},
    {"cost_usd": float("-inf")},
    {"cost_usd": 10**400},
    {"cost_usd": True},
    {"cost_usd": "1"},
    {"cost_usd": None},
    {"verification_kind": "vote"},
    {"verification_kind": None},
    {"verification_kind": ["exact"]},
    {"accepted": 1},
    {"accepted": 0},
    {"accepted": "yes"},
    {"canary_found": 1},
    {"canary_found": "no"},
    {"model": ""},
    {"model": " x"},
    {"model": "a\nb"},
    {"family": None},
    {"task_type": "lean-proof"},
    {"utc": "yesterday"},
    {"utc": "2026-12-31T10:00:00"},
    {"utc": "2026-12-31T10:00:00+01:00"},
    {"utc": 0},
    {"utc": "2026-12-31x10:00:00Z"},
    {"utc": "2026-W53-4T10Z"},
    {"utc": "20261231T10Z"},
    {"utc": "20261231T10+00:00"},
    {"utc": "2026-12-31T10:00:00+00:00:00.5"},
    {"utc": "2026-12-31T10:00:00.5+00:00"},
    {"utc": "2026-02-30T10:00:00Z"},
    {"family": ""},
    {"family": " x"},
    {"family": 1},
    {"family": "Local_Open_Weight"},
]

# The task types of the plan, written out so that a change of the module list is seen.
PLAN_TASK_TYPES = [
    "recompute",
    "code_with_tests",
    "lean_proof",
    "literature",
    "specification",
    "hand_proof",
    "final_audit",
]


@pytest.mark.parametrize("changes", BAD_CHANGES)
def test_bad_row_is_refused_and_not_written(tmp_path, changes):
    path = tmp_path / "board.jsonl"
    with pytest.raises(ValueError):
        sb.append_row(path, make_row(**changes))
    assert not path.exists()


@pytest.mark.parametrize("row", [["model"], {"model": "x"}, make_row(note="extra")])
def test_bad_shape_is_refused(row):
    with pytest.raises(ValueError):
        sb.summarise([row])


@pytest.mark.parametrize("kind", sorted(VERIFICATION_LEVELS))
def test_append_and_load_round_trip(tmp_path, kind):
    path = tmp_path / "board.jsonl"
    first = make_row(verification_kind=kind, cost_usd=2, utc="2026-12-31T10:00:00Z")
    second = make_row(accepted=None, canary_found=False)
    sb.append_row(path, first)
    sb.append_row(str(path), second)
    assert sb.load_rows(path) == [first, second]


def test_empty_file_has_no_rows(tmp_path):
    path = tmp_path / "board.jsonl"
    path.write_text("")
    sb.append_row(path, make_row())
    assert len(sb.load_rows(path)) == 1
    path.write_text("")
    assert sb.load_rows(path) == []


def test_missing_file_is_refused(tmp_path):
    with pytest.raises(ValueError):
        sb.load_rows(tmp_path / "absent.jsonl")


def test_incomplete_last_line_is_refused(tmp_path):
    path = tmp_path / "board.jsonl"
    path.write_text(json.dumps(make_row()))
    with pytest.raises(ValueError):
        sb.load_rows(path)
    with pytest.raises(ValueError):
        sb.append_row(path, make_row())
    assert path.read_text() == json.dumps(make_row())


@pytest.mark.parametrize(
    "line",
    [
        "",
        "not json",
        "[]",
        json.dumps(make_row(cost_usd=float("nan"))),
        json.dumps(make_row(accepted="true")),
        json.dumps(make_row())[:-1] + ', "accepted": true}',
    ],
)
def test_bad_line_refuses_the_whole_file(tmp_path, line):
    path = tmp_path / "board.jsonl"
    path.write_text(json.dumps(make_row()) + "\n" + line + "\n")
    with pytest.raises(ValueError, match="line 2"):
        sb.load_rows(path)


TWO_FAMILIES = [("local_open_weight", "anthropic"), ("local_open_weight", "google")]


@pytest.mark.parametrize("task_type", PLAN_TASK_TYPES)
def test_every_task_type_of_the_plan_is_accepted(task_type):
    assert list(sb.summarise([make_row(task_type=task_type)])) == [("gwaya", task_type)]


@pytest.mark.parametrize(
    "utc", ["2026-12-31T10:00:00.123Z", "2026-12-31T10:00:00.123456Z", "2026-12-31T10:00:00.5Z", "2026-12-31T10:00:00.1234Z"]
)
def test_fractional_seconds_are_accepted(utc):
    """R6: the shared parser takes 1 to 6 digits, like the canary ledger."""
    assert sb.summarise([make_row(utc=utc)])


@pytest.mark.parametrize(
    "utc",
    ["2026-12-31T10:00:00+00:00", "2026-12-31T10:00:00.123+00:00", "2026-12-31T10:00:00.1234567Z", "2026-12-31T10:00:00.Z"],
)
def test_the_canonical_timestamp_is_the_only_form(utc):
    with pytest.raises(ValueError, match="utc"):
        sb.summarise([make_row(utc=utc)])


@pytest.mark.parametrize("make_empty", [lambda: "", dict, set, lambda: iter(()), lambda: b""])
def test_an_empty_non_sequence_is_not_a_list_of_rows(make_empty):
    """R6: '' and {} were read as no rows."""
    for function in (sb.summarise, sb.accepted_local_ratio, sb.ready_for_learned_router):
        with pytest.raises(ValueError, match="rows"):
            function(make_empty())
    assert sb.summarise([]) == {} and sb.summarise(()) == {}  # control: an empty list or tuple is no rows


@pytest.mark.parametrize("rate", [float("nan"), float("inf"), float("-inf"), 10**400])
def test_a_non_finite_rate_is_printed_as_a_dash(rate):
    """R6: 'nan' and 'inf' in a cell are not a rate."""
    table = sb.render_markdown({("gwaya", "lean_proof"): {**ONE_ROW_STATS, "acceptance_rate": rate}})
    assert "| - |" in table.splitlines()[2] and "nan" not in table and "inf" not in table
    assert "| 0.5 |" in sb.render_markdown({("gwaya", "lean_proof"): {**ONE_ROW_STATS, "acceptance_rate": 0.5}})  # control


def test_ready_for_learned_router_default_is_pinned():
    """The plan (WP6): a learned router needs at least 200 judged results per task type."""
    assert inspect.signature(sb.ready_for_learned_router).parameters["min_per_task_type"].default == 200


@pytest.mark.parametrize("first,second", TWO_FAMILIES)
@pytest.mark.parametrize("function", [sb.summarise, sb.accepted_local_ratio, sb.ready_for_learned_router])
def test_model_under_two_families_is_refused(function, first, second):
    with pytest.raises(ValueError, match="two families"):
        function([make_row(family=first), make_row(family=second)])


def test_load_refuses_a_model_under_two_families(tmp_path):
    path = tmp_path / "board.jsonl"
    path.write_text("".join(json.dumps(make_row(family=family)) + "\n" for family in TWO_FAMILIES[0]))
    with pytest.raises(ValueError, match="two families"):
        sb.load_rows(path)


def test_append_refuses_a_conflicting_family_and_keeps_the_file(tmp_path):
    path = tmp_path / "board.jsonl"
    sb.append_row(path, make_row())
    before = path.read_bytes()
    with pytest.raises(ValueError, match="two families"):
        sb.append_row(path, make_row(family="anthropic"))
    assert path.read_bytes() == before


def test_append_refuses_an_unreadable_file_and_keeps_it(tmp_path):
    path = tmp_path / "board.jsonl"
    path.write_text("garbage\n")
    with pytest.raises(ValueError, match="line 1"):
        sb.append_row(path, make_row())
    assert path.read_text() == "garbage\n"


def test_deeply_nested_line_is_refused_with_its_number(tmp_path):
    path = tmp_path / "board.jsonl"
    path.write_text("[" * 200_000 + "\n")
    with pytest.raises(ValueError, match="line 1"):
        sb.load_rows(path)


def test_summarise_separates_the_task_types_of_one_model():
    rows = [make_row(), make_row(task_type="literature"), make_row(task_type="literature", accepted=False)]
    summary = sb.summarise(rows)
    assert list(summary) == [("gwaya", "lean_proof"), ("gwaya", "literature")]
    assert [(stats["rows"], stats["accepted"], stats["rejected"]) for stats in summary.values()] == [
        (1, 1, 0),
        (2, 1, 1),
    ]


def test_summarise_counts():
    rows = [
        make_row(cost_usd=1.0, canary_found=True),
        make_row(cost_usd=2.0, accepted=False, canary_found=False),
        make_row(cost_usd=3.0, accepted=None),
        make_row(model="claude", family="anthropic", accepted=None, cost_usd=5),
    ]
    summary = sb.summarise(iter(rows))
    assert list(summary) == [("claude", "lean_proof"), ("gwaya", "lean_proof")]
    assert summary[("gwaya", "lean_proof")] == {
        "rows": 3,
        "accepted": 1,
        "rejected": 1,
        "acceptance_rate": 0.5,
        "canary_found": 1,
        "canary_planted": 2,
        "cost_usd_total": 6.0,
        "cost_usd_per_accepted": 6.0,
    }
    unjudged = summary[("claude", "lean_proof")]
    assert unjudged["acceptance_rate"] is None
    assert unjudged["cost_usd_per_accepted"] is None
    assert sb.summarise([]) == {}


def test_summarise_refuses_an_overflowing_total():
    with pytest.raises(ValueError):
        sb.summarise([make_row(cost_usd=1e308), make_row(cost_usd=1e308)])


def test_accepted_local_ratio():
    rows = [
        make_row(),
        make_row(model="claude", family="anthropic"),
        make_row(model="claude", family="anthropic"),
        make_row(accepted=False),
        make_row(accepted=None),
    ]
    assert sb.accepted_local_ratio(rows) == pytest.approx(1 / 3)
    assert sb.accepted_local_ratio(rows, local_families=["anthropic"]) == pytest.approx(2 / 3)
    assert sb.accepted_local_ratio([make_row(accepted=False)]) is None
    assert sb.accepted_local_ratio([]) is None


@pytest.mark.parametrize("families", ["local_open_weight", (), ("",), (1,)])
def test_accepted_local_ratio_refuses_bad_families(families):
    with pytest.raises(ValueError):
        sb.accepted_local_ratio([make_row()], local_families=families)


def test_only_local_open_weight_is_local_by_default():
    default = inspect.signature(sb.accepted_local_ratio).parameters["local_families"].default
    assert default == ("local_open_weight",)
    assert sb.accepted_local_ratio([make_row(model="gemini", family="google")]) == 0.0
    with pytest.raises(ValueError):
        sb.accepted_local_ratio([make_row()], local_families=["Local_Open_Weight"])


def test_ready_uses_the_given_minimum():
    assert sb.ready_for_learned_router([make_row()], min_per_task_type=2) == {"lean_proof": False}
    assert sb.ready_for_learned_router([make_row()] * 2, min_per_task_type=2) == {"lean_proof": True}


def test_ready_refuses_a_bad_row():
    with pytest.raises(ValueError):
        sb.ready_for_learned_router([make_row(accepted="yes")])


def test_accepted_local_ratio_refuses_a_bad_row():
    with pytest.raises(ValueError):
        sb.accepted_local_ratio([make_row(accepted="yes")])


def test_ready_needs_200_judged_results():
    judged = [make_row(accepted=index % 2 == 0) for index in range(199)]
    unjudged = [make_row(accepted=None)] * 50
    assert sb.ready_for_learned_router(judged + unjudged) == {"lean_proof": False}
    full = judged + [make_row(), make_row(task_type="literature", accepted=None)]
    assert sb.ready_for_learned_router(full) == {"lean_proof": True, "literature": False}
    assert sb.ready_for_learned_router([]) == {}


@pytest.mark.parametrize("minimum", [0, -1, True, 1.5, None])
def test_ready_refuses_a_bad_minimum(minimum):
    with pytest.raises(ValueError):
        sb.ready_for_learned_router([make_row()], min_per_task_type=minimum)


def test_render_markdown():
    # Every count is different, so that two swapped columns are seen.
    rows = [make_row(canary_found=True) for _ in range(3)]
    rows += [make_row(cost_usd=12345.67)]
    rows += [make_row(accepted=False, canary_found=False) for _ in range(2)]
    rows += [make_row(accepted=None)]
    lines = sb.render_markdown(sb.summarise(rows)).splitlines()
    assert len(lines) == 3
    assert lines[0] == (
        "| model | task_type | rows | accepted | rejected | acceptance_rate | canary_found | canary_planted"
        " | cost_usd_total | cost_usd_per_accepted |"
    )
    assert lines[2] == "| gwaya | lean_proof | 7 | 4 | 2 | 0.666667 | 3 | 5 | 12345.67 | 3086.4175 |"
    assert len(sb.render_markdown({}).splitlines()) == 2


def test_render_markdown_escapes_and_sorts():
    stats = sb.summarise([make_row(accepted=None, cost_usd=1234567.89)])[("gwaya", "lean_proof")]
    keys = [("z", "lean_proof"), ("a|b\\c", "lean_proof")]
    lines = sb.render_markdown({key: stats for key in keys}).splitlines()
    assert lines[2] == "| a\\|b\\\\c | lean_proof | 1 | 0 | 0 | none | 0 | 0 | 1234567.89 | none |"
    assert lines[3].startswith("| z |")


def test_render_markdown_refuses_a_malformed_summary():
    stats = sb.summarise([make_row()])[("gwaya", "lean_proof")]
    with pytest.raises(ValueError):
        sb.render_markdown({("gwaya", "lean_proof"): {"rows": 1}})
    with pytest.raises(ValueError):
        sb.render_markdown({("  ", "lean_proof"): stats})  # a blank name is still refused
    with pytest.raises(ValueError):
        sb.render_markdown({("gwaya", "\n"): stats})


# ---------------------------------------------------------------- a cell cannot break the table (D15)

ONE_ROW_STATS = sb.summarise([make_row()])[("gwaya", "lean_proof")]


@pytest.mark.parametrize(
    "name",
    ["a\nb", "a\r\nb", "a\tb", "a\x0bb", "a\x0cb", "a\x85b", "a\u2028b", "a\u2029b", "a\x00b", "a\u200bb", "a\x1bb", "a\x7fb"],
)
def test_a_name_with_a_control_character_cannot_add_a_line_or_a_column(name):
    for key in ((name, "lean_proof"), ("gwaya", name)):
        text = sb.render_markdown({key: ONE_ROW_STATS})
        assert len(text.splitlines()) == 3 and text.count("\n") == 3  # header, rule, one row
        assert len(text.splitlines()[2].split(" | ")) == 2 + len(sb.SUMMARY_FIELDS)
        assert re.search(r"a +b", text)  # the character became a space, it did not vanish or stay


def test_a_pipe_in_a_name_is_escaped_and_cannot_add_a_column():
    for name in ["a|b", "a||b", "|", "a\\|b", "a|\nb"]:
        row = sb.render_markdown({(name, "lean_proof"): ONE_ROW_STATS}).splitlines()[2]
        cells = [cell for cell in row.replace("\\\\", "").replace("\\|", "").split("|")]
        assert len(cells) == 2 + 2 + len(sb.SUMMARY_FIELDS)  # outer bars, then one cell per column


def test_a_plain_name_is_not_changed():  # control
    assert sb.render_markdown({("qwen2.5-coder:7b", "lean_proof"): ONE_ROW_STATS}).splitlines()[2].startswith("| qwen2.5-coder:7b | lean_proof |")


def test_a_control_character_in_a_value_cell_cannot_break_the_table():
    stats = {**ONE_ROW_STATS, "rows": "1\n| injected |", "cost_usd_total": "x\u2028y"}
    text = sb.render_markdown({("gwaya", "lean_proof"): stats})
    assert len(text.splitlines()) == 3
    assert "1 \\| injected \\|" in text and "x y" in text


@pytest.mark.parametrize("rate", ["0.5", [0.5], True, {"r": 1}, b"1"])
def test_a_rate_that_is_not_a_number_is_refused_with_value_error(rate):
    with pytest.raises(ValueError, match="acceptance_rate"):
        sb.render_markdown({("gwaya", "lean_proof"): {**ONE_ROW_STATS, "acceptance_rate": rate}})


# ---------------------------------------------------------------- wrong types and directories raise ValueError (D12, lot B)

@pytest.mark.parametrize("path", [None, 5, 1.5, b"rows.jsonl", ["rows.jsonl"], object()])
def test_a_wrong_typed_path_is_a_value_error(path):
    with pytest.raises(ValueError, match="path"):
        sb.load_rows(path)
    with pytest.raises(ValueError, match="path"):
        sb.append_row(path, make_row())


def test_a_directory_is_a_value_error_and_nothing_is_written(tmp_path):
    with pytest.raises(ValueError, match="cannot read"):
        sb.load_rows(tmp_path)
    with pytest.raises(ValueError, match="cannot read"):
        sb.append_row(tmp_path, make_row())
    assert list(tmp_path.iterdir()) == []


def test_a_missing_parent_directory_is_a_value_error_on_append(tmp_path):
    target = tmp_path / "no" / "such" / "board.jsonl"
    with pytest.raises(ValueError, match="cannot append"):
        sb.append_row(target, make_row())
    assert not (tmp_path / "no").exists()


def test_a_read_only_file_is_a_value_error_on_append(tmp_path):
    path = tmp_path / "board.jsonl"
    sb.append_row(path, make_row())
    path.chmod(0o444)
    if os.access(path, os.W_OK):
        pytest.skip("permissions are not enforced for this user")
    before = path.read_bytes()
    with pytest.raises(ValueError, match="cannot append"):
        sb.append_row(path, make_row())
    assert path.read_bytes() == before


def test_a_str_and_a_path_like_are_still_accepted(tmp_path):  # control
    sb.append_row(str(tmp_path / "a.jsonl"), make_row())
    assert len(sb.load_rows(tmp_path / "a.jsonl")) == 1


@pytest.mark.parametrize("rows", [None, 5, 1.5, object()])
def test_rows_that_are_not_iterable_are_a_value_error(rows):
    for function in (sb.summarise, sb.accepted_local_ratio, sb.ready_for_learned_router):
        with pytest.raises(ValueError, match="iterable"):
            function(rows)


def test_rows_given_as_an_iterator_are_still_accepted():  # control
    assert sb.summarise(iter([make_row()]))[("gwaya", "lean_proof")]["rows"] == 1


@pytest.mark.parametrize("families", [None, 5, object()])
def test_local_families_that_are_not_a_collection_are_a_value_error(families):
    with pytest.raises(ValueError, match="local_families"):
        sb.accepted_local_ratio([make_row()], local_families=families)


@pytest.mark.parametrize(
    "summary",
    [None, 5, [("gwaya", "lean_proof")], "summary", [], ("a", "b")],
)
def test_a_summary_that_is_not_a_mapping_is_a_value_error(summary):
    with pytest.raises(ValueError, match="mapping"):
        sb.render_markdown(summary)


@pytest.mark.parametrize(
    "key",
    ["ab", ("a",), ("a", "b", "c"), ("a", 1), (1, "b"), (None, "b"), 5, None, ("a", ""), ("", "b")],
)
def test_a_summary_key_that_is_not_a_pair_of_names_is_a_value_error(key):
    with pytest.raises(ValueError, match="key"):
        sb.render_markdown({key: ONE_ROW_STATS})


def test_mixed_summary_keys_do_not_reach_sorted_and_raise_type_error():
    with pytest.raises(ValueError, match="key"):
        sb.render_markdown({("a", "b"): ONE_ROW_STATS, 5: ONE_ROW_STATS})


@pytest.mark.parametrize("stats", [None, 5, "stats", list(sb.SUMMARY_FIELDS), []])
def test_stats_that_are_not_a_mapping_are_a_value_error(stats):
    with pytest.raises(ValueError, match="fields"):
        sb.render_markdown({("gwaya", "lean_proof"): stats})
