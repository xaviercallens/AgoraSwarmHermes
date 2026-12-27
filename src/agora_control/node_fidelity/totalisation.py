"""Totalisation traps: places where Lean (Mathlib) gives a total function a junk value instead of an error.

`x / 0 = 0`, `√(-1) = 0`, a non-summable `tsum` is `0`, `Nat.card` of an infinite type is `0`, `Nat` subtraction stops at `0`. A statement or a
definition that goes through one of them can say less than it seems to (`Nat.card S ≤ 3` holds for an infinite `S`).

This is a syntactic scan. It lists **candidates** with the reason each one matters, and it checks, for names given by the reader, whether a
guard sentence appears in the same declaration. It does not type-check, it does not decide that a use is wrong, and it fixes nothing.
Absence rule (E5): a scan of zero declarations is `not_run` (exit 2), never clean.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
import subprocess

from agora_control.node_fidelity.lean_source import Decl, identifiers

# (id, regex, what the junk value is)
GENERIC_PATTERNS: tuple[tuple[str, str, str], ...] = (
    ("division", r"(?<![\\/])/(?![\\/\-])", "x / 0 = 0 in a field; integer and natural division rounds"),
    ("inverse", r"⁻¹", "0⁻¹ = 0"),
    ("sqrt", r"\bReal\.sqrt\b|√", "the square root of a negative number is 0"),
    ("log", r"\bReal\.log(?:b)?\b", "log 0 = 0 and log of a negative number is log of its absolute value"),
    ("tsum", r"\btsum\b|∑'", "a sum that does not converge is 0"),
    ("integral", r"\bMeasureTheory\.integral\b|\bintegral\b|∫", "an integral of a non-integrable function is 0"),
    ("deriv", r"\bfderiv\b|\bderiv\b", "the derivative of a non-differentiable function is 0"),
    ("card_infinite", r"\bNat\.card\b|\bSet\.ncard\b|\bCardinal\.toNat\b", "the cardinality of an infinite set is 0"),
    ("finrank", r"\bModule\.finrank\b|\bfinrank\b", "the dimension of an infinite-dimensional space is 0"),
    ("order_of", r"\borderOf\b", "an element of infinite order has order 0"),
    ("supremum", r"\bsSup\b|\bsInf\b|⨆|⨅", "the supremum of an unbounded or empty set of reals is 0"),
    ("nat_pred_sub", r"\bNat\.sub\b|\bNat\.pred\b|\.pred\b", "natural subtraction stops at 0"),
    ("to_nat", r"\bInt\.toNat\b|\.toNat\b", "a negative integer becomes 0"),
    ("get_default", r"\.getD\b|\bget!|\.head!|\.getLast!|\]!", "a missing element becomes a default value (or a panic)"),
    ("choice", r"\bClassical\.choose\b|\bClassical\.epsilon\b|\bClassical\.arbitrary\b|\bNonempty\.some\b|\bdefault\b", "an arbitrary value when nothing is available"),
    ("else_zero", r"\belse\s+(?:0|\(0\)|⊥|1)\b", "a branch that returns a constant when its condition fails"),
    ("val_of_zero", r"\bpadicValNat\b|\bpadicValInt\b|\bpadicValRat\b|\bmultiplicity\b|\bNat\.log\b|\bNat\.sqrt\b|\.natDegree\b", "0 for the zero element, or for an out-of-range argument"),
)
_COMPILED = tuple((i, re.compile(p), why) for i, p, why in GENERIC_PATTERNS)


@dataclass(frozen=True)
class Finding:
    decl: str
    file: str
    line: int
    pattern: str
    why: str
    snippet: str


@dataclass
class NamedUse:
    name: str
    guard: str
    decl: str
    file: str
    line: int
    guard_found: bool


@dataclass
class ScanResult:
    subjects_scanned: int
    findings: list[Finding] = field(default_factory=list)
    named_uses: list[NamedUse] = field(default_factory=list)
    named_without_use: list[str] = field(default_factory=list)

    @property
    def unguarded(self) -> list[NamedUse]:
        return [u for u in self.named_uses if not u.guard_found]

    @property
    def exit_code(self) -> int:
        if self.subjects_scanned <= 0:
            return 2
        return 1 if self.unguarded else 0

    @property
    def status(self) -> str:
        return {0: "scanned_no_unguarded_named_use", 1: "unguarded_named_use", 2: "not_run"}[self.exit_code]


def _normalise(text: str) -> str:
    return " ".join(text.split())


def scan(decls: list[Decl], *, named: dict[str, str] | None = None) -> ScanResult:
    """Scan declarations for the generic patterns, and for every use of each `named` function (`name -> guard sentence`).

    A guard counts as found when its text (whitespace collapsed) appears in the same declaration as the use, outside the definition of the
    name itself. That is a reading aid, not a proof that the guard really protects the use.
    """
    named = named or {}
    result = ScanResult(subjects_scanned=len(decls))
    used: set[str] = set()
    for d in decls:
        flat = _normalise(d.text)
        for offset, line in enumerate(d.text.splitlines()):
            for pid, rx, why in _COMPILED:
                if rx.search(line):
                    result.findings.append(Finding(d.name, d.file, d.start + offset, pid, why, line.strip()[:160]))
        for name, guard in named.items():
            short = name.split(".")[-1]
            if d.short.split(".")[-1] == short:
                continue
            for offset, line in enumerate(d.text.splitlines()):
                if any(tok == name or tok.split(".")[-1] == short for tok in identifiers(line)):
                    used.add(name)
                    result.named_uses.append(NamedUse(name, guard, d.name, d.file, d.start + offset, _normalise(guard) in flat))
    result.named_without_use = sorted(set(named) - used)
    return result


def run_external_linter(command: list[str], target: str, *, timeout_s: float = 600.0) -> dict:
    """Run a linter someone installed, on one file, and record what it said. If there is none, the caller records `not_done`."""
    try:
        proc = subprocess.run([*command, target], capture_output=True, text=True, timeout=timeout_s, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"state": "not_run", "reason": f"{type(exc).__name__}: {exc}"}
    return {"state": "ran", "exit_code": proc.returncode, "stdout_tail": proc.stdout[-2000:], "stderr_tail": proc.stderr[-2000:]}


def to_dict(result: ScanResult) -> dict:
    return {
        "status": result.status,
        "exit_code": result.exit_code,
        "subjects_scanned": result.subjects_scanned,
        "named_uses": [u.__dict__ for u in result.named_uses],
        "named_without_use": result.named_without_use,
        "unguarded_named_uses": len(result.unguarded),
        "generic_candidates": [f.__dict__ for f in result.findings],
        "note": "candidates for a human to read; nothing here says a use is wrong, and nothing was changed",
    }
