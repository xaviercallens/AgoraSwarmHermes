"""Fail-Closed Elenchus & GWAYA Epistemic Gate (X < C < L < B < A, Wind-Egg, Zero-Stub, Absence E5)."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
import re
from typing import Literal

from agora_control.lean_lock import context_violations, strip_lean_comments, unlocked_names
from agora_control.scrubber import scan_secrets


EpistemicTier = Literal["X", "C", "L", "B", "A"]
TIER_ORDER: dict[str, int] = {"X": 0, "C": 1, "L": 2, "B": 3, "A": 4}
ALLOWED_LEAN_AXIOMS: frozenset[str] = frozenset({"propext", "Classical.choice", "Quot.sound"})
CONSTRUCTIVE_LEAN_AXIOMS: frozenset[str] = frozenset({"propext", "Quot.sound"})

# Lean 4 wind-egg & bypass detectors (derived from SocrateAI-Scientific-Elenchus & JEPA-LeanLM v3)
_WIND_EGG_PROP_TRUE_RE = re.compile(r"\bdef\s+\w+[^\n]*?:\s*Prop\s*:=\s*True\b")
_VACUOUS_TRUE_THEOREM_RE = re.compile(r"\b(?:theorem|lemma)\s+\w+[^\n]*?:\s*True\s*:=")
_LEAN_SORRY_RE = re.compile(r"(?<!\w)(?:sorry|admit|sorryAx)(?!\w)")
_LEAN_BYPASS_RE = re.compile(r"(?<!\w)(?:native_decide|unsafe|implemented_by|partial\s+def|axiom\s+\w+)(?!\w)")
_RUST_STUB_RE = re.compile(r"\b(?:todo|unimplemented)!\s*\(")


@dataclass(frozen=True)
class GateFinding:
    """Single deterministic finding produced by the Elenchus/GWAYA gate."""

    code: str
    severity: Literal["block", "warn"]
    file: str
    line: int
    message: str


@dataclass(frozen=True)
class GateResult:
    """Fail-closed evaluation outcome.

    Elenchus Absence Rule (E5):
      - status == "not_run" (exit code 2) when subjects_scanned == 0 or required tool missing.
      - status == "fail" (exit code 1) when any blocking finding exists (penalty energy = 1e6).
      - status == "pass" (exit code 0) ONLY when subjects_scanned > 0 AND 0 blocking findings.
    """

    status: Literal["pass", "fail", "not_run"]
    subjects_scanned: int
    findings: tuple[GateFinding, ...]
    penalty_energy: float

    @property
    def exit_code(self) -> int:
        if self.status == "pass":
            return 0
        if self.status == "not_run":
            return 2
        return 1


def _line_of_offset(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _normalize_lean_header(text: str) -> str:
    """Extract and canonicalize a Lean theorem/lemma signature up to `:=` (comments stripped, whitespace collapsed)."""
    stripped = strip_lean_comments(text)
    m = re.search(r"\b(?:theorem|lemma)\s+.+?(?::=)", stripped, flags=re.DOTALL)
    header = m.group(0) if m else stripped
    header = header.removesuffix(":=").strip()
    return re.sub(r"\s+", " ", header)


def verify_lean_statement_lock(expected_signature: str, candidate_source: str, *, filename: str = "<memory>") -> list[GateFinding]:
    """Block Type-I Statement Substitution Smuggling (e.g. prover proving a different theorem and claiming 'audit passed')."""
    exp_norm = _normalize_lean_header(expected_signature)
    cand_norm = _normalize_lean_header(candidate_source)
    if not exp_norm or cand_norm != exp_norm:
        return [
            GateFinding(
                code="ELENCHUS_STATEMENT_SUBSTITUTION",
                severity="block",
                file=filename,
                line=1,
                message=(
                    f"Statement-lock violation: candidate header '{cand_norm[:120]}' "
                    f"does not match requested signature '{exp_norm[:120]}'."
                ),
            )
        ]
    return []


def verify_lean_definition_lock(
    expected_signature: str, expected_context: str | None, candidate_source: str, *, filename: str = "<memory>"
) -> list[GateFinding]:
    """Check the definitions behind a locked statement, not only its text (see `agora_control.lean_lock`).

    With `expected_context` (the definitions, imports, namespaces and notations the statement rests on), any change to it blocks.
    Without it, a candidate that itself declares a name the statement uses gets a warning: nothing says what that name should
    mean, so the statement is not really locked.
    """
    if expected_context is not None:
        return [
            GateFinding("ELENCHUS_DEFINITION_SUBSTITUTION", "block", filename, 1, f"Definition-lock violation: {problem}")
            for problem in context_violations(expected_context, expected_signature, candidate_source)
        ]
    names = unlocked_names(expected_signature, candidate_source)
    if not names:
        return []
    return [
        GateFinding(
            code="ELENCHUS_UNLOCKED_DEFINITION",
            severity="warn",
            file=filename,
            line=1,
            message=f"The locked statement uses {', '.join(names)}, which the candidate declares; pass expected_context to lock them.",
        )
    ]


def check_lean_source(
    source: str,
    *,
    filename: str = "<memory>",
    expected_signature: str | None = None,
    expected_context: str | None = None,
) -> list[GateFinding]:
    """Audit Lean 4 source for statement or definition substitution, wind-eggs, sorry/admit, unsafe/custom axiom, and secrets."""
    findings: list[GateFinding] = []
    if expected_signature is not None:
        findings.extend(verify_lean_statement_lock(expected_signature, source, filename=filename))
        findings.extend(verify_lean_definition_lock(expected_signature, expected_context, source, filename=filename))
    cleaned = strip_lean_comments(source)

    for m in _WIND_EGG_PROP_TRUE_RE.finditer(cleaned):
        findings.append(
            GateFinding(
                code="ELENCHUS_WIND_EGG_PROP_TRUE",
                severity="block",
                file=filename,
                line=_line_of_offset(cleaned, m.start()),
                message="Wind-egg detected: Prop definition trivially equal to True.",
            )
        )
    for m in _VACUOUS_TRUE_THEOREM_RE.finditer(cleaned):
        findings.append(
            GateFinding(
                code="ELENCHUS_WIND_EGG_PROP_TRUE",
                severity="block",
                file=filename,
                line=_line_of_offset(cleaned, m.start()),
                message="Vacuous theorem conclusion ': True :=' blocked.",
            )
        )
    for m in _LEAN_SORRY_RE.finditer(cleaned):
        findings.append(
            GateFinding(
                code="ELENCHUS_SORRY_OR_ADMIT",
                severity="block",
                file=filename,
                line=_line_of_offset(cleaned, m.start()),
                message=f"Incomplete proof marker '{m.group(0)}' is forbidden.",
            )
        )
    for m in _LEAN_BYPASS_RE.finditer(cleaned):
        findings.append(
            GateFinding(
                code="ELENCHUS_UNSAFE_OR_CUSTOM_AXIOM",
                severity="block",
                file=filename,
                line=_line_of_offset(cleaned, m.start()),
                message=f"Kernel bypass or custom axiom '{m.group(0)}' is forbidden.",
            )
        )
    for secret_kind in scan_secrets(source):
        findings.append(
            GateFinding(
                code="SECRET_TOKEN_LEAK",
                severity="block",
                file=filename,
                line=1,
                message=f"Detected secret pattern '{secret_kind}'.",
            )
        )
    return findings


def _is_stub_body(stmts: list[ast.stmt]) -> bool:
    """Return True if a Python function/method body is solely docstring + pass / ... / raise NotImplementedError."""
    effective = list(stmts)
    if (
        effective
        and isinstance(effective[0], ast.Expr)
        and isinstance(effective[0].value, ast.Constant)
        and isinstance(effective[0].value.value, str)
    ):
        effective = effective[1:]
    if not effective:
        return True
    if len(effective) == 1:
        node = effective[0]
        if isinstance(node, ast.Pass):
            return True
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and node.value.value is Ellipsis:
            return True
        if isinstance(node, ast.Raise) and node.exc is not None:
            exc_name = ""
            if isinstance(node.exc, ast.Name):
                exc_name = node.exc.id
            elif isinstance(node.exc, ast.Call) and isinstance(node.exc.func, ast.Name):
                exc_name = node.exc.func.id
            if exc_name == "NotImplementedError":
                return True
    return False


def check_python_source(source: str, *, filename: str = "<memory>") -> list[GateFinding]:
    """GWAYA Fail-Closed Python AST Zero-Stub Audit + secret scanner."""
    findings: list[GateFinding] = []
    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as exc:
        findings.append(
            GateFinding(
                code="GWAYA_PYTHON_SYNTAX_ERROR",
                severity="block",
                file=filename,
                line=int(exc.lineno or 1),
                message=f"Python syntax error: {exc.msg}",
            )
        )
        return findings

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if _is_stub_body(node.body):
                findings.append(
                    GateFinding(
                        code="GWAYA_AST_ZERO_STUB",
                        severity="block",
                        file=filename,
                        line=node.lineno,
                        message=f"Function '{node.name}' contains a forbidden stub body (pass/.../NotImplementedError).",
                    )
                )

    for secret_kind in scan_secrets(source):
        findings.append(
            GateFinding(
                code="SECRET_TOKEN_LEAK",
                severity="block",
                file=filename,
                line=1,
                message=f"Detected secret pattern '{secret_kind}'.",
            )
        )
    return findings


def check_rust_source(source: str, *, filename: str = "<memory>") -> list[GateFinding]:
    """GWAYA Rust zero-stub audit (`todo!()`, `unimplemented!()`) + secret scanner."""
    findings: list[GateFinding] = []
    for m in _RUST_STUB_RE.finditer(source):
        findings.append(
            GateFinding(
                code="GWAYA_RUST_STUB",
                severity="block",
                file=filename,
                line=_line_of_offset(source, m.start()),
                message=f"Forbidden Rust placeholder macro '{m.group(0)}'.",
            )
        )
    for secret_kind in scan_secrets(source):
        findings.append(
            GateFinding(
                code="SECRET_TOKEN_LEAK",
                severity="block",
                file=filename,
                line=1,
                message=f"Detected secret pattern '{secret_kind}'.",
            )
        )
    return findings


def run_gate_on_files(paths: list[Path]) -> GateResult:
    """Run fail-closed Elenchus + GWAYA checks across files, enforcing E5 (0 files -> not_run)."""
    existing = [p for p in paths if p.exists() and p.is_file()]
    if not existing:
        return GateResult(
            status="not_run",
            subjects_scanned=0,
            findings=(
                GateFinding(
                    code="ELENCHUS_E5_ZERO_SUBJECTS",
                    severity="block",
                    file="<none>",
                    line=0,
                    message="Absence-check guard E5: 0 subjects scanned; refusing to report clean.",
                ),
            ),
            penalty_energy=1_000_000.0,
        )

    all_findings: list[GateFinding] = []
    scanned = 0
    for path in existing:
        suffix = path.suffix.lower()
        text = path.read_text(encoding="utf-8", errors="replace")
        if suffix == ".lean":
            all_findings.extend(check_lean_source(text, filename=str(path)))
            scanned += 1
        elif suffix == ".py":
            all_findings.extend(check_python_source(text, filename=str(path)))
            scanned += 1
        elif suffix == ".rs":
            all_findings.extend(check_rust_source(text, filename=str(path)))
            scanned += 1
        else:
            for secret_kind in scan_secrets(text):
                all_findings.append(
                    GateFinding(
                        code="SECRET_TOKEN_LEAK",
                        severity="block",
                        file=str(path),
                        line=1,
                        message=f"Detected secret pattern '{secret_kind}'.",
                    )
                )
            scanned += 1

    blocking = [f for f in all_findings if f.severity == "block"]
    if blocking:
        return GateResult(
            status="fail",
            subjects_scanned=scanned,
            findings=tuple(all_findings),
            penalty_energy=1_000_000.0,
        )
    return GateResult(
        status="pass",
        subjects_scanned=scanned,
        findings=tuple(all_findings),
        penalty_energy=0.0,
    )


def qualify_epistemic_tier(
    *,
    evidence_kind: Literal[
        "llm_output", "conjecture", "citation", "exact_arithmetic", "ball_arithmetic", "lean4_kernel"
    ],
    gate_passed: bool,
    negative_control_failed: bool = False,
    axioms: frozenset[str] = frozenset(),
    constructive_only: bool = False,
) -> EpistemicTier:
    """Deterministically compute the highest legal Elenchus tier (X < C < L < B < A).

    `ball_arithmetic` is validated interval/ball arithmetic (Arb, python-flint): not exact in
    the sense of Q/Z, but every operation carries a rigorous enclosure, so a statement whose
    enclosure excludes the alternative is proved. It qualifies for B on exactly the same terms as
    `exact_arithmetic` -- the negative control must be demonstrated to fail -- and never on weaker
    ones. Float64 outward-rounded intervals are **not** this kind: they stay at X.
    """
    if not gate_passed or evidence_kind == "llm_output":
        return "X"
    if evidence_kind == "conjecture":
        return "C"
    if evidence_kind == "citation":
        return "L"
    if evidence_kind in ("exact_arithmetic", "ball_arithmetic"):
        return "B" if negative_control_failed else "X"
    if evidence_kind == "lean4_kernel":
        allowed = CONSTRUCTIVE_LEAN_AXIOMS if constructive_only else ALLOWED_LEAN_AXIOMS
        if axioms.issubset(allowed):
            return "A"
        return "X"
    return "X"


def verify_ledger_transitive_soundness(claims: dict[str, dict[str, object]]) -> list[str]:
    """Ensure no claim declares a higher tier than any dependency in its transitive closure."""
    violations: list[str] = []
    for cid, entry in claims.items():
        tier = str(entry.get("tier", "X"))
        if tier not in TIER_ORDER:
            violations.append(f"Claim '{cid}' has unknown tier '{tier}'")
            continue
        deps = entry.get("depends_on", [])
        if not isinstance(deps, list):
            continue
        for dep_id in deps:
            if dep_id not in claims:
                violations.append(f"Claim '{cid}' depends on missing orphan claim '{dep_id}'")
                continue
            dep_tier = str(claims[dep_id].get("tier", "X"))
            if TIER_ORDER[tier] > TIER_ORDER.get(dep_tier, 0):
                violations.append(
                    f"Tier overclaim: '{cid}' (Tier {tier}) rests on weaker dependency '{dep_id}' (Tier {dep_tier})"
                )
    return violations
