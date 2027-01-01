from __future__ import annotations

import dataclasses
import inspect
import itertools
import json

import pytest

from agora_control.ladder.review_capacity import (
    ReviewLot,
    append_event,
    can_open_production,
    load_ledger,
    lots_from_events,
    pending,
    queue_overdue,
    route_with_capacity,
)
from agora_control.routing import RoutingTelemetry

NOW = "2026-12-31T00:00:00Z"


def lot(lot_id: str, requested: str = "2026-12-01T00:00:00Z", verdict: str | None = None, repo: str = "r") -> ReviewLot:
    return ReviewLot(repo, lot_id, requested, verdict)


def event(kind: str, utc: object, lot_id: object = "a", repo: object = "r") -> dict:
    return {"kind": kind, "utc": utc, "data": {"repo": repo, "lot_id": lot_id}}


def req(day: int, lot_id: str = "a", repo: str = "r") -> dict:
    return event("review_request", f"2026-12-{day:02d}T00:00:00Z", lot_id, repo)


def ver(day: int, lot_id: str = "a", repo: str = "r") -> dict:
    return event("review_verdict", f"2026-12-{day:02d}T00:00:00Z", lot_id, repo)


def test_review_lot_is_frozen_and_accepts_utc_forms():
    item = ReviewLot("r", "a", "2026-12-01T00:00:00.5Z", "2026-12-01T00:00:01Z")
    with pytest.raises(dataclasses.FrozenInstanceError):
        item.verdict_utc = None  # type: ignore[misc]


@pytest.mark.parametrize(
    "bad",
    [None, 5, "", "yesterday", "2026-12-01", "2026-12-01T00:00:00", "2026-12-01T00:00:00+01:00",
     "2026-13-01T00:00:00Z", "2026-12-01 00:00:00Z"],
)
def test_review_lot_refuses_bad_timestamp(bad):
    with pytest.raises(ValueError):
        ReviewLot("r", "a", bad, None)


@pytest.mark.parametrize(
    "args",
    [("", "a", NOW, None), ("r", " ", NOW, None), ("r", 3, NOW, None), ("r", "a", NOW, "bad"),
     ("r", "a", NOW, "2026-12-30T23:59:59Z")],
)
def test_review_lot_refusals(args):
    with pytest.raises(ValueError):
        ReviewLot(*args)


def test_pending_counts_only_open_lots_of_the_repo():
    lots = [lot("a"), lot("b", verdict=NOW), lot("c", repo="other")]
    assert pending(lots, "r") == 1
    assert pending(iter(lots), "other") == 1
    with pytest.raises(ValueError):
        pending(lots, "")


def test_can_open_production_stops_at_the_cap():
    assert can_open_production([lot("a")], "r")
    assert not can_open_production([lot("a"), lot("b")], "r")
    assert can_open_production([lot("a"), lot("b")], "r", max_pending=3)
    assert not can_open_production([], "r", max_pending=0)


@pytest.mark.parametrize("bad", [-1, 1.5, True, None])
def test_can_open_production_refuses_bad_cap(bad):
    with pytest.raises(ValueError):
        can_open_production([], "r", max_pending=bad)


def test_lots_from_events_pairs_and_counts():
    result = lots_from_events([req(1), ver(2), req(3, "b"), ver(4, "ghost"), {"kind": "note"}])
    lots, orphans, malformed = result
    assert lots == [
        lot("a", "2026-12-01T00:00:00Z", "2026-12-02T00:00:00Z"),
        lot("b", "2026-12-03T00:00:00Z"),
    ]
    assert (orphans, malformed) == (1, 0)


def test_verdict_of_another_repo_does_not_close():
    result = lots_from_events([req(1), ver(2, repo="other")])
    assert pending(result.lots, "r") == 1
    assert result.orphan_verdicts == 1


@pytest.mark.parametrize(
    "bad",
    [
        event("review_request", "bad"),
        event("review_request", NOW, lot_id=""),
        event("review_request", NOW, repo=None),
        {"kind": "review_request", "utc": NOW},
        "not a dict",
    ],
)
def test_malformed_requests_are_counted_apart(bad):
    result = lots_from_events([bad])
    assert (result.lots, result.orphan_verdicts, result.malformed_requests) == ([], 0, 1)


def test_malformed_or_early_verdict_never_closes():
    events = [req(5), event("review_verdict", "bad"), ver(4)]
    result = lots_from_events(events)
    assert pending(result.lots, "r") == 1
    assert (result.orphan_verdicts, result.malformed_requests) == (2, 0)


def test_duplicate_request_keeps_earliest_and_second_verdict_is_orphan():
    result = lots_from_events([req(3), req(1), ver(4), ver(5)])
    assert result.lots == [lot("a", "2026-12-01T00:00:00Z", "2026-12-04T00:00:00Z")]
    assert result.orphan_verdicts == 1


def test_new_request_after_verdict_reopens():
    result = lots_from_events([req(1), ver(2), req(3)])
    assert len(result.lots) == 2
    assert pending(result.lots, "r") == 1


def test_event_order_does_not_matter():
    events = [req(1), ver(1), req(2, "b"), ver(3, "b"), req(4)]
    expected = lots_from_events(events)
    assert pending(expected.lots, "r") == 1 and expected.orphan_verdicts == 0
    for order in itertools.permutations(events):
        assert lots_from_events(order) == expected


def test_append_and_load_roundtrip(tmp_path):
    path = tmp_path / "ledger.jsonl"
    append_event(path, req(1))
    append_event(str(path), ver(2))
    assert load_ledger(path) == [req(1), ver(2)]
    assert load_ledger(str(path)) == [req(1), ver(2)]


def test_load_empty_ledger(tmp_path):
    path = tmp_path / "ledger.jsonl"
    path.write_text("")
    assert load_ledger(path) == []


def test_load_refuses_missing_file(tmp_path):
    with pytest.raises(ValueError, match="not found"):
        load_ledger(tmp_path / "typo.jsonl")


@pytest.mark.parametrize("bad", ["{broken", "[1]", "", '"text"'])
def test_load_refuses_bad_line_with_its_number(tmp_path, bad):
    path = tmp_path / "ledger.jsonl"
    path.write_text(json.dumps(req(1)) + "\n" + bad + "\n")
    with pytest.raises(ValueError, match="line 2"):
        load_ledger(path)


@pytest.mark.parametrize(
    "bad",
    [
        None,
        event("other", NOW),
        event("review_request", "bad"),
        event("review_request", NOW, lot_id=""),
        event("review_verdict", NOW, repo=""),
        {"kind": "review_request", "utc": NOW, "data": None},
        {**event("review_request", NOW), "score": float("nan")},
        {**event("review_request", NOW), "extra": object()},
    ],
)
def test_append_refusals_leave_the_file_untouched(tmp_path, bad):
    fresh = tmp_path / "fresh.jsonl"
    with pytest.raises(ValueError):
        append_event(fresh, bad)
    assert not fresh.exists()
    path = tmp_path / "ledger.jsonl"
    append_event(path, req(1))
    before = path.read_bytes()
    with pytest.raises(ValueError):
        append_event(path, bad)
    assert path.read_bytes() == before


def test_append_refuses_partial_last_line(tmp_path):
    path = tmp_path / "ledger.jsonl"
    path.write_text('{"kind"')
    with pytest.raises(ValueError, match="partial"):
        append_event(path, req(1))
    assert path.read_text() == '{"kind"'


def _aged(*days_ago: int) -> list[ReviewLot]:
    return [lot(str(i), f"2026-12-{31 - d:02d}T00:00:00Z") for i, d in enumerate(days_ago)]


def test_queue_overdue_measures_the_lot_beyond_the_cap():
    assert not queue_overdue(_aged(30, 20), "r", NOW)  # at the cap, however old
    assert not queue_overdue(_aged(30, 20, 1), "r", NOW)  # over the cap since yesterday only
    assert queue_overdue(_aged(1, 30, 8, 20), "r", NOW)
    assert queue_overdue(_aged(30, 20, 8), "r", NOW)
    assert not queue_overdue(_aged(30, 20, 8), "other", NOW)
    assert queue_overdue(_aged(2), "r", NOW, max_pending=0, max_days=1)


def test_queue_overdue_is_strictly_more_than_max_days():
    lots = _aged(30, 20, 7)
    assert not queue_overdue(lots, "r", NOW)
    assert queue_overdue(lots, "r", "2026-12-31T00:00:01Z")


@pytest.mark.parametrize(
    "kwargs",
    [{"now_utc": "bad"}, {"now_utc": "2026-12-01T00:00:00Z"}, {"max_pending": -1}, {"max_days": -1}],
)
def test_queue_overdue_refusals(kwargs):
    with pytest.raises(ValueError):
        queue_overdue(_aged(2), "r", **{"now_utc": NOW, **kwargs})


def test_route_with_capacity_queues_at_the_cap():
    telemetry = RoutingTelemetry()
    free = route_with_capacity(
        "fix this code", [lot("a"), lot("x", repo="other"), lot("y", repo="other")], "r",
        verification_kind="exact", telemetry=telemetry,
    )
    assert not free.queued_for_review_capacity
    counted = dataclasses.asdict(telemetry)
    assert counted != dataclasses.asdict(RoutingTelemetry())
    full = route_with_capacity(
        "fix this code", [lot("a"), lot("b")], "r", verification_kind="exact", telemetry=telemetry
    )
    assert full.queued_for_review_capacity
    assert dataclasses.asdict(telemetry) == counted
    raised = route_with_capacity(
        "fix this code", [lot("a"), lot("b")], "r", verification_kind="review", max_pending_reviews=3
    )
    assert not raised.queued_for_review_capacity


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"verification_kind": None},
        {"verification_kind": "vibes"},
        {"verification_kind": "exact", "pending_reviews": 0},
        {"verification_kind": "exact", "max_pending_reviews": -1},
        {"verification_kind": "exact", "max_pending_reviews": 2.5},
    ],
)
def test_route_with_capacity_refusals(kwargs):
    with pytest.raises(ValueError):
        route_with_capacity("fix this code", [], "r", **kwargs)


@pytest.mark.parametrize(
    "bad",
    ["2026-12-01T00:00:00Zjunk", "x2026-12-01T00:00:00Z", "2026-12-01T00:00:00z"],
)
def test_timestamp_is_anchored_and_case_sensitive(bad):
    with pytest.raises(ValueError):
        ReviewLot("r", "a", bad, None)


def test_fraction_of_a_second_orders_request_and_verdict():
    early, late = "2026-12-01T00:00:00.25Z", "2026-12-01T00:00:00.5Z"
    ReviewLot("r", "a", early, late)
    with pytest.raises(ValueError, match="earlier"):
        ReviewLot("r", "a", late, early)


@pytest.mark.parametrize(
    "bad", [" o/r", "o/r ", "o/r\n", "o/r\u200b", "o/\u00a0r", "o/r\u3164", "\u043e/r", "o /r"]
)
def test_disguised_repo_names_are_refused(bad):
    lots = [lot("a", repo="o/r"), lot("b", repo="o/r")]
    with pytest.raises(ValueError):
        can_open_production(lots, bad)
    with pytest.raises(ValueError):
        lot("c", repo=bad)
    assert lots_from_events([req(1, repo=bad)]).malformed_requests == 1


@pytest.mark.parametrize("bad", [".", "..", "../..", "o/..", "../r", "./r", "o/.", ".\\.", "../../.."])
def test_dot_components_are_not_repository_names(bad):
    """D4: '.' and '..' fit the character set but are path components, not repositories."""
    with pytest.raises(ValueError):
        lot("c", repo=bad)
    with pytest.raises(ValueError):
        can_open_production([], bad)
    with pytest.raises(ValueError):
        pending([], bad)
    with pytest.raises(ValueError):
        queue_overdue([], bad, NOW)
    assert lots_from_events([req(1, repo=bad)]).malformed_requests == 1
    assert lots_from_events([ver(1, repo=bad)]).orphan_verdicts == 1


@pytest.mark.parametrize("bad", ["-rf", "-x/r", "o/-r", "--help", "-"])
def test_a_repository_component_with_a_leading_dash_is_refused(bad):
    """D5: the one repository rule of the ladder (shared with the pairing card) refuses a leading dash."""
    with pytest.raises(ValueError, match="repository name"):
        lot("c", repo=bad)
    with pytest.raises(ValueError, match="repository name"):
        pending([], bad)
    assert lots_from_events([req(1, repo=bad)]).malformed_requests == 1


@pytest.mark.parametrize("good", ["a-b", "o/r-2", "o-1/r", "a--b", "x-"])
def test_a_dash_inside_a_repository_name_is_accepted(good):  # control
    assert pending([lot("a", repo=good)], good) == 1


@pytest.mark.parametrize("good", ["...", ".github", "o/.github", "a.b", "o/r.", "o/.r", "a..b", "o/a..b"])
def test_names_that_only_contain_dots_are_still_repository_names(good):
    """Control of D4: only a whole component made of one or two dots is refused."""
    item = lot("a", repo=good)
    assert pending([item], good) == 1
    assert not can_open_production([item], good, max_pending=1)
    assert lots_from_events([req(1, repo=good)]).malformed_requests == 0


@pytest.mark.parametrize("bad", [" a", "a ", "a\u200b"])
def test_disguised_lot_ids_are_refused(bad):
    with pytest.raises(ValueError):
        lot(bad)


def test_repo_names_are_compared_without_case():
    lots = [lot("a", repo="o/r"), lot("b", repo="O/R")]
    assert pending(lots, "O/r") == 2
    assert not can_open_production(lots, "O/r")
    result = lots_from_events([req(1, repo="O/r"), ver(2, repo="o/R")])
    assert (pending(result.lots, "o/r"), result.orphan_verdicts) == (0, 0)
    twice = lots_from_events([req(1, repo="O/r"), req(2, repo="o/r")])
    assert len(twice.lots) == 1


def test_request_at_the_time_of_the_closing_verdict_reopens():
    again = event("review_request", "2026-12-04T00:00:00.0Z")
    events = [req(1), ver(4), again]
    for order in itertools.permutations(events):
        result = lots_from_events(order)
        assert pending(result.lots, "r") == 1
        assert len(result.lots) == 2
        assert (result.orphan_verdicts, result.malformed_requests) == (0, 0)
    replayed = lots_from_events([*events, ver(4)])
    assert (pending(replayed.lots, "r"), replayed.orphan_verdicts) == (1, 1)
    closed = lots_from_events([*events, ver(5)])
    assert (pending(closed.lots, "r"), closed.orphan_verdicts) == (0, 0)


def test_earlier_duplicate_request_does_not_reopen():
    result = lots_from_events([req(1), req(1), ver(1)])
    assert (len(result.lots), pending(result.lots, "r")) == (1, 0)
    result = lots_from_events([req(1), req(2), ver(3)])
    assert (len(result.lots), pending(result.lots, "r")) == (1, 0)


@pytest.mark.parametrize(
    "kind, orphans, malformed",
    [
        ("Review_Request", 0, 1),
        ("review_request ", 0, 1),
        (None, 0, 1),
        (3, 0, 1),
        ("REVIEW_VERDICT", 1, 0),
        ("note", 0, 0),
    ],
)
def test_mistyped_or_missing_kind_is_never_silent(kind, orphans, malformed):
    result = lots_from_events([req(1), event(kind, NOW)])
    assert (result.orphan_verdicts, result.malformed_requests) == (orphans, malformed)
    assert pending(result.lots, "r") == 1


def test_event_without_kind_is_counted():
    assert lots_from_events([{"utc": NOW}]).malformed_requests == 1


def test_load_keeps_a_last_event_without_newline(tmp_path):
    path = tmp_path / "ledger.jsonl"
    path.write_text(json.dumps(req(1)))
    assert load_ledger(path) == [req(1)]


@pytest.mark.parametrize(
    "bad",
    [
        '{"score": NaN}',
        '{"score": -Infinity}',
        '{"score": 1e999}',
        '{"kind": "review_request", "kind": "note"}',
        '{"data": {"repo": "a", "repo": "b"}}',
        '{"a": ' + "[" * 100000 + "]" * 100000 + "}",
    ],
    ids=["nan", "infinity", "overflow", "duplicate", "nested-duplicate", "deep"],
)
def test_load_refuses_ambiguous_json(tmp_path, bad):
    path = tmp_path / "ledger.jsonl"
    path.write_text(json.dumps(req(1)) + "\n" + bad + "\n")
    with pytest.raises(ValueError, match="line 2"):
        load_ledger(path)


def test_load_accepts_finite_numbers(tmp_path):
    path = tmp_path / "ledger.jsonl"
    path.write_text('{"score": 1.5}\n')
    assert load_ledger(path) == [{"score": 1.5}]


def test_file_errors_are_value_errors(tmp_path):
    with pytest.raises(ValueError, match="cannot read"):
        load_ledger(tmp_path)
    with pytest.raises(ValueError, match="cannot append"):
        append_event(tmp_path / "missing" / "ledger.jsonl", req(1))
    with pytest.raises(ValueError, match="cannot append"):
        append_event(tmp_path, req(1))


def test_append_refuses_too_deep_event(tmp_path):
    deep: list = []
    for _ in range(100000):
        deep = [deep]
    path = tmp_path / "ledger.jsonl"
    with pytest.raises(ValueError, match="serialisable"):
        append_event(path, {**req(1), "extra": deep})
    assert not path.exists()


def test_append_writes_sorted_keys(tmp_path):
    path = tmp_path / "ledger.jsonl"
    append_event(path, req(1))
    assert path.read_bytes() == (
        b'{"data": {"lot_id": "a", "repo": "r"}, "kind": "review_request", '
        b'"utc": "2026-12-01T00:00:00Z"}\n'
    )


def test_queue_overdue_refuses_a_future_lot_among_old_ones():
    with pytest.raises(ValueError, match="after now_utc"):
        queue_overdue([*_aged(30, 20), lot("f", "2027-01-01T00:00:00Z")], "r", NOW)


def test_queue_overdue_accepts_a_lot_requested_now():
    assert not queue_overdue([lot("a", NOW)], "r", NOW)


def test_queue_overdue_refuses_a_future_verdict():
    closed = [lot(str(i), verdict="2099-01-01T00:00:00Z") for i in range(5)]
    with pytest.raises(ValueError, match="verdict"):
        queue_overdue(closed, "r", NOW)
    assert not queue_overdue(closed, "other", NOW)
    assert not queue_overdue([lot("a", verdict=NOW)], "r", NOW)


def test_queue_overdue_reads_a_generator_once():
    assert queue_overdue(iter(_aged(30, 20, 8)), "r", NOW)


@pytest.mark.parametrize(
    "call",
    [
        lambda: queue_overdue([], "r", NOW, max_days=10**10),
        lambda: route_with_capacity("fix this code", [], "r", verification_kind=[]),
    ],
    ids=["huge-max-days", "list-kind"],
)
def test_bad_types_and_bounds_are_value_errors(call):
    with pytest.raises(ValueError):
        call()


@pytest.mark.parametrize(
    "utc",
    ["2026-12-31T10:00:00Z", "2026-12-31T10:00:00.5Z", "2026-12-31T10:00:00.123456Z"],
)
def test_canonical_timestamps_are_accepted_in_lots_events_and_now(utc):
    ReviewLot("r", "a", utc, None)
    assert lots_from_events([event("review_request", utc)]).malformed_requests == 0
    assert queue_overdue([], "r", utc) is False


@pytest.mark.parametrize(
    "utc",
    [
        "20261231T100000Z", "20261231T100000.5Z", "2026-12-31T10:00:00+00:00", "2026-12-31T10:00:00.5+00:00",
        "2026-12-31T10:00:00", "2026-12-31", "2026-12-31T10:00:00.Z", "2026-12-31T10:00:00.1234567Z",
        "2026-12-31T10:00:00Z\n", "\uff12\uff10\uff12\uff16-12-31T10:00:00Z", "2026-02-30T10:00:00Z",
    ],
)
def test_other_timestamp_forms_are_refused_everywhere(utc):
    """D11: the same rule as in the canary ledger, whatever the entry point."""
    with pytest.raises(ValueError):
        ReviewLot("r", "a", utc, None)
    with pytest.raises(ValueError):
        ReviewLot("r", "a", NOW, utc)
    with pytest.raises(ValueError):
        queue_overdue([], "r", utc)
    with pytest.raises(ValueError):
        append_event("unused.jsonl", event("review_request", utc))
    assert lots_from_events([event("review_request", utc)]).malformed_requests == 1
    assert lots_from_events([event("review_verdict", utc)]).orphan_verdicts == 1


@pytest.mark.parametrize("bad", ["a\x00b", "a\x00", "\x00", "a\u2028b", "a\u2029b", "a\u202eb", "a\u00adb"])
def test_names_with_control_or_invisible_characters_are_refused(bad):
    with pytest.raises(ValueError):
        lot(bad)
    with pytest.raises(ValueError):
        lot("a", repo=bad)
    assert lots_from_events([event("review_request", NOW, lot_id=bad)]).malformed_requests == 1


@pytest.mark.parametrize("bad", [None, 5, "abc", b"abc", {"a": 1}, [None], ["a"], [lot("a"), {"repo": "r"}], object()])
def test_lots_of_the_wrong_type_are_a_value_error(bad):
    """D12: no TypeError or AttributeError for a lots argument that is not a collection of ReviewLot."""
    for call in (
        lambda: pending(bad, "r"),
        lambda: can_open_production(bad, "r"),
        lambda: queue_overdue(bad, "r", NOW),
        lambda: route_with_capacity("p", bad, "r", verification_kind="exact"),
    ):
        with pytest.raises(ValueError):
            call()
    assert pending(iter([lot("a")]), "r") == 1  # control: any iterable of lots is read


@pytest.mark.parametrize("bad", [None, 5, "abc", b"abc", {"kind": "review_request"}, object()])
def test_events_of_the_wrong_type_are_a_value_error(bad):
    with pytest.raises(ValueError, match="events"):
        lots_from_events(bad)
    assert lots_from_events(iter([req(1)])).lots == lots_from_events([req(1)]).lots  # control


@pytest.mark.parametrize("bad", [None, 5, b"ledger.jsonl", ["ledger.jsonl"], object()])
def test_ledger_path_of_the_wrong_type_is_a_value_error(bad):
    with pytest.raises(ValueError, match="path"):
        load_ledger(bad)
    with pytest.raises(ValueError, match="path"):
        append_event(bad, req(1))


def test_ledger_path_that_is_a_directory_is_a_value_error(tmp_path):
    with pytest.raises(ValueError, match="cannot read ledger"):
        load_ledger(tmp_path)
    with pytest.raises(ValueError, match="cannot append"):
        append_event(tmp_path, req(1))
    assert list(tmp_path.iterdir()) == []
    path = tmp_path / "ledger.jsonl"  # control: a file path in the same directory works, as str or Path
    append_event(str(path), req(1))
    assert len(load_ledger(path)) == 1


def test_default_limits_are_pinned_to_the_plan():
    """WP5: two lots waiting close production; the excess is overdue after seven days.

    A silent change of these defaults must fail here, not pass unnoticed.
    """
    overdue = inspect.signature(queue_overdue).parameters
    assert overdue["max_pending"].default == 2
    assert overdue["max_days"].default == 7
    assert inspect.signature(can_open_production).parameters["max_pending"].default == 2
