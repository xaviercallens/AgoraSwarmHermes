"""Hand merge, one at a time, the loop PRs of a repository whose PRs get no CI, on the owner's authorisation.

Refused while ``STOP_MERGING`` exists in the run directory (read again before every merge).  A PR is merged only
with an ``ok`` merge row for its **current** head (the merge rows are read again just before each merge: a
``defect`` row written meanwhile stops it), no conflict (GitHub's ``mergeable`` is ``MERGEABLE``; it is recomputed
after each merge, so it is read again for a while) and every check finished and green.  A PR with **no check at
all** is merged only when the owner policy lists the repository in ``no_ci_repos`` (for this run, until its date)
and ``NO_CI_GRACE_MINUTES`` have passed since its head was pushed.  ``--match-head-commit`` makes GitHub refuse
the merge if the head moved meanwhile.  Each merge is logged.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from agora_control import junior_loop as jl
from agora_control.control_center import common
from agora_control.control_center.gh import Gh, GhError
from agora_control.control_center.policy import EMPTY, OwnerPolicy

MERGEABLE_TRIES = 12
MERGEABLE_WAIT_S = 10.0


class StopMerging(RuntimeError):
    """STOP_MERGING is present in the run directory."""


def _stop(run_dir: Path) -> None:
    stop = run_dir / "STOP_MERGING"
    if stop.exists():
        raise StopMerging(f"STOP_MERGING is present in the run directory: {stop.read_text().strip()[:200]}")


def merge_all(repo: str, run_dir: Path, gh: Gh, auth: common.Authorisation, *, now: Callable[[], dt.datetime],
              sleep: Callable[[float], None], log_file: Path, method: str = "squash",
              out: Callable[[str], None] = print, policy: OwnerPolicy = EMPTY) -> list[dict[str, Any]]:
    _stop(run_dir)
    auth.check(now())
    if method not in jl.MERGE_METHODS:
        raise ValueError(f"method must be one of {jl.MERGE_METHODS}")
    loop = common.run_loop(run_dir)
    prs = gh.json("pr", "list", "-R", repo, "--label", jl.PR_LABEL, "--state", "open", "--json", "number,headRefName",
                  "--limit", "100")
    done: list[dict[str, Any]] = []
    for p in sorted(prs or [], key=lambda x: int(x["number"])):
        n = str(p["number"])
        task = common.task_of_branch(str(p.get("headRefName") or ""))
        if task is None or task[0] != loop:
            continue
        tid = task[1]
        _stop(run_dir)
        auth.check(now())
        try:
            for _ in range(MERGEABLE_TRIES):
                v = gh.json("pr", "view", n, "-R", repo, "--json", "mergeable,headRefOid,statusCheckRollup,commits")
                if v.get("mergeable") != "UNKNOWN":
                    break
                sleep(MERGEABLE_WAIT_S)
        except GhError as exc:
            out(f"{n} {tid} SKIP ['{exc}']")
            continue
        ci = jl.ci_summary(v.get("statusCheckRollup") or [])
        _stop(run_dir)
        row = common.merge_reviews(run_dir).get(tid)  # read again just before the merge
        why = []
        if row is None or row.verdict != "ok":
            why.append("no ok merge row")
        elif row.head_sha != v.get("headRefOid"):
            why.append("merge row for another head")
        if v.get("mergeable") != "MERGEABLE":
            why.append(f"mergeable={v.get('mergeable')}")
        if ci["pending"] or ci["failed"] or ci["infra"]:
            why.append("checks not all finished and green")
        elif ci["total"] == 0:
            rec_f = run_dir / "prs" / f"{tid}.json"
            rec = json.loads(rec_f.read_text()) if rec_f.exists() else {}
            if not policy.allows_no_ci(repo, now=now(), run=run_dir.name):
                why.append("no check at all and the owner policy does not list this repository for this run")
            elif jl.minutes_since_push(rec, v, now()) < jl.NO_CI_GRACE_MINUTES:
                why.append("no check yet, and the no-CI grace since the head's push is not over")
        if why:
            out(f"{n} {tid} SKIP {why}")
            continue
        rc, _, err = gh.call("pr", "merge", n, "-R", repo, f"--{method}", "--match-head-commit", str(v["headRefOid"]),
                             "--delete-branch")
        try:
            m = gh.json("pr", "view", n, "-R", repo, "--json", "state,mergeCommit")
        except GhError:
            m = {}
        mc = str((m.get("mergeCommit") or {}).get("oid") or "")
        out(f"{n} {tid} {m.get('state')} {mc[:8]} {err.strip()[:100] if rc else ''}")
        entry = {"at": jl.iso_utc(now()), "repo": repo, "pr": int(n), "task_id": tid, "head": v["headRefOid"],
                 "state": m.get("state"), "merge_commit": mc, "checks": ci["total"], "rc": rc,
                 "why": f"hand merge: ok merge row for this head, no conflict, checks green or none; authorised by "
                        f"{auth.by} until {jl.iso_utc(auth.until)}"}
        log_file.parent.mkdir(parents=True, exist_ok=True)
        with log_file.open("a") as fh:
            fh.write(json.dumps(entry) + "\n")
        done.append(entry)
        sleep(5.0)
    return done
