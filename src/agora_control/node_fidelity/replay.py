"""Replay of a result produced outside Lean (a toy model, an exact instance) by someone else than its author.

The reference result and the replayed one are compared leaf by leaf. Timing fields are ignored; every other difference is written, not
explained away. Minimum counts (for example "at least 100 draws of index >= q^3") are checked on the replayed result, because a replay that
passes with too few draws shows nothing. A comparison of zero leaves is `not_run`, never "identical" (E5).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import time

IGNORED_KEYS = frozenset({"seconds", "wall_s", "wall_seconds", "duration_s", "elapsed_s", "time", "timestamp", "date", "generated_at"})


def _leaves(doc: object, path: tuple[str, ...], ignore: frozenset[str], out: dict[str, object]) -> None:
    if isinstance(doc, dict):
        for key, value in doc.items():
            if key not in ignore:
                _leaves(value, (*path, str(key)), ignore, out)
    elif isinstance(doc, list):
        for i, value in enumerate(doc):
            _leaves(value, (*path, f"[{i}]"), ignore, out)
    else:
        out["/".join(path)] = doc


def differences(reference: object, produced: object, *, ignore: frozenset[str] = IGNORED_KEYS) -> tuple[int, list[dict]]:
    """(number of leaves compared, differences). A leaf missing on one side is a difference; so is a changed value or type."""
    ref: dict[str, object] = {}
    new: dict[str, object] = {}
    _leaves(reference, (), ignore, ref)
    _leaves(produced, (), ignore, new)
    diffs: list[dict] = []
    for key in sorted(ref.keys() | new.keys()):
        if key not in new:
            diffs.append({"path": key, "kind": "missing_in_replay", "reference": ref[key]})
        elif key not in ref:
            diffs.append({"path": key, "kind": "extra_in_replay", "replay": new[key]})
        elif ref[key] != new[key] or type(ref[key]) is not type(new[key]):
            diffs.append({"path": key, "kind": "changed", "reference": ref[key], "replay": new[key]})
    return len(ref.keys() | new.keys()), diffs


def lookup(doc: object, path: str) -> object:
    """Value at a `/`-separated path of keys (list items as `[i]`); KeyError when absent."""
    cur = doc
    for part in path.split("/"):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.startswith("[") and part.endswith("]") and part[1:-1].isdigit() and int(part[1:-1]) < len(cur):
            cur = cur[int(part[1:-1])]
        else:
            raise KeyError(path)
    return cur


def check_minimums(produced: object, minimums: dict[str, float]) -> list[dict]:
    out = []
    for path, minimum in minimums.items():
        try:
            value = lookup(produced, path)
        except KeyError:
            out.append({"path": path, "minimum": minimum, "value": None, "ok": False, "why": "path not found"})
            continue
        ok = isinstance(value, (int, float)) and not isinstance(value, bool) and value >= minimum
        out.append({"path": path, "minimum": minimum, "value": value, "ok": ok, "why": "" if ok else "below the minimum or not a number"})
    return out


def compare_files(reference: Path, produced: Path, *, minimums: dict[str, float] | None = None) -> dict:
    """Exit code 0: identical and every minimum met. 1: any difference or unmet minimum (all written). 2: nothing compared (not_run)."""
    try:
        ref_doc = json.loads(reference.read_text(encoding="utf-8"))
        new_doc = json.loads(produced.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"status": "not_run", "exit_code": 2, "leaves_compared": 0, "differences": [], "minimums": [], "why": f"{type(exc).__name__}: {exc}"}
    compared, diffs = differences(ref_doc, new_doc)
    mins = check_minimums(new_doc, minimums or {})
    if compared == 0:
        return {"status": "not_run", "exit_code": 2, "leaves_compared": 0, "differences": [], "minimums": mins, "why": "no value to compare (E5)"}
    unmet = [m for m in mins if not m["ok"]]
    code = 1 if diffs or unmet else 0
    return {
        "status": "identical" if code == 0 else "differs",
        "exit_code": code,
        "leaves_compared": compared,
        "differences": diffs,
        "minimums": mins,
        "why": "",
    }


def run_producer(command: list[str], out_dir: Path, *, timeout_s: float = 3600.0) -> dict:
    """Run a result-producing command with `out_dir` (new, empty) as its working directory: a replay never overwrites the reference."""
    if out_dir.exists() and any(out_dir.iterdir()):
        raise FileExistsError(f"{out_dir} is not empty: a run writes into a new directory")
    out_dir.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    env = {**os.environ, "CUDA_VISIBLE_DEVICES": ""}
    try:
        proc = subprocess.run(command, cwd=out_dir, capture_output=True, text=True, timeout=timeout_s, env=env, check=False)
    except subprocess.TimeoutExpired:
        return {"returncode": None, "timed_out": True, "seconds": round(time.monotonic() - start, 1), "stdout_tail": "", "stderr_tail": ""}
    except OSError as exc:
        return {"returncode": None, "timed_out": False, "seconds": 0.0, "stdout_tail": "", "stderr_tail": f"{type(exc).__name__}: {exc}"}
    return {"returncode": proc.returncode, "timed_out": False, "seconds": round(time.monotonic() - start, 1), "stdout_tail": proc.stdout[-2000:], "stderr_tail": proc.stderr[-2000:]}
