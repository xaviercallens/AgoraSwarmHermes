"""Check review rows of a junior-loop run against the rules of a harness (runs alone, or imported).

Kept free of any other ``agora_control`` import so that it can run as a script against the frozen harness of a
run: ``python reviews_validate.py --harness-src <checkout>/src`` reads a JSON request on stdin, puts that
``src`` first on ``sys.path``, imports *its* ``agora_control.junior_loop`` and prints the list of refusals as
JSON.  Imported, :func:`check_rows` takes the harness module as an argument.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any


def _joined(old: str, new_lines: list[str]) -> str:
    return old + ("" if old.endswith("\n") or not old else "\n") + "\n".join(new_lines) + "\n"


def check_rows(jl: Any, run_dir: str | Path, kind: str, old: str, new_lines: list[str]) -> list[str]:
    """Refusals for appending ``new_lines`` to the review file of ``kind`` (``attempt1``, ``attempt2`` or
    ``merge``) whose text is ``old``.  Empty: every row is valid and the whole file still parses."""
    rd = Path(run_dir)
    errors: list[str] = []
    if kind == "merge":
        try:
            jl.parse_merge_reviews_text(_joined(old, new_lines))
        except jl.ReviewError as exc:
            errors.append(str(exc))
        return errors
    attempt = int(kind[-1])
    tasks = {t.id: t for t in jl.load_tasks(rd / "tasks.frozen.jsonl")[0]}
    tpl = {json.loads(line)["task_id"]: json.loads(line)
           for line in (rd / f"reviews_attempt{attempt}.template.jsonl").read_text().splitlines() if line.strip()}
    done = jl.parse_reviews_text(old, attempt) if old.strip() else {}
    seen: set[str] = set()
    for n, line in enumerate(new_lines, 1):
        try:
            obj = json.loads(line)
            tid = obj.get("task_id")
            if tid not in tpl:
                raise ValueError(f"{tid}: not in the template of attempt {attempt}")
            if tid in done or tid in seen:
                raise ValueError(f"{tid}: already reviewed")
            seen.add(tid)
            missing = set(tpl[tid]) - set(obj)
            if missing:
                raise ValueError(f"{tid}: lacks template keys {sorted(missing)}")
            if obj.get("candidate") != tpl[tid].get("candidate"):
                raise ValueError(f"{tid}: candidate {obj.get('candidate')} != template {tpl[tid].get('candidate')}")
            rv = jl.parse_review(obj)
            if rv.attempt != attempt:
                raise ValueError(f"{tid}: attempt {rv.attempt}")
            jl.check_review(tasks[tid], rv, tpl[tid].get("candidate"))
            if rv.feedback:
                jl.check_feedback(tasks[tid], rv.feedback)
        except Exception as exc:  # noqa: BLE001 - every refusal is reported, nothing is written
            errors.append(f"row {n}: {type(exc).__name__}: {exc}")
    if not errors:
        try:
            jl.parse_reviews_text(_joined(old, new_lines), attempt)
        except jl.ReviewError as exc:
            errors.append(str(exc))
    return errors


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2 or args[0] != "--harness-src":
        print(json.dumps(["usage: reviews_validate.py --harness-src DIR < request.json"]))
        return 2
    sys.path.insert(0, args[1])
    from agora_control import junior_loop as frozen  # noqa: PLC0415 - the frozen harness, on purpose

    req = json.loads(sys.stdin.read())
    errors = check_rows(frozen, req["run_dir"], req["kind"], req["old"], req["new_lines"])
    print(json.dumps({"errors": errors, "harness": str(Path(frozen.__file__).resolve())}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
