#!/usr/bin/env python3
"""Collect the open-weight autonomy night for scoring (read-only on GitHub).

Reads the receipts of one night, queries every draft PR (state, draft, CI rollup,
size) and every PR carrying the ``open-weight-autonomy`` label on the frozen repos,
and writes into the run directory:

* ``scoreboard.json``         -- one row per attempt, PR + CI state merged in
* ``scoring_sheet.csv``       -- rubric columns (docs/ow_autonomy/RUBRIC.md) left blank to fill
* ``frontier_baseline_tasks.jsonl`` -- the exact same tasks (repo, base SHA, files shown,
  prompt files) so a frontier model can redo them for the comparison
* ``summary.md``              -- counts per outcome, per repo, per model

It never comments on, edits, merges or closes a PR.

Usage: ow_autonomy_collect.py --run-dir <verified_runs/ow_autonomy_YYYYMMDD>
"""

from __future__ import annotations

import argparse
import collections
import csv
import json
import subprocess
from pathlib import Path
from typing import Any

LABEL = "open-weight-autonomy"
RUBRIC_COLUMNS = ["applies_cleanly", "tests_pass", "ci_result", "usefulness_0_3", "correctness_0_3",
                  "scope_respected", "hallucinated_apis", "frontier_baseline_score_0_3", "notes"]
PR_FIELDS = "url,number,state,isDraft,title,additions,deletions,changedFiles,headRefName,statusCheckRollup,createdAt"


def gh_json(args: list[str]) -> Any:
    cp = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=120)
    if cp.returncode != 0:
        return {"error": cp.stderr.strip()[-300:]}
    return json.loads(cp.stdout or "null")


def ci_state(rollup: list[dict[str, Any]] | None) -> str:
    if not rollup:
        return "no_checks"
    states = [(c.get("conclusion") or c.get("state") or c.get("status") or "").upper() for c in rollup]
    if any(s in {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED"} for s in states):
        return "failure"
    if any(s in {"", "PENDING", "QUEUED", "IN_PROGRESS", "EXPECTED"} for s in states):
        return "pending"
    return "success"


def load_attempts(run_dir: Path) -> list[dict[str, Any]]:
    return [json.loads(p.read_text()) for p in sorted((run_dir / "attempts").glob("*.json"))]


def collect(run_dir: Path, *, query=gh_json) -> dict[str, Any]:
    manifest = json.loads((run_dir / "manifest.json").read_text())
    attempts = load_attempts(run_dir)
    rows = []
    seen_urls = set()
    for a in attempts:
        row = {k: a.get(k) for k in ("attempt_id", "repo", "wave", "model", "model_digest", "outcome",
                                     "reason", "title", "pr_url", "branch", "base_sha", "seconds",
                                     "model_seconds", "tokens", "eligibility")}
        row["diff_lines"] = (a.get("diff") or {}).get("added", 0) + (a.get("diff") or {}).get("removed", 0)
        row["checks"] = {c["name"]: c["status"] for c in a.get("checks", [])}
        if a.get("pr_url"):
            pr = query(["pr", "view", a["pr_url"], "--json", PR_FIELDS])
            row["pr"] = pr
            row["ci"] = ci_state(pr.get("statusCheckRollup")) if isinstance(pr, dict) and "error" not in pr else "unknown"
            seen_urls.add(a["pr_url"])
        rows.append(row)
    stray = []
    for r in manifest["repos"]:
        prs = query(["pr", "list", "-R", r["name_with_owner"], "--label", LABEL, "--state", "all",
                     "--json", PR_FIELDS, "--limit", "50"])
        for pr in prs if isinstance(prs, list) else []:
            if pr["url"] not in seen_urls:
                stray.append({"repo": r["name_with_owner"], **pr, "ci": ci_state(pr.get("statusCheckRollup"))})
    return {"night": run_dir.name, "manifest": manifest, "rows": rows, "labelled_prs_without_receipt": stray}


def write_outputs(run_dir: Path, board: dict[str, Any]) -> None:
    (run_dir / "scoreboard.json").write_text(json.dumps(board, indent=1, default=str))
    with (run_dir / "scoring_sheet.csv").open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["attempt_id", "repo", "model", "outcome", "pr_url", "ci", "diff_lines", *RUBRIC_COLUMNS])
        for r in board["rows"]:
            applies = "yes" if r.get("outcome") not in {"refused_or_unapplicable", "error"} else "no"
            w.writerow([r["attempt_id"], r["repo"], r["model"], r["outcome"], r.get("pr_url") or "",
                        r.get("ci", ""), r["diff_lines"], applies, "", r.get("ci", ""), "", "", "", "", "", ""])
    with (run_dir / "frontier_baseline_tasks.jsonl").open("w") as fh:
        for a in load_attempts(run_dir):
            adir = run_dir / "attempts" / a["attempt_id"]
            fh.write(json.dumps({
                "attempt_id": a["attempt_id"], "repo": a["repo"], "base_branch": a.get("base_branch"),
                "base_sha": a.get("base_sha"), "context_files": a.get("context_files"),
                "prompt_pick": str(adir / "prompt_pick.txt"), "prompt_proposal": str(adir / "prompt_proposal.txt"),
                "open_weight_outcome": a.get("outcome"), "open_weight_pr": a.get("pr_url"),
                "instructions": "Give the frontier model the same prompt_proposal.txt (same files, same rules), "
                                "run its answer through the same wrapper with --dry-run, score with RUBRIC.md.",
            }) + "\n")
    by_outcome = collections.Counter(r["outcome"] for r in board["rows"])
    by_repo = collections.Counter(r["repo"] for r in board["rows"])
    by_model = collections.Counter(r["model"] for r in board["rows"])
    ci = collections.Counter(r.get("ci", "-") for r in board["rows"] if r.get("pr_url"))
    lines = [f"# Open-weight autonomy night {board['night']}", "",
             f"- attempts: {len(board['rows'])}", f"- outcomes: {dict(by_outcome)}",
             f"- per repo: {dict(by_repo)}", f"- per model: {dict(by_model)}",
             f"- CI on opened PRs: {dict(ci)}",
             f"- labelled PRs without a receipt (investigate): {len(board['labelled_prs_without_receipt'])}",
             "", "| attempt | repo | outcome | PR | CI | lines |", "|---|---|---|---|---|---|"]
    lines += [f"| {r['attempt_id']} | {r['repo']} | {r['outcome']} | {r.get('pr_url') or ''} | "
              f"{r.get('ci', '')} | {r['diff_lines']} |" for r in board["rows"]]
    (run_dir / "summary.md").write_text("\n".join(lines) + "\n")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--run-dir", required=True)
    args = p.parse_args(argv)
    run_dir = Path(args.run_dir)
    board = collect(run_dir)
    write_outputs(run_dir, board)
    print((run_dir / "summary.md").read_text())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
