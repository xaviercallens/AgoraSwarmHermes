#!/usr/bin/env python3
"""Live 18-Subtask Open-Weight vs Frontier Cascade & Failure-Taxonomy Monitor across 6 Recent GitHub Repos.

Executes real 2-turn verifier-in-the-loop generation on local Ollama open-weight models
(`keep_alive: 0`, strict `>= 4,300 MiB` Tesla T4 VRAM guard) against deterministic compilers/oracles
(`python3` + mathematical assertions, `rustc --test`, `lean` v4.36.0 / v4.34.1 kernel, Elenchus gate).

Monitors:
  - Step-by-step Open-Weight % across 3 escalating waves (Wave 1 -> Wave 2 -> Wave 3),
  - Exact Turn-1 pass rate vs Turn-2 specialist self-repair lift vs Frontier escalation rate,
  - Granular 8-bucket failure taxonomy pinpointing WHERE open-weight models fail,
  - Saves every verified open-weight artifact + failure/repair trajectory for tonight's Dream v2.2.0 corpus.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any
import urllib.request

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from agora_control.elenchus_gate import check_lean_source, check_python_source, check_rust_source

OLLAMA_API = "http://127.0.0.1:11434/api/chat"
OUT_DIR = Path("/mnt/disks/disk-socrateai-local-1/agora_control/complex_campaign_v2")
REPORT_PATH = REPO_ROOT / "artifacts" / "complex_campaign_openweight_split_report.json"


def query_free_vram_mib() -> int:
    if not shutil.which("nvidia-smi"):
        return 0
    out = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
        text=True,
        timeout=5,
    ).strip()
    return int(float(out.splitlines()[0].strip()))


def call_ollama(model: str, prompt: str, *, num_predict: int = 700, timeout_s: int = 180) -> tuple[str, float, int, bool]:
    # Wait cleanly for previous keep_alive=0 model unload to release VRAM back above safe floor
    free_before = query_free_vram_mib()
    deadline = time.monotonic() + 25.0
    while free_before > 0 and free_before < 7500 and time.monotonic() < deadline:
        time.sleep(1.0)
        free_before = query_free_vram_mib()
    if free_before > 0 and free_before < 4800:
        return "", 0.0, free_before, True
    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are a rigorous formal-methods & scientific software engineer. "
                    "Return ONLY a single fenced code block in the requested language with complete, "
                    "self-contained, compilable code. Never emit sorry, admit, pass, ..., or todo!()."
                ),
            },
            {"role": "user", "content": prompt},
        ],
        "stream": False,
        "keep_alive": 0,
        "options": {"temperature": 0.1, "num_predict": num_predict},
    }
    req = urllib.request.Request(
        OLLAMA_API,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        elapsed = round(time.perf_counter() - t0, 2)
        free_after = query_free_vram_mib()
        raw = ((data.get("message") or {}).get("content") or "").strip()
        return raw, elapsed, free_after, False
    except Exception:
        elapsed = round(time.perf_counter() - t0, 2)
        return "", elapsed, query_free_vram_mib(), True


def extract_code(raw: str, lang: str) -> str:
    # Prefer fenced block matching lang, else first fenced block, else raw text
    pat = re.compile(rf"```(?:{re.escape(lang)}|lean4|py|rs)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)
    m = pat.search(raw)
    if m:
        return m.group(1).strip()
    if "```" in raw:
        parts = raw.split("```")
        if len(parts) >= 2:
            body = parts[1]
            nl = body.find("\n")
            return body[nl + 1 :].strip() if nl != -1 else body.strip()
    return raw.strip()


def classify_failure(lang: str, code: str, stderr: str, elenchus_codes: list[str], timed_out: bool) -> str:
    if timed_out:
        return "timeout_or_truncation"
    lines = [ln.strip() for ln in code.splitlines() if ln.strip()]
    if len(lines) >= 6 and len(set(lines[-6:])) <= 2:
        return "chatml_degeneration"
    if code.count("import ") >= 8 and "def " not in code and lang == "python":
        return "chatml_degeneration"
    if any(c in elenchus_codes for c in ("ELENCHUS_SORRY_OR_ADMIT", "GWAYA_AST_ZERO_STUB", "GWAYA_RUST_STUB", "ELENCHUS_UNSAFE_OR_CUSTOM_AXIOM")):
        return "stub_or_sorry_violation"
    low = stderr.lower()
    if lang == "lean":
        if "unknown identifier" in low or "unknown module" in low or "unknown constant" in low or "unknown tactic" in low:
            return "import_or_api_hallucination"
        if "expected" in low and ("syntax" in low or "token" in low):
            return "syntax_or_parse_error"
        return "lean_tactic_or_type_fail"
    if lang == "rust":
        if "cannot find" in low or "unresolved import" in low or "no method named" in low:
            return "import_or_api_hallucination"
        if "expected" in low and "found" in low and "syntax" in low:
            return "syntax_or_parse_error"
        if "borrow" in low or "lifetime" in low or "trait bound" in low or "mismatched types" in low or "error[e" in low:
            return "rust_borrow_or_trait_fail"
        return "math_or_assertion_fail"
    # Python
    if "syntaxerror" in low or "indentationerror" in low:
        return "syntax_or_parse_error"
    if "modulenotfounderror" in low or "importerror" in low or "attributeerror" in low or "nameerror" in low:
        return "import_or_api_hallucination"
    return "math_or_assertion_fail"


def verify_candidate(task: dict[str, Any], code: str) -> dict[str, Any]:
    lang = task["lang"]
    # 1. Elenchus gate first
    if lang == "python":
        findings = check_python_source(code, filename="candidate.py")
    elif lang == "rust":
        findings = check_rust_source(code, filename="candidate.rs")
    else:
        findings = check_lean_source(code, filename="Candidate.lean")
    el_codes = [f.code for f in findings if f.severity == "block"]
    if el_codes:
        return {
            "passed": False,
            "failure_bucket": classify_failure(lang, code, "elenchus blocked", el_codes, False),
            "stderr": f"Elenchus blocked: {el_codes}",
        }

    with tempfile.TemporaryDirectory(prefix="agora_cc_", dir=str(OUT_DIR / "tmp")) as td:
        tdir = Path(td)
        try:
            if lang == "python":
                cand = tdir / "candidate.py"
                cand.write_text(code + "\n\n" + task["test_harness"] + "\n", encoding="utf-8")
                proc = subprocess.run(
                    [sys.executable, str(cand)],
                    capture_output=True,
                    text=True,
                    timeout=20,
                    check=False,
                )
                if proc.returncode == 0:
                    return {"passed": True, "failure_bucket": None, "stderr": ""}
                err = (proc.stderr or proc.stdout)[-800:]
                return {
                    "passed": False,
                    "failure_bucket": classify_failure(lang, code, err, [], False),
                    "stderr": err,
                }
            if lang == "rust":
                cand = tdir / "candidate.rs"
                exe = tdir / "cand_test"
                cand.write_text(code + "\n\n" + task["test_harness"] + "\n", encoding="utf-8")
                cproc = subprocess.run(
                    ["rustc", "--edition=2021", "--test", str(cand), "-o", str(exe)],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                if cproc.returncode != 0:
                    err = (cproc.stderr or cproc.stdout)[-800:]
                    return {
                        "passed": False,
                        "failure_bucket": classify_failure(lang, code, err, [], False),
                        "stderr": err,
                    }
                rproc = subprocess.run([str(exe)], capture_output=True, text=True, timeout=15, check=False)
                if rproc.returncode == 0:
                    return {"passed": True, "failure_bucket": None, "stderr": ""}
                err = (rproc.stderr or rproc.stdout)[-800:]
                return {
                    "passed": False,
                    "failure_bucket": classify_failure(lang, code, err, [], False),
                    "stderr": err,
                }
            if lang == "lean":
                cand = tdir / "Candidate.lean"
                cand.write_text(code + "\n\n" + task["test_harness"] + "\n", encoding="utf-8")
                tc = task.get("lean_toolchain", "leanprover/lean4:v4.36.0")
                lean_bin = Path.home() / ".elan" / "toolchains" / tc.replace("/", "--").replace(":", "---") / "bin" / "lean"
                if not lean_bin.is_file():
                    lean_bin = Path.home() / ".elan" / "bin" / "lean"
                lproc = subprocess.run(
                    [str(lean_bin), str(cand)],
                    capture_output=True,
                    text=True,
                    timeout=35,
                    check=False,
                )
                out_all = (lproc.stdout + "\n" + lproc.stderr).strip()
                if lproc.returncode == 0:
                    if task.get("require_constructive") and "Classical.choice" in out_all:
                        return {
                            "passed": False,
                            "failure_bucket": "lean_tactic_or_type_fail",
                            "stderr": "Axiom audit failed: Classical.choice detected in constructive proof.",
                        }
                    if "sorryAx" in out_all:
                        return {
                            "passed": False,
                            "failure_bucket": "stub_or_sorry_violation",
                            "stderr": "sorryAx detected in #print axioms.",
                        }
                    return {"passed": True, "failure_bucket": None, "stderr": ""}
                err = out_all[-800:]
                return {
                    "passed": False,
                    "failure_bucket": classify_failure(lang, code, err, [], False),
                    "stderr": err,
                }
        except subprocess.TimeoutExpired:
            return {"passed": False, "failure_bucket": "timeout_or_truncation", "stderr": "Oracle execution timed out."}
    return {"passed": False, "failure_bucket": "syntax_or_parse_error", "stderr": "Unknown language."}


# 18 Complex Sub-Tasks (3 per repo x 6 recent GitHub repos), organized into 3 escalating waves:
#   Wave 1 (Tasks 1-6): Medium-complex pure algorithmic / formal components (Target >= 50% Open-Weight -> ~20%+ overall)
#   Wave 2 (Tasks 7-12): Multi-invariant / exact-algebra / Rust trait components (Target -> ~30%+ overall)
#   Wave 3 (Tasks 13-18): Hard formal Lean 4 constructive proofs, Rust solver integration, multi-rule auditors (Target -> 40%+ overall)
TASKS: list[dict[str, Any]] = [
    # --- WAVE 1 (6 tasks, 1 per repo) ---
    {
        "id": "FM_1A_bain_duality_map",
        "wave": 1,
        "repo": "SocrateAI-Scientific-FrustratedMatter",
        "domain": "physics",
        "lang": "python",
        "turn1_model": "hivemind-jepa-x-dream:v2.1.0",
        "turn2_model": "hivemind-jepa-physlm:v2",
        "prompt": (
            "Write pure Python 3 (stdlib `math` only) implementing two functions for the 3D Bain path of covolume-1 "
            "BCT lattices (axial ratio `gamma = c / a` in `[1.0, sqrt(2)]`, where BCC is `gamma=1`, m.c.c. is `gamma=2**(1/4)`, "
            "FCC is `gamma=sqrt(2)`):\n"
            "1. `bct_dual_ratio(gamma: float) -> float`: returns `math.sqrt(2.0) / gamma` (raising `ValueError` if `gamma <= 0` or non-finite).\n"
            "2. `bain_order_param(gamma: float) -> float`: returns `math.log(gamma / (2.0 ** 0.25))` so `u(BCC) = -u(FCC)` and `u(mcc) = 0`.\n"
            "3. `bct_minimal_norm_sq(gamma: float) -> tuple[float, float]`: for covolume-1 BCT with conventional cell `a = (2.0 / gamma) ** (1.0 / 3.0)` and `c = gamma * a`, "
            "returns `(min(a*a, (2*a*a + c*c)/4.0, c*c), min_dual)` where `min_dual` is the same formula evaluated at `bct_dual_ratio(gamma)`."
        ),
        "test_harness": (
            "import math\n"
            "assert abs(bct_dual_ratio(1.0) - math.sqrt(2.0)) < 1e-12\n"
            "assert abs(bct_dual_ratio(2.0**0.25) - 2.0**0.25) < 1e-12\n"
            "assert abs(bain_order_param(2.0**0.25)) < 1e-12\n"
            "assert abs(bain_order_param(1.0) + bain_order_param(math.sqrt(2.0))) < 1e-12\n"
            "n_mcc, nd_mcc = bct_minimal_norm_sq(2.0**0.25)\n"
            "assert abs(n_mcc - nd_mcc) < 1e-12\n"
            "n_fcc, nd_fcc = bct_minimal_norm_sq(math.sqrt(2.0))\n"
            "assert n_fcc > nd_fcc and n_fcc > n_mcc\n"
            "try:\n"
            "    bct_dual_ratio(0.0)\n"
            "    raise AssertionError('must reject 0')\n"
            "except ValueError:\n"
            "    pass\n"
        ),
    },
    {
        "id": "CS_2A_feed_seq_guard_py",
        "wave": 1,
        "repo": "SocrateAI-Scientific-CryptoShield",
        "domain": "security",
        "lang": "python",
        "turn1_model": "hivemind-jepa-x-dream:v2.1.0",
        "turn2_model": "hivemind-jepa-seclm:v2",
        "prompt": (
            "Write pure Python 3 (`hashlib` stdlib) implementing a fail-closed anti-rollback threat-feed verifier:\n"
            "1. `domain_digest(domain: str, seq: int, payload_bytes: bytes) -> str`: SHA-256 hex digest of "
            "`domain.encode('utf-8') + b'\\x00' + str(seq).encode('ascii') + b'\\x00' + payload_bytes`.\n"
            "2. `verify_feed_update(current_seq: int, current_epoch: int, new_seq: int, new_epoch: int, sig_valid: bool, digest_match: bool) -> tuple[bool, str]`: "
            "fail-closed — returns `(True, 'ACCEPT')` iff `sig_valid and digest_match and new_seq > current_seq and new_epoch >= current_epoch`, "
            "otherwise `(False, reason)` with non-empty reason ('INVALID_SIG', 'DIGEST_MISMATCH', 'ROLLBACK_OR_REPLAY', or 'STALE_EPOCH')."
        ),
        "test_harness": (
            "d1 = domain_digest('cryptoshield.feed.v1', 5, b'abc')\n"
            "d2 = domain_digest('cryptoshield.feed.v2', 5, b'abc')\n"
            "assert d1 != d2 and len(d1) == 64\n"
            "assert verify_feed_update(5, 100, 6, 100, True, True)[0] is True\n"
            "assert verify_feed_update(5, 100, 5, 100, True, True)[0] is False\n"
            "assert verify_feed_update(5, 100, 4, 105, True, True)[0] is False\n"
            "assert verify_feed_update(5, 100, 6, 99, True, True)[0] is False\n"
            "assert verify_feed_update(5, 100, 6, 100, False, True)[0] is False\n"
            "assert verify_feed_update(5, 100, 6, 100, True, False)[0] is False\n"
        ),
    },
    {
        "id": "OB_3A_addendum_a4_a6_power_prior",
        "wave": 1,
        "repo": "SocrateAI-Scientific-OrganonBiosymbolicum",
        "domain": "bio",
        "lang": "python",
        "turn1_model": "hivemind-jepa-x-dream:v2.1.0",
        "turn2_model": "hivemind-jepa-biolm:v2",
        "prompt": (
            "Write pure Python 3 (`math` stdlib only) implementing Organon Protocol Addendum rules A4 and A6:\n"
            "1. `min_detectable_effect(item_std: float, n_items: int, z_alpha: float = 1.96, z_beta: float = 0.8416) -> float`: "
            "returns `(z_alpha + z_beta) * item_std / math.sqrt(n_items)`; raises `ValueError` if `item_std <= 0` or `n_items < 2`.\n"
            "2. `validation_gated_blend_weight(y_val: list[float], ref_val: list[float], prior_val: list[float]) -> float`: "
            "finds the exact optimal weight `w` in `[0.0, 1.0]` minimizing MSE of `(1 - w) * ref_val[i] + w * prior_val[i]` against `y_val[i]`. "
            "Specifically `d_i = prior_val[i] - ref_val[i]`, `r_i = y_val[i] - ref_val[i]`; if `sum(d_i*d_i) == 0` return `0.0`, else clamp `sum(r_i*d_i)/sum(d_i*d_i)` to `[0.0, 1.0]`."
        ),
        "test_harness": (
            "import math\n"
            "mde = min_detectable_effect(0.1, 100)\n"
            "assert abs(mde - 0.028016) < 1e-4\n"
            "assert validation_gated_blend_weight([1.0, 2.0, 3.0], [1.0, 2.0, 3.0], [10.0, -5.0, 0.0]) == 0.0\n"
            "assert abs(validation_gated_blend_weight([1.5, 2.5, 3.5], [1.0, 2.0, 3.0], [2.0, 3.0, 4.0]) - 0.5) < 1e-12\n"
            "assert validation_gated_blend_weight([2.0, 3.0], [1.0, 2.0], [1.5, 2.5]) == 1.0\n"
            "try:\n"
            "    min_detectable_effect(0.1, 1)\n"
            "    raise AssertionError('n_items<2')\n"
            "except ValueError:\n"
            "    pass\n"
        ),
    },
    {
        "id": "K3_4A_exact_gram_even_det",
        "wave": 1,
        "repo": "k3-period-toolbox",
        "domain": "math",
        "lang": "python",
        "turn1_model": "hivemind-jepa-x-dream:v2.1.0",
        "turn2_model": "hivemind-jepa-x-swarm:v2",
        "prompt": (
            "Write pure Python 3 (`fractions.Fraction` stdlib only, exact arithmetic — NO floats!) implementing:\n"
            "1. `is_symmetric_even_gram(gram: list[list[int]]) -> tuple[bool, bool]`: checks `gram` is non-empty square, "
            "returns `(is_sym, is_even)` where `is_even` requires `is_sym` and every diagonal entry `gram[i][i] % 2 == 0`.\n"
            "2. `exact_det(mat: list[list[int]]) -> int`: exact determinant via `Fraction` Gaussian elimination, returned as `int`.\n"
            "3. `verify_integer_isometry(g1: list[list[int]], g2: list[list[int]], p: list[list[int]]) -> bool`: "
            "returns True iff `abs(exact_det(p)) == 1` and `P^T @ G1 @ P == G2` exactly over integers."
        ),
        "test_harness": (
            "U = [[0, 1], [1, 0]]\n"
            "assert is_symmetric_even_gram(U) == (True, True)\n"
            "assert is_symmetric_even_gram([[1, 0], [0, 2]]) == (True, False)\n"
            "assert exact_det(U) == -1\n"
            "A2 = [[2, -1], [-1, 2]]\n"
            "assert exact_det(A2) == 3\n"
            "P = [[0, 1], [1, 0]]\n"
            "assert verify_integer_isometry(U, U, P) is True\n"
            "assert verify_integer_isometry(U, A2, P) is False\n"
            "assert verify_integer_isometry(U, [[0, 4], [4, 0]], [[2, 0], [0, 2]]) is False\n"
        ),
    },
    {
        "id": "RS_5A_precision_tier_rust",
        "wave": 1,
        "repo": "rusty-SUNDIALS",
        "domain": "rust",
        "lang": "rust",
        "turn1_model": "hivemind-jepa-x-dream:v2.1.0",
        "turn2_model": "hivemind-jepa-rustlm:v2",
        "prompt": (
            "Write pure Rust (`edition = 2021`, std only) implementing adaptive multi-precision forcing escalation for CVODE:\n"
            "1. `#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)] pub enum PrecisionTier { Fp8 = 0, Fp16 = 1, Fp32 = 2 }`\n"
            "2. `pub struct AdaptivePrecisionSchedule { fp16_threshold: f64, fp32_threshold: f64, current: PrecisionTier }`\n"
            "3. `pub fn new(fp16_threshold: f64, fp32_threshold: f64) -> Result<Self, &'static str>`: validates `0.0 < fp32_threshold < fp16_threshold < 1.0`, starts at `Fp8`.\n"
            "4. `pub fn update(&mut self, eta_k: f64) -> Result<PrecisionTier, &'static str>`: rejects non-finite or negative `eta_k`, "
            "computes candidate tier (`Fp32` if `eta_k <= fp32_threshold`, `Fp16` if `eta_k <= fp16_threshold`, else `Fp8`), "
            "and enforces monotone non-decreasing escalation (`self.current = self.current.max(candidate)`), returning `self.current`.\n"
            "5. `pub fn reset(&mut self)` resets `self.current` to `PrecisionTier::Fp8`."
        ),
        "test_harness": (
            "#[cfg(test)]\nmod harness_tests {\n    use super::*;\n    #[test]\n    fn test_monotone_escalation() {\n"
            "        assert!(AdaptivePrecisionSchedule::new(0.01, 0.1).is_err());\n"
            "        let mut s = AdaptivePrecisionSchedule::new(0.1, 0.01).unwrap();\n"
            "        assert_eq!(s.update(0.5).unwrap(), PrecisionTier::Fp8);\n"
            "        assert_eq!(s.update(0.05).unwrap(), PrecisionTier::Fp16);\n"
            "        assert_eq!(s.update(0.5).unwrap(), PrecisionTier::Fp16);\n"
            "        assert_eq!(s.update(0.005).unwrap(), PrecisionTier::Fp32);\n"
            "        assert!(s.update(-0.1).is_err());\n"
            "        s.reset();\n"
            "        assert_eq!(s.update(0.5).unwrap(), PrecisionTier::Fp8);\n"
            "    }\n}\n"
        ),
    },
    {
        "id": "HM_6A_split_telemetry_py",
        "wave": 1,
        "repo": "HiveMind",
        "domain": "ai",
        "lang": "python",
        "turn1_model": "hivemind-jepa-x-dream:v2.1.0",
        "turn2_model": "hivemind-jepa-x-swarm:v2",
        "prompt": (
            "Write pure Python 3 (stdlib `dataclasses` only) implementing `OpenWeightSplitTracker`:\n"
            "- Method `record(task_id: str, domain: str, resolved_by: str, failure_bucket: str | None = None)` where `resolved_by` "
            "must be one of `'open_weight_t1'`, `'open_weight_t2'`, or `'frontier'` (raise `ValueError` otherwise).\n"
            "- Method `summary() -> dict`: returns `{'total': int, 'open_weight_count': int, 'frontier_count': int, "
            "'open_weight_ratio': float, 'turn1_ratio': float, 'turn2_repair_ratio': float, 'failure_histogram': dict[str, int]}` "
            "(handling empty tracker safely with 0.0 ratios)."
        ),
        "test_harness": (
            "tr = OpenWeightSplitTracker()\n"
            "assert tr.summary()['open_weight_ratio'] == 0.0\n"
            "tr.record('t1', 'rust', 'open_weight_t1')\n"
            "tr.record('t2', 'lean4', 'open_weight_t2', 'lean_tactic_or_type_fail')\n"
            "tr.record('t3', 'lean4', 'frontier', 'lean_tactic_or_type_fail')\n"
            "tr.record('t4', 'physics', 'frontier', 'math_or_assertion_fail')\n"
            "s = tr.summary()\n"
            "assert s['total'] == 4 and s['open_weight_count'] == 2 and abs(s['open_weight_ratio'] - 0.5) < 1e-12\n"
            "assert s['failure_histogram']['lean_tactic_or_type_fail'] == 2\n"
            "try:\n"
            "    tr.record('t5', 'bio', 'invalid')\n"
            "    raise AssertionError('must reject invalid')\n"
            "except ValueError:\n"
            "    pass\n"
        ),
    },
    # --- WAVE 2 (6 harder algorithmic / exact-algebra / multi-rule tasks) ---
    {
        "id": "FM_1B_landau_even_fit",
        "wave": 2,
        "repo": "SocrateAI-Scientific-FrustratedMatter",
        "domain": "physics",
        "lang": "python",
        "turn1_model": "hivemind-jepa-x-dream:v2.1.0",
        "turn2_model": "hivemind-jepa-physlm:v2",
        "prompt": (
            "Write pure Python 3 (stdlib only, no numpy) implementing `fit_even_landau_quartic(us: list[float], ws: list[float]) -> dict[str, float]`:\n"
            "Given sample points `(u_i, w_i)` along the symmetric Bain path where `w(u) ~= c0 + c2 * u^2 + c4 * u^4`, "
            "solve the 3x3 normal equations in pure Python (Gaussian elimination with partial pivoting) for `(c0, c2, c4)`. "
            "Return `{'c0': c0, 'c2': c2, 'c4': c4, 'max_abs_residual': max_err, 'mcc_locally_stable': bool(c2 > 0.0)}`. "
            "Raise `ValueError` if `len(us) != len(ws)` or `len(us) < 3`."
        ),
        "test_harness": (
            "us = [-0.2, -0.1, 0.0, 0.1, 0.2]\n"
            "ws = [1.5 + 2.0*(u**2) + 5.0*(u**4) for u in us]\n"
            "res = fit_even_landau_quartic(us, ws)\n"
            "assert abs(res['c0'] - 1.5) < 1e-9 and abs(res['c2'] - 2.0) < 1e-9 and abs(res['c4'] - 5.0) < 1e-7\n"
            "assert res['max_abs_residual'] < 1e-9 and res['mcc_locally_stable'] is True\n"
            "ws2 = [1.0 - 3.0*(u**2) + 4.0*(u**4) for u in us]\n"
            "assert fit_even_landau_quartic(us, ws2)['mcc_locally_stable'] is False\n"
        ),
    },
    {
        "id": "K3_4B_exact_signature_congruence",
        "wave": 2,
        "repo": "k3-period-toolbox",
        "domain": "math",
        "lang": "python",
        "turn1_model": "hivemind-jepa-x-dream:v2.1.0",
        "turn2_model": "hivemind-jepa-x-swarm:v2",
        "prompt": (
            "Write pure Python 3 (`fractions.Fraction` only, NO floats!) implementing `exact_signature(gram: list[list[int]]) -> tuple[int, int, int]`:\n"
            "Computes the exact Sylvester signature `(n_pos, n_neg, n_zero)` of a symmetric integer Gram matrix via exact rational "
            "congruence diagonalization `P^T G P = D` (handling zero diagonal pivots when an off-diagonal `G[i][j] != 0` by adding row/col `j` to row/col `i`!). "
            "Must work on hyperbolic plane `U = [[0, 1], [1, 0]]` -> `(1, 1, 0)`, `A2 = [[2, -1], [-1, 2]]` -> `(2, 0, 0)`, and degenerate `[[0, 0], [0, 0]]` -> `(0, 0, 2)`."
        ),
        "test_harness": (
            "assert exact_signature([[0, 1], [1, 0]]) == (1, 1, 0)\n"
            "assert exact_signature([[2, -1], [-1, 2]]) == (2, 0, 0)\n"
            "assert exact_signature([[-2, 1], [1, -2]]) == (0, 2, 0)\n"
            "assert exact_signature([[0, 1, 0], [1, 0, 0], [0, 0, -2]]) == (1, 2, 0)\n"
            "assert exact_signature([[1, 1], [1, 1]]) == (1, 0, 1)\n"
            "assert exact_signature([[0, 0], [0, 0]]) == (0, 0, 2)\n"
        ),
    },
    {
        "id": "OB_3B_addendum_a2_three_comparisons",
        "wave": 2,
        "repo": "SocrateAI-Scientific-OrganonBiosymbolicum",
        "domain": "bio",
        "lang": "python",
        "turn1_model": "hivemind-jepa-x-dream:v2.1.0",
        "turn2_model": "hivemind-jepa-biolm:v2",
        "prompt": (
            "Write pure Python 3 (`math`, `random` stdlib only) implementing Organon Protocol Addendum Rule A2 (`three_comparison_audit`):\n"
            "`three_comparison_audit(y_true: list[float], y_pred: list[float], y_baseline: list[float], *, n_shuffles: int = 200, seed: int = 42) -> dict`:\n"
            "- Computes Pearson correlation `r_model = pearson(y_true, y_pred)` and `r_baseline = pearson(y_true, y_baseline)`.\n"
            "- Computes `r_wrong_object = pearson(y_true, y_pred[1:] + y_pred[:1])` (cyclic shift control).\n"
            "- Runs `n_shuffles` deterministic shuffles of `y_pred` (seeded with `seed`) and computes `r_null_mean`.\n"
            "- Sets `null_reproduces_half_gain = (r_model > 0 and r_null_mean >= 0.5 * r_model)` and "
            "`beats_all_three = (r_model > r_null_mean and r_model > r_wrong_object and r_model > r_baseline)`.\n"
            "Returns dict with keys `'r_model'`, `'r_baseline'`, `'r_wrong_object'`, `'r_null_mean'`, `'null_reproduces_half_gain'`, `'beats_all_three'`."
        ),
        "test_harness": (
            "y = [float(i) for i in range(1, 21)]\n"
            "pred = [v + (0.05 if i % 2 == 0 else -0.05) for i, v in enumerate(y)]\n"
            "base = [1.0 if i % 3 == 0 else -1.0 for i in range(20)]\n"
            "res = three_comparison_audit(y, pred, base, n_shuffles=100, seed=7)\n"
            "assert res['r_model'] > 0.99 and res['beats_all_three'] is True and res['null_reproduces_half_gain'] is False\n"
            "res_bad = three_comparison_audit(y, base, pred, n_shuffles=100, seed=7)\n"
            "assert res_bad['beats_all_three'] is False\n"
        ),
    },
    {
        "id": "HM_6B_tsvm_whitening_fusion",
        "wave": 2,
        "repo": "HiveMind",
        "domain": "ai",
        "lang": "python",
        "turn1_model": "hivemind-jepa-x-dream:v2.1.0",
        "turn2_model": "hivemind-jepa-x-swarm:v2",
        "prompt": (
            "Write Python 3 (using `numpy`) implementing Sparse Top-k + TSV-M Whitening Specialist Fusion (`tsv_m_sparse_fuse`):\n"
            "`tsv_m_sparse_fuse(deltas: dict[str, np.ndarray], scores: dict[str, float], top_k: int = 2, eps: float = 1e-6) -> np.ndarray`:\n"
            "1. Select the `top_k` specialist names with highest positive scores in `scores` (raise `ValueError` if `top_k < 1` or no valid keys).\n"
            "2. Stack their flattened 1D task vectors as columns of matrix `M` of shape `(D, k)`.\n"
            "3. Compute exact reduced SVD `U, S, Vt = np.linalg.svd(M, full_matrices=False)` and whiten singular values: "
            "`M_white = U @ np.diag(S / np.sqrt(S**2 + eps)) @ Vt` (orthogonalizing conflicting specialists!).\n"
            "4. Combine whitened columns with normalized top-k score weights (softmax or proportional positive weights) and reshape back to original tensor shape."
        ),
        "test_harness": (
            "import numpy as np\n"
            "rng = np.random.default_rng(123)\n"
            "d1 = rng.normal(size=(8, 8))\n"
            "d2 = rng.normal(size=(8, 8))\n"
            "d3 = rng.normal(size=(8, 8))\n"
            "fused = tsv_m_sparse_fuse({'a': d1, 'b': d2, 'c': d3}, {'a': 0.9, 'b': 0.8, 'c': 0.1}, top_k=2)\n"
            "assert fused.shape == (8, 8) and np.all(np.isfinite(fused))\n"
            "fused1 = tsv_m_sparse_fuse({'a': d1, 'b': d2}, {'a': 0.9, 'b': 0.1}, top_k=1)\n"
            "cos = float(np.sum(fused1 * d1) / (np.linalg.norm(fused1) * np.linalg.norm(d1)))\n"
            "assert cos > 0.9999\n"
        ),
    },
    {
        "id": "RS_5B_eisenstat_walker_newton_rust",
        "wave": 2,
        "repo": "rusty-SUNDIALS",
        "domain": "rust",
        "lang": "rust",
        "turn1_model": "hivemind-jepa-x-dream:v2.1.0",
        "turn2_model": "hivemind-jepa-rustlm:v2",
        "prompt": (
            "Write pure Rust (`edition = 2021`, std only) implementing a 1D implicit-Euler Newton step with Eisenstat-Walker Choice 2 forcing:\n"
            "`pub fn implicit_euler_ew_step(y0: f64, h: f64, lambda: f64, tol: f64, max_iters: usize) -> Result<(f64, usize, f64), &'static str>`:\n"
            "Solves `F(y) = y - y0 - h * lambda * y = 0` iteratively with Newton updates `y <- y - F(y) / (1.0 - h * lambda)`, "
            "updating Eisenstat-Walker Choice 2 forcing `eta = (0.9 * (r_curr / r_prev).powf(2.0)).clamp(1e-6, 0.5)` at each step "
            "(starting `eta = 0.5`, tracking `r_prev`), and stopping when `F(y).abs() <= tol`. "
            "Reject non-finite inputs or `h <= 0.0` or `tol <= 0.0`. Return `Ok((y_new, iters, final_eta))`."
        ),
        "test_harness": (
            "#[cfg(test)]\nmod harness_tests {\n    use super::*;\n    #[test]\n    fn test_stiff_dahlquist() {\n"
            "        let (y1, iters, eta) = implicit_euler_ew_step(1.0, 0.1, -1000.0, 1e-12, 10).unwrap();\n"
            "        let exact = 1.0 / (1.0 + 100.0);\n"
            "        assert!((y1 - exact).abs() < 1e-11, \"y1={y1} exact={exact}\");\n"
            "        assert!(iters >= 1 && iters <= 10 && eta > 0.0 && eta <= 0.5);\n"
            "        assert!(implicit_euler_ew_step(1.0, -0.1, -1.0, 1e-9, 5).is_err());\n"
            "    }\n}\n"
        ),
    },
    {
        "id": "CS_2B_constant_time_chain_rust",
        "wave": 2,
        "repo": "SocrateAI-Scientific-CryptoShield",
        "domain": "rust",
        "lang": "rust",
        "turn1_model": "hivemind-jepa-x-dream:v2.1.0",
        "turn2_model": "hivemind-jepa-seclm:v2",
        "prompt": (
            "Write zero-unsafe pure Rust (`edition = 2021`, `#![forbid(unsafe_code)]`) implementing:\n"
            "1. `pub fn ct_eq_bytes(a: &[u8], b: &[u8]) -> bool`: constant-time byte-slice comparison (XOR fold across full slice if equal length, false if different lengths).\n"
            "2. `#[derive(Debug, Clone, PartialEq, Eq)] pub struct FeedLedger { pub seq: u64, pub epoch: u64, pub root_hash: [u8; 32] }`\n"
            "3. `impl FeedLedger { pub fn apply(&mut self, next_seq: u64, next_epoch: u64, expected_prev_hash: &[u8; 32], new_hash: [u8; 32]) -> Result<(), &'static str> }`: "
            "fail-closed — requires `next_seq > self.seq`, `next_epoch >= self.epoch`, and `ct_eq_bytes(&self.root_hash, expected_prev_hash)`; only mutates `self` if all 3 checks pass."
        ),
        "test_harness": (
            "#[cfg(test)]\nmod harness_tests {\n    use super::*;\n    #[test]\n    fn test_feed_ledger() {\n"
            "        let mut l = FeedLedger { seq: 1, epoch: 100, root_hash: [7u8; 32] };\n"
            "        assert!(l.apply(1, 100, &[7u8; 32], [8u8; 32]).is_err());\n"
            "        assert!(l.apply(2, 99, &[7u8; 32], [8u8; 32]).is_err());\n"
            "        assert!(l.apply(2, 100, &[0u8; 32], [8u8; 32]).is_err());\n"
            "        assert_eq!(l.seq, 1);\n"
            "        assert!(l.apply(2, 105, &[7u8; 32], [8u8; 32]).is_ok());\n"
            "        assert_eq!(l.seq, 2);\n"
            "        assert_eq!(l.root_hash, [8u8; 32]);\n"
            "    }\n}\n"
        ),
    },
    # --- WAVE 3 (6 HARD formal Lean 4 constructive proofs & deep multi-constraint tasks) ---
    {
        "id": "CS_2C_lean436_antirollback_constructive",
        "wave": 3,
        "repo": "SocrateAI-Scientific-CryptoShield",
        "domain": "lean4",
        "lang": "lean",
        "lean_toolchain": "leanprover/lean4:v4.36.0",
        "require_constructive": True,
        "turn1_model": "hivemind-jepa-x-dream:v2.1.0",
        "turn2_model": "callensxavier/jepa-leanlm:v3",
        "prompt": (
            "Write pure Lean 4.36.0 (NO Mathlib imports, strictly constructive: ZERO `sorry`, ZERO `Classical.choice`!) defining:\n"
            "- `structure FeedState where seq : Nat; epoch : Nat`\n"
            "- `structure FeedMsg where seq : Nat; epoch : Nat; sigOk : Bool; digestOk : Bool`\n"
            "- `def acceptFeed (st : FeedState) (m : FeedMsg) : Bool := m.sigOk && m.digestOk && (st.seq < m.seq) && (st.epoch <= m.epoch)`\n"
            "- `theorem rollback_rejected (st : FeedState) (m : FeedMsg) (h : m.seq <= st.seq) : acceptFeed st m = false`\n"
            "- `theorem invalid_sig_rejected (st : FeedState) (m : FeedMsg) (h : m.sigOk = false) : acceptFeed st m = false`\n"
            "- `theorem accepted_strictly_increases_seq (st : FeedState) (m : FeedMsg) (h : acceptFeed st m = true) : st.seq < m.seq`"
        ),
        "test_harness": (
            "#print axioms rollback_rejected\n"
            "#print axioms invalid_sig_rejected\n"
            "#print axioms accepted_strictly_increases_seq\n"
        ),
    },
    {
        "id": "OB_3C_lean434_a6_a10_soundness",
        "wave": 3,
        "repo": "SocrateAI-Scientific-OrganonBiosymbolicum",
        "domain": "lean4",
        "lang": "lean",
        "lean_toolchain": "leanprover/lean4:v4.34.1",
        "require_constructive": False,
        "turn1_model": "hivemind-jepa-x-dream:v2.1.0",
        "turn2_model": "callensxavier/jepa-leanlm:v3",
        "prompt": (
            "Write pure Lean 4.34.1 (NO Mathlib imports, ZERO `sorry`) proving two Organon Addendum theorems:\n"
            "1. `def gatedWeight (num den : Int) : Int := if den <= 0 || num <= 0 then 0 else if num >= den then den else num`\n"
            "   `theorem gatedWeight_bounds (num den : Int) (hd : 0 < den) : 0 <= gatedWeight num den ∧ gatedWeight num den <= den`\n"
            "2. `inductive SimVerdict | Ok | SolverError deriving DecidableEq`\n"
            "   `def a10Check (boundaryOk velocityOk steadyOk : Bool) : SimVerdict := if boundaryOk && velocityOk && steadyOk then SimVerdict.Ok else SimVerdict.SolverError`\n"
            "   `theorem a10_boundary_violation_flags_solver (v s : Bool) : a10Check false v s = SimVerdict.SolverError`"
        ),
        "test_harness": (
            "#print axioms gatedWeight_bounds\n"
            "#print axioms a10_boundary_violation_flags_solver\n"
        ),
    },
    {
        "id": "RS_5C_lean434_ew_precision_monotone",
        "wave": 3,
        "repo": "rusty-SUNDIALS",
        "domain": "lean4",
        "lang": "lean",
        "lean_toolchain": "leanprover/lean4:v4.34.1",
        "require_constructive": False,
        "turn1_model": "hivemind-jepa-x-dream:v2.1.0",
        "turn2_model": "callensxavier/jepa-leanlm:v3",
        "prompt": (
            "Write pure Lean 4.34.1 (NO Mathlib imports, ZERO `sorry`) formalizing CVODE Eisenstat-Walker multi-precision escalation:\n"
            "- `def tierRank (eta fp16Thr fp32Thr : Nat) : Nat := if eta <= fp32Thr then 2 else if eta <= fp16Thr then 1 else 0`\n"
            "- `def escalate (cur cand : Nat) : Nat := if cur <= cand then cand else cur`\n"
            "- `theorem tierRank_antitone (e1 e2 fp16Thr fp32Thr : Nat) (h : e1 <= e2) : tierRank e2 fp16Thr fp32Thr <= tierRank e1 fp16Thr fp32Thr`\n"
            "- `theorem escalate_monotone (cur cand : Nat) : cur <= escalate cur cand`\n"
            "- `theorem escalate_bounded (cur cand : Nat) (h1 : cur <= 2) (h2 : cand <= 2) : escalate cur cand <= 2`"
        ),
        "test_harness": (
            "#print axioms tierRank_antitone\n"
            "#print axioms escalate_monotone\n"
            "#print axioms escalate_bounded\n"
        ),
    },
    {
        "id": "FM_1C_quantizer_second_moment",
        "wave": 3,
        "repo": "SocrateAI-Scientific-FrustratedMatter",
        "domain": "physics",
        "lang": "python",
        "turn1_model": "hivemind-jepa-x-dream:v2.1.0",
        "turn2_model": "hivemind-jepa-physlm:v2",
        "prompt": (
            "Write pure Python 3 (stdlib `math` only) implementing `exact_quantizer_invariants() -> dict[str, dict[str, float]]` "
            "returning the exact Conway-Sloane (SPLAG Table 2.3) dimensionless second moment `'G'` and covolume-1 covering radius `'rcov'` "
            "for the 3D lattices `'SC'` (Z^3), `'BCC'` (A_3^*), and `'FCC'` (A_3 = D_3):\n"
            "- `'SC'`: `G = 1/12`, `rcov = sqrt(3)/2`.\n"
            "- `'BCC'`: `G = 19 / (192 * 2^(1/3))`, `rcov = sqrt(5) / (2 * 2^(2/3))`.\n"
            "- `'FCC'`: `G = 1 / (8 * 2^(2/3))`, `rcov = 2^(-1/3)`.\n"
            "Also include `'ordering_valid': bool` checking `G(BCC) < G(FCC) < G(SC)` and `rcov(BCC) < rcov(FCC) < rcov(SC)`."
        ),
        "test_harness": (
            "inv = exact_quantizer_invariants()\n"
            "assert abs(inv['SC']['G'] - 1.0/12.0) < 1e-9\n"
            "assert abs(inv['BCC']['G'] - 0.07854328) < 1e-5\n"
            "assert abs(inv['FCC']['G'] - 0.07874507) < 1e-5\n"
            "assert inv['BCC']['G'] < inv['FCC']['G'] < inv['SC']['G']\n"
        ),
    },
    {
        "id": "K3_4C_smith_invariant_factors",
        "wave": 3,
        "repo": "k3-period-toolbox",
        "domain": "math",
        "lang": "python",
        "turn1_model": "hivemind-jepa-x-dream:v2.1.0",
        "turn2_model": "hivemind-jepa-x-swarm:v2",
        "prompt": (
            "Write pure Python 3 (exact `int` arithmetic only, NO floats, NO sympy!) implementing `smith_invariant_factors(mat: list[list[int]]) -> list[int]`:\n"
            "Computes the sorted positive Smith Normal Form diagonal invariant factors `[d_1, d_2, ..., d_r]` (`d_i | d_{i+1}`) "
            "of a square integer matrix `mat` using unimodular integer row/column operations. "
            "Must handle `A2 = [[2, -1], [-1, 2]]` -> `[1, 3]`, `U = [[0, 1], [1, 0]]` -> `[1, 1]`, and `[[2, 0], [0, 6]]` -> `[2, 6]`."
        ),
        "test_harness": (
            "assert smith_invariant_factors([[0, 1], [1, 0]]) == [1, 1]\n"
            "assert smith_invariant_factors([[2, -1], [-1, 2]]) == [1, 3]\n"
            "assert smith_invariant_factors([[2, 0], [0, 6]]) == [2, 6]\n"
            "assert smith_invariant_factors([[4, 2, 0], [2, 4, 2], [0, 2, 4]]) == [2, 2, 8]\n"
        ),
    },
    {
        "id": "HM_6C_dream_dpo_exporter",
        "wave": 3,
        "repo": "HiveMind",
        "domain": "ai",
        "lang": "python",
        "turn1_model": "hivemind-jepa-x-dream:v2.1.0",
        "turn2_model": "hivemind-jepa-x-swarm:v2",
        "prompt": (
            "Write pure Python 3 (stdlib `json`, `hashlib` only) implementing `export_cascade_to_dream_jsonl(traces: list[dict], out_dir: Path) -> dict`:\n"
            "Each trace dict has `{'task_id', 'domain', 'prompt', 'failed_code', 'verified_code', 'failure_bucket', 'verifier_stderr'}`.\n"
            "- Deduplicates by SHA-256 of `(prompt, verified_code)`.\n"
            "- Writes `sft.jsonl` (`{'messages': [{'role':'user','content':...}, {'role':'assistant','content':verified_code}], 'domain':...}`), "
            "`dpo.jsonl` (`{'prompt', 'chosen', 'rejected', 'domain', 'failure_bucket', 'verifier_critique'}`), and "
            "`grpo.jsonl` (`{'prompt', 'domain', 'rollouts': [{'completion': verified_code, 'reward': 1.0, 'advantage': 1.0}, {'completion': failed_code, 'reward': -1.0, 'advantage': -1.0}]}`).\n"
            "- Skips any trace where `failed_code.strip() == verified_code.strip()` or `verified_code` is empty.\n"
            "- Returns `{'sft_count', 'dpo_count', 'grpo_count', 'skipped_count'}`."
        ),
        "test_harness": (
            "from pathlib import Path\nimport tempfile, json\n"
            "traces = [\n"
            "  {'task_id':'1','domain':'rust','prompt':'P1','failed_code':'bad','verified_code':'good','failure_bucket':'rust_borrow_or_trait_fail','verifier_stderr':'E0382'},\n"
            "  {'task_id':'1dup','domain':'rust','prompt':'P1','failed_code':'bad','verified_code':'good','failure_bucket':'rust_borrow_or_trait_fail','verifier_stderr':'E0382'},\n"
            "  {'task_id':'2','domain':'lean4','prompt':'P2','failed_code':'same','verified_code':'same','failure_bucket':'lean_tactic_or_type_fail','verifier_stderr':'err'},\n"
            "]\n"
            "with tempfile.TemporaryDirectory() as td:\n"
            "  res = export_cascade_to_dream_jsonl(traces, Path(td))\n"
            "  assert res['sft_count'] == 1 and res['dpo_count'] == 1 and res['grpo_count'] == 1 and res['skipped_count'] == 1\n"
            "  dpo_row = json.loads((Path(td)/'dpo.jsonl').read_text().strip())\n"
            "  assert dpo_row['chosen'] == 'good' and dpo_row['rejected'] == 'bad'\n"
        ),
    },
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-report", type=Path, default=REPORT_PATH)
    args = parser.parse_args(argv)

    (OUT_DIR / "tmp").mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "candidates").mkdir(parents=True, exist_ok=True)

    pre_vram = query_free_vram_mib()
    min_vram = pre_vram
    results: list[dict[str, Any]] = []
    failure_hist: Counter[str] = Counter()
    wave_stats: dict[int, dict[str, int]] = {1: {"total": 0, "t1": 0, "t2": 0, "frontier": 0}, 2: {"total": 0, "t1": 0, "t2": 0, "frontier": 0}, 3: {"total": 0, "t1": 0, "t2": 0, "frontier": 0}}

    for idx, task in enumerate(TASKS, 1):
        w = int(task["wave"])
        wave_stats[w]["total"] += 1
        print(f"\n[{idx:02d}/{len(TASKS)}] Wave {w} | {task['repo']} | {task['id']} ({task['lang']})", flush=True)

        # Turn 1: Small 1.5B open-weight model
        t1_raw, t1_sec, v1, t1_to = call_ollama(task["turn1_model"], task["prompt"])
        if v1 > 0:
            min_vram = min(min_vram, v1)
        t1_code = extract_code(t1_raw, task["lang"]) if not t1_to else ""
        v1_res = (
            {"passed": False, "failure_bucket": "timeout_or_truncation", "stderr": "Ollama Turn-1 timed out."}
            if t1_to
            else verify_candidate(task, t1_code)
        )
        print(f"  Turn 1 ({task['turn1_model']}, {t1_sec}s): passed={v1_res['passed']} bucket={v1_res['failure_bucket']}", flush=True)

        rec: dict[str, Any] = {
            "task_id": task["id"],
            "wave": w,
            "repo": task["repo"],
            "domain": task["domain"],
            "lang": task["lang"],
            "prompt": task["prompt"],
            "turn1_model": task["turn1_model"],
            "turn1_elapsed_s": t1_sec,
            "turn1_passed": v1_res["passed"],
            "turn1_failure_bucket": v1_res["failure_bucket"],
            "turn1_stderr": v1_res["stderr"][:400],
            "turn1_code": t1_code,
        }

        if v1_res["passed"]:
            wave_stats[w]["t1"] += 1
            rec["resolved_by"] = "open_weight_t1"
            rec["final_open_weight_code"] = t1_code
            (OUT_DIR / "candidates" / f"{task['id']}_t1.{task['lang']}").write_text(t1_code + "\n", encoding="utf-8")
        else:
            if v1_res["failure_bucket"]:
                failure_hist[v1_res["failure_bucket"]] += 1
            # Turn 2: 7B HiveMind Specialist with exact verifier stderr!
            repair_prompt = (
                f"Original task:\n{task['prompt']}\n\n"
                f"Previous attempt failed deterministic verification with error:\n{v1_res['stderr'][:600]}\n\n"
                f"Previous code:\n```{task['lang']}\n{t1_code}\n```\n\n"
                f"Fix the exact defect and return ONLY a single complete, compilable ```{task['lang']}``` code block."
            )
            t2_raw, t2_sec, v2, t2_to = call_ollama(task["turn2_model"], repair_prompt)
            if v2 > 0:
                min_vram = min(min_vram, v2)
            t2_code = extract_code(t2_raw, task["lang"]) if not t2_to else ""
            v2_res = (
                {"passed": False, "failure_bucket": "timeout_or_truncation", "stderr": "Ollama Turn-2 timed out."}
                if t2_to
                else verify_candidate(task, t2_code)
            )
            print(f"  Turn 2 ({task['turn2_model']}, {t2_sec}s): passed={v2_res['passed']} bucket={v2_res['failure_bucket']}", flush=True)
            rec.update(
                {
                    "turn2_model": task["turn2_model"],
                    "turn2_elapsed_s": t2_sec,
                    "turn2_passed": v2_res["passed"],
                    "turn2_failure_bucket": v2_res["failure_bucket"],
                    "turn2_stderr": v2_res["stderr"][:400],
                    "turn2_code": t2_code,
                }
            )
            if v2_res["passed"]:
                wave_stats[w]["t2"] += 1
                rec["resolved_by"] = "open_weight_t2"
                rec["final_open_weight_code"] = t2_code
                (OUT_DIR / "candidates" / f"{task['id']}_t2.{task['lang']}").write_text(t2_code + "\n", encoding="utf-8")
            else:
                if v2_res["failure_bucket"]:
                    failure_hist[v2_res["failure_bucket"]] += 1
                wave_stats[w]["frontier"] += 1
                rec["resolved_by"] = "frontier_escalation_needed"

        results.append(rec)

    post_vram = query_free_vram_mib()
    if post_vram > 0:
        min_vram = min(min_vram, post_vram)

    total = len(results)
    t1_ok = sum(1 for r in results if r["resolved_by"] == "open_weight_t1")
    t2_ok = sum(1 for r in results if r["resolved_by"] == "open_weight_t2")
    ow_ok = t1_ok + t2_ok
    fr_cnt = total - ow_ok

    by_domain: dict[str, dict[str, int]] = {}
    for r in results:
        d = by_domain.setdefault(r["domain"], {"total": 0, "open_weight_t1": 0, "open_weight_t2": 0, "frontier": 0})
        d["total"] += 1
        if r["resolved_by"] == "open_weight_t1":
            d["open_weight_t1"] += 1
        elif r["resolved_by"] == "open_weight_t2":
            d["open_weight_t2"] += 1
        else:
            d["frontier"] += 1

    report = {
        "schema": "agora.complex_campaign.openweight_split_report/1.0",
        "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "vram_telemetry": {
            "pre_free_mib": pre_vram,
            "min_observed_free_mib": min_vram,
            "post_free_mib": post_vram,
            "guard_4300_mib_preserved": min_vram >= 4300,
        },
        "overall_split": {
            "total_complex_subtasks": total,
            "open_weight_turn1_passed": t1_ok,
            "open_weight_turn2_repaired": t2_ok,
            "open_weight_total_passed": ow_ok,
            "frontier_escalated": fr_cnt,
            "open_weight_pct": round(100.0 * ow_ok / max(1, total), 2),
            "turn1_pct": round(100.0 * t1_ok / max(1, total), 2),
            "turn2_lift_pct": round(100.0 * t2_ok / max(1, total), 2),
            "frontier_pct": round(100.0 * fr_cnt / max(1, total), 2),
        },
        "by_wave": wave_stats,
        "by_domain": by_domain,
        "failure_taxonomy_histogram": dict(failure_hist.most_common()),
        "subtask_results": results,
    }
    args.out_report.parent.mkdir(parents=True, exist_ok=True)
    args.out_report.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("\n=== OVERALL OPEN-WEIGHT VS FRONTIER SPLIT ===")
    print(json.dumps(report["overall_split"], indent=2))
    print("Failure Taxonomy:", json.dumps(report["failure_taxonomy_histogram"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
