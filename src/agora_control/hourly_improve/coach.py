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

A contract (`agora_task:`) is merged only if it says `auto_merge_eligible: true`.  The marker is read from the YAML of the contract; with `false`, no marker or an unclear one, the coach verifies, says so, and the owner merges.
A repository marked review-only (by default AgoraSwarmHermes itself) or draft-only is coached but never merged.  One comment per head and verdict: no spam.
"""

from __future__ import annotations

import ast
import datetime as dt
import itertools
import json
import re
import shutil
import tempfile
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from pathlib import Path
from typing import Any

import yaml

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
CONTRACT = re.compile(r"""agora_task["']?\s*:""")
NOT_TRUE = re.compile(r"""auto_merge_eligible["']?\s*:(?!\s*true\b)""", re.IGNORECASE)
TEXT_SUFFIXES = (".md", ".rst", ".txt", ".tex", ".bib", ".cff")
LEAN_DECL = re.compile(
    r"[ \t]*(?:/-.*?-/[ \t]*)?(?:(?:open|set_option)\b.*?\bin[ \t]+)?(?:@\[[^\]]*\][ \t]*)*"
    r"(?:(?:private|protected|public|noncomputable|scoped|local|unsafe|partial|nonrec|meta)[ \t]+)*"
    r"(?:(?P<axiom>axiom)|theorem|lemma|example|def|abbrev|instance|structure|inductive|class|opaque)(?![\w.'-])[ \t]*(?![ \t\d])"
)
LEAN_TOKEN = re.compile(  # what tells a declaration from a sentence that starts with "theorem": a definition sign, a match arm, a typed binder or a tactic
    r":=|=>|\bwhere[ \t]*$|[({\[⦃][^(){}\[\]⦃⦄\n]*[ \t]:[ \t]|^[ \t]*(?:sorry|rfl|simp|exact|intro|omega|decide|linarith|norm_num)\b", re.MULTILINE
)
LEAN_AXIOM = re.compile(r"[^\s:({\[⦃]+\s*[:({\[⦃]")
LEAN_ALONE = re.compile(r"[ \t]*(?:sorry[ \t]*$|import[ \t]+(?:Mathlib|Lean|Init|Std|Batteries|Aesop)\b)")
LEAN_WINDOW = 40  # lines of one declaration that are read, up to the first blank one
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


def contract_allows_merge(body: str) -> bool:
    """The body holds one ``agora_task:`` mapping, and its own ``auto_merge_eligible`` is the YAML boolean ``true``, once.  Anything unclear is a no."""
    lines = body.replace("\r\n", "\n").split("\n")
    starts = [i for i, ln in enumerate(lines) if re.match(r"agora_task[ \t]*:[ \t]*(?:#.*)?$", ln)]
    if len(starts) != 1:
        return False
    block = [lines[starts[0]], *itertools.takewhile(lambda ln: not ln.strip() or ln[0] in " \t", lines[starts[0] + 1:])]
    fence = next((i for i, ln in enumerate(block) if ln.lstrip().startswith(("```", "~~~"))), len(block))
    try:
        root = yaml.compose("\n".join(block[:fence]), Loader=yaml.SafeLoader)
    except yaml.YAMLError:
        return False
    task = root.value[0][1] if isinstance(root, yaml.MappingNode) else None
    if not isinstance(task, yaml.MappingNode):
        return False
    values = [v for k, v in task.value if k.value == "auto_merge_eligible"]
    return len(values) == 1 and values[0].tag == "tag:yaml.org,2002:bool" and values[0].value.lower() == "true"


def owner_must_merge(view: dict[str, Any]) -> bool:
    """A contract without a clear ``auto_merge_eligible: true`` leaves the merge to the owner (DualScale-OptDL #49 and #53 were merged against it, 30 Dec 2026).

    The marker counts only inside the contract; one that is not ``true``, anywhere in the body, is enough to stop."""
    body = view.get("body") or ""
    return bool(NOT_TRUE.search(body)) or (bool(CONTRACT.search(body)) and not contract_allows_merge(body))


def git_path(text: str) -> str:
    """A path of a diff header, without the tab or the C-style quotes that git adds around unusual names."""
    text = text.rstrip("\t")
    if not (len(text) > 1 and text[0] == text[-1] == '"'):
        return text
    escaped = "".join(c if c.isascii() else "".join(f"\\{b:03o}" for b in c.encode()) for c in text)
    return ast.literal_eval("b" + escaped).decode("utf-8", "replace")


def reads_as_lean(lines: Sequence[str]) -> bool:
    for i, ln in enumerate(lines):
        if LEAN_ALONE.match(ln):
            return True
        if m := LEAN_DECL.match(ln):
            rest = "\n".join([ln[m.end():], *itertools.takewhile(str.strip, lines[i + 1:i + LEAN_WINDOW])])
            if LEAN_TOKEN.search(rest) or (m["axiom"] and LEAN_AXIOM.match(rest.lstrip())):
                return True
    return False


def lean_in_text(diff: str) -> set[str]:
    """Files that hold Lean under another suffix: a ``.lean`` file renamed, or a ``.txt`` file whose hunks show a declaration (DualScale-OptDL #49).

    The lines around a change and the hunk's heading count too, so an edit inside an old proof is seen when git shows the declaration it belongs to."""
    found: set[str] = set()
    path = renamed = ""
    hunk: list[str] | None = None

    def close() -> None:
        if hunk and path.lower().endswith(".txt") and reads_as_lean(hunk):
            found.add(path)

    for raw in diff.split("\n"):
        ln = raw.rstrip("\r")
        if ln.startswith("diff --git "):
            close()
            path, renamed, hunk = "", "", None
        elif ln.startswith("@@"):
            close()
            hunk = [ln.split("@@", 2)[-1].strip()]
        elif hunk is not None:
            if ln[:1] in ("+", " "):
                hunk.append(ln[1:])
        elif ln.startswith("rename from "):
            renamed = git_path(ln[len("rename from "):])
        elif ln.startswith("rename to "):
            target = git_path(ln[len("rename to "):])
            if renamed.lower().endswith(".lean") and not target.lower().endswith(".lean"):
                found.add(target)
        elif ln.startswith("+++ "):
            path = git_path(ln[len("+++ "):]).removeprefix("b/")
    close()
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
