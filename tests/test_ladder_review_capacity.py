from __future__ import annotations

import dataclasses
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
    item = ReviewLot("r", "a", "2026-12-01T00:00:00.5+00:00", "2026-12-01T00:00:01Z")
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
