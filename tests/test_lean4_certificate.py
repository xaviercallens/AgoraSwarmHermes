"""Tests for the full modular Lean 4 Specification Suite & Cryptographic Certificate (positive + tamper controls)."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import pytest

from agora_control.cli import main as cli_main
from agora_control.config import AgoraPaths
from agora_control.integrations.lean4_certificate import (
    compute_canonical_certificate_sha256,
    generate_lean4_certificate,
    parse_theorem_axiom_map,
    verify_lean4_certificate,
)
from agora_control.second_brain.mcp_server import dispatch_tool


def test_parse_theorem_axiom_map_handles_empty_and_standard_axioms() -> None:
    sample = (
        "'A.thm1' does not depend on any axioms\n"
        "'A.thm2' depends on axioms: [propext, Classical.choice, Quot.sound]\n"
        "noise line ignored\n"
    )
    parsed = parse_theorem_axiom_map(sample)
    assert parsed == {
        "A.thm1": [],
        "A.thm2": ["Classical.choice", "Quot.sound", "propext"],
    }


@pytest.mark.skipif(shutil.which("lake") is None or shutil.which("lean") is None, reason="lake/lean not installed")
def test_live_certificate_generation_verification_and_all_tamper_controls(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    lean4_dir = repo_root / "lean4"
    cert_path = lean4_dir / "AGORA_SPEC_CERTIFICATE.json"

    # 1. Generate live certificate (uses Lake build + #print axioms + Elenchus gate + .olean hashes)
    cert = generate_lean4_certificate(lean4_dir, output_path=cert_path, run_lake_build=True)
    assert cert["epistemic_tier"] == "A"
    assert cert["theorem_count"] == 58
    assert cert["all_zero_sorry"] is True
    assert cert["all_standard_axioms_only"] is True
    assert cert["elenchus_gate_passed"] is True
    assert len(cert["olean_sha256"]) >= 7

    # 2. Independent verification against on-disk sources & .olean binaries
    vres = verify_lean4_certificate(cert_path, lean4_dir)
    assert vres.valid is True
    assert vres.errors == ()
    assert vres.theorems_verified == 58
    assert vres.olean_files_verified >= 7

    # 3. Verify via CLI and MCP tool (portable across any checkout directory name)
    ctrl_dir = tmp_path / "ctrl_root"
    ctrl_dir.mkdir()
    (ctrl_dir / "repo").symlink_to(repo_root)
    assert cli_main(["--control-root", str(ctrl_dir), "lean-cert-verify", "--cert", str(cert_path)]) == 0
    # Pin the MCP call to the same control root as the CLI call above. Left to resolve on its own
    # it reads the machine's configured control root, so the assertion below would be about
    # whatever checkout lives there rather than the one under test.
    mcp_res = dispatch_tool("brain_lean_cert_verify", {}, paths=AgoraPaths.resolve(control_root=ctrl_dir))
    assert mcp_res["valid"] is True and mcp_res["theorems_verified"] == 58

    # 4. NEGATIVE CONTROL A: Missing certificate -> fails closed
    assert verify_lean4_certificate(tmp_path / "missing.json", lean4_dir).valid is False

    # 5. NEGATIVE CONTROL B: Forged digest / injected sorryAx / custom axiom -> fails closed
    forged = dict(cert)
    forged["theorems"] = dict(cert["theorems"])
    forged["theorems"]["AgoraSpec.Fake"] = ["sorryAx", "customEvilAxiom"]
    forged["certificate_sha256"] = compute_canonical_certificate_sha256(forged)
    forged_path = tmp_path / "forged_cert.json"
    forged_path.write_text(json.dumps(forged), encoding="utf-8")
    fres = verify_lean4_certificate(forged_path, lean4_dir)
    assert fres.valid is False
    assert any("sorryAx" in e for e in fres.errors)
    assert any("disallowed axiom" in e for e in fres.errors)

    # 6. NEGATIVE CONTROL C: Untrusted digest tamper -> fails closed
    tampered_digest = dict(cert)
    tampered_digest["theorem_count"] = 999
    td_path = tmp_path / "tampered_digest.json"
    td_path.write_text(json.dumps(tampered_digest), encoding="utf-8")
    assert any("digest mismatch" in e for e in verify_lean4_certificate(td_path, lean4_dir).errors)

    # 7. NEGATIVE CONTROL D: Isolated copy with 1-byte source tamper & 1-byte .olean tamper -> fails closed
    sandbox = tmp_path / "lean4_sandbox"
    shutil.copytree(lean4_dir, sandbox)
    target_src = sandbox / "AgoraSpec" / "Routing4060.lean"
    target_src.write_text(target_src.read_text(encoding="utf-8") + "\n-- tampered\n", encoding="utf-8")
    first_olean = next(iter(cert["olean_sha256"].keys()))
    (sandbox / first_olean).write_bytes(b"corrupted-olean-bytes")
    sres = verify_lean4_certificate(sandbox / "AGORA_SPEC_CERTIFICATE.json", sandbox)
    assert sres.valid is False
    assert any("Source SHA-256 mismatch" in e for e in sres.errors)
    assert any("Compiled .olean SHA-256 mismatch" in e for e in sres.errors)

    # 8. NEGATIVE CONTROL E: Empty theorem / missing olean list -> fails closed (E5)
    empty_cert = {
        "schema": "agora.lean4.certificate/1.0",
        "epistemic_tier": "X",
        "all_zero_sorry": False,
        "all_standard_axioms_only": False,
        "elenchus_gate_passed": False,
        "theorems": {},
        "source_sha256": {},
        "olean_sha256": {},
    }
    empty_cert["certificate_sha256"] = compute_canonical_certificate_sha256(empty_cert)
    ep = tmp_path / "empty_cert.json"
    ep.write_text(json.dumps(empty_cert), encoding="utf-8")
    eres = verify_lean4_certificate(ep, lean4_dir)
    assert eres.valid is False
    assert len(eres.errors) >= 6


@pytest.mark.skipif(shutil.which("lake") is None or shutil.which("lean") is None, reason="lake/lean not installed")
def test_cli_lean_certify_and_verify_respect_lean_dir_without_mutating_control_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    lean4_dir = repo_root / "lean4"

    # Separate control root and isolated worktree sandbox
    ctrl_dir = tmp_path / "ctrl_root"
    ctrl_repo = ctrl_dir / "repo"
    ctrl_lean = ctrl_repo / "lean4"
    shutil.copytree(lean4_dir, ctrl_lean)

    worktree_lean = tmp_path / "worktree_lean4"
    shutil.copytree(lean4_dir, worktree_lean)

    sentinel = b'{"sentinel":"control_root_must_stay_untouched"}\n'
    ctrl_cert = ctrl_lean / "AGORA_SPEC_CERTIFICATE.json"
    ctrl_cert.write_bytes(sentinel)

    # Run from an unrelated cwd (no lean-toolchain in cwd) to verify cwd=lean4_dir resolution
    unrelated_cwd = tmp_path / "unrelated_cwd"
    unrelated_cwd.mkdir()
    monkeypatch.chdir(unrelated_cwd)

    out_cert = worktree_lean / "AGORA_SPEC_CERTIFICATE.json"
    rc_cert = cli_main(
        [
            "--control-root",
            str(ctrl_dir),
            "lean-certify",
            "--lean-dir",
            str(worktree_lean),
            "--out",
            str(out_cert),
        ]
    )
    assert rc_cert == 0
    # Positive control: control root certificate was NOT mutated
    assert ctrl_cert.read_bytes() == sentinel
    cert_payload = json.loads(out_cert.read_text(encoding="utf-8"))
    assert "4.34.0-rc2" in cert_payload["lean_version"]

    # Positive control: lean-cert-verify against --lean-dir passes
    rc_ver = cli_main(
        [
            "--control-root",
            str(ctrl_dir),
            "lean-cert-verify",
            "--lean-dir",
            str(worktree_lean),
            "--cert",
            str(out_cert),
        ]
    )
    assert rc_ver == 0

    # Negative control: 1-byte source tamper in worktree_lean fails verification even though control root is untouched
    src = worktree_lean / "AgoraSpec" / "EpistemicElenchus.lean"
    src.write_text(src.read_text(encoding="utf-8") + "\n-- worktree tamper\n", encoding="utf-8")
    rc_bad = cli_main(
        [
            "--control-root",
            str(ctrl_dir),
            "lean-cert-verify",
            "--lean-dir",
            str(worktree_lean),
            "--cert",
            str(out_cert),
        ]
    )
    assert rc_bad == 1

