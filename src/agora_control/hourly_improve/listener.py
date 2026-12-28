"""The listener: verifies the hourly loop's pull requests on its own and merges them inside the owner's dated policy.

For each open pull request that carries the label of the loop, the listener checks, in this order: that the loop made it (it is in the ledger), that
nobody has changed its head or its text since, that the diff is exactly what was recorded, that the linter's finding is gone and nothing new appeared,
that the sandboxed checks pass, that CI is green (or that the repository reported no CI after a grace period), and that the cool-down and the daily caps
allow a merge.  Anything else is left alone and the reason is written once in the ledger.  A repository listed as draft-only is verified but never merged.
After a merge it watches the default branch: a red run that was not red before stops all merging (`STOP`).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import shutil
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from agora_control import ow_autonomy as ow
from agora_control.hourly_improve import findings as fnd
from agora_control.hourly_improve.policy import Policy
from agora_control.hourly_improve.runner import LABEL, Deps, public_text_problem, stop_reason

VIEW_FIELDS = "number,state,isDraft,headRefOid,headRefName,baseRefName,createdAt,body,labels,statusCheckRollup,mergeable,author,additions,deletions,files"


def ci_state(rollup: Sequence[dict[str, Any]]) -> str:
    """`none`, `pending`, `failed` or `green` from GitHub's status check rollup (check runs and commit statuses)."""
    if not rollup:
        return "none"
    state = "green"
    for c in rollup:
        status = str(c.get("status") or "").upper()
        verdict = str(c.get("conclusion") or c.get("state") or "").upper()
        if status and status != "COMPLETED" or verdict in {"", "PENDING", "EXPECTED", "QUEUED", "IN_PROGRESS"}:
            state = "pending" if state != "failed" else state
        elif verdict not in {"SUCCESS", "NEUTRAL", "SKIPPED"}:
            return "failed"
    return state


BILLING_MARKERS = ("recent account payments have failed", "spending limit needs to be increased")


def effective_ci(deps: Deps, nwo: str, rollup: Sequence[dict[str, Any]], *, ignore: bool = False) -> str:
    """`none` when the owner's policy says GitHub CI is not considered. Otherwise `ci_state`, except that checks which GitHub never started for a billing reason count as no CI (the jobs did not run: nothing failed)."""
    if ignore:
        return "none"
    state = ci_state(rollup)
    if state != "failed":
        return state
    failed = [c for c in rollup if str(c.get("conclusion") or c.get("state") or "").upper() not in {"SUCCESS", "NEUTRAL", "SKIPPED", "", "PENDING"}]
    for c in failed[:12]:
        m = re.search(r"/job/(\d+)", str(c.get("detailsUrl") or ""))
        if not m:
            return state
        rc, out, _ = deps.gh("api", f"repos/{nwo}/check-runs/{m.group(1)}/annotations", "--jq", "[.[].message]")
        if rc != 0 or not any(k in out.lower() for k in BILLING_MARKERS):
            return state
    return "none" if len(failed) <= 12 else state


def _age_minutes(created: str, now: dt.datetime) -> float:
    return (now - dt.datetime.fromisoformat(created.replace("Z", "+00:00"))).total_seconds() / 60


def verify_head(deps: Deps, policy: Policy, rec: dict[str, Any], view: dict[str, Any]) -> tuple[bool, list[str], list[dict[str, Any]]]:
    """Everything that can be checked without trusting the loop: returns (ok, reasons, checks)."""
    W = deps.wave
    nwo, base = rec["repo"], rec["base_branch"]
    reasons: list[str] = []
    if view["headRefOid"] != rec["head_sha"]:
        return False, ["the head of the pull request is not the commit the loop recorded"], []
    if hashlib.sha256((view.get("body") or "").encode()).hexdigest() != rec["body_sha256"]:
        return False, ["the text of the pull request was edited after the loop wrote it"], []
    if (view.get("author") or {}).get("login") not in (None, policy.owner):
        return False, ["the pull request was not opened by the owner's account"], []
    cache = W.RepoCache(deps.cache_dir, deps.remote_base, allow_local_remote=deps.allow_local_remote)
    cache.ensure(nwo, base)
    clone = cache.clone_dir(nwo)
    branch = rec["branch"]
    fetched = W.run(["git", "fetch", "--quiet", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}"], cwd=clone, timeout=600)
    if fetched.returncode != 0:
        return False, ["the branch cannot be fetched"], []
    head = W.run(["git", "rev-parse", f"origin/{branch}"], cwd=clone).stdout.strip()
    parent = W.run(["git", "rev-parse", f"{head}^"], cwd=clone).stdout.strip()
    if head != rec["head_sha"] or parent != rec["base_sha"]:
        return False, ["the branch does not hold exactly the recorded commit on the recorded base"], []
    diff = W.run(["git", "diff", "--no-color", "--no-ext-diff", parent, head], cwd=clone).stdout
    if hashlib.sha256(diff.encode()).hexdigest() != rec["diff_sha256"]:
        return False, ["the diff is not the one recorded"], []
    try:
        stats = ow.validate_diff(diff, max_lines=policy.max_changed_lines, max_files=1)
    except ow.PolicyViolation as exc:
        return False, [f"the diff breaks the policy: {exc}"], []
    if stats.files != [rec["finding"]["file"]]:
        return False, ["the diff changes another file than the one the finding named"], []
    for text, what in ((view.get("body") or "", "text"), (diff, "diff")):
        problem = public_text_problem(text, deps.home)
        if problem:
            return False, [f"the {what} holds a {problem}"], []
    wt_base, wt_head = deps.cache_dir / "wt" / f"verify-{rec['attempt_id']}-base", deps.cache_dir / "wt" / f"verify-{rec['attempt_id']}-head"
    (deps.cache_dir / "sandbox").mkdir(parents=True, exist_ok=True)
    checks: list[dict[str, Any]] = []
    try:
        cache.add_worktree(nwo, parent, wt_base)
        cache.add_worktree(nwo, head, wt_head)
        before = [x for x in fnd.scan(deps.ruff, wt_base, policy.rules, paths=[stats.files[0]]) if x.key == rec["finding"]["key"]]
        if not before:
            reasons.append("the linter does not report the recorded finding on the base commit")
        else:
            after = fnd.scan(deps.ruff, wt_head, policy.rules, paths=[stats.files[0]])
            if not fnd.target_gone(before[0], after):
                reasons.append("the linter still reports the finding on the pull request's head")
            n_before, n_after = fnd.count_all(deps.ruff, wt_base, stats.files), fnd.count_all(deps.ruff, wt_head, stats.files)
            if n_before is None or n_after is None or n_after >= n_before:
                reasons.append("the repository's own ruff findings in the file did not go down")
        if not reasons:
            sb = Path(tempfile.mkdtemp(prefix="hourly-vsb-", dir=str(deps.cache_dir / "sandbox")))
            try:
                W.run(["rsync", "-a", "--exclude", ".git", f"{wt_head}/", f"{sb / 'patched'}/"], check=True, timeout=900)
                W.run(["rsync", "-a", "--exclude", ".git", f"{wt_base}/", f"{sb / 'pristine'}/"], check=True, timeout=900)
                checks = W.run_checks(sb / "pristine", sb / "patched", stats.files, cargo_target=deps.cache_dir / "cargo_target" / nwo.replace("/", "__"),
                                      deadline=deps.now().timestamp() + 900, use_unshare=deps.use_unshare)
            finally:
                shutil.rmtree(sb, ignore_errors=True)
            ok, why = W.pr_eligible(checks, stats.files)
            if not ok:
                reasons.append(f"the sandboxed checks do not pass: {why}")
    finally:
        for w in (wt_base, wt_head):
            if w.exists():
                cache.remove_worktree(nwo, w)
    return not reasons, reasons, [{k: v for k, v in c.items() if k not in ("tail",)} for c in checks]


def merge_method(deps: Deps, nwo: str) -> str:
    rc, out, _ = deps.gh("repo", "view", nwo, "--json", "squashMergeAllowed,mergeCommitAllowed")
    allowed = json.loads(out or "{}") if rc == 0 else {}
    return "--squash" if allowed.get("squashMergeAllowed") else "--merge" if allowed.get("mergeCommitAllowed") else ""


def receipt_comment(rec: dict[str, Any], checks: Sequence[dict[str, Any]], ci: str, now: dt.datetime) -> str:
    rows = "\n".join(f"| `{c['name']}` | {c['status']} |" for c in checks) or "| (none) | not_run |"
    return (
        "**Verified by the AgoraSwarmHermes listener** (independent of the loop that wrote this pull request).\n\n"
        f"- Head `{rec['head_sha'][:12]}` is the recorded commit on the recorded base; the diff and the text are the ones recorded.\n"
        f"- The linter's finding `{rec['finding']['code']}` is gone and the file has no new finding.\n"
        f"- CI: {ci}.\n\n| check | status |\n|---|---|\n{rows}\n\nVerified at {now:%Y-%m-%d %H:%M} UTC; merging inside the owner's dated policy.\n"
    )


def listen_once(deps: Deps, policy: Policy, *, dry_run: bool = False) -> dict[str, Any]:
    """One pass over the open pull requests of the loop. Returns what was decided; the ledger keeps one row per change of verdict."""
    now = deps.now()
    out: dict[str, Any] = {"started": now.isoformat(timespec="seconds"), "decisions": [], "watch": []}
    why = stop_reason(deps)
    if why:
        out["skipped"] = why
        return _write(deps, out)
    ledger = deps.ledger
    out["watch"] = watch_default_branches(deps, policy, dry_run=dry_run)
    if (deps.state_dir / "STOP").exists():
        out["skipped"] = "STOP written by the watch of the default branches"
        return _write(deps, out)
    rc, raw, err = deps.gh("search", "prs", "--owner", policy.owner, "--label", LABEL, "--state", "open", "--limit", "100", "--json", "repository,number")
    if rc != 0:
        out["skipped"] = f"gh search prs failed: {err.strip()[:200]}"
        return _write(deps, out)
    for item in json.loads(raw or "[]"):
        nwo = item["repository"]["nameWithOwner"]
        number = item["number"]
        rec = ledger.pr_record(nwo, number)
        decision: dict[str, Any] = {"repo": nwo, "number": number, "verdict": "ignored", "reasons": []}
        out["decisions"].append(decision)
        if rec is None or rec.get("outcome") != "draft_pr_opened":
            decision["reasons"] = ["not made by the loop (no ledger record): left alone"]
            continue
        rc, raw_view, err = deps.gh("pr", "view", str(number), "-R", nwo, "--json", VIEW_FIELDS)
        if rc != 0:
            decision.update(verdict="error", reasons=[f"gh pr view failed: {err.strip()[:150]}"])
            continue
        view = json.loads(raw_view)
        if view.get("state") != "OPEN":
            decision["reasons"] = ["not open"]
            continue
        last = [r for r in ledger.rows("verify") if r["repo"] == nwo and r["number"] == number]
        cached = next((r for r in reversed(last) if r["head"] == view["headRefOid"] and r.get("det_ok")), None)
        verdict, reasons, checks, ci, det_ok = decide(deps, policy, rec, view, now, cached)
        decision.update(verdict=verdict, reasons=reasons, ci=ci)
        if not dry_run and (not last or (last[-1]["verdict"], last[-1]["head"]) != (verdict, view["headRefOid"])):  # a dry run writes nothing
            ledger.append("verify", now, repo=nwo, number=number, head=view["headRefOid"], verdict=verdict, reasons=reasons, ci=ci, checks=checks, det_ok=det_ok)
            deps.memory("agora_listener", f"{nwo}#{number}", {"verdict": verdict, "reasons": reasons, "ci": ci, "head": view["headRefOid"][:12]})
        if verdict == "merge" and not dry_run:
            decision["merged"] = merge(deps, policy, rec, view, checks, ci, now)
    return _write(deps, out)


def decide(deps: Deps, policy: Policy, rec: dict[str, Any], view: dict[str, Any], now: dt.datetime,
           cached: dict[str, Any] | None = None) -> tuple[str, list[str], list[dict[str, Any]], str, bool]:
    """(verdict, reasons, checks, ci, deterministic_checks_passed). Verdicts: merge, wait, refused, verified_draft_only, capped.

    The expensive checks depend only on the head commit, so a result already recorded for this head (`cached`) is reused while the pull request waits."""
    nwo = rec["repo"]
    ci = effective_ci(deps, nwo, view.get("statusCheckRollup") or [], ignore=policy.ignore_ci)
    if cached is not None:
        ok, reasons, checks = True, [], cached.get("checks", [])
    else:
        ok, reasons, checks = verify_head(deps, policy, rec, view)
    if not ok:
        return "refused", reasons, checks, ci, False
    age = _age_minutes(view["createdAt"], now)
    if ci == "failed":
        return "refused", ["CI failed on this pull request"], checks, ci, True
    if ci == "pending":
        return "wait", ["CI is still running"], checks, ci, True
    if ci == "none" and age < policy.no_ci_grace_minutes and not policy.ignore_ci:
        return "wait", [f"no CI reported yet; waiting {policy.no_ci_grace_minutes} minutes before treating the repository as having none"], checks, ci, True
    if age < policy.cooldown_minutes:
        return "wait", [f"cool-down: {policy.cooldown_minutes - age:.0f} more minutes"], checks, ci, True
    if nwo in policy.draft_only_repos:
        return "verified_draft_only", ["verified; this repository is draft-only in the policy: never merged by the listener"], checks, ci, True
    if len(deps.ledger.since("merge", now, 24)) >= policy.max_merges_per_day:
        return "capped", [f"daily cap of {policy.max_merges_per_day} merges reached"], checks, ci, True
    return "merge", ["all gates pass"], checks, ci, True


def merge(deps: Deps, policy: Policy, rec: dict[str, Any], view: dict[str, Any], checks: Sequence[dict[str, Any]], ci: str, now: dt.datetime) -> dict[str, Any]:
    nwo, number, head = rec["repo"], rec["pr_number"], view["headRefOid"]
    comment = receipt_comment(rec, checks, ci, now)
    if public_text_problem(comment, deps.home):
        return {"ok": False, "why": "the verification comment would hold a private path or address"}
    deps.gh("pr", "comment", str(number), "-R", nwo, "--body", comment)
    if view.get("isDraft"):
        rc, _, err = deps.gh("pr", "ready", str(number), "-R", nwo)
        if rc != 0:
            return {"ok": False, "why": f"gh pr ready failed: {err.strip()[:150]}"}
    method = merge_method(deps, nwo)
    if not method:
        return {"ok": False, "why": "the repository allows neither squash nor merge commits"}
    rc, _, err = deps.gh("pr", "merge", str(number), "-R", nwo, method, "--match-head-commit", head)
    if rc != 0:
        return {"ok": False, "why": f"gh pr merge refused: {err.strip()[:200]}"}
    rc, raw, _ = deps.gh("pr", "view", str(number), "-R", nwo, "--json", "state,mergeCommit")
    info = json.loads(raw or "{}") if rc == 0 else {}
    deps.ledger.append("merge", now, repo=nwo, number=number, head=head, method=method, merge_commit=(info.get("mergeCommit") or {}).get("oid", ""),
                       base_branch=rec["base_branch"])
    deps.memory("agora_listener", f"{nwo}#{number}", {"merged": info.get("state") == "MERGED", "head": head[:12], "method": method, "finding": rec.get("finding")})
    return {"ok": info.get("state") == "MERGED", "method": method}


def watch_default_branches(deps: Deps, policy: Policy, *, dry_run: bool = False) -> list[dict[str, Any]]:
    """After a merge, the default branch must not turn red: a failed run that follows the merge, where the run before it was not failed, stops everything."""
    now = deps.now()
    seen: dict[str, dict[str, Any]] = {}
    for m in deps.ledger.since("merge", now, 24):
        seen[f"{m['repo']}@{m['base_branch']}"] = m
    out = []
    for key, m in seen.items():
        nwo, branch = key.split("@")
        rc, raw, _ = deps.gh("run", "list", "-R", nwo, "--branch", branch, "--limit", "6", "--json", "headSha,conclusion,status,createdAt")
        if rc != 0:
            out.append({"repo": nwo, "state": "unknown"})
            continue
        runs = json.loads(raw or "[]")
        after = [r for r in runs if r.get("headSha") == m["merge_commit"]]
        before = [r for r in runs if r.get("headSha") != m["merge_commit"] and r.get("status") == "completed"]
        red = any(r.get("conclusion") == "failure" for r in after)
        was_red = bool(before) and before[0].get("conclusion") == "failure"
        state = "red_after_merge" if red and not was_red else "red_before_too" if red else "ok"
        out.append({"repo": nwo, "state": state})
        if state == "red_after_merge" and not dry_run:
            (deps.state_dir / "STOP").write_text(f"{now.isoformat()} the default branch of {nwo} went red after the merge of #{m['number']}\n", encoding="utf-8")
            deps.ledger.append("stop", now, repo=nwo, number=m["number"], reason="default branch red after merge")
    return out


def _write(deps: Deps, out: dict[str, Any]) -> dict[str, Any]:
    deps.state_dir.mkdir(parents=True, exist_ok=True)
    out["finished"] = deps.now().isoformat(timespec="seconds")
    (deps.state_dir / "listener_status.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    return out
