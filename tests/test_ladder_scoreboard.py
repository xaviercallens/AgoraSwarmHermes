"""Tests of the scoreboard (WP6). Each refusal has a case that must be rejected."""

from __future__ import annotations

import json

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
    first = make_row(verification_kind=kind, cost_usd=2, utc="2026-12-31T10:00:00+00:00")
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


def test_model_under_two_families_is_refused(tmp_path):
    rows = [make_row(), make_row(family="anthropic")]
    with pytest.raises(ValueError):
        sb.summarise(rows)
    path = tmp_path / "board.jsonl"
    for row in rows:
        sb.append_row(path, row)
    with pytest.raises(ValueError):
        sb.load_rows(path)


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
    summary = sb.summarise([make_row(model="a|b\\c", accepted=None, cost_usd=0.25)])
    lines = sb.render_markdown(summary).splitlines()
    assert len(lines) == 3
    assert lines[0].startswith("| model | task_type | rows |")
    assert lines[2] == "| a\\|b\\\\c | lean_proof | 1 | 0 | 0 | none | 0 | 0 | 0.25 | none |"
    assert len(sb.render_markdown({}).splitlines()) == 2


def test_render_markdown_refuses_a_malformed_summary():
    stats = sb.summarise([make_row()])[("gwaya", "lean_proof")]
    with pytest.raises(ValueError):
        sb.render_markdown({("gwaya", "lean_proof"): {"rows": 1}})
    with pytest.raises(ValueError):
        sb.render_markdown({("a\nb", "lean_proof"): stats})
