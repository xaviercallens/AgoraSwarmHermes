"""One ``update-branch`` at a time on repositories that require branches to be up to date.

On such a repository (branch protection with ``required_status_checks.strict``) every merge puts the other open
PRs behind, so each loop PR is updated just before its merge, one at a time.  Per repository (and base branch),
:func:`step_repo` does at most one thing:

1. a PR updated by this tool still has required checks running -> wait;
2. an up-to-date PR has an ``ok`` merge row for its **current** head -> wait (the supervisor merges it);
3. an up-to-date PR, required checks green, whose latest ``ok`` merge row is for an **older** head and whose
   change equals the change of the PR at that reviewed head (:func:`agora_control.control_center.diffs.same_change`
   of ``compare(base...reviewed head)`` and ``compare(base...current head)``) -> a carry-over merge row for the
   new head ("diff unchanged after update-branch");
4. otherwise -> ``gh pr update-branch`` of the lowest-numbered BEHIND PR whose latest merge row is ``ok`` (a merge
   commit made by GitHub: never a force push).

It never merges, never closes and never edits a PR's text.  Used by the runner's ``update-branch`` step (planned
by the supervisor with ``strict_update_repos``) and by the stand-alone control-center tool for runs whose
supervisor predates it.  The effects are injected.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agora_control import junior_loop as jl
from agora_control.control_center import common, diffs, reviews
from agora_control.control_center.gh import GhError

NOT_READY = ("BEHIND", "DIRTY", "UNKNOWN")
_FAILING = ("FAILURE", "ERROR", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE")


@dataclass(frozen=True)
class PrInfo:
    number: int
    task_id: str
    head: str
    merge_state: str                     # GitHub's mergeStateStatus
    ci: str                              # required checks: green | pending | failed | cancelled
    review: jl.MergeReview | None        # the latest merge row of the task
    run_dir: str = ""

    @property
    def ok(self) -> bool:
        return self.review is not None and self.review.verdict == "ok"


def strict_contexts(protection: Any) -> list[str] | None:
    """The required check names of a strict protection answer, or None (not strict, or unreadable)."""
    if not isinstance(protection, Mapping) or "error" in protection:
        return None
    rsc = protection.get("required_status_checks") or {}
    if not isinstance(rsc, Mapping) or not rsc.get("strict"):
        return None
    names = [str(c) for c in rsc.get("contexts") or []]
    names += [str(c.get("context")) for c in rsc.get("checks") or [] if isinstance(c, Mapping) and c.get("context")]
    return sorted(set(names))


def required_state(rollup: Sequence[Mapping[str, Any]] | None, names: Sequence[str]) -> str:
    """``failed`` | ``green`` | ``cancelled`` | ``pending`` for the required checks ``names`` of a PR."""
    seen: dict[str, str] = {}
    for c in rollup or []:
        name = str(c.get("name") or c.get("context") or "")
        val = str(c.get("conclusion") or c.get("state") or "").upper()
        if c.get("status") and str(c.get("status")).upper() != "COMPLETED" and not c.get("conclusion"):
            val = "PENDING"
        seen[name] = val
    states = [seen.get(n, "MISSING") for n in names]
    if any(s in _FAILING for s in states):
        return "failed"
    if all(s in ("SUCCESS", "NEUTRAL", "SKIPPED") for s in states):
        return "green"
    if any(s == "CANCELLED" for s in states):
        return "cancelled"
    return "pending"


def carry_row(pr: PrInfo, now_iso: str, reviewer: str) -> dict[str, Any]:
    assert pr.review is not None
    return {"task_id": pr.task_id, "verdict": "ok", "head_sha": pr.head, "reviewed_at": now_iso, "reviewer": reviewer,
            "notes": f"carried over from the ok merge review of {pr.review.head_sha[:12]} ({pr.review.reviewer}): "
                     "branch updated with the default branch, the change equals the PR's change at the reviewed head "
                     "(file by file, changed lines in order), required checks green"}


def step_repo(prs: Sequence[PrInfo], state: Mapping[str, Any] | None, *,
              same_change: Callable[[PrInfo], bool | None],
              carry: Callable[[PrInfo], str | None],
              update: Callable[[PrInfo], str | None]) -> dict[str, Any]:
    """At most one action for one repository.  ``same_change(pr)``: True / False / None (not comparable);
    ``carry(pr)`` appends the carry-over row and ``update(pr)`` asks GitHub for the update: each returns an error
    text or None.  Returns ``{"action", "why", "pr", "state"}``; ``state`` is the repository's new state."""
    by_number = {p.number: p for p in prs}
    if state and state.get("pr") in by_number and by_number[state["pr"]].ci == "pending":
        return {"action": "wait", "why": f"#{state['pr']} was updated last: its required checks still run",
                "pr": state["pr"], "state": dict(state)}
    ready = [p for p in prs if p.merge_state not in NOT_READY and p.ok]
    mergeable = [p for p in ready if p.review is not None and p.review.head_sha == p.head]
    if mergeable:
        return {"action": "wait", "why": f"#{mergeable[0].number} has an ok row for its head: the supervisor merges it",
                "pr": mergeable[0].number, "state": None}
    notes = []
    for p in sorted(ready, key=lambda x: x.number):
        if p.ci == "pending":
            return {"action": "wait", "why": f"#{p.number} is up to date and still being checked", "pr": p.number,
                    "state": None}
        if p.ci != "green":
            notes.append(f"#{p.number}: required checks {p.ci}: not carried over")
            continue
        same = same_change(p)
        if same is not True:
            notes.append(f"#{p.number}: the change {'differs from' if same is False else 'cannot be compared with'} "
                         f"the reviewed head {p.review.head_sha[:8] if p.review else '?'}: no carry-over")
            continue
        err = carry(p)
        if err:
            notes.append(f"#{p.number}: carry-over refused: {err}")
            continue
        return {"action": "carried", "why": "; ".join([*notes, f"#{p.number}: ok row carried to {p.head[:8]}"]),
                "pr": p.number, "state": None}
    behind = sorted((p for p in prs if p.merge_state == "BEHIND" and p.ok), key=lambda x: x.number)
    if not behind:
        return {"action": "none", "why": "; ".join(notes) or "no BEHIND PR with an ok merge row", "pr": None,
                "state": None}
    p = behind[0]
    err = update(p)
    if err:
        return {"action": "refused", "why": "; ".join([*notes, f"#{p.number}: update-branch refused: {err}"]),
                "pr": p.number, "state": None}
    return {"action": "updated", "why": "; ".join([*notes, f"#{p.number}: branch updated (one at a time)"]),
            "pr": p.number, "state": {"pr": p.number, "task_id": p.task_id}}


# --- with GitHub (the runner's step and the stand-alone tool share this) -----------------------------

PR_FIELDS = "number,headRefName,headRefOid,mergeStateStatus,statusCheckRollup"


def repo_protection(gh: Any, repo: str) -> tuple[str, list[str] | None]:
    """(default branch, required check names when the branch requires up-to-date branches, else None)."""
    try:
        branch = str(gh.json("api", f"repos/{repo}").get("default_branch") or "")
        return branch, strict_contexts(gh.json("api", f"repos/{repo}/branches/{branch}/protection")) if branch else None
    except (GhError, AttributeError):
        return "", None


def compare_files(gh: Any, repo: str, base: str, head: str) -> list[dict[str, Any]] | None:
    try:
        files = gh.json("api", f"repos/{repo}/compare/{base}...{head}").get("files")
    except (GhError, AttributeError):
        return None
    return files if isinstance(files, list) else None


def run_repo(gh: Any, repo: str, base: str, prs: Sequence[PrInfo], state: Mapping[str, Any] | None, *,
             append: Callable[[PrInfo, dict[str, Any]], str | None], now_iso: str, reviewer: str) -> dict[str, Any]:
    """:func:`step_repo` with GitHub: the change compared through the compare API, the update asked with
    ``gh pr update-branch`` (GitHub's merge commit, never a force push)."""
    def same(p: PrInfo) -> bool | None:
        if p.review is None:
            return None
        return diffs.same_change(compare_files(gh, repo, base, p.review.head_sha), compare_files(gh, repo, base, p.head))

    def update(p: PrInfo) -> str | None:
        rc, _, err = gh.call("pr", "update-branch", str(p.number), "-R", repo)
        return (err.strip()[:200] or f"exit {rc}") if rc else None

    return step_repo(prs, state, same_change=same, carry=lambda p: append(p, carry_row(p, now_iso, reviewer)),
                     update=update)


REVIEWER = "update-branch-carry-over"


def run_tool(gh: Any, repos: Sequence[str], run_dirs: Sequence[Path], auth: Any, now: dt.datetime, state_file: Path,
             log: Callable[[str], None], *, harness_src: str | Path | None = "auto",
             reviewer: str = REVIEWER) -> dict[str, Any]:
    """One pass over ``repos`` for the loop PRs of ``run_dirs`` (matched by the loop number of their branch).
    ``auth``: the owner's authorisation (:class:`agora_control.control_center.common.Authorisation`) or None for the
    runner's own step, which the supervisor plans under the run's configuration."""
    if auth is not None:
        auth.check(now)
    try:
        st = json.loads(state_file.read_text())
    except (OSError, ValueError):
        st = {}
    by_loop = {common.run_loop(Path(rd)): Path(rd) for rd in run_dirs}
    out: dict[str, Any] = {}
    for repo in repos:
        base, names = repo_protection(gh, repo)
        if names is None:
            log(f"{repo}: not a repository that requires up-to-date branches (or unreadable): nothing")
            continue
        try:
            raw = gh.json("pr", "list", "-R", repo, "--label", jl.PR_LABEL, "--state", "open", "--limit", "100",
                          "--json", PR_FIELDS)
        except GhError as exc:
            log(f"{repo}: {exc}")
            continue
        rows_by_run: dict[Path, dict[str, jl.MergeReview] | None] = {}
        infos = []
        for p in raw or []:
            task = common.task_of_branch(str(p.get("headRefName") or ""))
            if task is None or task[0] not in by_loop:
                continue
            rd, tid = by_loop[task[0]], task[1]
            if not (rd / "prs" / f"{tid}.json").exists():
                continue
            if rd not in rows_by_run:
                try:
                    rows_by_run[rd] = common.merge_reviews(rd)
                except jl.ReviewError as exc:
                    log(f"{repo}: {rd.name}: reviews_merge.jsonl refused ({exc}): its PRs are left alone")
                    rows_by_run[rd] = None
            rows = rows_by_run[rd]
            if rows is None:
                continue
            infos.append(PrInfo(int(p["number"]), tid, str(p.get("headRefOid") or ""), str(p.get("mergeStateStatus") or ""),
                                required_state(p.get("statusCheckRollup"), names), rows.get(tid), str(rd)))

        def append(p: PrInfo, row: dict[str, Any]) -> str | None:
            try:
                reviews.append_rows(p.run_dir, "merge", [json.dumps(row)], harness_src=harness_src)
            except reviews.RefusedRows as exc:
                return str(exc)[:300]
            return None

        res = run_repo(gh, repo, base, infos, st.get(repo), append=append, now_iso=jl.iso_utc(now), reviewer=reviewer)
        log(f"{repo}: {res['action']}: {res['why']}")
        if res["state"]:
            st[repo] = {**res["state"], "at": st.get(repo, {}).get("at") if res["action"] == "wait" else jl.iso_utc(now)}
        else:
            st.pop(repo, None)
        out[repo] = {k: res[k] for k in ("action", "why", "pr")}
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps(st, indent=1, sort_keys=True) + "\n")
    return out
