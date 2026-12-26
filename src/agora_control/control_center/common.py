"""What the control-center tools share: the control root, the owner's authorisation, off switches, run files."""

from __future__ import annotations

import datetime as dt
import json
import os
from dataclasses import dataclass
from pathlib import Path

from agora_control import junior_loop as jl

ENV_CONTROL_DIR = "AGORA_CONTROL_DIR"


class NotAuthorised(RuntimeError):
    """The owner's authorisation is missing or malformed: the tool does nothing (exit 2)."""


class AuthorisationEnded(NotAuthorised):
    """The owner's authorisation has ended: the tool does nothing (exit 0; the timer can be disabled)."""


def control_dir(explicit: str | Path | None = None) -> Path:
    """The control root: ``explicit`` (an option), else ``$AGORA_CONTROL_DIR``.  No default of its own."""
    value = explicit or os.environ.get(ENV_CONTROL_DIR)
    if not value:
        raise ValueError(f"give --control-dir or set {ENV_CONTROL_DIR}")
    return Path(value)


@dataclass(frozen=True)
class Authorisation:
    """The owner's word a tool acts on: who gave it, and until when (UTC).  Every tool that merges, writes a
    merge row, updates a branch or lifts a stop needs one; nothing is done after ``until``."""

    by: str
    until: dt.datetime

    @classmethod
    def parse(cls, by: str | None, until: str | None) -> Authorisation:
        if not by or not by.strip():
            raise NotAuthorised("--authorised-by is needed: whose word this tool acts on")
        try:
            end = jl.parse_utc(str(until))
        except ValueError as exc:
            raise NotAuthorised("--authorised-until is needed, ISO-8601 UTC ending with +00:00") from exc
        return cls(by.strip(), end)

    def check(self, now: dt.datetime) -> None:
        if now >= self.until:
            raise AuthorisationEnded(f"the authorisation of {self.by} ended at {jl.iso_utc(self.until)}: nothing done")


def switched_off(ops_dir: Path, *names: str) -> str | None:
    """The first off switch present (``PAUSE`` is always read), or None."""
    for name in ("PAUSE", *names):
        if (ops_dir / name).exists():
            return name
    return None


def log_line(path: Path, now: dt.datetime, msg: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        fh.write(f"{jl.iso_utc(now)} {msg}\n")


def merge_reviews(run_dir: Path) -> dict[str, jl.MergeReview]:
    """The latest merge row of each task of a run (``jl.parse_merge_reviews_text``: a malformed file raises)."""
    f = Path(run_dir) / "reviews_merge.jsonl"
    return jl.parse_merge_reviews_text(f.read_text()) if f.exists() else {}


def run_loop(run_dir: Path) -> int:
    return int(json.loads((Path(run_dir) / "tasks.lock.json").read_text())["summary"]["loop"])


def task_of_branch(branch: str) -> tuple[int, str] | None:
    """(loop, task id) of a loop branch ``agora/junior/L<loop>-<task id>``."""
    if not jl.BRANCH_RE.match(branch):
        return None
    loop, _, tid = branch[len("agora/junior/L"):].partition("-")
    return int(loop), tid
