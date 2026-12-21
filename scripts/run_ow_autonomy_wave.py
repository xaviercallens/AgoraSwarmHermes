#!/usr/bin/env python3
"""Open-weight autonomy night wave (deterministic wrapper around a local model).

Subcommands
-----------
freeze  Freeze the 5 most recently pushed repositories into ``manifest.json``.
wave    Run one wave: lease the T4, load one local Ollama model, and for each frozen
        repository let the model pick files and propose one small change as
        SEARCH/REPLACE blocks.  This script (never the model) computes the diff,
        checks it against the fixed policy, runs the repository's checks in a
        network-less sandbox, and only then commits on ``auto/ow-<night>-<n>``,
        pushes (never force, never main) and opens a DRAFT PR labelled
        ``open-weight-autonomy``.  Every attempt writes a receipt.

The model never gets a shell, git or gh: it only returns text.  No frontier model
is ever called: the only model client is ``LocalOllamaClient`` (loopback only).

Design and rules: ``docs/ow_autonomy/README.md``.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent / "src"))

from agora_control import ow_autonomy as ow  # noqa: E402
from agora_control.scrubber import scrub_text  # noqa: E402

DISK2 = Path("/mnt/disks/disk-socrateai-local-1")
LEASE_DIR = DISK2 / "gpu_lease"
DEFAULT_CACHE = DISK2 / "agora_control" / "cache" / "ow_autonomy"
PAUSE_FILE = Path.home() / "ops" / "PAUSE"
HOLDER = "ow-autonomy"
VRAM_HEADROOM_MIB = 4300
DEFAULT_MODELS = {1: "qwen2.5-coder:7b-instruct", 2: "callensxavier/jepa-x-swarm:v2",
                  3: "qwen2.5-coder:7b-instruct"}
TEST_PYTHON = Path.home() / "venv" / "bin" / "python"
PARSE_PYTHON = DISK2 / "agora_control" / "repo" / ".venv" / "bin" / "python"
MAX_ATTEMPTS_PER_REPO_PER_NIGHT = 6  # 2 per repo per wave x 3 waves
MAX_ATTEMPTS_PER_REPO_PER_WAVE = 2
WAVE_PR_BUDGET = {1: 4, 2: 3, 3: 3}  # sums to the 10-per-night cap; keeps waves 2-3 alive
README_CHARS = 4000
FILE_CHARS = 9000
TOTAL_FILE_CHARS = 16000  # keeps the proposal prompt near 8k tokens (num_ctx 12288)
TREE_LINES = 150
TEXT_SUFFIXES = {".py", ".pyi", ".rs", ".lean", ".md", ".rst", ".txt", ".toml", ".yaml", ".yml",
                 ".json", ".sh", ".cfg", ".ini", ".js", ".ts", ".c", ".h", ".cpp", ".hpp", ".go",
                 ".java", ".tex", ".bib", ".html", ".css", ".jl", ".r", ".R", ".m", ".cff"}
DOC_SUFFIXES = {".md", ".rst", ".txt", ".tex", ".bib", ".cff"}


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso(t: dt.datetime | None = None) -> str:
    return (t or utcnow()).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(msg: str) -> None:
    print(f"[{iso()}] {msg}", flush=True)


def run(cmd: list[str], *, cwd: Path | None = None, timeout: float = 300, env: dict | None = None,
        check: bool = False) -> subprocess.CompletedProcess:
    """Run a trusted wrapper command (git/gh/nvidia-smi); never used for model output."""
    cp = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env)
    if check and cp.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd[:4])}... rc={cp.returncode}: {cp.stderr[-800:]}")
    return cp


# --------------------------------------------------------------------------- freeze

def cmd_freeze(args: argparse.Namespace) -> int:
    out = Path(args.out)
    if out.exists() and not args.force:
        log(f"manifest already frozen at {out}; not overwriting")
        return 0
    if args.snapshot:
        raw = json.loads(Path(args.snapshot).read_text())
        source = f"snapshot:{args.snapshot}"
    else:
        cp = run(["gh", "repo", "list", args.owner, "--limit", "300", "--json",
                  "name,nameWithOwner,pushedAt,isArchived,isFork,defaultBranchRef,primaryLanguage"],
                 check=True)
        raw = json.loads(cp.stdout)
        source = "gh repo list (live)"
    chosen = ow.select_recent_repos(raw, args.n)
    manifest = {
        "frozen_at": iso(), "source": source, "owner": args.owner, "n": args.n,
        "rule": "most recently pushed, excluding archived and forks",
        "repos": [{"name_with_owner": r["nameWithOwner"], "pushed_at": r["pushedAt"],
                   "default_branch": (r.get("defaultBranchRef") or {}).get("name") or "main",
                   "language": (r.get("primaryLanguage") or {}).get("name")} for r in chosen],
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest, indent=1))
    log(f"froze {len(chosen)} repos -> {out}")
    for r in manifest["repos"]:
        log(f"  {r['pushed_at']} {r['name_with_owner']} ({r['default_branch']})")
    return 0


# --------------------------------------------------------------------------- GPU guards

def nvidia_free_mib() -> int:
    cp = run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"], check=True)
    return int(cp.stdout.strip().splitlines()[0])


def ollama_get(base_url: str, path: str) -> dict:
    import urllib.request
    url = ow.assert_local_base_url(base_url) + path
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=30) as resp:  # noqa: S310 (loopback, checked)
        return json.loads(resp.read().decode())


def model_digest(base_url: str, model: str) -> str:
    for m in ollama_get(base_url, "/api/tags").get("models", []):
        if m.get("name") == model or m.get("model") == model:
            return str(m.get("digest", ""))[:12]
    raise RuntimeError(f"model {model!r} not present in local Ollama")


def loaded_models(base_url: str) -> list[str]:
    return [m.get("name", "") for m in ollama_get(base_url, "/api/ps").get("models", [])]


class Lease:
    def __init__(self, holder: str) -> None:
        sys.path.insert(0, str(LEASE_DIR))
        import gpu_lease  # type: ignore
        self.mod = gpu_lease
        self.holder = holder
        self.held = False

    def acquire(self, ttl_s: int, wait_s: int, purpose: str) -> bool:
        t0 = time.time()
        while time.time() - t0 <= wait_s:
            if self.mod.try_acquire(self.holder, purpose, ttl_s, pid=os.getpid()):
                self.held = True
                return True
            time.sleep(30)
        return False

    def release(self) -> None:
        if self.held:
            self.mod.release(self.holder)
            self.held = False


# --------------------------------------------------------------------------- repo plumbing

class RepoCache:
    def __init__(self, cache: Path, remote_base: str) -> None:
        self.cache = cache
        self.remote_base = remote_base.rstrip("/")

    def clone_dir(self, nwo: str) -> Path:
        return self.cache / "clones" / nwo.replace("/", "__")

    def remote_url(self, nwo: str) -> str:
        return f"{self.remote_base}/{nwo}.git" if "://" in self.remote_base or self.remote_base.startswith("/") \
            else f"{self.remote_base}/{nwo}"

    def ensure(self, nwo: str, branch: str) -> str:
        d = self.clone_dir(nwo)
        env = {**os.environ, "GIT_LFS_SKIP_SMUDGE": "1", "GIT_TERMINAL_PROMPT": "0"}
        if not (d / ".git").exists():
            d.parent.mkdir(parents=True, exist_ok=True)
            run(["git", "clone", "--no-checkout", "--filter=blob:none", self.remote_url(nwo), str(d)],
                timeout=1200, env=env, check=True)
        run(["git", "fetch", "--quiet", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}"],
            cwd=d, timeout=900, env=env, check=True)
        run(["git", "worktree", "prune"], cwd=d)
        return run(["git", "rev-parse", f"origin/{branch}"], cwd=d, check=True).stdout.strip()

    def add_worktree(self, nwo: str, sha: str, wt: Path) -> None:
        env = {**os.environ, "GIT_LFS_SKIP_SMUDGE": "1", "GIT_TERMINAL_PROMPT": "0"}
        if wt.exists():
            raise RuntimeError(f"worktree path already exists: {wt}")
        wt.parent.mkdir(parents=True, exist_ok=True)
        run(["git", "worktree", "add", "--detach", str(wt), sha], cwd=self.clone_dir(nwo),
            timeout=1200, env=env, check=True)

    def remove_worktree(self, nwo: str, wt: Path) -> None:
        run(["git", "worktree", "remove", "--force", str(wt)], cwd=self.clone_dir(nwo), timeout=300)
        if wt.exists() and str(wt).startswith(str(self.cache)):
            shutil.rmtree(wt, ignore_errors=True)


def list_text_files(wt: Path) -> list[str]:
    out = run(["git", "ls-files", "-z"], cwd=wt, check=True).stdout.split("\0")
    keep = []
    for p in out:
        if not p or Path(p).suffix not in TEXT_SUFFIXES and Path(p).name not in {"README", "LICENSE"}:
            continue
        try:
            ow.check_path_policy(p)
        except ow.PolicyViolation:
            continue
        f = wt / p
        if f.is_file() and not f.is_symlink() and f.stat().st_size <= 60_000:
            keep.append(p)
    return keep


def tree_view(files: list[str]) -> list[str]:
    shallow = sorted(p for p in files if p.count("/") <= 2)
    view = shallow[:TREE_LINES]
    if len(files) > len(view):
        view.append(f"... ({len(files) - len(view)} more text files not shown)")
    return view


def read_readme(wt: Path) -> str:
    for name in ("README.md", "README.rst", "README.txt", "README"):
        f = wt / name
        if f.is_file() and not f.is_symlink():
            return f.read_text(errors="replace")[:README_CHARS]
    return "(no README)"


def read_context_files(wt: Path, picks: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    budget = TOTAL_FILE_CHARS
    for p in picks:
        text = (wt / p).read_text(errors="replace")
        chunk = text[:min(FILE_CHARS, budget)]
        if len(chunk) < len(text):
            chunk += "\n[... truncated by the wrapper ...]"
        out[p] = chunk
        budget -= len(chunk)
        if budget <= 0:
            break
    return out


# --------------------------------------------------------------------------- sandboxed checks

def sandbox_env(home: Path, cargo_target: Path) -> dict[str, str]:
    real_home = Path(os.environ.get("HOME", str(Path.home())))
    return ow.job_environment({}, extra={
        "PATH": f"{real_home}/.cargo/bin:/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home), "LANG": "C.UTF-8", "CUDA_VISIBLE_DEVICES": "",
        "PYTHONDONTWRITEBYTECODE": "1", "CARGO_HOME": str(real_home / ".cargo"),
        "RUSTUP_HOME": str(real_home / ".rustup"), "CARGO_TARGET_DIR": str(cargo_target),
        "CARGO_NET_OFFLINE": "true", "GIT_TERMINAL_PROMPT": "0", "MPLBACKEND": "Agg"})


def sandboxed(cmd: list[str], *, cwd: Path, env: dict[str, str], timeout_s: float,
              use_unshare: bool = True) -> dict[str, Any]:
    """Run untrusted (model-touched) code: no network namespace, scrubbed env, killpg on timeout."""
    full = (["unshare", "-rn", "--"] if use_unshare else []) + ["nice", "-n", "10"] + cmd
    t0 = time.time()
    proc = subprocess.Popen(full, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, start_new_session=True)
    try:
        out, _ = proc.communicate(timeout=max(5.0, timeout_s))
        rc = proc.returncode
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        out, _ = proc.communicate()
        rc = None
    return {"rc": rc, "seconds": round(time.time() - t0, 1),
            "tail": scrub_text((out or "")[-2500:]).scrubbed_text}


def find_related_tests(root: Path, changed: list[str]) -> list[str]:
    tests: list[str] = []
    for p in changed:
        name = Path(p).name
        if not p.endswith(".py"):
            continue
        if name.startswith("test_") or name.endswith("_test.py"):
            tests.append(p)
            continue
        stem = Path(p).stem
        for cand in (f"test_{stem}.py", f"{stem}_test.py"):
            for hit in root.rglob(cand):
                rel = str(hit.relative_to(root))
                if ".git" not in hit.parts and rel not in tests:
                    tests.append(rel)
    return tests[:8]


def run_checks(pristine: Path, patched: Path, changed: list[str], *, cargo_target: Path,
               deadline: float, use_unshare: bool = True) -> list[dict[str, Any]]:
    """Checks for the changed files. Status per check: passed | failed | not_run."""
    checks: list[dict[str, Any]] = []
    home = Path(tempfile.mkdtemp(prefix="ow-home-", dir=str(patched.parent)))
    env = sandbox_env(home, cargo_target)

    def budget(cap: float) -> float:
        return max(5.0, min(cap, deadline - time.time() - 120))

    suffixes = {Path(p).suffix for p in changed}
    py = [p for p in changed if p.endswith(".py")]
    if py:
        r = sandboxed([str(TEST_PYTHON), "-m", "py_compile", *py], cwd=patched, env=env,
                      timeout_s=budget(120), use_unshare=use_unshare)
        checks.append({"name": "py_compile", "status": "passed" if r["rc"] == 0 else "failed",
                       "detail": r["tail"][-300:], **r})
        tests = find_related_tests(patched, changed)
        if tests:
            env_py = {**env, "PYTHONPATH": f"{patched}:{patched}/src"}
            pytest_cmd = [str(TEST_PYTHON), "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider"]
            cmd = [*pytest_cmd, *tests]
            r = sandboxed(cmd, cwd=patched, env=env_py, timeout_s=budget(600), use_unshare=use_unshare)
            status = {0: "passed", 5: "not_run"}.get(r["rc"], "failed")
            entry = {"name": "pytest(related)", "status": status, "tests": tests, **r,
                     "detail": f"rc={r['rc']} on {len(tests)} file(s)"}
            if status == "failed":
                env_b = {**env, "PYTHONPATH": f"{pristine}:{pristine}/src"}
                existing = [t for t in tests if (pristine / t).exists()]
                if existing:
                    b = sandboxed([*pytest_cmd, *existing], cwd=pristine, env=env_b,
                                  timeout_s=budget(600), use_unshare=use_unshare)
                    entry["baseline_rc"] = b["rc"]
                    entry["detail"] += f"; baseline rc={b['rc']} (pre-existing failure)" \
                        if b["rc"] not in (0, 5) else "; baseline passed (regression)"
            checks.append(entry)
        else:
            checks.append({"name": "pytest(related)", "status": "not_run",
                           "detail": "no test file related to the changed modules"})
    if ".rs" in suffixes:
        if (patched / "Cargo.toml").exists():
            r = sandboxed(["cargo", "check", "--offline", "--all-targets", "--quiet"], cwd=patched,
                          env=env, timeout_s=budget(900), use_unshare=use_unshare)
            checks.append({"name": "cargo check --all-targets",
                           "status": "passed" if r["rc"] == 0 else "failed",
                           "detail": "timeout" if r["rc"] is None else r["tail"][-300:], **r})
        else:
            checks.append({"name": "cargo", "status": "not_run",
                           "detail": "no top-level Cargo.toml"})
    for p in changed:
        suf = Path(p).suffix
        if suf == ".sh":
            r = sandboxed(["bash", "-n", p], cwd=patched, env=env, timeout_s=budget(30),
                          use_unshare=use_unshare)
            checks.append({"name": f"bash -n {p}", "status": "passed" if r["rc"] == 0 else "failed", **r})
        elif suf in {".json", ".yaml", ".yml", ".toml"}:
            code = ("import sys,json,tomllib,yaml;p=sys.argv[1];s=open(p,'rb').read();"
                    "(json.loads(s) if p.endswith('.json') else tomllib.loads(s.decode()) "
                    "if p.endswith('.toml') else list(yaml.safe_load_all(s)))")
            r = sandboxed([str(PARSE_PYTHON), "-I", "-c", code, p], cwd=patched, env=env,
                          timeout_s=budget(30), use_unshare=use_unshare)
            checks.append({"name": f"parse {p}", "status": "passed" if r["rc"] == 0 else "failed", **r})
        elif suf == ".lean":
            checks.append({"name": f"lean {p}", "status": "not_run",
                           "detail": "no Lean/Mathlib build available offline in the sandbox"})
        elif suf in DOC_SUFFIXES or suf in {".py", ".rs"}:
            continue
        else:
            checks.append({"name": f"check {p}", "status": "not_run",
                           "detail": f"no checker for {suf or 'extensionless'} files"})
    shutil.rmtree(home, ignore_errors=True)
    return checks


def pr_eligible(checks: list[dict[str, Any]], changed: list[str]) -> tuple[bool, str]:
    """Fail closed: every *code* change needs at least one passing check and no failure.

    Docs-only changes need no check.  A code change whose only checks are not_run is
    refused (cannot be verified), except Python where py_compile passed and no related
    test exists -- that case is allowed and the PR says so.
    """
    failed = [c["name"] for c in checks if c["status"] == "failed"]
    if failed:
        return False, f"checks failed: {failed}"
    code = [p for p in changed if Path(p).suffix not in DOC_SUFFIXES]
    if not code:
        return True, "docs-only change"
    unverified = [c["name"] for c in checks if c["status"] == "not_run"
                  and not c["name"].startswith("pytest")]
    if unverified:
        return False, f"code change cannot be verified: {unverified}"
    if not any(c["status"] == "passed" for c in checks):
        return False, "no passing check for a code change"
    return True, "checks passed"


# --------------------------------------------------------------------------- one attempt

class Wave:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.night = args.night
        self.run_dir = Path(args.run_dir)
        self.attempt_dir = self.run_dir / "attempts"
        self.attempt_dir.mkdir(parents=True, exist_ok=True)
        self.cache = RepoCache(Path(args.cache), args.remote_base)
        self.state = ow.NightState(self.run_dir / "night_state.json")
        self.model = args.model or DEFAULT_MODELS.get(args.wave, DEFAULT_MODELS[1])
        self.started = time.time()
        stop_at = dt.datetime.strptime(f"{self.night} {args.hard_stop_utc}", "%Y%m%d %H:%M").replace(
            tzinfo=dt.timezone.utc).timestamp()
        self.deadline = min(self.started + args.max_minutes * 60, stop_at)
        self.client: Any = None
        self.loaded = False
        self.wave_budget = args.wave_pr_budget if args.wave_pr_budget is not None \
            else WAVE_PR_BUDGET.get(args.wave, 3)
        self.digest = "fake"
        self.summary: dict[str, Any] = {"wave": args.wave, "night": self.night, "model": self.model,
                                        "started": iso(), "deadline": iso(dt.datetime.fromtimestamp(
                                            self.deadline, dt.timezone.utc)), "attempts": []}

    def remaining(self) -> float:
        return self.deadline - time.time()

    def stop_reason(self) -> str | None:
        if PAUSE_FILE.exists() and not self.args.ignore_pause_for_tests:
            return "~/ops/PAUSE present"
        if self.remaining() < self.args.min_attempt_minutes * 60:
            return "deadline"
        return None

    def attempt(self, repo: dict[str, Any], seq: int) -> dict[str, Any]:
        nwo = repo["name_with_owner"]
        branch = repo["default_branch"]
        aid = f"w{self.args.wave}-{seq:02d}-{nwo.split('/')[1]}"
        rec: dict[str, Any] = {"attempt_id": aid, "repo": nwo, "base_branch": branch,
                               "model": self.model, "model_digest": self.digest, "night": self.night,
                               "wave": self.args.wave, "started": iso(), "pr_url": None}
        adir = self.attempt_dir / aid
        adir.mkdir(parents=True, exist_ok=True)
        wt = Path(self.args.cache) / "wt" / f"{self.night}-{aid}"
        t0 = time.time()
        try:
            sha = self.cache.ensure(nwo, branch)
            rec["base_sha"] = sha
            self.cache.add_worktree(nwo, sha, wt)
            files = list_text_files(wt)
            tree = tree_view(files)
            readme = read_readme(wt)
            prev = self.state.snapshot()["titles"].get(nwo, [])
            # step 1: the model picks files to read
            p1 = ow.pick_files_prompt(nwo, readme, tree, prev)
            r1 = self.client.chat(ow.SYSTEM_PROMPT, p1, timeout_s=min(600, self.remaining()), tag=aid + ":pick")
            picks = ow.parse_file_picks(r1.text, set(files))
            if not picks:
                picks = [p for p in ("README.md",) if p in files]
            rec["context_files"] = picks
            ctx = read_context_files(wt, picks)
            # step 2: proposal (+ one repair round)
            p2 = ow.proposal_prompt(nwo, readme, tree, ctx, prev)
            (adir / "prompt_pick.txt").write_text(p1)
            (adir / "prompt_proposal.txt").write_text(p2)
            rec["prompt_sha256"] = ow.prompt_hash(ow.SYSTEM_PROMPT, p2)
            r2 = self.client.chat(ow.SYSTEM_PROMPT, p2, timeout_s=min(600, self.remaining()), tag=aid + ":propose")
            answers = [r2.text]
            calls = [r1, r2]
            diff, stats, proposal, err = self._materialise(wt, r2.text)
            if err and self.remaining() > self.args.min_attempt_minutes * 60:
                rec["first_error"] = err
                p3 = ow.repair_prompt(r2.text, err)
                (adir / "prompt_repair.txt").write_text(p3)
                r3 = self.client.chat(ow.SYSTEM_PROMPT, p2 + "\n\n" + p3,
                                      timeout_s=min(600, self.remaining()), tag=aid + ":repair")
                answers.append(r3.text)
                calls.append(r3)
                run(["git", "reset", "--hard", "--quiet", sha], cwd=wt)
                run(["git", "clean", "-fdq"], cwd=wt)
                diff, stats, proposal, err = self._materialise(wt, r3.text)
            (adir / "model_answers.txt").write_text("\n\n=====ANSWER=====\n\n".join(answers))
            rec["model_returned"] = sorted({c.model_returned for c in calls})
            rec["tokens"] = {"prompt": sum(c.prompt_tokens for c in calls),
                             "completion": sum(c.completion_tokens for c in calls)}
            rec["model_seconds"] = round(sum(c.seconds for c in calls), 1)
            rec["model_calls"] = len(calls)
            if proposal:
                rec["title"] = proposal.title
                rec["rationale"] = proposal.rationale
            self.state.record_attempt(nwo, proposal.title if proposal else None, wave=self.args.wave)
            if err:
                rec.update(outcome="refused_or_unapplicable", reason=err)
                return rec
            assert diff is not None and stats is not None and proposal is not None
            (adir / "change.diff").write_text(diff)
            rec["diff"] = {"files": stats.files, "added": stats.added, "removed": stats.removed,
                           "path": str(adir / "change.diff")}
            # checks on throw-away copies; the commit is built from the validated index only
            sb = Path(tempfile.mkdtemp(prefix=f"ow-sb-{aid}-", dir=str(Path(self.args.cache) / "sandbox")))
            pristine, patched = sb / "pristine", sb / "patched"
            run(["rsync", "-a", "--exclude", ".git", f"{wt}/", f"{patched}/"], check=True, timeout=900)
            pristine.mkdir()
            run(["bash", "-c", f"git -C '{wt}' archive {sha} | tar -x -C '{pristine}'"], check=True,
                timeout=900)
            cargo_target = Path(self.args.cache) / "cargo_target" / nwo.replace("/", "__")
            if any(p.endswith(".rs") for p in stats.files) and (pristine / "Cargo.toml").exists():
                f = run(["cargo", "fetch"], cwd=pristine,  # network, base-SHA tree only (trusted)
                        timeout=max(30, min(900, self.remaining() - 300)))
                rec["cargo_fetch_rc"] = f.returncode
            checks = run_checks(pristine, patched, stats.files, cargo_target=cargo_target,
                                deadline=self.deadline, use_unshare=not self.args.no_unshare)
            shutil.rmtree(sb, ignore_errors=True)
            rec["checks"] = [{k: v for k, v in c.items() if k != "tail"} | {"tail": c.get("tail", "")[-800:]}
                             for c in checks]
            ok, why = pr_eligible(checks, stats.files)
            rec["eligible"], rec["eligibility"] = ok, why
            if not ok:
                rec.update(outcome="checks_failed_no_pr", reason=why)
                return rec
            # integrity: the index must still hold exactly the validated diff
            again = run(["git", "diff", "--cached", "--no-color", "--no-ext-diff"], cwd=wt).stdout
            if again != diff:
                rec.update(outcome="integrity_error", reason="index changed after validation")
                return rec
            self._open_pr(rec, wt, nwo, branch, proposal, stats, checks)
            return rec
        except ow.NonLocalEndpointError:
            raise
        except Exception as exc:  # noqa: BLE001 - every failure becomes a receipt
            rec.update(outcome="error", reason=f"{type(exc).__name__}: {exc}"[:1500],
                       traceback=traceback.format_exc()[-3000:])
            return rec
        finally:
            rec["seconds"] = round(time.time() - t0, 1)
            rec["finished"] = iso()
            (self.attempt_dir / f"{aid}.json").write_text(json.dumps(rec, indent=1, default=str))
            if wt.exists():
                self.cache.remove_worktree(nwo, wt)

    def _materialise(self, wt: Path, answer: str):
        try:
            proposal = ow.parse_proposal(answer)
        except ow.PolicyViolation as exc:
            return None, None, None, str(exc)
        try:
            new = ow.apply_edits(wt, proposal)
            for rel, content in new.items():
                (wt / rel).parent.mkdir(parents=True, exist_ok=True)
                (wt / rel).write_text(content)
            run(["git", "add", "--", *new.keys()], cwd=wt, check=True)
            diff = run(["git", "diff", "--cached", "--no-color", "--no-ext-diff"], cwd=wt).stdout
            stats = ow.validate_diff(diff)
            return diff, stats, proposal, None
        except (ow.PolicyViolation, UnicodeDecodeError, RuntimeError, OSError) as exc:
            return None, None, proposal, str(exc)

    def _open_pr(self, rec, wt, nwo, base, proposal, stats, checks) -> None:
        wv = self.args.wave
        idx = self.state.reserve_pr(nwo, wave=wv, wave_budget=self.wave_budget)
        if idx is None:
            rec.update(outcome="cap_reached_no_pr",
                       reason="2-per-repo, 10-per-night or per-wave PR budget reached")
            return
        branch = ow.check_branch_name(f"auto/ow-{self.night}-{idx}")
        rec["branch"] = branch
        name = f"ow-autonomy ({self.model})"
        msg = (f"{ow.neutralize_mentions(proposal.title)}\n\nAuthored autonomously by an open-weight model ({self.model}, "
               f"digest {self.digest}), not reviewed.\nOpen-weight autonomy experiment {self.night}, "
               f"attempt {rec['attempt_id']}; prompt sha256 {rec['prompt_sha256']}.\n")
        email = run(["git", "config", "--global", "user.email"]).stdout.strip() or "ow-autonomy@localhost"
        run(["git", "-c", "core.hooksPath=/dev/null", "-c", f"user.name={name}", "-c",
             f"user.email={email}", "commit", "-q",
             "--no-verify", "-m", msg], cwd=wt, check=True)
        rec["commit"] = run(["git", "rev-parse", "HEAD"], cwd=wt).stdout.strip()
        if self.args.dry_run:
            rec.update(outcome="dry_run_committed", reason="--dry-run: no push, no PR")
            self.state.release_pr(nwo, wave=wv)
            return
        remote = self.cache.remote_url(nwo)
        exists = run(["git", "ls-remote", "--heads", remote, branch], cwd=wt, timeout=120)
        if exists.returncode != 0 or exists.stdout.strip():
            self.state.release_pr(nwo, wave=wv)
            rec.update(outcome="push_refused", reason=f"remote branch exists or ls-remote failed: {exists.stderr[-300:]}")
            return
        push = run(["git", "-c", "core.hooksPath=/dev/null", "push", "--no-verify", remote, f"HEAD:refs/heads/{branch}"], cwd=wt, timeout=300)
        rec["push_rc"] = push.returncode
        if push.returncode != 0:
            self.state.release_pr(nwo, wave=wv)
            rec.update(outcome="push_failed", reason=push.stderr[-500:])
            return
        run(["gh", "label", "create", ow.PR_LABEL, "-R", nwo, "--color", "5319e7", "--description",
             "Draft PR authored autonomously by a local open-weight model (unreviewed)"], timeout=60)
        body = ow.pr_body(model=self.model, model_digest=self.digest, prompt_sha=rec["prompt_sha256"],
                          title=proposal.title, rationale=proposal.rationale, stats=stats,
                          checks=checks, attempt_id=rec["attempt_id"], night=self.night)
        body = scrub_text(body).scrubbed_text
        bf = self.attempt_dir / rec["attempt_id"] / "pr_body.md"
        bf.write_text(body)
        pr = run(["gh", "pr", "create", "-R", nwo, "--draft", "--base", base, "--head", branch,
                  "--title", f"[open-weight] {ow.neutralize_mentions(proposal.title)}"[:200], "--body-file", str(bf),
                  "--label", ow.PR_LABEL], timeout=120)
        if pr.returncode != 0:
            rec.update(outcome="pr_create_failed", reason=pr.stderr[-500:])
            return  # slot stays consumed: a branch was pushed
        rec.update(outcome="draft_pr_opened", pr_url=pr.stdout.strip().splitlines()[-1])


def cmd_wave(args: argparse.Namespace) -> int:
    for k in ow.frontier_keys_present(dict(os.environ)):
        log(f"REFUSING TO RUN: provider credential variable present in env: {k}")
        return 3
    w = Wave(args)
    run_dir = w.run_dir
    summary_path = run_dir / f"wave{args.wave}_summary.json"
    manifest = json.loads((run_dir / "manifest.json").read_text())
    lease = None
    reason = w.stop_reason()
    try:
        if reason:
            w.summary["skipped"] = reason
            return 0
        # clones/fetches first (CPU + network only), so the GPU is held for model work only
        for r in manifest["repos"]:
            try:
                w.cache.ensure(r["name_with_owner"], r["default_branch"])
            except Exception as exc:  # noqa: BLE001
                w.summary.setdefault("fetch_errors", {})[r["name_with_owner"]] = str(exc)[-400:]
        if args.fake_responses:
            sys.path.insert(0, str(_HERE.parent / "tests"))
            from fake_ow_model import fake_client  # tests only: scripted transport, same client
            w.client = fake_client(Path(args.fake_responses), w.model,
                                   request_log=run_dir / "requests.jsonl")
        else:
            w.client = ow.LocalOllamaClient(args.ollama_url, w.model, num_ctx=args.num_ctx,
                                            request_log=run_dir / "requests.jsonl")
            w.digest = model_digest(args.ollama_url, w.model)
        w.summary["model_digest"] = w.digest
        if not args.no_gpu:
            lease = Lease(HOLDER)
            wait_s = int(max(0, min(args.lease_wait_minutes * 60, w.remaining() - 15 * 60)))
            ttl = int(w.remaining() + 600)
            if not lease.acquire(ttl, wait_s, f"open-weight autonomy wave {args.wave} ({w.model})"):
                w.summary["skipped"] = f"GPU lease busy for {wait_s}s: {lease.mod.status()}"
                return 0
            resident = loaded_models(args.ollama_url)
            t_res = time.time()
            res_wait = max(0.0, min(args.resident_wait_minutes * 60, w.remaining() - 15 * 60))
            while resident and time.time() - t_res < res_wait:
                time.sleep(min(30.0, res_wait))  # an idle model from the last job expires on its own
                resident = loaded_models(args.ollama_url)
            if resident:
                w.summary["skipped"] = f"Ollama models already resident (never evict/share): {resident}"
                return 0
            w.summary["vram_free_before_mib"] = nvidia_free_mib()
            w.loaded = True
            w.client.chat("Reply with OK.", "OK?", timeout_s=300, tag="warmup")
            free = nvidia_free_mib()
            w.summary["vram_free_after_load_mib"] = free
            if free < VRAM_HEADROOM_MIB:
                w.summary["skipped"] = f"VRAM headroom {free} MiB < {VRAM_HEADROOM_MIB} MiB after load"
                return 0
        seq = len(list(w.attempt_dir.glob(f"w{args.wave}-*.json"))) + 1
        active = list(manifest["repos"])
        while active:
            for repo in list(active):
                reason = w.stop_reason()
                if reason:
                    w.summary["stopped"] = reason
                    active = []
                    break
                nwo = repo["name_with_owner"]
                st = w.state.snapshot()
                if st["wave_prs"].get(f"w{args.wave}", 0) >= w.wave_budget:
                    w.summary["stopped"] = f"wave PR budget {w.wave_budget} reached"
                    active = []
                    break
                if (not w.state.can_open_pr(nwo)
                        or st["attempts"].get(nwo, 0) >= args.max_attempts_per_repo
                        or st["wave_attempts"].get(f"w{args.wave}:{nwo}", 0) >= args.max_attempts_per_repo_per_wave
                        or nwo in w.summary.get("fetch_errors", {})):
                    active.remove(repo)
                    continue
                if not args.no_gpu:
                    free = nvidia_free_mib()
                    if free < VRAM_HEADROOM_MIB:
                        w.summary["stopped"] = f"VRAM headroom {free} MiB < {VRAM_HEADROOM_MIB}"
                        active = []
                        break
                    if not lease.mod.try_acquire(HOLDER, f"open-weight autonomy wave {args.wave}",
                                                 int(w.remaining() + 600), pid=os.getpid()):  # renew
                        w.summary["stopped"] = "lost the GPU lease"
                        active = []
                        break
                log(f"attempt {seq} on {nwo}")
                rec = w.attempt(repo, seq)
                log(f"  -> {rec.get('outcome')} {rec.get('pr_url') or rec.get('reason', '')[:200]}")
                w.summary["attempts"].append({k: rec.get(k) for k in (
                    "attempt_id", "repo", "outcome", "pr_url", "reason", "seconds")})
                seq += 1
        return 0
    finally:
        unload_ok = True
        if w.loaded and not args.fake_responses:
            try:
                w.client.unload()
                w.summary["unloaded"] = True
            except Exception as exc:  # noqa: BLE001
                unload_ok = False
                w.summary["unload_error"] = str(exc)
        if lease is not None:
            if unload_ok:
                lease.release()
            else:  # keep the lease so ExecStopPost (holder == ow-autonomy) unloads, then releases
                w.summary["lease_kept_for_stop_post"] = True
        w.summary["finished"] = iso()
        w.summary["night_state"] = w.state.snapshot()
        summary_path.write_text(json.dumps(w.summary, indent=1, default=str))
        log(f"wave summary -> {summary_path}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("freeze")
    f.add_argument("--owner", default="xaviercallens")
    f.add_argument("--n", type=int, default=5)
    f.add_argument("--snapshot", help="use a saved `gh repo list --json` file instead of a live call")
    f.add_argument("--out", required=True)
    f.add_argument("--force", action="store_true")
    w = sub.add_parser("wave")
    w.add_argument("--wave", type=int, required=True, choices=[1, 2, 3])
    w.add_argument("--night", required=True, help="YYYYMMDD (UTC date of the night)")
    w.add_argument("--run-dir", required=True)
    w.add_argument("--cache", default=str(DEFAULT_CACHE))
    w.add_argument("--model", default=None)
    w.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    w.add_argument("--num-ctx", type=int, default=12288)
    w.add_argument("--max-minutes", type=float, default=75)
    w.add_argument("--hard-stop-utc", default="04:40")
    w.add_argument("--lease-wait-minutes", type=float, default=30)
    w.add_argument("--min-attempt-minutes", type=float, default=8)
    w.add_argument("--max-attempts-per-repo", type=int, default=MAX_ATTEMPTS_PER_REPO_PER_NIGHT)
    w.add_argument("--max-attempts-per-repo-per-wave", type=int, default=MAX_ATTEMPTS_PER_REPO_PER_WAVE)
    w.add_argument("--wave-pr-budget", type=int, default=None, help="default: 4 / 3 / 3 for waves 1 / 2 / 3")
    w.add_argument("--resident-wait-minutes", type=float, default=10)
    w.add_argument("--remote-base", default="https://github.com")
    w.add_argument("--dry-run", action="store_true", help="commit locally, never push or open a PR")
    w.add_argument("--no-gpu", action="store_true", help="tests: skip lease/VRAM guards")
    w.add_argument("--no-unshare", action="store_true", help="tests only")
    w.add_argument("--fake-responses", default=None, help="tests: scripted fake model")
    w.add_argument("--ignore-pause-for-tests", action="store_true", help=argparse.SUPPRESS)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "freeze":
        return cmd_freeze(args)
    if args.fake_responses and not args.no_gpu:
        print("--fake-responses requires --no-gpu", file=sys.stderr)
        return 2
    (Path(args.cache) / "sandbox").mkdir(parents=True, exist_ok=True)
    return cmd_wave(args)


if __name__ == "__main__":
    raise SystemExit(main())
