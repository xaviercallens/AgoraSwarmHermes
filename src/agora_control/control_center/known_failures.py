"""Lift a ``STOP_MERGING`` that only known pre-existing failures caused, on the owner's policy.

Generalises the loop-1 tool of 26 December 2026 (one scheduled workflow of one repository, hard-coded) to the
``known_failures`` list of the owner policy file (:mod:`.policy`): (repository, check name) pairs that the owner
approved as failing before the loop and not caused by it.  The default policy is empty, so nothing is ever lifted
without the owner's entry.

A stop is lifted only when it is the kill-criterion-4 stop written by ``collect`` ("the merge commit of [...]
fails CI") and **every** failed check of **every** flagged merge commit is a known failure of that repository.
Any other failed check, any other kind of stop, an unreadable record or check list: the stop stays.  A lift
moves the file to the archive folder, then records the owner's word in the supervisor (``ack kill-override`` for
the flagged tasks, ``resume`` to clear the ``NEEDS_HUMAN`` of the refused collect).
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from agora_control.control_center import common
from agora_control.control_center.gh import Gh, GhError
from agora_control.control_center.policy import OwnerPolicy

STOP_RE = re.compile(r"merge commit of \[(.*?)\] fails CI")
FAILED = ("failure", "timed_out", "action_required", "startup_failure")
ACTOR = "claude-code-control-center"


def flagged_tasks(stop_text: str) -> list[str] | None:
    m = STOP_RE.search(stop_text)
    if not m:
        return None
    return [t.strip().strip("'\"") for t in m.group(1).split(",") if t.strip()]


def check_run(run_dir: Path, policy: OwnerPolicy, gh: Gh, auth: common.Authorisation, now: dt.datetime,
              supervisor: Callable[[list[str]], int], archive_dir: Path,
              log: Callable[[str], None]) -> dict[str, Any]:
    stop = run_dir / "STOP_MERGING"
    if not stop.exists():
        return {"lifted": False, "why": "no STOP_MERGING"}
    auth.check(now)
    text = stop.read_text()
    tids = flagged_tasks(text)
    if not tids:
        log(f"{run_dir.name}: keep: STOP_MERGING of another kind: {text.strip()[:160]}")
        return {"lifted": False, "why": "another kind of stop"}
    seen: dict[str, list[str]] = {}
    for tid in tids:
        try:
            rec = json.loads((run_dir / "prs" / f"{tid}.json").read_text())
            repo, sha = str(rec["repo"]), str(rec["merge_commit"])
            runs = gh.json("api", f"repos/{repo}/commits/{sha}/check-runs?per_page=100").get("check_runs", [])
        except (OSError, ValueError, KeyError, AttributeError, GhError) as exc:
            log(f"{run_dir.name}: keep: {tid}: cannot read its merge commit's checks ({type(exc).__name__})")
            return {"lifted": False, "why": f"{tid}: unreadable"}
        failed = sorted({str(c.get("name")) for c in runs if str(c.get("conclusion") or "").lower() in FAILED})
        unknown = [n for n in failed if not policy.is_known_failure(repo, n)]
        if not failed or unknown:
            log(f"{run_dir.name}: keep: {tid} ({repo} {sha[:8]}) failed checks {failed}, not known: {unknown}")
            return {"lifted": False, "why": f"{tid}: failed checks not known: {unknown or 'none failed'}"}
        seen[tid] = failed
    note = (f"owner policy (known_failures, authorised by {auth.by}): the only failed checks on the merge commit(s) of "
            f"{tids} are known pre-existing failures {sorted({n for v in seen.values() for n in v})}, not the loop's "
            "change")
    archive_dir.mkdir(parents=True, exist_ok=True)
    stop.rename(archive_dir / f"STOP_MERGING_{run_dir.name}_{now.strftime('%Y%m%dT%H%M%S')}.lifted")
    a = supervisor(["ack", "kill-override", "--run-dir", str(run_dir), "--by", ACTOR, "--note", note])
    r = supervisor(["resume", "--run-dir", str(run_dir), "--by", ACTOR, "--note", note])
    log(f"{run_dir.name}: LIFTED for {tids}: ack rc={a} resume rc={r}")
    return {"lifted": True, "tasks": tids, "ack_rc": a, "resume_rc": r}


def run_once(run_dirs: Sequence[Path], policy: OwnerPolicy, gh: Gh, auth: common.Authorisation, now: dt.datetime,
             supervisor: Callable[[list[str]], int], state_dir: Path) -> dict[str, Any]:
    def log(msg: str) -> None:
        common.log_line(state_dir / "known_failure_stop.log", now, msg)

    return {Path(rd).name: check_run(Path(rd), policy, gh, auth, now, supervisor, state_dir, log) for rd in run_dirs}
