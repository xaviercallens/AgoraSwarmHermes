#!/usr/bin/env python3
"""Verify the 15-Pair Length-Deconfounded Quantum Examples Catalog, Harvest All 4 QuantumComputing CPU Shards
into Lesson-I4 Dream Datasets, and Optionally Evaluate Reference-Anchored LLR Dual-Path AUROC on Tesla T4.
"""

from __future__ import annotations

import argparse
from contextlib import nullcontext
from dataclasses import asdict
import datetime
import gc
import hashlib
import json
import os
from pathlib import Path
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from agora_control.integrations.quantum_examples_catalog import (  # noqa: E402
    QUANTUM_EXAMPLES_15PAIR_CATALOG,
    compute_dual_path_auroc,
    export_quantum_lesson_i4_dream_rows,
)


DEFAULT_QUANTUM_SHARDS = Path(
    "/mnt/disks/disk-socrateai-local-1/SocrateAI-Scientific-QuantumComputing/solvers/quantumlm_loop/shards"
)
DEFAULT_DREAM_DIR = Path("/mnt/disks/disk-socrateai-local-1/agora_control/nightly/dream_datasets")


def _merge_unique_jsonl(target_path: Path, rows: list[dict[str, Any]]) -> int:
    existing: dict[str, dict[str, Any]] = {}
    if target_path.exists():
        for raw in target_path.read_text(encoding="utf-8").splitlines():
            if raw.strip():
                obj = json.loads(raw)
                existing[str(obj["id"])] = obj
    for row in rows:
        existing[str(row["id"])] = row
    target_path.parent.mkdir(parents=True, exist_ok=True)
    body = "\n".join(json.dumps(existing[k], ensure_ascii=False) for k in sorted(existing)) + "\n"
    target_path.write_text(body, encoding="utf-8")
    return len(existing)


def evaluate_quantum_15pair_on_t4(
    *,
    snapshot_dir: Path | None = None,
    promoted_ckpt: Path | None = None,
) -> dict[str, Any]:
    """Evaluate Frozen Base vs Promoted P0-LoRA (`raw_logp` & `llr_delta`) on the 15 Quantum Pairs under T4 guard."""
    import torch
    import torch.nn.functional as F
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

    lease_ctx: Any = nullcontext()
    lease_dir = Path("/mnt/disks/disk-socrateai-local-1/gpu_lease")
    if lease_dir.is_dir():
        sys.path.insert(0, str(lease_dir))
        from gpu_lease import gpu_lease  # type: ignore[import-not-found]

        lease_ctx = gpu_lease("agora-quantum15-auroc", "15-Pair Quantum Examples Honest AUROC", ttl_s=600)

    snap = snapshot_dir or (
        Path.home()
        / ".cache/huggingface/hub/models--Qwen--Qwen2.5-Coder-1.5B-Instruct/snapshots/2e1fd397ee46e1388853d2af2c993145b0f1098a"
    )
    ckpt = promoted_ckpt or Path(
        "/mnt/disks/disk-socrateai-local-1/agora_control/nightly/checkpoints/promoted_latest/jepa_x_latest.pt"
    )
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    device = "cuda" if torch.cuda.is_available() else "cpu"

    def _score_pairs(model: Any, tokenizer: Any) -> list[tuple[int, float]]:
        out: list[tuple[int, float]] = []
        dev = next(model.parameters()).device
        with torch.no_grad():
            for item in QUANTUM_EXAMPLES_15PAIR_CATALOG:
                for lbl, code in ((1, item["positive"]), (0, item["negative"])):
                    p_txt = f"<|im_start|>user\n{item['prompt']}<|im_end|>\n<|im_start|>assistant\n"
                    c_txt = f"{code}<|im_end|>"
                    p_ids = tokenizer.encode(p_txt, add_special_tokens=False)[:160]
                    c_ids = tokenizer.encode(c_txt, add_special_tokens=False)[:224]
                    ids = torch.tensor([p_ids + c_ids], dtype=torch.long, device=dev)
                    logits = model(input_ids=ids, use_cache=False).logits[
                        0, len(p_ids) - 1 : len(p_ids) + len(c_ids) - 1, :
                    ].float()
                    target = torch.tensor(c_ids, dtype=torch.long, device=dev)
                    lp = F.log_softmax(logits, dim=-1).gather(-1, target.unsqueeze(-1)).squeeze(-1).mean().item()
                    out.append((lbl, float(lp)))
        return out

    with lease_ctx:
        if device == "cuda":
            torch.cuda.set_per_process_memory_fraction(0.24, device=0)
            bnb_cfg = BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_quant_type="nf4",
                bnb_4bit_use_double_quant=True,
                bnb_4bit_compute_dtype=torch.float16,
            )
            model = AutoModelForCausalLM.from_pretrained(
                str(snap),
                quantization_config=bnb_cfg,
                device_map={"": 0},
                dtype=torch.float16,
                local_files_only=True,
            )
        else:
            model = AutoModelForCausalLM.from_pretrained(str(snap), dtype=torch.float32, local_files_only=True)
        tokenizer = AutoTokenizer.from_pretrained(str(snap), local_files_only=True)
        model.eval()
        base_scores = _score_pairs(model, tokenizer)

        hooks = []
        if ckpt.exists():
            payload = torch.load(ckpt.resolve(), map_location="cpu", weights_only=True)
            scale = float(payload["lora_alpha"]) / float(payload["lora_rank"])
            dev = next(model.parameters()).device
            for name, tensors in payload["lora_state_dict"].items():
                parts = name.split(".")
                blk = model.model.layers[int(parts[1])]
                target_mod = blk.self_attn.o_proj if parts[2] == "o_proj" else getattr(blk.mlp, parts[2])
                la = tensors["lora_A"].to(device=dev, dtype=torch.float32)
                lb = tensors["lora_B"].to(device=dev, dtype=torch.float32)

                def _mk_hook(a_t: Any, b_t: Any, sc: float) -> Any:
                    def _hk(_m: Any, inp: tuple[Any, ...], out_t: Any) -> Any:
                        delta = F.linear(F.linear(inp[0].to(torch.float32), a_t), b_t) * sc
                        return out_t + delta.to(out_t.dtype)

                    return _hk

                hooks.append(target_mod.register_forward_hook(_mk_hook(la, lb, scale)))

        p0_scores = _score_pairs(model, tokenizer)
        for h in hooks:
            h.remove()
        del model
        gc.collect()
        if device == "cuda":
            torch.cuda.empty_cache()

    def _pack(pairs: list[tuple[int, float]]) -> dict[str, Any]:
        ys = [y for y, _ in pairs]
        ss = [s for _, s in pairs]
        pw = sum(1 for i in range(0, len(pairs), 2) if pairs[i][1] > pairs[i + 1][1]) / len(
            QUANTUM_EXAMPLES_15PAIR_CATALOG
        )
        return {"within_task_pairwise_acc": round(pw, 4), **asdict(compute_dual_path_auroc(ys, ss, n_boot=1000))}

    llr_scores = [(y, ps - bs) for (y, ps), (_, bs) in zip(p0_scores, base_scores)]
    return {
        "frozen_base_1p5b": _pack(base_scores),
        "p0_lora_promoted_1p5b_raw_logp": _pack(p0_scores),
        "p0_lora_promoted_1p5b_llr_delta": _pack(llr_scores),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quantum-shards", type=Path, default=DEFAULT_QUANTUM_SHARDS)
    parser.add_argument("--dream-dir", type=Path, default=None, help="Optional Disk-2 Dream JSONL dir to merge into")
    parser.add_argument("--skip-gpu-eval", action="store_true")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    bundle = export_quantum_lesson_i4_dream_rows(args.quantum_shards)
    merged_counts: dict[str, int] = {}
    if args.dream_dir is not None:
        merged_counts = {
            "lora_sft_jepa_x": _merge_unique_jsonl(args.dream_dir / "lora_sft_jepa_x.jsonl", bundle["sft_rows"]),
            "lora_sft_gwen": _merge_unique_jsonl(args.dream_dir / "lora_sft_gwen.jsonl", bundle["sft_rows"]),
            "rl_dpo_cascade_pairs": _merge_unique_jsonl(
                args.dream_dir / "rl_dpo_cascade_pairs.jsonl", bundle["dpo_rows"]
            ),
            "rl_grpo_verifier_groups": _merge_unique_jsonl(
                args.dream_dir / "rl_grpo_verifier_groups.jsonl", bundle["grpo_rows"]
            ),
        }

    t4_eval = {} if args.skip_gpu_eval else evaluate_quantum_15pair_on_t4()
    report: dict[str, Any] = {
        "schema": "agora.quantum_15pair_examples_auroc/1.0",
        "generated_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "catalog_audit": bundle["catalog_audit"],
        "catalog_pairs": bundle["catalog_pairs"],
        "shard_files_loaded": bundle["shard_files_loaded"],
        "shard_records_ingested": bundle["shard_records_ingested"],
        "exported_row_counts": {
            "sft_positive_only": len(bundle["sft_rows"]),
            "dpo_pairs": len(bundle["dpo_rows"]),
            "grpo_groups": len(bundle["grpo_rows"]),
        },
        "merged_dream_counts": merged_counts,
        "t4_honest_auroc": t4_eval,
    }
    report["sha256"] = hashlib.sha256(json.dumps(report, sort_keys=True).encode("utf-8")).hexdigest()
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    sys.stdout.write(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
