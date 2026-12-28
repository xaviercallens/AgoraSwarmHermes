"""One run of the hourly loop: pick a repository, find one linter finding, let the junior write the edit, check it, open a draft PR.

The model only writes the edit.  The finding comes from ruff, the gates are fixed, and the title and body of the pull request are generated here from
the finding and the diff (`pr_text`).  Everything is recorded in the ledger.  The loop never merges: the listener does, after verifying on its own.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import importlib.util
import json
import os
import shutil
import tempfile
import time
import traceback
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agora_control import ow_autonomy as ow
from agora_control.hourly_improve import findings as fnd
from agora_control.hourly_improve import stm
from agora_control.hourly_improve.ledger import Ledger
from agora_control.hourly_improve.policy import Policy
from agora_control.scrubber import scrub_text

LABEL = "agora:hourly-improve"
HOLDER = "hourly-improve"
VRAM_FLOOR_MIB = 4300
WAVE_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "run_ow_autonomy_wave.py"
BOT_EMAIL = "ow-autonomy-hourly@users.noreply.github.com"


def load_wave() -> Any:
    """The wave script as a module: its clone cache, GPU lease, sandbox and checks are reused as they are."""
    spec = importlib.util.spec_from_file_location("ow_wave_script", WAVE_SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@dataclass
class Deps:
    wave: Any
    gh: Callable[..., tuple[int, str, str]]
    ruff: fnd.RuffRunner
    client_factory: Callable[[Policy, Path], Any]
    now: Callable[[], dt.datetime]
    state_dir: Path
    cache_dir: Path
    home: Path = field(default_factory=Path.home)
    remote_base: str = "https://github.com"
    allow_local_remote: bool = False
    use_unshare: bool = True
    dry_run: bool = False
    ruff_version: str = "?"
    env: dict[str, str] = field(default_factory=lambda: dict(os.environ))
    memory: Callable[[str, str, dict[str, Any]], bool] = stm.record  # the short-term memory (Redis stream) the night dream reads

    @property
    def ledger(self) -> Ledger:
        return Ledger(self.state_dir)


def stop_reason(deps: Deps) -> str | None:
    """Reasons to do nothing at all: the kill switches and a provider key in the environment."""
    if (deps.state_dir / "STOP").exists():
        return "STOP file in the state directory"
    for name in ("PAUSE", "NO_AUTONOMY"):
        if (deps.home / "ops" / name).exists():
            return f"~/ops/{name} present"
    keys = ow.frontier_keys_present(deps.env)
    if keys:
        return f"provider credential variable present in the environment: {keys[0]}"
    return None


def open_hourly_prs(deps: Deps, policy: Policy) -> list[dict[str, Any]]:
    rc, out, err = deps.gh("search", "prs", "--owner", policy.owner, "--label", LABEL, "--state", "open", "--limit", "100",
                           "--json", "repository,number,url,isDraft,createdAt")
    if rc != 0:
        raise RuntimeError(f"gh search prs failed: {err.strip()[:200]}")
    import json

    return json.loads(out or "[]")


def candidate_repos(repos: Sequence[dict[str, Any]], policy: Policy, ledger: Ledger, open_prs: Sequence[dict[str, Any]], now: dt.datetime) -> list[dict[str, Any]]:
    """The most recently pushed repositories that are allowed, with no open hourly PR and under their daily cap, least recently tried first."""
    recent = ow.select_recent_repos(list(repos), policy.recent_repos)
    busy = {p["repository"]["nameWithOwner"] if isinstance(p.get("repository"), dict) else p.get("repository") for p in open_prs}
    last = ledger.last_attempt()
    day = ledger.since("attempt", now, 24)
    out = []
    for r in recent:
        nwo = r.get("nameWithOwner") or f"{policy.owner}/{r['name']}"
        r = {**r, "nameWithOwner": nwo}
        if nwo in policy.excluded_repos or nwo in busy or not (r.get("defaultBranchRef") or {}).get("name") or (policy.public_only and r.get("isPrivate")):
            continue
        if sum(1 for a in day if a["repo"] == nwo and a.get("outcome") == "draft_pr_opened") >= policy.max_prs_per_repo_per_day:
            continue
        out.append(r)
    out.sort(key=lambda r: last.get(r["nameWithOwner"], ""))
    return out


def pr_text(repo: str, f: fnd.Finding, stats: ow.DiffStats, diff: str, checks: Sequence[dict[str, Any]], *, model: str, digest: str,
            prompt_sha: str, ruff_version: str, attempt_id: str, base_sha: str) -> tuple[str, str]:
    """Title and body written from the linter's finding and the diff.  Nothing the model wrote is quoted."""
    title = f"Fix {f.code} in {f.file}: {f.message}"[:120]
    shown = "\n".join(diff.splitlines()[:60])
    rows = "\n".join(f"| `{c['name']}` | {c['status']} | {str(c.get('detail', ''))[:100].replace('|', '/')} |" for c in checks) or "| (none) | not_run | |"
    body = (
        f"> **Written by an open-weight model ({model}) from a linter finding; this text is generated from the finding and the diff, not by the model.**\n"
        "> The listener of AgoraSwarmHermes re-verifies this pull request on its own before any merge. Draft until then.\n\n"
        f"## Finding\n`ruff {ruff_version}` reports **{f.code}** at `{f.file}:{f.line}`: {f.message}\n\n"
        f"## Change\n{len(stats.files)} file, +{stats.added} / -{stats.removed} lines.\n\n```diff\n{shown}\n```\n\n"
        "## Checks run before this pull request was opened\n| check | status | detail |\n|---|---|---|\n" + rows + "\n\n"
        f"## Provenance\n- Model `{model}` (Ollama digest `{digest}`), local, loopback only; no frontier model was called.\n"
        f"- Base commit `{base_sha[:12]}`; prompt SHA-256 `{prompt_sha[:16]}`; attempt `{attempt_id}`.\n"
        "- Rule set: only linter rules whose safe fix cannot change what the program does.\n"
    )
    return ow.neutralize_mentions(title), ow.neutralize_mentions(body)


def public_text_problem(text: str, home: Path) -> str | None:
    """A machine path, the home directory or an e-mail address in text that will be public."""
    import re

    for pat, what in ((str(home), "home path"), (r"/mnt/disks/", "machine path"), (r"/home/[A-Za-z0-9_.-]+", "home path"),
                      (r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}", "e-mail address")):
        if pat and (re.search(pat, text) if pat.startswith(("/", "[")) else pat in text):
            return what
    return None


def _git(deps: Deps, args: list[str], cwd: Path, *, check: bool = False, timeout: float = 300) -> Any:
    return deps.wave.run(["git", *args], cwd=cwd, timeout=timeout, check=check)


def _reset(deps: Deps, wt: Path, sha: str) -> None:
    _git(deps, ["reset", "--hard", "--quiet", sha], wt)
    _git(deps, ["clean", "-fdq"], wt)


def _evaluate(deps: Deps, policy: Policy, wt: Path, sha: str, nwo: str, f: fnd.Finding, answer: str, base_all: int | None, base_sel: int,
              deadline: float) -> dict[str, Any]:
    """Apply one answer to the worktree and run every gate. Returns {ok, reason, diff, stats, checks}."""
    W = deps.wave
    _reset(deps, wt, sha)
    res: dict[str, Any] = {"ok": False, "reason": "", "diff": "", "stats": None, "checks": []}
    try:
        proposal = ow.parse_proposal(answer)
        if {e.path for e in proposal.edits} != {f.file}:
            res["reason"] = "the answer edits a file other than the one the linter named"
            return res
        new = ow.apply_edits(wt, proposal)
        for rel, content in new.items():
            (wt / rel).write_text(content, encoding="utf-8")
        _git(deps, ["add", "--", *new], wt, check=True)
        diff = _git(deps, ["diff", "--cached", "--no-color", "--no-ext-diff"], wt).stdout
        stats = ow.validate_diff(diff, max_lines=policy.max_changed_lines, max_files=1)
    except (ow.PolicyViolation, UnicodeDecodeError, RuntimeError, OSError) as exc:
        res["reason"] = f"{type(exc).__name__}: {exc}"[:300]
        return res
    res.update(diff=diff, stats=stats)
    after = fnd.scan(deps.ruff, wt, policy.rules, paths=[f.file])
    if not fnd.target_gone(f, after):
        res["reason"] = "the linter still reports the finding"
        return res
    if len(after) >= base_sel:
        res["reason"] = "the number of findings of the allowed rules in the file did not go down"
        return res
    all_after = fnd.count_all(deps.ruff, wt, [f.file])
    if base_all is None or all_after is None or all_after >= base_all:  # the edit removes the target and adds nothing: the total must go down
        res["reason"] = "the repository's own ruff findings in the file did not go down, or ruff failed"
        return res
    sb = Path(tempfile.mkdtemp(prefix="hourly-sb-", dir=str(deps.cache_dir / "sandbox")))
    try:
        pristine, patched = sb / "pristine", sb / "patched"
        W.run(["rsync", "-a", "--exclude", ".git", f"{wt}/", f"{patched}/"], check=True, timeout=900)
        pristine.mkdir()
        W.run(["bash", "-c", f"git -C '{wt}' archive {sha} | tar -x -C '{pristine}'"], check=True, timeout=900)
        checks = W.run_checks(pristine, patched, stats.files, cargo_target=deps.cache_dir / "cargo_target" / nwo.replace("/", "__"),
                              deadline=deadline, use_unshare=deps.use_unshare)
    finally:
        shutil.rmtree(sb, ignore_errors=True)
    res["checks"] = [{k: v for k, v in c.items() if k != "tail"} for c in checks]
    ok, why = W.pr_eligible(checks, stats.files)
    res.update(ok=ok, reason="" if ok else why)
    return res


def _open_pr(deps: Deps, policy: Policy, wt: Path, nwo: str, base: str, sha: str, f: fnd.Finding, best: dict[str, Any], rec: dict[str, Any]) -> None:
    now = deps.now()
    diff, stats = best["diff"], best["stats"]
    title, body = pr_text(nwo, f, stats, diff, best["checks"], model=policy.model, digest=rec["model_digest"], prompt_sha=rec["prompt_sha256"],
                          ruff_version=deps.ruff_version, attempt_id=rec["attempt_id"], base_sha=sha)
    body = scrub_text(body).scrubbed_text
    for text, what in ((title, "title"), (body, "body"), (diff, "diff")):
        problem = public_text_problem(text, deps.home)
        if problem:
            rec.update(outcome="public_text_refused", reason=f"{what} holds a {problem}")
            return
    again = _git(deps, ["diff", "--cached", "--no-color", "--no-ext-diff"], wt).stdout
    if again != diff:
        rec.update(outcome="integrity_error", reason="the index changed after validation")
        return
    branch = ow.check_branch_name(f"auto/ow-{now:%Y%m%d}-{now.hour * 10 + now.minute // 6}")
    rec["branch"] = branch
    name = f"ow-autonomy-hourly ({policy.model})"
    msg = f"{title}\n\nWritten by an open-weight model ({policy.model}) from a ruff finding; generated text. Attempt {rec['attempt_id']}.\n"
    _git(deps, ["-c", "core.hooksPath=/dev/null", "-c", f"user.name={name}", "-c", f"user.email={BOT_EMAIL}", "commit", "-q", "--no-verify", "-m", msg],
         wt, check=True)
    rec["head_sha"] = _git(deps, ["rev-parse", "HEAD"], wt).stdout.strip()
    if deps.dry_run:
        rec.update(outcome="dry_run_committed", reason="--dry-run: nothing was pushed", title=title, diff={"files": stats.files, "added": stats.added, "removed": stats.removed})
        return
    remote = deps.wave.RepoCache(deps.cache_dir, deps.remote_base, allow_local_remote=deps.allow_local_remote).remote_url(nwo)
    exists = _git(deps, ["ls-remote", "--heads", remote, branch], wt, timeout=120)
    if exists.returncode != 0 or exists.stdout.strip():
        rec.update(outcome="push_refused", reason="the remote branch exists or ls-remote failed")
        return
    push = _git(deps, ["-c", "core.hooksPath=/dev/null", "push", "--no-verify", remote, f"HEAD:refs/heads/{branch}"], wt, timeout=300)
    if push.returncode != 0:
        rec.update(outcome="push_failed", reason=push.stderr[-300:])
        return
    for label, colour, desc in ((ow.PR_LABEL, "5319e7", "Authored by a local open-weight model (unreviewed)"), (LABEL, "0e8a16", "Hourly improvement loop: verified and merged by the AgoraSwarmHermes listener")):
        deps.gh("label", "create", label, "-R", nwo, "--color", colour, "--description", desc)
    body_file = deps.state_dir / "runs" / rec["run_id"] / "pr_body.md"
    body_file.parent.mkdir(parents=True, exist_ok=True)
    body_file.write_text(body, encoding="utf-8")
    rc, out, err = deps.gh("pr", "create", "-R", nwo, "--draft", "--base", base, "--head", branch, "--title", title, "--body-file", str(body_file),
                           "--label", ow.PR_LABEL, "--label", LABEL)
    if rc != 0:
        rec.update(outcome="pr_create_failed", reason=err[-300:])
        return
    url = out.strip().splitlines()[-1]
    rec.update(outcome="draft_pr_opened", pr_url=url, pr_number=int(url.rstrip("/").rsplit("/", 1)[-1]), title=title,
               body_sha256=hashlib.sha256(body.encode()).hexdigest(), diff_sha256=hashlib.sha256(diff.encode()).hexdigest(),
               diff={"files": stats.files, "added": stats.added, "removed": stats.removed})


def attempt_repo(deps: Deps, policy: Policy, repo: dict[str, Any], run_id: str, seq: int, deadline: float) -> dict[str, Any]:
    W, ledger = deps.wave, deps.ledger
    nwo, base = repo["nameWithOwner"], repo["defaultBranchRef"]["name"]
    attempt_id = f"{run_id}-{seq}"
    rec: dict[str, Any] = {"run_id": run_id, "attempt_id": attempt_id, "repo": nwo, "base_branch": base, "model": policy.model, "finding": None,
                           "outcome": "error", "reason": ""}
    cache = W.RepoCache(deps.cache_dir, deps.remote_base, allow_local_remote=deps.allow_local_remote)
    wt = deps.cache_dir / "wt" / f"hourly-{attempt_id}"
    (deps.cache_dir / "sandbox").mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    lease = None
    client = None
    try:
        sha = cache.ensure(nwo, base)
        rec["base_sha"] = sha
        cache.add_worktree(nwo, sha, wt)
        if (wt / "SHA256SUMS").exists():
            rec.update(outcome="no_finding", reason="the repository pins every file by hash (SHA256SUMS): an edit would break its own check")
            return rec
        found = fnd.scan(deps.ruff, wt, policy.rules)
        blocked = {file for repo_, file in ledger.failed_files(deps.now()) if repo_ == nwo}
        f = fnd.choose(found, policy.rules, ledger.tried(), blocked_files=blocked)
        if f is None:
            rec.update(outcome="no_finding", reason="no untried finding of the allowed rules with a safe fix (files where the junior failed twice this week are skipped)")
            return rec
        rec["finding"] = {"key": f.key, "file": f.file, "line": f.line, "code": f.code, "message": f.message}
        base_sel = sum(1 for x in found if x.file == f.file)
        base_all = fnd.count_all(deps.ruff, wt, [f.file])
        text = fnd.excerpt(wt, f)
        user = fnd.prompt(nwo, f, text, deps.ruff_version)
        rec["prompt_sha256"] = ow.prompt_hash(fnd.SYSTEM, user)
        lease = W.Lease(HOLDER)
        if not lease.acquire(1800, 600, f"hourly improve {attempt_id}"):
            rec.update(outcome="gpu_busy", reason="the GPU lease is held by another job")
            return rec
        resident = [m for m in W.loaded_models(policy.ollama_url) if m != policy.model]
        if resident:
            rec.update(outcome="other_model_resident", reason=f"another Ollama model is loaded ({resident[0]}); it is never evicted")
            return rec
        rec["model_digest"] = W.model_digest(policy.ollama_url, policy.model)
        client = deps.client_factory(policy, deps.state_dir / "requests.jsonl")
        best: dict[str, Any] | None = None
        draws: list[dict[str, Any]] = []
        answers: list[str] = []
        for k in range(policy.draws):
            if deps.now().timestamp() > deadline:
                break
            r = client.chat(fnd.SYSTEM, user, timeout_s=300, temperature=0.2 if k == 0 else 0.6, seed=20261228 + k, num_predict=768, tag=f"{attempt_id}:{k}",
                            think=False if "qwen3" in policy.model else None)
            if k == 0 and W.nvidia_free_mib() < VRAM_FLOOR_MIB:
                rec.update(outcome="vram_floor", reason=f"free VRAM under {VRAM_FLOOR_MIB} MiB with the model loaded")
                return rec
            answers.append(r.text)
            ev = _evaluate(deps, policy, wt, sha, nwo, f, r.text, base_all, base_sel, deadline)
            draws.append({"draw": k, "ok": ev["ok"], "reason": ev["reason"], "seconds": r.seconds})
            if ev["ok"] and best is None:
                best = ev
                rec["agreed"] = None
            elif ev["ok"] and best is not None:
                rec["agreed"] = ev["diff"] == best["diff"]
        rec["draws"] = draws
        run_dir = deps.state_dir / "runs" / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / f"{attempt_id}-answers.txt").write_text("\n\n=====\n\n".join(answers), encoding="utf-8")
        (run_dir / f"{attempt_id}-prompt.json").write_text(json.dumps({"system": fnd.SYSTEM, "user": user, "answers": answers}, ensure_ascii=False), encoding="utf-8")
        if best is None:
            rec.update(outcome="junior_failed", reason="; ".join(d["reason"] for d in draws if d["reason"])[:400] or "no answer")
            return rec
        # the worktree must hold the chosen draw: replay it, then open the PR from the validated index
        winner = next(i for i, d in enumerate(draws) if d["ok"])
        _evaluate_replay(deps, policy, wt, sha, f, answers[winner])
        _open_pr(deps, policy, wt, nwo, base, sha, f, best, rec)
        return rec
    except ow.NonLocalEndpointError:
        raise
    except Exception as exc:  # noqa: BLE001 - every failure becomes a ledger row
        rec.update(outcome="error", reason=f"{type(exc).__name__}: {exc}"[:400], traceback=traceback.format_exc()[-1500:])
        return rec
    finally:
        if client is not None:
            try:
                client.unload()
            except Exception:  # noqa: BLE001 - the lease stays held below if the model could not be unloaded
                rec["unload_failed"] = True
        if lease is not None and not rec.get("unload_failed"):
            lease.release()
        rec["seconds"] = round(time.time() - t0, 1)
        if wt.exists():
            cache.remove_worktree(nwo, wt)
        if deps.dry_run:
            rec["dry_run"] = True
        ledger.append("attempt", deps.now(), **rec)
        if not deps.dry_run:
            deps.memory("agora_hourly_improve", rec["attempt_id"], {k: rec.get(k) for k in ("repo", "outcome", "reason", "finding", "pr_url", "draws", "model")})


def _evaluate_replay(deps: Deps, policy: Policy, wt: Path, sha: str, f: fnd.Finding, answer: str) -> None:
    """Put the chosen draw back in the worktree and the index (the gates already passed on it)."""
    _reset(deps, wt, sha)
    proposal = ow.parse_proposal(answer)
    for rel, content in ow.apply_edits(wt, proposal).items():
        (wt / rel).write_text(content, encoding="utf-8")
        _git(deps, ["add", "--", rel], wt, check=True)


def run_once(deps: Deps, policy: Policy, repos_json: Sequence[dict[str, Any]] | None = None, *, max_minutes: float = 40.0) -> dict[str, Any]:
    """One hourly run. Returns a summary; every attempt is in the ledger."""
    now = deps.now()
    run_id = f"{now:%Y%m%dT%H%M%S}"
    summary: dict[str, Any] = {"run_id": run_id, "started": now.isoformat(timespec="seconds"), "outcome": "skipped", "attempts": []}
    why = stop_reason(deps)
    if why:
        summary["reason"] = why
        return _finish(deps, summary)
    start, end = policy.dream_hours_utc
    if start <= now.hour < end:
        summary["reason"] = f"dream window {start:02d}:00-{end:02d}:00 UTC: the T4 is kept for the night retraining"
        return _finish(deps, summary)
    ledger = deps.ledger
    if len(ledger.since("attempt", now, 24, outcome="draft_pr_opened")) >= policy.max_prs_per_day:
        summary["reason"] = f"daily cap of {policy.max_prs_per_day} pull requests reached"
        return _finish(deps, summary)
    open_prs = open_hourly_prs(deps, policy)
    if len(open_prs) >= policy.max_open_prs:
        summary["reason"] = f"{len(open_prs)} hourly pull requests are still open (cap {policy.max_open_prs}): the listener has not merged them yet"
        return _finish(deps, summary)
    if repos_json is None:
        rc, out, err = deps.gh("repo", "list", policy.owner, "--limit", "100", "--json", "name,nameWithOwner,isArchived,isFork,pushedAt,defaultBranchRef,isPrivate")
        if rc != 0:
            summary["reason"] = f"gh repo list failed: {err.strip()[:200]}"
            return _finish(deps, summary)
        import json

        repos_json = json.loads(out or "[]")
    cands = candidate_repos(repos_json, policy, ledger, open_prs, now)
    summary["candidates"] = [c["nameWithOwner"] for c in cands]
    deadline = now.timestamp() + max_minutes * 60
    for seq, repo in enumerate(cands[: policy.max_repos_per_run], 1):
        rec = attempt_repo(deps, policy, repo, run_id, seq, deadline)
        summary["attempts"].append({k: rec.get(k) for k in ("repo", "outcome", "reason", "pr_url")})
        if rec["outcome"] in ("draft_pr_opened", "dry_run_committed", "gpu_busy", "other_model_resident", "vram_floor"):
            break
    summary["outcome"] = "done"
    return _finish(deps, summary)


def _finish(deps: Deps, summary: dict[str, Any]) -> dict[str, Any]:
    import json

    deps.state_dir.mkdir(parents=True, exist_ok=True)
    summary["finished"] = deps.now().isoformat(timespec="seconds")
    (deps.state_dir / "last_run.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    return summary
