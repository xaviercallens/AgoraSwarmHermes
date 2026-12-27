"""Fail-closed NBI (Neuro-Bio-Informatics) contract bridge & JEPA-LeanLM train-only exporter.

Aligns AgoraSwarmHermes with `xaviercallens/SocrateAI-Scientific-Oncology-Epigenetics`
(`docs/NBI-ARCHITECTURE-2026-12.md`, `sim/nbi_architecture.py`) and
`xaviercallens/HiveMind` (`scripts/run_jepa_leanlm_oncology_bench.py`).

Written 2026-12-17 by a language model (Antigravity / Gemini). Not human-checked.
Research only; zero clinical, diagnostic, prognostic, or therapeutic claims.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Any

from agora_control.elenchus_gate import check_lean_source
from agora_control.scrubber import scrub_text

NBI_SCHEMA_VERSION = "socrate.nbi.architecture.v1"
BIOLM_B2_TASKS_SHA256 = "c3d6ea49770c994c1d6215a44e1ccf27958436c5dce22a94b5c420d0b6fcc3eb"
LEANLM_ONCOLOGY_168_SHA256 = "a6331eff9e1cf535cda9cb5cb60fc908346b6128dee71a6653d880614de6c0c2"
JEPA_GENE_SCAFFOLD_SHA256 = "d8f31957adf358ed90f991e50c5a8cb6985131e03359767eba8dab55535e38a9"
LEANLM_EXPECTED_SPLITS: dict[str, int] = {"test_ext": 41, "train": 85, "validation": 42}
NBI_FIREWALL_RULES: tuple[str, ...] = ("F1", "F2", "F3", "F3b", "F4", "F5", "F6", "F7")
NBI_COMPONENT_PLANES: dict[str, str] = {
    "jepa_gene": "A",
    "cellgemma": "A",
    "orgacell": "A",
    "orgagemma": "A",
    "oncograph": "B",
    "jepa_biolm": "C",
    "jepa_leanlm": "C",
}

_BIOLOGICAL_NODES = frozenset({"jepa_gene", "cellgemma", "orgacell", "orgagemma", "mechanistic_core"})
_TRAINING_NODES = frozenset({"jepa_biolm", "jepa_leanlm", "hivemind_t4", "agoraswarm_dream"})
_HELD_OUT_SPLITS = frozenset({"validation", "val", "test", "test_ext", "heldout", "holdout"})
_CLINICAL_ARTIFACTS = frozenset({"diagnosis", "prognosis", "treatment", "clinical_advice"})


@dataclass(frozen=True)
class EdgeDecision:
    """Fail-closed NBI firewall decision matching Oncology rules F1–F7 (incl. F3b)."""

    allowed: bool
    rule_id: str
    reason: str


def evaluate_nbi_edge(
    src: str,
    dst: str,
    artifact: str,
    *,
    guard_verified: bool = False,
    oracle_verified: bool = False,
    split: str = "train",
    is_contaminated: bool = False,
    is_cpu_fallback: bool = False,
) -> EdgeDecision:
    """Enforce NBI epistemic firewall rules F1–F7 (incl. F3b) fail-closed."""
    s, d, a, sp = src.lower(), dst.lower(), artifact.lower(), split.lower()
    if d == "clinical_output" or a in _CLINICAL_ARTIFACTS:
        return EdgeDecision(False, "F5", "clinical outputs are strictly forbidden")
    if d == "aureliadb" and (is_cpu_fallback or a in {"cpu_fallback", "toy_smoke"}):
        return EdgeDecision(False, "F7", "cpu_fallback metrics cannot enter AureliaDB")
    if d in _TRAINING_NODES and (sp in _HELD_OUT_SPLITS or is_contaminated):
        return EdgeDecision(False, "F6", "training/Dream requires decontaminated split='train'")
    if s == "jepa_biolm" and (d in _BIOLOGICAL_NODES or a in {"bio_prediction", "bio_verdict"}):
        return EdgeDecision(False, "F1", "JEPA-BioLM is a code model, not a biology predictor")
    if s == "jepa_leanlm" and (d in _BIOLOGICAL_NODES or a in {"bio_prediction", "bio_verdict"}):
        return EdgeDecision(False, "F2", "JEPA-LeanLM cannot emit biological claims")
    if s in {"jepa_biolm", "jepa_leanlm"} and d in {"bench_c1", "lean_kernel"}:
        if oracle_verified:
            return EdgeDecision(True, "F1_F2_OK", "oracle-verified engineering output allowed")
        return EdgeDecision(False, "F1" if s == "jepa_biolm" else "F2", "oracle verification required")
    if s == "cellgemma" and d in _BIOLOGICAL_NODES:
        if guard_verified:
            return EdgeDecision(True, "F3_OK", "validation-guarded CellGemma output allowed")
        return EdgeDecision(False, "F3", "raw CellGemma output requires validation guard")
    if s == "jepa_gene" and d in _BIOLOGICAL_NODES:
        if guard_verified:
            return EdgeDecision(True, "F3b_OK", "validation-guarded JEPA-Gene output allowed")
        return EdgeDecision(False, "F3b", "raw JEPA-Gene output requires Guard F3b vs plain GC/CpG/k-mer baseline")
    if d == "oncograph":
        if oracle_verified and a != "silent_rollup":
            return EdgeDecision(True, "F4_OK", "R1/R2/R3-checked OncoGraph entry allowed")
        return EdgeDecision(False, "F4", "OncoGraph requires R1/R2/R3 check and no silent rollup")
    if (s, d) in {
        ("bench_c1", "jepa_gene"),
        ("jepa_gene", "lean_kernel"),
        ("bench_c1", "agoraswarm_dream"),
        ("lean_kernel", "agoraswarm_dream"),
        ("hivemind_t4", "aureliadb"),
    }:
        if d == "aureliadb" and not oracle_verified:
            return EdgeDecision(False, "C6", "AureliaDB requires sealed oracle-verified receipt")
        return EdgeDecision(True, "EDGE_OK", "declared NBI edge allowed")
    return EdgeDecision(False, "F0", "undeclared edge rejected fail-closed")


def verify_leanlm_tasks_jsonl(
    tasks_path: Path,
    *,
    expected_sha256: str = LEANLM_ONCOLOGY_168_SHA256,
    expected_splits: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Verify frozen Oncology JEPA-LeanLM JSONL digest, split counts, and F6 proof stripping."""
    if not tasks_path.is_file():
        return {"status": "not_run", "ok": False, "errors": ["tasks file missing"]}
    raw = tasks_path.read_bytes()
    actual_sha = hashlib.sha256(raw).hexdigest()
    errors: list[str] = []
    if expected_sha256 and actual_sha != expected_sha256:
        errors.append(f"sha256 mismatch: {actual_sha}")
    rows = [json.loads(ln) for ln in raw.decode("utf-8").splitlines() if ln.strip()]
    if not rows:
        return {"status": "not_run", "ok": False, "errors": ["E5: zero task rows"]}
    splits = dict(sorted(Counter(r.get("split") for r in rows).items()))
    target_splits = expected_splits if expected_splits is not None else LEANLM_EXPECTED_SPLITS
    if splits != target_splits:
        errors.append(f"split mismatch: {splits}")
    seen: set[str] = set()
    for r in rows:
        h = str(r.get("statement_sha256", ""))
        if not h or h in seen:
            errors.append("duplicate or empty statement_sha256")
            break
        seen.add(h)
        if r.get("proof_stripped") is not True or "reference_proof" in r:
            errors.append("F6 proof leak detected")
            break
        payload = r.get("ollama_payload", {})
        if payload.get("raw") is not True or payload.get("options", {}).get("num_gpu") != 0:
            errors.append("non-CPU or non-raw Ollama payload")
            break
    ok = not errors
    return {
        "status": "pass" if ok else "fail",
        "ok": ok,
        "tasks_sha256": actual_sha,
        "total_tasks": len(rows),
        "split_counts": splits,
        "errors": errors,
    }


def export_leanlm_train_prompts(
    tasks_path: Path,
    out_jsonl: Path,
    *,
    expected_sha256: str = LEANLM_ONCOLOGY_168_SHA256,
    expected_splits: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Export strictly `split == 'train'` Lesson-I4 prompt records after Elenchus + scrubber checks."""
    ver = verify_leanlm_tasks_jsonl(tasks_path, expected_sha256=expected_sha256, expected_splits=expected_splits)
    if not ver["ok"]:
        raise ValueError(f"Refused export on invalid tasks file: {ver['errors']}")
    rows = [json.loads(ln) for ln in tasks_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    exported: list[dict[str, Any]] = []
    for r in rows:
        if r["split"] != "train":
            continue
        stmt = scrub_text(str(r["statement"])).scrubbed_text
        findings = check_lean_source(f"{stmt} := by rfl\n", filename=str(r["file"]))
        if findings:
            raise ValueError(f"Elenchus rejected train statement {r['task_id']}: {findings[0].code}")
        exported.append(
            {
                "task_id": r["task_id"],
                "module_family": r["module_family"],
                "split": "train",
                "statement_sha256": r["statement_sha256"],
                "prompt": scrub_text(str(r["ollama_payload"]["prompt"])).scrubbed_text,
            }
        )
    out_jsonl.parent.mkdir(parents=True, exist_ok=True)
    out_jsonl.write_text(
        "".join(json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n" for item in exported),
        encoding="utf-8",
    )
    return {
        "status": "pass",
        "exported_train_count": len(exported),
        "out_sha256": hashlib.sha256(out_jsonl.read_bytes()).hexdigest(),
    }


def audit_nbi_receipt(receipt_path: Path) -> dict[str, Any]:
    """Audit a sealed HiveMind JEPA-LeanLM Oncology benchmark receipt against F2/F7."""
    if not receipt_path.is_file():
        return {"status": "not_run", "ok": False, "errors": ["receipt file missing"]}
    data = json.loads(receipt_path.read_text(encoding="utf-8"))
    errors: list[str] = []
    for key in ("model_tag", "verdict", "tasks_total", "tasks_compiled", "sorry_count"):
        if key not in data:
            errors.append(f"missing key: {key}")
    if data.get("is_cpu_fallback") is True:
        errors.append("F7: is_cpu_fallback receipt rejected")
    if data.get("verdict") == "PASS" and (int(data.get("sorry_count", 0)) > 0 or int(data.get("axiom_violations", 0)) > 0):
        errors.append("F2: PASS receipt has sorry or axiom violations")
    if "receipt_sha256" in data:
        body = {k: v for k, v in data.items() if k != "receipt_sha256"}
        expected = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        if data["receipt_sha256"] != expected:
            errors.append("receipt_sha256 integrity mismatch")
    ok = not errors
    return {"status": "pass" if ok else "fail", "ok": ok, "verdict": data.get("verdict"), "errors": errors}


def audit_jepa_gene_receipt(receipt_path: Path) -> dict[str, Any]:
    """Audit a sealed JEPA-Gene (Plan A · C2-DNA) NBI-DNA-1 receipt against F3b/F5/F7."""
    if not receipt_path.is_file():
        return {"status": "not_run", "ok": False, "errors": ["receipt file missing"]}
    data = json.loads(receipt_path.read_text(encoding="utf-8"))
    errors: list[str] = []
    for key in (
        "checkpoint_id",
        "verdict",
        "delta_auroc_vs_plain",
        "guard_f3b_weight",
        "rankme",
        "clinical_variant_scoring_excluded",
    ):
        if key not in data:
            errors.append(f"missing key: {key}")
    if data.get("is_cpu_fallback") is True:
        errors.append("F7: is_cpu_fallback receipt rejected")
    if data.get("clinical_variant_scoring_excluded") is not True:
        errors.append("F5: clinical_variant_scoring_excluded must be True")
    if (
        "delta_auroc_vs_plain" in data
        and "guard_f3b_weight" in data
        and float(data["delta_auroc_vs_plain"]) <= 0.0
        and float(data["guard_f3b_weight"]) > 0.0
    ):
        errors.append("F3b: positive guard weight forbidden when delta_auroc_vs_plain <= 0")
    if "receipt_sha256" in data:
        body = {k: v for k, v in data.items() if k != "receipt_sha256"}
        expected = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        if data["receipt_sha256"] != expected:
            errors.append("receipt_sha256 integrity mismatch")
    ok = not errors
    return {"status": "pass" if ok else "fail", "ok": ok, "verdict": data.get("verdict"), "errors": errors}


def build_nbi_status_summary() -> dict[str, Any]:
    """Return pinned cross-repo NBI architecture constants for AgoraSwarmHermes orchestration."""
    return {
        "schema_version": NBI_SCHEMA_VERSION,
        "research_only": True,
        "core_components": dict(NBI_COMPONENT_PLANES),
        "firewall_rules": list(NBI_FIREWALL_RULES),
        "biolm_b2_tasks_sha256": BIOLM_B2_TASKS_SHA256,
        "leanlm_oncology_168_sha256": LEANLM_ONCOLOGY_168_SHA256,
        "jepa_gene_scaffold_sha256": JEPA_GENE_SCAFFOLD_SHA256,
        "jepa_gene_phase_g1_vram_mib": 500,
        "leanlm_gpu_vram_mib": 0,
    }
