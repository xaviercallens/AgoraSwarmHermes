"""Unified Nightly REM, Compiled Wiki Lint, Lesson-I4 Dataset Split & 5-Gate Monotone Ratchet Loop."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import random
from typing import Any

from agora_control.second_brain.wiki_engine import append_log, lint_wiki


@dataclass(frozen=True)
class CandidateEvalMetrics:
    """Measured evaluation scorecard for one nightly LoRA/JEPA candidate adapter."""

    adapter_id: str
    incumbent_pass_rate: float
    candidate_pass_rate: float
    shuffled_control_pass_rate: float
    wiki_prose_delta_abs: float
    max_p0_annihilation: float
    rankme: float
    trap_auroc: float
    gwaya_zero_stub_passed: bool


@dataclass(frozen=True)
class RatchetPromotionDecision:
    """Strict 5-gate Monotone Ratchet verdict."""

    promoted: bool
    failed_gates: tuple[str, ...]
    summary: str


def evaluate_5gate_ratchet(
    metrics: CandidateEvalMetrics,
    *,
    min_control_margin: float = 0.08,
    max_prose_delta: float = 0.002,
    max_p0_bound: float = 1e-5,
    min_rankme: float = 20.0,
    min_trap_auroc: float = 0.80,
    allow_tie: bool = False,
) -> RatchetPromotionDecision:
    """Promote a nightly open-weight adapter ONLY if all 5 Elenchus/HiveMind gates pass."""
    failed: list[str] = []
    worse = metrics.candidate_pass_rate < metrics.incumbent_pass_rate if allow_tie else metrics.candidate_pass_rate <= metrics.incumbent_pass_rate
    if worse:
        failed.append(
            f"gate1_monotone_improvement: candidate={metrics.candidate_pass_rate:.4f} <= incumbent={metrics.incumbent_pass_rate:.4f}"
        )
    if (metrics.candidate_pass_rate - metrics.shuffled_control_pass_rate) < min_control_margin:
        failed.append(
            f"gate2_shuffled_control_separation: margin={metrics.candidate_pass_rate - metrics.shuffled_control_pass_rate:.4f} < {min_control_margin:.4f}"
        )
    if metrics.wiki_prose_delta_abs > max_prose_delta or metrics.max_p0_annihilation >= max_p0_bound:
        failed.append(
            f"gate3_p0_nullspace_orthogonality: prose_delta={metrics.wiki_prose_delta_abs:.5f}, p0={metrics.max_p0_annihilation:.2e}"
        )
    if metrics.rankme < min_rankme or metrics.trap_auroc < min_trap_auroc:
        failed.append(f"gate4_latent_non_collapse: rankme={metrics.rankme:.2f}, trap_auroc={metrics.trap_auroc:.4f}")
    if not metrics.gwaya_zero_stub_passed:
        failed.append("gate5_gwaya_zero_stub: failed")

    promoted = len(failed) == 0
    summary = (
        f"PROMOTED {metrics.adapter_id} ({metrics.incumbent_pass_rate:.3f} -> {metrics.candidate_pass_rate:.3f})"
        if promoted
        else f"REJECTED {metrics.adapter_id}: {len(failed)} gate(s) failed"
    )
    return RatchetPromotionDecision(promoted=promoted, failed_gates=tuple(failed), summary=summary)


def split_lesson_i4_corpus(
    input_jsonl: Path,
    *,
    output_dir: Path,
    seed: int = 17,
) -> dict[str, Any]:
    """Split harvested ChatML distillation samples per Lesson I4 and generate a shuffled-label negative control."""
    output_dir.mkdir(parents=True, exist_ok=True)
    code_proof_rows: list[dict[str, Any]] = []
    review_dpo_rows: list[dict[str, Any]] = []

    if input_jsonl.exists():
        for line in input_jsonl.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            if str(row.get("sub_role", "code_or_proof")) == "review_dpo":
                review_dpo_rows.append(row)
            else:
                code_proof_rows.append(row)

    sft_path = output_dir / "sft_code_proof_lesson_i4.jsonl"
    dpo_path = output_dir / "dpo_review_lesson_i4.jsonl"
    ctrl_path = output_dir / "shuffled_negative_control.jsonl"

    sft_path.write_text("\n".join(json.dumps(r) for r in code_proof_rows) + ("\n" if code_proof_rows else ""), encoding="utf-8")
    dpo_path.write_text("\n".join(json.dumps(r) for r in review_dpo_rows) + ("\n" if review_dpo_rows else ""), encoding="utf-8")

    # Shuffled-label negative control: permute assistant responses across prompts deterministically
    rng = random.Random(seed)
    shuffled_rows: list[dict[str, Any]] = []
    if len(code_proof_rows) >= 2:
        answers = [r["messages"][-1]["content"] for r in code_proof_rows]
        shuffled_answers = list(answers)
        rng.shuffle(shuffled_answers)
        if shuffled_answers == answers:
            shuffled_answers = shuffled_answers[1:] + shuffled_answers[:1]
        for row, wrong_ans in zip(code_proof_rows, shuffled_answers):
            shuffled_rows.append(
                {
                    "domain": row.get("domain", "unknown"),
                    "sub_role": "shuffled_control",
                    "messages": [row["messages"][0], {"role": "assistant", "content": wrong_ans}],
                }
            )
    ctrl_path.write_text("\n".join(json.dumps(r) for r in shuffled_rows) + ("\n" if shuffled_rows else ""), encoding="utf-8")

    return {
        "sft_count": len(code_proof_rows),
        "dpo_count": len(review_dpo_rows),
        "shuffled_control_count": len(shuffled_rows),
        "sft_path": str(sft_path),
        "dpo_path": str(dpo_path),
        "control_path": str(ctrl_path),
    }


def run_nightly_cycle(
    *,
    wiki_root: Path,
    distill_jsonl: Path,
    output_dir: Path,
    free_vram_mib: int,
    cellgemma_lock_active: bool = True,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Run the unified nightly REM + Wiki Lint + Lesson-I4 Curation + GPU admission planning cycle."""
    lint_rep = lint_wiki(wiki_root)
    split_rep = split_lesson_i4_corpus(distill_jsonl, output_dir=output_dir)

    if cellgemma_lock_active:
        gpu_target = "rtx2070_outbound_https_relay"
        gpu_note = "CellGemma lock active on T4: preserving T4, offloading nightly P0 QLoRA to RTX 2070 HTTPS Relay."
    elif free_vram_mib < 4300:
        gpu_target = "deferred_vram_guard"
        gpu_note = f"T4 free VRAM ({free_vram_mib} MiB) < 4300 MiB guard: training blocked until VRAM freed."
    else:
        gpu_target = "t4_spot_local_leased"
        gpu_note = f"T4 free VRAM ({free_vram_mib} MiB >= 4300 MiB): eligible for gpu_lease P0 QLoRA."

    if not dry_run:
        append_log(
            wiki_root,
            operation="night-train",
            title=f"target={gpu_target}",
            detail=f"wiki_lint={lint_rep.passed}, sft={split_rep['sft_count']}, dpo={split_rep['dpo_count']}",
        )

    return {
        "dry_run": dry_run,
        "wiki_lint_passed": lint_rep.passed,
        "wiki_pages_checked": lint_rep.pages_checked,
        "corpus_split": split_rep,
        "gpu_target": gpu_target,
        "gpu_note": gpu_note,
    }
