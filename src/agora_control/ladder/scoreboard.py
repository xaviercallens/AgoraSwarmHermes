"""Scoreboard of verified results (WP6 of docs/PLAN_VERIFICATION_LADDER.md).

One JSON object per line. Everything here is counted from the rows, never estimated:
a result that no verifier judged (``accepted`` is None) is neither accepted nor rejected.
"""

from __future__ import annotations

from datetime import datetime
import json
import math
from pathlib import Path
import re
from typing import Iterable, Mapping

from agora_control.ladder._validate import require_path
from agora_control.routing import VERIFICATION_LEVELS

ROW_FIELDS = (
    "model",
    "family",
    "task_type",
    "verification_kind",
    "accepted",
    "canary_found",
    "cost_usd",
    "utc",
)
# The task types of the plan (TaskCard, WP7). A closed list: a typo must not open a new column.
TASK_TYPES = (
    "recompute",
    "code_with_tests",
    "lean_proof",
    "literature",
    "specification",
    "hand_proof",
    "final_audit",
)
# One accepted form on every supported Python: fromisoformat alone differs between versions.
_UTC_FORM = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.([0-9]{3}){1,2})?(Z|\+00:00)")
# Families are lower-case identifiers, so that a change of case cannot open a second family.
_FAMILY_FORM = re.compile(r"[a-z][a-z0-9_]*")
SUMMARY_FIELDS = (
    "rows",
    "accepted",
    "rejected",
    "acceptance_rate",
    "canary_found",
    "canary_planted",
    "cost_usd_total",
    "cost_usd_per_accepted",
)


def _check_name(field: str, value: object) -> None:
    if not isinstance(value, str) or not value or value != value.strip() or not value.isprintable():
        raise ValueError(f"{field} must be a non-empty printable string without outer spaces: {value!r}")


def _check_family(field: str, value: object) -> None:
    if not isinstance(value, str) or not _FAMILY_FORM.fullmatch(value):
        raise ValueError(f"{field} must be a lower-case identifier: {value!r}")


def _check_utc(value: object) -> None:
    if not isinstance(value, str) or not _UTC_FORM.fullmatch(value):
        raise ValueError(f"utc must be YYYY-MM-DDTHH:MM:SS[.fff[fff]] followed by Z or +00:00: {value!r}")
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"utc is not a real date and time: {value!r}") from exc


def _check_cost(value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"cost_usd must be a number: {value!r}")
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite or value < 0:
        raise ValueError(f"cost_usd must be finite and >= 0: {value!r}")


def _validate_row(row: object) -> dict:
    """Return a copy of a valid row, or raise ValueError."""
    if not isinstance(row, Mapping):
        raise ValueError(f"a row must be a mapping: {type(row).__name__}")
    if set(row) != set(ROW_FIELDS):
        raise ValueError(f"a row has exactly the fields {list(ROW_FIELDS)}, got {sorted(map(str, row))}")
    _check_name("model", row["model"])
    _check_family("family", row["family"])
    if row["task_type"] not in TASK_TYPES:
        raise ValueError(f"unknown task_type: {row['task_type']!r}")
    kind = row["verification_kind"]
    if not isinstance(kind, str) or kind not in VERIFICATION_LEVELS:
        raise ValueError(f"unknown verification_kind: {kind!r}")
    for field in ("accepted", "canary_found"):
        if row[field] is not None and not isinstance(row[field], bool):
            raise ValueError(f"{field} must be True, False or None: {row[field]!r}")
    _check_cost(row["cost_usd"])
    _check_utc(row["utc"])
    return {field: row[field] for field in ROW_FIELDS}


def _validate_rows(rows: Iterable[Mapping]) -> list[dict]:
    """Validate every row and refuse a model that appears under two families."""
    try:
        items = list(rows)
    except TypeError:
        raise ValueError(f"rows must be an iterable of mappings, got {type(rows).__name__}") from None
    checked = [_validate_row(row) for row in items]
    families: dict[str, str] = {}
    for row in checked:
        known = families.setdefault(row["model"], row["family"])
        if known != row["family"]:
            raise ValueError(f"model {row['model']!r} appears under two families: {known!r}, {row['family']!r}")
    return checked


def append_row(path: str | Path, row: Mapping) -> None:
    """Validate one row and append it to the JSONL file.

    Nothing is written when the row is refused, when the file is already unreadable, or when
    the file with the new row would be refused by ``load_rows``.
    """
    checked = _validate_row(row)
    line = json.dumps(checked, allow_nan=False) + "\n"
    target = require_path(path, "path")
    if target.exists():
        _validate_rows(load_rows(target) + [checked])
    try:
        with target.open("a", encoding="utf-8") as handle:
            handle.write(line)
    except OSError as exc:
        raise ValueError(f"cannot append to the scoreboard file: {exc.strerror or type(exc).__name__}") from None


def _unique_keys(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate field in a row")
    return result


def load_rows(path: str | Path) -> list[dict]:
    """Read and validate every row. A missing file or any bad line refuses the whole file."""
    source = require_path(path, "path")
    try:
        text = source.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ValueError("scoreboard file not found") from exc
    except OSError as exc:  # a directory, or a file that cannot be read
        raise ValueError(f"cannot read the scoreboard file: {exc.strerror or type(exc).__name__}") from None
    if text and not text.endswith("\n"):
        raise ValueError("the scoreboard ends with an incomplete line")
    rows = []
    for number, line in enumerate(text.split("\n")[:-1], start=1):
        try:
            rows.append(_validate_row(json.loads(line, object_pairs_hook=_unique_keys)))
        except (ValueError, RecursionError) as exc:
            raise ValueError(f"line {number}: {exc}") from exc
    return _validate_rows(rows)


def summarise(rows: Iterable[Mapping]) -> dict[tuple[str, str], dict]:
    """Count the rows of each (model, task_type) pair."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for row in _validate_rows(rows):
        groups.setdefault((row["model"], row["task_type"]), []).append(row)
    summary = {}
    for key in sorted(groups):
        group = groups[key]
        accepted = sum(row["accepted"] is True for row in group)
        rejected = sum(row["accepted"] is False for row in group)
        judged = accepted + rejected
        try:
            cost = math.fsum(row["cost_usd"] for row in group)
        except OverflowError as exc:
            raise ValueError(f"total cost of {key} is not finite") from exc
        summary[key] = {
            "rows": len(group),
            "accepted": accepted,
            "rejected": rejected,
            "acceptance_rate": accepted / judged if judged else None,
            "canary_found": sum(row["canary_found"] is True for row in group),
            "canary_planted": sum(row["canary_found"] is not None for row in group),
            "cost_usd_total": cost,
            # All the money spent on the pair, rejected and unjudged rows included.
            "cost_usd_per_accepted": cost / accepted if accepted else None,
        }
    return summary


def accepted_local_ratio(
    rows: Iterable[Mapping], local_families: Iterable[str] = ("local_open_weight",)
) -> float | None:
    """Share of the accepted results that come from a local family; None when nothing was accepted."""
    if isinstance(local_families, str):
        raise ValueError("local_families must be a collection of family names, not a string")
    try:
        local = tuple(local_families)
    except TypeError:
        raise ValueError(f"local_families must be a collection of family names, got {type(local_families).__name__}") from None
    if not local:
        raise ValueError("local_families is empty")
    for family in local:
        _check_family("local family", family)
    accepted = [row for row in _validate_rows(rows) if row["accepted"] is True]
    if not accepted:
        return None
    return sum(row["family"] in local for row in accepted) / len(accepted)


def ready_for_learned_router(rows: Iterable[Mapping], min_per_task_type: int = 200) -> dict[str, bool]:
    """For each task type present in the rows: are there enough judged results to learn a router?"""
    if isinstance(min_per_task_type, bool) or not isinstance(min_per_task_type, int) or min_per_task_type < 1:
        raise ValueError(f"min_per_task_type must be a positive integer: {min_per_task_type!r}")
    judged: dict[str, int] = {}
    for row in _validate_rows(rows):
        judged[row["task_type"]] = judged.get(row["task_type"], 0) + (row["accepted"] is not None)
    return {task_type: judged[task_type] >= min_per_task_type for task_type in sorted(judged)}


def _cell(field: str, value: object) -> str:
    if value is None:
        return "none"
    # Only the rate is rounded. Money is counted, so it is shown in full.
    if field == "acceptance_rate":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"acceptance_rate must be a number or None: {value!r}")
        return f"{value:.6g}"
    # A cell stays on one line: every character that does not print (newline, tab, line separator,
    # zero-width) becomes a space. Then the two characters that would end or split a cell are escaped.
    text = "".join(char if char.isprintable() else " " for char in str(value))
    return text.replace("\\", "\\\\").replace("|", "\\|")


def _summary_items(summary: object) -> list[tuple[tuple[str, str], Mapping]]:
    """The ``(model, task_type)`` pairs of a summary with their stats, sorted; anything else is refused."""
    if not isinstance(summary, Mapping):
        raise ValueError(f"summary must be a mapping, got {type(summary).__name__}")
    items = []
    for key, stats in summary.items():
        if not (isinstance(key, tuple) and len(key) == 2 and all(isinstance(part, str) and part.strip() for part in key)):
            raise ValueError(f"a summary key must be a (model, task_type) pair of non-blank strings: {key!r}")
        if not isinstance(stats, Mapping) or set(stats) != set(SUMMARY_FIELDS):
            raise ValueError(f"the summary of {key} does not have the fields {list(SUMMARY_FIELDS)}")
        items.append((key, stats))
    return sorted(items, key=lambda item: item[0])


def render_markdown(summary: Mapping[tuple[str, str], Mapping]) -> str:
    """Render the result of ``summarise`` as a markdown table.

    A model or task name cannot break the table: ``|`` and ``\\`` are escaped, and a newline or any other
    character that does not print is replaced by a space.
    """
    header = ("model", "task_type") + SUMMARY_FIELDS
    lines = [
        "| " + " | ".join(header) + " |",
        "|" + " --- |" * len(header),
    ]
    for (model, task_type), stats in _summary_items(summary):
        values = [model, task_type] + [stats[field] for field in SUMMARY_FIELDS]
        lines.append("| " + " | ".join(_cell(field, value) for field, value in zip(header, values)) + " |")
    return "\n".join(lines) + "\n"
