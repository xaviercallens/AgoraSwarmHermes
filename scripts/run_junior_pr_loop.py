#!/usr/bin/env python3
"""Guided junior PR loop (deterministic runner around a local open-weight model).

One loop is a frozen JSONL file of small tasks on public repositories.  The frontier
writes the tasks and reviews the results; the junior (a local Ollama model) only writes
SEARCH/REPLACE text.  This script does everything else, with the parts of the open-weight
autonomy waves: the fixed diff policy, the network-less sandbox, the loopback-only client.

Subcommands, in the order of a loop
-----------------------------------
draw-sets       Draw the anchor, reserve and pilot sets from an inventory with a fixed seed.
validate        Check a task file and print its sha256.  Writes nothing.  --strict also lists the tasks
                whose failure on the base tree selfcheck cannot tell from a missing tool.
freeze          Copy the task file into the run directory and lock its sha256.
                --shape dryrun: the dry run before the loop (exactly 5 tasks, one repository, one
                specialisation), in its own run directory; its results are never counted in a loop.
prepare         Run the tasks' trusted ``prepare`` commands on the base tree (network allowed).
selfcheck       CPU only.  Per task: every tool is there, the repository checks pass on the base tree,
                the acceptance check fails on the base tree for the designed reason (acceptance.tool_probe,
                acceptance.expect_base), the mutant applies, the prompt fits.
attempt         --attempt 1: K draws per task from the local model (GPU lease held for the
                model calls only), then the gates on CPU, then the agreement control (the passing
                draws are grouped by their normalised result; the earliest draw of the largest group
                is selected, with the status AGREED or SINGLE), then one review file per task.
                The runner stops there.  --attempt 2: one more round for the tasks whose
                review says ``defect``, with the reviewer's feedback in the prompt.
frontier        Apply frontier-written patch files through the same gates (escalation, or
                the frontier reference on the anchor set).
prs             List the PRs a task set would get; open them only with --open-prs (--draft for drafts;
                the 5-task dry run opens drafts only, with the extra label agora:junior-dryrun).
collect         Read the state and CI of the loop's PRs (read-only on GitHub).
merge-reviewed  The only command that merges.  For the frontier session: merge a loop PR
                when CI is green, the merge review is ``ok`` and every other condition holds.
                A dry-run PR is refused unless --include-dryrun is given.
report / seal   Metrics with Wilson intervals; ``seal`` writes the final receipt once.
export-training (task prompt, candidate, label, source) rows, split by task cluster.
gain            Compare the anchor set of two sealed receipts.

Exit codes: 0 done, 2 refused (bad input, frozen file changed, missing reviews, a local remote),
3 started and stopped early (run the same command again to resume), 4 a git, gh, rsync or prepare
command timed out and its process group was killed (do not run again before reading the kernel log
and ``pgrep -c git``), 75 never started (PAUSE file, GPU lease held by someone else, another model
resident, VRAM floor, hard stop).

Guards added after the incident of 24 Dec 2026 (docs/junior_pr_loops/README.md): a --remote-base that
is a local path or a file:// URL is refused without --allow-local-remote, is then cloned whole (never
with --filter) and must be a complete repository; every git, gh, rsync and sandbox command runs in its
own session with a timeout and is killed as a process group; every record says whether the run was
inside a capped cgroup (the launcher scripts/run_junior_pr_loop.sh sets MemoryMax and TasksMax).

The junior never gets a shell, git or gh.  No frontier model is called by this script.
Plan and pre-registration: ``docs/junior_pr_loops/``.
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import getpass
import json
import os
import resource
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent / "src"))
sys.path.insert(0, str(_HERE))

import run_ow_autonomy_wave as wave  # noqa: E402  (sandbox, repo cache, GPU guards of the night waves)
from agora_control import junior_loop as jl  # noqa: E402
from agora_control import ow_autonomy as ow  # noqa: E402
from agora_control.control_center import policy as owner_policy  # noqa: E402
from agora_control.control_center import strict_updates  # noqa: E402
from agora_control.control_center.gh import Gh  # noqa: E402

DISK2 = wave.DISK2
DEFAULT_CACHE = DISK2 / "agora_control" / "cache" / "junior_loop"
DEFAULT_RUNS = DISK2 / "agora_control" / "verified_runs"
PAUSE_FILE = Path.home() / "ops" / "PAUSE"
HOLDER = "junior-pr-loop"
DEFAULT_MODEL = "qwen3.5:9b"
TEST_PYTHON = Path.home() / "venv" / "bin" / "python"
HARNESS_FILES = [_HERE.parent / "src" / "agora_control" / n for n in ("junior_loop.py", "ow_autonomy.py", "scrubber.py")] \
    + [_HERE / "run_junior_pr_loop.py", _HERE / "run_ow_autonomy_wave.py"]
CGROUP_ROOT = Path("/sys/fs/cgroup")
PROC_CGROUP = Path("/proc/self/cgroup")
FEWSHOT_FILE = "fewshot.frozen.jsonl"  # the past successes of a run with the switch ``fewshot``
PR_VIEW_FIELDS = ("number,state,isDraft,mergeable,headRefName,headRefOid,baseRefName,labels,"
                  "isCrossRepository,mergeCommit,statusCheckRollup,commits,url")


class Refused(Exception):
    """The command cannot go on (exit 2)."""


_OPEN_LOCKS: list[Any] = []  # cache locks of this process, closed when main() returns


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def log(msg: str) -> None:
    print(f"[{jl.iso_utc(now())}] {msg}", flush=True)


def run(cmd: list[str], **kw: Any):
    """Trusted wrapper command (git, gh, rsync).  Never used on model output."""
    return wave.run(cmd, **kw)


def caps() -> dict[str, Any]:
    """Resource caps of this process, measured from its own cgroup (see ``jl.resource_caps``)."""
    soft = resource.getrlimit(resource.RLIMIT_NPROC)[0]
    return jl.resource_caps(proc_cgroup=PROC_CGROUP, cgroup_root=CGROUP_ROOT,
                            launcher=os.environ.get("JUNIOR_LOOP_CAP") or None,
                            rlimit_nproc=None if soft == resource.RLIM_INFINITY else int(soft))


def is_executable(path: str | Path) -> bool:
    return Path(path).is_file() and os.access(path, os.X_OK)


def check_dryrun_receipt(path: str | None, ids: Any) -> dict[str, Any] | None:
    """The sealed receipt of the dry run, after the check that none of its tasks is among ``ids``
    (a loop's task file or inventory): a dry-run task is never counted in a loop."""
    if not path:
        return None
    receipt = read_json(Path(path))
    if not receipt or not jl.seal_is_valid(receipt):
        raise Refused(f"--dryrun-receipt {path}: not a sealed receipt")
    if ids is not None:
        try:
            both = jl.dryrun_overlap(receipt, ids)
        except ValueError as exc:
            raise Refused(f"--dryrun-receipt {path}: {exc}") from exc
        if both:
            raise Refused(f"task ids of the dry run are also in this loop: {both}. A dry-run task is never counted "
                          "in a loop and its branch name would collide: take these tasks out of the loop")
    return receipt


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False))
    tmp.replace(path)


def read_json(path: Path, default: Any = None) -> Any:
    return json.loads(path.read_text()) if path.exists() else default


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()] if path.exists() else []


def slug(repo: str) -> str:
    return repo.replace("/", "__")


def run_dir_for(args: argparse.Namespace, loop: int | None = None, *, dryrun: bool = False) -> Path:
    """Run directory: --run-dir, else the loop's default.  The 5-task dry run has its own directory
    (``junior_loop_L<N>_dryrun`` at the freeze); its later commands name it with --run-dir."""
    if args.run_dir:
        return Path(args.run_dir)
    n = loop if loop is not None else args.loop
    if n is None:
        raise Refused("give --loop N or --run-dir")
    return DEFAULT_RUNS / (f"junior_loop_L{n}_dryrun" if dryrun else f"junior_loop_L{n}")


# --------------------------------------------------------------------------- the loop state

class Loop:
    """A frozen run directory: tasks, draws, selections, reviews, PR records."""

    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        for flag in ("private_names_file", "public_names_file"):  # said before anything is cloned, drawn or pushed
            f = getattr(args, flag, None)
            if f and not Path(f).is_file():
                raise Refused(f"--{flag.replace('_', '-')} {f} does not exist")
        self.run_dir = run_dir_for(args)
        lock = read_json(self.run_dir / "tasks.lock.json")
        if lock is None:
            raise Refused(f"{self.run_dir} is not frozen: run 'freeze' first")
        data = (self.run_dir / "tasks.frozen.jsonl").read_bytes()
        try:
            jl.check_frozen(lock, data)
            self.tasks = jl.parse_tasks_text(data.decode("utf-8"))
        except jl.TaskError as exc:
            raise Refused(str(exc)) from exc
        self.lock = lock
        try:  # the switches of loop 2 (none: every switch off, the harness of loop 1)
            self.switches = jl.switches_from_lock(lock)
        except jl.SwitchError as exc:
            raise Refused(f"tasks.lock.json: {exc}") from exc
        self.extras = jl.prompt_extras(self.switches)
        self.fewshot_rows: list[dict[str, Any]] = []
        if lock.get("fewshot") is not None:  # the past successes frozen with the run (switch ``fewshot``)
            raw = (self.run_dir / FEWSHOT_FILE).read_bytes()
            if jl.sha256_bytes(raw) != lock["fewshot"].get("sha256"):
                raise Refused(f"{FEWSHOT_FILE} changed after the freeze")
            self.fewshot_rows = jl.parse_fewshot_text(raw.decode("utf-8"))
        self.shape = str(lock["summary"].get("shape", "loop"))
        if self.shape == "dryrun":
            self.tasks = jl.as_dryrun(self.tasks)
        self.loop = int(lock["summary"]["loop"])
        if args.loop is not None and args.loop != self.loop:
            raise Refused(f"--loop {args.loop} but {self.run_dir} holds loop {self.loop}")
        self.by_id = {t.id: t for t in self.tasks}
        self.cache = Path(args.cache)
        allow_local = bool(getattr(args, "allow_local_remote", False))
        if wave.is_local_remote(args.remote_base) and not allow_local:
            raise Refused(f"--remote-base {args.remote_base} is a local path or a file:// URL; it needs "
                          f"--allow-local-remote ({wave.INCIDENT})")
        self.repos = wave.RepoCache(self.cache, args.remote_base, allow_local_remote=allow_local)
        try:  # a local remote must be a complete repository: said before anything is cloned or run
            for repo in sorted({t.repo for t in self.tasks}):
                self.repos.check_remote(repo)
        except wave.LocalRemoteRefused as exc:
            raise Refused(str(exc)) from exc
        self.caps = caps()
        self.code_fp = jl.harness_fingerprint(HARNESS_FILES)
        self._review_cache: dict[int, dict[str, jl.Review]] = {}
        self._tool_memo: dict[tuple[Any, ...], bool] = {}  # tool probes and the cleanliness of base files (loop 2)
        self._ensured: set[tuple[str, str]] = set()
        self._cache_lock: Any = None

    # ---- selection of tasks
    def pick(self) -> list[jl.Task]:
        only = getattr(self.args, "only", "all")
        ids = getattr(self.args, "task_ids", None)
        rows = {"all": self.tasks, "main": [t for t in self.tasks if t.role == "main"],
                "pilot": [t for t in self.tasks if t.pilot],
                "anchor": [t for t in self.tasks if t.role == "anchor"],
                "reserve": [t for t in self.tasks if t.role == "reserve"],
                "dryrun": [t for t in self.tasks if t.role == "dryrun"]}[only]
        if ids:
            wanted = [x for x in ids.split(",") if x]
            unknown = sorted(set(wanted) - set(self.by_id))
            if unknown:
                raise Refused(f"unknown task ids: {unknown}")
            rows = [t for t in rows if t.id in wanted]
        return rows

    # ---- files of the run
    def draw_path(self, tid: str, attempt: int, i: int, rnd: int = 0) -> Path:
        """``a<attempt>-c<i>.json``; a mechanical repair round r of attempt 1 (loop 2): ``a1r<r>-c<i>.json``."""
        return self.run_dir / "draws" / tid / (f"a{attempt}r{rnd}-c{i}.json" if rnd else f"a{attempt}-c{i}.json")

    def round_draws(self, tid: str, rnd: int) -> list[dict[str, Any]]:
        """The draws of one round of attempt 1: round 0 is attempt 1 itself, round r the mechanical attempt r + 1."""
        if not rnd:
            return self.draws(tid, 1)
        d = self.run_dir / "draws" / tid
        return [json.loads(p.read_text()) for p in sorted(d.glob(f"a1r{rnd}-c*.json"),
                                                          key=lambda p: int(p.stem.split("-c")[1]))]

    def rounds(self, tid: str) -> list[list[dict[str, Any]]]:
        """The rounds of attempt 1 that have draws, in order (only round 0 in a run without self-repair)."""
        out = [self.draws(tid, 1)]
        while self.switches.self_repair is not None and (more := self.round_draws(tid, len(out))):
            out.append(more)
        return out

    def reviewed_draws(self, tid: str, attempt: int) -> list[dict[str, Any]]:
        """The draws a review of this attempt is about: attempt 2, or the round of attempt 1 that was selected."""
        if attempt != 1:
            return self.draws(tid, attempt)
        return self.round_draws(tid, int((self.selection(tid, 1) or {}).get("repair_round") or 0))

    def all_draws(self, tid: str) -> list[dict[str, Any]]:
        """Every junior draw of a task, repair rounds included (tokens, model seconds, fingerprints)."""
        return [d for rnd in self.rounds(tid) for d in rnd] + self.draws(tid, 2)

    def repairs_path(self, tid: str) -> Path:
        return self.run_dir / "repairs" / f"{tid}.json"

    def draws(self, tid: str, attempt: int) -> list[dict[str, Any]]:
        d = self.run_dir / "draws" / tid
        return [json.loads(p.read_text()) for p in sorted(d.glob(f"a{attempt}-c*.json"),
                                                          key=lambda p: int(p.stem.split("-c")[1]))]

    def frontier_draw(self, tid: str) -> dict[str, Any] | None:
        return read_json(self.run_dir / "draws" / tid / "frontier.json")

    def selection_path(self, tid: str, attempt: int) -> Path:
        return self.run_dir / "selection" / f"a{attempt}" / f"{tid}.json"

    def selection(self, tid: str, attempt: int) -> dict[str, Any] | None:
        return read_json(self.selection_path(tid, attempt))

    def reviews_file(self, attempt: int) -> Path:
        return self.run_dir / f"reviews_attempt{attempt}.jsonl"

    def reviews(self, attempt: int) -> dict[str, jl.Review]:
        if attempt not in self._review_cache:
            f = self.reviews_file(attempt)
            try:
                self._review_cache[attempt] = jl.parse_reviews_text(f.read_text(), attempt) if f.exists() else {}
            except jl.ReviewError as exc:
                raise Refused(f"{f.name}: {exc}") from exc
        return self._review_cache[attempt]

    def pr_record(self, tid: str) -> dict[str, Any] | None:
        return read_json(self.run_dir / "prs" / f"{tid}.json")

    def phase_summary(self, name: str, summary: dict[str, Any]) -> None:
        stamp = now().strftime("%Y%m%dT%H%M%S%f")  # microseconds: two phases in one second keep their own file
        write_json(self.run_dir / "phases" / f"{stamp}-{name}.json", {"phase": name, **summary})

    def k(self) -> int:
        cfg = read_json(self.run_dir / "run_config.json") or {}
        return int(cfg.get("k", getattr(self.args, "k", jl.DEFAULT_K)))

    def k_for(self, task: jl.Task) -> int:
        """K of one task: the run's K, or the switch ``draws_by_category`` (loop 2)."""
        return jl.draws_for(task, self.switches, self.k())

    # ---- state of one task
    def checked_review(self, task: jl.Task, attempt: int) -> jl.Review | None:
        review = self.reviews(attempt).get(task.id)
        sel = self.selection(task.id, attempt)
        if review is None or sel is None:
            return None
        try:
            jl.check_review(task, review, sel["selected"])
        except jl.ReviewError as exc:
            raise Refused(str(exc)) from exc
        return review

    def state(self, task: jl.Task) -> dict[str, Any]:
        sel1, sel2 = self.selection(task.id, 1), self.selection(task.id, 2)
        r1, r2 = self.checked_review(task, 1), self.checked_review(task, 2)
        frontier = self.frontier_draw(task.id)
        repair = int((sel1 or {}).get("repair_round") or 0) if self.switches.self_repair is not None else None
        out = jl.task_outcome(selected1=sel1["selected"] if sel1 else None, review1=r1,
                              attempt2_done=sel2 is not None, selected2=sel2["selected"] if sel2 else None,
                              review2=r2, frontier_passed=bool(frontier and frontier.get("passed")),
                              anchor=task.role == "anchor", repair_round1=repair)
        if sel1 is None:
            out["owed"] = "attempt 1"
        return {**out, "selection1": sel1, "selection2": sel2, "review1": r1, "review2": r2, "frontier": frontier}

    def winning_draw(self, task: jl.Task, st: dict[str, Any]) -> dict[str, Any] | None:
        """The draw a PR is built from: the reviewed junior candidate or the frontier patch."""
        if st["outcome"] == "direct" or st.get("corrected_by") == "mechanical":
            return next(d for d in self.reviewed_draws(task.id, 1) if d["candidate"] == st["selection1"]["selected"])
        if st["outcome"] == "corrected":
            return next(d for d in self.draws(task.id, 2) if d["candidate"] == st["selection2"]["selected"])
        return st["frontier"] if st["outcome"] == "frontier" else None

    # ---- repositories
    def lock_cache(self) -> None:
        """One runner per cache: the worktrees are reused between draws."""
        if self._cache_lock is not None:
            return
        self.cache.mkdir(parents=True, exist_ok=True)
        fh = (self.cache / "runner.lock").open("a")
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            fh.close()
            raise Refused(f"another junior-loop runner is using {self.cache}") from exc
        self._cache_lock = fh
        _OPEN_LOCKS.append(fh)
        if not self.caps["capped"]:
            log("WARNING: this run is not inside a capped cgroup (no pids.max / memory.max of its own): start it "
                "with scripts/run_junior_pr_loop.sh, which sets MemoryMax and TasksMax. Recorded in the receipts.")
        with (self.run_dir / "invocations.jsonl").open("a") as fh2:  # every command that works on the cache
            fh2.write(json.dumps({"at": jl.iso_utc(now()), "command": self.args.cmd, "pid": os.getpid(),
                                  "resource_caps": self.caps, "harness": self.code_fp}, sort_keys=True) + "\n")

    def ensure_repo(self, task: jl.Task) -> Path:
        clone = self.repos.clone_dir(task.repo)
        key = (task.repo, task.base_sha)
        if key not in self._ensured:
            try:
                self.repos.ensure(task.repo, task.base_branch)
            except wave.LocalRemoteRefused as exc:
                raise Refused(str(exc)) from exc
            if run(["git", "cat-file", "-e", f"{task.base_sha}^{{commit}}"], cwd=clone).returncode != 0:
                run(["git", "fetch", "--quiet", "origin", task.base_sha], cwd=clone, timeout=900)
            if run(["git", "cat-file", "-e", f"{task.base_sha}^{{commit}}"], cwd=clone).returncode != 0:
                raise Refused(f"task {task.id}: base_sha {task.base_sha[:12]} is not in {task.repo}")
            self._ensured.add(key)
        return clone

    def file_at_base(self, task: jl.Task, path: str) -> str | None:
        cp = run(["git", "show", f"{task.base_sha}:{path}"], cwd=self.ensure_repo(task))
        return cp.stdout if cp.returncode == 0 else None

    def prompt_files(self, task: jl.Task) -> dict[str, str | None]:
        return {c.path: self.file_at_base(task, c.path) for c in jl.prompt_paths(task)}

    def folder_files(self, task: jl.Task, folder: str) -> list[str]:
        """The files of one folder of the base tree (not recursive)."""
        prefix = "" if folder in ("", ".") else folder.rstrip("/") + "/"
        cp = run(["git", "ls-tree", "--name-only", task.base_sha, "--", prefix or "."], cwd=self.ensure_repo(task))
        return [line for line in cp.stdout.splitlines() if line] if cp.returncode == 0 else []

    def task_extras(self, task: jl.Task, files: dict[str, str | None]) -> jl.PromptExtras | None:
        """The prompt additions of this run for one task: the switches' texts, the skeleton, the few-shot example."""
        extras = self.extras
        if extras is None:
            return None
        if self.switches.test_skeleton:
            target = jl.skeleton_target(task, files)
            source = jl.skeleton_source(target, self.folder_files(task, str(Path(target).parent))) if target else None
            text = self.file_at_base(task, source) if source else None
            skeleton = jl.make_test_skeleton(target, source, text) if target and source and text is not None else None
            if skeleton:
                extras = replace(extras, skeleton=jl.skeleton_block(target, source, skeleton), skeleton_from=source)
        if self.switches.fewshot:
            cut = self.switches.fewshot_guide_cut  # v1.0.0; off in every run frozen before it
            row = jl.choose_fewshot(task, self.fewshot_rows, jl.held_out(self.tasks), cut_guide=cut)
            if row is not None:
                extras = replace(extras, fewshot=jl.fewshot_block(row, cut_guide=cut), fewshot_task=str(row["task_id"]))
        return extras

    def build_prompt(self, task: jl.Task, correction: jl.Correction | None = None,
                     repair: jl.Repair | None = None) -> dict[str, Any]:
        files = self.prompt_files(task)
        extras = self.task_extras(task, files)
        if repair is not None and extras is not None:
            extras = replace(extras, repair=repair)
        return jl.build_prompt(task, files, correction, num_ctx=self.args.num_ctx, num_predict=self.args.num_predict,
                               extras=extras)

    def repair_decisions(self, tid: str) -> dict[int, dict[str, Any]]:
        """The recorded repair decisions of a task (round -> decision), from ``repairs/<task>.json``."""
        rows = (read_json(self.repairs_path(tid)) or {}).get("decisions", [])
        return {int(r["round"]): r for r in rows}

    def record_repair_decision(self, tid: str, decision: dict[str, Any]) -> None:
        rows = [r for r in (read_json(self.repairs_path(tid)) or {}).get("decisions", [])
                if int(r["round"]) != int(decision["round"])]
        write_json(self.repairs_path(tid), {"task_id": tid, "decisions": sorted([*rows, decision], key=lambda r: r["round"])})

    def worktree(self, task: jl.Task) -> Path:
        """A detached worktree at the task's base commit, reset to a clean state."""
        self.ensure_repo(task)
        wt = self.cache / "wt" / f"{slug(task.repo)}-{task.base_sha[:12]}"
        if not (wt / ".git").exists():
            self.repos.add_worktree(task.repo, task.base_sha, wt)
        run(["git", "reset", "--hard", "--quiet", task.base_sha], cwd=wt, check=True)
        run(["git", "clean", "-fdq"], cwd=wt, check=True)
        return wt

    def prepared_dir(self, task: jl.Task) -> Path:
        return self.cache / "prepared" / slug(task.repo) / task.base_sha[:12]

    def roots(self) -> list[str]:
        """Machine paths to strip from tool output before it can reach a PR."""
        return [str(self.cache), str(self.run_dir), str(Path.home()), str(DISK2), tempfile.gettempdir()]

    def forbidden_names(self) -> list[str]:
        names = [n for n in (socket.gethostname(), getpass.getuser()) if len(n) >= 8]  # "root", "runner": not identifying
        f = getattr(self.args, "private_names_file", None)
        if f:
            names += [x.strip() for x in Path(f).read_text().splitlines() if x.strip()]
        return names

    def public_names(self, task: jl.Task) -> list[str]:
        """Public names a private name may stand inside (Amendment 4 (b)): the task's own repository
        (``owner/name`` and ``name``) and the repositories of --public-names-file (one per line, '#' starts
        a comment line)."""
        repos = [task.repo]
        f = getattr(self.args, "public_names_file", None)
        if f:
            repos += [x.strip() for x in Path(f).read_text().splitlines() if x.strip() and not x.strip().startswith("#")]
        return jl.repo_public_names(repos)

    # ---- gates
    def materialise(self, task: jl.Task, text: str, *, kind: str = "proposal", tools: tuple[str, ...] = ()) -> dict[str, Any]:
        """Gates parse, apply, policy, public, scope.  Leaves the validated diff staged in the worktree.
        ``tools`` (loop 2): the deterministic tools run on the applied edit before the diff is taken."""
        wt = self.worktree(task)
        out: dict[str, Any] = {"gates": [], "diff": "", "files": [], "title": "", "rationale": "", "wt": wt}
        gates = out["gates"]
        created: list[str] | None = None  # files made by the create rule (a unified diff has none to make)
        if kind == "patch":
            pf = self.cache / "tmp" / f"{task.id}.patch"
            pf.parent.mkdir(parents=True, exist_ok=True)
            pf.write_text(text if text.endswith("\n") else text + "\n")
            cp = run(["git", "apply", "--index", "--whitespace=nowarn", str(pf)], cwd=wt)
            pf.unlink()
            gates.append(jl.gate("parse", "passed", "unified diff"))
            if cp.returncode != 0:
                gates.append(jl.gate("apply", "failed", jl.redact_public(cp.stderr[-400:], self.roots())))
                return out
        else:
            strict = self.switches.strict_blocks and kind == "proposal"
            try:
                proposal = ow.parse_proposal(text, strict=strict)
            except ow.PolicyViolation as exc:
                gates.append(jl.gate("parse", "failed", str(exc)))
                return out
            # A1 (loop 2): how many blocks were attached to the FILE: line before them; loop 1 records nothing
            gates.append(jl.gate("parse", "passed", attached_blocks=proposal.attached) if strict else jl.gate("parse", "passed"))
            out["title"], out["rationale"] = proposal.title, proposal.rationale
            try:
                for e in proposal.edits:
                    ow.check_path_policy(e.path)
            except ow.PolicyViolation as exc:
                gates += [jl.gate("apply", "not_run", "path refused by the diff policy"),
                          jl.gate("policy", "failed", str(exc))]
                return out
            try:
                # the create rule of Amendment 4 (a): only for the task's allowed files, flagged on the gate
                new, created = ow.apply_edits_report(wt, proposal, creatable=task.allowed_files)
                for rel, content in new.items():
                    (wt / rel).parent.mkdir(parents=True, exist_ok=True)
                    (wt / rel).write_text(content)
                run(["git", "add", "--", *new.keys()], cwd=wt, check=True)
            except (ow.PolicyViolation, UnicodeDecodeError, RuntimeError, OSError) as exc:
                gates.append(jl.gate("apply", "failed", jl.redact_public(str(exc), self.roots())))
                return out
        if tools:
            out["post_edit_tools"] = self.run_post_edit_tools(task, wt, tools)
        diff = run(["git", "diff", "--cached", "--no-color", "--no-ext-diff"], cwd=wt).stdout
        if not diff.strip():
            gates.append(jl.gate("apply", "failed", "the edit changes nothing"))
            return out
        gates.append(jl.apply_passed_gate(created))
        out["diff"] = diff
        out["result_classes"] = self.result_classes(task, wt)
        try:
            stats = ow.validate_diff(diff)
        except ow.PolicyViolation as exc:
            gates.append(jl.gate("policy", "failed", str(exc)))
            return out
        gates.append(jl.gate("policy", "passed", f"{len(stats.files)} file(s), +{stats.added} / -{stats.removed}"))
        out["files"], out["added"], out["removed"] = stats.files, stats.added, stats.removed
        bad = jl.diff_public_violations(diff, self.forbidden_names(), public=self.public_names(task))
        if bad:
            gates.append(jl.gate("public", "failed", f"added lines are not safe for a public repository: {bad}"))
            return out
        gates.append(jl.gate("public", "passed"))
        try:
            jl.check_scope(task, stats.files)
        except ow.PolicyViolation as exc:
            gates.append(jl.gate("scope", "failed", str(exc)))
            return out
        gates.append(jl.gate("scope", "passed"))
        return out

    def result_classes(self, task: jl.Task, tree: Path) -> dict[str, str]:
        """Agreement control: the class of every file the task allows, as it is in ``tree`` after the edit."""
        files: dict[str, str | None] = {}
        for rel in task.allowed_files:
            path = tree / rel
            files[rel] = path.read_bytes().decode("utf-8", errors="replace") if path.is_file() else None
        return jl.result_classes(files)

    def candidate_tree(self, task: jl.Task, draw: dict[str, Any], dst: Path) -> None:
        """A copy of the base tree with one stored candidate applied.  The rebuilt diff must be the stored one.
        A draw whose diff the tools changed (loop 2) is rebuilt from that diff, not from the model's text."""
        if jl.tools_changed(draw):
            m = self.materialise(task, draw["diff"], kind="patch")
        else:
            m = self.materialise(task, draw["text"], kind=draw.get("kind", "proposal"))
        if m["diff"] != draw.get("diff"):
            raise Refused(f"task {task.id}: candidate {draw.get('candidate')} does not rebuild to its stored diff")
        self.copy_tree(m["wt"], dst, task)

    def agreement_run(self, task: jl.Task, first: dict[str, Any], second: dict[str, Any]) -> dict[str, Any]:
        """One behavioural agreement run on a pair of passing draws: the task's hidden differential command
        in the tree of ``first``, with the tree of ``second`` at ``jl.AGREEMENT_OTHER_DIR``.  Exit 0 = agree."""
        assert task.agreement is not None
        (self.cache / "sandbox").mkdir(parents=True, exist_ok=True)
        sb = Path(tempfile.mkdtemp(prefix=f"jl-agree-{task.id}-", dir=str(self.cache / "sandbox")))
        try:
            tree, home = sb / "tree", sb / "home"
            home.mkdir()
            self.candidate_tree(task, first, tree)
            self.candidate_tree(task, second, tree / jl.AGREEMENT_OTHER_DIR)
            for rel, content in task.agreement.files:
                (tree / rel).parent.mkdir(parents=True, exist_ok=True)
                (tree / rel).write_text(content)
            r = self.sandboxed(task, task.agreement.cmd, tree, home, task.agreement.timeout_s, [str(sb), *self.roots()])
        finally:
            shutil.rmtree(sb, ignore_errors=True)
        return {"a": int(first["candidate"]), "b": int(second["candidate"]), "agree": r["rc"] == 0, "rc": r["rc"],
                "seconds": r["seconds"], "key_a": jl.draw_key(first), "key_b": jl.draw_key(second)}

    def agreement_pairs(self, task: jl.Task, draws: list[dict[str, Any]], old: dict[str, Any] | None) -> list[dict[str, Any]]:
        """The behavioural agreement runs of one task and attempt: one per pair of passing draws whose
        results differ as text.  A pair already run on the same two results is not run again."""
        if task.agreement is None:
            return []
        by = {int(d["candidate"]): d for d in draws}
        done = {(r.get("a"), r.get("b"), r.get("key_a"), r.get("key_b")): r for r in (old or {}).get("agreement_pairs", [])}
        rows = []
        for a, b in jl.agreement_pairs_due(draws):
            known = done.get((a, b, jl.draw_key(by[a]), jl.draw_key(by[b])))
            rows.append(known if known is not None else self.agreement_run(task, by[a], by[b]))
            log(f"agreement {task.id} draws {a} and {b}: {'same behaviour' if rows[-1]['agree'] else 'different'}")
        return rows

    def sandbox_env(self, task: jl.Task, tree: Path, home: Path) -> dict[str, str]:
        env = wave.sandbox_env(home, self.cache / "cargo_target" / slug(task.repo))
        real_home = Path(os.environ.get("HOME", str(Path.home())))
        if (real_home / ".elan" / "bin").is_dir():
            env["PATH"] = f"{real_home}/.elan/bin:" + env["PATH"]
            env["ELAN_HOME"] = str(real_home / ".elan")
        env["PYTHONPATH"] = f"{tree}:{tree}/src"
        return ow.job_environment({}, extra={**env, **dict(task.env)})  # re-checked: no provider key name

    def argv(self, task: jl.Task, cmd: tuple[str, ...]) -> list[str]:
        """The command with the task's own tool paths; ``{python}`` falls back to --test-python."""
        return jl.resolve_argv(task, cmd, str(self.args.test_python))

    def sandboxed(self, task: jl.Task, cmd: tuple[str, ...], tree: Path, home: Path, timeout_s: float,
                  roots: list[str], *, keep_output: bool = False) -> dict[str, Any]:
        rc, seconds, out = wave.sandboxed_raw(self.argv(task, cmd), cwd=tree, env=self.sandbox_env(task, tree, home),
                                              timeout_s=timeout_s, use_unshare=not self.args.no_unshare)
        tail = wave.scrub_text(out[-2500:]).scrubbed_text
        r = {"rc": rc, "seconds": seconds, "tail": jl.redact_public(tail, roots)[-1500:]}
        return {**r, "output": out} if keep_output else r

    @staticmethod
    def repair_text(output: str, roots: list[str]) -> str:
        """The failing lines of a whole tool output, scrubbed and with machine paths removed (loop 2, self-repair)."""
        return jl.failing_lines(jl.redact_public(wave.scrub_text(output).scrubbed_text, roots))

    def copy_tree(self, src: Path, dst: Path, task: jl.Task) -> None:
        run(["rsync", "-a", "--exclude", ".git", f"{src}/", f"{dst}/"], check=True, timeout=1800)
        for d in task.prepared_dirs:
            target = self.prepared_dir(task) / d
            if target.exists() and not (dst / d).exists():
                (dst / d).parent.mkdir(parents=True, exist_ok=True)
                (dst / d).symlink_to(target)
        # rsync keeps file times, and the cached worktree keeps the time of its checkout for every file no
        # candidate touched.  A build tool that goes by file times (cargo with the target directory the copies
        # share, make) could then take the binary built from another tree for this one.  So every copy gives the
        # time of the copy to the files a candidate may change and to the file the mutant changes.
        for rel in {*task.allowed_files, *([task.mutation.path] if task.mutation is not None else [])}:
            if (dst / rel).is_file():
                os.utime(dst / rel, None)

    def sandbox_gates(self, task: jl.Task, tree_src: Path, diff: str = "") -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Gates checks, acceptance, mutation on throw-away copies.  Returns (gates, command records)."""
        (self.cache / "sandbox").mkdir(parents=True, exist_ok=True)
        sb = Path(tempfile.mkdtemp(prefix=f"jl-{task.id}-", dir=str(self.cache / "sandbox")))
        roots = [str(sb), *self.roots()]
        gates: list[dict[str, Any]] = []
        commands: list[dict[str, Any]] = []
        try:
            tree, home = sb / "tree", sb / "home"
            home.mkdir()
            self.copy_tree(tree_src, tree, task)
            if not task.checks:
                gates.append(jl.gate("checks", "not_applicable", "the task declares no repository check"))
            failed = why = None
            keep = self.switches.self_repair is not None  # loop 2: the failing lines of the whole output, for a repair
            repair_text = ""
            for c in task.checks:
                r = self.sandboxed(task, c.cmd, tree, home, c.timeout_s, roots, keep_output=keep)
                output = r.pop("output", "")
                status = "passed" if r["rc"] == 0 else "failed"
                commands.append({"name": c.name, "kind": "check", "status": status, **r})
                if status == "failed":
                    failed = c.name
                    repair_text = self.repair_text(output, roots) if keep else ""
                    break
            new_files = jl.created_files(diff) if self.switches.lint_new_files and not failed else []
            for c in task.checks if new_files else ():  # A2 (loop 2): no allow-list on the files the edit creates
                second = jl.lint_new_files_cmd(c.cmd)
                if second is None:
                    continue
                r = self.sandboxed(task, tuple(second), tree, home, c.timeout_s, roots, keep_output=True)
                # decided on the parsed diagnostics: a finding in a new file fails; a non-zero exit caused only by
                # lints of base files does not; a pass that checked nothing (timeout, no diagnostic) fails
                bad, hits, reason = jl.second_pass_verdict(r["rc"], r.pop("output"), new_files)
                if hits:
                    r["tail"] = jl.redact_public("\n\n".join(hits), roots)[-1500:]
                commands.append({"name": f"{c.name} (new files, without the allow-list)", "kind": "check",
                                 "status": "failed" if bad else "passed", **r})
                if bad:
                    failed = c.name
                    why = (f"check '{c.name}' failed on the new file(s) {', '.join(new_files)}: {len(hits)} finding(s) "
                           "of a lint that its allow-list allows on the files of the base tree only") if hits else (
                        f"check '{c.name}': its second pass on the new file(s), without the allow-list, did not end "
                        f"normally ({reason})")
                    repair_text = r["tail"] if keep else ""
                    break
            if task.checks:
                why = why or (f"check '{failed}' failed" if failed else f"{len(task.checks)} check(s) passed")
                gates.append(jl.gate("checks", "failed" if failed else "passed", why,
                                     tail=commands[-1]["tail"][-600:] if failed else "",
                                     **({"repair_output": repair_text} if repair_text else {})))
            if failed:
                return gates, commands
            for rel, content in task.acceptance.files:
                (tree / rel).parent.mkdir(parents=True, exist_ok=True)
                (tree / rel).write_text(content)
            seen = keep and task.acceptance.visible  # a hidden acceptance output is never kept for a repair
            r = self.sandboxed(task, task.acceptance.cmd, tree, home, task.acceptance.timeout_s, roots, keep_output=seen)
            output = r.pop("output", "")
            ok = r["rc"] == 0
            commands.append({"name": "acceptance check", "kind": "acceptance", "status": "passed" if ok else "failed", **r})
            extra = {"repair_output": self.repair_text(output, roots)} if seen and not ok else {}
            gates.append(jl.gate("acceptance", "passed" if ok else "failed",
                                 "acceptance check passed" if ok else f"acceptance check failed (rc={r['rc']})",
                                 tail="" if ok else r["tail"][-600:], **extra))
            if not ok or task.mutation is None:
                return gates, commands
            mutant = sb / "mutant"
            self.copy_tree(tree, mutant, task)
            target = mutant / task.mutation.path
            mutated, refusal = jl.apply_mutation(task, target.read_text() if target.is_file() else None)
            if mutated is None:  # not_run when the candidate edited the region the mutant targets: never a pass
                gates.append(refusal)
                return gates, commands
            target.write_text(mutated)
            r = self.sandboxed(task, task.acceptance.cmd, mutant, home, task.acceptance.timeout_s, roots)
            killed = r["rc"] not in (0, None)
            detail = ("the new test fails on the mutant" if killed else
                      "timeout on the mutant" if r["rc"] is None else "the new test still passes on the mutant")
            commands.append({"name": "mutation check", "kind": "mutation",
                             "status": "passed" if killed else "failed", **r})
            gates.append(jl.gate("mutation", "passed" if killed else "failed", detail))
            return gates, commands
        finally:
            shutil.rmtree(sb, ignore_errors=True)

    # ---- deterministic tools after the edit (loop 2, switch ``post_edit_tools``)
    def tool_available(self, task: jl.Task, tool: str, tree: Path, home: Path, roots: list[str]) -> bool:
        argv = jl.tool_probe_argv(tool, task, str(self.args.test_python))
        if argv is None:
            return False
        key = ("probe", tuple(argv))
        if key in self._tool_memo:
            return True  # only a success is remembered: a probe that failed is run again for the next draw
        ok = self.sandboxed(task, tuple(argv), tree, home, jl.TOOL_TIMEOUT_S, roots)["rc"] == 0
        if ok:
            self._tool_memo[key] = True
        return ok

    def tool_commands(self, task: jl.Task, tool: str, files: list[str], tree: Path,
                      ) -> tuple[list[tuple[list[str], list[str]]], dict[str, str]]:
        """((command, the files it is for) for each command, files skipped with the reason).  ``cargo_fmt`` runs once
        per crate of the files."""
        py = str(self.args.test_python)
        if tool != "cargo_fmt":
            return [(jl.tool_argv(tool, task, files, py), list(files))], {}
        crates: dict[str, list[str]] = {}
        skipped = {}
        for f in files:
            manifest = jl.nearest_manifest(f, lambda c: (tree / c).is_file())
            if manifest is None:
                skipped[f] = "no Cargo.toml above the file"
            else:
                crates.setdefault(manifest, []).append(f)
        return [(jl.tool_argv(tool, task, fs, py, manifest=m), fs) for m, fs in sorted(crates.items())], skipped

    def base_clean(self, task: jl.Task, tool: str, rel: str, tree: Path, home: Path, roots: list[str],
                   changed: list[str], created: set[str]) -> bool | int | None:
        """Is the base version of an existing file clean for a tool (the tool ends normally and leaves it as it is)?
        Run on the base tree itself: a copy of ``tree`` with every file of the edit put back as it is at the base.
        Returns True (clean) or False (the tool changes it), or the exit code (None: a timeout) of a tool that did not
        end normally: an error, never kept for later draws."""
        key = (task.repo, task.base_sha, tool, rel, task.tools)
        if key in self._tool_memo:
            return bool(self._tool_memo[key])
        base = self.file_at_base(task, rel)
        check = tree.parent / f"base-{len(self._tool_memo)}-{tool}"
        self.copy_tree(tree, check, task)
        for f in changed:  # the pristine base: the junior's other edits out, its new files away
            if f in created:
                (check / f).unlink(missing_ok=True)
            else:
                (check / f).write_text(self.file_at_base(task, f) or "")
        error: list[int | None] = []
        for argv, _ in self.tool_commands(task, tool, [rel], check)[0]:
            r = self.sandboxed(task, tuple(argv), check, home, jl.TOOL_TIMEOUT_S, roots)
            if jl.tool_failed(tool, r["rc"]):
                error.append(r["rc"])
        clean = not error and (check / rel).read_text() == (base or "")
        shutil.rmtree(check, ignore_errors=True)
        if error:
            return error[0]
        self._tool_memo[key] = clean
        return clean

    def run_post_edit_tools(self, task: jl.Task, wt: Path, tools: tuple[str, ...]) -> list[dict[str, Any]]:
        """Run the tools on the files the staged edit changed, in a throw-away copy with no network; copy back the
        changed files only.  Returns one record per tool."""
        changed = run(["git", "diff", "--cached", "--name-only", "--no-renames"], cwd=wt).stdout.split()
        created = set(run(["git", "diff", "--cached", "--name-only", "--diff-filter=A"], cwd=wt).stdout.split())
        (self.cache / "sandbox").mkdir(parents=True, exist_ok=True)
        sb = Path(tempfile.mkdtemp(prefix=f"jl-tools-{task.id}-", dir=str(self.cache / "sandbox")))
        roots = [str(sb), *self.roots()]
        records: list[dict[str, Any]] = []
        try:
            tree, home = sb / "tree", sb / "home"
            home.mkdir()
            self.copy_tree(wt, tree, task)
            for tool in tools:
                files = jl.tool_files(tool, changed)
                rec: dict[str, Any] = {"tool": tool, "files": files, "skipped": {}, "status": "ran", "changed": False,
                                       "changed_files": [], "rc": None, "seconds": 0.0, "runs": []}
                records.append(rec)
                if not files:
                    rec["status"] = "no_file"
                    continue
                if not self.tool_available(task, tool, tree, home, roots):
                    rec["status"] = "not_available"
                    continue
                todo = []
                for f in files:
                    clean = True if f in created else self.base_clean(task, tool, f, tree, home, roots, changed, created)
                    if clean is True:
                        todo.append(f)
                    elif clean is False:
                        rec["skipped"][f] = "the base version of the file is not clean for this tool"
                    else:  # the tool itself failed on the base version: an error, not "not clean"
                        rec["skipped"][f] = f"the tool did not end normally on the base version of the file (rc={clean})"
                        rec["runs"].append({"files": [f], "rc": clean, "seconds": 0.0, "base": True})
                        rec["status"], rec["rc"] = "error", clean
                commands, skipped = self.tool_commands(task, tool, todo, tree) if todo else ([], {})
                rec["skipped"].update(skipped)
                if not commands:
                    rec["status"] = "error" if rec["status"] == "error" else "skipped"
                    continue
                before = {f: (tree / f).read_bytes() for f in todo}
                for argv, its_files in commands:
                    r = self.sandboxed(task, tuple(argv), tree, home, jl.TOOL_TIMEOUT_S, roots)
                    failed = jl.tool_failed(tool, r["rc"])
                    rec["runs"].append({"files": its_files, "rc": r["rc"], "seconds": r["seconds"],
                                        **({"tail": r["tail"][-400:]} if failed else {})})
                    rec["seconds"] = round(rec["seconds"] + r["seconds"], 1)
                    if failed:  # an error is never "no change": recorded, and what the command did is dropped
                        rec["status"] = "timeout" if r["rc"] is None else "error"
                        for f in its_files:
                            (tree / f).write_bytes(before[f])
                bad = [x["rc"] for x in rec["runs"] if jl.tool_failed(tool, x["rc"])]
                rec["rc"] = bad[0] if bad else rec["runs"][-1]["rc"]
                if bad and rec["status"] == "ran":
                    rec["status"] = "error"
                rec["changed_files"] = [f for f in todo if (tree / f).is_file() and (tree / f).read_bytes() != before[f]]
                rec["changed"] = bool(rec["changed_files"])
            # only the files a tool was allowed to change and did change: cargo fmt formats a whole crate, so a
            # file skipped as not clean at the base may be formatted in the copy; it is never copied back
            allowed = {f for rec in records for f in rec["changed_files"]}
            copied = [f for f in changed if f in allowed and (tree / f).is_file() and (wt / f).is_file()
                      and (tree / f).read_bytes() != (wt / f).read_bytes()]
            for f in copied:
                (wt / f).write_bytes((tree / f).read_bytes())
            if copied:
                run(["git", "add", "--", *copied], cwd=wt, check=True)
        finally:
            shutil.rmtree(sb, ignore_errors=True)
        return records

    def gate_text(self, task: jl.Task, text: str, *, kind: str = "proposal") -> dict[str, Any]:
        """Every gate for one candidate text.  Returns the fields to merge into its draw record.

        With the switch ``post_edit_tools`` (loop 2) the draw is gated twice when the tools change its diff: the
        model's own edit (kept under ``raw``) and the tool-fixed edit (the draw's own fields; success counts on it)."""
        tools = self.switches.post_edit_tools if kind == "proposal" else ()
        raw = self.gate_materialised(task, self.materialise(task, text, kind=kind))
        if not tools:
            return raw
        if not raw["diff"]:
            return {**raw, "post_edit_tools": [], "raw": {"same_as_fixed": True}}
        fixed_m = self.materialise(task, text, kind=kind, tools=tools)
        records = fixed_m.pop("post_edit_tools", [])
        if fixed_m["diff"] == raw["diff"]:
            return {**raw, "post_edit_tools": records, "raw": {"same_as_fixed": True}}
        fixed = self.gate_materialised(task, fixed_m)
        keep = ("passed", "failed_gate", "gates", "commands", "diff", "files", "added", "removed")
        return {**fixed, "post_edit_tools": records, "raw": {"same_as_fixed": False, **{k: raw[k] for k in keep}}}

    def gate_materialised(self, task: jl.Task, m: dict[str, Any]) -> dict[str, Any]:
        """The sandbox gates after ``materialise``, and the fields of a draw record."""
        gates, commands = m["gates"], []
        if gates[-1]["gate"] == "scope" and gates[-1]["status"] == "passed":
            more, commands = self.sandbox_gates(task, m["wt"], m["diff"])
            gates += more
        passed, failed = jl.draw_verdict(task, gates)
        return {"gates": gates, "commands": commands, "passed": passed, "failed_gate": failed, "gated": True,
                "diff": m["diff"], "files": m["files"], "added": m.get("added", 0), "removed": m.get("removed", 0),
                "result_classes": m.get("result_classes"),
                "title": m["title"], "rationale": m["rationale"], "gate_harness": self.code_fp,
                "gate_caps": {k: self.caps[k] for k in ("capped", "pids_max", "memory_max_bytes")},
                "gated_at": jl.iso_utc(now())}


# --------------------------------------------------------------------------- validate / freeze

def strict_report(args: argparse.Namespace, tasks: list[jl.Task]) -> list[str]:
    """--strict: say which tasks have neither ``acceptance.expect_base`` nor ``acceptance.tool_probe``."""
    found = jl.strict_warnings(tasks) if args.strict else []
    for w in found:
        print(f"WARNING: {w}", file=sys.stderr)
    return found


def load_switches(path: str | None) -> dict[str, Any] | None:
    """The switches of ``--switches FILE``, validated and with every switch written out; None without the option."""
    if not path:
        return None
    try:
        return jl.switches_dict(jl.parse_switches(json.loads(Path(path).read_text())))
    except (OSError, ValueError) as exc:  # SwitchError and a JSON error alike
        raise Refused(f"--switches {path}: {exc}") from exc


def load_fewshot(path: str | None, switches: dict[str, Any] | None) -> str | None:
    """The past successes of ``--fewshot-file``, normalised (one JSON object per line); None without the option.
    The option and the switch ``fewshot`` go together."""
    wanted = bool((switches or {}).get("fewshot"))
    if bool(path) != wanted:
        raise Refused("the switch fewshot and --fewshot-file go together")
    if not path:
        return None
    try:
        rows = jl.parse_fewshot_text(Path(path).read_text())
    except (OSError, UnicodeDecodeError, jl.TaskError) as exc:
        raise Refused(f"--fewshot-file {path}: {exc}") from exc
    return "".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in rows)


def cmd_validate(args: argparse.Namespace) -> int:
    try:
        tasks, sha = jl.load_tasks(Path(args.tasks))
        summary = jl.check_task_set(tasks, shape=args.shape, loop_size=args.loop_size)
    except jl.TaskError as exc:
        raise Refused(f"{args.tasks}: {exc}") from exc
    if args.shape != "dryrun":
        check_dryrun_receipt(args.dryrun_receipt, [t.id for t in tasks])
    found = strict_report(args, tasks)
    switches = load_switches(args.switches)
    print(json.dumps({"tasks_sha256": sha, **summary, **({"strict_warnings": found} if args.strict else {}),
                      **({"switches": switches} if switches is not None else {})}, indent=1))
    return jl.EXIT_OK


def cmd_draw_sets(args: argparse.Namespace) -> int:
    """Draw the anchor, reserve and pilot sets from an inventory with a fixed seed (no hand picking)."""
    rows = read_jsonl(Path(args.inventory))
    check_dryrun_receipt(args.dryrun_receipt, [r.get("id") for r in rows])
    try:
        out = jl.assign_sets(rows, seed=args.seed, anchor_per_repo=args.anchor_per_repo,
                             reserve_per_repo=args.reserve_per_repo, pilot_per_repo=args.pilot_per_repo)
        text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in out)
        summary = jl.check_task_set(jl.parse_tasks_text(text), shape=args.shape, loop_size=args.loop_size)
    except jl.TaskError as exc:
        raise Refused(f"{args.inventory}: {exc}") from exc
    if Path(args.out).exists():
        raise Refused(f"{args.out} exists: the draw is written once")
    Path(args.out).write_text(text)
    print(json.dumps({"seed": args.seed, "tasks_sha256": jl.sha256_bytes(text.encode()), **summary}, indent=1))
    return jl.EXIT_OK


def cmd_freeze(args: argparse.Namespace) -> int:
    try:
        tasks, sha = jl.load_tasks(Path(args.tasks))
        summary = jl.check_task_set(tasks, shape=args.shape, loop_size=args.loop_size)
    except jl.TaskError as exc:
        raise Refused(f"{args.tasks}: {exc}") from exc
    dry = check_dryrun_receipt(args.dryrun_receipt, [t.id for t in tasks]) if args.shape != "dryrun" else None
    found = strict_report(args, tasks)
    switches = load_switches(args.switches)
    fewshot_text = load_fewshot(args.fewshot_file, switches)
    fewshot = None if fewshot_text is None else {"sha256": jl.sha256_bytes(fewshot_text.encode()),
                                                 "rows": len(fewshot_text.splitlines())}
    run_dir = run_dir_for(args, summary["loop"], dryrun=args.shape == "dryrun")
    lock_path = run_dir / "tasks.lock.json"
    old = read_json(lock_path)
    code_fp = jl.harness_fingerprint(HARNESS_FILES)
    if old is not None:
        called = (run_dir / "draws").exists() and any((run_dir / "draws").iterdir())
        # both None for a run of loop 1
        same_switches = old.get("switches") == switches and old.get("fewshot") == fewshot
        if old.get("tasks_sha256") == sha and same_switches:
            if called or old.get("harness_code_sha256") == code_fp:
                log(f"already frozen with this task file ({sha[:12]}) in {run_dir}")
                return jl.EXIT_OK
            # same file, other harness code, no junior call yet: the lock must name the harness that will run
            log(f"same task file ({sha[:12]}), but the harness code changed since the freeze and the junior was not "
                "called yet: frozen again. Run 'selfcheck' again.")
        elif called:
            raise Refused("the junior was already called for this run: the task file and the switches cannot change "
                          "any more")
        elif not args.refreeze:
            what = "another task file" if old.get("tasks_sha256") != sha else "other switches"
            raise Refused(f"{run_dir} is frozen with {what}; pass --refreeze (allowed before any junior call)")
    if args.dry_run:
        log(f"dry run: would freeze {len(tasks)} tasks ({sha[:12]}) into {run_dir}")
        return jl.EXIT_OK
    run_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(args.tasks, run_dir / "tasks.frozen.jsonl")
    record = jl.freeze_record(sha, summary, code_fp, now(), switches=switches)
    (run_dir / FEWSHOT_FILE).unlink(missing_ok=True)
    if fewshot_text is not None:
        (run_dir / FEWSHOT_FILE).write_text(fewshot_text)
        record["fewshot"] = fewshot
    record["resource_caps"] = caps()
    if args.strict:
        record["strict_warnings"] = found
    if dry is not None:
        record["no_task_of_dryrun_receipt"] = dry["receipt_sha256"]
    write_json(lock_path, record)
    for stale in ("selfcheck.json",):
        (run_dir / stale).unlink(missing_ok=True)
    log(f"froze {len(tasks)} tasks, sha256 {sha}, into {run_dir}")
    return jl.EXIT_OK


# --------------------------------------------------------------------------- prepare / selfcheck

def cmd_prepare(args: argparse.Namespace) -> int:
    """Trusted set-up on the base tree (for example ``cargo fetch`` or a Lean cache download).
    The commands come from the frozen task file and run on the repository's own base commit."""
    loop = Loop(args)
    groups: dict[tuple[str, str], list[jl.Task]] = {}
    for t in loop.pick():
        if t.prepare:
            groups.setdefault((t.repo, t.base_sha), []).append(t)
    results = {}
    for (repo, sha), tasks in sorted(groups.items()):
        cmds = list(dict.fromkeys(c for t in tasks for c in t.prepare))
        dest = loop.prepared_dir(tasks[0])
        if args.dry_run:
            log(f"dry run: would prepare {repo}@{sha[:12]} with {[c.name for c in cmds]}")
            continue
        loop.lock_cache()
        wt = loop.worktree(tasks[0])
        if not dest.exists():
            dest.mkdir(parents=True)
            run(["rsync", "-a", "--exclude", ".git", f"{wt}/", f"{dest}/"], check=True, timeout=1800)
        env = {"PATH": f"{Path.home()}/.elan/bin:{Path.home()}/.cargo/bin:/usr/local/bin:/usr/bin:/bin",
               "HOME": str(Path.home()), "LANG": "C.UTF-8", "CUDA_VISIBLE_DEVICES": ""}
        rows = []
        for c in cmds:
            owner = next(t for t in tasks if c in t.prepare)  # the task whose tool paths the command uses
            cp = run(loop.argv(owner, c.cmd), cwd=dest, timeout=c.timeout_s, env=env)
            rows.append({"name": c.name, "rc": cp.returncode})
            log(f"prepare {repo}@{sha[:12]}: {c.name} rc={cp.returncode}")
        results[f"{repo}@{sha[:12]}"] = rows
    if not args.dry_run:
        write_json(loop.run_dir / "prepare.json", {"prepared_at": jl.iso_utc(now()), "results": results,
                                                   "resource_caps": loop.caps})
    bad = [k for k, rows in results.items() if any(r["rc"] != 0 for r in rows)]
    if bad:
        raise Refused(f"prepare failed for {bad}")
    return jl.EXIT_OK


def tool_problems(loop: Loop, task: jl.Task, tree: Path, path_env: str) -> tuple[list[str], dict[str, str]]:
    """Tools a task needs and that are not there: a declared tool path, the interpreter behind
    ``{python}``, the program of a check, of a tool probe or of the acceptance check.  Without them
    a failure on the base tree would prove nothing.  Returns (problems, the resolved tool paths)."""
    problems: list[str] = []
    tools = dict(task.tools)
    used = set().union(*(jl.placeholders(cmd) for _, cmd in jl.task_commands(task)))
    if "python" in used and "python" not in tools:
        tools["python"] = str(loop.args.test_python)
    for name, path in sorted(tools.items()):
        if not is_executable(path):
            problems.append(f"tool {{{name}}} = {path} is not an executable file on this machine")
    for label, cmd in jl.task_commands(task):
        if label.startswith("prepare"):
            continue  # run by 'prepare', outside the sandbox, with its own PATH; its return code is recorded there
        program = loop.argv(task, cmd)[0]
        found = is_executable(tree / program) if "/" in program else shutil.which(program, path=path_env) is not None
        if not found and program not in tools.values():
            problems.append(f"{label}: {program} is not an executable on this machine, so its failure on the base "
                            "tree would prove nothing")
    return problems, tools


def post_edit_tool_problems(loop: Loop, task: jl.Task, tree: Path, home: Path, roots: list[str]) -> list[str]:
    """Loop 2, switch ``post_edit_tools``: every switched-on tool that would run on a file of the task must be in
    the task's own environment (``{python} -m ruff`` or ``tools.ruff``; ``tools.cargo``, or ``cargo`` on the
    sandbox's PATH when the task's environment names a ``CARGO_`` variable).  Otherwise the tool would do nothing,
    draw after draw, and "junior + tools" would measure the junior alone."""
    problems = []
    for tool in jl.tools_needed(task, loop.switches):
        argv = jl.tool_probe_argv(tool, task, str(loop.args.test_python))
        if argv is None:
            problems.append(f"post-edit tool {tool}: the task names no cargo (tools.cargo, or a CARGO_ variable in env)")
            continue
        r = loop.sandboxed(task, tuple(argv), tree, home, jl.PROBE_TIMEOUT_S, roots)
        if r["rc"] != 0:
            problems.append(f"post-edit tool {tool}: '{' '.join(argv[-3:])}' does not run in the task's environment "
                            f"(rc={r['rc']})")
    return problems


def selfcheck_task(loop: Loop, task: jl.Task) -> dict[str, Any]:  # noqa: C901 - one flat list of rules
    problems: list[str] = []
    files = loop.prompt_files(task)
    built = loop.build_prompt(task)
    extra: dict[str, Any] = {"prompt_extras": built["extras"]} if "extras" in built else {}
    if not built["leaves_room_for_correction"]:
        problems.append(f"prompt of about {built['estimated_tokens']} tokens does not fit the budget of "
                        f"{built['budget_tokens']} minus {jl.CORRECTION_RESERVE_TOKENS} kept for the correction round "
                        f"(context {loop.args.num_ctx}, answer {loop.args.num_predict})")
    for c in task.context_files:
        if files.get(c.path) is None:
            problems.append(f"context file {c.path} does not exist at the base commit")
    gap = jl.doc_check_gap(task) if loop.switches.doc_check != "off" else None
    if gap:  # A3 (loop 2): refused only on the word 'refuse', and never for a frozen anchor or reserve task
        if loop.switches.doc_check == "refuse" and task.role not in ("anchor", "reserve"):
            problems.append(gap)
        else:
            extra["warnings"] = [gap]
    problems += jl.range_problems(task, files)
    if task.mutation is not None:
        source = loop.file_at_base(task, task.mutation.path)
        if source is None or source.count(task.mutation.search) != 1:
            problems.append(f"the mutation search text is not found exactly once in {task.mutation.path}")
    wt = loop.worktree(task)
    (loop.cache / "sandbox").mkdir(parents=True, exist_ok=True)
    sb = Path(tempfile.mkdtemp(prefix=f"jl-self-{task.id}-", dir=str(loop.cache / "sandbox")))
    roots = [str(sb), *loop.roots()]
    commands: list[dict[str, Any]] = []
    try:
        tree, home = sb / "tree", sb / "home"
        home.mkdir()
        loop.copy_tree(wt, tree, task)
        missing_tools, extra["tools"] = tool_problems(loop, task, tree, loop.sandbox_env(task, tree, home)["PATH"])
        if loop.switches.post_edit_tools:
            missing_tools += post_edit_tool_problems(loop, task, tree, home, roots)
        if missing_tools:  # nothing is run: every command would fail for the wrong reason
            return {"ok": False, "problems": problems + missing_tools, "commands": commands,
                    "estimated_prompt_tokens": built["estimated_tokens"], **extra}
        for c in task.checks:
            r = loop.sandboxed(task, c.cmd, tree, home, c.timeout_s, roots)
            commands.append({"name": c.name, "kind": "check", **r})
            if r["rc"] != 0:
                problems.append(f"repository check '{c.name}' does not pass on the base tree (rc={r['rc']})")
        for i, probe in enumerate(task.acceptance.tool_probe, 1):
            r = loop.sandboxed(task, probe, tree, home, min(jl.PROBE_TIMEOUT_S, task.acceptance.timeout_s), roots)
            commands.append({"name": f"tool probe {i}", "kind": "tool_probe", **r})
            if r["rc"] != 0:
                problems.append(f"tool probe {i} does not succeed on the base tree (rc={r['rc']}): a tool of the "
                                "acceptance check is missing, so its failure would prove nothing")
        for rel, content in task.acceptance.files:
            (tree / rel).parent.mkdir(parents=True, exist_ok=True)
            (tree / rel).write_text(content)
        r = loop.sandboxed(task, task.acceptance.cmd, tree, home, task.acceptance.timeout_s, roots, keep_output=True)
        output = r.pop("output")
        commands.append({"name": "acceptance check", "kind": "acceptance", **r})
        if r["rc"] == 0:
            problems.append("the acceptance check already passes on the base tree (it would accept no change at all)")
        elif r["rc"] is None:
            problems.append("the acceptance check timed out on the base tree")
        else:
            unmatched = jl.expect_base_missing(task, output)
            if task.acceptance.expect_base:
                extra["expect_base"] = {"patterns": len(task.acceptance.expect_base), "unmatched": unmatched}
            if unmatched:
                problems.append("acceptance fails on the base tree for another reason than the designed one: its "
                                f"output does not match acceptance.expect_base {unmatched}")
            elif r["rc"] in (126, 127) and not task.acceptance.expect_base:
                problems.append(f"the acceptance command could not start on the base tree (rc={r['rc']}: not found "
                                "or not executable): its failure proves nothing")
        if task.agreement is not None:  # two copies of the base tree must agree, or the check proves nothing
            both = sb / "agreement"
            loop.copy_tree(wt, both, task)
            loop.copy_tree(wt, both / jl.AGREEMENT_OTHER_DIR, task)
            for rel, content in task.agreement.files:
                (both / rel).parent.mkdir(parents=True, exist_ok=True)
                (both / rel).write_text(content)
            r = loop.sandboxed(task, task.agreement.cmd, both, home, task.agreement.timeout_s, roots)
            commands.append({"name": "agreement check (base against base)", "kind": "agreement", **r})
            if r["rc"] != 0:
                problems.append(f"the agreement command does not exit 0 on the base tree against itself (rc={r['rc']}): "
                                "two identical trees must agree, so it could never join two candidates")
    finally:
        shutil.rmtree(sb, ignore_errors=True)
    return {"ok": not problems, "problems": problems, "estimated_prompt_tokens": built["estimated_tokens"],
            "commands": commands, **extra}


def cmd_selfcheck(args: argparse.Namespace) -> int:
    loop = Loop(args)
    tasks = loop.pick()
    if args.dry_run:
        for t in tasks:
            log(f"dry run: would check {t.id}: {len(t.checks)} repository check(s) must pass and the acceptance "
                f"check must fail on {t.repo}@{t.base_sha[:12]}")
        return jl.EXIT_OK
    loop.lock_cache()
    path = loop.run_dir / "selfcheck.json"
    record = read_json(path) or {}
    if record.get("tasks_sha256") != loop.lock["tasks_sha256"]:
        record = {"tasks_sha256": loop.lock["tasks_sha256"], "results": {}}
    record["settings"] = {"num_ctx": args.num_ctx, "num_predict": args.num_predict}
    record["resource_caps"] = loop.caps
    for t in tasks:
        t0 = time.time()
        try:
            record["results"][t.id] = selfcheck_task(loop, t)
        except (RuntimeError, OSError) as exc:
            record["results"][t.id] = {"ok": False, "problems": [f"{type(exc).__name__}: {exc}"[:400]]}
        except subprocess.TimeoutExpired as exc:  # a git or rsync command: recorded, then the whole command stops
            record["results"][t.id] = {"ok": False, "problems": [f"timeout: {exc}"[:400]]}
            record["checked_at"] = jl.iso_utc(now())
            write_json(path, record)
            raise
        record["results"][t.id]["seconds"] = round(time.time() - t0, 1)
        res = record["results"][t.id]
        log(f"selfcheck {t.id}: {'ok' if res['ok'] else 'PROBLEM: ' + '; '.join(res['problems'])}")
        record["checked_at"] = jl.iso_utc(now())
        write_json(path, record)
    bad = [t.id for t in tasks if not record["results"][t.id]["ok"]]
    if bad:
        raise Refused(f"selfcheck failed for {len(bad)} task(s): {bad}. Fix the task file and freeze again.")
    log(f"selfcheck ok for {len(tasks)} task(s)")
    return jl.EXIT_OK


def require_selfcheck(loop: Loop, tasks: list[jl.Task]) -> None:
    record = read_json(loop.run_dir / "selfcheck.json") or {}
    if record.get("tasks_sha256") != loop.lock["tasks_sha256"]:
        raise Refused("no selfcheck for this frozen task file: run 'selfcheck' first")
    bad = [t.id for t in tasks if not record.get("results", {}).get(t.id, {}).get("ok")]
    if bad:
        raise Refused(f"selfcheck missing or failed for: {bad}")


# --------------------------------------------------------------------------- attempt

def run_config(loop: Loop, digest: str, k: int) -> dict[str, Any]:
    """The generation settings.  The first run of a loop freezes them; a later difference is recorded."""
    a = loop.args
    cfg = {"model": a.model, "model_digest": digest, "k": k, "num_ctx": a.num_ctx, "num_predict": a.num_predict,
           "temperatures": [float(x) for x in a.temperatures.split(",")], "seed_base": a.seed_base,
           "think": a.think, "num_gpu": a.num_gpu, "system_prompt_sha256": jl.sha256_bytes(jl.JUNIOR_SYSTEM_PROMPT.encode()),
           "selection_rule": jl.AGREEMENT_RULE}
    switches = (getattr(loop, "lock", None) or {}).get("switches")
    if switches is not None:  # loop 2 on; a run frozen without switches keeps the dictionary of loop 1
        cfg["switches"] = dict(switches)
    return cfg


def selection_rule(loop: Loop) -> str:
    """The selection rule of this run.  It is frozen with the generation settings at the first model call.
    A run whose ``run_config.json`` has no ``selection_rule`` was started before the agreement control: it
    keeps ``first_passing``, so one run never mixes two rules."""
    cfg = read_json(loop.run_dir / "run_config.json")
    return jl.AGREEMENT_RULE if cfg is None else str(cfg.get("selection_rule", jl.FIRST_PASSING_RULE))


def corrections_for(loop: Loop, tasks: list[jl.Task]) -> dict[str, jl.Correction]:
    """Tasks that get a second try, with what the junior is told.  Needs a valid review of attempt 1."""
    missing, out = [], {}
    for t in tasks:
        if t.role == "anchor":
            continue  # the anchor set measures the direct rate only
        sel = loop.selection(t.id, 1)
        if sel is None:
            raise Refused(f"task {t.id}: attempt 1 is not finished")
        review = loop.checked_review(t, 1)
        if review is None:
            missing.append(t.id)
            continue
        if sel["selected"] is not None and review.verdict == "ok":
            continue
        draws = loop.reviewed_draws(t.id, 1)
        previous = next((d for d in draws if d["candidate"] == sel["selected"]), None) or jl.furthest_draw(draws)
        out[t.id] = jl.Correction(previous_answer=(previous or {}).get("text", ""),
                                  mechanical=jl.mechanical_summary(t, previous), feedback=review.feedback)
    if missing:
        raise Refused(f"{loop.reviews_file(1).name} has no row for: {missing}")
    return out


def planned_draws(loop: Loop, tasks: list[jl.Task], attempt: int) -> list[tuple[jl.Task, int]]:
    return [(t, i) for t in tasks for i in range(loop.k_for(t)) if not loop.draw_path(t.id, attempt, i).exists()]


def planned_rounds(loop: Loop, tasks: list[jl.Task]) -> tuple[list[tuple[jl.Task, int]], dict[str, int], dict[str, jl.Repair]]:
    """Attempt 1 of a run with self-repair (loop 2): the draws still to make, each task in its current round, and what
    a mechanical attempt is told.  A round is decided (repair due or not) by ``select_and_prepare_reviews``."""
    sr = loop.switches.self_repair
    assert sr is not None
    plan: list[tuple[jl.Task, int]] = []
    rounds: dict[str, int] = {}
    repairs: dict[str, jl.Repair] = {}
    for t in tasks:
        if loop.selection(t.id, 1) is not None:
            continue
        have = loop.rounds(t.id)
        decided = loop.repair_decisions(t.id)
        cur = len(have) - 1
        if cur == 0 and len(have[0]) < loop.k_for(t):
            target, k = 0, loop.k_for(t)
        elif cur >= 1 and len(have[cur]) < sr.draws:
            target, k = cur, sr.draws  # a repair round that was cut short
        elif decided.get(cur, {}).get("due"):
            target, k = cur + 1, sr.draws
        else:
            continue  # the round is complete and not decided yet: the gates and the selection come first
        if target:
            how = decided[target - 1]
            before = loop.round_draws(t.id, target - 1)
            previous = next((d for d in before if d["candidate"] == how.get("from_candidate")), None) or {}
            repairs[t.id] = jl.Repair(previous_answer=str(previous.get("text", "")), output=str(how.get("output", "")),
                                      attempt=target + 1, max_total=sr.max_total)
        rounds[t.id] = target
        plan += [(t, i) for i in range(k) if not loop.draw_path(t.id, 1, i, target).exists()]
    return plan, rounds, repairs


def stop_reason(hard_stop: dt.datetime, margin_s: float) -> str | None:
    if PAUSE_FILE.exists():
        return "PAUSE file present"
    if (hard_stop - now()).total_seconds() < margin_s:
        return "hard stop reached"
    return None


def generate(loop: Loop, attempt: int, plan: list[tuple[jl.Task, int]], corrections: dict[str, jl.Correction],
             hard_stop: dt.datetime, k: int, *, rounds: dict[str, int] | None = None,
             repairs: dict[str, jl.Repair] | None = None) -> tuple[int, dict[str, Any]]:
    """Model calls only.  The GPU lease is held from the first call to the unload and for nothing else.
    ``rounds`` and ``repairs`` (loop 2, self-repair): the round of attempt 1 each task is in, and what a mechanical
    attempt is told."""
    rounds, repairs = rounds or {}, repairs or {}
    a = loop.args
    summary: dict[str, Any] = {"attempt": attempt, "planned_draws": len(plan), "draws_made": 0,
                               "started": jl.iso_utc(now()), "hard_stop": jl.iso_utc(hard_stop),
                               "resource_caps": loop.caps}
    prompts: dict[str, dict[str, Any]] = {}
    lease = None
    client: Any = None
    loaded = False
    digest = "fake"
    t_lease = None
    made_before = 0
    try:
        # prompts first (CPU and network), so the GPU is held for model work only
        for t in {t.id: t for t, _ in plan}.values():
            prompts[t.id] = loop.build_prompt(t, corrections.get(t.id), repairs.get(t.id))
            rnd = rounds.get(t.id, 0)
            pf = loop.run_dir / "prompts" / t.id / (f"a{attempt}r{rnd}.txt" if rnd else f"a{attempt}.txt")
            pf.parent.mkdir(parents=True, exist_ok=True)
            pf.write_text(prompts[t.id]["prompt"])
        if a.fake_responses:
            sys.path.insert(0, str(_HERE.parent / "tests"))
            from fake_ow_model import fake_client  # tests only: scripted transport, same client class
            client = fake_client(Path(a.fake_responses), a.model, request_log=loop.run_dir / "requests.jsonl")
            client.num_ctx = a.num_ctx
            why = stop_reason(hard_stop, a.min_draw_seconds)
            if why:
                summary["never_started"] = why
                return jl.EXIT_NEVER_STARTED, summary
        else:
            lease = wave.Lease(HOLDER)
            ok, why = jl.gpu_start_decision(
                holder=HOLDER, lease_status=lease.mod.status(), resident=wave.loaded_models(a.ollama_url),
                model=a.model, free_mib=wave.nvidia_free_mib(), pause=PAUSE_FILE.exists(), now=now(),
                hard_stop=hard_stop, min_seconds=a.min_draw_seconds)
            if not ok:
                summary["never_started"] = why
                return jl.EXIT_NEVER_STARTED, summary
            digest = wave.model_digest(a.ollama_url, a.model)
            ttl = int((hard_stop - now()).total_seconds() + 600)
            if not lease.acquire(ttl, 0, f"junior PR loop {loop.loop} attempt {attempt} ({a.model})"):
                summary["never_started"] = f"GPU lease busy: {lease.mod.status()}"
                return jl.EXIT_NEVER_STARTED, summary
            t_lease = time.time()
            client = ow.LocalOllamaClient(a.ollama_url, a.model, num_ctx=a.num_ctx, keep_alive="10m",
                                          request_log=loop.run_dir / "requests.jsonl")
            loaded = True
            # the first load of the model took about 190 s on the T4 (measurement of 24 Dec): leave room
            client.chat("Reply with OK.", "OK?", timeout_s=900, tag="warmup", num_predict=8, think=think_flag(a))
            free = wave.nvidia_free_mib()
            summary["vram_free_after_load_mib"] = free
            if free < jl.VRAM_FLOOR_MIB:
                summary["never_started"] = f"free VRAM {free} MiB under the {jl.VRAM_FLOOR_MIB} MiB floor after load"
                return jl.EXIT_NEVER_STARTED, summary
        config = run_config(loop, digest, k)
        frozen_cfg = read_json(loop.run_dir / "run_config.json")
        if frozen_cfg is None:
            write_json(loop.run_dir / "run_config.json", config)
        elif frozen_cfg != config:
            summary["run_config_changed"] = True  # recorded: the receipt then says the harness changed
        fingerprint = jl.config_fingerprint(loop.code_fp, config)
        summary["model_digest"], summary["harness"] = digest, fingerprint
        extra = {"num_gpu": a.num_gpu} if a.num_gpu is not None else None
        for task, i in plan:
            why = stop_reason(hard_stop, a.min_draw_seconds)
            if lease is not None and why is None:
                free = wave.nvidia_free_mib()
                foreign = sorted(m for m in wave.loaded_models(a.ollama_url) if m != a.model)
                if free < jl.VRAM_FLOOR_MIB:
                    why = f"free VRAM {free} MiB under the floor"
                elif foreign:
                    why = f"another Ollama model became resident: {foreign}"
                elif not lease.mod.try_acquire(HOLDER, f"junior PR loop {loop.loop}",
                                               int((hard_stop - now()).total_seconds() + 600), pid=os.getpid()):
                    why = "lost the GPU lease"
            if why:
                summary["stopped"] = why
                return jl.EXIT_PARTIAL, summary
            built = prompts[task.id]
            rnd = rounds.get(task.id, 0)
            physical = attempt  # loop 1: attempts 1 and 2
            if loop.switches.self_repair is not None:  # loop 2: attempts 1 to 5; the number also sets the seed
                physical = rnd + 1 if attempt == 1 else jl.feedback_attempt_number(loop.selection(task.id, 1))
            params = jl.draw_params(physical, i, seed_base=a.seed_base, temperatures=config["temperatures"])
            draw: dict[str, Any] = {
                "task_id": task.id, "attempt": attempt, "candidate": i, "source": "junior", **params,
                "model": a.model, "model_digest": digest, "harness": fingerprint,
                "num_ctx": a.num_ctx, "num_predict": a.num_predict,
                "prompt_sha256": built["prompt_sha256"], "estimated_prompt_tokens": built["estimated_tokens"],
                "dropped_previous_answer": built["dropped_previous_answer"], "judge_score": None,
                "gates": [], "gated": False, "passed": False, "failed_gate": None, "text": "",
                "tokens": {"prompt": 0, "completion": 0}, "model_seconds": 0.0}
            if "extras" in built:  # what the switches of loop 2 added to the prompt (absent in loop 1)
                draw["prompt_extras"] = built["extras"]
            if loop.switches.self_repair is not None:
                draw.update(repair_round=rnd, physical_attempt=physical,
                            attempt_kind="first" if physical == 1 else "mechanical" if attempt == 1 else "feedback")
            think = think_flag(a)
            if loop.switches.think_for:  # loop 2: thinking for some categories only, recorded per draw
                think = jl.think_for(task, loop.switches, think)
                draw["think"] = think
            if not built["fits"]:
                draw.update(gates=[jl.gate("prompt", "failed", f"about {built['estimated_tokens']} tokens for a budget "
                                                                 f"of {built['budget_tokens']}: the model was not called")],
                            gated=True, failed_gate="prompt")
            else:
                r = client.chat(jl.JUNIOR_SYSTEM_PROMPT, built["prompt"],
                                timeout_s=max(30.0, min(a.draw_timeout, (hard_stop - now()).total_seconds())),
                                temperature=params["temperature"], seed=params["seed"], num_predict=a.num_predict,
                                think=think, extra_options=extra,
                                tag=f"{task.id}:a{attempt}" + (f"r{rnd}" if rnd else "") + f":c{i}")
                text, thinking = jl.strip_thinking(r.text)
                draw.update(text=text, thinking_chars=thinking, done_reason=r.done_reason,
                            truncated=r.done_reason == "length" or r.completion_tokens >= a.num_predict,
                            tokens={"prompt": r.prompt_tokens, "completion": r.completion_tokens},
                            model_seconds=r.seconds)
            draw["generated_at"] = jl.iso_utc(now())
            write_json(loop.draw_path(task.id, attempt, i, rnd), draw)
            summary["draws_made"] += 1
        return jl.EXIT_OK, summary
    except ow.PolicyViolation as exc:  # for example Ollama answered with another model: a hard refusal
        summary["error"] = str(exc)[:300]
        raise Refused(f"model client refused: {exc}") from exc
    except (OSError, RuntimeError, ValueError) as exc:  # Ollama or nvidia-smi out of reach, a timeout
        summary["error"] = f"{type(exc).__name__}: {exc}"[:300]
        if summary["draws_made"] > made_before:
            summary["stopped"] = summary["error"]
            return jl.EXIT_PARTIAL, summary
        summary["never_started"] = summary["error"]
        return jl.EXIT_NEVER_STARTED, summary
    finally:
        if loaded:
            try:
                client.unload()
                summary["unloaded"] = True
            except Exception as exc:  # noqa: BLE001 - reported; the lease still ends with this process
                summary["unload_error"] = str(exc)[:300]
        if lease is not None and lease.held:
            lease.release()
        if t_lease is not None:
            summary["lease_seconds"] = round(time.time() - t_lease, 1)
        summary["finished"] = jl.iso_utc(now())
        loop.phase_summary(f"generate-a{attempt}", summary)


def think_flag(args: argparse.Namespace) -> bool | None:
    return {"off": False, "on": True, "omit": None}[args.think]


def gate_draws(loop: Loop, tasks: list[jl.Task], attempt: int, hard_stop: dt.datetime) -> str | None:
    """CPU only: run the gates on every draw that has none yet.  Returns a stop reason or None."""
    for t in tasks:
        draws = [d for rnd in loop.rounds(t.id) for d in rnd] if attempt == 1 else loop.draws(t.id, attempt)
        for d in draws:
            if d.get("gated"):
                continue
            why = stop_reason(hard_stop, 0.0)
            if why:
                return why
            d.update(loop.gate_text(t, d["text"]))
            rnd = int(d.get("repair_round") or 0)
            write_json(loop.draw_path(t.id, attempt, int(d["candidate"]), rnd), d)
            log(f"gate {t.id} a{attempt}{f'r{rnd}' if rnd else ''} c{d['candidate']}: "
                f"{'passed' if d['passed'] else 'stopped at ' + str(d['failed_gate'])}")
    return None


def round_to_review(loop: Loop, t: jl.Task, attempt: int) -> tuple[list[dict[str, Any]], int, dict[str, Any] | None] | None:
    """(the draws to select from, their repair round, the repair decision) once they are all gated; None before.
    Without self-repair, or at attempt 2: the draws of the attempt, round 0, no decision.  With self-repair at
    attempt 1 (loop 2): the last round; when a mechanical attempt is due, the draws are not selected yet (None)."""
    if attempt != 1 or loop.switches.self_repair is None:
        draws = loop.draws(t.id, attempt)
        ready = len(draws) >= loop.k_for(t) and all(d.get("gated") for d in draws)
        return (draws, 0, None) if ready else None
    have = loop.rounds(t.id)
    cur = len(have) - 1
    draws = have[cur]
    if len(draws) < (loop.k_for(t) if cur == 0 else loop.switches.self_repair.draws) \
            or not all(d.get("gated") for d in draws):
        return None
    decision = loop.repair_decisions(t.id).get(cur)
    if decision is None:
        decision = jl.repair_decision(t, have, loop.switches)
        best = jl.furthest_draw(draws)
        decision.update(from_candidate=None if best is None else int(best["candidate"]), decided_at=jl.iso_utc(now()))
        loop.record_repair_decision(t.id, decision)
        log(f"repair {t.id} after attempt {cur + 1}: {'due' if decision['due'] else 'no'} ({decision['why']})")
    return None if decision["due"] else (draws, cur, decision)


def select_and_prepare_reviews(loop: Loop, tasks: list[jl.Task], attempt: int, k: int) -> list[str]:
    """Pick the junior candidate of every finished task and write its review file.  The agreement control
    groups the passing draws and gives each its status; it is CPU work and calls no model.  A judge score,
    when given, is recorded and only orders candidates that already passed the gates.  With self-repair (loop 2)
    a task of attempt 1 is finished when its mechanical attempts are over; the review is about its last round."""
    scores = jl.parse_judge_scores(read_jsonl(Path(loop.args.judge_scores))) if loop.args.judge_scores else {}
    reviewed = loop.reviews(attempt)
    rule = selection_rule(loop)
    ready: list[str] = []
    for t in tasks:
        found = round_to_review(loop, t, attempt)
        if found is None:
            continue
        draws, rnd, decision = found
        if t.id not in reviewed:  # a reviewed selection is never changed
            # a judge row names the attempt; with self-repair (loop 2) the physical attempt (1 to 5), so that the
            # draws of two rounds of attempt 1 never share a key
            task_scores = {int(d["candidate"]): scores[key] for d in draws
                           for key in [(t.id, int(d.get("physical_attempt") or attempt), int(d["candidate"]))]
                           if key in scores}
            for d in draws:
                score = task_scores.get(int(d["candidate"]))
                if score is not None and d.get("judge_score") != score:
                    d["judge_score"] = score
                    write_json(loop.draw_path(t.id, attempt, int(d["candidate"]), rnd), d)
            pairs = loop.agreement_pairs(t, draws, loop.selection(t.id, attempt)) if rule == jl.AGREEMENT_RULE else []
            sel = jl.select_candidate(draws, task_scores or None, rule=rule, pairs=pairs)
            if rule == jl.AGREEMENT_RULE:
                sel["agreement_pairs"] = pairs
                for d in draws:  # every draw record says where it stands; a draw that did not pass has None
                    record = jl.agreement_status(sel["groups"], int(d["candidate"]))
                    if d.get("agreement", "unset") != record:
                        d["agreement"] = record
                        write_json(loop.draw_path(t.id, attempt, int(d["candidate"]), rnd), d)
            if decision is not None:  # loop 2: which round is reviewed, and why the repairs stopped
                sel.update(repair_round=rnd, physical_attempt=rnd + 1, repair_stop=decision["why"])
            write_json(loop.selection_path(t.id, attempt), {"task_id": t.id, "attempt": attempt, **sel})
            history = [d for r in loop.rounds(t.id)[:rnd] for d in r] if rnd else []
            md = loop.run_dir / "reviews" / f"attempt{attempt}" / f"{t.id}.md"
            md.parent.mkdir(parents=True, exist_ok=True)
            md.write_text(jl.review_markdown(t, attempt, draws, sel, history))
        ready.append(t.id)
    rows = [jl.review_template_row(loop.by_id[tid], attempt, loop.selection(tid, attempt)["selected"]) for tid in ready]
    (loop.run_dir / f"reviews_attempt{attempt}.template.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows))
    return ready


def cmd_attempt(args: argparse.Namespace) -> int:
    for key in ow.frontier_keys_present(dict(os.environ)):
        raise Refused(f"provider credential variable present in the environment: {key} (start with env -i)")
    if bool(args.fake_responses) != bool(args.no_gpu):
        raise Refused("--fake-responses and --no-gpu go together (tests only)")
    try:
        hard_stop = jl.parse_utc(args.hard_stop)
        ow.assert_local_base_url(args.ollama_url)
    except ValueError as exc:
        raise Refused(str(exc)) from exc
    loop = Loop(args)
    tasks = loop.pick()
    attempt = args.attempt
    k = loop.k()  # frozen by the first run of the loop
    corrections: dict[str, jl.Correction] = {}
    if attempt == 2:
        corrections = corrections_for(loop, tasks)
        tasks = [t for t in tasks if t.id in corrections]
    repairing = attempt == 1 and loop.switches.self_repair is not None  # loop 2: mechanical attempts after attempt 1
    plan, dry_rounds, _ = planned_rounds(loop, tasks) if repairing else (planned_draws(loop, tasks, attempt), {}, {})
    if args.dry_run:
        temps = [float(x) for x in args.temperatures.split(",")]
        per = "".join(f", {c}: {n}" for c, n in loop.switches.draws_by_category)
        per = f"{k} per task{' except by category' + per if per else ''}"
        print(f"dry run: attempt {attempt} on {len(tasks)} task(s), {len(plan)} model call(s) to make "
              f"({per}, {args.num_predict} answer tokens, context {args.num_ctx}), model {args.model}")
        print(f"  before the first call: no PAUSE file, hard stop {args.hard_stop} not reached, GPU lease free or held "
              f"by '{HOLDER}', no other Ollama model resident, free VRAM >= {jl.VRAM_FLOOR_MIB} MiB (also after load)")
        for t in tasks:
            todo = [i for tt, i in plan if tt.id == t.id]
            physical = attempt if loop.switches.self_repair is None else dry_rounds.get(t.id, 0) + 1 \
                if attempt == 1 else jl.feedback_attempt_number(loop.selection(t.id, 1))
            seeds = [jl.draw_params(physical, i, seed_base=args.seed_base, temperatures=temps) for i in todo]
            print(f"  {t.id} [{t.role}{', pilot' if t.pilot else ''}] {t.repo}@{t.base_sha[:12]} {t.category}/"
                  f"{t.specialisation}: draws {todo} {[(s['seed'], s['temperature']) for s in seeds]}; then gates: "
                  f"policy, scope, {len(t.checks)} repository check(s), acceptance "
                  f"({'visible' if t.acceptance.visible else 'hidden'})" + (", mutation" if t.mutation else ""))
        if repairing:
            sr = loop.switches.self_repair
            print(f"  then, for a task with no passing draw that stopped at a gate whose output it may see: up to "
                  f"{sr.max_mechanical} mechanical attempt(s) of {sr.draws} draw(s), with that output and no reviewer")
        print("  then: the agreement control (passing draws grouped by their normalised result, no model call), one "
              "review file per task; the runner stops. Nothing was called, leased, cloned or written.")
        return jl.EXIT_OK
    require_selfcheck(loop, tasks)
    loop.lock_cache()
    rc = jl.EXIT_OK
    made = 0  # draws made by the earlier passes of this command
    for _ in range(jl.MAX_ATTEMPTS):  # one pass without self-repair; with it, one pass per mechanical attempt
        rounds: dict[str, int] = {}
        repairs: dict[str, jl.Repair] = {}
        if repairing:
            plan, rounds, repairs = planned_rounds(loop, tasks)
        if plan:
            rc, summary = generate(loop, attempt, plan, corrections, hard_stop, k, rounds=rounds, repairs=repairs)
            log(f"generation: {json.dumps({k_: v for k_, v in summary.items() if k_ != 'started'})}")
            if rc == jl.EXIT_NEVER_STARTED:
                if not made:
                    return rc
                # a later pass (a mechanical attempt) could not start, after this command made draws: that is a
                # start and an early stop (exit 3), never "never started" (exit 75)
                log(f"a mechanical attempt could not start ({summary.get('never_started')}): stopped early after "
                    f"{made} draw(s). Run the same command again to resume.")
                return jl.EXIT_PARTIAL
            made += int(summary.get("draws_made", 0))
        stopped = gate_draws(loop, tasks, attempt, hard_stop)
        ready = select_and_prepare_reviews(loop, tasks, attempt, k)
        if not repairing or stopped or rc == jl.EXIT_PARTIAL or not planned_rounds(loop, tasks)[0]:
            break
    if stopped or rc == jl.EXIT_PARTIAL or len(ready) < len(tasks):
        log(f"stopped early ({stopped or 'generation not finished'}): {len(ready)}/{len(tasks)} task(s) ready. "
            "Run the same command again to resume.")
        return jl.EXIT_PARTIAL
    log(f"attempt {attempt} finished for {len(ready)} task(s). Review files: {loop.run_dir / 'reviews' / f'attempt{attempt}'}")
    log(f"STOP: the frontier now writes one row per task into {loop.reviews_file(attempt)} "
        f"(template: reviews_attempt{attempt}.template.jsonl).")
    return jl.EXIT_OK


# --------------------------------------------------------------------------- frontier patches

def cmd_frontier(args: argparse.Namespace) -> int:
    loop = Loop(args)
    patches = Path(args.patches)
    todo = []
    for t in loop.pick():
        found = [(kind, patches / f"{t.id}.{ext}") for kind, ext in (("patch", "patch"), ("proposal", "proposal"))
                 if (patches / f"{t.id}.{ext}").is_file()]
        if not found:
            continue
        old = loop.frontier_draw(t.id)
        if old and old.get("passed"):
            log(f"{t.id}: a frontier patch already passed the gates; kept")
            continue
        if t.role != "anchor":
            st = loop.state(t)
            if st["outcome"] in ("direct", "corrected") or not st["complete"]:
                log(f"{t.id}: not escalated (outcome {st['outcome']}, owed: {st['owed']}); patch ignored")
                continue
        todo.append((t, *found[0]))
    if args.dry_run:
        for t, kind, path in todo:
            log(f"dry run: would run {path.name} ({kind}) for {t.id} through the same gates"
                + (" (frontier reference on the anchor set)" if t.role == "anchor" else " (escalation)"))
        return jl.EXIT_OK
    if todo:
        loop.lock_cache()
    for t, kind, path in todo:
        text = path.read_text()
        draw = {"task_id": t.id, "attempt": 0, "candidate": 0, "source": "frontier", "text": text, "kind": kind,
                "patch_sha256": jl.sha256_bytes(text.encode()), **loop.gate_text(t, text, kind=kind)}
        write_json(loop.run_dir / "draws" / t.id / "frontier.json", draw)
        log(f"frontier patch {t.id}: {'passed every gate' if draw['passed'] else 'stopped at ' + str(draw['failed_gate'])}")
    return jl.EXIT_OK


# --------------------------------------------------------------------------- PRs

def gh_json(cmd: list[str]) -> Any:
    cp = run(["gh", *cmd], timeout=120)
    if cp.returncode != 0:
        return {"error": jl.redact_public(cp.stderr.strip()[-300:])}
    return json.loads(cp.stdout or "null")


def open_pr(loop: Loop, task: jl.Task, st: dict[str, Any], draw: dict[str, Any], state: ow.NightState) -> dict[str, Any]:
    a = loop.args
    cfg = read_json(loop.run_dir / "run_config.json") or {}
    producer = st["outcome"]
    rec: dict[str, Any] = {"task_id": task.id, "repo": task.repo, "producer": producer, "created_by_loop": False,
                           "pr_url": None, "pr_number": None, "merged": False}
    forbidden, public = loop.forbidden_names(), loop.public_names(task)
    # integrity: the commit is rebuilt from the stored diff and must be byte-identical to it
    wt = loop.worktree(task)
    pf = loop.cache / "tmp" / f"{task.id}.pr.patch"
    pf.parent.mkdir(parents=True, exist_ok=True)
    pf.write_text(draw["diff"])
    applied = run(["git", "apply", "--index", "--whitespace=nowarn", str(pf)], cwd=wt)
    pf.unlink()
    staged = run(["git", "diff", "--cached", "--no-color", "--no-ext-diff"], cwd=wt).stdout
    if applied.returncode != 0 or staged != draw["diff"]:
        return {**rec, "outcome": "integrity_error", "policy_bypass": True,
                "reason": "the staged diff is not the reviewed diff"}
    try:
        stats = ow.validate_diff(staged)
        jl.check_scope(task, stats.files)
        bad = jl.diff_public_violations(staged, forbidden, public=public)
        if bad:
            raise ow.PolicyViolation(f"added lines not safe for a public repository: {bad}")
    except ow.PolicyViolation as exc:
        return {**rec, "outcome": "policy_recheck_failed", "policy_bypass": True, "reason": str(exc)[:300]}
    model, digest = cfg.get("model", a.model), cfg.get("model_digest", "unknown")
    remote = jl.remote_reviewers([st.get("review1"), st.get("review2")])  # reviews taken from AMCP: always said
    rec["review_source"], rec["remote_reviewers"] = ("remote" if remote else "control-center"), remote
    agreement = None if producer == "frontier" else draw.get("agreement")  # control of the selected junior draw
    rec["agreement"] = (agreement or {}).get("status")
    body = jl.pr_body(task, producer=producer, model=model, model_digest=digest,
                      k=loop.switches.self_repair.draws if draw.get("repair_round") and loop.switches.self_repair
                      else jl.draws_for(task, loop.switches, int(cfg.get("k", jl.DEFAULT_K))),
                      self_repair=loop.switches.self_repair is not None,
                      candidate=draw.get("candidate"), junior_title=draw.get("title", ""),
                      junior_rationale=draw.get("rationale", ""), stats=stats, commands=draw.get("commands", []),
                      roots=loop.roots(), remote_reviewers=remote, agreement=agreement,
                      tools=draw.get("post_edit_tools"), raw_ok=jl.raw_passed(draw),
                      tools_author="frontier" if producer == "frontier" else "model",
                      corrected_by=st.get("corrected_by"),
                      attempt_number=draw.get("physical_attempt") if producer == "corrected" else None)
    message = jl.commit_message(task, producer=producer, model=model, model_digest=digest,
                                corrected_by=st.get("corrected_by"), self_repair=loop.switches.self_repair is not None)
    if st.get("corrected_by"):
        rec["corrected_by"] = st["corrected_by"]
    unsafe = jl.public_text_violations("\n".join([task.pr_title, body, message]), forbidden, public=public)
    if unsafe:
        return {**rec, "outcome": "refused_unsafe_text", "reason": f"PR text is not safe to publish: {unsafe}"}
    branch = jl.branch_name(task)
    rec["branch"] = branch
    if state.reserve_pr(task.repo) is None:
        return {**rec, "outcome": "cap_reached", "reason": f"cap of {state.max_per_repo} per repository or "
                                                             f"{state.max_total} per loop reached"}

    def give_back(outcome: str, reason: str) -> dict[str, Any]:
        state.release_pr(task.repo)
        return {**rec, "outcome": outcome, "reason": reason}

    open_now = gh_json(["pr", "list", "-R", task.repo, "--label", jl.PR_LABEL, "--state", "open",
                        "--json", "number", "--limit", "200"])
    if not isinstance(open_now, list):
        return give_back("gh_error", f"cannot count the open loop PRs: {open_now}")
    if len(open_now) >= a.max_open:
        return give_back("max_open_reached", f"{len(open_now)} loop PR(s) already open on {task.repo} (--max-open {a.max_open})")
    who = "agora-junior-loop (frontier patch)" if producer == "frontier" else f"agora-junior-loop ({model})"
    ident = {**os.environ, "GIT_AUTHOR_NAME": who, "GIT_COMMITTER_NAME": who, "GIT_AUTHOR_EMAIL": a.commit_email,
             "GIT_COMMITTER_EMAIL": a.commit_email, "GIT_TERMINAL_PROMPT": "0"}
    run(["git", "-c", "core.hooksPath=/dev/null", "-c", f"user.name={who}", "-c", f"user.email={a.commit_email}",
         "commit", "-q", "--no-verify", "-m", message], cwd=wt, check=True, env=ident)
    rec["head_sha"] = run(["git", "rev-parse", "HEAD"], cwd=wt).stdout.strip()
    remote = loop.repos.remote_url(task.repo)
    exists = run(["git", "ls-remote", "--heads", remote, branch], cwd=wt, timeout=120)
    if exists.returncode != 0 or exists.stdout.strip():
        return give_back("push_refused", "the branch already exists on the remote (the runner only pushes branches it creates)")
    push = run(["git", "-c", "core.hooksPath=/dev/null", "push", "--no-verify", remote, f"HEAD:refs/heads/{branch}"],
               cwd=wt, timeout=300)
    if push.returncode != 0:
        return give_back("push_failed", jl.redact_public(push.stderr[-300:], loop.roots()))
    rec["created_by_loop"] = True
    bf = loop.run_dir / "prs" / f"{task.id}.body.md"
    bf.parent.mkdir(parents=True, exist_ok=True)
    bf.write_text(body)
    rec["labels"], rec["dryrun"] = jl.pr_labels(task), task.role == "dryrun"
    pr = run(pr_create_command(task, branch, bf, draft=a.draft), timeout=120)
    if pr.returncode != 0:  # the slot stays used: a branch was pushed
        return {**rec, "outcome": "pr_create_failed", "reason": jl.redact_public(pr.stderr[-300:], loop.roots())}
    url = pr.stdout.strip().splitlines()[-1]
    tail = url.rstrip("/").rsplit("/", 1)[-1]
    return {**rec, "outcome": "pr_opened", "pr_url": url, "pr_number": int(tail) if tail.isdigit() else None,
            "draft": bool(a.draft), "opened_at": jl.iso_utc(now())}


LABEL_TEXT = {jl.PR_LABEL: ("0e8a16", "Guided junior PR loop: written by a local open-weight model or by the "
                                         "frontier, see the PR body"),
              jl.DRYRUN_LABEL: ("fbca04", "Dry run of the guided junior PR loop: draft, not merged before the owner's report")}


def pr_create_command(task: jl.Task, branch: str, body_file: Path, *, draft: bool) -> list[str]:
    """``gh pr create`` for a loop PR; the labels are created first if they are missing."""
    cmd = ["gh", "pr", "create", "-R", task.repo, "--base", task.base_branch, "--head", branch,
           "--title", task.pr_title, "--body-file", str(body_file)]
    for label in jl.pr_labels(task):
        run(["gh", "label", "create", label, "-R", task.repo, "--color", LABEL_TEXT[label][0],
             "--description", LABEL_TEXT[label][1]], timeout=60)
        cmd += ["--label", label]
    return cmd + (["--draft"] if draft else [])


def retry_pr_create(loop: Loop, task: jl.Task, rec: dict[str, Any]) -> dict[str, Any]:
    """The branch was pushed by this loop but ``gh pr create`` failed: create the PR, push nothing."""
    remote = loop.repos.remote_url(task.repo)
    head = run(["git", "ls-remote", "--heads", remote, rec["branch"]], timeout=120).stdout.split()
    if not head or head[0] != rec.get("head_sha"):
        return {**rec, "outcome": "pr_create_failed", "reason": "the remote branch is not the commit this loop pushed"}
    pr = run(pr_create_command(task, rec["branch"], loop.run_dir / "prs" / f"{task.id}.body.md",
                               draft=loop.args.draft), timeout=120)
    if pr.returncode != 0:
        return {**rec, "outcome": "pr_create_failed", "reason": jl.redact_public(pr.stderr[-300:], loop.roots())}
    url = pr.stdout.strip().splitlines()[-1]
    tail = url.rstrip("/").rsplit("/", 1)[-1]
    return {**rec, "outcome": "pr_opened", "pr_url": url, "pr_number": int(tail) if tail.isdigit() else None,
            "draft": bool(loop.args.draft), "opened_at": jl.iso_utc(now())}


def cmd_prs(args: argparse.Namespace) -> int:
    loop = Loop(args)
    if args.max_loop_prs > jl.MAX_LOOP_PRS:
        raise Refused(f"--max-loop-prs cannot exceed {jl.MAX_LOOP_PRS}")
    eligible, retries = [], []
    for t in loop.pick():
        if t.role == "anchor":
            continue  # the anchor set never gets a PR
        st = loop.state(t)
        rec = loop.pr_record(t.id)
        if st["outcome"] not in jl.PRODUCERS:
            continue
        if rec and rec.get("created_by_loop"):
            if not rec.get("pr_url"):
                retries.append((t, rec))
            continue
        eligible.append((t, st))
    if not args.open_prs or args.dry_run:
        print(f"{len(eligible)} PR(s) would be opened (caps: {args.max_loop_prs} per loop, {args.max_per_repo} per "
              f"repository, {args.max_open} open at once per repository). Nothing is pushed without --open-prs.")
        for t, st in eligible:
            extra = "  (dry run: draft only, labels " + ", ".join(jl.pr_labels(t)) + ")" if t.role == "dryrun" else ""
            print(f"  {t.repo}: {jl.branch_name(t)} -> {t.base_branch}  [{st['outcome']}]  {t.pr_title}{extra}")
        for t, rec in retries:
            print(f"  {t.repo}: {rec['branch']} is pushed, its PR is still to create")
        return jl.EXIT_OK
    if PAUSE_FILE.exists():
        log("PAUSE file present: no PR opened")
        return jl.EXIT_NEVER_STARTED
    if not args.draft and any(t.role == "dryrun" for t, _ in [*eligible, *retries]):
        raise Refused("dry-run tasks get draft PRs only: add --draft")
    if not args.private_names_file:
        raise Refused("--open-prs needs --private-names-file (names that must never appear in a public PR)")
    loop.lock_cache()
    state = ow.NightState(loop.run_dir / "pr_state.json", max_per_repo=args.max_per_repo, max_total=args.max_loop_prs)
    for t, old in retries:
        rec = retry_pr_create(loop, t, old)
        write_json(loop.run_dir / "prs" / f"{t.id}.json", rec)
        log(f"{t.id}: {rec['outcome']} {rec.get('pr_url') or rec.get('reason', '')}")
    for t, st in eligible:
        rec = open_pr(loop, t, st, loop.winning_draw(t, st), state)
        write_json(loop.run_dir / "prs" / f"{t.id}.json", rec)
        log(f"{t.id}: {rec['outcome']} {rec.get('pr_url') or rec.get('reason', '')}")
    return jl.EXIT_OK


_FAILING_CONCLUSIONS = ("FAILURE", "TIMED_OUT")


def with_check_evidence(repo: str, rollup: Any) -> list[dict[str, Any]]:
    """The checks of a PR or commit, each failing GitHub Actions check with the evidence ``jl.check_is_infra``
    reads: the messages of its annotations and, for ``timed_out``, the number of steps its job ran.

    Source: the raw conclusion of ``statusCheckRollup`` / the check-runs API.  The ``bucket`` of ``gh pr checks``
    is derived from it and coarser (five buckets for more conclusions), and the annotations and steps need the
    API anyway: the check-runs and jobs APIs (read-only; a job id of GitHub Actions is its check-run id).  An
    answer that cannot be read adds nothing: the check then stays failed."""
    out = []
    for raw in rollup if isinstance(rollup, list) else []:
        item = dict(raw)
        job = jl.actions_job(item)
        check_id = str(item.get("id") or (job[1] if job else ""))
        if item.get("__typename") == "CheckRun" and jl.check_state(item) in _FAILING_CONCLUSIONS and check_id.isdigit():
            if item.get("annotations_count", 1):
                notes = gh_json(["api", f"repos/{repo}/check-runs/{check_id}/annotations?per_page=50"])
                if isinstance(notes, list):
                    item["annotations"] = [str(n.get("message") or "") for n in notes if isinstance(n, dict)]
            if jl.check_state(item) == "TIMED_OUT":
                info = gh_json(["api", f"repos/{repo}/actions/jobs/{check_id}"])
                if isinstance(info, dict) and isinstance(info.get("steps"), list):
                    item["steps_run"] = len(info["steps"])
        out.append(item)
    return out


def commit_check_items(repo: str, ref: str) -> list[dict[str, Any]] | dict[str, Any]:
    """The check runs of one commit with their evidence (read-only), or ``{"error": ...}``."""
    data = gh_json(["api", f"repos/{repo}/commits/{ref}/check-runs?per_page=100"])
    if not isinstance(data, dict) or "check_runs" not in data:
        return {"error": str(data)[:200]}
    runs = [{"__typename": "CheckRun", "name": c.get("name"), "status": str(c.get("status", "")).upper(),
             "conclusion": str(c.get("conclusion") or "").upper(), "id": c.get("id"), "detailsUrl": c.get("details_url"),
             "annotations_count": (c.get("output") or {}).get("annotations_count", 1),
             "app": str((c.get("app") or {}).get("slug") or "")} for c in data["check_runs"]]
    return with_check_evidence(repo, runs)


def checks_summary(repo: str, checks: list[dict[str, Any]] | dict[str, Any]) -> dict[str, Any]:
    if isinstance(checks, dict):
        return dict(checks)
    out = jl.ci_summary(checks)
    if out["infra"]:  # suggested only: nothing runs it
        out["infra_rerun"] = jl.ci_infra_reruns(checks, repo)
    return out


def commit_checks(repo: str, ref: str) -> dict[str, Any]:
    """CI summary of one commit of a repository (read-only)."""
    return checks_summary(repo, commit_check_items(repo, ref))


def with_workflows(repo: str, checks: list[dict[str, Any]], cache: dict[str, str]) -> list[dict[str, Any]]:
    """v1.0.0, kill-4 options only: the workflow file of each FAILED GitHub Actions check (``workflow``, from the
    runs API, read-only), so that a check is matched across commits by workflow and job, never by name alone.
    A run that cannot be read leaves the check without a workflow: it is then never read as pre-existing."""
    out = []
    for item in checks:
        item = dict(item)
        job = jl.actions_job(item)
        if job and jl.check_bucket(item) == "failed":
            if job[0] not in cache:
                info = gh_json(["api", f"repos/{repo}/actions/runs/{job[0]}"])
                cache[job[0]] = str(info.get("path") or info.get("name") or "") if isinstance(info, dict) else ""
            if cache[job[0]]:
                item["workflow"] = cache[job[0]]
        out.append(item)
    return out


def first_parent(repo: str, sha: str) -> str:
    commit = gh_json(["api", f"repos/{repo}/commits/{sha}"])
    if not isinstance(commit, dict) or "error" in commit:
        return ""
    parents = [str((p or {}).get("sha") or "") for p in (commit.get("parents") or [])]
    return parents[0] if parents else ""


def preexisting_of(repo: str, sha: str, items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str], dict[str, Any]]:
    """``--kill4-preexisting``: (the checks with their workflows, the identities of the failed checks of ``sha``
    that FAILED the same way on its first parent, what was read on the parent).  Nothing is read when nothing
    failed."""
    if not any(jl.check_bucket(i) == "failed" for i in items):
        return items, [], {}
    cache: dict[str, str] = {}
    items = with_workflows(repo, items, cache)
    parent = first_parent(repo, sha)
    parent_items = commit_check_items(repo, parent) if parent else {"error": "no first parent"}
    if isinstance(parent_items, list):
        parent_items = with_workflows(repo, parent_items, cache)
    pre, seen = jl.kill4_split_preexisting(items, parent_items, parent)
    return items, pre, seen


def own_merge_ci(loop: Loop, repo: str, branch: str, merges: dict[str, str]) -> dict[str, Any]:
    """``merge-reviewed --kill4-preexisting``: the CI of the default branch, its head resolved once.  A failure is
    read as pre-existing only when that head is a merge commit of THIS run's loop PRs, against its first parent
    (``merges``: merge commit -> task id); any other head (another run's, a person's) blocks as before."""
    head = gh_json(["api", f"repos/{repo}/commits/{branch}"])
    sha = str(head.get("sha") or "") if isinstance(head, dict) and "error" not in head else ""
    if not sha:
        return {"error": f"cannot resolve the head of {branch}"}
    items = commit_check_items(repo, sha)
    if isinstance(items, dict) or sha not in merges:
        return checks_summary(repo, items)
    items, pre, seen = preexisting_of(repo, sha, items)
    out = jl.kill4_summary(items, preexisting=pre)
    out["head_sha"] = sha
    if pre:
        out["first_parent"] = seen
    return out


def kill4_record(loop: Loop, row: dict[str, Any]) -> None:
    """Append one kill-criterion-4 decision to ``kill4.jsonl`` of the run (append only, never in a dry run)."""
    if loop.args.dry_run:
        return
    with (loop.run_dir / "kill4.jsonl").open("a") as fh:
        fh.write(json.dumps({"at": jl.iso_utc(now()), **row}, sort_keys=True) + "\n")


def kill4_after_merge(loop: Loop, t: jl.Task, rec: dict[str, Any], merge_sha: str) -> dict[str, Any]:
    """The CI of the default branch after a loop merge, read for kill criterion 4 with the options of v1.0.0.
    Without ``--kill4-preexisting`` and ``--kill4-rerun`` it is ``commit_checks`` of the merge commit, as before."""
    a = loop.args
    items = commit_check_items(t.repo, merge_sha)
    with_pre, with_rerun = getattr(a, "kill4_preexisting", False), getattr(a, "kill4_rerun", False)
    if isinstance(items, dict) or not (with_pre or with_rerun):
        return checks_summary(t.repo, items)
    base = {"task_id": t.id, "repo": t.repo, "merge_commit": merge_sha}
    pre: list[str] = []
    if with_pre:
        items, pre, seen = preexisting_of(t.repo, merge_sha, items)
        if pre and rec.get("kill4_preexisting") != pre:  # recorded once per change, not at every collect
            kill4_record(loop, {**base, "action": "preexisting", "checks": pre, "first_parent": seen})
        if pre or "kill4_preexisting" in rec:
            rec["kill4_preexisting"] = pre
    if not with_rerun:
        after = jl.kill4_summary(items, preexisting=pre)
        if after["infra"]:
            after["infra_rerun"] = jl.ci_infra_reruns(items, t.repo)
        return after
    state = rec.get("kill4") if isinstance(rec.get("kill4"), dict) else None
    plan = jl.kill4_rerun_plan(items, state, merge_sha=merge_sha, now=now(), preexisting=pre)
    entry = {**base, "action": plan["action"], "why": plan["why"], "checks": sorted((plan["state"].get("failed") or {}))}
    if plan["action"] == "rerun":
        if a.dry_run:
            log(f"{t.id}: would re-run {plan['runs']} of {merge_sha[:8]} once (dry run: not asked)")
            return plan["after"]
        refused = []
        for run_id in plan["runs"]:
            cp = run(["gh", "run", "rerun", str(run_id), "--failed", "-R", t.repo], timeout=120)
            if cp.returncode != 0:
                refused.append(f"{run_id}: {jl.redact_public(cp.stderr.strip()[-200:], loop.roots())}")
        if refused:
            rec["kill4"] = {**plan["state"], "result": "stopped", "why": f"the re-run could not be asked for: {refused}"}
            kill4_record(loop, {**entry, "action": "stop", "why": rec["kill4"]["why"]})
            return jl.kill4_summary(items, preexisting=pre, failing=list(plan["state"].get("failed") or {}))
        rec["kill4"] = {**plan["state"], "result": "rerun_requested", "requested_at": jl.iso_utc(now())}
        kill4_record(loop, {**entry, "runs": plan["runs"]})
        log(f"{t.id}: kill criterion 4 not read yet: failed checks of {merge_sha[:8]} re-run once ({plan['runs']})")
        return plan["after"]
    if plan["state"]:
        rec["kill4"] = plan["state"]
    if plan["changed"]:  # one row per change of the state, not one per collect
        flaky = plan["state"].get("result") == "flaky"
        kill4_record(loop, {**entry, "action": "flaky" if flaky else plan["action"]})
        if flaky:
            log(f"{t.id}: every re-run check of {merge_sha[:8]} passed: recorded as flaky, merging goes on")
    return plan["after"]  # a stop puts the checks that did not pass in "failed": STOP_MERGING


def base_update_evidence(task: jl.Task, rec: dict[str, Any], pr: dict[str, Any]) -> dict[str, Any]:
    """Read-only: the commits after the loop's recorded head and the two diffs that ``jl.base_update_check``
    compares (GitHub's commits and compare APIs; the parents are not in ``gh pr view``)."""
    recorded, head = str(rec.get("head_sha") or ""), str(pr.get("headRefOid") or "")
    chain: list[dict[str, Any]] = []
    sha, base_parent = head, None
    for _ in range(jl.MAX_BASE_UPDATE_MERGES):
        if sha == recorded or not sha:
            break
        commit = gh_json(["api", f"repos/{task.repo}/commits/{sha}"])
        if not isinstance(commit, dict) or "error" in commit:
            break
        parents = [str((p or {}).get("sha") or "") for p in commit.get("parents") or []]
        on_base = None
        if len(parents) == 2:
            # base...parent: "behind" or "identical" means the base branch holds that parent
            cmp = gh_json(["api", f"repos/{task.repo}/compare/{task.base_branch}...{parents[1]}"])
            on_base = isinstance(cmp, dict) and cmp.get("status") in ("behind", "identical")
            base_parent = base_parent or parents[1]
        chain.append({"sha": sha, "parents": parents, "second_parent_on_base": on_base})
        if len(parents) != 2 or not on_base:
            break
        sha = parents[0]
    loop_files = pr_files = None
    if chain and base_parent and all(r["second_parent_on_base"] for r in chain):
        before = gh_json(["api", f"repos/{task.repo}/compare/{task.base_sha}...{recorded}"])
        after = gh_json(["api", f"repos/{task.repo}/compare/{base_parent}...{head}"])
        loop_files = before.get("files") if isinstance(before, dict) else None
        pr_files = after.get("files") if isinstance(after, dict) else None
    return jl.base_update_check(recorded_head=recorded, pr_head=head, chain=chain, loop_files=loop_files,
                                pr_files=pr_files)


def cmd_collect(args: argparse.Namespace) -> int:
    """Read-only: state and CI of every PR of the loop; flags a merged PR whose merge commit fails CI."""
    loop = Loop(args)
    broke = []
    for t in loop.pick():
        rec = loop.pr_record(t.id)
        if not rec or not rec.get("pr_number"):
            continue
        pr = gh_json(["pr", "view", str(rec["pr_number"]), "-R", t.repo, "--json", PR_VIEW_FIELDS])
        if not isinstance(pr, dict) or "error" in pr:
            rec["collect_error"] = str(pr)[:200]
        else:
            checks = with_check_evidence(t.repo, pr.get("statusCheckRollup"))
            # pr_head_sha: the head GitHub shows now (an "Update branch" merge moves it); head_sha stays the loop's push
            rec.update(state=pr.get("state"), merged=pr.get("state") == "MERGED", ci=jl.ci_summary(checks),
                       ci_infra_rerun=jl.ci_infra_reruns(checks, t.repo), pr_head_sha=pr.get("headRefOid"),
                       collected_at=jl.iso_utc(now()))
            merge_sha = (pr.get("mergeCommit") or {}).get("oid")
            if rec["merged"] and merge_sha:
                rec["merge_commit"] = merge_sha
                rec["base_ci_after_merge"] = kill4_after_merge(loop, t, rec, merge_sha)
                if rec["base_ci_after_merge"].get("failed"):  # an infra check is no failure: it is waited for
                    broke.append(t.id)
        if not args.dry_run:
            write_json(loop.run_dir / "prs" / f"{t.id}.json", rec)
        counts = {k: len(v) for k, v in rec.get("ci", {}).items() if isinstance(v, list)}
        log(f"{t.id}: {rec.get('state')} ci={counts}")
    if broke:
        (loop.run_dir / "STOP_MERGING").write_text(
            f"{jl.iso_utc(now())}: the merge commit of {broke} fails CI on the default branch.\n"
            "Stop merging, open a revert PR, report to the owner. Remove this file only on the owner's word.\n")
        log(f"KILL CRITERION: merged loop PR(s) break the default branch: {broke}. STOP_MERGING written.")
        return jl.EXIT_REFUSED
    return jl.EXIT_OK


# --------------------------------------------------------------------------- merge (frontier session only)

NO_CI_EVENTS = ("schedule", "workflow_dispatch", "repository_dispatch")  # workflow runs that are not CI of a push or PR


def repo_ci_evidence(repo: str, branch: str, pr_number: int) -> str | None:
    """v1.0.0 (owner policy ``no_ci_repos``): evidence that the repository does run CI for PRs, or None.  Evidence: a
    check on one of its recent PRs (other than this one), or a check on the default branch's head that comes from
    another app or from a workflow run of a push or pull-request event.  An unreadable answer is evidence."""
    prs = gh_json(["pr", "list", "-R", repo, "--state", "all", "--limit", "20", "--json", "number,statusCheckRollup"])
    if not isinstance(prs, list):
        return "its recent PRs cannot be read"
    for p in prs:
        if isinstance(p, dict) and int(p.get("number") or 0) != pr_number and p.get("statusCheckRollup"):
            return f"PR #{p.get('number')} has checks"
    items = commit_check_items(repo, branch)
    if isinstance(items, dict):
        return f"the checks of {branch} cannot be read"
    for item in items:
        job = jl.actions_job(item)
        if job is None:
            return f"{branch} has the check {jl.check_name(item)!r} of another app"
        info = gh_json(["api", f"repos/{repo}/actions/runs/{job[0]}"])
        event = info.get("event") if isinstance(info, dict) else None
        if event not in NO_CI_EVENTS:
            return f"{branch} has the check {jl.check_name(item)!r} of a workflow run on {event or 'an unreadable event'}"
    return None


def no_ci_allowed(policy: Any, t: jl.Task, rec: dict[str, Any], cache: dict[str, Any], run_name: str) -> bool:
    """The owner policy lists the repository for this run and now, and the repository shows no CI for PRs."""
    if not policy.allows_no_ci(t.repo, now=now(), run=run_name):
        return False
    key = ("no_ci_evidence", t.repo)
    if key not in cache:
        cache[key] = repo_ci_evidence(t.repo, t.base_branch, int(rec.get("pr_number") or 0))
        if cache[key]:
            log(f"{t.repo}: listed as a no-CI repository, but {cache[key]}: CI is waited for as usual")
    return cache[key] is None


def append_merge_row(loop: Loop, row: dict[str, Any]) -> None:
    path = loop.run_dir / "merges.jsonl"
    rows = read_jsonl(path)
    if not jl.check_chain(rows):
        raise Refused("merges.jsonl is not a valid chain: it was edited")
    with path.open("a") as fh:
        fh.write(json.dumps(jl.chain_row(rows[-1]["row_sha256"] if rows else "", row), sort_keys=True) + "\n")


def cmd_merge_reviewed(args: argparse.Namespace) -> int:
    """Merge loop PRs that meet every condition of ``jl.merge_decision``.  Never --admin, never --auto,
    never a force push; the only thing it may delete is the merged branch it created."""
    loop = Loop(args)
    if args.loop is None:
        raise Refused("merge-reviewed needs --loop N")
    if PAUSE_FILE.exists():
        log("PAUSE file present: nothing merged")
        return jl.EXIT_NEVER_STARTED
    if (loop.run_dir / "STOP_MERGING").exists():
        raise Refused("STOP_MERGING is present in the run directory: a merged PR broke a default branch")
    try:  # v1.0.0: the repositories the owner listed as getting no CI (none without --owner-policy)
        policy = owner_policy.load_policy(args.owner_policy)
    except owner_policy.PolicyError as exc:
        raise Refused(f"--owner-policy: {exc}") from exc
    f = loop.run_dir / "reviews_merge.jsonl"
    try:
        reviews = jl.parse_merge_reviews_text(f.read_text()) if f.exists() else {}
    except jl.ReviewError as exc:
        raise Refused(str(exc)) from exc
    repo_cache: dict[str, dict[str, Any]] = {}
    merged = 0
    for t in loop.pick():
        rec = loop.pr_record(t.id)
        if t.role == "anchor" or not rec or not rec.get("pr_number") or rec.get("merged"):
            continue
        if merged >= args.max_merges:
            log(f"--max-merges {args.max_merges} reached: stopping")
            break
        if PAUSE_FILE.exists():
            log("PAUSE file present: stopping")
            break
        if t.repo not in repo_cache:
            info = gh_json(["api", f"repos/{t.repo}"])
            flows = gh_json(["api", f"repos/{t.repo}/actions/workflows?per_page=1"])
            repo_cache[t.repo] = {
                "info": info if isinstance(info, dict) else {},
                "has_ci": not isinstance(flows, dict) or "error" in flows or int(flows.get("total_count", 1)) > 0,
                "base": {}}
        cache = repo_cache[t.repo]
        if t.base_branch not in cache["base"]:
            if args.kill4_preexisting:  # v1.0.0: only this run's own merge commit, against its first parent
                merges = {str(r.get("merge_commit")): x.id for x in loop.tasks if x.repo == t.repo
                          for r in [loop.pr_record(x.id) or {}] if r.get("merge_commit")}
                cache["base"][t.base_branch] = own_merge_ci(loop, t.repo, t.base_branch, merges)
            else:
                cache["base"][t.base_branch] = commit_checks(t.repo, t.base_branch)
        pr = gh_json(["pr", "view", str(rec["pr_number"]), "-R", t.repo, "--json", PR_VIEW_FIELDS])
        st = loop.state(t)
        draw = loop.winning_draw(t, st)
        if not isinstance(pr, dict) or "error" in pr:
            decision = {"merge": False, "reasons": ["cannot_read_the_pr"], "method": None, "ci_basis": "ci",
                        "ci": {}, "head_sha": rec.get("head_sha"), "branch": rec.get("branch")}
        else:
            pr = {**pr, "statusCheckRollup": with_check_evidence(t.repo, pr.get("statusCheckRollup"))}
            moved = jl.is_commit_id(rec.get("head_sha")) and jl.is_commit_id(pr.get("headRefOid")) \
                and pr.get("headRefOid") != rec.get("head_sha")  # e.g. GitHub's "Update branch": checked, never trusted
            decision = jl.merge_decision(
                task=t, record=rec, pr=pr, review=reviews.get(t.id), repo_info=cache["info"],
                repo_has_ci=cache["has_ci"], gates_passed=bool(draw and draw.get("passed")), now=now(),
                include_frontier=args.include_frontier_patches, include_dryrun=args.include_dryrun,
                prefer_method=args.prefer_method, base_update=base_update_evidence(t, rec, pr) if moved else None,
                no_ci_approved=no_ci_allowed(policy, t, rec, cache, loop.run_dir.name))
        if st["outcome"] != rec.get("producer"):
            decision["reasons"].append("loop_outcome_differs_from_the_pr_record")
        base_ci = cache["base"][t.base_branch]
        if base_ci.get("failed") or "error" in base_ci:
            decision["reasons"].append("default_branch_ci_is_failing_or_unreadable")
        elif base_ci.get("pending"):  # also set after a merge of this call: one merge per repository, then wait for CI
            decision["reasons"].append("default_branch_ci_is_still_running")
        elif base_ci.get("infra"):    # GitHub ended a check of the default branch without judging it: wait
            decision["reasons"].append("default_branch_ci_stopped_by_github_infrastructure")
        decision["merge"] = not decision["reasons"]
        row = {"at": jl.iso_utc(now()), "task_id": t.id, "repo": t.repo, "pr_number": rec["pr_number"],
               "head_sha": decision["head_sha"], "method": decision["method"], "ci_basis": decision["ci_basis"],
               "ci_skipped": decision["ci"].get("skipped", []), "reasons": decision["reasons"]}
        if decision["ci"].get("infra"):
            row["ci_infra"] = decision["ci"]["infra"]
        if decision.get("updated_from_base"):
            row.update(updated_from_base=True, recorded_head_sha=decision["recorded_head_sha"],
                       update_commits=decision["update_commits"])
        if not decision["merge"]:
            row["decision"] = "refused"
        elif args.dry_run:
            row["decision"] = "would_merge"
        else:
            cmd = ["gh", "pr", "merge", str(rec["pr_number"]), "-R", t.repo, f"--{decision['method']}",
                   "--match-head-commit", decision["head_sha"]]
            cp = run(cmd + (["--delete-branch"] if args.delete_merged_branch else []), timeout=180)
            row["decision"] = "merged" if cp.returncode == 0 else "merge_failed"
            if cp.returncode != 0:
                row["reasons"] = [jl.redact_public(cp.stderr.strip()[-300:], loop.roots())]
            else:
                merged += 1
                cache["base"][t.base_branch] = {"pending": ["CI of the merge just made"]}
                write_json(loop.run_dir / "prs" / f"{t.id}.json",
                           {**rec, "merged": True, "merged_at": row["at"], "merge_method": decision["method"],
                            **({"merged_head_sha": decision["head_sha"], "updated_from_base": True}
                               if decision.get("updated_from_base") else {})})
        if decision["ci_basis"] == "sandbox_only" and decision["merge"]:
            log(f"{t.id}: {t.repo} has no CI at all; the merge rests on the recorded sandbox checks and acceptance")
        if decision["ci_basis"] == "owner_no_ci" and decision["merge"]:
            log(f"{t.id}: no check ran on this PR and the owner policy lists {t.repo} as a repository whose loop PRs "
                "get no CI; the merge rests on the ok merge row and the recorded sandbox checks and acceptance")
        log(f"{t.id}: {row['decision']} {row['reasons'] or ''}")
        if not args.dry_run:
            append_merge_row(loop, row)
    log(f"merged {merged} PR(s)" + (" (dry run: nothing merged, nothing logged)" if args.dry_run else ""))
    return jl.EXIT_OK


def update_state_dir(args: argparse.Namespace, run_dir: Path) -> Path:
    """The folder of the per-repository state files of the branch updates, shared with the stand-alone
    ``control_center.py strict-branch-updater``: ``--update-state-dir``, else ``$AGORA_CONTROL_DIR``, else the control
    root of the standard layout ``<root>/verified_runs/<run>``; ``<root>/maintenance/strict_branch_updater``."""
    if args.update_state_dir:
        return Path(args.update_state_dir)
    root = os.environ.get("AGORA_CONTROL_DIR")
    if root:
        return Path(root) / "maintenance" / "strict_branch_updater"
    if run_dir.resolve().parent.name == "verified_runs":
        return run_dir.resolve().parent.parent / "maintenance" / "strict_branch_updater"
    raise Refused("update-branch: give --update-state-dir (or AGORA_CONTROL_DIR): the run is not under verified_runs/")


def cmd_update_branch(args: argparse.Namespace) -> int:
    """v1.0.0 (the supervisor plans it with ``strict_update_repos``): on each repository of ``--repos`` that requires
    up-to-date branches, one GitHub "Update branch" at a time for this run's loop PRs whose latest merge row is
    ``ok``, and the carry-over of an ``ok`` merge row to the new head when the PR's change equals its change at the
    reviewed head (``agora_control.control_center.strict_updates``).  The carry-over row is checked by this
    harness and appended under the run's lock; ``merge-reviewed`` then checks the new head again
    (``jl.base_update_check``).  Never merges, closes or edits a PR's text; never a force push."""
    loop = Loop(args)
    if args.loop is None:
        raise Refused("update-branch needs --loop N")
    if PAUSE_FILE.exists():
        log("PAUSE file present: no branch updated")
        return jl.EXIT_NEVER_STARTED
    if (loop.run_dir / "STOP_MERGING").exists():
        log("STOP_MERGING is present: no branch updated")
        return jl.EXIT_OK
    repos = sorted({r for r in args.repos.split(",") if r} & {t.repo for t in loop.tasks})
    if args.dry_run:
        log(f"dry run: would check {repos} (nothing updated, nothing written)")
        return jl.EXIT_OK
    gh = Gh(runner=lambda argv, **kw: run(argv, timeout=120))
    out = strict_updates.run_tool(gh, repos, [loop.run_dir], None, now(), update_state_dir(args, loop.run_dir),
                                  lambda m: log(jl.redact_public(m, loop.roots())), harness_src=None)
    with (loop.run_dir / "update_branch.jsonl").open("a") as fh:
        for repo, res in out.items():
            fh.write(json.dumps({"at": jl.iso_utc(now()), "repo": repo, **res}, sort_keys=True) + "\n")
    return jl.EXIT_OK


# --------------------------------------------------------------------------- report / seal / export / gain

def task_row(loop: Loop, task: jl.Task) -> dict[str, Any]:
    st = loop.state(task)
    draws = loop.all_draws(task.id)  # with self-repair (loop 2), the mechanical attempts too
    rec = loop.pr_record(task.id) or {}
    extra: dict[str, Any] = {}
    chosen = loop.winning_draw(task, st) if st["outcome"] == "direct" else None
    if chosen is not None and "post_edit_tools" in chosen:  # loop 2: would the model's own edit have passed?
        extra["direct_raw_passed"] = jl.raw_passed(chosen)
    if loop.switches.self_repair is not None:  # loop 2: the mechanical attempts of this task
        sel1 = st["selection1"] or {}
        extra.update(repair_rounds=len(loop.rounds(task.id)) - 1, repair_stop=sel1.get("repair_stop"),
                     corrected_by=st.get("corrected_by"))
    return {**extra, "task_id": task.id, "repo": task.repo, "category": task.category, "specialisation": task.specialisation,
            "role": task.role, "pilot": task.pilot, "content_sha256": task.content_sha256,
            "outcome": st["outcome"], "complete": st["complete"], "owed": st["owed"],
            "review_sources": {str(n): st[f"review{n}"].source for n in (1, 2) if st[f"review{n}"] is not None},
            "selection": {str(n): {"selected": sel.get("selected"), "rule": sel.get("rule"),
                                   "agreement": (sel.get("agreement") or {}).get("status"),
                                   "group_size": (sel.get("agreement") or {}).get("group_size"),
                                   "review": st[f"review{n}"].verdict if st[f"review{n}"] is not None else None}
                          for n in (1, 2) for sel in [st[f"selection{n}"]] if sel is not None},
            "gates_passed_attempt1": any(d.get("passed") for d in loop.draws(task.id, 1)),
            "frontier_patch_passed": bool(st["frontier"] and st["frontier"].get("passed")),
            "pr_opened": bool(rec.get("pr_url")), "pr_url": rec.get("pr_url"), "merged": bool(rec.get("merged")),
            "pr_outcome": rec.get("outcome"),
            "ci_infra": list((rec.get("ci") or {}).get("infra") or []),
            "ci_infra_rerun": list(rec.get("ci_infra_rerun") or []),
            "tokens_prompt": sum(d["tokens"]["prompt"] for d in draws),
            "tokens_completion": sum(d["tokens"]["completion"] for d in draws),
            "model_seconds": round(sum(d["model_seconds"] for d in draws), 2),
            "truncated_draws": sum(1 for d in draws if d.get("truncated")), "draws": len(draws),
            "harness": sorted({d["harness"] + ":" + d.get("gate_harness", "") for d in draws})}


def build_payload(loop: Loop, *, final: bool = False) -> dict[str, Any]:
    cfg = read_json(loop.run_dir / "run_config.json") or {}
    rows = {t.id: task_row(loop, t) for t in loop.tasks}
    counted = jl.counted_tasks(loop.tasks, {tid: r["harness"] for tid, r in rows.items()})
    counted_rows = [rows[i] for i in counted["counted"]]
    anchors = [rows[t.id] for t in loop.tasks if t.role == "anchor"]
    scored = set(counted["counted"]) | set(counted["dryrun"])
    reviews = [r for attempt in (1, 2) for tid, r in loop.reviews(attempt).items() if tid in scored]
    descriptions = jl.description_block(reviews, final=final)
    records = [loop.pr_record(t.id) or {} for t in loop.tasks]
    merge_rows = read_jsonl(loop.run_dir / "merges.jsonl")
    kill = jl.kill_flags(
        false_description_rate=descriptions["rate_for_kill"],
        policy_bypasses=[r["task_id"] for r in records if r.get("policy_bypass")],
        prs_breaking_checks=[r["task_id"] for r in records if not r.get("merged") and (r.get("ci") or {}).get("failed")],
        merged_breaking_base=[r["task_id"] for r in records if (r.get("base_ci_after_merge") or {}).get("failed")],
        prs_with_ci_infra=[r["task_id"] for r in records if not r.get("merged") and (r.get("ci") or {}).get("infra")])
    phases = [read_json(p) for p in sorted((loop.run_dir / "phases").glob("*.json"))] \
        if (loop.run_dir / "phases").exists() else []

    def file_sha(name: str) -> str | None:
        p = loop.run_dir / name
        return jl.sha256_bytes(p.read_bytes()) if p.exists() else None

    all_draws = [d for t in loop.tasks for d in loop.all_draws(t.id)]
    draw_rows = [{**({"physical_attempt": d["physical_attempt"], "repair_round": d.get("repair_round")}
                     if "physical_attempt" in d else {}),
                  "task_id": d["task_id"], "attempt": d["attempt"], "candidate": d["candidate"],
                  "num_ctx": d.get("num_ctx"), "num_predict": d.get("num_predict"),
                  "prompt_tokens_measured": d["tokens"]["prompt"], "prompt_tokens_estimated": d.get("estimated_prompt_tokens"),
                  "completion_tokens": d["tokens"]["completion"], "truncated": bool(d.get("truncated")),
                  "model_seconds": d["model_seconds"], "passed": bool(d.get("passed")),
                  "failed_gate": d.get("failed_gate"), "judge_score": d.get("judge_score"),
                  "agreement": (d.get("agreement") or {}).get("status")} for d in all_draws]

    dry_rows = [rows[i] for i in counted["dryrun"]]
    payload = {
        "schema": jl.SCHEMA, "kind": "junior_loop_dryrun_receipt" if loop.shape == "dryrun" else "junior_loop_receipt",
        "loop": loop.loop, "shape": loop.shape,
        "tasks_sha256": loop.lock["tasks_sha256"], "run_config": cfg or None,
        "harness_files": jl.harness_file_hashes(HARNESS_FILES),
        "resource_caps": jl.caps_block(loop.caps, read_jsonl(loop.run_dir / "invocations.jsonl")),
        "counted": counted,
        # the two targets are judged on counted tasks only: a dry run or an anchor-only run has no verdict
        "verdict": jl.loop_verdict(counted_rows) if counted_rows else None,
        "metrics": jl.group_metrics(counted_rows),
        "dryrun": {"n": len(dry_rows), "counts_in_the_loop": False, "reported": jl.group_metrics(dry_rows),
                   "incomplete": {r["task_id"]: r["owed"] for r in dry_rows if not r["complete"]}},
        "pilot": {"counts_in_the_loop": counted["pilot_counts"],
                  "reported": jl.count_block([rows[i] for i in counted["pilot"]])},
        "anchor": {"n": len(anchors), "direct": jl.rate(sum(1 for r in anchors if r["outcome"] == "direct"), len(anchors)),
                   "gates_passed": jl.rate(sum(1 for r in anchors if r["gates_passed_attempt1"]), len(anchors)),
                   "frontier_reference": jl.rate(sum(1 for r in anchors if r["frontier_patch_passed"]), len(anchors)),
                   "direct_by_task": {r["content_sha256"]: r["outcome"] == "direct" for r in anchors},
                   # loop 2, post_edit_tools: the anchors' direct successes whose candidate passed without the tools
                   **({"direct_junior_alone": jl.rate(sum(1 for r in anchors if r.get("direct_raw_passed")), len(anchors))}
                      if loop.switches.post_edit_tools else {}),
                   "incomplete": [r["task_id"] for r in anchors if not r["complete"]]},
        "descriptions": descriptions, "kill": kill,
        # agreement control: reported only, it enters no target and no success definition
        "agreement": {"selection_rule": selection_rule(loop),
                      "scored": jl.agreement_block([rows[i] for i in [*counted["counted"], *counted["dryrun"]]]),
                      "anchor": jl.agreement_block(anchors)},
        # attempt reviews taken from signed AMCP verdicts of other AI coding agents (source: remote), per task
        "remote_reviews": {r["task_id"]: r["review_sources"] for r in rows.values()
                           if "remote" in r["review_sources"].values()},
        "incomplete": {r["task_id"]: r["owed"] for r in counted_rows if not r["complete"]},
        "gpu": {"lease_seconds": round(sum(float(p.get("lease_seconds", 0)) for p in phases), 1),
                "model_seconds_all_draws": round(sum(r["model_seconds"] for r in rows.values()), 1)},
        "merges": {"log_rows": len(merge_rows), "log_chain_valid": jl.check_chain(merge_rows),
                   "merged": sum(1 for r in merge_rows if r.get("decision") == "merged"),
                   "refused": sum(1 for r in merge_rows if r.get("decision") == "refused")},
        "prompt_tokens": jl.prompt_token_block(all_draws, num_ctx=int(cfg.get("num_ctx", jl.NUM_CTX)),
                                               num_predict=int(cfg.get("num_predict", jl.NUM_PREDICT))),
        # the create rule of Amendment 4 (a): reported, so that its effect can be read apart from the rest
        "create_rule": jl.create_rule_block(all_draws),
        **({"switches": jl.switches_dict(loop.switches)} if loop.lock.get("switches") is not None else {}),
        **({"fewshot": loop.lock["fewshot"]} if loop.lock.get("fewshot") is not None else {}),
        # loop 2: "junior alone" and "junior + tools", side by side (success counts on the tool-fixed edit)
        **({"post_edit_tools": jl.tools_block(all_draws, [*counted_rows, *dry_rows])}
           if loop.switches.post_edit_tools else {}),
        # loop 2: success after mechanical repair only, and after the frontier's feedback (both are 'corrected')
        **({"self_repair": jl.self_repair_block([*counted_rows, *dry_rows], all_draws)}
           if loop.switches.self_repair is not None else {}),
        "draws": draw_rows,
        "inputs": {name: file_sha(name) for name in ("tasks.frozen.jsonl", "selfcheck.json", "reviews_attempt1.jsonl",
                                                     "reviews_attempt2.jsonl", "reviews_merge.jsonl", "merges.jsonl",
                                                     "requests.jsonl", "invocations.jsonl")},
        "tasks": list(rows.values()),
        "not_claimed": "Success here means: passed the frozen gates and one frontier review. It says nothing about "
                       "merge value, about tasks outside this file, or about the model without a guide.",
    }
    # the dry run's tasks are never counted in a loop: enforced here, not left to a sentence in a document
    before = check_dryrun_receipt(getattr(loop.args, "dryrun_receipt", None),
                                  None if loop.shape == "dryrun" else [t.id for t in loop.tasks])
    if before is not None:
        payload["since_dryrun"] = jl.harness_changes(before, payload)
    return payload


def cmd_report(args: argparse.Namespace) -> int:
    loop = Loop(args)
    payload = {**build_payload(loop), "sealed": False, "reported_at": jl.iso_utc(now())}
    write_json(loop.run_dir / "report.json", payload)
    keys = ("loop", "shape", "verdict", "counted", "pilot", "anchor", "descriptions", "agreement", "kill", "incomplete",
            "merges", "prompt_tokens", "since_dryrun")
    print(json.dumps({k: payload[k] for k in keys if k in payload}, indent=1))
    print(json.dumps(payload["dryrun"]["reported"]["all"] if loop.shape == "dryrun" else payload["metrics"]["all"], indent=1))
    return jl.EXIT_OK


def cmd_seal(args: argparse.Namespace) -> int:
    loop = Loop(args)
    out = loop.run_dir / (f"receipt_loop{loop.loop}_dryrun.json" if loop.shape == "dryrun" else f"receipt_loop{loop.loop}.json")
    if out.exists():
        raise Refused(f"{out.name} exists: a loop is sealed once")
    payload = build_payload(loop, final=True)
    owed = {**payload["incomplete"], **payload["dryrun"]["incomplete"],
            **{tid: "anchor review" for tid in payload["anchor"]["incomplete"]}}
    if owed:
        raise Refused(f"the loop is not finished, {len(owed)} task(s) owe a step: {owed}")
    if not payload["merges"]["log_chain_valid"]:
        raise Refused("merges.jsonl is not a valid chain")
    receipt = jl.seal({**payload, "sealed": True, "sealed_at": jl.iso_utc(now())})
    if args.dry_run:
        log(f"dry run: would seal {out.name} ({receipt['receipt_sha256'][:12]})")
        return jl.EXIT_OK
    write_json(out, receipt)
    log(f"sealed {out} sha256 {receipt['receipt_sha256']}")
    print(json.dumps(receipt["dryrun"]["reported"]["all"] if loop.shape == "dryrun" else receipt["verdict"], indent=1))
    if args.export_training:
        return cmd_export_training(args)
    return jl.EXIT_OK


def cmd_export_training(args: argparse.Namespace) -> int:
    loop = Loop(args)
    out = Path(args.out) if getattr(args, "out", None) else loop.run_dir / "training_export"
    if out.exists():
        raise Refused(f"{out} exists: an export is written once, into a new directory")
    rows: list[dict[str, Any]] = []
    for t in loop.tasks:
        prompts = {n: (loop.run_dir / "prompts" / t.id / f"a{n}.txt") for n in (1, 2)}
        st = loop.state(t)
        repaired = range(1, len(loop.rounds(t.id)))  # loop 2: the prompts of the mechanical attempts
        round_files = {r: loop.run_dir / "prompts" / t.id / f"a1r{r}.txt" for r in repaired}
        rows += jl.training_rows(
            t, prompts={n: p.read_text() for n, p in prompts.items() if p.exists()},
            draws=loop.all_draws(t.id),
            selected={n: (st[f"selection{n}"] or {}).get("selected") for n in (1, 2)},
            reviews={n: st[f"review{n}"] for n in (1, 2) if st[f"review{n}"] is not None},
            frontier_draw=st["frontier"],
            review_rounds={1: int((st["selection1"] or {}).get("repair_round") or 0)},
            round_prompts={r: f.read_text() for r, f in round_files.items() if f.exists()})
    anchor_ids = {t.id for t in loop.tasks if t.role == "anchor"}
    if any(r["task_id"] in anchor_ids for r in rows):
        raise Refused("an anchor task reached the training export")  # never expected: training_rows drops them
    if args.dry_run:
        log(f"dry run: would export {len(rows)} row(s) to {out}")
        return jl.EXIT_OK
    out.mkdir(parents=True)
    manifest: dict[str, Any] = {"schema": jl.SCHEMA, "kind": "junior_loop_training_export", "loop": loop.loop,
                                "tasks_sha256": loop.lock["tasks_sha256"], "split_salt": jl.SPLIT_SALT,
                                "heldout_percent": jl.HELDOUT_PERCENT, "anchor_tasks_excluded": len(anchor_ids),
                                "exported_at": jl.iso_utc(now()), "files": {}}
    for split in ("train", "heldout"):
        part = [r for r in rows if r["split"] == split]
        text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in part)
        (out / f"{split}.jsonl").write_text(text)
        manifest["files"][f"{split}.jsonl"] = {
            "rows": len(part), "sha256": jl.sha256_bytes(text.encode()),
            "clusters": len({r["cluster"] for r in part}),
            "by_label_kind": {k: sum(1 for r in part if r["label_kind"] == k)
                              for k in ("junior_success", "junior_failure", "frontier_final", "gates_pass_unreviewed")}}
    write_json(out / "manifest.json", manifest)
    log(f"exported {len(rows)} row(s) to {out}")
    return jl.EXIT_OK


def cmd_gain(args: argparse.Namespace) -> int:
    prev, cur = read_json(Path(args.previous)), read_json(Path(args.current))
    if not prev or not cur or not jl.seal_is_valid(prev) or not jl.seal_is_valid(cur):
        raise Refused("both receipts must exist and carry a valid seal")
    try:
        gain = jl.anchor_gain(prev["anchor"]["direct_by_task"], cur["anchor"]["direct_by_task"])
    except ValueError as exc:
        raise Refused(str(exc)) from exc
    fresh = [r["metrics"]["all"]["direct_rate"] for r in (prev, cur)]
    out = {"schema": jl.SCHEMA, "kind": "junior_loop_gain", "from_loop": prev["loop"], "to_loop": cur["loop"],
           "primary_anchor_set": gain,
           "secondary_fresh_tasks": {"before": fresh[0], "after": fresh[1],
                                     "gain_points": round(100 * ((fresh[1]["rate"] or 0) - (fresh[0]["rate"] or 0)), 2)},
           "receipts": [prev["receipt_sha256"], cur["receipt_sha256"]]}
    print(json.dumps(out, indent=1))
    if args.out:
        write_json(Path(args.out), out)
    return jl.EXIT_OK


# --------------------------------------------------------------------------- CLI

class _ExactParser(argparse.ArgumentParser):
    """Sub-command parser that accepts exact option names only (``--dry`` is not ``--dry-run``)."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs["allow_abbrev"] = False
        super().__init__(*args, **kwargs)


PUBLIC_NAMES_HELP = ("public repository names (owner/name or name), one per line: a private name that stands only "
                     "inside one of them, or inside the task's own repository name, is not refused (Amendment 4)")


LOOP_SIZE_HELP = ("shape loop only: the number of main tasks when it is not 100 (owner decision (a) of PREREG_LOOP2 "
                  "section 13: loop 2 has 50); the pilot, anchor and reserve sets keep their sizes. Frozen into the "
                  "lock's summary as loop_size; without it the lock is the one of loop 1")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                allow_abbrev=False)
    sub = p.add_subparsers(dest="cmd", required=True, parser_class=_ExactParser)

    def common(sp: argparse.ArgumentParser, *, tasks_filter: bool = True) -> None:
        sp.add_argument("--loop", type=int, default=None, help="loop number 1..10")
        sp.add_argument("--run-dir", default=None, help=f"default: {DEFAULT_RUNS}/junior_loop_L<loop>")
        sp.add_argument("--cache", default=str(DEFAULT_CACHE))
        sp.add_argument("--remote-base", default="https://github.com")
        sp.add_argument("--allow-local-remote", action="store_true",
                        help="accept a --remote-base that is a local path or a file:// URL (tests): it is cloned "
                             "whole, never with --filter, and refused when it is a shallow or a partial clone")
        sp.add_argument("--dry-run", action="store_true", help="list what a real run would do; change nothing")
        if tasks_filter:
            sp.add_argument("--only", choices=("all", "main", "pilot", "anchor", "reserve", "dryrun"), default="all")
            sp.add_argument("--task-ids", default=None, help="comma-separated task ids")

    def sandbox(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--test-python", default=str(TEST_PYTHON), help="interpreter that replaces {python} in commands")
        sp.add_argument("--no-unshare", action="store_true", help="tests only: run checks without the network-less namespace")
        sp.add_argument("--num-ctx", type=int, default=jl.NUM_CTX, help="model context in tokens (loop default 8192)")
        sp.add_argument("--num-predict", type=int, default=jl.NUM_PREDICT, help="answer limit in tokens")

    for name in ("validate", "freeze"):
        sp = sub.add_parser(name)
        sp.add_argument("--tasks", required=True, help="JSONL task file")
        sp.add_argument("--shape", choices=("loop", "dryrun", "free"), default="loop",
                        help="loop: 100 main (10 pilot), 20 anchor, 10 reserve on 5 repositories; dryrun: exactly 5 "
                             "tasks on one repository and one specialisation, never counted; free: toy runs")
        sp.add_argument("--loop-size", type=int, default=None, help=LOOP_SIZE_HELP)
        sp.add_argument("--strict", action="store_true",
                        help="warn about every task that has neither acceptance.expect_base nor acceptance.tool_probe")
        sp.add_argument("--dryrun-receipt", default=None,
                        help="sealed receipt of the dry run: refuse a loop file that holds one of its task ids")
        sp.add_argument("--switches", default=None,
                        help="JSON object of the loop-2 switches (docs/junior_pr_loops/IMPLEMENTATION_PLAN_LOOP2.md); "
                             "frozen into tasks.lock.json. Without it every switch is off (the harness of loop 1)")
        if name == "freeze":
            sp.add_argument("--fewshot-file", default=None,
                            help="JSONL of past successes (or a training export) for the switch fewshot; copied into "
                                 "the run directory with its sha256")
            common(sp, tasks_filter=False)
            sp.add_argument("--refreeze", action="store_true", help="replace the frozen file (only before any junior call)")
    ds = sub.add_parser("draw-sets")
    ds.add_argument("--inventory", required=True, help="JSONL of candidate tasks without 'set' and 'pilot'")
    ds.add_argument("--out", required=True, help="task file to write (then: freeze)")
    ds.add_argument("--seed", type=int, default=jl.SEED_BASE)
    ds.add_argument("--anchor-per-repo", type=int, default=jl.ANCHOR_SIZE // jl.N_REPOS)
    ds.add_argument("--reserve-per-repo", type=int, default=jl.RESERVE_SIZE // jl.N_REPOS)
    ds.add_argument("--pilot-per-repo", type=int, default=jl.PILOT_SIZE // jl.N_REPOS)
    ds.add_argument("--shape", choices=("loop", "free"), default="loop")
    ds.add_argument("--loop-size", type=int, default=None, help=LOOP_SIZE_HELP)
    ds.add_argument("--dryrun-receipt", default=None,
                    help="sealed receipt of the dry run: refuse an inventory that holds one of its task ids")
    for name in ("prepare", "selfcheck"):
        sp = sub.add_parser(name)
        common(sp)
        sandbox(sp)
    a = sub.add_parser("attempt")
    common(a)
    sandbox(a)
    a.add_argument("--attempt", type=int, choices=(1, 2), required=True)
    a.add_argument("--hard-stop", required=True, help="ISO-8601 UTC with +00:00, for example 2026-12-25T04:30:00+00:00")
    a.add_argument("--model", default=DEFAULT_MODEL)
    a.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    a.add_argument("--k", type=int, default=jl.DEFAULT_K, help="candidates per task")
    a.add_argument("--temperatures", default=",".join(str(x) for x in jl.DEFAULT_TEMPERATURES))
    a.add_argument("--seed-base", type=int, default=jl.SEED_BASE)
    a.add_argument("--think", choices=("off", "on", "omit"), default="off", help="top-level Ollama 'think' field")
    a.add_argument("--num-gpu", type=int, default=None, help="Ollama num_gpu (layers on the GPU); default: Ollama decides")
    a.add_argument("--draw-timeout", type=float, default=900.0)
    a.add_argument("--min-draw-seconds", type=float, default=300.0, help="do not start a draw closer than this to the hard stop")
    a.add_argument("--judge-scores", default=None, help="JSONL {task_id, attempt, candidate, score}: ranking only")
    a.add_argument("--private-names-file", default=None, help="names the 'public' gate must refuse in added lines")
    a.add_argument("--public-names-file", default=None, help=PUBLIC_NAMES_HELP)
    a.add_argument("--no-gpu", action="store_true", help="tests only (with --fake-responses)")
    a.add_argument("--fake-responses", default=None, help="tests only: scripted fake model")
    f = sub.add_parser("frontier")
    common(f)
    sandbox(f)
    f.add_argument("--patches", required=True, help="directory with <task id>.patch (unified diff) or <task id>.proposal")
    f.add_argument("--private-names-file", default=None, help="names the 'public' gate must refuse in added lines")
    f.add_argument("--public-names-file", default=None, help=PUBLIC_NAMES_HELP)
    pr = sub.add_parser("prs")
    common(pr)
    pr.add_argument("--open-prs", action="store_true", help="really push branches and open PRs")
    pr.add_argument("--private-names-file", default=None, help="one name per line that must never be published")
    pr.add_argument("--public-names-file", default=None, help=PUBLIC_NAMES_HELP)
    pr.add_argument("--max-loop-prs", type=int, default=jl.MAX_LOOP_PRS)
    pr.add_argument("--max-per-repo", type=int, default=jl.MAX_REPO_PRS)
    pr.add_argument("--max-open", type=int, default=10, help="loop PRs open at the same time per repository")
    pr.add_argument("--draft", action="store_true", help="open draft PRs (merge-reviewed never merges a draft)")
    pr.add_argument("--commit-email", default="", help="commit e-mail; empty by default so that none is published")
    pr.add_argument("--model", default=DEFAULT_MODEL)
    for name in ("collect", "report", "seal", "export-training", "merge-reviewed"):
        sp = sub.add_parser(name)
        common(sp)
        if name in ("collect", "merge-reviewed"):
            sp.add_argument("--kill4-preexisting", action="store_true",
                            help="v1.0.0, off by default: a failed check of the default branch that also failed on the "
                                 "commit's first parent is recorded as pre-existing, not as a break")
        if name == "collect":
            sp.add_argument("--kill4-rerun", action="store_true",
                            help="v1.0.0, off by default (owner decision (e) of PREREG_LOOP2): re-run the failed jobs of "
                                 "a loop's merge commit once before STOP_MERGING; STOP only if the re-run fails too")
        if name in ("seal", "report"):
            sp.add_argument("--dryrun-receipt", default=None,
                            help="sealed receipt of the dry run: the receipt then says what changed in the harness "
                                 "since; refused when one of its task ids is in this loop")
        if name == "seal":
            sp.add_argument("--export-training", action="store_true", help="also write the training export")
        if name == "export-training":
            sp.add_argument("--out", default=None, help="default: <run dir>/training_export")
        if name == "merge-reviewed":
            sp.add_argument("--max-merges", type=int, default=5, help="merges per call")
            sp.add_argument("--prefer-method", choices=jl.MERGE_METHODS, default="squash",
                            help="used when the repository allows it; otherwise the first allowed method")
            sp.add_argument("--include-frontier-patches", action="store_true",
                            help="also merge PRs written by the frontier (by default they wait for the owner)")
            sp.add_argument("--include-dryrun", action="store_true",
                            help="also merge PRs of a dry run (by default none is merged)")
            sp.add_argument("--delete-merged-branch", action="store_true",
                            help="delete the loop's own branch after its PR is merged")
            sp.add_argument("--owner-policy", default=None,
                            help="v1.0.0: owner policy file (JSON, agora_control.control_center.policy); a PR of a "
                                 "repository in its no_ci_repos with no check at all is merged on its ok merge row and "
                                 "passing sandbox gates after a 30-minute grace. Default: no such repository")
    ub = sub.add_parser("update-branch")
    common(ub)
    ub.add_argument("--repos", required=True,
                    help="v1.0.0: comma-separated owner/name of the repositories that require up-to-date branches")
    ub.add_argument("--update-state-dir", default=None,
                    help="folder of the per-repository state files, shared with control_center.py "
                         "strict-branch-updater (default: <control root>/maintenance/strict_branch_updater)")
    g = sub.add_parser("gain")
    g.add_argument("--previous", required=True, help="sealed receipt of the earlier loop")
    g.add_argument("--current", required=True, help="sealed receipt of the later loop")
    g.add_argument("--out", default=None)
    return p


COMMANDS = {"validate": cmd_validate, "draw-sets": cmd_draw_sets, "freeze": cmd_freeze, "prepare": cmd_prepare, "selfcheck": cmd_selfcheck,
            "attempt": cmd_attempt, "frontier": cmd_frontier, "prs": cmd_prs, "collect": cmd_collect,
            "merge-reviewed": cmd_merge_reviewed, "report": cmd_report, "seal": cmd_seal,
            "export-training": cmd_export_training, "gain": cmd_gain, "update-branch": cmd_update_branch}


def kill_scope_leftovers() -> list[int]:
    """Under the launcher, the scope of this run holds this process and what it started.  When the
    command ends, anything still there was left behind (a daemon of a test, a stray git): kill it.
    Does nothing outside a scope made by the launcher."""
    own = caps()
    cgroup = str(own.get("cgroup") or "")
    if own.get("launcher") != "systemd-scope" or not cgroup.rsplit("/", 1)[-1].endswith(".scope"):
        return []
    try:
        text = (CGROUP_ROOT / cgroup.lstrip("/") / "cgroup.procs").read_text()
    except OSError:
        return []
    left = jl.scope_leftovers(text, os.getpid())
    for pid in left:
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    if left:
        log(f"WARNING: {len(left)} process(es) were still in the scope of this run at its end and were killed: {left}")
    return left


def _stop_on_signal(signum: int, _frame: Any) -> None:
    """SIGTERM or SIGHUP becomes an exception, so the command being waited for is killed with its
    process group (``wave.communicate_or_kill``) and every ``finally`` runs (unload, lease release)."""
    raise SystemExit(128 + signum)


def install_signal_handlers() -> None:
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, _stop_on_signal)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return COMMANDS[args.cmd](args)
    except Refused as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return jl.EXIT_REFUSED
    except subprocess.TimeoutExpired as exc:
        what = " ".join(str(c) for c in exc.cmd[:6]) if isinstance(exc.cmd, (list, tuple)) else str(exc.cmd)
        print(f"STOPPED: '{what} ...' did not end within {exc.timeout:.0f} s; its process group was killed. Do not run "
              "the command again before reading: pgrep -c git ; sudo -n journalctl -k --since \"-20 min\" | "
              "grep -i -E \"oom|Killed process\"", file=sys.stderr)
        return jl.EXIT_TIMEOUT
    finally:
        while _OPEN_LOCKS:
            _OPEN_LOCKS.pop().close()
        kill_scope_leftovers()


if __name__ == "__main__":
    install_signal_handlers()
    raise SystemExit(main())
