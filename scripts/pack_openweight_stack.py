#!/usr/bin/env python3
"""Pack the open-weight Hermes stack: GWAYA-Lite gateway + (optional) registry-approved LoRA + an isolated Hermes profile.

Everything here is a PLAN plus generated files.  Nothing is executed on a GPU, nothing is downloaded, no model is loaded, and
no shell command from the export recipe is run by this script (the merge / convert / quantise steps are not cheap on CPU; they
are written out as exact commands for a later, GPU-day run).

Fail closed:
  * no adapter is packaged unless the manifest names one, the held-out registry marks it MET + promotable, its files and receipt
    still hash to what was evaluated, AND the manifest acknowledges that the evidence is not replicated;
  * otherwise the package uses the base models only and the model card says so;
  * the generated Hermes profile is scanned for any non-loopback URL, any provider other than the local custom one, any
    fallback provider, any key material and any enabled tool, and ``verify`` exits 1 when anything is found.

Sub-commands:  plan --manifest M [--out DIR] [--strict]     build the pack (files only)
               verify --out DIR                              re-check a built pack (hashes, scan, adapter decision)
               scan-hermes CONFIG.yaml                       scan one Hermes config.yaml
Exit codes: 0 ok, 1 verification failed, 2 not run / strict refusal (E5: never 0 when nothing was checked), 3 usage.
"""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import re
import shlex
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

try:
    import yaml
except ImportError:  # pragma: no cover - pyyaml is a project dependency
    yaml = None  # type: ignore[assignment]

MANIFEST_SCHEMA = "agora.openweight_pack_manifest/1"
PACK_SCHEMA = "agora.openweight_pack/1"
REGISTRY_SCHEMA = "hivemind.jepa_x2.adapter_registry/1"
AGORA_ROOT = Path("/mnt/disks/disk-socrateai-local-1/agora_control")
SHARED_HERMES_HOME = AGORA_ROOT / "hermes_home"  # the deployed control center: never written, never inherited
GATEWAY_MODEL_ID = "gwaya-lite"
NO_KEY = "no-key-required"  # placeholder for an OpenAI-compatible client; the gateway is loopback and unauthenticated
ADAPTER_FILES = ("adapter_config.json", "adapter_model.safetensors")
LOOPBACK_NAMES = ("localhost",)

# Provider / vendor names that must never appear anywhere in a generated Hermes profile.
FORBIDDEN_NAMES = (
    "anthropic", "openrouter", "openai", "claude", "gemini", "google", "vertex", "bedrock", "azure", "mistral", "groq", "cohere",
    "together", "fireworks", "deepseek", "xai", "grok", "perplexity", "nous", "huggingface", "replicate", "copilot", "codex",
    "opus", "sonnet", "haiku", "gpt-",
)
ALLOWED_PROVIDERS = ("custom",)
SECRET_PATTERNS = tuple(re.compile(p) for p in (r"sk-[A-Za-z0-9_-]{8,}", r"ghp_[A-Za-z0-9]{8,}", r"github_pat_", r"AIza[0-9A-Za-z_-]{10,}", r"Bearer\s+\S{8,}",
                                                r"xox[bap]-", r"-----BEGIN"))
URL_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*://[^\s\"'<>]+")
HOSTLIKE_KEYS = ("base_url", "url", "endpoint", "host", "api_base", "baseurl", "proxy")
AUX_TASKS = ("compression", "vision", "web_extract", "session_search", "skills_hub", "approval", "mcp", "flush_memories", "title_generation")


class PackError(RuntimeError):
    """Usage / input problem (exit 3)."""


# ------------------------------------------------------------------------------------------------ small helpers
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write_text(path: Path, text: str, mode: Optional[int] = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if mode is not None:
        path.chmod(mode)


def is_loopback_host(host: str) -> bool:
    h = (host or "").strip().strip("[]").lower()
    if h in LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def url_is_loopback(url: str) -> bool:
    try:
        parts = urlsplit(url)
        return bool(parts.scheme) and is_loopback_host(parts.hostname or "")
    except ValueError:
        return False


def load_json(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def expand(p: Any) -> Path:
    return Path(str(p)).expanduser()


# ------------------------------------------------------------------------------------------------ manifest
DEFAULT_MANIFEST: Dict[str, Any] = {
    "schema": MANIFEST_SCHEMA,
    "name": "hermes-openweight",
    "registry": "/mnt/disks/disk-socrateai-local-1/hivemind_lean4_jepa/jepa_x2_adapter_registry.json",
    "hivemind_root": "~/HiveMind",
    "adapter": {"select": "none", "acknowledge_unreplicated": False, "base_model_path": "", "llama_cpp": "~/gwaya-lite/llama.cpp", "quant": "Q4_K_M"},
    "gateway": {"host": "127.0.0.1", "port": 8099, "ladder": "1.5b,3b,7b", "ctx": 4096, "max_rounds": 3, "max_resident_mib": 7500,
                "ollama_url": "http://127.0.0.1:11434"},
    "ollama_parameters": {"temperature": 0.2, "top_p": 0.95, "num_ctx": 4096, "seed": 20261221, "repeat_penalty": 1.05, "num_predict": 512},
    "hermes": {"home": "/mnt/disks/disk-socrateai-local-1/agora_control/hermes_home_openweight", "tools": "off"},
}


def merge_defaults(base: Dict[str, Any], over: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for k, v in over.items():
        out[k] = merge_defaults(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def load_manifest(path: Optional[Path]) -> Dict[str, Any]:
    raw = load_json(path) if path else {}
    if raw and raw.get("schema") != MANIFEST_SCHEMA:
        raise PackError(f"manifest schema must be {MANIFEST_SCHEMA!r}, got {raw.get('schema')!r}")
    m = merge_defaults(DEFAULT_MANIFEST, raw)
    g = m["gateway"]
    if not isinstance(g["port"], int) or not 1 <= g["port"] <= 65535:
        raise PackError("gateway.port must be an integer in 1..65535")
    for key in ("host",):
        if not is_loopback_host(str(g[key])):
            raise PackError(f"gateway.{key} must be loopback (got {g[key]!r}); this pack never exposes the gateway")
    if not url_is_loopback(str(g["ollama_url"])):
        raise PackError(f"gateway.ollama_url must be loopback (got {g['ollama_url']!r})")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,62}", str(m["name"])):
        raise PackError("name must match [a-z0-9][a-z0-9_.-]{0,62}")
    if m["hermes"]["tools"] not in ("off",):
        raise PackError("hermes.tools: only 'off' is supported (tools are disabled in the generated profile)")
    return m


# ------------------------------------------------------------------------------------------------ adapter decision (fail closed)
def read_registry(path: Path) -> Dict[str, Any]:
    reg = load_json(path)
    if not isinstance(reg, dict) or reg.get("schema") != REGISTRY_SCHEMA or not isinstance(reg.get("adapters"), dict):
        raise PackError(f"not an adapter registry ({REGISTRY_SCHEMA}): {path}")
    return reg


def _receipt(entry: Dict[str, Any]) -> Dict[str, Any]:
    try:
        return load_json(Path(entry["receipt"]))
    except (OSError, KeyError, ValueError):
        return {}


def check_entry(key: str, entry: Dict[str, Any]) -> List[str]:
    """Problems that stop an adapter from being packaged ([] = the registry entry still holds)."""
    problems: List[str] = []
    if entry.get("verdict") != "MET" or entry.get("promotable") is not True:
        problems.append(f"verdict {entry.get('verdict')!r} / promotable {entry.get('promotable')!r} is not MET/True")
    adir = Path(entry.get("path") or key)
    try:
        for name in ADAPTER_FILES:
            if sha256_file(adir / name) != entry["adapter_sha256"][name]:
                problems.append(f"{name} changed since evaluation")
    except (OSError, KeyError, TypeError) as exc:
        problems.append(f"adapter files not verifiable: {type(exc).__name__}")
    try:
        if sha256_file(Path(entry["receipt"])) != entry["receipt_file_sha256"]:
            problems.append("receipt file changed since registration")
    except (OSError, KeyError, TypeError) as exc:
        problems.append(f"receipt not verifiable: {type(exc).__name__}")
    rec = _receipt(entry)
    if rec and (rec.get("verdict") != "MET" or rec.get("promotable") is not True):
        problems.append("receipt itself does not say MET/promotable")
    if rec and rec.get("adapter_sha256") != entry.get("adapter_sha256"):
        problems.append("receipt hashes differ from registry hashes")
    return problems


def replication_siblings(reg: Dict[str, Any], key: str, entry: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Other registry entries for the same domain + base model whose verdict is not MET (failed replication attempts)."""
    dom = _receipt(entry).get("domain")
    sib: List[Dict[str, Any]] = []
    for k, e in reg["adapters"].items():
        if k == key or e.get("base_model") != entry.get("base_model"):
            continue
        r = _receipt(e)
        if dom and r.get("domain") == dom and e.get("verdict") != "MET":
            sib.append({"path": k, "verdict": e.get("verdict"), "reasons": r.get("reasons", []),
                        "delta_auroc": (r.get("delta_vs_base") or {}).get("delta_auroc"),
                        "ci": [(r.get("delta_vs_base") or {}).get("ci_low"), (r.get("delta_vs_base") or {}).get("ci_high")]})
    return sib


def registry_overview(manifest: Dict[str, Any]) -> List[Dict[str, Any]]:
    """One row per registry entry (domain, verdict, delta, CI): the replication picture the card must show.  [] if the registry is unreadable."""
    try:
        reg = read_registry(expand(manifest["registry"]))
    except (OSError, ValueError, PackError):
        return []
    rows = []
    for k, e in sorted(reg["adapters"].items()):
        n = adapter_numbers(e)
        rows.append({"path": k, "domain": n["domain"], "verdict": e.get("verdict"), "promotable": e.get("promotable"), "delta_vs_base": n["delta_vs_base"],
                     "delta_vs_base_ci95": n["delta_vs_base_ci95"], "delta_vs_length_only_ci95": n["delta_vs_length_only_ci95"], "n_clusters": n["n_clusters"]})
    return rows


def adapter_numbers(entry: Dict[str, Any]) -> Dict[str, Any]:
    r = _receipt(entry)
    d, ln = r.get("delta_vs_base") or {}, r.get("delta_vs_length") or {}
    lm = (r.get("length_matched") or {}).get("delta") or {}
    return {"domain": r.get("domain"), "n_pos": r.get("n_pos"), "n_neg": r.get("n_neg"), "n_clusters": r.get("n_clusters"),
            "auroc_base": d.get("baseline_auroc"), "auroc_adapter": d.get("treatment_auroc"),
            "delta_vs_base": d.get("delta_auroc"), "delta_vs_base_ci95": [d.get("ci_low"), d.get("ci_high")],
            "delta_vs_length_only": ln.get("delta_auroc"), "delta_vs_length_only_ci95": [ln.get("ci_low"), ln.get("ci_high")],
            "delta_length_matched": lm.get("delta_auroc"), "delta_length_matched_ci95": [lm.get("ci_low"), lm.get("ci_high")],
            "bootstrap_unit": d.get("bootstrap_unit"), "written_utc": r.get("written_utc"), "receipt_sha256": r.get("receipt_sha256")}


def decide_adapter(manifest: Dict[str, Any]) -> Dict[str, Any]:
    """The adapter decision.  ``status`` is BASE_ONLY (no adapter requested), REJECTED (requested, refused: base only) or APPROVED."""
    a = manifest["adapter"]
    sel = str(a.get("select") or "none")
    dec: Dict[str, Any] = {"requested": sel, "status": "BASE_ONLY", "adapter": None, "reasons": [], "warnings": [], "registry": str(manifest["registry"])}
    if sel == "none":
        dec["reasons"].append("manifest adapter.select = 'none': base models only (the default)")
        return dec
    dec["status"] = "REJECTED"
    try:
        reg = read_registry(expand(manifest["registry"]))
    except (OSError, ValueError, PackError) as exc:
        dec["reasons"].append(f"registry unreadable ({type(exc).__name__}): base models only")
        return dec
    matches = [(k, e) for k, e in reg["adapters"].items() if sel in (k, e.get("path")) or (_receipt(e).get("domain") == sel and e.get("verdict") == "MET")]
    if not matches:
        dec["reasons"].append(f"no registry entry matches {sel!r}: base models only")
        return dec
    promotable = [(k, e) for k, e in matches if e.get("promotable") is True and e.get("verdict") == "MET"]
    if not promotable:
        dec["reasons"].append(f"{len(matches)} entr(y/ies) match {sel!r} but none is MET/promotable: base models only")
        return dec
    if len(promotable) > 1:
        dec["reasons"].append(f"{sel!r} matches {len(promotable)} promotable adapters; name one by its directory path: base models only")
        return dec
    key, entry = promotable[0]
    problems = check_entry(key, entry)
    if problems:
        dec["reasons"] += problems + ["base models only"]
        return dec
    sib = replication_siblings(reg, key, entry)
    dec["replication_failed_siblings"] = sib
    if sib:
        dec["warnings"].append(f"{len(sib)} later evaluation(s) of the same domain and base model were NOT MET: the MET result did not replicate")
    else:
        dec["warnings"].append("a single held-out evaluation exists; it has never been replicated")
    if not a.get("acknowledge_unreplicated"):
        dec["reasons"].append("adapter.acknowledge_unreplicated is not true: an unreplicated adapter is never applied silently; base models only")
        return dec
    dec["status"] = "APPROVED"
    dec["adapter"] = {"path": key, "base_model": entry["base_model"], "adapter_sha256": entry["adapter_sha256"], "receipt": entry["receipt"],
                      "receipt_file_sha256": entry["receipt_file_sha256"], "numbers": adapter_numbers(entry)}
    return dec


# ------------------------------------------------------------------------------------------------ E16 numbers (read, never typed in)
def e16_numbers(hivemind_root: Path) -> Optional[Dict[str, Any]]:
    p = hivemind_root / "artifacts" / "experiments" / "E16_gwaya_lite_t4_report.json"
    try:
        rep = load_json(p)
        tiers = rep["analysis"]["tiers"]
        out = {"source": "artifacts/experiments/E16_gwaya_lite_t4_report.json", "receipt_sha256": rep.get("receipt_sha256"), "n_problems": rep["n_problems"],
               "tiers": {t: {lab: {"pass_at_1": tiers[t][f"{lab}4096"]["pass_at_1"], "wilson95": tiers[t][f"{lab}4096"]["wilson95"]} for lab in ("R", "L")} for t in tiers if "R4096" in tiers[t]},
               "ladder": rep["analysis"]["escalation_ladder"]}
        return out
    except (OSError, KeyError, ValueError, TypeError):
        return None


# ------------------------------------------------------------------------------------------------ artifacts
def ollama_modelfile(manifest: Dict[str, Any], dec: Dict[str, Any], name: str) -> Tuple[str, str]:
    """(ollama tag, Modelfile text).  Adapter mode builds from the merged GGUF; base mode from the stock tag.  Parameters are explicit."""
    p = manifest["ollama_parameters"]
    if dec["status"] == "APPROVED":
        domain = (dec["adapter"]["numbers"].get("domain") or "adapter").replace("_", "-")
        tag = f"{name}-{domain}-lora:7b-q4km"
        frm = f"FROM ./merged-{manifest['adapter']['quant']}.gguf"
        head = f"# merged LoRA ({dec['adapter']['path']}); evidence: MODEL_CARD.md. Build recipe: export_gguf.sh (not run by the packer).\n"
    else:
        tag = f"{name}-base:7b"
        frm = "FROM qwen2.5-coder:7b-instruct"
        head = "# base model only: no adapter is packaged (see adapter_decision.json).\n"
    lines = [head.rstrip("\n"), frm]
    for k in ("temperature", "top_p", "num_ctx", "seed", "repeat_penalty", "num_predict"):
        lines.append(f"PARAMETER {k} {p[k]}")
    lines.append('SYSTEM """You write small, correct Python functions. Reply with one fenced python code block."""')
    return tag, "\n".join(lines) + "\n"


def export_script(manifest: Dict[str, Any], dec: Dict[str, Any], tag: str, out: Path) -> str:
    """The exact merged-LoRA -> GGUF -> Ollama commands.  Written, never executed here."""
    llama = expand(manifest["adapter"]["llama_cpp"])
    quant = manifest["adapter"]["quant"]
    hdr = ["#!/usr/bin/env bash", "# GENERATED by scripts/pack_openweight_stack.py: a recipe, not executed by the packer.", "set -euo pipefail"]
    if dec["status"] != "APPROVED":
        return "\n".join(hdr + ["echo 'no approved adapter in this pack: nothing to export (base models are served by Ollama as they are).' >&2",
                                "echo 'reason: " + shlex.quote("; ".join(dec["reasons"]))[1:-1] + "' >&2", "exit 2", ""])
    ad = dec["adapter"]
    base_path = str(manifest["adapter"].get("base_model_path") or "")
    base_ref = shlex.quote(base_path) if base_path else shlex.quote(ad["base_model"])
    llama_q = shlex.quote(str(llama))
    work = shlex.quote(str(out / "export"))
    py = [
        "import sys, torch",
        "from transformers import AutoModelForCausalLM, AutoTokenizer",
        "from peft import PeftModel",
        "base, adapter, dest = sys.argv[1:4]",
        "m = AutoModelForCausalLM.from_pretrained(base, torch_dtype=torch.bfloat16, device_map={'': 'cpu'})",
        "m = PeftModel.from_pretrained(m, adapter)",
        "m = m.merge_and_unload()",
        "m.save_pretrained(dest, safe_serialization=True)",
        "AutoTokenizer.from_pretrained(base).save_pretrained(dest)",
    ]
    body = hdr + [
        "# Resource note: the merge holds the 7B model in bf16 on the CPU (about 15 GB RAM) and the f16 GGUF needs about 15 GB of disk.",
        "# Do NOT start it on a GPU-day without checking `free -g` and the disk; it never needs the T4.",
        "export CUDA_VISIBLE_DEVICES=''",
        f"WORK={work}",
        f"LLAMA={llama_q}",
        'mkdir -p "$WORK"',
        "# 0. re-verify the adapter against the registry hashes before touching it",
        *[f"( cd {shlex.quote(ad['path'])} && echo '{h}  {n}' | sha256sum -c - )" for n, h in sorted(ad["adapter_sha256"].items())],
        "# 1. merge the LoRA into the base weights (CPU)",
        "cat > \"$WORK/merge_lora.py\" <<'PY'",
        *py,
        "PY",
        f"python \"$WORK/merge_lora.py\" {base_ref} {shlex.quote(ad['path'])} \"$WORK/merged-hf\"",
        "# 2. HF -> GGUF (f16)",
        'python "$LLAMA/convert_hf_to_gguf.py" "$WORK/merged-hf" --outfile "$WORK/merged-f16.gguf" --outtype f16',
        "# 3. quantise (llama-quantize is NOT built in ~/gwaya-lite/llama.cpp/build/bin yet; build it once)",
        'test -x "$LLAMA/build/bin/llama-quantize" || cmake --build "$LLAMA/build" --target llama-quantize -j4',
        f'"$LLAMA/build/bin/llama-quantize" "$WORK/merged-f16.gguf" "$WORK/merged-{quant}.gguf" {quant}',
        f'sha256sum "$WORK/merged-{quant}.gguf" | tee "$WORK/merged-{quant}.gguf.sha256"',
        "# 4. register with the local Ollama (Modelfile lives next to this script; the GGUF is referenced relative to it)",
        f'cp "{out}/Modelfile" "$WORK/Modelfile"',
        f'( cd "$WORK" && ollama create {shlex.quote(tag)} -f Modelfile )',
        "# 5. rollback of this step: ollama rm " + shlex.quote(tag),
        "# Alternative with no merge (smaller, reversible): python \"$LLAMA/convert_lora_to_gguf.py\" --base BASE_HF_DIR " + shlex.quote(ad["path"]) + " --outfile \"$WORK/adapter.gguf\"",
        "#   then in the Modelfile: FROM qwen2.5-coder:7b-instruct  +  ADAPTER ./adapter.gguf",
        "",
    ]
    return "\n".join(body)


def gateway_launch(manifest: Dict[str, Any], out: Path) -> Dict[str, Any]:
    g = manifest["gateway"]
    root = expand(manifest["hivemind_root"])
    argv = ["python3", str(root / "scripts" / "gwaya_lite.py"), "serve", "--host", str(g["host"]), "--port", str(g["port"]), "--ladder", str(g["ladder"]),
            "--ctx", str(g["ctx"]), "--max-rounds", str(g["max_rounds"]), "--max-resident-mib", str(g["max_resident_mib"]), "--ollama-url", str(g["ollama_url"])]
    return {"schema": "agora.gwaya_gateway_launch/1", "argv": argv, "env": {}, "model_id": GATEWAY_MODEL_ID, "base_url": f"http://{g['host']}:{g['port']}/v1",
            "pidfile": str(out / "gateway.pid"), "log": str(out / "gateway.log"), "auth": "none (loopback only; never pass --allow-nonlocal)",
            "notes": ["the gateway serves the fixed Ollama tiers qwen2.5-coder 1.5b/3b/7b-instruct; a packaged adapter model is NOT in its ladder",
                      "requests are serialised; the E15 sandbox must be available or every verdict is UNVERIFIED (run `gwaya_lite.py doctor`)"]}


def start_script(launch: Dict[str, Any]) -> str:
    cmd = " ".join(shlex.quote(a) for a in launch["argv"])
    return ("#!/usr/bin/env bash\n# GENERATED. Starts the loopback GWAYA-Lite gateway in the background.\nset -euo pipefail\n"
            f"PID={shlex.quote(launch['pidfile'])}\nLOG={shlex.quote(launch['log'])}\n"
            'if [ -f "$PID" ] && kill -0 "$(cat "$PID")" 2>/dev/null; then echo "already running (pid $(cat "$PID"))"; exit 0; fi\n'
            f"nohup {cmd} >>\"$LOG\" 2>&1 &\necho $! > \"$PID\"\necho \"started pid $(cat \"$PID\"); log $LOG\"\n")


def stop_script(launch: Dict[str, Any]) -> str:
    return ("#!/usr/bin/env bash\n# GENERATED. Stops ONLY the gateway this pack started (by pidfile); SIGTERM makes it unload its Ollama models.\nset -euo pipefail\n"
            f"PID={shlex.quote(launch['pidfile'])}\n"
            'if [ ! -f "$PID" ]; then echo "no pidfile: nothing to stop"; exit 0; fi\n'
            'P="$(cat "$PID")"\nif kill -0 "$P" 2>/dev/null; then kill -TERM "$P"; echo "sent SIGTERM to $P"; else echo "pid $P not running"; fi\nrm -f "$PID"\n')


# ------------------------------------------------------------------------------------------------ Hermes profile
def hermes_config(manifest: Dict[str, Any]) -> Dict[str, Any]:
    g = manifest["gateway"]
    base_url = f"http://{g['host']}:{g['port']}/v1"
    aux = {t: {"provider": "custom", "base_url": base_url, "model": GATEWAY_MODEL_ID, "api_key": NO_KEY} for t in AUX_TASKS}
    return {
        "model": {"provider": "custom", "default": GATEWAY_MODEL_ID, "base_url": base_url, "api_key": NO_KEY},
        "custom_providers": [{"name": "gwaya-lite-local", "base_url": base_url, "model": GATEWAY_MODEL_ID, "api_key": NO_KEY}],
        "fallback_providers": [],
        "auxiliary": aux,
        "platform_toolsets": {"cli": []},
        "compression": {"enabled": False},
        "memory": {"memory_enabled": False, "user_profile_enabled": False},
        "stt": {"enabled": False},
        "updates": {"check": False},
        "streaming": {"enabled": False},
        "plugins": {"enabled": [], "disabled": []},
        "terminal": {"backend": "local"},
    }


def assert_not_shared_home(home: Path) -> None:
    h = home.expanduser().resolve()
    s = SHARED_HERMES_HOME.resolve()
    if h == s or s in h.parents or h in s.parents:
        raise PackError(f"refusing to write a Hermes profile into / around the shared control-center home {s}")


def _walk(node: Any, path: str = "") -> Iterable[Tuple[str, str, Any]]:
    """(dotted path, key, value) for every node."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield (f"{path}.{k}" if path else str(k), str(k), v)
            yield from _walk(v, f"{path}.{k}" if path else str(k))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield (f"{path}[{i}]", "", v)
            yield from _walk(v, f"{path}[{i}]")


def scan_hermes_config(cfg: Any) -> List[str]:
    """Findings (empty = clean).  Fail closed: a config that is not a mapping is a finding."""
    if not isinstance(cfg, dict) or not cfg:
        return ["config is empty or not a mapping (nothing was scanned)"]
    found: List[str] = []
    nodes = list(_walk(cfg))
    if not nodes:
        return ["nothing scanned"]
    for path, key, val in nodes:
        lk = key.lower()
        if lk in ("fallback_providers", "fallback_model", "fallback", "fallbacks") and val not in ([], None, {}, ""):
            found.append(f"{path}: fallback providers are not allowed")
        if lk == "fallback_model":
            found.append(f"{path}: fallback_model is not allowed")
        if lk == "key_env" or lk.endswith("_env") and isinstance(val, str) and val:
            found.append(f"{path}: environment-variable key reference {val!r}")
        if "api_key" in lk or lk in ("token", "password", "secret", "authorization") or lk.endswith("_token"):
            if val not in ("", None, NO_KEY):
                found.append(f"{path}: key material is not allowed")
        if lk == "provider" and val not in ALLOWED_PROVIDERS:
            found.append(f"{path}: provider {val!r} is not one of {ALLOWED_PROVIDERS}")
        if lk in HOSTLIKE_KEYS and isinstance(val, str) and val:
            if "://" in val and not url_is_loopback(val):
                found.append(f"{path}: non-loopback URL {val!r}")
            elif "://" not in val and not is_loopback_host(val.rsplit(":", 1)[0] if val.count(":") == 1 else val):
                found.append(f"{path}: non-loopback host {val!r}")
        if lk in ("toolsets", "cli", "enabled_toolsets", "platform_toolsets") and isinstance(val, list) and val:
            if path.startswith("platform_toolsets") or lk in ("toolsets", "enabled_toolsets"):
                found.append(f"{path}: tools must be off (found {val})")
        if isinstance(val, str):
            for url in URL_RE.findall(val):
                if not url_is_loopback(url):
                    found.append(f"{path}: non-loopback URL {url!r}")
            low = val.lower()
            for bad in FORBIDDEN_NAMES:
                if bad in low:
                    found.append(f"{path}: forbidden provider/model name {bad!r}")
            for rx in SECRET_PATTERNS:
                if rx.search(val):
                    found.append(f"{path}: secret-looking value")
        # keys themselves can name a provider
        for bad in FORBIDDEN_NAMES:
            if bad in lk:
                found.append(f"{path}: forbidden provider name {bad!r} in key")
    return sorted(set(found))


def scan_hermes_dir(home: Path) -> List[str]:
    """Scan a generated Hermes home: exactly config.yaml + profile.json, no credential files, config clean."""
    found: List[str] = []
    cfg_path = home / "config.yaml"
    if not cfg_path.is_file():
        return [f"{cfg_path} missing (nothing scanned)"]
    extra = sorted(p.name for p in home.iterdir() if p.name not in ("config.yaml", "profile.json"))
    if extra:
        found.append(f"unexpected files in the Hermes home: {extra}")
    if yaml is None:
        return found + ["pyyaml unavailable: cannot scan"]
    try:
        cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        return found + [f"config.yaml unparseable: {type(exc).__name__}"]
    raw = cfg_path.read_text(encoding="utf-8")
    for url in URL_RE.findall(raw):
        if not url_is_loopback(url):
            found.append(f"raw text: non-loopback URL {url!r}")
    return sorted(set(found + scan_hermes_config(cfg)))


# ------------------------------------------------------------------------------------------------ model card
def _fmt(x: Any, nd: int = 3) -> str:
    return "n/a" if x is None else f"{x:.{nd}f}"


def _ci(ci: Sequence[Any]) -> str:
    return f"[{_fmt(ci[0])}, {_fmt(ci[1])}]"


def model_card(manifest: Dict[str, Any], dec: Dict[str, Any], tag: str, e16: Optional[Dict[str, Any]]) -> str:
    L: List[str] = []
    L.append(f"# Model card: {manifest['name']} (open-weight Hermes stack)\n")
    L.append("Status: **research package, not a product.** Everything below is a measured number with its limits, or an explicit non-claim.\n")
    L.append("## What is in this package\n")
    L.append("- **GWAYA-Lite gateway** (`gwaya_lite.py serve`, OpenAI-compatible `/v1/chat/completions`, model id `gwaya-lite`, loopback only, no auth): a small-first "
             "ladder of stock **Qwen2.5-Coder 1.5B / 3B / 7B-Instruct** (Q4_K_M, served by the local Ollama) behind a fail-closed gate. Every reply carries a verdict "
             "(`VERIFIED`, `AUDITED`, `UNVERIFIED`, `FAILED`) in the text footer and in the `gwaya` field.")
    if dec["status"] == "APPROVED":
        L.append(f"- **One registry-approved LoRA adapter** (merged, exported as `{tag}`), see the warning section. It is **not** in the gateway ladder: the gateway always "
                 "serves the stock tiers.")
    else:
        L.append("- **No adapter.** This package serves the base models only. " + " ".join(dec["reasons"]))
    L.append("- **JEPA-X⁴**: no X⁴ weights are packaged. JEPA-X⁴ is specified (`docs/GWAYA2_JEPA_X4_INTERLOCKED_ARCHITECTURE.md` in HiveMind) as a router/critic that never generates; "
             "its Stage-1 convergence is fail-closed pending GPU receipts (E17, E7b, GW-H1/H2). Nothing in this pack applies it.\n")
    L.append("## Verdicts mean what they say, and no more\n")
    L.append("`VERIFIED` = zero-stub audit clean **and the tests you supplied passed in the sandbox**. It is not 'correct'. `AUDITED` = no tests were given (syntax and audit only). "
             "`UNVERIFIED` = the gate could not run, so nothing was checked. `FAILED` = no candidate passed. A frontier model is never consulted.\n")
    L.append("## Measured numbers (stock models behind the gateway)\n")
    if e16:
        L.append(f"Source: HiveMind `{e16['source']}` (receipt `{str(e16.get('receipt_sha256'))[:16]}…`), MBPP, n = {e16['n_problems']}, Tesla T4, ctx 4096. "
                 "pass@1 on the hidden MBPP tests with Wilson 95 % intervals. R = raw greedy reply, L = the gated loop (what `VERIFIED` rests on).\n")
        L.append("| tier | R pass@1 | R 95 % CI | L pass@1 | L 95 % CI |\n|---|---|---|---|---|")
        for t, v in e16["tiers"].items():
            L.append(f"| {t} | {_fmt(v['R']['pass_at_1'])} | {_ci(v['R']['wilson95'])} | {_fmt(v['L']['pass_at_1'])} | {_ci(v['L']['wilson95'])} |")
        lad = e16["ladder"]
        L.append(f"\nLadder (1.5B→3B→7B) pass@1 {_fmt(lad['ladder_pass_at_1'])} versus 7B alone {_fmt(lad['seven_b_only_pass_at_1'])}: paired difference "
                 f"{_fmt(lad['paired_ladder_vs_7b_only']['diff'], 4)} (McNemar p = {_fmt(lad['paired_ladder_vs_7b_only']['mcnemar_p'], 2)}, no detectable difference), "
                 f"model time {_fmt(lad['ladder_over_7b_only_time'], 2)} × the 7B-only time. Descriptive, no status.\n")
    else:
        L.append("The E16 report was not readable when this card was built (`hivemind_root` wrong?). **No number is quoted.**\n")
    L.append("Known failure: in E16 **5-7 % of `VERIFIED` solutions still failed the hidden tests** (precision 92.6-94.8 %). A visible test can be passed by a wrong function. "
             "MBPP is a small function-writing benchmark: nothing here is measured on agentic tool use, long contexts or non-Python code.\n")
    L.append("## Adapter evidence and the replication warning\n")
    L.append("The adapters in the held-out registry are JEPA-X² near-miss **DPO adapters scored by held-out AUROC** (does the adapter's log-likelihood separate valid from invalid items, "
             "paired against the base model with a cluster bootstrap). That metric is **not** generation quality: no measurement shows that an adapter makes the generated code better.\n")
    if dec["status"] == "APPROVED":
        n = dec["adapter"]["numbers"]
        L.append(f"Approved adapter `{dec['adapter']['path']}` (domain `{n['domain']}`, base `{dec['adapter']['base_model']}`):\n")
        L.append(f"- held-out items: {n['n_pos']} valid / {n['n_neg']} invalid in {n['n_clusters']} clusters; AUROC base {_fmt(n['auroc_base'])} → adapter {_fmt(n['auroc_adapter'])}")
        L.append(f"- Δ AUROC vs base {_fmt(n['delta_vs_base'])}, 95 % CI {_ci(n['delta_vs_base_ci95'])} (cluster bootstrap)")
        L.append(f"- Δ AUROC vs a length-only baseline {_fmt(n['delta_vs_length_only'])}, 95 % CI {_ci(n['delta_vs_length_only_ci95'])}")
        L.append(f"- Δ AUROC length-matched subset {_fmt(n['delta_length_matched'])}, 95 % CI {_ci(n['delta_length_matched_ci95'])}")
        L.append(f"- receipt `{dec['adapter']['receipt']}` (sha256 `{dec['adapter']['receipt_file_sha256'][:16]}…`)\n")
    L.append("**WARNING: replication.** Every adapter in the registry was evaluated once on its own held-out set; where the v2 re-training was evaluated again the v1 result "
             "did **not** replicate. Registry state when this card was built:\n")
    ov = dec.get("registry_overview") or []
    if ov:
        L.append("| domain | adapter dir | verdict | Δ AUROC vs base | 95 % CI | 95 % CI vs length-only | clusters |\n|---|---|---|---|---|---|---|")
        for r in ov:
            L.append(f"| {r['domain']} | `...{r['path'][-60:]}` | {r['verdict']} | {_fmt(r['delta_vs_base'])} | {_ci(r['delta_vs_base_ci95'])} | {_ci(r['delta_vs_length_only_ci95'])} | {r['n_clusters']} |")
        L.append("\nReading: in `bio` and `quantum` the v1 adapter is MET and its v2 re-run is NOT_MET (a MET that did not replicate); `rust_verus` has a single evaluation and no replication attempt. "
                 "MET means the pre-set held-out gate passed once, not that the effect is real.")
    else:
        L.append("(the registry was unreadable when this card was built; no adapter table is quoted)")
    L.append("\nConsequences: an adapter is packaged only when the manifest names it **and** sets `acknowledge_unreplicated: true`; it is never merged into the default path; "
             "the default model is the base model.\n")
    L.append("## Decision recorded for this build\n")
    L.append(f"- status: **{dec['status']}** (requested: `{dec['requested']}`)")
    for r in dec["reasons"]:
        L.append(f"- reason: {r}")
    for w in dec["warnings"]:
        L.append(f"- warning: {w}")
    L.append("\n## Not claimed\n")
    L.append("- no claim that JEPA-X⁴ or any adapter improves the generated code; no claim of correctness for any `VERIFIED` answer; no claim about tool use through Hermes;\n"
             "- no claim of safety against a hostile local user (loopback, no auth; the E15 sandbox has no seccomp filter);\n"
             "- licences: Qwen2.5-Coder 1.5B and 7B are Apache-2.0; **the 3B model is published under a different (Qwen Research) licence; check upstream before redistributing it**.\n")
    L.append("## Ollama parameters used by this card's Modelfile\n")
    L.append("`" + "`, `".join(f"{k}={v}" for k, v in manifest["ollama_parameters"].items()) + "` (the gateway sends its own sampling options per request; these apply to direct `ollama run`).\n")
    return "\n".join(L)


# ------------------------------------------------------------------------------------------------ build / verify
def build_pack(manifest: Dict[str, Any], out: Path) -> Dict[str, Any]:
    home = expand(manifest["hermes"]["home"])
    assert_not_shared_home(home)
    assert_not_shared_home(out)
    out.mkdir(parents=True, exist_ok=True)
    name = manifest["name"]
    dec = decide_adapter(manifest)
    dec["registry_overview"] = registry_overview(manifest)
    e16 = e16_numbers(expand(manifest["hivemind_root"]))
    tag, modelfile = ollama_modelfile(manifest, dec, name)
    launch = gateway_launch(manifest, out)
    files: Dict[str, str] = {}

    def emit(rel: str, text: str, mode: Optional[int] = None) -> None:
        write_text(out / rel, text, mode)
        files[rel] = sha256_text(text)

    emit("adapter_decision.json", json.dumps(dec, indent=2, sort_keys=True) + "\n")
    emit("Modelfile", modelfile)
    emit("export_gguf.sh", export_script(manifest, dec, tag, out), 0o755)
    emit("MODEL_CARD.md", model_card(manifest, dec, tag, e16))
    emit("gateway_launch.json", json.dumps(launch, indent=2, sort_keys=True) + "\n")
    emit("start_gateway.sh", start_script(launch), 0o755)
    emit("stop_gateway.sh", stop_script(launch), 0o755)
    cfg_text = ("# GENERATED by scripts/pack_openweight_stack.py: an isolated Hermes profile for the loopback GWAYA-Lite gateway.\n"
                "# No frontier provider, no fallback, no keys, no tools.  Use with HERMES_HOME pointing at this directory only.\n"
                + yaml.safe_dump(hermes_config(manifest), sort_keys=True, default_flow_style=False))
    write_text(home / "config.yaml", cfg_text)
    prof = {"schema": "agora.hermes_openweight_profile/1", "gateway_base_url": launch["base_url"], "model": GATEWAY_MODEL_ID, "tools": "off",
            "config_sha256": sha256_text(cfg_text), "note": "the shared control-center HERMES_HOME is untouched; switch by exporting HERMES_HOME for one command at a time"}
    write_text(home / "profile.json", json.dumps(prof, indent=2, sort_keys=True) + "\n")
    findings = scan_hermes_dir(home)
    pack = {"schema": PACK_SCHEMA, "name": name, "adapter_status": dec["status"], "ollama_tag": tag, "hermes_home": str(home), "files": files,
            "hermes_config_sha256": prof["config_sha256"], "hermes_scan_findings": findings,
            "needs_gpu_later": ["ollama pull qwen2.5-coder:{1.5b,3b,7b-instruct} (if absent)", "gwaya_lite.py doctor + a real request through the gateway",
                                "export_gguf.sh (only if an adapter was APPROVED): merge, convert, quantise, ollama create"]}
    write_text(out / "pack_manifest.json", json.dumps(pack, indent=2, sort_keys=True) + "\n")
    return pack


def verify_pack(out: Path) -> List[str]:
    """Problems with a built pack ([] = clean).  Nothing built or nothing scanned is a problem (E5)."""
    pm_path = out / "pack_manifest.json"
    if not pm_path.is_file():
        return [f"{pm_path} missing: nothing to verify"]
    pm = load_json(pm_path)
    probs: List[str] = []
    if not pm.get("files"):
        probs.append("pack lists no files")
    for rel, digest in pm.get("files", {}).items():
        p = out / rel
        if not p.is_file():
            probs.append(f"{rel} missing")
        elif sha256_file(p) != digest:
            probs.append(f"{rel} changed since it was built")
    home = Path(pm.get("hermes_home", ""))
    probs += [f"hermes: {f}" for f in scan_hermes_dir(home)]
    try:
        assert_not_shared_home(home)
    except PackError as exc:
        probs.append(str(exc))
    if pm.get("adapter_status") == "APPROVED":
        dec = load_json(out / "adapter_decision.json")
        probs += [f"adapter: {p}" for p in check_entry(dec["adapter"]["path"], {"verdict": "MET", "promotable": True, "path": dec["adapter"]["path"],
                                                                              "adapter_sha256": dec["adapter"]["adapter_sha256"], "receipt": dec["adapter"]["receipt"],
                                                                              "receipt_file_sha256": dec["adapter"]["receipt_file_sha256"]})]
    card = (out / "MODEL_CARD.md").read_text(encoding="utf-8") if (out / "MODEL_CARD.md").is_file() else ""
    if "replication" not in card.lower() or "Not claimed" not in card:
        probs.append("model card lacks the replication warning or the non-claims section")
    return probs


# ------------------------------------------------------------------------------------------------ CLI
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="pack_openweight_stack.py", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan", help="build the pack files (no execution of any export step)")
    p.add_argument("--manifest", help="manifest JSON (default: built-in defaults = base models only)")
    p.add_argument("--out", help="output dir (default: <agora_control>/packs/<name>)")
    p.add_argument("--strict", action="store_true", help="exit 2 when an adapter was requested but refused")
    v = sub.add_parser("verify", help="re-check a built pack")
    v.add_argument("--out", required=True)
    s = sub.add_parser("scan-hermes", help="scan one Hermes config.yaml")
    s.add_argument("config")
    return ap


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.cmd == "plan":
            m = load_manifest(Path(args.manifest) if args.manifest else None)
            out = Path(args.out) if args.out else AGORA_ROOT / "packs" / m["name"]
            pack = build_pack(m, out)
            dec = load_json(out / "adapter_decision.json")
            print(f"pack built in {out}: adapter {dec['status']}; model {pack['ollama_tag']}; hermes home {pack['hermes_home']}")
            for r in dec["reasons"] + dec["warnings"]:
                print(f"  - {r}")
            if pack["hermes_scan_findings"]:
                print("HERMES PROFILE SCAN FAILED:\n  " + "\n  ".join(pack["hermes_scan_findings"]), file=sys.stderr)
                return 1
            if args.strict and dec["status"] == "REJECTED":
                return 2
            return 0
        if args.cmd == "verify":
            probs = verify_pack(Path(args.out))
            for p in probs:
                print("FAIL:", p, file=sys.stderr)
            if probs:
                return 2 if any("nothing" in p for p in probs) and len(probs) == 1 else 1
            print("pack verified: hashes match, Hermes profile is loopback-only, adapter decision holds")
            return 0
        if args.cmd == "scan-hermes":
            cfg_path = Path(args.config)
            if yaml is None or not cfg_path.is_file():
                print("not run: no config or no pyyaml", file=sys.stderr)
                return 2
            findings = scan_hermes_config(yaml.safe_load(cfg_path.read_text(encoding="utf-8")))
            for f in findings:
                print("FAIL:", f, file=sys.stderr)
            return 1 if findings else 0
    except PackError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    return 3


if __name__ == "__main__":
    sys.exit(main())
