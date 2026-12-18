"""Oracle-verified held-out pairs: for one task, an answer the oracle accepts and a near-miss it refuses.

The near-miss differs from the accepted answer by one small edit (a gate, an index, a tactic), so the pair is
length-matched by construction. Both sides are re-verified when the pair is built.
"""

from __future__ import annotations

import difflib
import json
import re
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

from agora_control.verified.tasks import Task
from agora_control.verified.verify import Toolchain, reference_answer, verify

Verifier = Callable[[Task, str, Toolchain], tuple[bool, str]]

GATE_SWAPS: tuple[tuple[str, str], ...] = (
    (r"q\.h\(", "q.x("),
    (r"q\.x\(", "q.h("),
    (r"q\.cx\(", "q.cz("),
    (r"q\.ry\(", "q.rz("),
    (r"q\.rz\(", "q.ry("),
)
LEAN_POOL: tuple[str, ...] = (
    "rfl", "simp", "decide", "omega", "trivial", "simp_arith", "constructor", "exact rfl",
    "simp [Nat.add_comm]", "induction n <;> simp", "cases n <;> rfl", "exact Nat.le_refl _",
)
# A near-miss must give a WRONG VALUE (AssertionError), not fail to run.
_CRASH = re.compile(r"Traceback|SyntaxError|NameError|TypeError|ValueError|IndexError|KeyError|AttributeError|ImportError|timeout|isolation", re.IGNORECASE)


def mutants(code: str, *, limit: int = 60) -> list[str]:
    """One-edit variants of `code`: a swapped gate, swapped control/target, or an integer literal moved by one."""
    out: list[str] = []
    for pattern, repl in GATE_SWAPS:
        for m in re.finditer(pattern, code):
            out.append(code[: m.start()] + repl + code[m.end():])
    for m in re.finditer(r"q\.cx\(([^,()]+),([^()]+)\)", code):
        out.append(code[: m.start()] + f"q.cx({m.group(2).strip()},{m.group(1).strip()})" + code[m.end():])
    for m in re.finditer(r"(?<![\w.])\d+(?![\w.])", code):
        out.append(code[: m.start()] + str(int(m.group()) + 1) + code[m.end():])
    seen: set[str] = {code}
    unique = [c for c in out if not (c in seen or seen.add(c))]
    return unique[:limit]


def length_ratio_ok(positive: str, negative: str, *, low: float = 0.75, high: float = 1.33) -> bool:
    return bool(positive) and low <= len(negative) / len(positive) <= high


def _theorem(task: Task, proof: str) -> str:
    return f"theorem t {task.check['statement']} := by\n  {proof}"


def build_pair(task: Task, tools: Toolchain, *, verifier: Verifier = verify) -> dict[str, Any] | None:
    """The accepted reference against the closest refused near-miss, or None if no honest pair exists."""
    ref = reference_answer(task)
    if not verifier(task, ref, tools)[0]:
        return None
    if task.kind == "lean":
        candidates = [p for p in LEAN_POOL if p != ref.strip()]
        render = lambda p: _theorem(task, p)  # noqa: E731
        positive = render(ref.strip())
    else:
        candidates = mutants(ref)
        render = lambda p: p  # noqa: E731
        positive = ref
    refused: list[str] = []
    for cand in candidates:
        ok, why = verifier(task, cand, tools)
        if not ok and not (task.kind == "python" and _CRASH.search(why)):
            refused.append(render(cand))
    refused = [r for r in refused if length_ratio_ok(positive, r)]
    if not refused:
        return None
    negative = min(refused, key=lambda r: abs(len(r) - len(positive)))
    return {
        "eval_id": f"EXT_{task.task_id}",
        "cluster": task.family,
        "domain": "lean4_quantum" if task.kind == "lean" else "quantum",
        "prompt": task.prompt,
        "positive": positive,
        "negative": negative,
        "oracle": {"positive": "accepted", "negative": "refused"},
    }


def dedupe(pairs: Sequence[dict[str, Any]], corpus: Iterable[str], *, threshold: float = 0.85) -> tuple[list[dict[str, Any]], int]:
    """Drop pairs whose either side is too close to any training or original held-out text."""
    texts = [t for t in corpus if t]
    kept = []
    for pair in pairs:
        near = any(
            difflib.SequenceMatcher(None, side, t).quick_ratio() >= threshold
            and difflib.SequenceMatcher(None, side, t).ratio() >= threshold
            for side in (pair["positive"], pair["negative"])
            for t in texts
        )
        if not near:
            kept.append(pair)
    return kept, len(pairs) - len(kept)


def build_pairs(
    tasks: Sequence[Task], tools: Toolchain, corpus: Iterable[str], *, verifier: Verifier = verify
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    pairs = []
    for task in tasks:
        pair = build_pair(task, tools, verifier=verifier)
        if pair:
            pairs.append(pair)
    kept, removed = dedupe(pairs, list(corpus))
    return kept, {"tasks": len(tasks), "pairs_built": len(pairs), "no_honest_pair": len(tasks) - len(pairs),
                  "removed_as_near_duplicate": removed, "pairs": len(kept),
                  "clusters": len({p["cluster"] for p in kept})}


def write_jsonl(pairs: Sequence[dict[str, Any]], path: Path) -> None:
    path.write_text("".join(json.dumps(p, ensure_ascii=False, sort_keys=True) + "\n" for p in pairs), encoding="utf-8")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
