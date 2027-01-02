"""An append-only record of what the hourly loop and its listener did: one JSON object per line, written under a file lock.

Caps (per day, per repository) and the memory of what was already tried are read from it, so a restart or a second process cannot forget them.
Nothing here is ever edited or deleted.
"""

from __future__ import annotations

import datetime as dt
from agora_control import _flock as fcntl
import json
import os
from collections import Counter
from pathlib import Path
from typing import Any


class Ledger:
    def __init__(self, directory: Path) -> None:
        self.dir = directory
        self.path = directory / "ledger.jsonl"

    def append(self, kind: str, now: dt.datetime, **row: Any) -> dict[str, Any]:
        self.dir.mkdir(parents=True, exist_ok=True)
        with (self.dir / "ledger.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            seq = len(self.rows(include_void=True)) + 1
            entry = {"seq": seq, "kind": kind, "ts": now.astimezone(dt.timezone.utc).isoformat(timespec="seconds"), **row}
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
                f.flush()
                os.fsync(f.fileno())
        return entry

    def rows(self, kind: str | None = None, *, include_void: bool = False) -> list[dict[str, Any]]:
        """Rows in order. A row named by a later `void` row is left out (unless `include_void`): the record is retracted, never erased."""
        if not self.path.exists():
            return []
        out = [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]
        voided = set() if include_void else {s for r in out if r["kind"] == "void" for s in r.get("seqs", [])}
        return [r for r in out if (kind is None or r["kind"] == kind) and r["seq"] not in voided]

    def void(self, seqs: list[int], reason: str, now: dt.datetime) -> dict[str, Any]:
        """Retract rows that should never have been written (for example by a dry run). They stay in the file, and so does the reason."""
        known = {r["seq"] for r in self.rows(include_void=True)}
        if not seqs or not set(seqs) <= known or not reason.strip():
            raise ValueError("void needs existing row numbers and a reason")
        return self.append("void", now, seqs=sorted(set(seqs)), reason=reason)

    def since(self, kind: str, now: dt.datetime, hours: float = 24.0, **where: Any) -> list[dict[str, Any]]:
        cutoff = now - dt.timedelta(hours=hours)
        return [r for r in self.rows(kind) if dt.datetime.fromisoformat(r["ts"]) > cutoff and all(r.get(k) == v for k, v in where.items())]

    def failed_files(self, now: dt.datetime, days: float = 7.0, limit: int = 2) -> set[tuple[str, str]]:
        """(repository, file) pairs where the junior failed `limit` times in the last `days`: the loop leaves them alone for a while."""
        n = Counter((r["repo"], r["finding"]["file"]) for r in self.since("attempt", now, days * 24) if r.get("outcome") == "junior_failed" and r.get("finding") and not r.get("dry_run"))
        return {k for k, v in n.items() if v >= limit}

    def tried(self) -> Counter[str]:
        """How many times each finding key was attempted (any outcome that spent a model call)."""
        return Counter(r["finding"]["key"] for r in self.rows("attempt") if r.get("finding") and r.get("outcome") != "gpu_busy" and not r.get("dry_run"))

    def last_attempt(self) -> dict[str, str]:
        """Repository -> time of its latest attempt, to rotate through repositories."""
        out: dict[str, str] = {}
        for r in self.rows("attempt"):
            if not r.get("dry_run"):
                out[r["repo"]] = r["ts"]
        return out

    def pr_record(self, repo: str, number: int) -> dict[str, Any] | None:
        for r in reversed(self.rows("attempt")):
            if r["repo"] == repo and r.get("pr_number") == number:
                return r
        return None
