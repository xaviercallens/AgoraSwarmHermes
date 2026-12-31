"""Review capacity (rule 9): no new production while too many lots of a repository await review.

Specification: docs/PLAN_VERIFICATION_LADDER.md, section WP5. When in doubt, this module refuses.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
from typing import Any, Iterable, NamedTuple

from agora_control.routing import DEFAULT_MAX_PENDING_REVIEWS, RouteDecision, route_task

REQUEST_KIND = "review_request"
VERDICT_KIND = "review_verdict"

_UTC_RE = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,6}))?(?:Z|\+00:00)")


def _parse_utc(value: Any) -> datetime:
    """Parse ``YYYY-MM-DDTHH:MM:SS[.f](Z|+00:00)``; anything else is refused."""
    match = _UTC_RE.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        raise ValueError(f"not an ISO 8601 UTC timestamp: {value!r}")
    base, fraction = match.groups()
    return datetime.fromisoformat(f"{base}.{(fraction or '').ljust(6, '0')}+00:00")


def _require_name(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string, got {value!r}")
    return value


def _require_count(value: Any, field: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{field} must be an integer >= 0, got {value!r}")
    return value


@dataclass(frozen=True)
class ReviewLot:
    """One lot sent to review; ``verdict_utc`` is ``None`` while it waits."""

    repo: str
    lot_id: str
    requested_utc: str
    verdict_utc: str | None

    def __post_init__(self) -> None:
        _require_name(self.repo, "repo")
        _require_name(self.lot_id, "lot_id")
        requested = _parse_utc(self.requested_utc)
        if self.verdict_utc is not None and _parse_utc(self.verdict_utc) < requested:
            raise ValueError("verdict_utc is earlier than requested_utc")


class LedgerLots(NamedTuple):
    """Lots rebuilt from events, with the events that could not be used."""

    lots: list[ReviewLot]
    orphan_verdicts: int
    malformed_requests: int


def _waiting(lots: Iterable[ReviewLot], repo: str) -> list[ReviewLot]:
    _require_name(repo, "repo")
    return [lot for lot in lots if lot.repo == repo and lot.verdict_utc is None]


def pending(lots: Iterable[ReviewLot], repo: str) -> int:
    """Number of lots of ``repo`` without a verdict."""
    return len(_waiting(lots, repo))


def can_open_production(
    lots: Iterable[ReviewLot], repo: str, max_pending: int = DEFAULT_MAX_PENDING_REVIEWS
) -> bool:
    """True only while fewer than ``max_pending`` lots wait (same threshold as ``route_task``)."""
    _require_count(max_pending, "max_pending")
    return pending(lots, repo) < max_pending


def _event_fields(event: Any) -> tuple[datetime, str, str]:
    """Return ``(time, repo, lot_id)`` of a request or verdict event, or refuse it."""
    if not isinstance(event, dict):
        raise ValueError("event must be a dictionary")
    data = event.get("data")
    if not isinstance(data, dict):
        raise ValueError("event has no data dictionary")
    return (
        _parse_utc(event.get("utc")),
        _require_name(data.get("repo"), "data.repo"),
        _require_name(data.get("lot_id"), "data.lot_id"),
    )


def lots_from_events(events: Iterable[Any]) -> LedgerLots:
    """Build lots from ``review_request`` and ``review_verdict`` events, whatever their order.

    Other kinds are ignored. A verdict closes a lot only if it is well formed and a request for the
    same ``(repo, lot_id)`` is open at its time; otherwise it counts as an orphan.
    """
    usable: list[tuple[datetime, int, str, str, str]] = []
    orphans = malformed = 0
    for event in events:
        kind = event.get("kind") if isinstance(event, dict) else None
        if isinstance(event, dict) and kind not in (REQUEST_KIND, VERDICT_KIND):
            continue
        try:
            time, repo, lot_id = _event_fields(event)
        except ValueError:
            if kind == VERDICT_KIND:
                orphans += 1
            else:
                malformed += 1
            continue
        # At equal times a request (0) is applied before a verdict (1).
        usable.append((time, int(kind == VERDICT_KIND), repo, lot_id, event["utc"]))

    lots: list[ReviewLot] = []
    open_at: dict[tuple[str, str], int] = {}
    for _, is_verdict, repo, lot_id, utc in sorted(usable):
        key = (repo, lot_id)
        if not is_verdict:
            if key not in open_at:
                open_at[key] = len(lots)
                lots.append(ReviewLot(repo, lot_id, utc, None))
        elif key in open_at:
            index = open_at.pop(key)
            lots[index] = ReviewLot(repo, lot_id, lots[index].requested_utc, utc)
        else:
            orphans += 1
    return LedgerLots(lots, orphans, malformed)


def load_ledger(path: str | Path) -> list[dict[str, Any]]:
    """Read every event of a JSONL ledger. A missing file or a bad line is refused, never skipped."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ValueError(f"ledger not found: {path}") from None
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    events: list[dict[str, Any]] = []
    for number, line in enumerate(lines, start=1):
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"ledger line {number} is not valid JSON") from exc
        if not isinstance(event, dict):
            raise ValueError(f"ledger line {number} is not a JSON object")
        events.append(event)
    return events


def append_event(path: str | Path, event: dict[str, Any]) -> None:
    """Validate one request or verdict event, then append it as a JSON line."""
    _event_fields(event)
    if event.get("kind") not in (REQUEST_KIND, VERDICT_KIND):
        raise ValueError(f"unknown event kind: {event.get('kind')!r}")
    try:
        line = json.dumps(event, sort_keys=True, allow_nan=False) + "\n"
    except TypeError as exc:
        raise ValueError(f"event is not JSON serialisable: {exc}") from exc
    target = Path(path)
    if target.exists():
        content = target.read_bytes()
        if content and not content.endswith(b"\n"):
            raise ValueError("ledger ends in a partial line; repair it before appending")
    with target.open("a", encoding="utf-8") as handle:
        handle.write(line)


def queue_overdue(
    lots: Iterable[ReviewLot],
    repo: str,
    now_utc: str,
    max_pending: int = DEFAULT_MAX_PENDING_REVIEWS,
    max_days: int = 7,
) -> bool:
    """True when the queue has exceeded ``max_pending`` for more than ``max_days`` days.

    Pending lots are ordered by request time. The oldest lot beyond the cap (position
    ``max_pending``) marks when the queue went over it; its age is the age of the excess.
    """
    _require_count(max_pending, "max_pending")
    _require_count(max_days, "max_days")
    now = _parse_utc(now_utc)
    requested = sorted(_parse_utc(lot.requested_utc) for lot in _waiting(lots, repo))
    if requested and requested[-1] > now:
        raise ValueError("a pending lot was requested after now_utc")
    if len(requested) <= max_pending:
        return False
    return now - requested[max_pending] > timedelta(days=max_days)


def route_with_capacity(
    prompt: str, lots: Iterable[ReviewLot], repo: str, **kwargs: Any
) -> RouteDecision:
    """Call ``route_task`` with ``pending_reviews`` counted from the lots of ``repo``."""
    if kwargs.get("verification_kind") is None:
        raise ValueError("verification_kind is required to apply the review capacity")
    if "pending_reviews" in kwargs:
        raise ValueError("pending_reviews is computed from the lots and cannot be supplied")
    if "max_pending_reviews" in kwargs:
        _require_count(kwargs["max_pending_reviews"], "max_pending_reviews")
    return route_task(prompt, pending_reviews=pending(lots, repo), **kwargs)
