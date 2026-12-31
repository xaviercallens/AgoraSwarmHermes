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
    # KEPA PR 37 and 38: pilot of amendment 2 to H5 (duality gap and real outcome), then E8/Leech second moment.
    # Runs its own pinned script (``jobs`` entry of the pin file) and reports named steps, not epochs.
    "kepa_energie": {"SEEDS": "1 2 3", "N_PROBLEMES": "1000", "N_E8": "1e10", "N_LEECH": "1e8", "TAG": "t4-energie"},
}
# Jobs whose script writes one ``{"etape", "exit", "secondes"}`` row per step: the steps that must all exit 0 for a pass
KEPA_STEP_JOBS: dict[str, tuple[str, ...]] = {
    "kepa_energie": ("tests", "dump_g1", "dump_g2", "dump_g3", "analyse", "second_moment"),
}
# Later last start for jobs that take longer than one epoch (training, then CPU analysis)
KEPA_LAST_START_BY_JOB: dict[str, tuple[int, int]] = {"kepa_energie": (12, 0)}
KEPA_REQUIRED_FREE_MIB = 4300
KEPA_LAST_START_UTC = (15, 10)  # an epoch takes about 8 min; nothing starts after 15:10
KEPA_TIMEOUT_S = 4 * 3600
PIN_FILE = Path(__file__).resolve().parents[2] / "config" / "kepa_t4_pin.json"
_SHA = re.compile(r"^[0-9a-f]{40}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class KepaPinError(ValueError):
    """The pin file is missing or malformed, or the clone does not match it."""


def load_pin(path: Path = PIN_FILE, job: str | None = None) -> dict[str, str]:
    """The pin for ``job``: the top-level entry, or the job's own entry under ``jobs`` when the file has one."""
    try:
        pin = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise KepaPinError(f"KEPA pin unreadable: {type(exc).__name__}") from None
    if isinstance(pin, dict) and job is not None and isinstance(pin.get("jobs"), dict) and job in pin["jobs"]:
        own = pin["jobs"][job]
        if not isinstance(own, dict):
            raise KepaPinError(f"KEPA pin entry for {job} is not an object")
        pin = {"repo": pin.get("repo", ""), **own}
    if not (isinstance(pin, dict) and _SHA.match(str(pin.get("commit", ""))) and _SHA256.match(str(pin.get("script_sha256", "")))
            and str(pin.get("script", "")).startswith("scripts/") and ".." not in str(pin.get("script", ""))):
        raise KepaPinError("KEPA pin must give a 40-hex commit, a 64-hex script_sha256 and a scripts/ path")
    out = {k: str(pin[k]) for k in ("repo", "commit", "script", "script_sha256") if k in pin}
    if pin.get("auto_checkout") is True:
        out["auto_checkout"] = "true"
    return out


def prepare_clone(clone: Path, pin: dict[str, str], runner: Callable) -> tuple[bool, str]:
    """When the pin asks for it, fetch (with tags) and check out the pinned commit, detached. Nothing else is changed."""
    if pin.get("auto_checkout") != "true":
        return True, "owner-managed clone"
    for cmd in (["git", "-C", str(clone), "fetch", "--tags", "origin", pin["commit"]],
                ["git", "-C", str(clone), "checkout", "--detach", pin["commit"]]):
        try:
            res = runner(cmd, timeout=600)
        except (subprocess.TimeoutExpired, OSError) as exc:
            return False, f"KEPA clone not prepared ({type(exc).__name__})"
        if res.returncode != 0:
            return False, f"KEPA clone not prepared: `git {cmd[3]}` failed"
    return True, "checked out"


def expected_epochs(job: str) -> int:
    p = KEPA_JOBS[job]
    return len(p["ALPHAS"].split()) * len(p["SEEDS"].split()) * len(p["KINDS"].split())


def last_start(job: str | None = None) -> tuple[int, int]:
    return KEPA_LAST_START_BY_JOB.get(job or "", KEPA_LAST_START_UTC)


def too_late(now: dt.datetime, job: str | None = None) -> bool:
    return (now.hour, now.minute) > last_start(job)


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


def _read_outputs(outdir: Path) -> tuple[dict, list[str], bool, list[dict]]:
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
    return env, gpus, on_t4, [r for r in rows if isinstance(r, dict)]


def _json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _num(x: object) -> str:
    return f"{x:.4f}" if isinstance(x, (int, float)) and not isinstance(x, bool) else "n/a"


def step_verdict(job: str, returncode: int, clone: Path) -> tuple[str, list[str]]:
    """Verdict of a step job: pass only on a Tesla T4 with CUDA, every required step written once with exit 0."""
    outdir = clone / "pilot" / KEPA_JOBS[job]["TAG"]
    env, gpus, on_t4, rows = _read_outputs(outdir)
    exits: dict[str, int] = {}
    for r in rows:
        name, code = str(r.get("etape", "")), r.get("exit")
        exits[name] = code if isinstance(code, int) and not isinstance(code, bool) else -1
    need = KEPA_STEP_JOBS[job]
    missing = [s for s in need if s not in exits]
    failed = sorted(s for s, c in exits.items() if c != 0)
    if not on_t4:
        status = "not_run"
    elif returncode == 0 and not missing and not failed:
        status = "pass"
    else:
        status = "fail"
    lines = [
        f"- job `{job}`: {', '.join(f'{k}={v}' for k, v in KEPA_JOBS[job].items())}",
        f"- device: CUDA {env.get('cuda_available')}, GPU {', '.join(gpus) or 'none reported'}",
        (
            f"- steps: {len([s for s in need if exits.get(s) == 0])} of {len(need)} required steps passed "
            f"(script exit {returncode}); missing {', '.join(missing) or 'none'}; failed {', '.join(failed) or 'none'}"
        ),
    ]
    h5 = _json(outdir / "h5_ecart_issue_pilote.json")
    if h5:
        lines.append(f"- amendment 2 pilot (tier X): n {h5.get('n')}, certified {h5.get('certifies')}, reachable {h5.get('atteignables')}")
        for h, key in (("H5b", "rho_g_r"), ("H5c", "rho_partiel_g_r_sachant_tau"), ("H5d", "diff_abs_rho"), ("H5e", "rho_g_echec_atteignables")):
            d = h5.get(h) if isinstance(h5.get(h), dict) else {}
            ic = d.get("ic95") if isinstance(d.get("ic95"), list) and len(d.get("ic95")) == 2 else [None, None]
            lines.append(f"- {h}: {_num(d.get(key))} [{_num(ic[0])}, {_num(ic[1])}], {str(d.get('verdict', 'n/a'))[:40]}")
    g = _json(outdir / "gpu_G.json")
    for lattice in ("E8", "Leech"):
        d = g.get(lattice) if isinstance(g.get(lattice), dict) else {}
        if d:
            lines.append(f"- second moment {lattice}: G {_num(d.get('G'))} (reference {_num(d.get('ref'))}, z {_num(d.get('z'))})")
    if status != "pass":
        lines.append("- no pass: " + ("CUDA on a Tesla T4 not shown in env.json" if not on_t4 else "a required step is missing or failed"))
    return status, lines


def verdict(job: str, returncode: int, clone: Path) -> tuple[str, list[str]]:
    """The watcher's verdict and whitelisted summary lines, from the script's own outputs."""
    if job in KEPA_STEP_JOBS:
        return step_verdict(job, returncode, clone)
    tag = KEPA_JOBS[job]["TAG"]
    outdir = clone / "pilot" / tag
    env, gpus, on_t4, rows = _read_outputs(outdir)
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
