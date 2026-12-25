"""Cryptographic Lean 4 Specification Certificate Generator & Independent Tamper-Evident Verifier."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import datetime
import hashlib
import hmac
import json
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any

from agora_control.elenchus_gate import ALLOWED_LEAN_AXIOMS, run_gate_on_files


_DEPENDS_AXIOMS_RE = re.compile(r"'([^']+)'\s+depends on axioms:\s*\[([^\]]*)\]", flags=re.DOTALL)
_NO_AXIOMS_RE = re.compile(r"'([^']+)'\s+does not depend on any axioms")


@dataclass(frozen=True)
class CertificateVerificationResult:
    """Result of independently verifying an AGORA_SPEC_CERTIFICATE.json against disk artifacts."""

    valid: bool
    errors: tuple[str, ...]
    theorems_verified: int
    source_files_verified: int
    olean_files_verified: int
    certificate_sha256: str


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_theorem_axiom_map(output: str) -> dict[str, list[str]]:
    """Parse Lean 4 `#print axioms` output (including multi-line wrapped lists) into `{theorem: sorted_axioms}`."""
    result: dict[str, list[str]] = {}
    for m_no in _NO_AXIOMS_RE.finditer(output):
        result[m_no.group(1)] = []
    for m_dep in _DEPENDS_AXIOMS_RE.finditer(output):
        axioms = sorted(tok.strip() for tok in m_dep.group(2).split(",") if tok.strip())
        result[m_dep.group(1)] = axioms
    return result


def compute_canonical_certificate_sha256(payload: dict[str, Any]) -> str:
    """Compute canonical SHA-256 digest over the certificate body (excluding `certificate_sha256`)."""
    body = {k: v for k, v in payload.items() if k != "certificate_sha256"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def generate_lean4_certificate(
    lean4_dir: Path,
    *,
    root_module_file: str = "AgoraSpec.lean",
    output_path: Path | None = None,
    run_lake_build: bool = True,
    timeout_s: float = 120.0,
) -> dict[str, Any]:
    """Build Lean 4 Lake project, audit every theorem's axioms, hash sources & .olean binaries, and emit certificate."""
    lake_bin = shutil.which("lake")
    lean_bin = shutil.which("lean")
    if not lake_bin or not lean_bin:
        raise RuntimeError("ELENCHUS_E5: lake or lean binary not found on PATH")

    root_file = lean4_dir / root_module_file
    if not root_file.exists():
        raise FileNotFoundError(f"Root Lean specification file not found: {root_file}")

    lean_version = subprocess.check_output(
        [lean_bin, "--version"],
        cwd=str(lean4_dir),
        text=True,
        timeout=15,
    ).strip().splitlines()[0]

    if run_lake_build:
        build_proc = subprocess.run(
            [lake_bin, "build"],
            cwd=str(lean4_dir),
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        if build_proc.returncode != 0:
            raise RuntimeError(f"lake build failed (rc={build_proc.returncode}): {build_proc.stderr or build_proc.stdout}")

    audit_proc = subprocess.run(
        [lake_bin, "env", "lean", root_module_file],
        cwd=str(lean4_dir),
        capture_output=True,
        text=True,
        timeout=timeout_s,
        check=False,
    )
    if audit_proc.returncode != 0:
        raise RuntimeError(
            f"lake env lean {root_module_file} failed (rc={audit_proc.returncode}): {audit_proc.stderr or audit_proc.stdout}"
        )

    combined = (audit_proc.stdout or "") + "\n" + (audit_proc.stderr or "")
    theorem_axioms = parse_theorem_axiom_map(combined)
    if not theorem_axioms:
        raise RuntimeError("ELENCHUS_E5: 0 #print axioms records parsed; refusing to issue certificate")

    # Collect all specification .lean sources (excluding .lake)
    source_files = sorted(
        p for p in lean4_dir.rglob("*.lean") if ".lake" not in p.parts
    )
    gate_res = run_gate_on_files(source_files)

    source_hashes: dict[str, str] = {}
    for p in source_files:
        source_hashes[p.relative_to(lean4_dir).as_posix()] = _sha256_file(p)
    for meta_name in ("lean-toolchain", "lakefile.lean"):
        mp = lean4_dir / meta_name
        if mp.exists():
            source_hashes[meta_name] = _sha256_file(mp)

    # Collect compiled .olean binary artifacts
    olean_hashes: dict[str, str] = {}
    build_dir = lean4_dir / ".lake" / "build"
    if build_dir.exists():
        for op in sorted(build_dir.rglob("*.olean")):
            olean_hashes[op.relative_to(lean4_dir).as_posix()] = _sha256_file(op)

    all_axioms = {ax for axs in theorem_axioms.values() for ax in axs}
    all_zero_sorry = "sorryAx" not in all_axioms
    all_standard = all_axioms.issubset(ALLOWED_LEAN_AXIOMS)
    elenchus_ok = gate_res.status == "pass" and gate_res.subjects_scanned == len(source_files)
    epistemic_tier = "A" if (all_zero_sorry and all_standard and elenchus_ok and len(olean_hashes) > 0) else "X"

    payload: dict[str, Any] = {
        "schema": "agora.lean4.certificate/1.0",
        "generated_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "lean_version": lean_version,
        "root_module": root_module_file,
        "epistemic_tier": epistemic_tier,
        "theorem_count": len(theorem_axioms),
        "all_zero_sorry": all_zero_sorry,
        "all_standard_axioms_only": all_standard,
        "elenchus_gate_passed": elenchus_ok,
        "allowed_axioms": sorted(ALLOWED_LEAN_AXIOMS),
        "theorems": dict(sorted(theorem_axioms.items())),
        "source_sha256": dict(sorted(source_hashes.items())),
        "olean_sha256": dict(sorted(olean_hashes.items())),
    }
    payload["certificate_sha256"] = compute_canonical_certificate_sha256(payload)

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(payload, indent=2, sort_keys=False) + "\n", encoding="utf-8")

    return payload


def verify_lean4_certificate(cert_path: Path, lean4_dir: Path) -> CertificateVerificationResult:
    """Independently verify a Lean 4 certificate: digest integrity, axiom footprints, file hashes, and Elenchus gate."""
    errors: list[str] = []
    if not cert_path.exists():
        return CertificateVerificationResult(
            valid=False,
            errors=(f"Certificate file not found: {cert_path}",),
            theorems_verified=0,
            source_files_verified=0,
            olean_files_verified=0,
            certificate_sha256="",
        )

    data = json.loads(cert_path.read_text(encoding="utf-8"))
    claimed_sha = str(data.get("certificate_sha256", ""))
    expected_sha = compute_canonical_certificate_sha256(data)
    if not hmac.compare_digest(claimed_sha, expected_sha):
        errors.append("Certificate digest mismatch (tampered JSON payload)")

    if data.get("epistemic_tier") != "A":
        errors.append(f"Certificate epistemic_tier is '{data.get('epistemic_tier')}', expected 'A'")
    if not data.get("all_zero_sorry", False):
        errors.append("Certificate reports sorryAx present")
    if not data.get("all_standard_axioms_only", False):
        errors.append("Certificate reports non-standard axioms")
    if not data.get("elenchus_gate_passed", False):
        errors.append("Certificate reports Elenchus static gate did not pass")

    theorems = data.get("theorems", {})
    if not isinstance(theorems, dict) or len(theorems) == 0:
        errors.append("ELENCHUS_E5: certificate contains 0 theorems")
    else:
        for thm_name, axs in theorems.items():
            ax_set = set(axs or [])
            if "sorryAx" in ax_set:
                errors.append(f"Theorem '{thm_name}' depends on sorryAx")
            disallowed = ax_set - set(ALLOWED_LEAN_AXIOMS)
            if disallowed:
                errors.append(f"Theorem '{thm_name}' uses disallowed axiom(s): {sorted(disallowed)}")

    source_hashes = data.get("source_sha256", {})
    lean_files_for_gate: list[Path] = []
    verified_sources = 0
    if not isinstance(source_hashes, dict) or not source_hashes:
        errors.append("ELENCHUS_E5: certificate contains 0 source_sha256 entries")
    else:
        for rel, expected_digest in source_hashes.items():
            p = lean4_dir / rel
            if not p.exists():
                errors.append(f"Missing certified source file: {rel}")
                continue
            actual = _sha256_file(p)
            if not hmac.compare_digest(actual, str(expected_digest)):
                errors.append(f"Source SHA-256 mismatch for '{rel}'")
            else:
                verified_sources += 1
            if p.suffix == ".lean":
                lean_files_for_gate.append(p)

    olean_hashes = data.get("olean_sha256", {})
    verified_oleans = 0
    if not isinstance(olean_hashes, dict) or not olean_hashes:
        errors.append("ELENCHUS_E5: certificate contains 0 compiled .olean artifacts")
    else:
        for rel, expected_digest in olean_hashes.items():
            op = lean4_dir / rel
            if not op.exists():
                errors.append(f"Missing compiled .olean artifact: {rel}")
                continue
            actual = _sha256_file(op)
            if not hmac.compare_digest(actual, str(expected_digest)):
                errors.append(f"Compiled .olean SHA-256 mismatch for '{rel}'")
            else:
                verified_oleans += 1

    if lean_files_for_gate:
        gate = run_gate_on_files(lean_files_for_gate)
        if gate.status != "pass":
            errors.append(f"Elenchus gate failed on certified sources: {[f.code for f in gate.findings]}")

    return CertificateVerificationResult(
        valid=(len(errors) == 0),
        errors=tuple(errors),
        theorems_verified=len(theorems) if isinstance(theorems, dict) else 0,
        source_files_verified=verified_sources,
        olean_files_verified=verified_oleans,
        certificate_sha256=claimed_sha,
    )


def verification_to_dict(res: CertificateVerificationResult) -> dict[str, Any]:
    return asdict(res)
