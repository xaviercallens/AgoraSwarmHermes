#!/usr/bin/env python3
"""Verifier-in-the-loop self-training: sample -> verify -> repair -> train LoRA -> evaluate on unseen families.

Arms, all measured by the same oracle on the same held-out tasks:
  base     the frozen model
  verified LoRA trained only on answers the oracle accepted
  control  LoRA trained on the same number of answers drawn regardless of the verdict
"""

from __future__ import annotations

import argparse
import gc
import json
import os
import random
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agora_control.verified.tasks import Task, build_tasks  # noqa: E402
from agora_control.verified.verify import Toolchain, selfcheck, verify  # noqa: E402

DISK2 = Path("/mnt/disks/disk-socrateai-local-1")
SYSTEM = "You are a precise engineer. Follow the requested output format exactly."


def default_toolchain() -> Toolchain:
    lean_dirs = sorted((Path.home() / ".elan" / "toolchains").glob("*v4.34.1"))
    return Toolchain(
        python=str(DISK2 / "offload_from_boot/autoevolve-venv/bin/python3.11"),
        sdk_path=str(DISK2 / "agora_control/sdk/quantum"),
        lean=str(lean_dirs[-1] / "bin/lean"),
        aurelia_db=Path(os.environ.get("AURELIA_DB") or Path.home() / "SocrateAI-Scientific-Oncology-Epigenetics/aureliadb/data/aurelia.lia.duckdb"),
    )


def paired_bootstrap(base: dict[str, float], new: dict[str, float], family: dict[str, str], n: int = 10000) -> dict[str, float]:
    """Gain of `new` over `base` with a CI resampled over families (tasks in a family are correlated)."""
    by_family: dict[str, list[float]] = {}
    for tid in base:
        by_family.setdefault(family[tid], []).append(new[tid] - base[tid])
    fams = sorted(by_family)
    rng = random.Random(7)
    means = []
    for _ in range(n):
        vals = [v for _f in fams for v in by_family[rng.choice(fams)]]
        means.append(sum(vals) / len(vals))
    means.sort()
    gain = sum(new[t] - base[t] for t in base) / len(base)
    return {"gain": round(gain, 4), "ci95_low": round(means[int(0.025 * n)], 4), "ci95_high": round(means[int(0.975 * n)], 4)}


class Model:
    def __init__(self, path: str) -> None:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

        self.torch = torch
        self.tok = AutoTokenizer.from_pretrained(path, local_files_only=True)
        if self.tok.pad_token_id is None:
            self.tok.pad_token_id = self.tok.eos_token_id
        self.tok.padding_side = "left"
        cfg = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
                                 bnb_4bit_compute_dtype=torch.float16)
        self.model = AutoModelForCausalLM.from_pretrained(path, quantization_config=cfg, device_map={"": 0},
                                                          dtype=torch.float16, local_files_only=True)
        self.model.eval()

    def text(self, prompt: str) -> str:
        msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]
        if not self.tok.chat_template:
            return f"<|im_start|>system\n{SYSTEM}<|im_end|>\n<|im_start|>user\n{prompt}<|im_end|>\n<|im_start|>assistant\n"
        return self.tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True, enable_thinking=False)

    def generate(self, prompts: list[str], *, k: int, temperature: float = 0.7, batch: int = 6, max_new: int = 320) -> list[list[str]]:
        self.model.eval()
        self.model.config.use_cache = True
        out: list[list[str]] = []
        for i in range(0, len(prompts), batch):
            enc = self.tok([self.text(p) for p in prompts[i:i + batch]], return_tensors="pt", padding=True,
                           add_special_tokens=False).to(0)
            with self.torch.no_grad():
                gen = self.model.generate(**enc, do_sample=True, temperature=temperature, top_p=0.95,
                                          num_return_sequences=k, max_new_tokens=max_new, pad_token_id=self.tok.pad_token_id)
            new = self.tok.batch_decode(gen[:, enc["input_ids"].shape[1]:], skip_special_tokens=True)
            out.extend(new[j:j + k] for j in range(0, len(new), k))
        return out


class ServerModel:
    """Inference-only arm served by llama.cpp (e.g. the fused JEPA-X^2 GGUF)."""

    def __init__(self, url: str) -> None:
        self.url = url.rstrip("/")

        class _Seed:
            @staticmethod
            def manual_seed(_seed: int) -> None:
                return None

        self.torch = _Seed()

    def generate(self, prompts: list[str], *, k: int, temperature: float = 0.7, max_new: int = 320) -> list[list[str]]:
        def one(prompt: str, seed: int) -> str:
            body = {"messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
                    "temperature": temperature, "top_p": 0.95, "max_tokens": max_new, "seed": seed}
            req = urllib.request.Request(f"{self.url}/v1/chat/completions", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
            for attempt in range(3):
                try:
                    with urllib.request.urlopen(req, timeout=300) as resp:
                        return str(json.load(resp)["choices"][0]["message"]["content"])
                except OSError:  # URLError and TimeoutError included
                    if attempt == 2:
                        raise
                    try:  # fail at once when the server is gone instead of waiting out two more timeouts
                        urllib.request.urlopen(f"{self.url}/health", timeout=10).close()
                    except OSError as down:
                        raise RuntimeError(f"model server {self.url} is down") from down
            raise AssertionError("unreachable")

        return [[one(p, 1000 + i) for i in range(k)] for p in prompts]


def judge(tasks: list[Task], answers: list[list[str]], tools: Toolchain) -> list[list[tuple[str, bool, str]]]:
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [[(a, pool.submit(verify, t, a, tools)) for a in ans] for t, ans in zip(tasks, answers)]
        return [[(a, *f.result()) for a, f in row] for row in futures]


def evaluate(model: Model, tasks: list[Task], tools: Toolchain, k: int) -> dict[str, float]:
    """pass@1 estimated as the share of k samples the oracle accepts. Same seed for every arm."""
    model.torch.manual_seed(12345)
    verdicts = judge(tasks, model.generate([t.prompt for t in tasks], k=k), tools)
    return {t.task_id: sum(ok for _, ok, _ in v) / k for t, v in zip(tasks, verdicts)}


# Owner decision 2026-12-19 (stabilisation phase, set BEFORE the night-v2 results were seen):
# keep an adapter whose gain over the base is modest or slightly negative, as long as it does not lose to its shuffled
# control. The strict rule (both CI95 lows > 0) is still computed and reported, so "promoted" never means "proven better".
STABILISATION_MAX_LOSS = 0.02


def promotion_decision(vs_base: dict[str, float], vs_control: dict[str, float]) -> dict[str, Any]:
    strict = vs_base["ci95_low"] > 0 and vs_control["ci95_low"] > 0
    stable = vs_base["gain"] >= -STABILISATION_MAX_LOSS and vs_control["gain"] >= 0
    return {"promote": strict or stable, "promote_rule": "strict" if strict else ("stabilisation" if stable else "rejected"),
            "proven_better": strict}


def evaluate_with_repair(model: Model, tasks: list[Task], tools: Toolchain, k: int) -> dict[str, float]:
    """pass@1 when each rejected sample gets ONE repair turn showing the verifier message (inference-time loop, no training)."""
    model.torch.manual_seed(12345)
    first = judge(tasks, model.generate([t.prompt for t in tasks], k=k), tools)
    todo = [(t, a, why) for t, row in zip(tasks, first) for a, ok, why in row if not ok]
    prompts = [f"{t.prompt}\n\nA previous attempt was rejected by the verifier.\nAttempt:\n{a[:1200]}\nVerifier message: {why}\nGive a corrected answer."
               for t, a, why in todo]
    fixed = judge([t for t, _, _ in todo], model.generate(prompts, k=1, temperature=0.2), tools) if todo else []
    won: dict[str, int] = {t.task_id: sum(ok for _, ok, _ in row) for t, row in zip(tasks, first)}
    for (t, _, _), row in zip(todo, fixed):
        won[t.task_id] += int(any(ok for _, ok, _ in row))
    return {t.task_id: won[t.task_id] / k for t in tasks}


def harvest(model: Model, tasks: list[Task], tools: Toolchain, k: int, seed: int) -> tuple[list[tuple[str, str]], list[tuple[str, str]], dict[str, int]]:
    """Return (verified (prompt, answer), unfiltered (prompt, answer), counters). Failures get one repair turn."""
    model.torch.manual_seed(seed)
    first = judge(tasks, model.generate([t.prompt for t in tasks], k=k, temperature=0.9), tools)
    stuck = [(t, v) for t, v in zip(tasks, first) if not any(ok for _, ok, _ in v)]
    prompts = [f"{t.prompt}\n\nA previous attempt was rejected by the verifier.\nAttempt:\n{v[0][0][:1200]}\nVerifier message: {v[0][2]}\nGive a corrected answer." for t, v in stuck]
    repaired = judge([t for t, _ in stuck], model.generate(prompts, k=k, temperature=0.9), tools) if stuck else []
    verified: list[tuple[str, str]] = []
    pool: list[tuple[str, str]] = []
    rng = random.Random(seed)
    stats = {"tasks": len(tasks), "solved_first": len(tasks) - len(stuck), "solved_by_repair": 0}
    fixed = {t.task_id: v for (t, _), v in zip(stuck, repaired)}
    for task, verdicts in zip(tasks, first):
        all_v = verdicts + fixed.get(task.task_id, [])
        good = list(dict.fromkeys(a for a, ok, _ in all_v if ok))[:3]
        stats["solved_by_repair"] += bool(good) and task.task_id in fixed
        # The target is the answer to the original prompt: at inference there is no verifier feedback.
        verified += [(task.prompt, a) for a in good]
        pool += [(task.prompt, a) for a, _, _ in all_v]
    rng.shuffle(pool)
    return verified, pool[: len(verified)], stats


def train_lora(model: Model, rows: list[tuple[str, str]], *, epochs: int, lr: float, out: Path, rank: int = 16) -> Any:
    """Attach a fresh LoRA to the frozen base and fit it on `rows` (loss on the answer tokens only)."""
    from peft import LoraConfig, get_peft_model

    torch = model.torch
    torch.manual_seed(1)
    peft = get_peft_model(model.model, LoraConfig(r=rank, lora_alpha=2 * rank, lora_dropout=0.05, bias="none", task_type="CAUSAL_LM",
                                                  target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]))
    peft.config.use_cache = False
    peft.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})  # 4-bit base: trade compute for VRAM
    peft.enable_input_require_grads()
    peft.train()
    params = [p for p in peft.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=lr)
    order = list(range(len(rows)))
    rng = random.Random(1)
    for _ in range(epochs):
        rng.shuffle(order)
        for i in order:
            prompt, answer = rows[i]
            p = model.tok(model.text(prompt), add_special_tokens=False)["input_ids"]
            a = model.tok(answer + (model.tok.eos_token or ""), add_special_tokens=False)["input_ids"][:400]
            ids = torch.tensor([p + a], device=0)
            labels = torch.tensor([[-100] * len(p) + a], device=0)
            loss = peft(input_ids=ids, labels=labels, use_cache=False).loss
            loss.backward()
            torch.nn.utils.clip_grad_norm_(params, 1.0)
            opt.step()
            opt.zero_grad()
    peft.save_pretrained(str(out))
    peft.eval()
    return peft


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--rounds", type=int, default=0, help="0 = measure the base model only")
    ap.add_argument("--eval-split", default="test", choices=("train", "test"))
    ap.add_argument("--samples", type=int, default=6)
    ap.add_argument("--eval-samples", type=int, default=4)
    ap.add_argument("--epochs", type=int, default=4)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--bank", default="v2", choices=("v1", "v2"), help="task bank; v1 reproduces the 2026-12-18 runs")
    ap.add_argument("--configs", nargs="*", default=[], metavar="LR:EPOCHS:RANK",
                    help="gentle sweep: harvest once, then train and evaluate each setting against its own control")
    ap.add_argument("--measure-repair", action="store_true", help="also measure the base model with one verifier repair turn")
    ap.add_argument("--max-tasks", type=int, default=0, help="smoke test: keep only the first N tasks of each split (0 = all)")
    args = ap.parse_args(argv)

    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
    sys.path.insert(0, str(DISK2 / "gpu_lease"))
    from gpu_lease import gpu_lease  # type: ignore[import-not-found]

    args.out.mkdir(parents=True, exist_ok=False)  # never overwrite a previous run
    tools = default_toolchain()
    tasks = build_tasks(args.bank)
    train = [t for t in tasks if t.split == "train"]
    evals = [t for t in tasks if t.split == args.eval_split]
    if args.max_tasks:
        train, evals = train[: args.max_tasks], evals[: args.max_tasks]
    family = {t.task_id: t.family for t in tasks}
    broken = selfcheck(tasks, tools)
    if broken:
        raise SystemExit(f"Rule E5: {len(broken)} untrustworthy oracle checks, first: {broken[:3]}")
    report: dict[str, Any] = {"model": args.model, "args": {k: str(v) for k, v in vars(args).items()}, "n_eval": len(evals), "rounds": []}
    t0 = time.monotonic()

    def save() -> None:
        report["elapsed_sec"] = round(time.monotonic() - t0)
        (args.out / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    def summary(scores: dict[str, float]) -> dict[str, float]:
        doms: dict[str, list[float]] = {}
        for t in evals:
            doms.setdefault(t.domain, []).append(scores[t.task_id])
        return {"all": round(sum(scores.values()) / len(scores), 4), **{d: round(sum(v) / len(v), 4) for d, v in doms.items()}}

    with gpu_lease("agora-swarm-hermes", "verified self-training", ttl_s=10800):
        if args.model.startswith("http://127.0.0.1"):
            if args.rounds:
                raise SystemExit("a served GGUF can only be measured, not trained")
            model: Any = ServerModel(args.model)
        else:
            model = Model(args.model)
        base = evaluate(model, evals, tools, args.eval_samples)
        report["base"] = summary(base)
        save()
        print("base", report["base"], flush=True)
        if args.measure_repair:
            report["base_with_repair"] = summary(evaluate_with_repair(model, evals, tools, args.eval_samples))
            save()
            print("base+repair", report["base_with_repair"], flush=True)
        if args.configs:
            good, random_rows, stats = harvest(model, train, tools, args.samples, seed=100)
            rows = list(dict.fromkeys(good))
            report["sweep_rows"] = {"verified": len(rows), "stats": stats}
            for cfg in args.configs:
                lr_s, ep_s, rk_s = cfg.split(":")
                kw = {"epochs": int(ep_s), "lr": float(lr_s), "rank": int(rk_s)}
                adapter = train_lora(model, rows, out=args.out / f"adapter_{cfg.replace(':', '_')}", **kw)
                model.model = adapter
                scores = evaluate(model, evals, tools, args.eval_samples)
                model.model = adapter.unload()
                control = train_lora(model, random_rows[: len(rows)], out=args.out / f"control_{cfg.replace(':', '_')}", **kw)
                model.model = control
                cscores = evaluate(model, evals, tools, args.eval_samples)
                entry = {"config": cfg, "train_rows": len(rows), "verified_arm": summary(scores), "control_arm": summary(cscores),
                         "vs_base": paired_bootstrap(base, scores, family), "vs_control": paired_bootstrap(cscores, scores, family)}
                entry.update(promotion_decision(entry["vs_base"], entry["vs_control"]))
                report["rounds"].append(entry)
                model.model = control.unload()
                save()
                print(json.dumps(entry), flush=True)
                gc.collect()
                model.torch.cuda.empty_cache()
            args.rounds = 0
        verified: dict[tuple[str, str], None] = {}
        unfiltered: list[tuple[str, str]] = []
        current: Any = None
        for r in range(args.rounds):
            good, random_rows, stats = harvest(model, train, tools, args.samples, seed=100 + r)
            verified.update(dict.fromkeys(good))
            unfiltered += random_rows
            rows = list(verified)
            if not rows:
                report["rounds"].append({"round": r, "stats": stats, "stopped": "no verified answer to learn from"})
                break
            if current is not None:
                model.model = current.unload()
            current = train_lora(model, rows, epochs=args.epochs, lr=args.lr, out=args.out / f"adapter_round{r}")
            model.model = current
            scores = evaluate(model, evals, tools, args.eval_samples)
            entry = {"round": r, "stats": stats, "train_rows": len(rows), "verified_arm": summary(scores),
                     "vs_base": paired_bootstrap(base, scores, family)}
            # control: same base, same row count and epochs, rows not filtered by the oracle
            model.model = current.unload()
            control = train_lora(model, unfiltered[: len(rows)], epochs=args.epochs, lr=args.lr, out=args.out / f"control_round{r}")
            model.model = control
            cscores = evaluate(model, evals, tools, args.eval_samples)
            entry["control_arm"] = summary(cscores)
            entry["vs_control"] = paired_bootstrap(cscores, scores, family)
            model.model = control.unload()
            current = train_lora(model, rows, epochs=args.epochs, lr=args.lr, out=args.out / f"adapter_round{r}")
            model.model = current  # next round samples from the verified adapter
            entry.update(promotion_decision(entry["vs_base"], entry["vs_control"]))
            report["rounds"].append(entry)
            save()
            print(json.dumps(entry), flush=True)
            gc.collect()
            model.torch.cuda.empty_cache()
    save()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
