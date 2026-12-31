#!/usr/bin/env python3
"""One pass of the T4 PR watcher (run from cron): execute the allow-listed T4 job of labelled owner PRs.

A PR is picked up when it is open, authored by ``--author``, carries the label ``agora:t4`` and its body holds an accepted
``agora_task`` contract with ``t4_job: <jepa_x|gwaya|gwen|quantumlm|biolm|seclm|egm_quantum_w25|kepa_k2_seeds|kepa_k2_knee|kepa_energie>``.
KEPA jobs run KEPA's pinned script (``scripts/run_k2_t4.sh``, or the job's own entry in the pin file) with the fixed\nparameters of ``agora_control.kepa_t4.KEPA_JOBS``.

Safety: nothing from the PR is executed. The job runs this checkout's ``agora-ctl t4-exec`` (not the PR head's code) with the
enum value only. The watcher never merges or pushes. ``~/ops/PAUSE`` stops it.

Honesty (audit of 26 Dec 2026):
- CUDA preflight: before any GPU job, ``import torch; torch.cuda.is_available()`` must succeed in the interpreter that runs
  ``agora-ctl``. Otherwise the job is ``not_run`` with the reason, the PR keeps its one attempt per head commit, and the PR
  gets one comment per head saying so.
- The watcher reads the job's JSON report and posts its own verdict with a short whitelisted summary, never the raw receipt.
  It never posts ``pass`` when a job used a fallback, showed no CUDA peak, ran off a Tesla T4, or printed output it cannot
  parse.
- Robustness: each job is admitted with its own VRAM need (7,800 MiB for gwen, quantumlm, biolm and EGM). Without enough
  VRAM, or when the job itself refuses admission or the lease, the PR waits and keeps its attempt. A preflight or job that
  times out or cannot start marks that PR (``not_run`` / ``error``) and the pass goes on with the other PRs.
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Callable, get_args

import yaml

from agora_control.config import AgoraPaths
from agora_control.goals import load_goal_register
from agora_control.loops.pr_swarm_loop import parse_pr_task_contract, plan_pr_dispatch
from agora_control import kepa_t4
from agora_control.loops.egm_goldfish_verifier import EGM_T4_REQUIRED_FREE_MIB
from agora_control.loops.t4_gpu_execution import (
    T4_DEFAULT_REQUIRED_FREE_MIB,
    T4_JOB_REQUIRED_FREE_MIB,
    GpuJobTarget,
    job_device_label,
    job_used_cuda,
    probe_t4_device,
)

LABEL = "agora:t4"
EGM_JOBS: dict[str, tuple[str, ...]] = {
    "egm_quantum_w25": (
        "egm-verify",
        "--target-repo",
        "/mnt/disks/disk-socrateai-local-1/SocrateAI-Scientific-QuantumComputing",
        "--producer-model",
        "gemini-2.5-pro",
        "--verifier-model",
        "qwen2.5-coder:7b",
        "--prereg",
        "prereg/QC-W25-CODE-AUDIT-COVERAGE95.json",
    ),
}
JOBS = tuple(j for j in get_args(GpuJobTarget) if j != "all") + tuple(EGM_JOBS) + tuple(kepa_t4.KEPA_JOBS)
# Free VRAM each job needs before it starts (the same thresholds the jobs themselves admit with)
JOB_REQUIRED_FREE_MIB: dict[str, int] = {**T4_JOB_REQUIRED_FREE_MIB, **{j: EGM_T4_REQUIRED_FREE_MIB for j in EGM_JOBS},
                                         **{j: kepa_t4.KEPA_REQUIRED_FREE_MIB for j in kepa_t4.KEPA_JOBS}}
# A t4-exec report that says nothing ran because the GPU was busy: wait, keep the attempt
BUSY_REASON_PREFIXES = ("Fail-closed GPU admission refusal", "GPU lease not acquired")
REPOS = (
    "xaviercallens/AgoraSwarmHermes",
    "xaviercallens/HiveMind",
    "xaviercallens/SocrateAI-Scientific-QuantumComputing",
    "xaviercallens/SocrateAI-Scientific-CryptoShield",
)
# UTC hours left free by the night queue (17:00-04:30) and the dream post-training crons (04:45-07:00)
WINDOW_UTC = (7, 16)
LEASE_SCRIPT = Path("/mnt/disks/disk-socrateai-local-1/gpu_lease/gpu_lease.py")
# Runs in the interpreter that runs agora-ctl; is_available() does not allocate VRAM
CUDA_PREFLIGHT_CODE = (
    "import sys, torch; ok = torch.cuda.is_available(); "
    "print(f'torch {torch.__version__} cuda {torch.version.cuda} available {ok}'); sys.exit(0 if ok else 3)"
)


def t4_job_of(body: str) -> str:
    """Return the allow-listed ``t4_job`` of the contract, else raise ValueError."""
    import re  # noqa: PLC0415

    m = re.search(r"```yaml\s*\n(.*?)\n```", body.replace("\r\n", "\n"), flags=re.DOTALL)
    parsed = yaml.safe_load(m.group(1) if m else body)
    job = str(((parsed or {}).get("agora_task") or {}).get("t4_job", "")) if isinstance(parsed, dict) else ""
    if job not in JOBS:
        raise ValueError(f"t4_job must be one of {', '.join(JOBS)}")
    return job


def run(cmd: list[str], timeout: int = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)


def gpu_is_free(required_mib: int = T4_DEFAULT_REQUIRED_FREE_MIB, runner: Callable = run) -> tuple[bool, str]:
    """True when the shared lease is free and nvidia-smi shows at least ``required_mib`` free (the job's own need)."""
    if LEASE_SCRIPT.is_file():
        try:
            st = runner(["python3", str(LEASE_SCRIPT), "status"])
        except (subprocess.TimeoutExpired, OSError) as exc:
            return False, f"gpu lease status failed ({type(exc).__name__})"
        try:
            if st.returncode != 0 or not json.loads(st.stdout)["free"]:
                return False, "gpu lease held"
        except (ValueError, KeyError):
            return False, "gpu lease status unreadable"
    snap = probe_t4_device(required_free_mib=required_mib)
    return (True, "free") if snap.admission_ok else (False, snap.note)


def cuda_preflight(runner: Callable = run) -> tuple[bool, str]:
    """True when torch with CUDA is usable in this interpreter (the one that runs ``agora-ctl``)."""
    try:
        res = runner([sys.executable, "-c", CUDA_PREFLIGHT_CODE], timeout=120)
    except (subprocess.TimeoutExpired, OSError) as exc:
        return False, f"CUDA preflight did not finish ({type(exc).__name__})"
    out = (res.stdout or "").strip()
    if res.returncode == 0:
        return True, out[:120] or "torch CUDA available"
    last = ((res.stderr or "").strip().splitlines() or [out or "no output"])[-1].replace(str(Path.home()), "~")
    return False, f"no CUDA torch in the watcher's interpreter (preflight exit {res.returncode}: {last[:160]})"


def _parse_report(stdout: str) -> dict | None:
    try:
        rep = json.loads(stdout)
    except (TypeError, ValueError):
        return None
    return rep if isinstance(rep, dict) and rep.get("status") in ("pass", "fail", "not_run", "error") else None


def verdict_of(job: str, returncode: int, stdout: str) -> tuple[str, list[str]]:
    """The watcher's own verdict (pass, fail, not_run, error or unverified) and the summary lines it may post."""
    rep = _parse_report(stdout)
    if rep is None:
        return "unverified", [f"- the job printed no readable JSON report (exit {returncode}); no result is claimed"]
    status = str(rep["status"])
    backend = str(rep.get("execution_backend", "none"))
    lines: list[str] = []
    if job in EGM_JOBS:
        stages = rep.get("goldfish_stages") or []
        ollama_answered = bool(stages) and all(st.get("llm_model_used") for st in stages)
        if status == "pass" and (returncode != 0 or backend not in ("ollama_device_unverified", "cuda_t4") or not ollama_answered):
            status = "not_run"
            lines.append(
                f"- not a T4 verifier result: backend `{backend}`, exit {returncode}, "
                f"Ollama answered every stage: {ollama_answered} (only the deterministic oracles count otherwise)"
            )
        lines += [
            f"- device label: `{backend}` (nvidia-smi admission only; the verifier's GPU use through Ollama is not measured)",
            f"- subjects scanned: {rep.get('subjects_scanned')}",
            f"- verdict line: {str(rep.get('verdict', ''))[:200]}",
        ]
        return status, lines
    jobs = rep.get("jobs_executed") or []
    real_cuda = bool(jobs) and backend == "cuda_t4" and all(job_used_cuda(j) and job_device_label(j) == "cuda_t4" for j in jobs)
    if status == "pass" and (returncode != 0 or not real_cuda):
        status = "not_run"
        lines.append(
            "- not a T4 result: a job used a fallback, showed no CUDA peak or ran off a Tesla T4, so the watcher does not post pass"
        )
    lines.append(f"- job: {str(rep.get('job_description') or 'the report does not describe the job')[:300]}")
    lines.append(f"- execution backend: `{backend}`; ratchet: `{rep.get('ratchet_status', 'not reported')}`")
    for j in jobs[:6]:
        m = j.get("metrics") or {}
        lines.append(
            f"- `{j.get('job_id')}`: backend `{m.get('backend')}`, peak CUDA {m.get('peak_cuda_allocated_mib')} MiB, "
            f"trained params {j.get('trained_params')}, model loaded {j.get('model_loaded') or 'none'} "
            f"(declared {j.get('model_declared')}), loss {m.get('initial_loss')} -> {m.get('final_loss')}, "
            f"{j.get('wall_seconds')} s, min free VRAM {j.get('min_free_vram_mib_observed')} MiB"
        )
    for sk in (rep.get("jobs_skipped") or [])[:6]:
        lines.append(f"- skipped `{sk.get('job_id')}`: {sk.get('reason')}")
    if rep.get("receipt_path"):
        lines.append(f"- receipt: `{Path(str(rep['receipt_path'])).name}` sha256 `{rep.get('receipt_sha256')}`")
    lines.append(f"- reason: {str(rep.get('reason', ''))[:400]}")
    return status, lines


def post_comment(runner: Callable, number: int, repo: str, body: str) -> bool:
    """Post a PR comment, retrying once; True when it was posted."""
    for _ in range(2):
        try:
            if runner(["gh", "pr", "comment", str(number), "-R", repo, "--body", body]).returncode == 0:
                return True
        except (subprocess.TimeoutExpired, OSError):
            pass
    return False


def one_pass(
    args: argparse.Namespace,
    *,
    runner: Callable = run,
    gpu: Callable = gpu_is_free,
    now: dt.datetime | None = None,
    preflight: Callable[[], tuple[bool, str]] | None = None,
) -> list[dict]:
    paths = AgoraPaths.resolve()
    preflight_result: list[tuple[bool, str]] = []  # one preflight per pass, run only when a job is about to start
    reg, errs = load_goal_register(Path(__file__).resolve().parents[1] / "goals" / "goals.yaml")
    if errs:
        return [{"status": "error", "reason": f"goal register: {errs}"}]
    state_file = args.state_dir / "state.json"
    state: dict = json.loads(state_file.read_text()) if state_file.is_file() else {}
    now = now or dt.datetime.now(dt.timezone.utc)
    events: list[dict] = []
    for repo in args.repo:
        try:
            ls = runner(["gh", "pr", "list", "-R", repo, "--state", "open", "--label", LABEL, "--author", args.author,
                         "--json", "number,headRefOid,body"])
        except (subprocess.TimeoutExpired, OSError) as exc:
            events.append({"repo": repo, "status": "error", "reason": f"gh pr list failed ({type(exc).__name__})"})
            continue
        if ls.returncode != 0:
            events.append({"repo": repo, "status": "error", "reason": ls.stderr.strip()[:300]})
            continue
        for pr in json.loads(ls.stdout or "[]"):
            key = f"{repo}#{pr['number']}@{pr['headRefOid']}"
            ev = {"pr": key}
            if key in state:
                continue
            try:
                contract = parse_pr_task_contract(pr["body"].replace("\r\n", "\n"))
                job = t4_job_of(pr["body"])
            except (ValueError, KeyError, yaml.YAMLError) as exc:
                events.append(ev | {"status": "rejected", "reason": str(exc)[:300]})
                continue
            plan = plan_pr_dispatch(contract, goal_register=reg, worktrees_root=paths.worktrees_root)
            if not plan.accepted:
                events.append(ev | {"status": "rejected", "reason": plan.reason})
                continue
            if not WINDOW_UTC[0] <= now.hour < WINDOW_UTC[1]:
                events.append(ev | {"status": "waiting", "reason": f"outside UTC window {WINDOW_UTC}"})
                continue
            kepa = job in kepa_t4.KEPA_JOBS
            if kepa and kepa_t4.too_late(now, job):
                events.append(ev | {"status": "waiting", "reason": f"no KEPA start after {kepa_t4.last_start(job)} UTC"})
                continue
            if kepa:
                try:
                    pin = kepa_t4.load_pin(args.kepa_pin, job)
                    pinned, pin_why = kepa_t4.prepare_clone(args.kepa_clone, pin, runner)
                    if pinned:
                        pinned, pin_why = kepa_t4.check_clone(args.kepa_clone, pin, runner)
                except kepa_t4.KepaPinError as exc:
                    pinned, pin_why = False, str(exc)
                if not pinned:  # the PR keeps its attempt; the clone or the pin must be fixed by the owner
                    events.append(ev | {"status": "not_run", "job": job, "reason": pin_why})
                    continue
            need_mib = JOB_REQUIRED_FREE_MIB.get(job, T4_DEFAULT_REQUIRED_FREE_MIB)
            free, why = gpu(need_mib)
            if not free:
                events.append(ev | {"status": "waiting", "reason": why})
                continue
            if not preflight_result and not kepa:  # a KEPA job runs in its own uv environment; its env.json proves CUDA
                try:
                    preflight_result.append((preflight or (lambda: cuda_preflight(runner)))())
                except (subprocess.TimeoutExpired, OSError) as exc:
                    preflight_result.append((False, f"CUDA preflight did not finish ({type(exc).__name__})"))
            cuda_ok, cuda_why = (True, "") if kepa else preflight_result[0]
            if not cuda_ok:
                # the PR keeps its attempt: `key` is not recorded; the notice is posted once per head commit
                notice_key = f"preflight:{key}"
                commented = False
                if not args.dry_run and notice_key not in state:
                    note = (f"T4 watcher: `t4_job: {job}` **not run**: {cuda_why}. This head commit keeps its attempt; "
                            "the job runs once the watcher's interpreter has CUDA torch.")
                    commented = post_comment(runner, pr["number"], repo, note)
                    if commented:  # a failed post is retried on the next pass
                        state[notice_key] = {"job": job, "utc": now.isoformat(timespec="seconds"), "reason": cuda_why}
                        state_file.write_text(json.dumps(state, indent=1))
                events.append(ev | {"status": "not_run", "job": job, "reason": cuda_why, "commented": commented})
                continue
            if args.dry_run:
                events.append(ev | {"status": "would-run", "job": job})
                continue
            # recorded before the run: a crashing job is not retried until the PR gets a new commit
            state[key] = {"job": job, "started_utc": now.isoformat(timespec="seconds"), "status": "running"}
            state_file.write_text(json.dumps(state, indent=1))
            agora_ctl = str(Path(sys.executable).parent / "agora-ctl")
            timeout = args.timeout
            if kepa:
                cmd = kepa_t4.command(job, pin, args.kepa_clone)
                label_cmd = f"KEPA {pin['script']} ({job}, pinned {pin['commit'][:12]})"
                timeout = max(args.timeout, kepa_t4.KEPA_TIMEOUT_S)
            elif job in EGM_JOBS:
                cmd = [agora_ctl, *EGM_JOBS[job]]
                label_cmd = f"egm-verify ({job})"
            else:
                cmd = [agora_ctl, "t4-exec", "--mode", "execute", "--job", job]
                label_cmd = f"t4-exec --job {job}"
            try:
                res = runner(cmd, timeout=timeout)
            except (subprocess.TimeoutExpired, OSError) as exc:
                why_err = (f"timed out after {timeout} s" if isinstance(exc, subprocess.TimeoutExpired)
                           else f"could not start ({type(exc).__name__})")
                res = subprocess.CompletedProcess(cmd, -1, "", why_err)
                verdict, lines = "error", [f"- the job {why_err}; no result is claimed"]
            else:
                report = None if kepa else _parse_report(res.stdout or "")
                if (report is not None and report["status"] == "not_run" and not report.get("jobs_executed")
                        and str(report.get("reason", "")).startswith(BUSY_REASON_PREFIXES)):
                    # nothing ran because the GPU was busy at the job's own admission: wait, keep the attempt
                    del state[key]
                    state_file.write_text(json.dumps(state, indent=1))
                    events.append(ev | {"status": "waiting", "job": job, "reason": str(report["reason"])[:300]})
                    continue
                verdict, lines = (kepa_t4.verdict(job, res.returncode, args.kepa_clone) if kepa
                                  else verdict_of(job, res.returncode, res.stdout or ""))
            state[key] |= {"status": "done", "exit_code": res.returncode, "verdict": verdict}
            state_file.write_text(json.dumps(state, indent=1))
            body = "\n".join(
                [
                    f"T4 watcher: `{label_cmd}` on the watcher's checkout (not this PR's head): verdict **{verdict}** "
                    f"(exit {res.returncode}; 0 pass, 1 fail or error, 2 not_run).",
                    "",
                    *lines,
                    "",
                    "Merge stays with a human.",
                ]
            ).replace(str(Path.home()), "~")
            posted = post_comment(runner, pr["number"], repo, body)
            events.append(ev | {"status": "ran", "job": job, "exit_code": res.returncode, "verdict": verdict,
                                "commented": posted})
    return events


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", action="append", help="repository to watch (repeatable)")
    ap.add_argument("--author", default="xaviercallens")
    ap.add_argument("--state-dir", type=Path, default=AgoraPaths.resolve().control_root / "t4_pr_watcher")
    ap.add_argument("--timeout", type=int, default=3600)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--kepa-clone", type=Path, default=AgoraPaths.resolve().control_root / "kepa_clone",
                    help="KEPA clone on the node, checked out at the pinned commit")
    ap.add_argument("--kepa-pin", type=Path, default=kepa_t4.PIN_FILE)
    args = ap.parse_args(argv)
    args.repo = args.repo or list(REPOS)
    if (Path.home() / "ops" / "PAUSE").exists():
        print("PAUSE present")
        return 0
    args.state_dir.mkdir(parents=True, exist_ok=True)
    with open(args.state_dir / "watcher.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        events = one_pass(args)
    stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    for ev in events or [{"status": "idle"}]:
        print(json.dumps({"utc": stamp, "pid": os.getpid()} | ev))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
