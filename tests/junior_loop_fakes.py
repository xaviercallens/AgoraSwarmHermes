"""Fakes for the tests of the loop supervisor: a run directory made by hand and a fake runner.

The fake runner stands in for ``scripts/run_junior_pr_loop.sh``.  It writes the files the real runner
writes (``selfcheck.json``, ``draws/``, ``selection/``, ``prs/``, ``merges.jsonl``, the receipt), by the
runner's rules, and it can stop early, never start, crash in the middle of a phase or never come back.
No git, no GPU, no network, no subprocess: everything is in the pytest temp directory.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from agora_control import junior_loop as jl
from agora_control import junior_loop_supervisor as sup

T0 = dt.datetime(2026, 12, 26, 8, 0, tzinfo=dt.timezone.utc)
SHA = "a" * 40
HEAD = "c" * 40
DIFF = "diff --git a/README.md b/README.md\n--- a/README.md\n+++ b/README.md\n@@ -1 +1 @@\n-Hello teh world\n+Hello the world\n"
GREEN = {"total": 1, "success": ["ci"], "skipped": [], "pending": [], "failed": []}
PENDING = {"total": 1, "success": [], "skipped": [], "pending": ["ci"], "failed": []}
FAILED = {"total": 1, "success": [], "skipped": [], "pending": [], "failed": ["ci"]}
# GitHub found no runner for one job (cancelled): the CI of rusty-SUNDIALS #107 on 25 Dec 2026, in small
INFRA = {"total": 2, "success": ["ci"], "skipped": [], "pending": [], "failed": [], "infra": ["macos"]}


class Clock:
    def __init__(self, start: dt.datetime = T0) -> None:
        self.t = start

    def __call__(self) -> dt.datetime:
        return self.t

    def forward(self, **kw: float) -> None:
        self.t += dt.timedelta(**kw)


def task(tid: str, **over: Any) -> dict[str, Any]:
    row = {"id": tid, "loop": 1, "repo": "own/proj", "base_sha": SHA, "category": "maintenance",
           "specialisation": "python", "allowed_files": ["README.md"],
           "guide": "Fix the typo 'teh' in README.md. Readers stumble on it.",
           "acceptance": {"cmd": ["grep", "-q", "Hello the world", "README.md"],
                          "files": {"acc/check_hidden.py": "HIDDEN_ACCEPTANCE_LINE = 'only the runner and the frontier see this'\n"}},
           "pr_title": "Fix a typo in the README", "pr_body": "Fixes the typo `teh` in the README."}
    row.update(over)
    return row


def toy_rows() -> list[dict[str, Any]]:
    """2 pilot tasks, 2 other main tasks, 1 anchor task: the shape of a loop, in small."""
    return [task("p1", pilot=True), task("p2", pilot=True), task("m1"), task("m2"),
            task("a1", set="anchor", cluster="own/proj::anchor")]


def make_run(tmp_path: Path, rows: list[dict[str, Any]] | None = None, *, shape: str = "free",
             name: str = "junior_loop_L1", harness: str = "frozen-harness") -> Path:
    run = tmp_path / name
    run.mkdir(parents=True)
    text = "".join(json.dumps(r) + "\n" for r in (toy_rows() if rows is None else rows))
    (run / "tasks.frozen.jsonl").write_text(text)
    summary = jl.check_task_set(jl.parse_tasks_text(text), shape=shape)
    (run / "tasks.lock.json").write_text(json.dumps(jl.freeze_record(jl.sha256_bytes(text.encode()), summary, harness, T0)))
    return run


def write(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1, sort_keys=True))


def add_reviews(run: Path, attempt: int, rows: list[dict[str, Any]], clock: Clock | None = None) -> None:
    """Append review rows the way a frontier session writes them."""
    at = jl.iso_utc(clock() if clock else T0)
    with (run / f"reviews_attempt{attempt}.jsonl").open("a") as fh:
        for r in rows:
            fh.write(json.dumps({"attempt": attempt, "reviewer": "claude-code", "reviewed_at": at, "feedback": "", **r}) + "\n")


def ok(tid: str, candidate: int = 0) -> dict[str, Any]:
    return {"task_id": tid, "candidate": candidate, "verdict": "ok", "description_true": True}


def defect(tid: str, candidate: int | None = 0) -> dict[str, Any]:
    return {"task_id": tid, "candidate": candidate, "verdict": "defect", "feedback": "The change is not what the guide asks.",
            "description_true": None if candidate is None else True}


def add_merge_reviews(run: Path, ids: list[str], *, verdict: str = "ok", head: str = HEAD, clock: Clock | None = None) -> None:
    at = jl.iso_utc(clock() if clock else T0)
    with (run / "reviews_merge.jsonl").open("a") as fh:
        for tid in ids:
            fh.write(json.dumps({"task_id": tid, "verdict": verdict, "head_sha": head, "reviewed_at": at,
                                 "reviewer": "claude-code"}) + "\n")


class FakeRunner:
    """The launcher of the tests.  ``script`` holds what the next launches do; an empty script means
    "do the whole step and exit 0"."""

    def __init__(self, run: Path, clock: Clock) -> None:
        self.run, self.clock = run, clock
        self.calls: list[list[str]] = []
        self.script: list[tuple] = []
        self.passing: dict[tuple[str, int], list[bool]] = {}
        self.draws_written: list[str] = []      # one entry per draw file written: a draw is never written twice
        self.opened: list[str] = []             # one entry per PR really opened: a PR is never opened twice
        self.pr_outcome: dict[str, str] = {}    # task id -> an outcome other than pr_opened, used once
        self.ci: dict[str, dict[str, Any]] = {}
        self.base_ci: dict[str, Any] = dict(GREEN)
        self.pr_head: dict[str, str] = {}       # task id -> the head GitHub shows (after an "Update branch")
        self.reruns: dict[str, list[str]] = {}  # task id -> suggested 'gh run rerun' commands of collect
        self.pids = iter(range(4000, 9000))

    # ---- the launcher interface
    def __call__(self, argv, log_path, timeout_s, started):
        self.calls.append(list(argv))
        started(next(self.pids))
        how = self.script.pop(0) if self.script else ("ok",)
        log = Path(log_path)
        if how[0] == "rc":                      # ("rc", code, text of the log): nothing is done
            log.write_text(how[2] if len(how) > 2 else "")
            return how[1], False
        if how[0] == "timeout":                 # the supervisor's own time limit
            log.write_text("still running\n")
            return None, True
        limit = how[1] if how[0] in ("partial", "crash", "die") else None
        finished = self.step(argv, limit)
        if how[0] == "die":                     # the supervisor itself dies here: nothing is recorded
            raise SystemExit(137)
        if how[0] == "crash":
            log.write_text("Traceback (most recent call last):\n  File \"run_junior_pr_loop.py\"\nKeyError: 'boom'\n")
            return 1, False
        if not finished:
            log.write_text("stopped early (hard stop reached). Run the same command again to resume.\n")
            return jl.EXIT_PARTIAL, False
        if finished == "stop_merging":
            log.write_text("KILL CRITERION: merged loop PR(s) break the default branch. STOP_MERGING written.\n")
            return jl.EXIT_REFUSED, False
        log.write_text(f"{argv[0]} done\n")
        return jl.EXIT_OK, False

    # ---- the steps
    def step(self, argv: list[str], limit: int | None) -> Any:
        def arg(flag: str) -> str | None:
            return argv[argv.index(flag) + 1] if flag in argv else None

        command = argv[0]
        if command == "selfcheck":
            view = sup.RunView(self.run)
            write(self.run / "selfcheck.json", {"tasks_sha256": view.lock["tasks_sha256"],
                                                "results": {t.id: {"ok": True, "problems": []} for t in view.tasks}})
            return True
        if command == "attempt":
            return self.attempt(int(arg("--attempt")), arg("--only") or "all", limit)
        if command == "prs":
            return self.prs("--open-prs" in argv, "--draft" in argv)
        if command == "collect":
            return self.collect()
        if command == "merge-reviewed":
            return self.merge((arg("--task-ids") or "").split(","))
        if command == "seal":
            view = sup.RunView(self.run)
            receipt = jl.seal({"schema": jl.SCHEMA, "kind": "junior_loop_receipt", "loop": view.loop, "sealed": True,
                               "sealed_at": jl.iso_utc(self.clock()), "tasks": [{"task_id": t.id} for t in view.tasks],
                               "argv": argv[3:]})
            write(self.run / view.receipt_name, receipt)
            return True
        raise AssertionError(f"the supervisor asked the launcher for an unknown step: {argv}")

    def pick(self, view: sup.RunView, only: str) -> list[jl.Task]:
        return {"all": view.tasks, "main": [t for t in view.tasks if t.role == "main"],
                "pilot": [t for t in view.tasks if t.pilot], "anchor": [t for t in view.tasks if t.role == "anchor"],
                "reserve": [t for t in view.tasks if t.role == "reserve"],
                "dryrun": [t for t in view.tasks if t.role == "dryrun"]}[only]

    def attempt(self, n: int, only: str, limit: int | None) -> bool:
        view = sup.RunView(self.run)
        facts = view.facts()
        tasks = self.pick(view, only)
        if n == 2:
            tasks = [t for t in tasks if t.role != "anchor" and facts[t.id].review1 is not None
                     and not (facts[t.id].sel1["selected"] is not None and facts[t.id].review1.verdict == "ok")]
        if not (self.run / "run_config.json").exists():
            write(self.run / "run_config.json", {"k": 3, "model": "fake", "selection_rule": jl.AGREEMENT_RULE})
        made = 0
        for t in tasks:
            for i in range(3):
                path = self.run / "draws" / t.id / f"a{n}-c{i}.json"
                if path.exists():
                    continue
                if limit is not None and made >= limit:
                    return False
                passed = self.passing.get((t.id, n), [True, True, True])[i]
                write(path, {"task_id": t.id, "attempt": n, "candidate": i, "passed": passed, "gated": True,
                             "failed_gate": None if passed else "acceptance", "title": "Fix a typo in the README",
                             "gates": [] if passed else [jl.gate("acceptance", "failed", "acceptance check failed (rc=1)")],
                             "rationale": "The README says 'teh'; this edit writes 'the'.", "text": "TITLE: Fix a typo",
                             "diff": DIFF, "result_classes": {"README.md": "text:same" if passed else f"text:{i}"},
                             "harness": "H", "gate_harness": "G", "tokens": {"prompt": 100, "completion": 20},
                             "model_seconds": 1.5, "gated_at": jl.iso_utc(self.clock())})
                self.draws_written.append(f"{t.id}/a{n}-c{i}")
                made += 1
            draws = view.__class__(self.run).draws(t.id, n)
            sel = jl.select_candidate(draws, rule=jl.AGREEMENT_RULE)
            write(self.run / "selection" / f"a{n}" / f"{t.id}.json", {"task_id": t.id, "attempt": n, **sel,
                                                                    "agreement_pairs": []})
        stamp = self.clock().strftime("%Y%m%dT%H%M%S") + f"{len(self.calls):06d}"
        write(self.run / "phases" / f"{stamp}-generate-a{n}.json", {"phase": f"generate-a{n}", "attempt": n,
                                                                    "draws_made": made, "lease_seconds": 2.0 * made})
        return True

    def prs(self, really: bool, draft: bool) -> bool:
        view = sup.RunView(self.run)
        if not really:
            return True
        used = (view.read_json("pr_state.json") or {"prs": {}})["prs"]
        for t in view.tasks:
            f = view.facts()[t.id]
            if t.role == "anchor" or f.outcome not in jl.PRODUCERS:
                continue
            rec = f.pr
            if rec and rec.get("created_by_loop") and rec.get("pr_url"):
                continue
            base = {"task_id": t.id, "repo": t.repo, "producer": f.outcome, "merged": False}
            if t.id in self.pr_outcome:
                outcome = self.pr_outcome.pop(t.id)
                write(self.run / "prs" / f"{t.id}.json", {**base, "created_by_loop": False, "pr_url": None, "pr_number": None,
                                                         "outcome": outcome, "reason": "scripted",
                                                         **({"policy_bypass": True} if outcome == "integrity_error" else {})})
                continue
            number = 500 + len(self.opened)
            self.opened.append(t.id)
            used[t.repo] = used.get(t.repo, 0) + 1
            write(self.run / "prs" / f"{t.id}.json", {
                **base, "created_by_loop": True, "outcome": "pr_opened", "pr_number": number, "draft": draft,
                "pr_url": f"https://github.com/own/proj/pull/{number}", "branch": f"agora/junior/L1-{t.id}",
                "head_sha": HEAD, "opened_at": jl.iso_utc(self.clock())})
        write(self.run / "pr_state.json", {"prs": used})
        return True

    def collect(self) -> Any:
        view = sup.RunView(self.run)
        broke = False
        for t in view.tasks:
            rec = view.facts()[t.id].pr
            if not rec or not rec.get("pr_number"):
                continue
            merged = bool(rec.get("merged"))
            rec.update(state="MERGED" if merged else rec.get("force_state", "OPEN"), collected_at=jl.iso_utc(self.clock()),
                       ci=dict(self.ci.get(t.id, GREEN)), pr_head_sha=self.pr_head.get(t.id, rec.get("head_sha")),
                       ci_infra_rerun=list(self.reruns.get(t.id, [])))
            if merged:
                rec.update(merge_commit="d" * 40, base_ci_after_merge=dict(self.base_ci))
                broke = broke or bool(self.base_ci.get("failed"))
            write(self.run / "prs" / f"{t.id}.json", rec)
        if broke:
            (self.run / "STOP_MERGING").write_text("a merged PR breaks the default branch\n")
            return "stop_merging"
        return True

    def merge(self, ids: list[str]) -> bool:
        view = sup.RunView(self.run)
        path = self.run / "merges.jsonl"
        rows = [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []
        for tid in [i for i in ids if i]:
            rec = view.facts()[tid].pr
            review = view.merge_reviews.get(tid)
            head = rec.get("pr_head_sha") or rec["head_sha"]
            good = review is not None and review.verdict == "ok" and review.head_sha == head and not rec.get("merged")
            rows.append(jl.chain_row(rows[-1]["row_sha256"] if rows else "", {
                "at": jl.iso_utc(self.clock()), "task_id": tid, "decision": "merged" if good else "refused"}))
            if good:
                write(self.run / "prs" / f"{tid}.json", {**rec, "merged": True, "merged_at": jl.iso_utc(self.clock())})
        path.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
        return True


class Rig:
    """A run directory, a clock, a fake runner and the injected effects of the supervisor."""

    def __init__(self, tmp_path: Path, rows: list[dict[str, Any]] | None = None, **kw: Any) -> None:
        self.run = make_run(tmp_path, rows, **kw)
        self.clock = Clock()
        self.runner = FakeRunner(self.run, self.clock)
        self.cfg = sup.Config()
        self.boot = "boot-1"
        self.alive = False
        self.oom: bool | None = False
        self.pause = False
        self.events: list[dict[str, Any]] = []   # AMCP events really "published"
        self.status_files: list[str] = []
        self.publish_error: Exception | None = None

    def configure(self, **kw: Any) -> sup.Config:
        self.cfg = sup.parse_config({**sup.config_dict(self.cfg), **kw})
        return self.cfg

    def publish(self, event):
        if self.publish_error is not None:
            raise self.publish_error
        self.events.append(dict(event))
        return f"amcp-{len(self.events):016x}"

    def publish_status(self, path, event):
        if self.publish_error is not None:
            raise self.publish_error
        self.status_files.append(Path(path).read_text())
        return f"amcp-status-{len(self.status_files)}"

    def fx(self) -> sup.Effects:
        return sup.Effects(launch=self.runner, now=self.clock, boot_id=lambda: self.boot, pid_alive=lambda pid: self.alive,
                           previous_boot_oom=lambda: self.oom, paused=lambda: self.pause, publish=self.publish,
                           publish_status=self.publish_status)

    def tick(self, **kw: Any) -> dict[str, Any]:
        """One tick, five minutes after the one before (the timer), with everything read again from disk."""
        self.clock.forward(minutes=5)
        return sup.tick(self.run, self.cfg, self.fx(), **kw)

    def state(self) -> dict[str, Any]:
        return json.loads((self.run / sup.STATE_FILE).read_text())

    def log(self) -> list[dict[str, Any]]:
        return [json.loads(x) for x in (self.run / sup.EVENTS_FILE).read_text().splitlines()]

    def steps(self) -> list[str]:
        """The steps launched so far, as 'command' or 'attempt-N-set'."""
        out = []
        for argv in self.runner.calls:
            if argv[0] == "attempt":
                out.append(f"attempt-{argv[argv.index('--attempt') + 1]}-{argv[argv.index('--only') + 1]}")
            else:
                out.append(argv[0])
        return out

    def ack(self, name: str) -> None:
        sup.acknowledge(self.run, name, by="claude-code-control", note="test", now=self.clock())

    def frontier_reference(self, tid: str) -> None:
        write(self.run / "draws" / tid / "frontier.json", {"task_id": tid, "source": "frontier", "passed": True,
                                                           "diff": "FRONTIER_REFERENCE_PATCH_TEXT_NEVER_SHARED\n"})
