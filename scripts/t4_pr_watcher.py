#!/usr/bin/env python3
"""One pass of the T4 PR watcher (run from cron): execute the allow-listed T4 job of labelled owner PRs.

A PR is picked up when it is open, authored by ``--author``, carries the label ``agora:t4`` and its body holds an accepted
``agora_task`` contract with ``t4_job: <jepa_x|gwaya|gwen|quantumlm|biolm|seclm>``.

Safety: nothing from the PR is executed. The job runs this checkout's ``agora-ctl t4-exec`` (not the PR head's code) with the
enum value only. The watcher comments the receipt and never merges or pushes. ``~/ops/PAUSE`` stops it.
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
from agora_control.loops.t4_gpu_execution import GpuJobTarget, probe_t4_device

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
JOBS = tuple(j for j in get_args(GpuJobTarget) if j != "all") + tuple(EGM_JOBS)
REPOS = (
    "xaviercallens/AgoraSwarmHermes",
    "xaviercallens/HiveMind",
    "xaviercallens/SocrateAI-Scientific-QuantumComputing",
    "xaviercallens/SocrateAI-Scientific-CryptoShield",
)
# UTC hours left free by the night queue (17:00-04:30) and the dream post-training crons (04:45-07:00)
WINDOW_UTC = (7, 16)
LEASE_SCRIPT = Path("/mnt/disks/disk-socrateai-local-1/gpu_lease/gpu_lease.py")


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


def gpu_is_free(runner: Callable = run) -> tuple[bool, str]:
    if LEASE_SCRIPT.is_file():
        st = runner(["python3", str(LEASE_SCRIPT), "status"])
        try:
            if st.returncode != 0 or not json.loads(st.stdout)["free"]:
                return False, "gpu lease held"
        except (ValueError, KeyError):
            return False, "gpu lease status unreadable"
    snap = probe_t4_device()
    return (True, "free") if snap.admission_ok else (False, snap.note)


def one_pass(args: argparse.Namespace, *, runner: Callable = run, gpu: Callable = gpu_is_free, now: dt.datetime | None = None) -> list[dict]:
    paths = AgoraPaths.resolve()
    reg, errs = load_goal_register(Path(__file__).resolve().parents[1] / "goals" / "goals.yaml")
    if errs:
        return [{"status": "error", "reason": f"goal register: {errs}"}]
    state_file = args.state_dir / "state.json"
    state: dict = json.loads(state_file.read_text()) if state_file.is_file() else {}
    now = now or dt.datetime.now(dt.timezone.utc)
    events: list[dict] = []
    for repo in args.repo:
        ls = runner(["gh", "pr", "list", "-R", repo, "--state", "open", "--label", LABEL, "--author", args.author,
                     "--json", "number,headRefOid,body"])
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
            free, why = gpu()
            if not free:
                events.append(ev | {"status": "waiting", "reason": why})
                continue
            if args.dry_run:
                events.append(ev | {"status": "would-run", "job": job})
                continue
            # recorded before the run: a crashing job is not retried until the PR gets a new commit
            state[key] = {"job": job, "started_utc": now.isoformat(timespec="seconds"), "status": "running"}
            state_file.write_text(json.dumps(state, indent=1))
            agora_ctl = str(Path(sys.executable).parent / "agora-ctl")
            if job in EGM_JOBS:
                cmd = [agora_ctl, *EGM_JOBS[job]]
                label_cmd = f"egm-verify ({job})"
            else:
                cmd = [agora_ctl, "t4-exec", "--mode", "execute", "--job", job]
                label_cmd = f"t4-exec --job {job}"
            res = runner(cmd, timeout=args.timeout)
            state[key] |= {"status": "done", "exit_code": res.returncode}
            state_file.write_text(json.dumps(state, indent=1))
            body = (f"T4 watcher: `{label_cmd}` on the watcher's checkout (not this PR's head) exited **{res.returncode}** "
                    f"(0 pass, 2 not_run).\n\n```json\n{res.stdout[-4000:]}\n```\n\nMerge stays with a human.")
            posted = runner(["gh", "pr", "comment", str(pr["number"]), "-R", repo, "--body", body])
            events.append(ev | {"status": "ran", "job": job, "exit_code": res.returncode, "commented": posted.returncode == 0})
    return events


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", action="append", help="repository to watch (repeatable)")
    ap.add_argument("--author", default="xaviercallens")
    ap.add_argument("--state-dir", type=Path, default=AgoraPaths.resolve().control_root / "t4_pr_watcher")
    ap.add_argument("--timeout", type=int, default=3600)
    ap.add_argument("--dry-run", action="store_true")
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
