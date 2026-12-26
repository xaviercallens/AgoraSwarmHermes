"""Merge rows for the PRs of FRONTIER patches of a loop (the escalation), on the owner's authorisation.

The night reviewer leaves frontier PRs alone, so the control center writes their merge rows.  A row is written
only when, for the PR's **current** head:

* the PR is open and its latest merge row is not already ``ok`` for this head;
* every check finished and none failed (a check that GitHub stopped, such as ``cancelled``, is logged and waits
  for a re-run); a PR with no check at all is accepted, as the live tool did;
* the PR's change equals the validated reference patch (``<reference dir>/<task id>.patch``, the patch that passed
  every gate), compared file by file, changed lines in order (:mod:`.diffs`); a file without a patch is not
  comparable.

The supervisor then merges it with ``include_frontier_patches``.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from agora_control import junior_loop as jl
from agora_control.control_center import common, diffs, reviews
from agora_control.control_center.gh import Gh, GhError

REVIEWER = "claude-code-control-center"


def rows_for_run(run_dir: Path, reference_dir: Path, gh: Gh, auth: common.Authorisation, now: dt.datetime,
                 log: Callable[[str], None]) -> list[dict[str, Any]]:
    """The merge rows to append for one run (nothing is written here)."""
    auth.check(now)
    try:
        latest = common.merge_reviews(run_dir)
    except jl.ReviewError as exc:
        log(f"{run_dir.name}: reviews_merge.jsonl refused ({exc}): no row")
        return []
    new: list[dict[str, Any]] = []
    for rec_f in sorted((run_dir / "prs").glob("*.json")):
        rec = json.loads(rec_f.read_text())
        if rec.get("producer") != "frontier" or not rec.get("pr_number") or rec.get("merged"):
            continue
        tid, repo, n = str(rec["task_id"]), str(rec["repo"]), str(rec["pr_number"])
        try:
            v = gh.json("pr", "view", n, "-R", repo, "--json", "state,headRefOid,statusCheckRollup")
        except GhError as exc:
            log(f"{tid} #{n}: {exc}")
            continue
        if v.get("state") != "OPEN":
            continue
        row = latest.get(tid)
        if row is not None and row.verdict == "ok" and row.head_sha == v.get("headRefOid"):
            continue
        ci = jl.ci_summary(v.get("statusCheckRollup") or [])
        if ci["pending"]:
            continue
        if ci["failed"]:
            log(f"{tid} #{n}: a check failed ({ci['failed']}): no row")
            continue
        if ci["infra"]:
            log(f"{tid} #{n}: a check was stopped by GitHub ({ci['infra']}): no row until it is re-run")
            continue
        ref = reference_dir / f"{tid}.patch"
        try:
            pr_files = gh.json("api", f"repos/{repo}/pulls/{n}/files?per_page=100")
            same = diffs.same_change(pr_files, diffs.unified_diff_files(ref.read_text()))
        except (GhError, OSError) as exc:
            log(f"{tid} #{n}: {exc}")
            continue
        if same is not True:
            log(f"{tid} #{n}: the PR's change {'is not' if same is False else 'cannot be compared with'} the "
                "validated reference patch: no row")
            continue
        new.append({"task_id": tid, "verdict": "ok", "head_sha": v["headRefOid"], "reviewed_at": jl.iso_utc(now),
                    "reviewer": REVIEWER,
                    "notes": f"frontier patch (escalation): the PR's change equals the validated reference patch "
                             f"(passed every gate); checks finished ({ci['total']} or none, no failure); "
                             f"authorised by {auth.by} until {jl.iso_utc(auth.until)}"})
    return new


def run_once(runs: Sequence[tuple[Path, Path]], gh: Gh, auth: common.Authorisation, now: dt.datetime,
             state_dir: Path, *, harness_src: str | Path | None = "auto") -> dict[str, Any]:
    """Write the rows of every run (``(run dir, reference dir)``) through the validated append."""
    state_dir.mkdir(parents=True, exist_ok=True)
    log_f = state_dir / "log.txt"

    def log(msg: str) -> None:
        common.log_line(log_f, now, msg)

    out: dict[str, Any] = {}
    for rd, refdir in runs:
        new = rows_for_run(rd, refdir, gh, auth, now, log)
        if not new:
            continue
        tmp = state_dir / f"rows_{rd.name}_{now.strftime('%Y%m%dT%H%M%S')}.jsonl"
        tmp.write_text("".join(json.dumps(r) + "\n" for r in new))
        try:
            res = reviews.append_rows(rd, "merge", tmp.read_text().splitlines(), harness_src=harness_src)
            log(f"{rd.name}: {len(new)} row(s) {[r['task_id'] for r in new]} appended ({res['harness']})")
            out[rd.name] = [r["task_id"] for r in new]
        except reviews.RefusedRows as exc:
            log(f"{rd.name}: rows refused, nothing written: {exc}")
            out[rd.name] = []
    return out
