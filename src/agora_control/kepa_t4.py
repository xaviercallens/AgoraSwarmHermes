"""KEPA jobs for the T4 PR watcher (design: ``docs/kepa/DESIGN-T4-JOB-KEPA.md``, PR 86).

Each job is one fixed parameter set of KEPA's ``scripts/run_k2_t4.sh``. Nothing comes from the PR: the parameters live in
``KEPA_JOBS`` and the script runs from a KEPA clone on the node, pinned on the commit and script hash written in
``config/kepa_t4_pin.json`` (changed only by an owner PR). The verdict is the watcher's own, read from the script's
``pilot/<TAG>/results.jsonl`` and ``env.json``: never ``pass`` without CUDA on a Tesla T4 and every epoch completed.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import Callable

KEPA_JOBS: dict[str, dict[str, str]] = {
    "kepa_k2_seeds": {"ALPHAS": "0.25 0.125", "SEEDS": "4 5", "KINDS": "none z e8 leech", "TAG": "t4-k2b"},
    "kepa_k2_knee": {"ALPHAS": "0.35 0.18", "SEEDS": "1 2 3", "KINDS": "z e8 leech", "TAG": "t4-k2c"},
}
KEPA_REQUIRED_FREE_MIB = 4300
KEPA_LAST_START_UTC = (15, 10)  # an epoch takes about 8 min; nothing starts after 15:10
KEPA_TIMEOUT_S = 4 * 3600
PIN_FILE = Path(__file__).resolve().parents[2] / "config" / "kepa_t4_pin.json"
_SHA = re.compile(r"^[0-9a-f]{40}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class KepaPinError(ValueError):
    """The pin file is missing or malformed, or the clone does not match it."""


def load_pin(path: Path = PIN_FILE) -> dict[str, str]:
    try:
        pin = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise KepaPinError(f"KEPA pin unreadable: {type(exc).__name__}") from None
    if not (isinstance(pin, dict) and _SHA.match(str(pin.get("commit", ""))) and _SHA256.match(str(pin.get("script_sha256", "")))
            and str(pin.get("script", "")).startswith("scripts/") and ".." not in str(pin.get("script", ""))):
        raise KepaPinError("KEPA pin must give a 40-hex commit, a 64-hex script_sha256 and a scripts/ path")
    return {k: str(pin[k]) for k in ("repo", "commit", "script", "script_sha256") if k in pin}


def expected_epochs(job: str) -> int:
    p = KEPA_JOBS[job]
    return len(p["ALPHAS"].split()) * len(p["SEEDS"].split()) * len(p["KINDS"].split())


def too_late(now: dt.datetime) -> bool:
    return (now.hour, now.minute) > KEPA_LAST_START_UTC


def check_clone(clone: Path, pin: dict[str, str], runner: Callable) -> tuple[bool, str]:
    """True when the clone's HEAD is the pinned commit and the script has the pinned hash."""
    try:
        head = runner(["git", "-C", str(clone), "rev-parse", "HEAD"])
    except (subprocess.TimeoutExpired, OSError) as exc:
        return False, f"KEPA clone unreadable ({type(exc).__name__})"
    if head.returncode != 0 or head.stdout.strip() != pin["commit"]:
        return False, f"KEPA clone HEAD is not the pinned commit {pin['commit'][:12]}"
    script = clone / pin["script"]
    if not script.is_file():
        return False, f"KEPA script {pin['script']} absent from the clone"
    if hashlib.sha256(script.read_bytes()).hexdigest() != pin["script_sha256"]:
        return False, "KEPA script hash differs from the pin"
    return True, "pinned"


def command(job: str, pin: dict[str, str], clone: Path) -> list[str]:
    """The fixed command: ``env -C <clone> KEY=value ... bash <script>``; values come from ``KEPA_JOBS`` only."""
    return ["env", "-C", str(clone), *[f"{k}={v}" for k, v in KEPA_JOBS[job].items()], "bash", pin["script"]]


def verdict(job: str, returncode: int, clone: Path) -> tuple[str, list[str]]:
    """The watcher's verdict and whitelisted summary lines, from the script's own outputs."""
    tag = KEPA_JOBS[job]["TAG"]
    outdir = clone / "pilot" / tag
    try:
        env = json.loads((outdir / "env.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        env = {}
    gpus = [str(g.get("name", "")) for g in env.get("gpus") or [] if isinstance(g, dict)]
    on_t4 = bool(env.get("cuda_available")) and any("Tesla T4" in g for g in gpus)
    rows = []
    try:
        for line in (outdir / "results.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    except OSError:
        pass
    want = expected_epochs(job)
    ok_rows = [r for r in rows if r.get("exit") == 0 and r.get("pred") is not None]
    if not on_t4:
        status = "not_run"
    elif returncode == 0 and len(ok_rows) == want == len(rows):
        status = "pass"
    else:
        status = "fail"
    lines = [
        f"- job `{job}`: {', '.join(f'{k}={v}' for k, v in KEPA_JOBS[job].items())}",
        f"- device: CUDA {env.get('cuda_available')}, GPU {', '.join(gpus) or 'none reported'}",
        f"- epochs completed: {len(ok_rows)} of {want} (rows written {len(rows)}, script exit {returncode})",
    ]
    groups: dict[tuple[str, float], list[dict]] = {}
    for r in ok_rows:
        groups.setdefault((str(r.get("kind")), float(r.get("alpha", 0.0))), []).append(r)
    for (kind, alpha), rs in sorted(groups.items(), key=lambda x: (x[0][1], x[0][0])):
        preds = [float(r["pred"]) for r in rs]
        mean = sum(preds) / len(preds)
        lines.append(
            f"- `{kind}` step {alpha}: pred {mean:.4f} over {len(preds)} seed(s), "
            f"{max(int(r.get('secondes') or 0) for r in rs)} s max, VRAM max {max(float(r.get('vram_max_mio') or 0) for r in rs):.0f} MiB"
        )
    if status != "pass":
        lines.append("- no pass: " + ("CUDA on a Tesla T4 not shown in env.json" if not on_t4 else "an epoch is missing or failed"))
    return status, lines
