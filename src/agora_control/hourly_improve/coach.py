"""The coach: verifies pull requests that other projects and sessions send to the owner's repositories, fixes what it safely can, merges the small ones, and sends the
large or structuring ones back with the rules to follow.

A pull request is handled when it asks for it: the label `agora:review`, or an `agora_task:` block in its body (the contract of the swarm).  Everything else is left
alone.  For each one, in this order:

* structuring paths (CI, deployment, dependencies and toolchains, agent rules, roadmap, licence, schemas) or more than the size limit: **no merge**; a comment asks to
  split it or to get the owner's word, and the label `agora:changes-requested` is set;
* a secret, a machine path, a home path or an e-mail address added to a public repository: no merge, a comment says where;
* a body that holds such a path in a public repository: the coach replaces it (the only text it edits);
* CI failed: no merge, a comment names the failing checks; CI running, or no CI yet within the grace period, or the cool-down: wait;
* behind its base: the coach asks GitHub to update the branch, then waits; conflicts: a comment;
* no CI at all after the grace period: Python changes must pass the sandboxed checks on the coach's own copy; a change of another kind cannot be verified and is not merged;
* otherwise it merges at the pinned head (`--match-head-commit`, squash if allowed, never `--admin`) and posts what it checked.

A contract (`agora_task:`) is merged only if it says `auto_merge_eligible: true`.  With `false`, no marker or an unclear one, the coach verifies, says so, and the owner merges.
A repository marked review-only (by default AgoraSwarmHermes itself) or draft-only is coached but never merged.  One comment per head and verdict: no spam.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import shutil
import tempfile
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from pathlib import Path
from typing import Any

from agora_control.hourly_improve.listener import _age_minutes, effective_ci, merge_method
from agora_control.hourly_improve.policy import Policy
from agora_control.hourly_improve.runner import Deps, public_text_problem, stop_reason
from agora_control.scrubber import scan_secrets

REVIEW_LABEL = "agora:review"
CHANGES_LABEL = "agora:changes-requested"
MAX_LINES, MAX_FILES = 400, 15  # counted on code files only: data, receipts and documentation do not make a pull request "large"
MAX_NEW_COMMENTS = 5  # per pass, so that the first pass over many pull requests is not a burst
CODE_SUFFIXES = frozenset({".py", ".pyi", ".rs", ".lean", ".ts", ".tsx", ".js", ".jsx", ".sh", ".c", ".h", ".cpp", ".hpp", ".go", ".java", ".kt", ".swift", ".jl", ".r", ".R", ".m", ".sql"})
STRUCTURAL = re.compile(
    r"(^\.github/|^\.gitlab-ci\.yml$|^deploy/|(^|/)third_party/|(^|/)ROADMAP\.md$|(^|/)(pyproject\.toml|setup\.(py|cfg)|requirements[^/]*\.txt|uv\.lock|poetry\.lock|"
    r"Cargo\.(toml|lock)|package(-lock)?\.json|lakefile\.(lean|toml)|lean-toolchain|lake-manifest\.json)$|(^|/)(Dockerfile|Makefile)$|(^|/)(AGENTS|CLAUDE|GEMINI)\.md$|"
    r"(^|/)LICEN[CS]E|\.sql$|(^|/)\.claude/|(^|/)\.agents/|(^|/)prereg/|(PREREG|AMENDMENT|PROTOCOL)[^/]*\.(md|json|tex|txt|ya?ml)$)",
    re.IGNORECASE,  # merging a pre-registration, a protocol or an amendment registers it: that is the owner's decision (HiveMind #1288, 28 Dec 2026)
)
MARKER = re.compile(r"^[ \t]*auto_merge_eligible:[ \t]*(.*?)[ \t\r]*(?:#.*)?$", re.MULTILINE)
TEXT_SUFFIXES = (".md", ".rst", ".txt", ".tex", ".bib", ".cff")
LEAN_PROOF = re.compile(r"^\+\s*(?:@\[[^\]]*\]\s*)?(?:(?:private|protected|noncomputable)\s+)*(?:theorem|lemma)\s+[^\s:({\[]+\s*[:({\[]")
VIEW = "number,title,state,isDraft,headRefOid,headRefName,baseRefName,createdAt,body,labels,statusCheckRollup,mergeable,mergeStateStatus,author,additions,deletions,files"
RULES = (
    "One concern per pull request, at most 400 changed lines of code in 15 code files; split anything larger (data, receipts and documentation do not count).",
    "CI, deployment, dependency, toolchain and agent-rule files, the roadmap, the licence, and any pre-registration, protocol or amendment change only with the owner's explicit word.",
    "No secret, machine path, home path or e-mail address in a public repository, in the code or in the text.",
    "A code change comes with a test, or says why none applies; CI must be green.",
    "The description says what the diff does, with its real counts; no claim that the checks do not support.",
)


def opted_in(view: dict[str, Any]) -> bool:
    labels = {lb.get("name") for lb in view.get("labels") or []}
    return REVIEW_LABEL in labels or "agora_task:" in (view.get("body") or "")


def owner_must_merge(view: dict[str, Any]) -> bool:
    """A contract without a clear ``auto_merge_eligible: true`` leaves the merge to the owner (DualScale-OptDL #49 and #53 were merged against it, 30 Dec 2026)."""
    body = view.get("body") or ""
    values = [v.strip().lower() for v in MARKER.findall(body)]
    return "agora_task:" in body and not (values and all(v == "true" for v in values))


def lean_in_text(diff: str) -> set[str]:
    """``.txt`` files that hold Lean proofs (added lines, or a ``.lean`` file renamed): code, whatever the suffix says (DualScale-OptDL #49)."""
    found: set[str] = set()
    path = renamed = ""
    in_hunk = False
    for ln in diff.splitlines():
        if ln.startswith("diff --git "):
            path = renamed = ""
            in_hunk = False
        elif ln.startswith("@@"):
            in_hunk = True
        elif not in_hunk and ln.startswith("rename from "):
            renamed = ln[len("rename from "):]
        elif not in_hunk and ln.startswith("rename to ") and renamed.endswith(".lean") and ln.endswith(".txt"):
            found.add(ln[len("rename to "):])
        elif not in_hunk and ln.startswith("+++ b/"):
            path = ln[len("+++ b/"):].rstrip("\t")
        elif in_hunk and path.endswith(".txt") and LEAN_PROOF.match(ln):
            found.add(path)
    return found


def assess(view: dict[str, Any], diff: str, *, public: bool, home: Path) -> dict[str, Any]:
    """What the coach sees without running anything: structuring files, size, secrets and private text."""
    files = [f.get("path", "") for f in view.get("files") or []]
    hidden = lean_in_text(diff)
    code = [f for f in view.get("files") or [] if Path(f.get("path", "")).suffix in CODE_SUFFIXES or f.get("path", "") in hidden]
    lines = sum(int(f.get("additions") or 0) + int(f.get("deletions") or 0) for f in code)
    structural = sorted(p for p in files if STRUCTURAL.search(p))
    added = [ln[1:] for ln in diff.splitlines() if ln.startswith("+") and not ln.startswith("+++")]
    secrets = sorted({h for ln in added for h in scan_secrets(ln)})
    leaks = sorted({p for ln in added if (p := public_text_problem(ln, home))}) if public else []
    body_leak = public_text_problem(view.get("body") or "", home) if public else None
    return {"files": files, "lines": lines, "code_files": len(code), "structural": structural, "large": lines > MAX_LINES or len(code) > MAX_FILES, "secrets": secrets,
            "leaks": leaks, "body_leak": body_leak, "lean_in_text": hidden}


def clean_body(body: str, home: Path) -> str:
    """The body with home and machine paths and e-mail addresses replaced by placeholders."""
    text = body.replace(str(home), "<home>")
    text = re.sub(r"/mnt/disks/[^\s`'\")]*", "<machine path>", text)
    text = re.sub(r"/home/[A-Za-z0-9_.-]+[^\s`'\")]*", "<home path>", text)
    return re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}", "<e-mail>", text)


def comment(verdict: str, reasons: Sequence[str]) -> str:
    rules = "\n".join(f"- {r}" for r in RULES)
    found = "\n".join(f"- {r}" for r in reasons)
    head = {"changes": "**Changes requested by the AgoraSwarmHermes coach.** This pull request is not merged as it is.",
            "merged": "**Verified and merged by the AgoraSwarmHermes coach.**",
            "owner_merges": "**Verified by the AgoraSwarmHermes coach.** The contract does not say `auto_merge_eligible: true`: the owner merges.",
            "review_only": "**Verified by the AgoraSwarmHermes coach.** This repository is review-only for the coach: the owner merges."}[verdict]
    return f"{head}\n\nWhat the coach found:\n{found}\n\nThe rules it applies:\n{rules}\n"


def decide(deps: Deps, policy: Policy, view: dict[str, Any], a: dict[str, Any], ci: str, now: dt.datetime) -> tuple[str, list[str]]:
    """(verdict, reasons) before any local check. Verdicts: changes, wait, update_branch, local_checks, merge."""
    if a["structural"]:
        return "changes", [f"structuring files need the owner's word: {', '.join(a['structural'][:8])}"]
    if a["large"]:
        return "changes", [f"too large to merge on checks alone: {a['lines']} changed lines of code in {a['code_files']} code files (limit {MAX_LINES} lines, {MAX_FILES} files): split it, or ask the owner"]
    if a["secrets"]:
        return "changes", [f"added lines match secret patterns: {', '.join(a['secrets'])}"]
    if a["leaks"]:
        return "changes", [f"added lines hold a {' and a '.join(a['leaks'])} in a public repository"]
    if ci == "failed":
        names = [c.get("name") or c.get("context") or "?" for c in view.get("statusCheckRollup") or [] if str(c.get("conclusion") or c.get("state") or "").upper() not in {"SUCCESS", "NEUTRAL", "SKIPPED", "", "PENDING"}]
        return "changes", [f"CI failed: {', '.join(sorted(set(names))[:8])}"]
    state = str(view.get("mergeStateStatus") or "").upper()
    if state == "DIRTY" or str(view.get("mergeable") or "").upper() == "CONFLICTING":
        return "changes", ["conflicts with the base branch: merge the base into the branch and resolve them"]
    if state == "BEHIND":
        return "update_branch", ["behind its base: the coach asks GitHub to update the branch"]
    age = _age_minutes(view["createdAt"], now)
    if ci == "pending":
        return "wait", ["CI is still running"]
    if ci == "none" and age < policy.no_ci_grace_minutes and not policy.ignore_ci:
        return "wait", ["no CI reported yet"]
    if age < policy.cooldown_minutes:
        return "wait", [f"cool-down: {policy.cooldown_minutes - age:.0f} more minutes"]
    if ci == "none":
        return "local_checks", ["GitHub CI not considered (owner's policy) or absent: the coach runs the checks on its own copy" if policy.ignore_ci else "no CI after the grace period: the coach runs the checks on its own copy"]
    return "merge", ["small, no structuring file, CI green"]


def local_checks(deps: Deps, nwo: str, view: dict[str, Any], files: Sequence[str], hidden: AbstractSet[str] = frozenset()) -> tuple[bool, list[str], list[dict[str, Any]]]:
    """For a repository without CI: Python changes must pass the wave's sandboxed checks; other code cannot be verified here."""
    W = deps.wave
    if hidden:
        return False, [f"Lean proofs in text files cannot be verified without CI: {', '.join(sorted(hidden)[:8])}"], []
    code = [f for f in files if not f.endswith(TEXT_SUFFIXES)]
    if not code:
        return True, ["documentation only"], []
    if any(not f.endswith(".py") for f in code):
        return False, ["a change that is neither Python nor documentation cannot be verified without CI"], []
    cache = W.RepoCache(deps.cache_dir, deps.remote_base, allow_local_remote=deps.allow_local_remote)
    base = view["baseRefName"]
    cache.ensure(nwo, base)
    clone = cache.clone_dir(nwo)
    head = view["headRefOid"]
    if W.run(["git", "fetch", "--quiet", "origin", f"+refs/heads/{view['headRefName']}:refs/remotes/origin/coach-{view['number']}"], cwd=clone, timeout=600).returncode != 0:
        return False, ["the branch cannot be fetched"], []
    merge_base = W.run(["git", "merge-base", f"origin/{base}", head], cwd=clone).stdout.strip()
    (deps.cache_dir / "sandbox").mkdir(parents=True, exist_ok=True)
    wt_base, wt_head = deps.cache_dir / "wt" / f"coach-{view['number']}-base", deps.cache_dir / "wt" / f"coach-{view['number']}-head"
    try:
        cache.add_worktree(nwo, merge_base, wt_base)
        cache.add_worktree(nwo, head, wt_head)
        sb = Path(tempfile.mkdtemp(prefix="coach-sb-", dir=str(deps.cache_dir / "sandbox")))
        try:
            W.run(["rsync", "-a", "--exclude", ".git", f"{wt_head}/", f"{sb / 'patched'}/"], check=True, timeout=900)
            W.run(["rsync", "-a", "--exclude", ".git", f"{wt_base}/", f"{sb / 'pristine'}/"], check=True, timeout=900)
            existing = [f for f in code if (sb / "patched" / f).exists()]
            checks = W.run_checks(sb / "pristine", sb / "patched", existing, cargo_target=deps.cache_dir / "cargo_target" / nwo.replace("/", "__"),
                                  deadline=deps.now().timestamp() + 900, use_unshare=deps.use_unshare)
        finally:
            shutil.rmtree(sb, ignore_errors=True)
    finally:
        for w in (wt_base, wt_head):
            if w.exists():
                cache.remove_worktree(nwo, w)
    ok, why = W.pr_eligible(checks, existing)
    return ok, [why], [{k: v for k, v in c.items() if k != "tail"} for c in checks]


def _search(deps: Deps, policy: Policy) -> list[dict[str, Any]]:
    seen: dict[tuple[str, int], dict[str, Any]] = {}
    for extra in (("--label", REVIEW_LABEL), ("agora_task in:body",)):
        rc, out, _ = deps.gh("search", "prs", *extra, "--owner", policy.owner, "--state", "open", "--limit", "100", "--json", "repository,number,isDraft")
        if rc == 0:
            for item in json.loads(out or "[]"):
                seen[(item["repository"]["nameWithOwner"], item["number"])] = item
    return list(seen.values())


def coach_once(deps: Deps, policy: Policy, *, dry_run: bool = False, max_merges_per_day: int = 12) -> dict[str, Any]:
    now = deps.now()
    out: dict[str, Any] = {"started": now.isoformat(timespec="seconds"), "decisions": []}
    why = stop_reason(deps)
    if why:
        out["skipped"] = why
        return out
    ledger = deps.ledger
    comments = 0
    for item in _search(deps, policy):
        nwo, number = item["repository"]["nameWithOwner"], item["number"]
        d: dict[str, Any] = {"repo": nwo, "number": number, "verdict": "ignored", "reasons": []}
        out["decisions"].append(d)
        if item.get("isDraft"):
            d["reasons"] = ["draft: waiting for the author"]
            continue
        if ledger.pr_record(nwo, number):
            d["reasons"] = ["made by the hourly loop: the listener handles it"]
            continue
        rc, raw, err = deps.gh("pr", "view", str(number), "-R", nwo, "--json", VIEW)
        rc2, diff, _ = deps.gh("pr", "diff", str(number), "-R", nwo)
        rc3, meta, _ = deps.gh("repo", "view", nwo, "--json", "isPrivate")
        if rc != 0 or rc2 != 0:
            d.update(verdict="error", reasons=[f"gh failed: {err.strip()[:120]}"])
            continue
        view = json.loads(raw)
        if view.get("state") != "OPEN" or not opted_in(view):
            d["reasons"] = ["not open, or not asking for review"]
            continue
        info = json.loads(meta or "{}") if rc3 == 0 else {}
        public = not (isinstance(info, dict) and info.get("isPrivate"))  # unknown is treated as public, the stricter case
        a = assess(view, diff, public=public, home=deps.home)
        ci = effective_ci(deps, nwo, view.get("statusCheckRollup") or [], ignore=policy.ignore_ci)
        if a["body_leak"] and not dry_run:
            deps.gh("pr", "edit", str(number), "-R", nwo, "--body", clean_body(view.get("body") or "", deps.home))
            d["fixed"] = [f"a {a['body_leak']} removed from the description"]
        verdict, reasons = decide(deps, policy, view, a, ci, now)
        checks: list[dict[str, Any]] = []
        if verdict == "update_branch" and not dry_run:
            deps.gh("pr", "update-branch", str(number), "-R", nwo)
            d.setdefault("fixed", []).append("asked GitHub to update the branch with its base")
        if verdict == "local_checks":
            ok, why_local, checks = local_checks(deps, nwo, view, a["files"], a["lean_in_text"])
            verdict, reasons = ("merge", reasons + why_local) if ok else ("changes", why_local)
        if verdict == "merge" and (nwo in policy.review_only_repos or nwo in policy.draft_only_repos):
            verdict = "review_only"
        if verdict == "merge" and owner_must_merge(view):
            verdict = "owner_merges"
        if verdict == "merge" and len(ledger.since("coach_merge", now, 24)) >= max_merges_per_day:
            verdict, reasons = "wait", [f"daily cap of {max_merges_per_day} coach merges reached"]
        d.update(verdict=verdict, reasons=reasons, ci=ci, size={"code_lines": a["lines"], "code_files": a["code_files"], "files": len(a["files"])})
        previous = [r for r in ledger.rows("coach") if r["repo"] == nwo and r["number"] == number]
        changed = not previous or (previous[-1]["verdict"], previous[-1]["head"]) != (verdict, view["headRefOid"])
        if changed and not dry_run:  # a dry run writes nothing: the live pass must still see this pull request as new
            ledger.append("coach", now, repo=nwo, number=number, head=view["headRefOid"], verdict=verdict, reasons=reasons, ci=ci, checks=checks, title=view.get("title", ""))
            deps.memory("agora_coach", f"{nwo}#{number}", {"verdict": verdict, "reasons": reasons, "ci": ci, "head": view["headRefOid"][:12], "title": view.get("title", "")})
        if dry_run:
            continue
        if verdict in ("changes", "review_only", "owner_merges") and changed and comments >= MAX_NEW_COMMENTS:
            d["deferred"] = "comment cap of this pass reached: the comment comes at a later pass"
            ledger.append("coach", now, repo=nwo, number=number, head="deferred", verdict="deferred", reasons=[], ci=ci, checks=[], title=view.get("title", ""))
            continue
        if verdict in ("changes", "review_only", "owner_merges") and changed:
            comments += 1
            deps.gh("pr", "comment", str(number), "-R", nwo, "--body", comment(verdict, reasons))
            if verdict == "changes":
                deps.gh("label", "create", CHANGES_LABEL, "-R", nwo, "--color", "d93f0b", "--description", "The AgoraSwarmHermes coach asks for changes")
                deps.gh("pr", "edit", str(number), "-R", nwo, "--add-label", CHANGES_LABEL)
        if verdict == "merge":
            method = merge_method(deps, nwo)
            rc, _, err = deps.gh("pr", "merge", str(number), "-R", nwo, method, "--match-head-commit", view["headRefOid"]) if method else (1, "", "no allowed method")
            d["merged"] = rc == 0
            if rc == 0:
                deps.gh("pr", "comment", str(number), "-R", nwo, "--body", comment("merged", reasons))
                ledger.append("coach_merge", now, repo=nwo, number=number, head=view["headRefOid"], method=method)
                deps.memory("agora_coach", f"{nwo}#{number}", {"merged": True, "head": view["headRefOid"][:12], "method": method})
            else:
                d["why"] = err.strip()[:200]
    return out
