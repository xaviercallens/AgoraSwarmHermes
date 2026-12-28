"""An append-only record of what the hourly loop and its listener did: one JSON object per line, written under a file lock.

Caps (per day, per repository) and the memory of what was already tried are read from it, so a restart or a second process cannot forget them.
Nothing here is ever edited or deleted.
"""

from __future__ import annotations

import datetime as dt
import fcntl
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
            seq = len(self.rows()) + 1
            entry = {"seq": seq, "kind": kind, "ts": now.astimezone(dt.timezone.utc).isoformat(timespec="seconds"), **row}
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
                f.flush()
                os.fsync(f.fileno())
        return entry

    def rows(self, kind: str | None = None) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        out = [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]
        return [r for r in out if kind is None or r["kind"] == kind]

    def since(self, kind: str, now: dt.datetime, hours: float = 24.0, **where: Any) -> list[dict[str, Any]]:
        cutoff = now - dt.timedelta(hours=hours)
        return [r for r in self.rows(kind) if dt.datetime.fromisoformat(r["ts"]) > cutoff and all(r.get(k) == v for k, v in where.items())]

    def tried(self) -> Counter[str]:
        """How many times each finding key was attempted (any outcome that spent a model call)."""
        return Counter(r["finding"]["key"] for r in self.rows("attempt") if r.get("finding") and r.get("outcome") != "gpu_busy")

    def last_attempt(self) -> dict[str, str]:
        """Repository -> time of its latest attempt, to rotate through repositories."""
        out: dict[str, str] = {}
        for r in self.rows("attempt"):
            out[r["repo"]] = r["ts"]
        return out

    def pr_record(self, repo: str, number: int) -> dict[str, Any] | None:
        for r in reversed(self.rows("attempt")):
            if r["repo"] == repo and r.get("pr_number") == number:
                return r
        return None
