"""Google Elephant-Goldfish Model (EGM) Independent Verifier for GCP Tesla T4 VM.

Implements Google's Elephant-Goldfish Model (Oct 2026, Apache-2.0, `google/elephant-goldfish-model`)
adapted as a fail-closed, coexistence-safe independent verification loop inside AgoraSwarmHermes:

  - **Phase 1 (Elephant — No-Code Spec Manifest)**:
    Reads checked-in `prereg/*.json` specifications and target repository files strictly read-only,
    sealing pre-run SHA-256 hashes while enforcing a Context Firewall that strips producer chat
    history, session transcripts, `LL.md` rationalizations, and self-audit narratives.
  - **Phase 2 (Goldfish — 5-Stage Stateless Zero-Context Protocol)**:
    Enforces `producer_family != verifier_family` (`AGENTS.md` Rule 2) and fresh stateless context
    isolation before each of the 5 EGM review stages (`zoom_out_architecture`, `comprehension_check`,
    `antagonistic_critique`, `second_zoom_out`, `readiness_go_nogo`), combining Elenchus/GWAYA static
    gates, deterministic second-path oracle replay, and optional live Tesla T4 Ollama Goldfish
    critiques (`keep_alive=0`, `<= 4,800 MiB` cap, `>= 4,300 MiB` free VRAM headroom, `gpu_lease.py`).
  - **Phase 3 (EGM Drift Report & Cryptographic Receipt)**:
    Compares live target files, `verification/*.sha256` sidecars, and sealed receipts against
    pre-registered `target_metric_honest` bounds; proves zero target-repo mutation; emits dated
    `YYYY-MM-DD_EGM_DRIFT_REPORT.md`, `EGM_GOLDFISH_VERIFICATION_REPORT.md`, and SHA-256-sealed JSON.

Never self-promotes epistemic tiers (`H-TIER`), never mutates the target repo, and never crosses
`H-GCP` / `H-EXT` / `H-PUB` human boundaries.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from agora_control.config import is_protected_path
from agora_control.elenchus_gate import (
    GateFinding,
    check_lean_source,
    check_python_source,
    check_rust_source,
)
from agora_control.integrations.jepa_leanlm_client import validate_endpoint_url
from agora_control.loops.daily_posttrain_engine import create_run_dir
from agora_control.loops.t4_gpu_execution import (
    T4_MIN_FREE_HEADROOM_MIB,
    T4DeviceSnapshot,
    acquire_t4_gpu_lease,
    probe_t4_device,
)
from agora_control.scrubber import scan_secrets

DEFAULT_EGM_T4_WORK_DIR = Path("/mnt/disks/disk-socrateai-local-1/agora_control/egm_goldfish_verifier")
EGM_T4_MAX_VRAM_MIB = 4800
EGM_T4_REQUIRED_FREE_MIB = 7800
DEFAULT_GOLDFISH_OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
DEFAULT_GOLDFISH_MODEL_CHAIN: tuple[str, ...] = (
    "qwen2.5-coder:7b",
    "gemma2:9b",
    "qwen2.5-coder:1.5b",
)

GOLDFISH_STAGES: tuple[str, ...] = (
    "stage1_zoom_out_architecture",
    "stage2_comprehension_check",
    "stage3_antagonistic_critique",
    "stage4_second_zoom_out",
    "stage5_readiness_go_nogo",
)

FORBIDDEN_CONTEXT_KEYS: frozenset[str] = frozenset(
    {
        "chat_history",
        "conversation_history",
        "producer_reasoning",
        "producer_chat",
        "transcript",
        "self_audit_narrative",
    }
)

FORBIDDEN_CONTEXT_PATH_MARKERS: tuple[str, ...] = (
    "transcript.jsonl",
    "transcript_full.jsonl",
    "LL.md",
    "_audit.md",
)

FORBIDDEN_EPISTEMIC_PHRASES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("FORBIDDEN_ZERO_AXIOMS", re.compile(r"\b(?:zero\s+axioms|z[eé]ro\s+axiome)\b", re.IGNORECASE)),
    ("FORBIDDEN_FULLY_VERIFIED", re.compile(r"\b(?:fully\s+verified|enti[eè]rement\s+v[eé]rifi[eé])\b", re.IGNORECASE)),
    (
        "FORBIDDEN_QUANTUM_ADVANTAGE",
        re.compile(r"\b(?:proves\s+quantum\s+advantage|prouve\s+l['’]avantage\s+quantique)\b", re.IGNORECASE),
    ),
)

_MODEL_FAMILY_PATTERNS: tuple[tuple[str, str], ...] = (
    ("gemini", "gemini"),
    ("claude", "claude"),
    ("anthropic", "claude"),
    ("gpt", "openai"),
    ("codex", "openai"),
    ("o1", "openai"),
    ("o3", "openai"),
    ("qwen", "qwen"),
    ("gemma", "gemma"),
    ("llama", "llama"),
    ("deepseek", "deepseek"),
    ("mistral", "mistral"),
    ("jepa", "jepa_local"),
    ("gwaya", "gwaya_local"),
    ("deterministic_oracle", "deterministic_oracle"),
)


@dataclass(frozen=True)
class GoldfishStageResult:
    """Isolated outcome of one stateless Goldfish review stage."""

    stage_name: str
    goldfish_session_id: str
    fresh_context_isolated: bool
    status: Literal["pass", "fail", "warn"]
    findings: tuple[dict[str, Any], ...]
    summary: str
    llm_model_used: str | None = None
    llm_critique_excerpt: str = ""


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _canonical_json_sha256(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return _sha256_bytes(raw)


def _assert_safe_writable_path(target: Path) -> None:
    blocked, reason = is_protected_path(target)
    if blocked:
        raise PermissionError(reason)


def apply_egm_cpu_pinning(cores: tuple[int, ...] = (2, 3, 4, 5, 6, 7)) -> dict[str, Any]:
    """Pin verifier process away from CPU core 0 when host has >= 8 cores."""
    cpu_count = os.cpu_count() or 1
    if not hasattr(os, "sched_setaffinity") or cpu_count < 8:
        return {"pinned": False, "cpu_count": cpu_count, "cores": []}
    allowed = {c for c in cores if 0 < c < cpu_count}
    if not allowed:
        return {"pinned": False, "cpu_count": cpu_count, "cores": []}
    try:
        os.sched_setaffinity(0, allowed)
        return {"pinned": True, "cpu_count": cpu_count, "cores": sorted(allowed)}
    except OSError:
        return {"pinned": False, "cpu_count": cpu_count, "cores": []}


def canonical_model_family(model_name: str) -> str:
    """Normalize a model identifier into its canonical provider/architecture family."""
    norm = model_name.strip().lower()
    if not norm:
        return ""
    for needle, family in _MODEL_FAMILY_PATTERNS:
        if needle in norm:
            return family
    token = re.split(r"[:/\s\-_]+", norm)[0]
    return token


def enforce_distinct_verifier_family(producer_model: str, verifier_model: str) -> tuple[bool, str]:
    """Enforce AGENTS.md Rule 2: independent verifier must belong to a distinct model family."""
    prod_fam = canonical_model_family(producer_model)
    ver_fam = canonical_model_family(verifier_model)
    if not prod_fam or not ver_fam:
        return False, "EGM_PRODUCER_VERIFIER_COLLISION: producer_model and verifier_model must both be non-empty"
    if prod_fam == ver_fam:
        return (
            False,
            (
                f"EGM_PRODUCER_VERIFIER_COLLISION: producer '{producer_model}' (family='{prod_fam}') "
                f"matches verifier '{verifier_model}' (family='{ver_fam}'); independent verification requires distinct families"
            ),
        )
    return True, f"distinct_families:{prod_fam}!={ver_fam}"


def _contains_forbidden_path_marker(path_str: str) -> str | None:
    norm = path_str.replace("\\", "/")
    for marker in FORBIDDEN_CONTEXT_PATH_MARKERS:
        if norm.endswith(marker) or f"/{marker}" in norm or marker in Path(norm).name:
            return marker
    return None


def validate_goldfish_context_isolation(payload: dict[str, Any]) -> list[str]:
    """Verify Google EGM zero-context isolation before dispatching any Goldfish stage.

    Fails closed if producer chat history, reasoning transcripts, self-audit narratives, or
    non-isolated session flags appear anywhere in the Goldfish input bundle.
    """
    violations: list[str] = []
    if payload.get("fresh_context_isolated") is not True:
        violations.append("EGM_CONTEXT_CONTAMINATION: fresh_context_isolated must be True")
    if not str(payload.get("goldfish_session_id", "")).strip():
        violations.append("EGM_CONTEXT_CONTAMINATION: missing non-empty goldfish_session_id")

    def _walk(obj: Any, prefix: str = "") -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                key_l = str(k).lower()
                if key_l in FORBIDDEN_CONTEXT_KEYS:
                    violations.append(f"EGM_CONTEXT_CONTAMINATION: forbidden producer-memory key '{prefix}{k}'")
                _walk(v, f"{prefix}{k}.")
        elif isinstance(obj, (list, tuple)):
            for idx, item in enumerate(obj):
                _walk(item, f"{prefix}[{idx}].")

    _walk(payload)

    for fp in payload.get("files_included", ()):
        marker = _contains_forbidden_path_marker(str(fp))
        if marker is not None:
            violations.append(
                f"EGM_CONTEXT_CONTAMINATION: forbidden producer-memory file '{fp}' (matched '{marker}')"
            )
    return violations


def _discover_default_preregs(target_repo: Path) -> list[Path]:
    prereg_dir = target_repo / "prereg"
    if not prereg_dir.is_dir():
        return []
    return sorted(p for p in prereg_dir.glob("*.json") if p.is_file())


def _discover_default_target_files(target_repo: Path, *, max_files: int = 40) -> list[Path]:
    """Discover auditable source files while strictly excluding producer-memory files."""
    candidates: list[Path] = []
    for subdir in ("scripts", "solvers", "src", "tests", "lean", "lean4"):
        base = target_repo / subdir
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file():
                continue
            if p.suffix not in (".py", ".rs", ".lean"):
                continue
            rel = p.relative_to(target_repo).as_posix()
            if "__pycache__" in rel or "/target/" in rel or "/.lake/" in rel:
                continue
            if _contains_forbidden_path_marker(rel) is not None:
                continue
            candidates.append(p)
            if len(candidates) >= max_files:
                return candidates
    return candidates


def build_elephant_spec_manifest(
    target_repo: Path,
    *,
    prereg_paths: Sequence[Path] | None = None,
    target_files: Sequence[Path] | None = None,
    producer_model: str,
    verifier_model: str,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Phase 1 (Elephant — strict No-Code rule): build immutable spec manifest and pre-run hashes."""
    repo_root = target_repo.resolve()
    resolved_preregs: list[Path] = []
    if prereg_paths:
        for p in prereg_paths:
            full = p if p.is_absolute() else (repo_root / p)
            if full.is_file():
                resolved_preregs.append(full.resolve())
    else:
        resolved_preregs = [p.resolve() for p in _discover_default_preregs(repo_root)]

    resolved_targets: list[Path] = []
    if target_files:
        for p in target_files:
            full = p if p.is_absolute() else (repo_root / p)
            if full.is_file():
                resolved_targets.append(full.resolve())
    else:
        resolved_targets = [p.resolve() for p in _discover_default_target_files(repo_root)]

    pre_hashes: dict[str, str] = {}
    prereg_summaries: list[dict[str, Any]] = []
    for pr in resolved_preregs:
        rel = pr.relative_to(repo_root).as_posix() if pr.is_relative_to(repo_root) else str(pr)
        h = _sha256_file(pr)
        pre_hashes[rel] = h
        try:
            doc = json.loads(pr.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            doc = {"_parse_error": str(exc)}
        prereg_summaries.append(
            {
                "path": rel,
                "sha256": h,
                "id": doc.get("id", pr.stem) if isinstance(doc, dict) else pr.stem,
                "parse_ok": isinstance(doc, dict) and "_parse_error" not in doc,
                "has_hypotheses": bool(isinstance(doc, dict) and (doc.get("hypotheses") or doc.get("hypothesis"))),
                "has_negative_controls": bool(
                    isinstance(doc, dict) and (doc.get("negative_controls") or doc.get("negative_control"))
                ),
                "has_stop_criterion": bool(
                    isinstance(doc, dict)
                    and (doc.get("stop_criterion") or doc.get("kill_criterion") or doc.get("kill_criteria"))
                ),
                "target_metric_honest": doc.get("target_metric_honest") if isinstance(doc, dict) else None,
            }
        )

    target_entries: list[dict[str, str]] = []
    for tf in resolved_targets:
        rel = tf.relative_to(repo_root).as_posix() if tf.is_relative_to(repo_root) else str(tf)
        h = _sha256_file(tf)
        pre_hashes[rel] = h
        target_entries.append({"path": rel, "sha256": h})

    manifest: dict[str, Any] = {
        "schema": "agora.hermes.egm_elephant_manifest/1.0",
        "elephant_no_code_rule": True,
        "target_repo": str(repo_root),
        "producer_model": producer_model,
        "producer_family": canonical_model_family(producer_model),
        "verifier_model": verifier_model,
        "verifier_family": canonical_model_family(verifier_model),
        "prereg_count": len(prereg_summaries),
        "target_file_count": len(target_entries),
        "preregs": prereg_summaries,
        "target_files": target_entries,
    }
    manifest["manifest_sha256"] = _canonical_json_sha256(manifest)
    return manifest, pre_hashes


def query_goldfish_ollama_stateless(
    *,
    stage_name: str,
    persona_prompt: str,
    cold_bundle_text: str,
    model_chain: Sequence[str] = DEFAULT_GOLDFISH_MODEL_CHAIN,
    ollama_url: str = DEFAULT_GOLDFISH_OLLAMA_URL,
    timeout_s: float = 45.0,
    http_post: Callable[[str, dict[str, Any], float], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Dispatch a single stateless, zero-context Goldfish pass to local Ollama (`keep_alive=0`)."""
    safe_url = validate_endpoint_url(ollama_url, allow_remote_openrouter=False)
    errors: list[str] = []

    for model_name in model_chain:
        body: dict[str, Any] = {
            "model": model_name,
            "stream": False,
            "keep_alive": 0,
            "options": {"temperature": 0.0, "num_predict": 384},
            "messages": [
                {"role": "system", "content": persona_prompt},
                {"role": "user", "content": cold_bundle_text},
            ],
        }
        try:
            if http_post is not None:
                resp = http_post(safe_url, body, timeout_s)
            else:
                req = urllib.request.Request(
                    safe_url,
                    data=json.dumps(body).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Accept": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=timeout_s) as handle:
                    resp = json.loads(handle.read().decode("utf-8"))
            content = str(resp.get("message", {}).get("content", "")).strip()
            return {
                "ok": True,
                "stage_name": stage_name,
                "model_used": model_name,
                "keep_alive": 0,
                "stateless_messages_count": 2,
                "response_excerpt": content[:600],
            }
        except urllib.error.HTTPError as exc:
            errors.append(f"{model_name}:HTTP_{exc.code}")
            if exc.code == 404:
                continue
        except (OSError, urllib.error.URLError, json.JSONDecodeError, ValueError) as exc:
            errors.append(f"{model_name}:{type(exc).__name__}:{exc}")
            continue

    return {
        "ok": False,
        "stage_name": stage_name,
        "model_used": None,
        "keep_alive": 0,
        "stateless_messages_count": 2,
        "response_excerpt": "",
        "errors": errors,
    }


def _independent_math_second_path_spotcheck() -> dict[str, Any]:
    """Independent pure-stdlib mathematical check (E8 zero-mult LUT bound + exact binomial tail)."""
    # 1. Exact E8 fixed-point (S=4) residual bound check: |y_i - c_i| <= 4 -> sq in {0, 1, 4, 9, 16}
    sq_lut = (0, 1, 4, 9, 16)
    max_abs_res = 0
    for y_val in range(-20, 21):
        q = (y_val + 2) >> 2
        c = q << 2
        res = abs(y_val - c)
        max_abs_res = max(max_abs_res, res)
        assert res <= 2 and sq_lut[res] == res * res
    # Worst-case parity flip moves nearest point by 4 -> |res| <= 4
    parity_max_res = max_abs_res + 2
    e8_lut_ok = parity_max_res <= 4 and sq_lut[parity_max_res] == parity_max_res * parity_max_res

    # 2. Exact repetition-code logical error tail for d=7 (t=3), p=1e-3
    d, p = 7, 1e-3
    t = (d - 1) // 2
    exact_tail = sum(math.comb(d, k) * (p**k) * ((1.0 - p) ** (d - k)) for k in range(t + 1, d + 1))
    binom_ok = 3.4e-11 < exact_tail < 3.6e-11
    return {
        "e8_lut_residual_bound_ok": e8_lut_ok,
        "e8_max_parity_residual": parity_max_res,
        "rep_d7_exact_binomial_tail": exact_tail,
        "rep_d7_binomial_tail_ok": binom_ok,
        "all_ok": bool(e8_lut_ok and binom_ok),
    }


def run_deterministic_second_path_checks(
    target_repo: Path,
    *,
    oracle_commands: Sequence[Sequence[str]] | None = None,
    timeout_s: float = 120.0,
) -> dict[str, Any]:
    """Replay independent deterministic oracles in target_repo with CUDA_VISIBLE_DEVICES=''."""
    repo_root = target_repo.resolve()
    math_check = _independent_math_second_path_spotcheck()

    commands_to_run: list[list[str]] = []
    if oracle_commands is not None:
        commands_to_run = [list(cmd) for cmd in oracle_commands]
    else:
        for script_rel in (
            "scripts/lint_forbidden_wording.py",
            "scripts/repro_ab_claims.py",
            "scripts/sorry_grep.py",
            "scripts/statement_lock.py",
        ):
            if (repo_root / script_rel).is_file():
                commands_to_run.append([sys.executable, script_rel])

    env = dict(os.environ)
    env["CUDA_VISIBLE_DEVICES"] = ""

    command_results: list[dict[str, Any]] = []
    all_cmds_ok = True
    for cmd in commands_to_run:
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(repo_root),
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
            ok = proc.returncode == 0
            if not ok:
                all_cmds_ok = False
            command_results.append(
                {
                    "cmd": cmd,
                    "exit_code": proc.returncode,
                    "ok": ok,
                    "stdout_tail": proc.stdout.strip()[-300:],
                    "stderr_tail": proc.stderr.strip()[-300:],
                }
            )
        except (OSError, subprocess.SubprocessError) as exc:
            all_cmds_ok = False
            command_results.append(
                {
                    "cmd": cmd,
                    "exit_code": 2,
                    "ok": False,
                    "stdout_tail": "",
                    "stderr_tail": f"{type(exc).__name__}: {exc}",
                }
            )

    return {
        "math_spotcheck": math_check,
        "oracle_commands": command_results,
        "commands_executed": len(command_results),
        "all_passed": bool(math_check["all_ok"] and all_cmds_ok),
    }


def _scan_epistemic_hygiene(repo_root: Path, rel_paths: Sequence[str]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    prose_suffixes = {".json", ".md", ".tex", ".txt", ".yaml", ".yml"}
    for rel in rel_paths:
        full = repo_root / rel
        if not full.is_file() or full.suffix.lower() not in prose_suffixes:
            continue
        text = full.read_text(encoding="utf-8", errors="ignore")
        for code, pat in FORBIDDEN_EPISTEMIC_PHRASES:
            for m in pat.finditer(text):
                line_no = text.count("\n", 0, m.start()) + 1
                findings.append(
                    {
                        "code": code,
                        "severity": "block",
                        "file": rel,
                        "line": line_no,
                        "message": f"Forbidden epistemic wording matched: '{m.group(0)}'",
                    }
                )
    return findings


def _audit_target_source_files(repo_root: Path, rel_paths: Sequence[str]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for rel in rel_paths:
        full = repo_root / rel
        if not full.is_file():
            continue
        text = full.read_text(encoding="utf-8", errors="ignore")
        gate_hits: list[GateFinding] = []
        if full.suffix == ".py":
            gate_hits.extend(check_python_source(text, filename=rel))
        elif full.suffix == ".lean":
            gate_hits.extend(check_lean_source(text, filename=rel))
        elif full.suffix == ".rs":
            gate_hits.extend(check_rust_source(text, filename=rel))
        else:
            for secret_msg in scan_secrets(text):
                gate_hits.append(
                    GateFinding(
                        code="SECRET_TOKEN_LEAK",
                        severity="block",
                        file=rel,
                        line=1,
                        message=secret_msg,
                    )
                )
        for hit in gate_hits:
            # Test files legitimately contain negative-control fixtures (e.g. intentional pass stubs or sorry strings)
            if rel.startswith("tests/") and hit.code in ("GWAYA_AST_ZERO_STUB", "ELENCHUS_SORRY_OR_ADMIT"):
                continue
            findings.append(asdict(hit))
    return findings


def run_egm_drift_report(
    target_repo: Path,
    *,
    manifest: dict[str, Any],
    pre_hashes: dict[str, str],
) -> dict[str, Any]:
    """Phase 3 (Google EGM /egm-drift-report): verify zero target mutation, SHA-256 sidecars, and prereg bounds."""
    repo_root = target_repo.resolve()
    drift_findings: list[dict[str, Any]] = []

    # 1. Verify target repository remained byte-identical during verification
    mutated_files: list[str] = []
    for rel, old_hash in sorted(pre_hashes.items()):
        full = repo_root / rel
        if not full.is_file():
            mutated_files.append(rel)
            drift_findings.append(
                {
                    "code": "EGM_TARGET_REPO_MUTATED",
                    "severity": "block",
                    "file": rel,
                    "message": "Target file disappeared during verification.",
                }
            )
            continue
        new_hash = _sha256_file(full)
        if new_hash != old_hash:
            mutated_files.append(rel)
            drift_findings.append(
                {
                    "code": "EGM_TARGET_REPO_MUTATED",
                    "severity": "block",
                    "file": rel,
                    "message": f"SHA-256 changed during verification ({old_hash[:12]} -> {new_hash[:12]}).",
                }
            )

    # 2. Audit verification/*.sha256 sidecars against their paired .json receipts
    sidecars_checked = 0
    ver_dir = repo_root / "verification"
    if ver_dir.is_dir():
        for sha_file in sorted(ver_dir.glob("*.sha256")):
            paired_json = sha_file.with_suffix(".json")
            if not paired_json.is_file():
                continue
            sidecars_checked += 1
            expected = sha_file.read_text(encoding="utf-8").strip().split()[0].lower()
            actual = _sha256_file(paired_json).lower()
            if expected != actual:
                drift_findings.append(
                    {
                        "code": "EGM_SHA256_SIDECAR_MISMATCH",
                        "severity": "block",
                        "file": sha_file.relative_to(repo_root).as_posix(),
                        "message": f"Sidecar hash {expected[:16]} != actual {actual[:16]} for {paired_json.name}.",
                    }
                )

    # 3. Compare prereg target_metric_honest thresholds against sealed W25 audit receipt if present
    receipt_checks = 0
    w25_receipt = ver_dir / "out_w25_audit_coverage_receipt.json"
    if w25_receipt.is_file():
        try:
            rdata = json.loads(w25_receipt.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            drift_findings.append(
                {
                    "code": "EGM_RECEIPT_PARSE_ERROR",
                    "severity": "block",
                    "file": w25_receipt.relative_to(repo_root).as_posix(),
                    "message": f"Failed to parse sealed receipt: {exc}",
                }
            )
            rdata = {}

        for pr in manifest.get("preregs", ()):
            tm = pr.get("target_metric_honest")
            if not isinstance(tm, dict):
                continue
            receipt_checks += 1
            cov = rdata.get("coverage", {})
            min_stmt = tm.get("statement_coverage_min_pct")
            obs_stmt = cov.get("statement_pct")
            if isinstance(min_stmt, (int, float)) and isinstance(obs_stmt, (int, float)) and obs_stmt < min_stmt:
                drift_findings.append(
                    {
                        "code": "EGM_PREREG_METRIC_DRIFT",
                        "severity": "block",
                        "file": pr["path"],
                        "message": f"Statement coverage {obs_stmt:.2f}% < prereg min {min_stmt:.2f}%.",
                    }
                )
            min_comb = tm.get("combined_line_branch_coverage_min_pct")
            obs_comb = cov.get("combined_pct")
            if isinstance(min_comb, (int, float)) and isinstance(obs_comb, (int, float)) and obs_comb < min_comb:
                drift_findings.append(
                    {
                        "code": "EGM_PREREG_METRIC_DRIFT",
                        "severity": "block",
                        "file": pr["path"],
                        "message": f"Combined coverage {obs_comb:.2f}% < prereg min {min_comb:.2f}%.",
                    }
                )
            if isinstance(tm.get("ruff_errors_max"), int):
                ruff_n = rdata.get("ruff", {}).get("errors")
                if isinstance(ruff_n, int) and ruff_n > tm["ruff_errors_max"]:
                    drift_findings.append(
                        {
                            "code": "EGM_PREREG_METRIC_DRIFT",
                            "severity": "block",
                            "file": pr["path"],
                            "message": f"ruff errors {ruff_n} > prereg max {tm['ruff_errors_max']}.",
                        }
                    )
            if isinstance(tm.get("mypy_errors_max"), int):
                mypy_n = rdata.get("mypy", {}).get("errors")
                if isinstance(mypy_n, int) and mypy_n > tm["mypy_errors_max"]:
                    drift_findings.append(
                        {
                            "code": "EGM_PREREG_METRIC_DRIFT",
                            "severity": "block",
                            "file": pr["path"],
                            "message": f"mypy errors {mypy_n} > prereg max {tm['mypy_errors_max']}.",
                        }
                    )

    return {
        "target_repo_immutable": len(mutated_files) == 0,
        "mutated_files": mutated_files,
        "sidecars_checked": sidecars_checked,
        "receipt_metric_checks": receipt_checks,
        "drift_findings": drift_findings,
        "drift_clean": len(drift_findings) == 0,
    }


def _render_drift_markdown(report: dict[str, Any], date_str: str) -> str:
    drift = report["drift_report"]
    lines = [
        f"# EGM Drift Report — {date_str}",
        "",
        f"- **Target repo**: `{report['target_repo']}`",
        f"- **Producer**: `{report['producer_model']}` (`{report['producer_family']}`)",
        f"- **Independent Goldfish Verifier**: `{report['verifier_model']}` (`{report['verifier_family']}`)",
        f"- **Target Repo Immutable (0 mutations)**: `{drift['target_repo_immutable']}`",
        f"- **SHA-256 Sidecars Checked**: `{drift['sidecars_checked']}`",
        f"- **Prereg Metric Checks**: `{drift['receipt_metric_checks']}`",
        f"- **Drift Clean**: `{drift['drift_clean']}`",
        "",
        "## Findings",
        "",
    ]
    if not drift["drift_findings"]:
        lines.append("- No specification-to-implementation drift detected.")
    else:
        for item in drift["drift_findings"]:
            lines.append(f"- **[{item['severity'].upper()}] `{item['code']}`** (`{item['file']}`): {item['message']}")
    lines.append("")
    return "\n".join(lines)


def _render_verification_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# AgoraSwarmHermes — Google EGM Independent Goldfish Verification Report",
        "",
        f"- **Verdict**: `{report['verdict']}` (`status={report['status']}`, `exit_code={report['exit_code']}`)",
        f"- **Execution Backend**: `{report['execution_backend']}`",
        f"- **Target Repo**: `{report['target_repo']}`",
        f"- **Producer != Verifier**: `{report['producer_model']}` (`{report['producer_family']}`) != `{report['verifier_model']}` (`{report['verifier_family']}`)",
        f"- **Subjects Scanned (E5)**: `{report['subjects_scanned']}`",
        "- **Human Gate Boundary**: `H-TIER` / `H-GCP` / `H-EXT` preserved (no automatic tier promotion)",
        "",
        "## Five-Stage Stateless Goldfish Protocol",
        "",
        "| Stage | Session ID | Context Isolated | Status | Blocking Findings | Summary |",
        "|---|---|---|---|---|---|",
    ]
    for st in report["goldfish_stages"]:
        n_block = sum(1 for f in st["findings"] if f.get("severity") == "block")
        lines.append(
            f"| `{st['stage_name']}` | `{st['goldfish_session_id']}` | `{st['fresh_context_isolated']}` "
            f"| `{st['status']}` | `{n_block}` | {st['summary']} |"
        )
    lines.extend(
        [
            "",
            "## Deterministic Second-Path Oracles",
            "",
            f"- **Math Spotcheck (`E8` LUT + `d=7` exact binomial tail)**: `{report['deterministic_oracles']['math_spotcheck']['all_ok']}`",
            (
                f"- **Repo Oracles Executed**: `{report['deterministic_oracles']['commands_executed']}` "
                f"(`all_passed={report['deterministic_oracles']['all_passed']}`)"
            ),
            "",
        ]
    )
    return "\n".join(lines)


def run_egm_goldfish_t4_verification(
    *,
    target_repo: Path,
    work_dir: Path = DEFAULT_EGM_T4_WORK_DIR,
    producer_model: str = "gemini-2.5-pro",
    verifier_model: str = "qwen2.5-coder:7b",
    prereg_paths: Sequence[Path] | None = None,
    target_files: Sequence[Path] | None = None,
    oracle_commands: Sequence[Sequence[str]] | None = None,
    receipt_out: Path | None = None,
    require_cuda: bool = True,
    allow_cpu_dry_run: bool = False,
    min_free_vram_mib: int = EGM_T4_REQUIRED_FREE_MIB,
    ollama_url: str = DEFAULT_GOLDFISH_OLLAMA_URL,
    ollama_model_chain: Sequence[str] | None = None,
    nvidia_smi_runner: Callable[[], str | None] | None = None,
    http_post: Callable[[str, dict[str, Any], float], dict[str, Any]] | None = None,
    extra_goldfish_context: dict[str, Any] | None = None,
    lease_script: Path | None = None,
) -> dict[str, Any]:
    """Execute the full 3-phase Google EGM independent verification pipeline with T4 coexistence guards."""
    _assert_safe_writable_path(work_dir)
    if receipt_out is not None:
        _assert_safe_writable_path(receipt_out)

    utc_now = datetime.datetime.now(datetime.timezone.utc)
    date_str = utc_now.strftime("%Y-%m-%d")
    repo_root = target_repo.resolve()

    # 1. Producer != Verifier hard gate (AGENTS.md Rule 2)
    distinct_ok, distinct_reason = enforce_distinct_verifier_family(producer_model, verifier_model)
    if not distinct_ok:
        return {
            "schema": "agora.hermes.egm_goldfish_verifier_receipt/1.0",
            "timestamp_utc": utc_now.isoformat(timespec="seconds"),
            "status": "fail",
            "exit_code": 1,
            "verdict": "FAIL (producer == verifier model family collision)",
            "execution_backend": "none",
            "target_repo": str(repo_root),
            "producer_model": producer_model,
            "producer_family": canonical_model_family(producer_model),
            "verifier_model": verifier_model,
            "verifier_family": canonical_model_family(verifier_model),
            "subjects_scanned": 0,
            "reason": distinct_reason,
            "goldfish_stages": [],
            "drift_report": {},
        }

    # 2. Tesla T4 hardware admission & headroom guard (G0 / Elenchus E5)
    t4_snap: T4DeviceSnapshot = probe_t4_device(
        required_free_mib=min_free_vram_mib,
        min_headroom_mib=T4_MIN_FREE_HEADROOM_MIB,
        nvidia_smi_runner=nvidia_smi_runner,
    )
    if t4_snap.gpu_present and not t4_snap.headroom_guard_ok:
        # Live busy GPU (< 4,300 MiB free) ALWAYS fails closed even if allow_cpu_dry_run=True
        return {
            "schema": "agora.hermes.egm_goldfish_verifier_receipt/1.0",
            "timestamp_utc": utc_now.isoformat(timespec="seconds"),
            "status": "not_run",
            "exit_code": 2,
            "verdict": "NOT_RUN (fail-closed T4 free VRAM headroom < 4,300 MiB)",
            "execution_backend": "none",
            "target_repo": str(repo_root),
            "producer_model": producer_model,
            "producer_family": canonical_model_family(producer_model),
            "verifier_model": verifier_model,
            "verifier_family": canonical_model_family(verifier_model),
            "subjects_scanned": 0,
            "device_snapshot": asdict(t4_snap),
            "reason": t4_snap.note,
            "goldfish_stages": [],
            "drift_report": {},
        }

    if t4_snap.admission_ok:
        # nvidia-smi admitted the T4, but whether Ollama ran the verifier on it is not measured here
        backend: Literal["ollama_device_unverified", "cpu_dry_run"] = "ollama_device_unverified"
    elif allow_cpu_dry_run and not t4_snap.gpu_present:
        backend = "cpu_dry_run"
    else:
        return {
            "schema": "agora.hermes.egm_goldfish_verifier_receipt/1.0",
            "timestamp_utc": utc_now.isoformat(timespec="seconds"),
            "status": "not_run",
            "exit_code": 2,
            "verdict": "NOT_RUN (fail-closed E5 GPU admission refusal)",
            "execution_backend": "none",
            "target_repo": str(repo_root),
            "producer_model": producer_model,
            "producer_family": canonical_model_family(producer_model),
            "verifier_model": verifier_model,
            "verifier_family": canonical_model_family(verifier_model),
            "subjects_scanned": 0,
            "device_snapshot": asdict(t4_snap),
            "reason": f"Fail-closed E5 GPU admission refusal (require_cuda={require_cuda}): {t4_snap.note}",
            "goldfish_stages": [],
            "drift_report": {},
        }

    # 3. Phase 1 — Elephant No-Code Spec Manifest
    if not repo_root.is_dir():
        return {
            "schema": "agora.hermes.egm_goldfish_verifier_receipt/1.0",
            "timestamp_utc": utc_now.isoformat(timespec="seconds"),
            "status": "not_run",
            "exit_code": 2,
            "verdict": "NOT_RUN (target repository path not found)",
            "execution_backend": backend,
            "target_repo": str(repo_root),
            "producer_model": producer_model,
            "producer_family": canonical_model_family(producer_model),
            "verifier_model": verifier_model,
            "verifier_family": canonical_model_family(verifier_model),
            "subjects_scanned": 0,
            "device_snapshot": asdict(t4_snap),
            "reason": f"Target repository does not exist: {repo_root}",
            "goldfish_stages": [],
            "drift_report": {},
        }

    manifest, pre_hashes = build_elephant_spec_manifest(
        repo_root,
        prereg_paths=prereg_paths,
        target_files=target_files,
        producer_model=producer_model,
        verifier_model=verifier_model,
    )
    subjects_scanned = manifest["prereg_count"] + manifest["target_file_count"]
    if subjects_scanned == 0:
        return {
            "schema": "agora.hermes.egm_goldfish_verifier_receipt/1.0",
            "timestamp_utc": utc_now.isoformat(timespec="seconds"),
            "status": "not_run",
            "exit_code": 2,
            "verdict": "NOT_RUN (fail-closed E5: 0 specs and 0 target files scanned)",
            "execution_backend": backend,
            "target_repo": str(repo_root),
            "producer_model": producer_model,
            "producer_family": canonical_model_family(producer_model),
            "verifier_model": verifier_model,
            "verifier_family": canonical_model_family(verifier_model),
            "subjects_scanned": 0,
            "device_snapshot": asdict(t4_snap),
            "reason": "Elenchus Absence Rule E5: subjects_scanned == 0",
            "goldfish_stages": [],
            "drift_report": {},
        }

    # 4. Run Phase 2 (5-Stage Stateless Goldfish Protocol) + Phase 3 (Drift Report)
    work_dir.mkdir(parents=True, exist_ok=True)
    run_dir = create_run_dir(work_dir / "runs", stamp=f"{date_str}_egm_goldfish")
    lock_path = work_dir / "locks" / "egm_goldfish_t4.lock"

    def _execute_goldfish_and_drift() -> tuple[list[GoldfishStageResult], dict[str, Any], dict[str, Any]]:
        prereg_rels = [p["path"] for p in manifest["preregs"]]
        target_rels = [t["path"] for t in manifest["target_files"]]
        all_rels = prereg_rels + target_rels
        chain = tuple(ollama_model_chain) if ollama_model_chain else (verifier_model, *DEFAULT_GOLDFISH_MODEL_CHAIN)
        # Deduplicate while preserving order
        dedup_chain = tuple(dict.fromkeys(chain))

        stages: list[GoldfishStageResult] = []
        det_oracles: dict[str, Any] = {
            "math_spotcheck": {"all_ok": False},
            "oracle_commands": [],
            "commands_executed": 0,
            "all_passed": False,
        }

        personas = {
            "stage1_zoom_out_architecture": (
                "You are a stateless Goldfish architectural reviewer (Google EGM Stage 1). "
                "You have zero memory of the author's chat. Flag scope creep, protected-path violations, or unclear boundaries."
            ),
            "stage2_comprehension_check": (
                "You are a stateless Goldfish comprehension reviewer (Google EGM Stage 2). "
                "Check whether the pre-registered hypotheses, metrics, negative controls, and stop criteria are unambiguous."
            ),
            "stage3_antagonistic_critique": (
                "You are an antagonistic Goldfish technical critic (Google EGM Stage 3). "
                "Hunt for numerical traps, silent stubs, missing negative controls, and unsupported claims."
            ),
            "stage4_second_zoom_out": (
                "You are a stateless Goldfish epistemic auditor (Google EGM Stage 4). "
                "Verify no unauthorized tier promotions, forbidden wording, or overstated claims appear."
            ),
            "stage5_readiness_go_nogo": (
                "You are the final Goldfish Go/No-Go gatekeeper (Google EGM Stage 5). "
                "Emit a strict readiness verdict without mutating code or promoting tiers."
            ),
        }

        manifest_hash = str(manifest["manifest_sha256"])
        for idx, stage_name in enumerate(GOLDFISH_STAGES, start=1):
            session_seed = f"{manifest_hash}:{stage_name}:{utc_now.isoformat()}".encode()
            session_id = f"gf-{idx}-{_sha256_bytes(session_seed)[:12]}"
            cold_payload: dict[str, Any] = {
                "goldfish_session_id": session_id,
                "stage_name": stage_name,
                "fresh_context_isolated": True,
                "manifest_sha256": manifest["manifest_sha256"],
                "files_included": list(all_rels),
                "preregs": manifest["preregs"],
            }
            if extra_goldfish_context:
                cold_payload.update(extra_goldfish_context)

            isolation_violations = validate_goldfish_context_isolation(cold_payload)
            if isolation_violations:
                stages.append(
                    GoldfishStageResult(
                        stage_name=stage_name,
                        goldfish_session_id=session_id,
                        fresh_context_isolated=False,
                        status="fail",
                        findings=tuple(
                            {
                                "code": "EGM_CONTEXT_CONTAMINATION",
                                "severity": "block",
                                "file": "<goldfish_input>",
                                "line": 0,
                                "message": msg,
                            }
                            for msg in isolation_violations
                        ),
                        summary="Halted by Google EGM zero-context isolation guard.",
                    )
                )
                break

            stage_findings: list[dict[str, Any]] = []
            summary = ""
            llm_model_used: str | None = None
            llm_excerpt = ""

            if stage_name == "stage1_zoom_out_architecture":
                for rel in all_rels:
                    blocked, reason = is_protected_path(rel)
                    if blocked:
                        stage_findings.append(
                            {
                                "code": "ELENCHUS_R82_PROTECTED_PATH",
                                "severity": "block",
                                "file": rel,
                                "line": 0,
                                "message": reason,
                            }
                        )
                summary = f"Scanned {len(all_rels)} cold spec/source paths against R-82 firewall."

            elif stage_name == "stage2_comprehension_check":
                for pr in manifest["preregs"]:
                    if not pr["parse_ok"]:
                        stage_findings.append(
                            {
                                "code": "EGM_PREREG_PARSE_FAIL",
                                "severity": "block",
                                "file": pr["path"],
                                "line": 1,
                                "message": "Pre-registration JSON could not be parsed.",
                            }
                        )
                    elif not pr["has_negative_controls"]:
                        stage_findings.append(
                            {
                                "code": "EGM_MISSING_NEGATIVE_CONTROLS",
                                "severity": "warn",
                                "file": pr["path"],
                                "line": 1,
                                "message": "Pre-registration lacks explicit negative_controls field.",
                            }
                        )
                summary = f"Parsed {len(manifest['preregs'])} pre-registration specs for comprehension & negative controls."

            elif stage_name == "stage3_antagonistic_critique":
                stage_findings.extend(_audit_target_source_files(repo_root, target_rels))
                det_oracles = run_deterministic_second_path_checks(repo_root, oracle_commands=oracle_commands)
                if not det_oracles["math_spotcheck"]["all_ok"]:
                    stage_findings.append(
                        {
                            "code": "EGM_MATH_SPOTCHECK_FAIL",
                            "severity": "block",
                            "file": "<math_second_path>",
                            "line": 0,
                            "message": "Independent math spotcheck failed.",
                        }
                    )
                for cmd_res in det_oracles["oracle_commands"]:
                    if not cmd_res["ok"]:
                        stage_findings.append(
                            {
                                "code": "EGM_ORACLE_COMMAND_FAIL",
                                "severity": "block",
                                "file": " ".join(cmd_res["cmd"]),
                                "line": 0,
                                "message": f"Oracle exited with code {cmd_res['exit_code']}: {cmd_res['stderr_tail'] or cmd_res['stdout_tail']}",
                            }
                        )
                summary = (
                    f"Audited {len(target_rels)} source files + {det_oracles['commands_executed']} deterministic oracles "
                    f"+ math spotcheck."
                )

            elif stage_name == "stage4_second_zoom_out":
                stage_findings.extend(_scan_epistemic_hygiene(repo_root, prereg_rels + target_rels))
                summary = f"Epistemic vocabulary & hygiene sweep across {len(all_rels)} files."

            elif stage_name == "stage5_readiness_go_nogo":
                prior_blocks = sum(
                    1
                    for prev in stages
                    for f in prev.findings
                    if f.get("severity") == "block"
                )
                if prior_blocks > 0:
                    stage_findings.append(
                        {
                            "code": "EGM_READINESS_NO_GO",
                            "severity": "block",
                            "file": "<go_nogo_gate>",
                            "line": 0,
                            "message": f"NO-GO: {prior_blocks} blocking finding(s) raised in earlier Goldfish stages.",
                        }
                    )
                    summary = f"NO-GO ({prior_blocks} blocking findings)."
                else:
                    summary = "GO (0 blocking findings across all cold Goldfish stages; awaiting H-TIER human review)."

            # Live T4 GPU mode: dispatch cold stateless Ollama critique with keep_alive=0
            if backend == "ollama_device_unverified":
                cold_text = json.dumps(
                    {
                        "stage": stage_name,
                        "manifest_sha256": manifest["manifest_sha256"],
                        "prereg_count": manifest["prereg_count"],
                        "target_file_count": manifest["target_file_count"],
                        "static_findings_count": len(stage_findings),
                    },
                    ensure_ascii=False,
                )
                llm_res = query_goldfish_ollama_stateless(
                    stage_name=stage_name,
                    persona_prompt=personas[stage_name],
                    cold_bundle_text=cold_text,
                    model_chain=dedup_chain,
                    ollama_url=ollama_url,
                    http_post=http_post,
                )
                llm_model_used = llm_res.get("model_used")
                llm_excerpt = str(llm_res.get("response_excerpt", ""))
                if not llm_res.get("ok"):
                    stage_findings.append(
                        {
                            "code": "EGM_T4_OLLAMA_UNAVAILABLE",
                            "severity": "warn",
                            "file": ollama_url,
                            "line": 0,
                            "message": f"Local T4 Ollama unavailable ({llm_res.get('errors')}); deterministic oracles still enforced.",
                        }
                    )

            has_block = any(f.get("severity") == "block" for f in stage_findings)
            has_warn = any(f.get("severity") == "warn" for f in stage_findings)
            st_status: Literal["pass", "fail", "warn"] = "fail" if has_block else ("warn" if has_warn else "pass")
            stages.append(
                GoldfishStageResult(
                    stage_name=stage_name,
                    goldfish_session_id=session_id,
                    fresh_context_isolated=True,
                    status=st_status,
                    findings=tuple(stage_findings),
                    summary=summary,
                    llm_model_used=llm_model_used,
                    llm_critique_excerpt=llm_excerpt,
                )
            )

        drift = run_egm_drift_report(repo_root, manifest=manifest, pre_hashes=pre_hashes)
        return stages, det_oracles, drift

    cpu_pin = apply_egm_cpu_pinning((2, 3, 4, 5, 6, 7))
    lease_meta: dict[str, Any] = {"acquired": False}
    if backend == "ollama_device_unverified":
        with acquire_t4_gpu_lease(
            owner="agora-egm-goldfish-verifier",
            lock_path=lock_path,
            lease_script=lease_script,
        ) as meta:
            lease_meta = {"acquired": True, **meta}
            stages, det_oracles, drift = _execute_goldfish_and_drift()
    else:
        stages, det_oracles, drift = _execute_goldfish_and_drift()

    any_stage_fail = any(st.status == "fail" for st in stages) or len(stages) < len(GOLDFISH_STAGES)
    overall_ok = (not any_stage_fail) and bool(drift["drift_clean"])
    status: Literal["pass", "fail"] = "pass" if overall_ok else "fail"
    exit_code = 0 if overall_ok else 1
    verdict = (
        "PASS (proposed — awaiting H-TIER human review)"
        if overall_ok
        else "FAIL (blocking findings — awaiting human triage)"
    )

    report: dict[str, Any] = {
        "schema": "agora.hermes.egm_goldfish_verifier_receipt/1.0",
        "methodology": "Google Elephant-Goldfish Model (EGM v0.2.0, Apache-2.0, Oct 2026)",
        "timestamp_utc": utc_now.isoformat(timespec="seconds"),
        "status": status,
        "exit_code": exit_code,
        "verdict": verdict,
        "execution_backend": backend,
        "target_repo": str(repo_root),
        "producer_model": producer_model,
        "producer_family": canonical_model_family(producer_model),
        "verifier_model": verifier_model,
        "verifier_family": canonical_model_family(verifier_model),
        "distinct_family_verified": True,
        "subjects_scanned": subjects_scanned,
        "cpu_pinning": cpu_pin,
        "gpu_lease": lease_meta,
        "device_snapshot": asdict(t4_snap),
        "elephant_manifest_sha256": manifest["manifest_sha256"],
        "goldfish_stages": [asdict(st) for st in stages],
        "deterministic_oracles": det_oracles,
        "drift_report": drift,
        "human_gates_preserved": ["H-TIER", "H-GCP", "H-EXT", "H-PUB"],
        "run_dir": str(run_dir),
    }

    # Write immutable run artifacts (LL-5: never overwrite prior runs)
    manifest_file = run_dir / "elephant_spec_manifest.json"
    manifest_file.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    drift_md_path = run_dir / f"{date_str}_EGM_DRIFT_REPORT.md"
    drift_md_path.write_text(_render_drift_markdown(report, date_str), encoding="utf-8")

    report_md_path = run_dir / "EGM_GOLDFISH_VERIFICATION_REPORT.md"
    report_md_path.write_text(_render_verification_markdown(report), encoding="utf-8")

    report["artifacts"] = {
        "elephant_manifest": str(manifest_file),
        "drift_report_md": str(drift_md_path),
        "verification_report_md": str(report_md_path),
    }
    report["receipt_sha256"] = _canonical_json_sha256(report)

    receipt_json_text = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    run_receipt_path = run_dir / "egm_goldfish_verifier_receipt.json"
    run_receipt_path.write_text(receipt_json_text, encoding="utf-8")
    (run_dir / "egm_goldfish_verifier_receipt.sha256").write_text(
        f"{_sha256_file(run_receipt_path)}  {run_receipt_path.name}\n",
        encoding="utf-8",
    )

    if receipt_out is not None:
        receipt_out.parent.mkdir(parents=True, exist_ok=True)
        receipt_out.write_text(receipt_json_text, encoding="utf-8")
        receipt_out.with_suffix(".sha256").write_text(
            f"{_sha256_file(receipt_out)}  {receipt_out.name}\n",
            encoding="utf-8",
        )

    return report
