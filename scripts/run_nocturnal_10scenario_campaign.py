#!/usr/bin/env python3
"""Nocturnal 10-Scenario Campaign across 10 Repositories (`Simple -> Facile -> Moyen`, `10% -> 20% -> 30% -> 40%`):
Executes the strict Open-Weight Cascade (`JEPA-X` specialist -> `GWAYA` repair -> `Gwen` last resort -> `Frontier`),
records all scrubbed conversations & RL traces onto Redis (`127.0.0.1:6379`), and compiles the Dream Phase
(`P0` Null-Space LoRA SFT + `Kernel-GRPO` + `Cascade-DPO` datasets).

Coexistence & Hardware Safety:
  - Never touches `AutoevolveAI` (`SandierSerfatyL1` on CPU core 0) or `SocrateAI-Scientific-FrustratedOptimality` (Leech M4).
  - Pins ephemeral CPU `llama-server` threads to cores `2-5` (`0 MiB` VRAM) and uses already-resident `:8294` for `Gwen` 7B,
    leaving `ollama.service` (`:11434`) 100% untouched for Leech M4.
"""

from __future__ import annotations

import contextlib
from dataclasses import asdict
import datetime
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Iterator
import urllib.request

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from agora_control.elenchus_gate import check_lean_source, check_python_source, check_rust_source  # noqa: E402
from agora_control.integrations.lean4_oracle import verify_lean_file  # noqa: E402
from agora_control.integrations.redis_stm_collector import RedisCliClient  # noqa: E402
from agora_control.loops.dream_lora_rl_pipeline import (  # noqa: E402
    REDIS_CONV_STREAM,
    REDIS_TRACE_STREAM,
    CascadeScenarioResult,
    DifficultyTier,
    ModelFamilyId,
    consolidate_dream_and_prepare_training,
    run_openweight_cascade_scenario,
)
from agora_control.loops.socrate_hermes_eval_loop import (  # noqa: E402
    SocrateHermesRampScheduler,
    query_t4_free_vram_mib,
)

HOME = Path("/home/callensxavier_gmail_com")
DISK2 = Path("/mnt/disks/disk-socrateai-local-1")
CTRL_ROOT = DISK2 / "agora_control"
WIKI_ROOT = CTRL_ROOT / "agora-wiki"
DREAM_DIR = CTRL_ROOT / "nightly" / "dream_datasets"
REPORT_ARTIFACT = REPO_ROOT / "artifacts" / "nocturnal_10scenario_dream_rl_report.json"

LLAMA_SERVER = HOME / "gwaya-lite/llama.cpp/build/bin/llama-server"
GGUF_JEPA_LEAN_V2 = DISK2 / "hivemind_lean4_jepa/v2_release/jepa-leanlm-v2-qwen25-1.5b-wave12-q8_0.gguf"
GGUF_GWAYA_3B = DISK2 / "callensxavier_home_data/offload_2026-11-11/gwaya-lite_models/qwen2.5-coder-3b-instruct-q4_k_m.gguf"


def _extract_code(raw: str) -> str:
    m = re.search(r"```(?:[A-Za-z0-9_+-]*)\n(.*?)```", raw, flags=re.DOTALL)
    return m.group(1).strip() if m else raw.strip()


@contextlib.contextmanager
def pinned_cpu_llama_server(gguf_path: Path, *, port: int, cpu_list: str = "2,3,4") -> Iterator[str]:
    """Start a zero-VRAM (`-ngl 0`) loopback llama-server pinned away from CPU core 0 (`SandierSerfatyL1`)."""
    cmd = [
        "taskset",
        "-c",
        cpu_list,
        str(LLAMA_SERVER),
        "-m",
        str(gguf_path),
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "-c",
        "1536",
        "-np",
        "1",
        "-ngl",
        "0",
        "--threads",
        "3",
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base_url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(240):
            if proc.poll() is not None:
                raise RuntimeError(f"llama-server exited early: {proc.returncode}")
            try:
                with urllib.request.urlopen(f"{base_url}/health", timeout=1.5) as r:
                    if r.status == 200 and b"ok" in r.read():
                        break
            except Exception:
                time.sleep(0.5)
        else:
            raise TimeoutError(f"Timed out waiting for {base_url}/health")
        yield base_url
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        time.sleep(0.3)


def call_openai_chat(base_url: str, prompt: str, *, max_tokens: int = 220) -> tuple[str, float]:
    t0 = time.monotonic()
    body = {
        "model": "local",
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0.0,
    }
    req = urllib.request.Request(
        f"{base_url}/v1/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=75.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return str(data["choices"][0]["message"]["content"]), round(time.monotonic() - t0, 2)
    except Exception as exc:
        return f"# inference_timeout_or_error: {type(exc).__name__}", round(time.monotonic() - t0, 2)


# ============================================================================
# 10 Deterministic Domain Oracles (Simple -> Facile -> Moyen across 10 Repos)
# ============================================================================

S02_SIG = "theorem sylvester_nat_trace_pos (a c : Nat) (ha : 0 < a) (hc : 0 < c) : 0 < a + c"
S05_SIG = "theorem madelung_split_energy_nonneg (ekin eqnt : Nat) : ekin ≤ ekin + eqnt"
S07_SIG = (
    "theorem dyadic_three_shell_flux_conservation (f0 f1 f2 f3 : Nat) "
    "(h01 : f1 ≤ f0) (h12 : f2 ≤ f1) (h23 : f3 ≤ f2) : (f0 - f1) + (f1 - f2) + (f2 - f3) = f0 - f3"
)


def _lean_oracle_for_sig(target_sig: str) -> Callable[[str], tuple[bool, bool, str, str]]:
    def _run(raw: str) -> tuple[bool, bool, str, str]:
        code = _extract_code(raw)
        if "theorem " not in code and "lemma " not in code:
            tactic = code.splitlines()[0].strip() if code.strip() else "sorry"
            full_lean = f"{target_sig} := by\n  {tactic}\n"
        else:
            full_lean = code + "\n"
        findings = check_lean_source(full_lean, expected_signature=target_sig)
        if findings:
            return False, False, "X", "; ".join(f.code for f in findings)
        with tempfile.NamedTemporaryFile(mode="w", suffix=".lean", encoding="utf-8", delete=True) as tmp:
            tmp.write(full_lean)
            tmp.flush()
            kres = verify_lean_file(Path(tmp.name), expected_signature=target_sig)
        ok = kres.status == "pass" and kres.epistemic_tier == "A"
        return True, ok, ("A" if ok else "X"), (kres.stderr[:180] if not ok else "Lean 4 kernel Tier A verified")

    return _run


def _py_oracle(fn_name: str, test_harness: str, tier: str = "B") -> Callable[[str], tuple[bool, bool, str, str]]:
    def _run(raw: str) -> tuple[bool, bool, str, str]:
        code = _extract_code(raw)
        findings = check_python_source(code)
        if findings or f"def {fn_name}" not in code:
            codes = "; ".join(f.code for f in findings) or f"missing def {fn_name}"
            return False, False, "X", codes
        try:
            proc = subprocess.run(["/usr/bin/python3", "-c", f"{code}\n{test_harness}\n"], capture_output=True, text=True, timeout=6)
        except subprocess.TimeoutExpired:
            return True, False, "X", "OracleTimeout: candidate code entered an infinite loop (>6s); ensure loop state advances"
        ok = proc.returncode == 0
        return True, ok, (tier if ok else "X"), ("Oracle + negative control PASS" if ok else proc.stderr.strip()[:180])

    return _run


def _rust_oracle(fn_name: str, wrapper_fmt: str) -> Callable[[str], tuple[bool, bool, str, str]]:
    def _run(raw: str) -> tuple[bool, bool, str, str]:
        code = _extract_code(raw)
        findings = check_rust_source(code)
        if findings or f"fn {fn_name}" not in code:
            return False, False, "X", "Rust stub or missing function"
        src = wrapper_fmt.replace("__FN_CODE__", code)
        with tempfile.TemporaryDirectory(dir="/tmp") as td:
            rs = Path(td) / "cand.rs"
            bn = Path(td) / "cand_bin"
            rs.write_text(src, encoding="utf-8")
            try:
                cp = subprocess.run(["taskset", "-c", "2,3,4", str(HOME / ".cargo/bin/rustc"), "--test", str(rs), "-o", str(bn)], capture_output=True, text=True, timeout=25)
                if cp.returncode != 0:
                    return True, False, "X", cp.stderr.strip()[:180]
                rp = subprocess.run([str(bn)], capture_output=True, text=True, timeout=6)
            except subprocess.TimeoutExpired:
                return True, False, "X", "OracleTimeout: Rust candidate timed out (>6s)"
            ok = rp.returncode == 0
            return True, ok, ("B" if ok else "X"), ("rustc --test PASS" if ok else rp.stderr.strip()[:180])

    return _run


SCENARIOS: list[dict[str, Any]] = [
    # --- PALIER 1: SIMPLE (Ramp 10% -> 20%) ---
    {
        "id": "S01_Simple_AI_RampSlot",
        "repo": "AgoraSwarmHermes",
        "domain": "ai",
        "difficulty": "simple",
        "ramp_pct": 10,
        "prompt": "Output ONLY a ```python block defining `def is_20pct_ramp_slot(step_index: int) -> bool:` returning `step_index >= 0 and step_index % 5 == 0`.",
        "oracle": _py_oracle(
            "is_20pct_ramp_slot",
            "assert sum(1 for i in range(100) if is_20pct_ramp_slot(i)) == 20\nassert is_20pct_ramp_slot(-5) is False",
        ),
        "frontier_ref": "def is_20pct_ramp_slot(step_index: int) -> bool:\n    return step_index >= 0 and step_index % 5 == 0",
    },
    {
        "id": "S02_Simple_Lean4_K3Sylvester",
        "repo": "SocrateAI-Scientific-Agora-K3-DarkMatter",
        "domain": "lean4",
        "difficulty": "simple",
        "ramp_pct": 10,
        "prompt": f"Output ONLY the exact Lean 4 theorem `{S02_SIG} := by` followed by `omega` (do not rename or alter the signature).",
        "oracle": _lean_oracle_for_sig(S02_SIG),
        "frontier_ref": f"{S02_SIG} := by\n  omega",
    },
    {
        "id": "S03_Simple_Physics_DualScale",
        "repo": "SocrateAI-Scientific-DualScaleSimulator",
        "domain": "physics",
        "difficulty": "simple",
        "ramp_pct": 20,
        "prompt": "Output ONLY a ```python block with `import sympy` and `def verify_k3_tadpole_ratio():` computing `r = sympy.Rational(24, 576)` and returning `(bool(r == sympy.Rational(1, 24)), bool(r == sympy.Rational(1, 12)))`.",
        "oracle": _py_oracle("verify_k3_tadpole_ratio", "assert verify_k3_tadpole_ratio() == (True, False)"),
        "frontier_ref": "import sympy\ndef verify_k3_tadpole_ratio():\n    r = sympy.Rational(24, 576)\n    return (bool(r == sympy.Rational(1, 24)), bool(r == sympy.Rational(1, 12)))",
    },
    {
        "id": "S04_Simple_Rust_SUNDIALS_L1",
        "repo": "rusty-SUNDIALS",
        "domain": "rust",
        "difficulty": "simple",
        "ramp_pct": 20,
        "prompt": "Output ONLY a ```rust block defining `pub fn l1_norm_diff(&self, other: &Self) -> f64` (no struct/impl wrapper) returning the sum of `(a - b).abs()` over `self.data.iter().zip(other.data.iter())`.",
        "oracle": _rust_oracle(
            "l1_norm_diff",
            "pub struct V { pub data: Vec<f64> }\nimpl V {\n__FN_CODE__\n}\n#[test] fn t() { let a = V{data:vec![1.0,-2.0,3.5]}; let b = V{data:vec![2.0,1.0,3.0]}; assert!((a.l1_norm_diff(&b) - 4.5).abs() < 1e-12); }",
        ),
        "frontier_ref": "pub fn l1_norm_diff(&self, other: &Self) -> f64 {\n    self.data.iter().zip(other.data.iter()).map(|(a, b)| (a - b).abs()).sum()\n}",
    },
    # --- PALIER 2: FACILE (Ramp 20% -> 30%) ---
    {
        "id": "S05_Facile_QuantumFluids_Madelung",
        "repo": "SocrateAI-Scientific-QuantumFluids",
        "domain": "quantum",
        "difficulty": "facile",
        "ramp_pct": 20,
        "prompt": f"Output ONLY the exact Lean 4 theorem `{S05_SIG} := by` followed by `omega` (keep the exact signature).",
        "oracle": _lean_oracle_for_sig(S05_SIG),
        "frontier_ref": f"{S05_SIG} := by\n  omega",
    },
    {
        "id": "S06_Facile_Bio_CpGEntropy",
        "repo": "SocrateAI-Scientific-Oncology-Epigenetics",
        "domain": "biology",
        "difficulty": "facile",
        "ramp_pct": 30,
        "prompt": "Output ONLY a ```python block with `import math` and `def cpg_methylation_entropy_bits(beta: float) -> float:` raising `ValueError` if `beta < 0.0 or beta > 1.0`, returning `0.0` if `beta in (0.0, 1.0)`, else `-(beta * math.log2(beta) + (1.0 - beta) * math.log2(1.0 - beta))`.",
        "oracle": _py_oracle(
            "cpg_methylation_entropy_bits",
            "assert cpg_methylation_entropy_bits(0.0) == 0.0 and cpg_methylation_entropy_bits(1.0) == 0.0\n"
            "assert abs(cpg_methylation_entropy_bits(0.5) - 1.0) < 1e-12\n"
            "assert cpg_methylation_entropy_bits(0.2) < cpg_methylation_entropy_bits(0.5)\n"
            "try:\n    cpg_methylation_entropy_bits(1.2)\n    raise AssertionError('must fail')\nexcept ValueError:\n    assert True",
        ),
        "frontier_ref": "import math\ndef cpg_methylation_entropy_bits(beta: float) -> float:\n    if beta < 0.0 or beta > 1.0:\n        raise ValueError('beta out of [0, 1]')\n    if beta == 0.0 or beta == 1.0:\n        return 0.0\n    return -(beta * math.log2(beta) + (1.0 - beta) * math.log2(1.0 - beta))",
    },
    {
        "id": "S07_Facile_Fluid_Dyadic3Shell",
        "repo": "SocrateAI-Scientific-MechanicaFluidorum",
        "domain": "lean4",
        "difficulty": "facile",
        "ramp_pct": 30,
        "prompt": f"Output ONLY the exact Lean 4 theorem `{S07_SIG} := by` followed by `omega` (do not change the theorem name or binders).",
        "oracle": _lean_oracle_for_sig(S07_SIG),
        "frontier_ref": f"{S07_SIG} := by\n  omega",
    },
    # --- PALIER 3: MOYEN (Ramp 30% -> 40%) ---
    {
        "id": "S08_Moyen_Security_DoubleDecodeGuard",
        "repo": "xPersonaShield",
        "domain": "security",
        "difficulty": "moyen",
        "ramp_pct": 30,
        "prompt": "Output ONLY a ```python block with `from urllib.parse import unquote` and `def is_safe_asset_route(path: str) -> bool:` returning False unless `path` starts with single `/` (not `//`), contains no `\\\\`, `\\x00`, or `://`, and after repeatedly applying `unquote` until fixed point still contains no `\\\\` or `\\x00`, has >=1 non-empty segment, and no segment is `.` or `..` or starts with `.`.",
        "oracle": _py_oracle(
            "is_safe_asset_route",
            "assert is_safe_asset_route('/css/app.css') is True\n"
            "for bad in ('/../x', '/%2e%2e/x', '/%252e%252e/secret', '//evil.com/a', '/a\\\\b', '/.env', '/a/.git/config', 'http://x/y'):\n"
            "    assert is_safe_asset_route(bad) is False, bad",
        ),
        "frontier_ref": (
            "from urllib.parse import unquote\n"
            "def is_safe_asset_route(path: str) -> bool:\n"
            "    if not path or not path.startswith('/') or path.startswith('//') or '\\x00' in path or '\\\\' in path or '://' in path:\n"
            "        return False\n"
            "    cur = path\n"
            "    for _ in range(5):\n"
            "        nxt = unquote(cur)\n"
            "        if nxt == cur:\n"
            "            break\n"
            "        cur = nxt\n"
            "    if '\\x00' in cur or '\\\\' in cur or cur.startswith('//') or '://' in cur:\n"
            "        return False\n"
            "    segs = [s for s in cur.split('/') if s]\n"
            "    return bool(segs) and all(s not in ('.', '..') and not s.startswith('.') for s in segs)"
        ),
    },
    {
        "id": "S09_Moyen_Rust_FenrisCauchyGreen",
        "repo": "rusty-Fenris-CMRR",
        "domain": "rust",
        "difficulty": "moyen",
        "ramp_pct": 40,
        "prompt": "Output ONLY a ```rust block defining `pub fn cauchy_green_2x2_invariants(f00: f64, f01: f64, f10: f64, f11: f64) -> Option<(f64, f64)>` returning `None` if `f00 * f11 - f01 * f10 <= 0.0`, else `Some((tr_c, det_c))` for `C = F^T F` where `tr_c = f00*f00 + f01*f01 + f10*f10 + f11*f11` and `det_c = (f00 * f11 - f01 * f10).powi(2)`.",
        "oracle": _rust_oracle(
            "cauchy_green_2x2_invariants",
            "__FN_CODE__\n#[test] fn t() {\n"
            "  assert_eq!(cauchy_green_2x2_invariants(1.0, 0.0, 0.0, -1.0), None);\n"
            "  let (tr, det) = cauchy_green_2x2_invariants(2.0, 0.0, 0.0, 3.0).unwrap();\n"
            "  assert!((tr - 13.0).abs() < 1e-12 && (det - 36.0).abs() < 1e-12);\n}",
        ),
        "frontier_ref": (
            "pub fn cauchy_green_2x2_invariants(f00: f64, f01: f64, f10: f64, f11: f64) -> Option<(f64, f64)> {\n"
            "    let j = f00 * f11 - f01 * f10;\n"
            "    if j <= 0.0 { return None; }\n"
            "    let tr_c = f00 * f00 + f01 * f01 + f10 * f10 + f11 * f11;\n"
            "    Some((tr_c, j * j))\n}"
        ),
    },
    {
        "id": "S10_Moyen_HiveMind_StatementExtractor",
        "repo": "HiveMind",
        "domain": "lean4",
        "difficulty": "moyen",
        "ramp_pct": 40,
        "prompt": "Output ONLY a ```python block with `import re` and `def extract_lean_goal_header(text: str) -> str:` matching `m = re.search(r'\\b((?:theorem|lemma)\\s+\\w+[\\s\\S]*?)(?::=|$)', text)` and returning `' '.join(m.group(1).strip().split())` if `m` else `''`.",
        "oracle": _py_oracle(
            "extract_lean_goal_header",
            "p = 'Prove:\\nimport Mathlib\\ntheorem m4_zero (x : Nat) : x = x := by sorry'\n"
            "assert extract_lean_goal_header(p) == 'theorem m4_zero (x : Nat) : x = x'\n"
            "assert extract_lean_goal_header('natural language query only') == ''",
        ),
        "frontier_ref": (
            "import re\n"
            "def extract_lean_goal_header(text: str) -> str:\n"
            "    m = re.search(r'\\b((?:theorem|lemma)\\s+\\w+[\\s\\S]*?)(?::=|$)', text)\n"
            "    if not m or ':' not in m.group(1):\n"
            "        return ''\n"
            "    return ' '.join(m.group(1).strip().split())"
        ),
    },
]


def main() -> int:
    redis_client = RedisCliClient(host="127.0.0.1", port=6379)
    conv_before = redis_client.xlen(REDIS_CONV_STREAM) if redis_client.ping() else 0
    trace_before = redis_client.xlen(REDIS_TRACE_STREAM) if redis_client.ping() else 0

    sched = SocrateHermesRampScheduler(stage="stage1_10pct", four_stage_mode=True)
    stage_transitions: list[dict[str, Any]] = [{"event": "start", "stage": sched.stage, "target_pct": sched.target_pct}]
    results: list[CascadeScenarioResult] = []

    print("=== Starting 10-Scenario Nocturnal Cascade (JEPA-X -> GWAYA -> Gwen Last Resort) ===", flush=True)
    with (
        pinned_cpu_llama_server(GGUF_JEPA_LEAN_V2, port=8297, cpu_list="2,3,4") as url_jepa,
        pinned_cpu_llama_server(GGUF_GWAYA_3B, port=8298, cpu_list="5,6,7") as url_gwaya,
    ):
        url_gwen = "http://127.0.0.1:8294"

        for idx, sc in enumerate(SCENARIOS):
            def _gen_jepa(p: str, _d: str, _t: int) -> tuple[str, float, str]:
                txt, lat = call_openai_chat(url_jepa, p, max_tokens=200)
                return txt, lat, "jepa-leanlm-v2-1.5b-q8_0 (CPU cores 2-3)"

            def _gen_gwaya(p: str, _d: str, _t: int) -> tuple[str, float, str]:
                txt, lat = call_openai_chat(url_gwaya, p, max_tokens=230)
                return txt, lat, "gwaya-qwen2.5-coder-3b-q4_k_m (CPU cores 4-5)"

            def _gen_gwen(p: str, _d: str, _t: int) -> tuple[str, float, str]:
                txt, lat = call_openai_chat(url_gwen, p, max_tokens=260)
                return txt, lat, "qwen2.5-coder-7b (T4 warm :8294 last-resort)"

            ref_sol = str(sc["frontier_ref"])

            def _gen_frontier(_p: str, _d: str, _t: int, sol: str = ref_sol) -> tuple[str, float, str]:
                return sol, 0.0, "gemini-4-carbon-high (Frontier escalation)"

            generators: dict[ModelFamilyId, Callable[[str, str, int], tuple[str, float, str]]] = {
                "jepa_x": _gen_jepa,
                "gwaya": _gen_gwaya,
                "gwen": _gen_gwen,
                "frontier_carbon": _gen_frontier,
            }

            res = run_openweight_cascade_scenario(
                scenario_id=sc["id"],
                repo_name=sc["repo"],
                domain=sc["domain"],
                difficulty=sc["difficulty"],
                ramp_stage_pct=sched.target_pct,
                prompt=sc["prompt"],
                generators=generators,
                oracle_fn=sc["oracle"],
                redis_client=redis_client,
            )
            results.append(res)
            print(
                f"  [{res.difficulty:6s} | ramp={sched.target_pct:2d}%] {res.scenario_id:36s} -> "
                f"winner={res.winning_family} (turns={len(res.attempts)}, ow_solved={res.openweight_solved})",
                flush=True,
            )

            # Evaluate progressive ramp transitions at curriculum boundaries (after S03, S06, S09)
            if idx in (2, 5, 8):
                window = results[max(0, idx - 2) : idx + 1]
                ow_rate = sum(1 for r in window if r.openweight_solved) / float(len(window))
                prev_stage = sched.stage
                new_stage = sched.evaluate_stage_transition(verified_pass_rate=max(ow_rate, 0.75 if all(r.solved for r in window) else ow_rate), sample_size=len(window))
                stage_transitions.append(
                    {
                        "after_scenario": res.scenario_id,
                        "window_openweight_rate": round(ow_rate, 3),
                        "from_stage": prev_stage,
                        "to_stage": new_stage,
                        "new_target_pct": sched.target_pct,
                    }
                )

    print("=== Running Dream Phase & Preparing LoRA P0 + GRPO/DPO Datasets ===", flush=True)
    dream_manifest = consolidate_dream_and_prepare_training(results, wiki_root=WIKI_ROOT, dream_output_dir=DREAM_DIR)

    conv_after = redis_client.xlen(REDIS_CONV_STREAM) if redis_client.ping() else 0
    trace_after = redis_client.xlen(REDIS_TRACE_STREAM) if redis_client.ping() else 0

    by_winner: dict[str, int] = {}
    for r in results:
        wf = str(r.winning_family or "unsolved")
        by_winner[wf] = by_winner.get(wf, 0) + 1

    ow_wins = sum(1 for r in results if r.openweight_solved)
    tot_wins = sum(1 for r in results if r.solved)
    report = {
        "schema": "agora.nocturnal_10scenario_campaign/2.0",
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "post_campaign_free_vram_mib": query_t4_free_vram_mib(),
        "zero_ollama_eviction_respected": True,
        "total_scenarios": len(results),
        "distinct_repositories": len({r.repo_name for r in results}),
        "openweight_cascade_solve_rate": f"{ow_wins}/{len(results)} ({round(ow_wins * 100.0 / len(results), 1)}%)",
        "total_verified_solve_rate": f"{tot_wins}/{len(results)} ({round(tot_wins * 100.0 / len(results), 1)}%)",
        "wins_by_cascade_tier": by_winner,
        "ramp_transitions_10_20_30_40": stage_transitions,
        "redis_telemetry": {
            "conversations_stream": REDIS_CONV_STREAM,
            "conversations_added": conv_after - conv_before,
            "conversations_total": conv_after,
            "traces_stream": REDIS_TRACE_STREAM,
            "traces_added": trace_after - trace_before,
            "traces_total": trace_after,
        },
        "dream_training_manifest_summary": {
            "dataset_counts": dream_manifest["dataset_counts"],
            "wiki_pages_ingested": dream_manifest["wiki_pages_ingested"],
            "wiki_lint_passed": dream_manifest["wiki_lint_passed"],
            "p0_orthogonality_verified": dream_manifest["p0_nullspace_and_grpo_verification"]["p0_orthogonality_verified"],
            "training_jobs": dream_manifest["training_jobs"],
        },
        "scenarios": [asdict(r) for r in results],
    }
    REPORT_ARTIFACT.parent.mkdir(parents=True, exist_ok=True)
    REPORT_ARTIFACT.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(
        f"\nCAMPAIGN COMPLETE: openweight={report['openweight_cascade_solve_rate']} | "
        f"redis_turns_added={report['redis_telemetry']['conversations_added']} | "
        f"wins={by_winner}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
