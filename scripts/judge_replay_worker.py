#!/usr/bin/env python3
"""Model process of the judge replay: one NF4 base model, one LoRA adapter per domain, JSON lines on stdin/stdout.

Started only by ``scripts/run_judge_replay_l1.py``.  Three modes:

* default: ``Qwen/Qwen2.5-Coder-7B-Instruct`` in NF4 (double quantisation, fp16 compute) on the GPU, dropout off.
  The score is the mean log-probability per token of the completion given the prompt: the quantity of HiveMind's
  ``heldout_adapter_gate.completion_mean_logp``, with the same tokenisation.  Only the logits of the completion are
  computed, so a long input does not need the memory of the full logits.  The runner checks the values against
  stored benchmark scores before it sends a loop draw;
* ``--tokens-only``: the tokenizer alone, on the CPU;
* ``--fake``: no model, invented scores from a hash (dry run and tests; standard library only).

Requests: ``{"op": "score", "domain", "prompt", "completion"}``, ``{"op": "tokens", "prompt", "completion"}``,
``{"op": "stats"}``, ``{"op": "quit"}``.  The first line out is ``{"event": "loaded", ...}``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from typing import Any

CHUNK = 256


def emit(obj: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


class FakeModel:
    """Invented scores: a hash of the text.  ``prompt`` tokens are words and signs."""

    device = "none (fake)"
    versions: dict[str, str] = {}

    def __init__(self, domains: list[str]) -> None:
        self.domains = domains

    def tokens(self, prompt: str, completion: str) -> tuple[int, int]:
        n_prompt, n_completion = (len(re.findall(r"\w+|[^\w\s]", t)) for t in (prompt, completion))
        return n_prompt, n_prompt + n_completion

    def score(self, domain: str, prompt: str, completion: str) -> tuple[float, float]:
        def draw(arm: str) -> float:
            digest = hashlib.sha256("\x00".join((arm, prompt, completion)).encode()).hexdigest()
            return -int(digest[:8], 16) / 2 ** 32
        return draw(domain), draw("base")

    def stats(self) -> dict[str, Any]:
        return {"peak_allocated_mib": 0, "peak_reserved_mib": 0}


class Tokens:
    device = "cpu (tokenizer only)"
    versions: dict[str, str] = {}
    domains: list[str] = []

    def __init__(self, base: str, revision: str | None) -> None:
        from transformers import AutoTokenizer
        self.tok = AutoTokenizer.from_pretrained(base, revision=revision)

    def tokens(self, prompt: str, completion: str) -> tuple[int, int]:
        """(tokens of the prompt alone, tokens of prompt and completion together), as the scorer counts them."""
        return len(self.tok(prompt)["input_ids"]), len(self.tok(prompt + completion)["input_ids"])


class Judge(Tokens):
    def __init__(self, base: str, revision: str | None, adapters: dict[str, str], device: str) -> None:
        super().__init__(base, revision)
        import peft
        import torch
        import transformers
        from transformers import AutoModelForCausalLM, BitsAndBytesConfig

        if device == "cuda" and not torch.cuda.is_available():
            raise RuntimeError("CUDA is not available: the judge is only defined in NF4 on a GPU")
        self.torch, self.domains = torch, sorted(adapters)
        extra: dict[str, Any] = {"device_map": {"": device}, "dtype": torch.float16}
        extra["quantization_config"] = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                                                          bnb_4bit_compute_dtype=torch.float16,
                                                          bnb_4bit_use_double_quant=True)
        model = AutoModelForCausalLM.from_pretrained(base, revision=revision, **extra)
        first, *rest = self.domains
        self.model = peft.PeftModel.from_pretrained(model, adapters[first], adapter_name=first)
        for name in rest:
            self.model.load_adapter(adapters[name], adapter_name=name)
        self.model.train(False)
        self.device = torch.cuda.get_device_name(0)
        self.versions = {"python": sys.version.split()[0], "torch": torch.__version__,
                         "transformers": transformers.__version__, "peft": peft.__version__}
        torch.cuda.reset_peak_memory_stats()

    def _mean_logp(self, prompt: str, completion: str) -> float:
        return mean_logp(self.torch, self.model, self.tok, prompt, completion)

    def score(self, domain: str, prompt: str, completion: str) -> tuple[float, float]:
        with self.torch.no_grad():
            self.model.set_adapter(domain)
            judge = self._mean_logp(prompt, completion)
            with self.model.disable_adapter():
                base = self._mean_logp(prompt, completion)
        return judge, base

    def stats(self) -> dict[str, Any]:
        cuda, mib = self.torch.cuda, 1024 * 1024
        return {"peak_allocated_mib": round(cuda.max_memory_allocated() / mib), "peak_reserved_mib": round(cuda.max_memory_reserved() / mib)}


def mean_logp(torch: Any, model: Any, tok: Any, prompt: str, completion: str) -> float:
    """Mean log-probability per completion token.  Same tokens as ``completion_mean_logp``: the pair is tokenised as
    one text, and the prompt's own token count says where the completion starts."""
    ids = tok(prompt + completion, return_tensors="pt")["input_ids"].to(model.device)
    length = int(ids.shape[1])
    start = max(min(len(tok(prompt)["input_ids"]), length - 1), 1)
    logits = model(input_ids=ids, logits_to_keep=length - start + 1, use_cache=False).logits[0, :-1]
    targets = ids[0, start:]
    total = 0.0
    for a in range(0, len(targets), CHUNK):
        part = torch.nn.functional.cross_entropy(logits[a:a + CHUNK].float(), targets[a:a + CHUNK], reduction="sum")
        total -= float(part.item())
    return total / len(targets)


def answer(model: Any, req: dict[str, Any], max_tokens: int) -> dict[str, Any]:
    op = req.get("op")
    if op == "stats":
        return {"ok": True, **model.stats()}
    n_prompt, n_total = model.tokens(req["prompt"], req["completion"])
    out = {"n_prompt": n_prompt, "n_total": n_total, "n_completion": n_total - n_prompt}
    if op == "tokens":
        return {"ok": True, **out}
    if op != "score" or req["domain"] not in model.domains:
        return {"ok": False, "reason": f"unknown request {op!r} for {req.get('domain')!r}"}
    if n_total > max_tokens:
        return {"ok": False, "reason": f"too long: {n_total} > {max_tokens} tokens", **out}
    t0 = time.monotonic()
    judge, base = model.score(req["domain"], req["prompt"], req["completion"])
    return {"ok": True, "judge": judge, "base": base, "seconds": round(time.monotonic() - t0, 3), **out}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", required=True)
    ap.add_argument("--revision")
    ap.add_argument("--adapter", action="append", default=[], help="domain=directory (repeat)")
    ap.add_argument("--max-tokens", type=int, required=True)
    ap.add_argument("--tokens-only", action="store_true")
    ap.add_argument("--fake", action="store_true")
    a = ap.parse_args(argv)
    adapters = dict(x.split("=", 1) for x in a.adapter)
    t0 = time.monotonic()
    try:
        if a.fake:
            model: Any = FakeModel(sorted(adapters))
        elif a.tokens_only:
            model = Tokens(a.base, a.revision)
        else:
            model = Judge(a.base, a.revision, adapters, "cuda")
    except Exception as exc:  # noqa: BLE001 - reported to the parent, which stops the run
        emit({"event": "error", "error": f"load: {type(exc).__name__}: {exc}"})
        return 3
    emit({"event": "loaded", "device": model.device, "versions": model.versions, "domains": model.domains,
          "load_seconds": round(time.monotonic() - t0, 1)})
    for line in sys.stdin:
        req = json.loads(line)
        if req.get("op") == "quit":
            break
        try:
            emit(answer(model, req, a.max_tokens))
        except Exception as exc:  # noqa: BLE001 - reported to the parent, which stops the run
            emit({"event": "error", "error": f"{type(exc).__name__}: {exc}"})
            return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
