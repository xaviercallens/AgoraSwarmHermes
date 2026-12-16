"""Real Lean 4 Kernel Oracle + `#print axioms` Footprinting + Elenchus Fail-Closed Qualification."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from agora_control.elenchus_gate import (
    ALLOWED_LEAN_AXIOMS,
    CONSTRUCTIVE_LEAN_AXIOMS,
    EpistemicTier,
    check_lean_source,
    qualify_epistemic_tier,
)


_AXIOMS_LINE_RE = re.compile(r"depends on axioms:\s*\[([^\]]*)\]")
_DECL_NAME_RE = re.compile(r"^\s*(?:theorem|lemma)\s+([A-Za-z_][A-Za-z0-9_']*)", flags=re.MULTILINE)


@dataclass(frozen=True)
class LeanKernelResult:
    """Deterministic kernel compilation & Elenchus qualification receipt."""

    status: str  # "pass" | "fail" | "not_run"
    exit_code: int
    epistemic_tier: EpistemicTier
    theorems_checked: tuple[str, ...]
    axioms_used: tuple[str, ...]
    elenchus_findings: tuple[str, ...]
    source_sha256: str
    stderr: str


def parse_axioms_from_output(output: str) -> frozenset[str]:
    """Extract all axiom identifiers printed by Lean 4 `#print axioms` lines."""
    found: set[str] = set()
    for match in _AXIOMS_LINE_RE.finditer(output):
        raw = match.group(1).strip()
        if not raw:
            continue
        for item in raw.split(","):
            tok = item.strip()
            if tok:
                found.add(tok)
    return frozenset(found)


def verify_lean_file(
    lean_file: Path,
    *,
    expected_signature: str | None = None,
    constructive_only: bool = False,
    timeout_s: float = 60.0,
    lean_bin: str | None = None,
) -> LeanKernelResult:
    """Verify a Lean 4 file via statement-lock + real local `lean` kernel + `#print axioms` + Elenchus audit.

    Enforces Elenchus Absence Rule (E5): if `lean` is missing or the file does not exist,
    returns `status='not_run'` and `exit_code=2` (never `pass`).
    """
    exe = lean_bin or shutil.which("lean")
    if not exe or not lean_file.exists():
        return LeanKernelResult(
            status="not_run",
            exit_code=2,
            epistemic_tier="X",
            theorems_checked=(),
            axioms_used=(),
            elenchus_findings=("ELENCHUS_E5_TOOL_OR_FILE_MISSING",),
            source_sha256="",
            stderr="lean binary or target file missing; refusing to report clean (E5).",
        )

    source = lean_file.read_text(encoding="utf-8")
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
    static_findings = check_lean_source(source, filename=str(lean_file), expected_signature=expected_signature)
    finding_codes = tuple(sorted({f.code for f in static_findings if f.severity == "block"}))
    if finding_codes:
        return LeanKernelResult(
            status="fail",
            exit_code=1,
            epistemic_tier="X",
            theorems_checked=(),
            axioms_used=(),
            elenchus_findings=finding_codes,
            source_sha256=digest,
            stderr="; ".join(f"{f.code}: {f.message}" for f in static_findings),
        )

    decls = tuple(_DECL_NAME_RE.findall(source))
    if not decls:
        return LeanKernelResult(
            status="not_run",
            exit_code=2,
            epistemic_tier="X",
            theorems_checked=(),
            axioms_used=(),
            elenchus_findings=("ELENCHUS_E5_ZERO_THEOREMS",),
            source_sha256=digest,
            stderr="0 theorem/lemma declarations found; refusing to report clean (E5).",
        )

    # Run kernel on original source plus explicit `#print axioms` checks when not already printing them
    check_source = source
    if "#print axioms" not in source:
        trailer = "\n".join(f"#print axioms {name}" for name in decls)
        check_source = source.rstrip() + "\n\n" + trailer + "\n"

    with tempfile.NamedTemporaryFile(mode="w", suffix=".lean", encoding="utf-8", delete=True) as tmp:
        tmp.write(check_source)
        tmp.flush()
        proc = subprocess.run(
            [exe, tmp.name],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )

    combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
    axioms = parse_axioms_from_output(combined)
    allowed = CONSTRUCTIVE_LEAN_AXIOMS if constructive_only else ALLOWED_LEAN_AXIOMS
    axioms_clean = axioms.issubset(allowed) and ("sorryAx" not in axioms)
    kernel_ok = proc.returncode == 0 and axioms_clean

    tier = qualify_epistemic_tier(
        evidence_kind="lean4_kernel",
        gate_passed=kernel_ok,
        axioms=axioms,
        constructive_only=constructive_only,
    )
    return LeanKernelResult(
        status="pass" if kernel_ok else "fail",
        exit_code=0 if kernel_ok else 1,
        epistemic_tier=tier,
        theorems_checked=decls,
        axioms_used=tuple(sorted(axioms)),
        elenchus_findings=() if kernel_ok else ("ELENCHUS_KERNEL_OR_AXIOM_REJECT",),
        source_sha256=digest,
        stderr=(proc.stderr or proc.stdout or "").strip()[:1000],
    )
