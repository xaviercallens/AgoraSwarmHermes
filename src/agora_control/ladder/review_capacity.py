"""Review capacity (rule 9): no new production while too many lots of a repository await review.

Specification: docs/PLAN_VERIFICATION_LADDER.md, section WP5. When in doubt, this module refuses.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import re
from typing import Any, Iterable, NamedTuple

from agora_control.ladder._validate import parse_utc, require_path
from agora_control.routing import DEFAULT_MAX_PENDING_REVIEWS, RouteDecision, route_task

REQUEST_KIND = "review_request"
VERDICT_KIND = "review_verdict"

# "name" or "owner/name", in the ASCII characters GitHub allows; a "." or ".." component is refused apart.
_REPO_RE = re.compile(r"[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)?")


def _parse_utc(value: Any) -> datetime:
    """Parse ``YYYY-MM-DDTHH:MM:SS[.f]Z``; anything else is refused (same rule as the canary ledger)."""
    return parse_utc(value, "timestamp")


def _require_name(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string, got {value!r}")
    if value != value.strip() or not value.isprintable():
        raise ValueError(f"{field} has surrounding or invisible characters: {value!r}")
    return value


def _require_repo(value: Any, field: str) -> str:
    _require_name(value, field)
    # '.' and '..' fit the character set but name no repository (they are path components).
    if _REPO_RE.fullmatch(value) is None or any(part in (".", "..") for part in value.split("/")):
        raise ValueError(f"{field} is not a repository name: {value!r}")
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
        _require_repo(self.repo, "repo")
        _require_name(self.lot_id, "lot_id")
        requested = _parse_utc(self.requested_utc)
        if self.verdict_utc is not None and _parse_utc(self.verdict_utc) < requested:
            raise ValueError("verdict_utc is earlier than requested_utc")


class LedgerLots(NamedTuple):
    """Lots rebuilt from events, with the events that could not be used."""

    lots: list[ReviewLot]
    orphan_verdicts: int
    malformed_requests: int


def _collection(values: Any, what: str) -> list[Any]:
    """Read a collection argument once; a value that is not one (or a text or a mapping) is refused."""
    if isinstance(values, (str, bytes, dict)):
        raise ValueError(f"{what} must be a collection, got {type(values).__name__}")
    try:
        return list(values)
    except TypeError:
        raise ValueError(f"{what} must be a collection, got {type(values).__name__}") from None


def _of_repo(lots: Iterable[ReviewLot], repo: str) -> list[ReviewLot]:
    """Lots of ``repo``; repository names are compared without case, as GitHub does."""
    wanted = _require_repo(repo, "repo").casefold()
    items = _collection(lots, "lots")
    for item in items:
        if not isinstance(item, ReviewLot):
            raise ValueError(f"not a ReviewLot: {item!r}")
    return [lot for lot in items if lot.repo.casefold() == wanted]


def _waiting(lots: Iterable[ReviewLot], repo: str) -> list[ReviewLot]:
    return [lot for lot in _of_repo(lots, repo) if lot.verdict_utc is None]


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
        _require_repo(data.get("repo"), "data.repo"),
        _require_name(data.get("lot_id"), "data.lot_id"),
    )


def lots_from_events(events: Iterable[Any]) -> LedgerLots:
    """Build lots from ``review_request`` and ``review_verdict`` events, whatever their order.

    Other kinds are ignored. A missing or non-string kind, or one that differs from a known kind
    only by case or surrounding spaces, is never applied but is counted. A verdict closes a lot only
    if it is well formed and a request for the same ``(repo, lot_id)`` is open at its time;
    otherwise it counts as an orphan. A request repeated at the very time of the closing verdict
    cannot be ordered against it, so it opens a new lot that only a later verdict can close.
    """
    usable: list[tuple[datetime, int, str, str, str]] = []
    orphans = malformed = 0
    for event in _collection(events, "events"):
        kind = event.get("kind") if isinstance(event, dict) else None
        if isinstance(event, dict) and not isinstance(kind, str):
            malformed += 1
            continue
        if isinstance(kind, str) and kind not in (REQUEST_KIND, VERDICT_KIND):
            near = kind.strip().casefold()
            orphans += near == VERDICT_KIND
            malformed += near == REQUEST_KIND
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
    repeated: dict[tuple[str, str], tuple[datetime, str]] = {}  # latest duplicate request
    reopened_at: dict[tuple[str, str], datetime] = {}
    for time, is_verdict, repo, lot_id, utc in sorted(usable):
        key = (repo.casefold(), lot_id)
        if not is_verdict:
            if key not in open_at:
                open_at[key] = len(lots)
                lots.append(ReviewLot(repo, lot_id, utc, None))
            elif time > _parse_utc(lots[open_at[key]].requested_utc):
                repeated[key] = (time, utc)
        elif key in open_at and reopened_at.get(key) != time:
            index = open_at.pop(key)
            lots[index] = ReviewLot(lots[index].repo, lot_id, lots[index].requested_utc, utc)
            again = repeated.pop(key, None)
            if again is not None and again[0] == time:
                reopened_at[key] = time
                open_at[key] = len(lots)
                lots.append(ReviewLot(repo, lot_id, again[1], None))
        else:
            orphans += 1
    return LedgerLots(lots, orphans, malformed)


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def _finite(text: str) -> float:
    number = float(text)
    if not math.isfinite(number):
        raise ValueError(f"number is not finite: {text}")
    return number


def load_ledger(path: str | Path) -> list[dict[str, Any]]:
    """Read every event of a JSONL ledger. A missing file or a bad line is refused, never skipped.

    A bad line includes a duplicate key and a number that is not finite.
    """
    source = require_path(path, "path")
    try:
        text = source.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ValueError(f"ledger not found: {path}") from None
    except OSError as exc:
        raise ValueError(f"cannot read ledger {path}: {exc}") from exc
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    events: list[dict[str, Any]] = []
    for number, line in enumerate(lines, start=1):
        try:
            event = json.loads(
                line,
                object_pairs_hook=_unique_keys,
                parse_float=_finite,
                parse_constant=_finite,
            )
        except (ValueError, RecursionError) as exc:
            raise ValueError(f"ledger line {number} is not valid JSON: {exc}") from exc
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
    except (TypeError, RecursionError) as exc:
        raise ValueError(f"event is not JSON serialisable: {exc}") from exc
    target = require_path(path, "path")
    try:
        content = target.read_bytes() if target.exists() else b""
        if content and not content.endswith(b"\n"):
            raise ValueError("ledger ends in a partial line; repair it before appending")
        with target.open("a", encoding="utf-8") as handle:
            handle.write(line)
    except OSError as exc:
        raise ValueError(f"cannot append to ledger {path}: {exc}") from exc


def queue_overdue(
    lots: Iterable[ReviewLot],
    repo: str,
    now_utc: str,
    max_pending: int = DEFAULT_MAX_PENDING_REVIEWS,
    max_days: int = 7,
) -> bool:
    """True when more than ``max_pending`` lots wait and the excess is over ``max_days`` days old.

    Only the lots pending now are used. Ordered by request time, the lot at position
    ``max_pending`` marks the excess. This is not the time the queue has stayed over the cap: when
    lots rotate, a queue that was continuously over it for longer can still give False.
    A request or a verdict later than ``now_utc`` is refused.
    """
    _require_count(max_pending, "max_pending")
    _require_count(max_days, "max_days")
    if max_days > timedelta.max.days:
        raise ValueError(f"max_days is too large: {max_days}")
    now = _parse_utc(now_utc)
    own = _of_repo(lots, repo)
    if any(lot.verdict_utc is not None and _parse_utc(lot.verdict_utc) > now for lot in own):
        raise ValueError("a verdict is dated after now_utc")
    requested = sorted(_parse_utc(lot.requested_utc) for lot in own if lot.verdict_utc is None)
    if requested and requested[-1] > now:
        raise ValueError("a pending lot was requested after now_utc")
    if len(requested) <= max_pending:
        return False
    return now - requested[max_pending] > timedelta(days=max_days)


def route_with_capacity(
    prompt: str, lots: Iterable[ReviewLot], repo: str, **kwargs: Any
) -> RouteDecision:
    """Call ``route_task`` with ``pending_reviews`` counted from the lots of ``repo``."""
    if not isinstance(kwargs.get("verification_kind"), str):
        raise ValueError("verification_kind is required to apply the review capacity")
    if "pending_reviews" in kwargs:
        raise ValueError("pending_reviews is computed from the lots and cannot be supplied")
    if "max_pending_reviews" in kwargs:
        _require_count(kwargs["max_pending_reviews"], "max_pending_reviews")
    return route_task(prompt, pending_reviews=pending(lots, repo), **kwargs)
