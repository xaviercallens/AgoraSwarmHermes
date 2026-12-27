"""Loop supervisor of the guided junior PR loop: a resumable state machine (no subprocess, no network).

A loop runs for days.  The runner (``scripts/run_junior_pr_loop.py``) does one phase per command and
stops; someone has to call the next command, wait for the GPU, poll CI and notice a stop.  This module
is that someone, for the mechanical part only:

* :class:`RunView` reads the run directory **as the runner left it** (frozen task file, ``selfcheck.json``,
  ``draws/``, ``selection/``, the review files, ``prs/``, ``phases/``, ``pr_state.json``, the sealed
  receipt).  What is done is derived from those files, never from the supervisor's memory, so a tick after
  a crash or a reboot does not repeat a finished step.
* :func:`plan` says what is due: mechanical steps (selfcheck, attempt N for a set, prs, collect,
  merge-reviewed, seal) and work items for a frontier agent or the owner (reviews, the pilot go/no-go,
  the escalation, the merge reviews).  The supervisor never writes a review and never asks for a merge
  without an ``ok`` row in ``reviews_merge.jsonl``.
* :func:`tick` runs **at most one** due step through an injected launcher, records the result in
  ``supervisor_state.json`` (atomic write) and in ``supervisor_events.jsonl`` (each row carries the hash
  of the row before), and stops.  Exit codes of the runner: 0 done; 3 stopped early, resumed at the next
  tick (bounded, and stopped when nothing moves); 75 never started, tried again later with a back-off;
  4 and 2 and anything unknown: ``NEEDS_HUMAN``, never a blind retry.
* :func:`snapshot`, :func:`render_status` and :func:`status_event` give ``STATUS.md`` and the small JSON
  of the AMCP status event.  Publishing is injected and never blocks the loop: a failed event stays in
  the outbox and is tried again at the next tick.

The effects (launcher, clock, boot id, publisher) come from ``scripts/junior_loop_supervisor.py``.
Operations guide: ``docs/junior_pr_loops/OPERATIONS.md``.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from agora_control import junior_loop as jl

SCHEMA = "agora.junior_loop_supervisor/1.0"
STATUS_SCHEMA = "agora.junior_loop_status/1.0"

STATE_FILE = "supervisor_state.json"
EVENTS_FILE = "supervisor_events.jsonl"
CONFIG_FILE = "supervisor_config.json"
STATUS_FILE = "STATUS.md"
WORK_DIR = "supervisor"  # logs/ and outbox/ of the supervisor, inside the run directory

READY = "READY"                        # a mechanical step is due: the next tick runs it
RUNNING = "RUNNING"                    # a step is in flight (written before the launcher is called)
WAITING_FRONTIER = "WAITING_FRONTIER"  # a frontier agent or the owner has work items
WAITING_GPU = "WAITING_GPU"            # exit 75 (lease busy, foreign model, VRAM floor) or outside the GPU window
WAITING_CI = "WAITING_CI"              # nothing to do but poll CI
PAUSED = "PAUSED"                      # the PAUSE file is present
NEEDS_HUMAN = "NEEDS_HUMAN"            # exit 2, exit 4, an unknown end, a kill criterion: no retry before a human looked
DEADLINE = "DEADLINE"                  # the per-loop hard deadline is past
DONE = "DONE"                          # sealed, and no PR is left that the supervisor may act on
STATES = (READY, RUNNING, WAITING_FRONTIER, WAITING_GPU, WAITING_CI, PAUSED, NEEDS_HUMAN, DEADLINE, DONE)

ACKS = ("pilot-go", "escalation-closed", "kill-override")
BUSY_MARK = "another junior-loop runner is using"
CHECK_BEFORE_RETRY = 'pgrep -c git ; sudo -n journalctl -k --since "-20 min" | grep -i -E "oom|Killed process"'
RETRYABLE_PR_OUTCOMES = frozenset({"max_open_reached", "gh_error", "push_failed", "pr_create_failed"})
HARNESS_RELATIVE = ("src/agora_control/junior_loop.py", "src/agora_control/ow_autonomy.py",
                    "src/agora_control/scrubber.py", "scripts/run_junior_pr_loop.py",
                    "scripts/run_ow_autonomy_wave.py")
POST_MERGE_SETTLE_MINUTES = 10  # a reading of the default branch's CI this long after a merge is taken as final
NO_CI_GRACE_MINUTES = 30        # a PR whose CI reported nothing for this long is treated as "no CI"
MAX_OUTBOX = 200
_WINDOW_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)$")
_SENDER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._*?-]{0,63}$")
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class ConfigError(ValueError):
    """The supervisor configuration of a run, or a word given to it, is malformed."""


class StateError(RuntimeError):
    """``supervisor_state.json`` cannot be read: nothing is written over it."""


# --- configuration -------------------------------------------------------------------------

@dataclass(frozen=True)
class Config:
    """Supervisor settings of one run directory (``supervisor_config.json``).  Every default is the
    cautious one: no PR is opened and no remote review is accepted unless the file says so."""

    launcher: str = ""                    # scripts/run_junior_pr_loop.sh of the checkout the run was frozen with
    deadline: str | None = None           # per-loop hard deadline, ISO-8601 ending with +00:00
    gpu_window_utc: str | None = None     # "HH:MM-HH:MM" (UTC) for GPU steps; None: any time
    max_attempt_minutes: int = 240        # hard stop of one attempt command, from its start
    min_attempt_minutes: int = 20         # do not start an attempt with less time than this
    prs: str = "ask"                      # ask (a work item for the owner) | open | skip
    draft: bool | None = None             # None: drafts for a dry run, ready PRs for a loop
    private_names_file: str | None = None
    merge_reviewed: bool = True           # run merge-reviewed when reviews_merge.jsonl holds an ok row
    include_dryrun: bool = False
    include_frontier_patches: bool = False
    delete_merged_branch: bool = False
    max_merges: int = 5
    pilot_gate: bool = True               # wait for 'ack pilot-go' between the pilot and the other tasks
    anchor_reference: str = "require"     # require (a frontier patch per anchor task first) | skip
    allow_harness_change: bool = False    # run attempts although the launcher's harness is not the frozen one
    export_training: bool = True
    dryrun_receipt: str | None = None
    collect_minutes: int = 10
    collect_idle_minutes: int = 60
    retry_minutes: int = 30               # between two 'prs' calls that only retry
    merge_minutes: int = 10               # between two 'merge-reviewed' calls
    seal_ci_wait_hours: float = 12.0      # seal although CI is still pending this long after a PR was opened
    backoff_base_minutes: int = 5
    backoff_max_minutes: int = 60
    max_partials: int = 40                # exit 3 of one step, in a row
    max_stalls: int = 3                   # exit 3 without any new file, in a row
    max_never_started: int = 0            # exit 75 of one step, in a row; 0: no limit (the deadline bounds it)
    max_reboot_resumes: int = 2           # automatic resumes of one step after a reboot, in a row
    step_timeout_minutes: int = 180       # non-attempt steps; an attempt gets its hard stop plus this
    runner_args: Mapping[str, Sequence[str]] = field(default_factory=dict)  # common / sandbox / attempt / prs
    amcp_enabled: bool = True
    amcp_sender: str = "junior-loop-supervisor"
    status_publish_hours: float = 3.0     # STATUS.md is published at most this often; 0: never by the tick
    remote_reviews: bool = False          # publish review requests and read verdicts at each tick
    remote_senders: Sequence[str] = ("agy-*", "claude-code-*")
    frontier_senders: Sequence[str] = ("agy-*", "claude-code-*")
    accept_remote_after_hours: float | None = None  # None: remote verdicts are advisory (the default)
    max_requests_per_tick: int = 25
    # v1.0.0 (lessons of loops 1 and 2).  Off by default: a run registered before keeps the steps it had, and a
    # launcher of an older checkout never gets a flag it does not know (the flags are passed only when on).
    kill4_preexisting: bool = False       # collect / merge-reviewed --kill4-preexisting
    kill4_rerun: bool = False             # collect --kill4-rerun (owner decision (e) of PREREG_LOOP2)
    owner_policy_file: str | None = None  # merge-reviewed --owner-policy (repositories whose loop PRs get no CI)
    strict_update_repos: Sequence[str] = ()  # plan the runner's 'update-branch' step for these repositories


_RUNNER_ARG_KEYS = ("common", "sandbox", "attempt", "prs")
# Settings added in v1.0.0: written into supervisor_config.json only when they differ from their default, so that
# a configuration written by this version is still read by a supervisor of an older checkout (it refuses unknown keys).
LATE_KEYS = ("kill4_preexisting", "kill4_rerun", "owner_policy_file", "strict_update_repos")
POLLING_STEPS = ("merge-reviewed", "update-branch", "collect")
_NULLABLE = ("deadline", "gpu_window_utc", "private_names_file", "dryrun_receipt", "draft", "accept_remote_after_hours",
             "owner_policy_file")


def parse_config(obj: Any) -> Config:  # noqa: C901 - one flat list of rules
    """Validate a configuration object.  Unknown keys are refused: a typo must not become a default."""
    if not isinstance(obj, dict):
        raise ConfigError("the supervisor configuration must be a JSON object")
    known = {f.name for f in fields(Config)}
    unknown = sorted(set(obj) - known)
    if unknown:
        raise ConfigError(f"unknown configuration keys: {unknown}")
    defaults = Config()
    out: dict[str, Any] = {}
    for name, value in obj.items():
        default = getattr(defaults, name)
        if name in _NULLABLE and value is None:
            out[name] = None
        elif name == "runner_args":
            if not isinstance(value, dict) or set(value) - set(_RUNNER_ARG_KEYS) or not all(
                    isinstance(v, list) and all(isinstance(x, str) for x in v) for v in value.values()):
                raise ConfigError(f"runner_args must map {list(_RUNNER_ARG_KEYS)} to lists of strings")
            out[name] = {k: tuple(v) for k, v in value.items()}
        elif name in ("remote_senders", "frontier_senders"):
            if not isinstance(value, list) or not all(isinstance(x, str) and _SENDER_RE.match(x) for x in value):
                raise ConfigError(f"{name} must be a list of sender names or patterns such as 'agy-*'")
            out[name] = tuple(value)
        elif name == "strict_update_repos":
            if not isinstance(value, list) or not all(isinstance(x, str) and _REPO_RE.match(x) for x in value):
                raise ConfigError("strict_update_repos must be a list of repositories owner/name")
            out[name] = tuple(sorted(set(value)))
        elif isinstance(default, bool) or name == "draft":
            if not isinstance(value, bool):
                raise ConfigError(f"{name} must be true or false")
            out[name] = value
        elif isinstance(default, (int, float)) or name == "accept_remote_after_hours":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                raise ConfigError(f"{name} must be a number, zero or more")
            out[name] = int(value) if isinstance(default, int) else float(value)
        else:
            if not isinstance(value, str):
                raise ConfigError(f"{name} must be a string")
            out[name] = value
    cfg = Config(**out)
    if cfg.prs not in ("ask", "open", "skip"):
        raise ConfigError("prs must be ask, open or skip")
    if cfg.anchor_reference not in ("require", "skip"):
        raise ConfigError("anchor_reference must be require or skip")
    if cfg.deadline is not None and parse_time(cfg.deadline) is None:
        raise ConfigError(f"deadline must be ISO-8601 ending with +00:00 (never 'Z'): {cfg.deadline!r}")
    if cfg.gpu_window_utc is not None and not _WINDOW_RE.match(cfg.gpu_window_utc):
        raise ConfigError("gpu_window_utc must be HH:MM-HH:MM (UTC), for example 20:00-04:30")
    if not set(cfg.frontier_senders) <= set(cfg.remote_senders):
        raise ConfigError("frontier_senders must be a part of remote_senders")
    if cfg.min_attempt_minutes < 6:
        raise ConfigError("min_attempt_minutes must be at least 6 (the runner keeps 5 minutes before a hard stop)")
    if "*" in cfg.amcp_sender or "?" in cfg.amcp_sender or not _SENDER_RE.match(cfg.amcp_sender):
        raise ConfigError("amcp_sender must be a plain sender name")
    return cfg


def config_dict(cfg: Config) -> dict[str, Any]:
    """The configuration as it is written to ``supervisor_config.json``."""
    out = asdict(cfg)
    out["runner_args"] = {k: list(v) for k, v in cfg.runner_args.items()}
    out["remote_senders"], out["frontier_senders"] = list(cfg.remote_senders), list(cfg.frontier_senders)
    out["strict_update_repos"] = list(cfg.strict_update_repos)
    defaults = asdict(Config())
    for key in LATE_KEYS:
        if out[key] == defaults[key] or (key == "strict_update_repos" and not out[key]):
            del out[key]
    return out


def load_config(run_dir: Path) -> Config:
    path = Path(run_dir) / CONFIG_FILE
    if not path.exists():
        return Config()
    try:
        return parse_config(json.loads(path.read_text()))
    except ValueError as exc:  # ConfigError and a JSON error alike
        raise ConfigError(f"{path.name}: {exc}") from exc


# --- small helpers -------------------------------------------------------------------------

def write_json_atomic(path: Path, obj: Any) -> None:
    """Write through a temporary file, fsync, rename, fsync of the directory: a reader (or the next boot)
    sees the old file or the new one, never a part of one."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w") as fh:
        fh.write(json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def parse_time(text: Any) -> dt.datetime | None:
    try:
        return jl.parse_utc(text)
    except (ValueError, TypeError):
        return None


def minutes_since(text: Any, now: dt.datetime) -> float | None:
    then = parse_time(text)
    return None if then is None else (now - then).total_seconds() / 60.0


def in_window(window: str | None, now: dt.datetime) -> tuple[bool, dt.datetime | None]:
    """(inside the daily UTC window, when the current window ends).  ``None``: always inside, no end."""
    if window is None:
        return True, None
    m = _WINDOW_RE.match(window)
    if m is None:
        raise ConfigError(f"bad GPU window {window!r}")
    start, end = dt.time(int(m.group(1)), int(m.group(2))), dt.time(int(m.group(3)), int(m.group(4)))
    now = now.astimezone(dt.timezone.utc)
    clock, day = now.time().replace(tzinfo=None), now.date()

    def at(d: dt.date, t: dt.time) -> dt.datetime:
        return dt.datetime.combine(d, t, tzinfo=dt.timezone.utc)

    if start <= end:
        return (True, at(day, end)) if start <= clock < end else (False, None)
    if clock >= start:  # a window over midnight: the evening part
        return True, at(day + dt.timedelta(days=1), end)
    return (True, at(day, end)) if clock < end else (False, None)


def backoff_minutes(count: int, cfg: Config) -> float:
    """Wait before the next try of a step that never started ``count`` times: base, doubled, capped."""
    return float(min(cfg.backoff_max_minutes, cfg.backoff_base_minutes * 2 ** max(0, min(count - 1, 16))))


def launcher_harness_fingerprint(launcher: str) -> str | None:
    """Harness fingerprint of the checkout a launcher belongs to (``<checkout>/scripts/<launcher>``), as
    ``freeze`` computes it.  ``None`` when the harness files are not there (a test double)."""
    if not launcher:
        return None
    root = Path(launcher).resolve().parent.parent
    paths = [root / rel for rel in HARNESS_RELATIVE]
    if not all(p.is_file() for p in paths):
        return None
    return jl.harness_fingerprint(paths)


# --- the run directory, as the runner left it ----------------------------------------------

@dataclass
class TaskFacts:
    task: jl.Task
    sel1: dict[str, Any] | None
    sel2: dict[str, Any] | None
    review1: jl.Review | None
    review2: jl.Review | None
    frontier: dict[str, Any] | None
    outcome: str
    complete: bool
    owed: str | None
    pr: dict[str, Any] | None


class RunView:
    """Read-only view of one run directory.  Nothing here writes, calls a program or opens a socket."""

    def __init__(self, run_dir: Path) -> None:
        self.run_dir = Path(run_dir)
        self.name = self.run_dir.name
        self.problems: list[str] = []          # unreadable or contradictory files: a human must look
        self.row_problems: dict[tuple[str, int], str] = {}
        self.review_file_errors: dict[int, str] = {}
        self.tasks: list[jl.Task] = []
        self.frozen = False
        self.shape, self.loop = "loop", 0
        self.lock = self.read_json("tasks.lock.json")
        if self.lock is not None:
            try:
                data = (self.run_dir / "tasks.frozen.jsonl").read_bytes()
                jl.check_frozen(self.lock, data)
                tasks = jl.parse_tasks_text(data.decode("utf-8"))
                self.shape = str(self.lock["summary"].get("shape", "loop"))
                self.loop = int(self.lock["summary"]["loop"])
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:  # TaskError is a ValueError
                self.problems.append(f"frozen task file: {exc}")
            else:
                self.tasks = jl.as_dryrun(tasks) if self.shape == "dryrun" else tasks
                self.frozen = True
        self.by_id = {t.id: t for t in self.tasks}
        self._reviews: dict[int, dict[str, jl.Review]] = {}
        self._draws: dict[tuple[str, int], list[dict[str, Any]]] = {}
        self._facts: dict[str, TaskFacts] | None = None
        self._counted: dict[str, Any] | None = None
        self.run_config = self.read_json("run_config.json") or {}
        try:  # the switches of loop 2, read from the lock: they are known before run_config.json exists
            self.switches = jl.switches_from_lock(self.lock)
        except jl.SwitchError as exc:
            self.switches = jl.LOOP1_SWITCHES
            self.problems.append(f"tasks.lock.json: {exc}")
        self.prepare = self.read_json("prepare.json")
        self.stop_merging = (self.run_dir / "STOP_MERGING").exists()
        self.receipt_name = (f"receipt_loop{self.loop}_dryrun.json" if self.shape == "dryrun"
                             else f"receipt_loop{self.loop}.json")
        self.receipt = self.read_json(self.receipt_name) if self.frozen else None
        self.receipt_valid = isinstance(self.receipt, dict) and jl.seal_is_valid(self.receipt)
        self.merge_reviews: dict[str, jl.MergeReview] = {}
        self.merge_review_error: str | None = None
        f = self.run_dir / "reviews_merge.jsonl"
        if f.exists():
            try:
                self.merge_reviews = jl.parse_merge_reviews_text(f.read_text())
            except jl.ReviewError as exc:
                self.merge_review_error = str(exc)

    # ---- files
    def read_json(self, rel: str) -> Any:
        path = self.run_dir / rel
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text())
        except (OSError, ValueError) as exc:
            self.problems.append(f"{rel} is not readable JSON ({type(exc).__name__})")
            return None

    def k(self) -> int:
        return int(self.run_config.get("k", jl.DEFAULT_K))

    def k_for(self, task: jl.Task) -> int:
        """K of one task (the switch ``draws_by_category`` of loop 2, else the run's K)."""
        return jl.draws_for(task, self.switches, self.k())

    def selection(self, tid: str, attempt: int) -> dict[str, Any] | None:
        return self.read_json(f"selection/a{attempt}/{tid}.json")

    def draws(self, tid: str, attempt: int) -> list[dict[str, Any]]:
        key = (tid, attempt)
        if key not in self._draws:
            d = self.run_dir / "draws" / tid
            paths = sorted(d.glob(f"a{attempt}-c*.json"), key=lambda p: int(p.stem.split("-c")[1])) if d.is_dir() else []
            rows = [self.read_json(str(p.relative_to(self.run_dir))) for p in paths]
            self._draws[key] = [r for r in rows if isinstance(r, dict)]
        return self._draws[key]

    def round_draws(self, tid: str, rnd: int) -> list[dict[str, Any]]:
        """Draws of one round of attempt 1: round 0 is attempt 1, round r the mechanical attempt r + 1 (loop 2)."""
        if not rnd:
            return self.draws(tid, 1)
        d = self.run_dir / "draws" / tid
        paths = sorted(d.glob(f"a1r{rnd}-c*.json"), key=lambda p: int(p.stem.split("-c")[1])) if d.is_dir() else []
        rows = [self.read_json(str(p.relative_to(self.run_dir))) for p in paths]
        return [r for r in rows if isinstance(r, dict)]

    def rounds(self, tid: str) -> list[list[dict[str, Any]]]:
        out = [self.draws(tid, 1)]
        while self.switches.self_repair is not None and (more := self.round_draws(tid, len(out))):
            out.append(more)
        return out

    def reviewed_draws(self, tid: str, attempt: int) -> list[dict[str, Any]]:
        """The draws a review of this attempt is about (with self-repair: the selected round of attempt 1)."""
        if attempt != 1:
            return self.draws(tid, attempt)
        return self.round_draws(tid, int((self.selection(tid, 1) or {}).get("repair_round") or 0))

    def all_draws(self, tid: str) -> list[dict[str, Any]]:
        return [d for rnd in self.rounds(tid) for d in rnd] + self.draws(tid, 2)

    def repair_due(self, tid: str) -> bool:
        """A mechanical attempt is decided and not drawn yet (``repairs/<task>.json`` of the runner)."""
        rows = (self.read_json(f"repairs/{tid}.json") or {}).get("decisions", [])
        last = max(rows, key=lambda r: int(r.get("round", 0)), default=None)
        if not last or not last.get("due"):
            return False
        nxt = int(last["round"]) + 1
        return len(self.round_draws(tid, nxt)) < (self.switches.self_repair.draws if self.switches.self_repair else 1)

    def reviews(self, attempt: int) -> dict[str, jl.Review]:
        if attempt not in self._reviews:
            f = self.run_dir / f"reviews_attempt{attempt}.jsonl"
            rows: dict[str, jl.Review] = {}
            if f.exists():
                try:
                    rows = jl.parse_reviews_text(f.read_text(), attempt)
                except jl.ReviewError as exc:
                    self.review_file_errors[attempt] = str(exc)
            self._reviews[attempt] = rows
        return self._reviews[attempt]

    def _checked(self, task: jl.Task, attempt: int, sel: dict[str, Any] | None) -> jl.Review | None:
        review = self.reviews(attempt).get(task.id)
        if review is None or sel is None:
            return None
        try:
            jl.check_review(task, review, sel["selected"])
        except jl.ReviewError as exc:
            self.row_problems[(task.id, attempt)] = str(exc)
            return None
        return review

    # ---- tasks
    def facts(self) -> dict[str, TaskFacts]:
        """State of every task, by the runner's own rule (``jl.task_outcome``)."""
        if self._facts is None:
            out: dict[str, TaskFacts] = {}
            for t in self.tasks:
                sel1, sel2 = self.selection(t.id, 1), self.selection(t.id, 2)
                r1, r2 = self._checked(t, 1, sel1), self._checked(t, 2, sel2)
                frontier = self.read_json(f"draws/{t.id}/frontier.json")
                repair = int((sel1 or {}).get("repair_round") or 0) if self.switches.self_repair is not None else None
                o = jl.task_outcome(selected1=sel1["selected"] if sel1 else None, review1=r1,
                                    attempt2_done=sel2 is not None, selected2=sel2["selected"] if sel2 else None,
                                    review2=r2, frontier_passed=bool(frontier and frontier.get("passed")),
                                    anchor=t.role == "anchor", repair_round1=repair)
                owed = "attempt 1" if sel1 is None else o["owed"]
                out[t.id] = TaskFacts(t, sel1, sel2, r1, r2, frontier, o["outcome"], o["complete"], owed,
                                      self.read_json(f"prs/{t.id}.json"))
            self._facts = out
        return self._facts

    def sets(self) -> list[tuple[str, list[jl.Task]]]:
        """The task sets in the order they are run (the names are the runner's ``--only`` values)."""
        if self.shape == "dryrun":
            return [("dryrun", list(self.tasks))]
        rows = [("pilot", [t for t in self.tasks if t.role == "main" and t.pilot]),
                ("main", [t for t in self.tasks if t.role == "main"]),
                ("reserve", [t for t in self.tasks if t.role == "reserve"]),
                ("anchor", [t for t in self.tasks if t.role == "anchor"])]
        return [(n, ts) for n, ts in rows if ts]

    def counted(self) -> dict[str, Any]:
        """Which tasks count, by the runner's rule (the harness fingerprints of the draws)."""
        if self._counted is None:
            prints = {t.id: sorted({str(d.get("harness")) + ":" + str(d.get("gate_harness", ""))
                                    for d in self.all_draws(t.id)}) for t in self.tasks}
            self._counted = jl.counted_tasks(self.tasks, prints)
        return self._counted

    def selfcheck_status(self) -> tuple[str, list[str]]:
        """('ok' | 'missing' | 'failed', task ids that failed)."""
        record = self.read_json("selfcheck.json") or {}
        if record.get("tasks_sha256") != self.lock["tasks_sha256"]:
            return "missing", []
        results = record.get("results", {})
        failed = sorted(t.id for t in self.tasks if t.id in results and not results[t.id].get("ok"))
        if failed:
            return "failed", failed
        return ("ok", []) if all(t.id in results for t in self.tasks) else ("missing", [])

    def progress(self) -> str:
        """A signature of what the runner has written: it changes when a step moved anything."""
        def count(rel: str) -> int:
            d = self.run_dir / rel
            return sum(1 for _ in d.rglob("*.json")) if d.is_dir() else 0

        gated = sum(1 for t in self.tasks for d in self.all_draws(t.id) if d.get("gated"))
        digest = hashlib.sha256()
        names = ["selfcheck.json", "merges.jsonl", self.receipt_name]
        prs = self.run_dir / "prs"
        for p in [*(self.run_dir / n for n in names), *(sorted(prs.glob("*.json")) if prs.is_dir() else [])]:
            if p.exists():
                digest.update(p.name.encode() + p.read_bytes())
        return f"{count('draws')}:{gated}:{count('selection')}:{digest.hexdigest()[:16]}"

    def kill_flags(self) -> dict[str, Any]:
        """The pre-registered stop conditions, read the way the runner's report reads them."""
        facts = self.facts()
        counted = self.counted()
        scored = [*counted["counted"], *counted["dryrun"]]
        reviews = [r for tid in scored for r in (facts[tid].review1, facts[tid].review2) if r is not None]
        recs = [(tid, f.pr or {}) for tid, f in facts.items()]
        return jl.kill_flags(
            false_description_rate=jl.description_block(reviews)["rate_for_kill"],
            policy_bypasses=sorted(tid for tid, r in recs if r.get("policy_bypass")),
            prs_breaking_checks=sorted(tid for tid, r in recs if not r.get("merged") and (r.get("ci") or {}).get("failed")),
            merged_breaking_base=sorted(tid for tid, r in recs if (r.get("base_ci_after_merge") or {}).get("failed")),
            prs_with_ci_infra=sorted(tid for tid, r in recs if not r.get("merged") and (r.get("ci") or {}).get("infra")))

    def gpu_seconds(self) -> dict[str, float]:
        model = sum(float(x.get("model_seconds", 0.0)) for t in self.tasks for x in self.all_draws(t.id))
        return {"lease_seconds": round(sum(float(p.get("lease_seconds", 0)) for p in self._phases()), 1),
                "model_seconds": round(model, 1)}

    def _phases(self) -> list[dict[str, Any]]:
        d = self.run_dir / "phases"
        rows = [self.read_json(str(p.relative_to(self.run_dir))) for p in sorted(d.glob("*.json"))] if d.is_dir() else []
        return [r for r in rows if isinstance(r, dict)]

    def last_never_started(self) -> str | None:
        """Why the newest model phase never started, from the runner's own phase summary."""
        phases = self._phases()
        return str(phases[-1]["never_started"])[:200] if phases and phases[-1].get("never_started") else None


# --- what is due ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Step:
    """One mechanical step: a sub-command of the runner."""

    key: str                       # counter key, for example "attempt-1-pilot"
    command: str                   # the runner's sub-command
    args: tuple[str, ...] = ()     # its arguments, without --run-dir and --hard-stop
    gpu: bool = False
    interval_minutes: float = 0.0  # not run again sooner than this after its last run
    why: str = ""


@dataclass(frozen=True)
class WorkItem:
    """Work for someone else: the supervisor waits for it and never does it."""

    kind: str
    who: str                       # frontier | owner | operator
    text: str
    attempt: int | None = None
    only: str | None = None
    task_ids: tuple[str, ...] = ()

    def short(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind, "who": self.who, "text": self.text[:400]}
        if self.attempt is not None:
            out["attempt"] = self.attempt
        if self.only is not None:
            out["set"] = self.only
        if self.task_ids:
            out["n"], out["task_ids"] = len(self.task_ids), list(self.task_ids[:10])
        return out


@dataclass
class Plan:
    steps: list[Step] = field(default_factory=list)       # due, in the order they would run
    items: list[WorkItem] = field(default_factory=list)   # what the loop waits for
    blockers: list[str] = field(default_factory=list)     # reasons for NEEDS_HUMAN read from the files
    notes: list[str] = field(default_factory=list)
    phase: str = ""
    waiting_ci: bool = False
    sealed: bool = False
    done: bool = False


def pr_phase(rec: Mapping[str, Any] | None, adopted_at: dt.datetime) -> str:
    """``none`` | ``open`` | ``closed`` | ``merged`` | ``merged_unchecked``.

    A merge made while this supervisor watches the run needs one reading of the default branch's CI
    afterwards (the kill criterion of a merged PR that breaks the default branch).  A merge older than
    the adoption of the run is taken as it is, and the status says that it was not checked here."""
    if not rec or not rec.get("pr_number"):
        return "none"
    if rec.get("merged") or rec.get("state") == "MERGED":
        merged_at = parse_time(rec.get("merged_at"))
        if merged_at is not None and merged_at <= adopted_at:
            return "merged"
        after = rec.get("base_ci_after_merge")
        settled = isinstance(after, dict) and "error" not in after and not after.get("pending") and not after.get("infra")
        read = parse_time(rec.get("collected_at"))
        if settled and merged_at is not None:
            settled = read is not None and (read - merged_at).total_seconds() >= 60 * POST_MERGE_SETTLE_MINUTES
        return "merged" if settled else "merged_unchecked"
    return "closed" if rec.get("state") == "CLOSED" else "open"


def current_head(rec: Mapping[str, Any]) -> str:
    """The head commit of a PR as its last ``collect`` read it (``pr_head_sha``), else the loop's own push.  They
    differ after GitHub's "Update branch": the merge review must then be for the new head."""
    return str(rec.get("pr_head_sha") or rec.get("head_sha") or "")


def ci_state(rec: Mapping[str, Any], now: dt.datetime) -> str:
    """CI of an open PR, from its last ``collect``: ``unread`` | ``pending`` | ``failed`` | ``infra`` | ``green`` |
    ``none``.  ``infra``: a check that GitHub ended without judging the change (no runner, cancelled, never
    started).  It is no failure and no success: wait, then re-run it once (suggested, never run here)."""
    if not rec.get("collected_at") or "ci" not in rec:
        return "unread"
    ci = rec.get("ci") or {}
    if ci.get("failed"):
        return "failed"
    if ci.get("pending"):
        return "pending"
    if ci.get("infra"):
        return "infra"
    if ci.get("success"):
        return "green"
    age = minutes_since(rec.get("opened_at"), now)
    return "pending" if age is not None and age < NO_CI_GRACE_MINUTES else "none"


def _review_item(attempt: int, only: str, ids: list[str]) -> WorkItem:
    return WorkItem("review", "frontier",
                    f"review of attempt {attempt} for {len(ids)} task(s) of the set '{only}': read "
                    f"reviews/attempt{attempt}/<task id>.md and write one row per task into "
                    f"reviews_attempt{attempt}.jsonl (docs/junior_pr_loops/REVIEW_RUBRIC.md)",
                    attempt=attempt, only=only, task_ids=tuple(ids))


def _plan_set(view: RunView, facts: Mapping[str, TaskFacts], name: str, tasks: Sequence[jl.Task],
              p: Plan, reviews_ok: bool) -> bool:
    """Steps and items of one task set.  Returns whether the set is finished."""
    todo1 = [t for t in tasks if facts[t.id].sel1 is None]
    if todo1:
        first = [t for t in todo1 if len(view.draws(t.id, 1)) < view.k_for(t)]
        repairs = [t for t in todo1 if view.repair_due(t.id)]
        if not first and repairs:  # loop 2: only mechanical attempts are left; no frontier wait before them
            p.steps.append(Step(f"repair-1-{name}", "attempt", ("--attempt", "1", "--only", name), gpu=True,
                                why=f"{len(repairs)} task(s) of '{name}' owe a mechanical attempt (attempts 2 to 4)"))
            p.phase = p.phase or f"{name}: mechanical repair"
            return False
        # with self-repair a gated attempt 1 can lead to a mechanical attempt in the same command: a GPU step
        p.steps.append(Step(f"attempt-1-{name}", "attempt", ("--attempt", "1", "--only", name),
                            gpu=bool(first) or view.switches.self_repair is not None,
                            why=f"{len(todo1)} task(s) of '{name}' have no selection for attempt 1"))
        p.phase = p.phase or f"{name}: attempt 1"
        return False
    miss1 = [t.id for t in tasks if facts[t.id].review1 is None and (t.id, 1) not in view.row_problems]
    if miss1:
        p.items.append(_review_item(1, name, miss1))
        p.phase = p.phase or f"{name}: review of attempt 1"
    if miss1 or not reviews_ok:
        return False
    if name == "anchor":
        return True
    need2 = [t for t in tasks if not (facts[t.id].sel1["selected"] is not None and facts[t.id].review1.verdict == "ok")]
    todo2 = [t for t in need2 if facts[t.id].sel2 is None]
    if todo2:
        gpu = any(len(view.draws(t.id, 2)) < view.k_for(t) for t in todo2)
        p.steps.append(Step(f"attempt-2-{name}", "attempt", ("--attempt", "2", "--only", name), gpu=gpu,
                            why=f"{len(todo2)} task(s) of '{name}' reviewed 'defect' have no second attempt"))
        p.phase = p.phase or f"{name}: attempt 2"
        return False
    miss2 = [t.id for t in need2 if facts[t.id].sel2["selected"] is not None and facts[t.id].review2 is None]
    if miss2:
        p.items.append(_review_item(2, name, miss2))
        p.phase = p.phase or f"{name}: review of attempt 2"
        return False
    return True


def kill_covers(view: RunView) -> dict[str, Any]:
    """What a ``kill-override`` given now covers: the tasks flagged at this moment, nothing later."""
    kill = view.kill_flags()
    return {"policy_bypasses": kill["policy_bypasses"], "prs_breaking_checks": kill["prs_breaking_checks"],
            "merged_breaking_base": kill["merged_breaking_base"],
            "false_description_rate": kill["false_description_rate_above_20_percent"]}


def kill_blocker(view: RunView, acks: Mapping[str, Any]) -> str | None:
    """The kill criteria that no ``kill-override`` covers, as one sentence, or None."""
    kill = view.kill_flags()
    covers = (acks.get("kill-override") or {}).get("covers") or {}
    new = []
    for key in ("policy_bypasses", "prs_breaking_checks", "merged_breaking_base"):
        fresh = sorted(set(kill[key]) - set(covers.get(key, [])))
        if fresh:
            new.append(f"{key}: {fresh}")
    if kill["false_description_rate_above_20_percent"] and not covers.get("false_description_rate"):
        new.append("false descriptions above 20 %")
    if not new:
        return None
    return ("kill criterion met (" + "; ".join(new) + "): stop, report, wait for the owner "
            "(docs/junior_pr_loops/PREREG_LOOP1.md, section 9); 'ack kill-override' records the owner's word")


def plan(view: RunView, cfg: Config, *, adopted_at: dt.datetime, acks: Mapping[str, Any],  # noqa: C901, PLR0912, PLR0915
         now: dt.datetime) -> Plan:
    """What is due for this run, read from the runner's files only."""
    p = Plan()
    if not view.frozen:
        p.blockers += view.problems
        if not view.problems:
            p.items.append(WorkItem("freeze", "frontier", "the run directory holds no frozen task file: run "
                                                          "'freeze' (and fill the pre-registration) first"))
        p.phase = "not frozen"
        return p
    facts = view.facts()
    blocker = kill_blocker(view, acks)
    for attempt, msg in sorted(view.review_file_errors.items()):
        p.items.append(WorkItem("fix_review_file", "frontier", f"reviews_attempt{attempt}.jsonl is refused: {msg}",
                                attempt=attempt))
    for (tid, attempt), msg in sorted(view.row_problems.items()):
        p.items.append(WorkItem("fix_review_row", "frontier", f"review row refused: {msg}", attempt=attempt,
                                task_ids=(tid,)))
    if view.merge_review_error:
        p.items.append(WorkItem("fix_review_file", "frontier", f"reviews_merge.jsonl is refused: {view.merge_review_error}"))
    reviews_ok = not view.review_file_errors and not view.row_problems
    p.sealed = view.receipt is not None
    if p.sealed and not view.receipt_valid:
        p.blockers.append(f"{view.receipt_name} does not carry a valid seal")

    # ---- before the seal: selfcheck, then the sets in order
    main_done = all_done = p.sealed
    if not p.sealed:
        status, failed = view.selfcheck_status()
        if any(t.prepare for t in view.tasks) and view.prepare is None:
            p.items.append(WorkItem("prepare", "operator", "tasks declare 'prepare' commands (network, trusted): run "
                                                           "'prepare' by hand through the launcher; selfcheck follows"))
            p.phase = "prepare"
        elif status == "failed":
            p.blockers.append(f"selfcheck failed for {failed}: fix the task file and freeze again")
            p.phase = "selfcheck"
        elif status == "missing":
            p.steps.append(Step("selfcheck", "selfcheck", why="no selfcheck for this frozen task file"))
            p.phase = "selfcheck"
        else:
            # main_done: every set that can give a PR is finished (PRs may open); all_done: the anchor set too
            main_done = all_done = True
            for name, tasks in view.sets():
                if name == "reserve" and view.counted()["pilot_counts"]:
                    continue  # the pilot counts: the reserve tasks are not run
                if not all_done:
                    break
                if name == "anchor":
                    missing = [t.id for t in tasks if facts[t.id].frontier is None]
                    if cfg.anchor_reference == "require" and missing and any(facts[t.id].sel1 is None for t in tasks):
                        p.items.append(WorkItem(
                            "anchor_reference", "frontier",
                            f"frontier reference on the anchor set: write one patch per anchor task ({len(missing)} "
                            "missing) and run 'frontier --patches DIR --only anchor' before the anchor run "
                            "(pre-registration, control 5)", only="anchor", task_ids=tuple(missing)))
                        p.phase = p.phase or "anchor: frontier reference"
                        all_done = False
                        break
                if not _plan_set(view, facts, name, tasks, p, reviews_ok):
                    all_done = False
                    main_done = main_done and name == "anchor"
                elif name == "pilot" and cfg.pilot_gate and "pilot-go" not in acks \
                        and any(t.role == "main" and not t.pilot for t in view.tasks):
                    p.items.append(WorkItem(
                        "pilot_go", "frontier",
                        "the pilot is finished: read its report (the pilot validates the harness only), write the "
                        "amendment if the harness changes, then 'ack pilot-go' starts the other tasks", only="pilot"))
                    p.phase = p.phase or "pilot: go / no-go"
                    all_done = main_done = False

    # ---- the escalation (optional frontier patches) is closed by a word, when a task failed twice
    scored = [t for t in view.tasks if t.role != "anchor"]
    failed_twice = [t.id for t in scored if facts[t.id].complete and facts[t.id].outcome == "failed"]
    escalation_open = bool(failed_twice) and "escalation-closed" not in acks and not p.sealed
    if main_done and escalation_open:
        p.items.append(WorkItem(
            "escalation", "frontier",
            f"{len(failed_twice)} task(s) failed twice. Optional: write <task id>.patch files and run 'frontier "
            "--patches DIR' (never a junior success). Then 'ack escalation-closed' lets the loop be sealed",
            task_ids=tuple(failed_twice)))
        p.phase = p.phase or "escalation"

    # ---- PRs: open, poll CI, merge on a merge review
    records = {t.id: facts[t.id].pr for t in scored}
    if main_done and reviews_ok:
        _plan_prs(view, cfg, facts, scored, p)
    _plan_ci_and_merges(view, cfg, scored, records, p, adopted_at, now, reviews_ok)

    # ---- the seal
    if not p.sealed and all_done and reviews_ok and not escalation_open:
        opening = any(s.key == "prs" for s in p.steps) or any(i.kind in ("open_prs", "config") for i in p.items)
        waiting = [tid for tid, rec in records.items()
                   if pr_phase(rec, adopted_at) == "open" and ci_state(rec, now) in ("unread", "pending", "infra")
                   and (minutes_since(rec.get("opened_at"), now) or 0.0) < 60 * cfg.seal_ci_wait_hours]
        if opening:
            p.phase = p.phase or "prs"
        elif waiting:
            p.waiting_ci = True
            p.phase = p.phase or "ci before the seal"
        else:
            args = (("--export-training",) if cfg.export_training else ()) \
                + (("--dryrun-receipt", cfg.dryrun_receipt) if cfg.dryrun_receipt and view.shape != "dryrun" else ())
            p.steps.append(Step("seal", "seal", args, why="every task is finished and the first CI reading is in"))
            p.phase = p.phase or "seal"

    # a one-time step is never starved by the polling of CI: selfcheck, attempts, prs, seal, then merges, then collect
    order = {"selfcheck": 0, "attempt": 1, "prs": 2, "seal": 3, "merge-reviewed": 4, "update-branch": 5, "collect": 6}
    p.steps.sort(key=lambda step: order[step.command])
    # read last: reading the tasks, reviews and PR records may have found an unreadable file
    p.blockers = [*view.problems, *([blocker] if blocker else []), *p.blockers]
    p.done = p.sealed and not p.steps and not p.items and not p.waiting_ci and not p.blockers
    p.phase = "done" if p.done else p.phase or ("merge" if p.sealed else "waiting")
    return p


def _plan_prs(view: RunView, cfg: Config, facts: Mapping[str, TaskFacts], scored: Sequence[jl.Task], p: Plan) -> None:
    """The ``prs`` step, or the owner's decision it waits for."""
    fresh, retry = [], []
    for t in scored:
        f = facts[t.id]
        if f.outcome not in jl.PRODUCERS:
            continue
        rec = f.pr
        if rec is None:
            fresh.append(t.id)
        elif rec.get("created_by_loop"):
            if not rec.get("pr_url"):
                retry.append(t.id)  # the branch is pushed, its PR is still to create
        elif rec.get("outcome") in RETRYABLE_PR_OUTCOMES:
            retry.append(t.id)
        elif not rec.get("policy_bypass"):
            p.notes.append(f"PR of {t.id} not opened ({rec.get('outcome')}): left to a human")
    todo = fresh + retry
    if not todo or cfg.prs == "skip":
        return
    if cfg.prs == "ask":
        p.items.append(WorkItem("open_prs", "owner",
                                f"{len(todo)} PR(s) can be opened on the target repositories. The supervisor opens "
                                "none without the owner's word: register the run again with '--prs open "
                                "--private-names-file F' (or '--prs skip')", task_ids=tuple(todo)))
        return
    if not cfg.private_names_file:
        p.items.append(WorkItem("config", "operator", "prs is 'open' but private_names_file is not set: the runner "
                                                      "refuses to open a PR without it"))
        return
    draft = cfg.draft if cfg.draft is not None else view.shape == "dryrun"
    args = ("--open-prs", "--private-names-file", cfg.private_names_file) + (("--draft",) if draft else ())
    p.steps.append(Step("prs", "prs", args, interval_minutes=0.0 if fresh else float(cfg.retry_minutes),
                        why=f"{len(fresh)} PR(s) to open, {len(retry)} to try again"))


def _plan_ci_and_merges(view: RunView, cfg: Config, scored: Sequence[jl.Task],  # noqa: C901, PLR0912
                        records: Mapping[str, dict[str, Any] | None], p: Plan, adopted_at: dt.datetime,
                        now: dt.datetime, reviews_ok: bool) -> None:
    """The ``collect`` and ``merge-reviewed`` steps, and the merge reviews they wait for."""
    poll_fast = poll_slow = False
    candidates: dict[str, str] = {}  # one PR per repository and call: the next one waits for the default branch
    need_review: list[str] = []
    strict: set[str] = set()         # strict repositories with an open PR that has an ok merge row (any head)
    old_merges = 0
    for t in scored:
        rec = records[t.id]
        phase = pr_phase(rec, adopted_at)
        if phase in ("none", "closed"):
            continue
        if phase == "merged":
            old_merges += 1 if "base_ci_after_merge" not in rec else 0
            continue
        if phase == "merged_unchecked":
            after = rec.get("base_ci_after_merge")
            if isinstance(after, dict) and after.get("infra") and not after.get("pending") and "error" not in after:
                # the default branch after this merge has a check that GitHub ended without judging it: wait,
                # re-run once later; every other merge into that repository waits too (merge-reviewed refuses)
                poll_slow = True
                p.waiting_ci = True
                rerun = "; ".join(after.get("infra_rerun") or []) or "re-run the job from the commit's checks page"
                p.notes.append(f"default branch of {t.repo} after the merge of {t.id}: CI stopped by GitHub "
                               f"infrastructure ({', '.join(after['infra'])}), not a failure: wait, then re-run once "
                               f"(suggested, not run: {rerun})")
            else:
                poll_fast = True
            continue
        ci = ci_state(rec, now)
        if ci in ("unread", "pending"):
            poll_fast = True
        if ci == "infra":  # not the change: wait, re-run once later; the supervisor runs no command on GitHub
            poll_slow = True
            p.waiting_ci = True
            rerun = "; ".join(rec.get("ci_infra_rerun") or []) or "re-run the job from the PR's checks page"
            p.notes.append(f"PR of {t.id}: CI stopped by GitHub infrastructure, not by the change "
                           f"({', '.join((rec.get('ci') or {}).get('infra') or [])}): wait, then re-run once "
                           f"(suggested, not run: {rerun})")
        head = current_head(rec)
        if head != rec.get("head_sha"):
            p.notes.append(f"PR of {t.id}: its head moved after the loop's push ({str(rec.get('head_sha'))[:8]} -> "
                           f"{head[:8]}). merge-reviewed accepts only merges of the base branch that leave the diff "
                           "unchanged, with a merge review of the new head")
        if t.role == "dryrun" and not cfg.include_dryrun:
            p.notes.append(f"PR of {t.id}: a dry-run PR is not merged by the supervisor (left to the owner)")
            continue
        if rec.get("producer") == "frontier" and not cfg.include_frontier_patches:
            p.notes.append(f"PR of {t.id}: written by the frontier, it waits for the owner")
            continue
        if not cfg.merge_reviewed:
            p.notes.append(f"PR of {t.id}: merging is off for this run (left to the owner)")
            continue
        review = view.merge_reviews.get(t.id)
        if t.repo in cfg.strict_update_repos and review is not None and review.verdict == "ok":
            strict.add(t.repo)
        if review is not None and review.head_sha == head:
            if review.verdict != "ok":
                p.notes.append(f"PR of {t.id}: merge review 'defect', not merged (left to the owner)")
            elif ci in ("green", "none"):
                candidates.setdefault(t.repo, t.id)
                poll_slow = True
            continue
        poll_slow = True
        if ci in ("green", "none"):
            need_review.append(t.id)
    if old_merges:
        p.notes.append(f"{old_merges} PR(s) were merged before this supervisor adopted the run: the CI of the "
                       "default branch after those merges is not in the records ('collect' reads it)")
    if need_review:
        p.items.append(WorkItem(
            "merge_review", "frontier",
            f"merge review for {len(need_review)} open PR(s) whose CI has finished: read each PR as GitHub shows "
            "it, then write a row into reviews_merge.jsonl. Written by the control-center session only: a merge "
            "review is never taken from AMCP", task_ids=tuple(need_review)))
    if poll_fast or poll_slow:
        p.steps.append(Step("collect", "collect", interval_minutes=float(cfg.collect_minutes if poll_fast
                                                                         else cfg.collect_idle_minutes),
                            why="read the state and CI of the loop's PRs"))
        p.waiting_ci = p.waiting_ci or poll_fast
    if strict and reviews_ok and not view.merge_review_error and not view.stop_merging:
        # v1.0.0: one GitHub "Update branch" at a time on repositories that require up-to-date branches, and the
        # carry-over of an ok merge row when the change is unchanged (the runner's 'update-branch')
        p.steps.append(Step("update-branch", "update-branch", ("--loop", str(view.loop), "--repos", ",".join(sorted(strict))),
                            interval_minutes=float(cfg.merge_minutes),
                            why=f"open PR(s) with an ok merge review on strict repositories {sorted(strict)}"))
    if candidates and reviews_ok and not view.merge_review_error:
        if view.stop_merging:
            p.notes.append("STOP_MERGING is present: nothing is merged until the owner removes it")
            return
        args = ["--loop", str(view.loop), "--max-merges", str(cfg.max_merges), "--task-ids",
                ",".join(sorted(candidates.values()))]
        args += ["--include-dryrun"] if cfg.include_dryrun else []
        args += ["--include-frontier-patches"] if cfg.include_frontier_patches else []
        args += ["--delete-merged-branch"] if cfg.delete_merged_branch else []
        p.steps.append(Step("merge-reviewed", "merge-reviewed", tuple(args), interval_minutes=float(cfg.merge_minutes),
                            why=f"merge review 'ok' and CI finished for {sorted(candidates.values())}"))
        p.waiting_ci = True


# --- state and event log -------------------------------------------------------------------

def new_state(view: RunView, now: dt.datetime) -> dict[str, Any]:
    return {"schema": SCHEMA, "run": view.name, "loop": view.loop, "shape": view.shape,
            "adopted_at": jl.iso_utc(now), "state": "", "phase": "", "reason": "", "waiting_for": [], "notes": [],
            "in_flight": None, "steps": {}, "retry": {}, "needs_human": None, "acks": {}, "frozen_harness": "",
            "events": {"seq": 0, "last_sha256": ""}, "amcp": {"last_status_publish_at": None, "published": 0, "failed": 0},
            "tick_count": 0, "last_tick_at": None, "updated_at": jl.iso_utc(now)}


def load_state(run_dir: Path) -> dict[str, Any] | None:
    path = Path(run_dir) / STATE_FILE
    if not path.exists():
        return None
    try:
        state = json.loads(path.read_text())
        if not isinstance(state, dict) or state.get("schema") != SCHEMA or parse_time(state.get("adopted_at")) is None:
            raise ValueError("not a supervisor state of this schema")
    except (OSError, ValueError) as exc:
        raise StateError(f"{path.name} cannot be read ({exc}): nothing is written over it; a human must look") from exc
    return state


def read_events(run_dir: Path) -> tuple[list[dict[str, Any]], bool, bytes]:
    """(rows, the chain is valid, a torn last line).  A last line that is not JSON is what a crash in
    the middle of an append leaves: it is returned apart and is no break of the chain."""
    path = Path(run_dir) / EVENTS_FILE
    if not path.exists():
        return [], True, b""
    body = [x for x in path.read_bytes().split(b"\n") if x.strip()]
    rows: list[dict[str, Any]] = []
    torn = b""
    for i, line in enumerate(body):
        try:
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError("not an object")
        except ValueError:
            if i == len(body) - 1:
                torn = line
                break
            return rows, False, b""
        rows.append(row)
    return rows, jl.check_chain(rows), torn


def append_event(run_dir: Path, holder: dict[str, Any], kind: str, now: dt.datetime, /, **fields_: Any) -> dict[str, Any]:
    """Append one chained row and move the pointer of the state ``holder`` to it (the caller saves the state)."""
    path = Path(run_dir) / EVENTS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    seq = int(holder["events"]["seq"]) + 1
    row = jl.chain_row(str(holder["events"]["last_sha256"]), {"seq": seq, "at": jl.iso_utc(now), "kind": kind, **fields_})
    with path.open("a") as fh:
        fh.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    holder["events"] = {"seq": seq, "last_sha256": row["row_sha256"]}
    return row


def reconcile_log(run_dir: Path, state: dict[str, Any], now: dt.datetime) -> str | None:
    """Bring the state's pointer and the event log together after a crash.  Returns a reason for
    ``NEEDS_HUMAN`` when the log was edited, cut or replaced."""
    rows, valid, torn = read_events(run_dir)
    if not valid:
        return f"{EVENTS_FILE} is not a valid chain: it was edited"
    pointer = str(state["events"]["last_sha256"])
    if pointer and pointer not in {r.get("row_sha256") for r in rows}:
        return f"{EVENTS_FILE} does not hold the row the state points at: it was cut or replaced"
    if rows:  # the log may be ahead of the state (a crash between the append and the save): follow it
        state["events"] = {"seq": int(rows[-1]["seq"]), "last_sha256": rows[-1]["row_sha256"]}
    if torn:
        path = Path(run_dir) / EVENTS_FILE
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text("".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in rows))
        os.replace(tmp, path)
        append_event(run_dir, state, "log_repaired", now, dropped_sha256=hashlib.sha256(torn).hexdigest(),
                     dropped_bytes=len(torn))
    return None


def step_counters(state: dict[str, Any], key: str) -> dict[str, Any]:
    return state["steps"].setdefault(key, {"runs": 0, "ok": 0, "partials": 0, "stalls": 0, "never_started": 0,
                                           "reboot_resumes": 0, "last_rc": None, "last_at": None, "last_outcome": None})


def classify(rc: int | None, timed_out: bool, tail: str) -> str:
    """What an end of the runner means for the supervisor."""
    if timed_out or rc is None:
        return "supervisor_timeout"
    if rc == jl.EXIT_OK:
        return "ok"
    if rc == jl.EXIT_PARTIAL:
        return "partial"
    if rc == jl.EXIT_NEVER_STARTED:
        return "never_started"
    if rc == jl.EXIT_TIMEOUT:
        return "trusted_timeout"
    if rc == jl.EXIT_REFUSED:
        return "busy" if BUSY_MARK in tail else "refused"
    if rc in (129, 143, -1, -15):  # SIGHUP or SIGTERM: the runner cleaned up and left
        return "signalled"
    return "unexpected"


def _flag(state: dict[str, Any], now: dt.datetime, step: str | None, rc: int | None, outcome: str, why: str) -> None:
    state["needs_human"] = {"since": jl.iso_utc(now), "step": step, "rc": rc, "outcome": outcome, "why": why,
                            "check_before_retry": CHECK_BEFORE_RETRY}


def apply_result(state: dict[str, Any], cfg: Config, step_key: str, outcome: str, *, rc: int | None,
                 now: dt.datetime, progressed: bool, why: str = "") -> None:
    """Counters, back-off and the ``NEEDS_HUMAN`` flag after one step.  Never a blind retry."""
    c = step_counters(state, step_key)
    c["runs"] += 1
    c["last_rc"], c["last_at"], c["last_outcome"] = rc, jl.iso_utc(now), outcome
    if outcome == "ok":
        c["ok"] += 1
        c["partials"] = c["stalls"] = c["never_started"] = c["reboot_resumes"] = 0
        state["retry"].pop(step_key, None)
    elif outcome in ("partial", "signalled"):
        c["partials"] += 1
        c["stalls"] = 0 if progressed else c["stalls"] + 1
        c["never_started"] = c["reboot_resumes"] = 0  # the step ended and was recorded: restarts are counted in a row
        state["retry"].pop(step_key, None)
        if c["stalls"] >= cfg.max_stalls:
            _flag(state, now, step_key, rc, outcome,
                  f"step {step_key} stopped early {c['stalls']} times in a row without writing anything new")
        elif c["partials"] > cfg.max_partials:
            _flag(state, now, step_key, rc, outcome,
                  f"step {step_key} stopped early more than {cfg.max_partials} times in a row")
    elif outcome in ("never_started", "busy"):
        c["never_started"] += 1
        wait = backoff_minutes(c["never_started"], cfg) if outcome == "never_started" else float(cfg.backoff_base_minutes)
        state["retry"][step_key] = {"count": c["never_started"], "why": why[:300] or outcome,
                                    "not_before": jl.iso_utc(now + dt.timedelta(minutes=wait))}
        if cfg.max_never_started and c["never_started"] > cfg.max_never_started:
            _flag(state, now, step_key, rc, outcome,
                  f"step {step_key} never started {c['never_started']} times in a row: {why[:200]}")
    elif outcome == "trusted_timeout":
        _flag(state, now, step_key, rc, outcome,
              f"step {step_key} ended with exit code 4: a git, gh, rsync or prepare command timed out and its process "
              "group was killed. Do not run it again before the two checks")
    elif outcome == "refused":
        _flag(state, now, step_key, rc, outcome, f"step {step_key} was refused by the runner (exit code 2): {why[:300]}")
    elif outcome == "supervisor_timeout":
        _flag(state, now, step_key, rc, outcome,
              f"step {step_key} did not end within its time limit and was stopped by the supervisor: its outcome is unknown")
    elif outcome == "not_launched":
        _flag(state, now, step_key, rc, outcome, f"step {step_key} could not be launched (nothing ran): {why[:300]}")
    else:
        _flag(state, now, step_key, rc, outcome, f"step {step_key} ended with the unexpected exit code {rc}: {why[:300]}")


# --- one tick ------------------------------------------------------------------------------

@dataclass
class Effects:
    """Everything a tick does outside this module, injected (tests give fakes)."""

    launch: Callable[[Sequence[str], Path, float, Callable[[int], None]], tuple[int | None, bool]]
    now: Callable[[], dt.datetime]
    boot_id: Callable[[], str]
    pid_alive: Callable[[int], bool]
    previous_boot_oom: Callable[[], bool | None]
    paused: Callable[[], bool]
    publish: Callable[[Mapping[str, Any]], str] | None = None               # one AMCP event; returns its id
    publish_status: Callable[[Path, Mapping[str, Any]], str] | None = None  # STATUS.md as a shared file


def step_argv(run_dir: Path, cfg: Config, step: Step, hard_stop: dt.datetime | None) -> list[str]:
    """The launcher's arguments for one step."""
    extra = cfg.runner_args
    argv = [step.command, "--run-dir", str(run_dir), *step.args, *extra.get("common", ())]
    if step.command in ("selfcheck", "attempt"):
        argv += list(extra.get("sandbox", ()))
    if step.command == "attempt":
        argv += ["--hard-stop", jl.iso_utc(hard_stop)] if hard_stop is not None else []
        argv += list(extra.get("attempt", ()))
        argv += ["--private-names-file", cfg.private_names_file] if cfg.private_names_file else []
    if step.command == "prs":
        argv += list(extra.get("prs", ()))
    if step.command in ("collect", "merge-reviewed") and cfg.kill4_preexisting:
        argv += ["--kill4-preexisting"]
    if step.command == "collect" and cfg.kill4_rerun:
        argv += ["--kill4-rerun"]
    if step.command == "merge-reviewed" and cfg.owner_policy_file:
        argv += ["--owner-policy", cfg.owner_policy_file]
    return argv


def attempt_hard_stop(cfg: Config, now: dt.datetime, *, gpu: bool) -> tuple[dt.datetime | None, str]:
    """Hard stop of an attempt started now, or (None, why it may not start now).  The daily window is
    for the model calls; an attempt whose draws are all there only runs gates on CPU."""
    inside, window_end = in_window(cfg.gpu_window_utc, now) if gpu else (True, None)
    if not inside:
        return None, f"outside the GPU window {cfg.gpu_window_utc} UTC"
    stop = now + dt.timedelta(minutes=cfg.max_attempt_minutes)
    for limit in (window_end, parse_time(cfg.deadline)):
        if limit is not None:
            stop = min(stop, limit)
    if (stop - now).total_seconds() < 60 * cfg.min_attempt_minutes:
        return None, f"less than {cfg.min_attempt_minutes} minutes before the end of the GPU window or the deadline"
    return stop, ""


def choose_step(p: Plan, state: Mapping[str, Any], cfg: Config, now: dt.datetime,
                ) -> tuple[Step | None, dt.datetime | None, list[str], str | None]:
    """(the first due step that may run now, its hard stop, why the others wait, a harness mismatch).

    With an ``update-branch`` step in the plan (v1.0.0, setting ``strict_update_repos``) three polling steps share
    the ticks, so among due polling steps the one run least recently goes first: ``collect`` (which reads kill
    criterion 4) is never starved.  Without it the order is the plan's, as before."""
    waits: list[str] = []
    steps = list(p.steps)
    if any(s.command == "update-branch" for s in steps):
        def last(step: Step) -> str:
            return str((state["steps"].get(step.key) or {}).get("last_at") or "")
        polling = sorted((s for s in steps if s.command in POLLING_STEPS), key=last)  # stable: ties keep plan order
        steps = [s for s in steps if s.command not in POLLING_STEPS] + polling
    for step in steps:
        retry = state["retry"].get(step.key)
        not_before = parse_time(retry.get("not_before")) if retry else None
        if not_before is not None and now < not_before:
            waits.append(f"{step.key}: next try at {retry['not_before']} ({retry.get('why', '')})")
            continue
        age = minutes_since((state["steps"].get(step.key) or {}).get("last_at"), now)
        if step.interval_minutes and age is not None and age < step.interval_minutes:
            continue
        if step.command != "attempt":
            return step, None, waits, None
        actual = None if cfg.allow_harness_change else launcher_harness_fingerprint(cfg.launcher)
        if actual is not None and state.get("frozen_harness") and actual != state["frozen_harness"]:
            return None, None, waits, (f"{step.key}: the launcher's checkout is not the harness this run was frozen "
                                       "with: point the launcher at the frozen checkout, freeze again (allowed before "
                                       "any junior call), or register with --allow-harness-change after the amendment")
        stop, why = attempt_hard_stop(cfg, now, gpu=step.gpu)
        if stop is not None:
            return step, stop, waits, None
        waits.append(f"{step.key}: {why}")
    return None, None, waits, None


def _recover_in_flight(run_dir: Path, state: dict[str, Any], cfg: Config, fx: Effects, now: dt.datetime) -> bool:
    """A step was in flight when the last tick ended without recording it.  Returns True when it is
    still running; otherwise the flight is settled: resumed, or flagged for a human."""
    flight = state["in_flight"]
    key = flight["step"]
    rows, _, _ = read_events(run_dir)
    ended = next((r for r in rows if r.get("kind") == "step_end" and r.get("flight") == flight["seq"]), None)
    if ended is not None:  # the crash came between the log and the state: the log has the result
        apply_result(state, cfg, key, ended["outcome"], rc=ended.get("rc"), now=now,
                     progressed=bool(ended.get("progressed")), why=str(ended.get("why", "")))
        state["in_flight"] = None
        return False
    if flight.get("boot_id") == fx.boot_id():
        if flight.get("pid") and fx.pid_alive(int(flight["pid"])):
            return True
        _flag(state, now, key, None, "lost",
              f"step {key}, started at {flight['started_at']}, ended without a recorded result in the same boot "
              "(the supervisor was killed or crashed): its outcome is unknown")
        append_event(run_dir, state, "step_lost", now, step=key, flight=flight["seq"])
        state["in_flight"] = None
        return False
    c = step_counters(state, key)
    oom = fx.previous_boot_oom()
    why = ""
    if oom:
        why = (f"the VM restarted while step {key} ran, and the kernel log of the boot before shows an "
               "out-of-memory kill: no automatic resume")
    elif c["reboot_resumes"] >= cfg.max_reboot_resumes:
        why = f"the VM restarted {c['reboot_resumes'] + 1} times while step {key} ran: no further automatic resume"
    c["reboot_resumes"] += 1
    append_event(run_dir, state, "reboot_during_step", now, step=key, flight=flight["seq"], previous_boot_oom=oom,
                 resumed=not why)
    if why:
        _flag(state, now, key, None, "reboot", why)
    state["in_flight"] = None
    return False


def resolve_state(p: Plan, state: Mapping[str, Any], cfg: Config, *, paused: bool, now: dt.datetime,
                  runnable: Step | None, waits: Sequence[str], harness: str | None) -> tuple[str, str]:
    """(state name, one-line reason) for a plan, after the step of this tick."""
    human = state.get("needs_human")
    if human:
        return NEEDS_HUMAN, str(human["why"])
    if p.blockers:
        return NEEDS_HUMAN, "; ".join(p.blockers)[:600]
    if harness:
        return NEEDS_HUMAN, harness
    if p.done:
        return DONE, "sealed; nothing is left that the supervisor may act on"
    if paused:
        return PAUSED, "the PAUSE file is present"
    deadline = parse_time(cfg.deadline)
    if deadline is not None and now >= deadline:
        return DEADLINE, f"the hard deadline {cfg.deadline} of this loop is past"
    if runnable is not None:
        return READY, f"next step: {runnable.key} ({runnable.why})"
    attempts = {s.key for s in p.steps if s.command == "attempt"}
    gpu_waits = [w for w in waits if w.split(":", 1)[0] in attempts]
    if gpu_waits:
        return WAITING_GPU, gpu_waits[0]
    if p.items:
        return WAITING_FRONTIER, "; ".join(f"{i.who}: {i.kind}" + (f" ({len(i.task_ids)})" if i.task_ids else "")
                                           for i in p.items)[:600]
    return WAITING_CI, waits[0] if waits else "polling the state and CI of the loop's PRs"


def tick(run_dir: Path, cfg: Config, fx: Effects, *, dry_run: bool = False) -> dict[str, Any]:  # noqa: C901, PLR0915
    """One tick: settle what the last tick left, run at most one due step, record, stop.

    With ``dry_run`` nothing is written, launched or published: the report says what a real tick
    would see and do."""
    run_dir = Path(run_dir)
    now = fx.now()
    view = RunView(run_dir)
    state = load_state(run_dir)
    fresh = state is None
    if state is None:
        state = new_state(view, now)
    adopted_at = jl.parse_utc(state["adopted_at"])
    report: dict[str, Any] = {"run": view.name, "dry_run": dry_run, "ran": None, "adopted_before": not fresh}
    before = (state["state"], state["phase"])
    if view.frozen:  # read at every tick: a task file frozen again (allowed before any junior call) renews it
        state["frozen_harness"] = str(view.lock.get("harness_code_sha256") or "")

    if not dry_run:
        problem = reconcile_log(run_dir, state, now)
        if problem and not state.get("needs_human"):
            _flag(state, now, None, None, "log", problem)
        if fresh and not problem:
            append_event(run_dir, state, "adopted", now, loop=view.loop, shape=view.shape, frozen=view.frozen)
        if state["in_flight"] is not None and _recover_in_flight(run_dir, state, cfg, fx, now):
            state["state"], state["reason"] = RUNNING, f"step {state['in_flight']['step']} is still running"
            report.update(state=RUNNING, phase=state["phase"], reason=state["reason"])
            write_json_atomic(run_dir / STATE_FILE, state)
            return report

    def look() -> tuple[Plan, bool, Step | None, dt.datetime | None, list[str], str | None]:
        p = plan(view, cfg, adopted_at=adopted_at, acks=state["acks"], now=now)
        paused = fx.paused()
        deadline = parse_time(cfg.deadline)
        if state.get("needs_human") or p.blockers or paused or (deadline is not None and now >= deadline):
            return p, paused, None, None, [], None
        return (p, paused, *choose_step(p, state, cfg, now))

    p, paused, step, hard_stop, waits, harness = look()
    if dry_run:
        name, reason = resolve_state(p, state, cfg, paused=paused, now=now, runnable=step, waits=waits, harness=harness)
        report.update(state=name, phase=p.phase, reason=reason, notes=p.notes, sealed=p.sealed,
                      waiting_for=[i.short() for i in p.items], in_flight=(state["in_flight"] or {}).get("step"),
                      would_run=None if step is None else [cfg.launcher or "<launcher>",
                                                           *step_argv(run_dir, cfg, step, hard_stop)])
        if view.frozen:
            state.update(state=name, phase=p.phase, reason=reason, waiting_for=report["waiting_for"], notes=p.notes[:20])
            report["snapshot"] = snapshot(view, state, cfg, now)
            report["status_event"] = status_event(report["snapshot"], previous=before[0])
        return report

    if step is not None:
        argv = step_argv(run_dir, cfg, step, hard_stop)
        runs = step_counters(state, step.key)["runs"]
        seq = int(state["events"]["seq"]) + 1
        log_rel = f"{WORK_DIR}/logs/{seq:05d}-{step.key}.log"
        progress_before = view.progress()
        state["in_flight"] = {"step": step.key, "argv": argv, "started_at": jl.iso_utc(now), "pid": None,
                              "boot_id": fx.boot_id(), "log": log_rel, "seq": seq}
        append_event(run_dir, state, "step_start", now, step=step.key, argv=argv, flight=seq, run_number=runs + 1)
        state["state"], state["reason"] = RUNNING, f"step {step.key} is running"
        write_json_atomic(run_dir / STATE_FILE, state)

        def started(pid: int) -> None:
            state["in_flight"]["pid"] = int(pid)
            write_json_atomic(run_dir / STATE_FILE, state)

        timeout_s = 60.0 * cfg.step_timeout_minutes + (max(0.0, (hard_stop - now).total_seconds()) if hard_stop else 0.0)
        log_path = run_dir / log_rel
        log_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            rc, timed_out = fx.launch(argv, log_path, timeout_s, started)
            unlaunched = ""
        except OSError as exc:  # the launcher is not there or may not be executed: nothing ran
            rc, timed_out = None, False
            unlaunched = jl.redact_public(f"{type(exc).__name__}: {exc}", [str(run_dir), str(Path.home())])[:300]
        now = fx.now()
        tail = log_path.read_text(errors="replace")[-1500:] if log_path.exists() else ""
        tail = jl.redact_public(tail, [str(run_dir), str(Path.home())])
        view = RunView(run_dir)
        outcome = "not_launched" if unlaunched else classify(rc, timed_out, tail)
        why = unlaunched or ((view.last_never_started() or "") if outcome == "never_started" else "")
        why = why or " | ".join(x.strip() for x in tail.strip().splitlines()[-3:] if x.strip())[-400:]
        progressed = view.progress() != progress_before
        append_event(run_dir, state, "step_end", now, step=step.key, flight=seq, rc=rc, outcome=outcome,
                     progressed=progressed, why=why)
        apply_result(state, cfg, step.key, outcome, rc=rc, now=now, progressed=progressed, why=why)
        state["in_flight"] = None
        report["ran"] = {"step": step.key, "rc": rc, "outcome": outcome, "log": log_rel}
        p, paused, step, hard_stop, waits, harness = look()

    name, reason = resolve_state(p, state, cfg, paused=paused, now=now, runnable=step, waits=waits, harness=harness)
    state.update(state=name, phase=p.phase, reason=reason, waiting_for=[i.short() for i in p.items], notes=p.notes[:20])
    report.update(state=name, phase=p.phase, reason=reason, notes=p.notes, waiting_for=state["waiting_for"])
    _finish(run_dir, state, view, cfg, now, fx, before)
    return report


def _finish(run_dir: Path, state: dict[str, Any], view: RunView, cfg: Config, now: dt.datetime, fx: Effects,
            before: tuple[str, str]) -> None:
    """End of a tick: the state change as one event (log and AMCP outbox), the state file, STATUS.md,
    then the outbox.  Publishing can fail; nothing here depends on it."""
    state["tick_count"] = int(state.get("tick_count", 0)) + 1
    state["last_tick_at"] = state["updated_at"] = jl.iso_utc(now)
    snap = snapshot(view, state, cfg, now) if view.frozen else None
    if (state["state"], state["phase"]) != before:
        append_event(run_dir, state, "state", now, state=state["state"], phase=state["phase"], previous=before[0],
                     reason=state["reason"][:300])
        if snap is not None and cfg.amcp_enabled:
            queue_event(run_dir, state, status_event(snap, previous=before[0]))
    write_json_atomic(run_dir / STATE_FILE, state)
    if snap is None:
        return
    snap = snapshot(view, state, cfg, now)  # with the event just written as the last event
    (run_dir / STATUS_FILE).write_text(render_status(snap))
    if not cfg.amcp_enabled:
        return
    flush_outbox(run_dir, state, fx.publish, now)
    age = minutes_since(state["amcp"].get("last_status_publish_at"), now)
    if fx.publish_status is not None and cfg.status_publish_hours > 0 \
            and (age is None or age >= 60 * cfg.status_publish_hours):
        publish_status_file(run_dir, state, snap, fx.publish_status, now)
    write_json_atomic(run_dir / STATE_FILE, state)


def open_state(run_dir: Path, now: dt.datetime) -> dict[str, Any]:
    """The state of a run for a command other than a tick: loaded, or made new (the run is then adopted),
    with its pointer brought together with the event log.  An edited log is refused."""
    state = load_state(run_dir)
    fresh = state is None
    if state is None:
        state = new_state(RunView(run_dir), now)
    problem = reconcile_log(Path(run_dir), state, now)
    if problem:
        raise StateError(problem)
    if fresh:
        append_event(Path(run_dir), state, "adopted", now, loop=state["loop"], shape=state["shape"], by="command")
    return state


def record(run_dir: Path, kind: str, now: dt.datetime, /, **fields_: Any) -> dict[str, Any]:
    """Append one row to the event log outside a tick (the review queue, a change of configuration).
    The caller holds the lock of the run."""
    state = open_state(run_dir, now)
    row = append_event(Path(run_dir), state, kind, now, **fields_)
    state["updated_at"] = jl.iso_utc(now)
    write_json_atomic(Path(run_dir) / STATE_FILE, state)
    return row


# --- a recorded word: acknowledgements and resume -------------------------------------------

def acknowledge(run_dir: Path, name: str, *, by: str, note: str, now: dt.datetime) -> dict[str, Any]:
    """Record a word the loop waits for: ``pilot-go``, ``escalation-closed``, ``kill-override``."""
    if name not in ACKS:
        raise ConfigError(f"unknown acknowledgement {name!r}: one of {ACKS}")
    if not by.strip():
        raise ConfigError("an acknowledgement needs --by (who says so)")
    view = RunView(run_dir)
    if not view.frozen:
        raise ConfigError(f"{view.name} holds no frozen task file: there is nothing to acknowledge")
    state = open_state(run_dir, now)
    entry: dict[str, Any] = {"at": jl.iso_utc(now), "by": by.strip()[:80], "note": note.strip()[:400]}
    if name == "kill-override":
        entry["covers"] = kill_covers(view)
    state["acks"][name] = entry
    append_event(run_dir, state, "ack", now, name=name, **entry)
    write_json_atomic(Path(run_dir) / STATE_FILE, state)
    return entry


def resume(run_dir: Path, *, by: str, note: str, now: dt.datetime) -> dict[str, Any] | None:
    """Clear ``NEEDS_HUMAN`` after a human looked.  The counters of the step start again; a condition
    that still holds in the files (a kill criterion, a failed selfcheck) stops the loop again."""
    if not by.strip() or not note.strip():
        raise ConfigError("resume needs --by and --note (what was checked)")
    if load_state(run_dir) is None:
        return None
    state = open_state(run_dir, now)
    if not state.get("needs_human"):
        return None
    cleared = state["needs_human"]
    if cleared.get("step"):
        state["steps"].pop(cleared["step"], None)
        state["retry"].pop(cleared["step"], None)
    state["needs_human"] = None
    append_event(run_dir, state, "resume", now, by=by.strip()[:80], note=note.strip()[:400], cleared=cleared)
    write_json_atomic(Path(run_dir) / STATE_FILE, state)
    return cleared


# --- status --------------------------------------------------------------------------------

def snapshot(view: RunView, state: Mapping[str, Any], cfg: Config, now: dt.datetime) -> dict[str, Any]:
    """The figures of ``STATUS.md`` and of the AMCP status event, from the runner's files."""
    facts = view.facts()
    counted = view.counted()
    scored = [facts[tid] for tid in [*counted["counted"], *counted["dryrun"]]]
    outcomes = {o: sum(1 for f in scored if f.complete and f.outcome == o) for o in jl.OUTCOMES}
    anchors = [f for f in facts.values() if f.task.role == "anchor"]
    adopted_at = jl.parse_utc(state["adopted_at"])
    pending = {"attempt1": sum(1 for f in facts.values() if f.sel1 is not None and f.review1 is None),
               "attempt2": sum(1 for f in facts.values() if f.sel2 is not None and f.sel2["selected"] is not None
                               and f.review2 is None), "merge": 0}
    agreement = {jl.AGREED: 0, jl.SINGLE: 0}
    for f in facts.values():
        for sel in (f.sel1, f.sel2):
            status = ((sel or {}).get("agreement") or {}).get("status")
            if status in agreement:
                agreement[status] += 1
    prs: dict[str, Any] = {"opened": 0, "merged": 0, "open": 0, "closed": 0,
                           "ci": {"green": 0, "pending": 0, "failed": 0, "infra": 0, "none": 0, "unread": 0},
                           "ci_failed": [], "ci_infra": []}
    for f in facts.values():
        phase = pr_phase(f.pr, adopted_at)
        if phase == "none":
            continue
        prs["opened"] += 1
        if phase in ("merged", "merged_unchecked"):
            prs["merged"] += 1
        elif phase == "closed":
            prs["closed"] += 1
        else:
            prs["open"] += 1
            ci = ci_state(f.pr, now)
            prs["ci"][ci] += 1
            if ci in ("failed", "infra"):
                prs[f"ci_{ci}"].append(f.task.id)
            review = view.merge_reviews.get(f.task.id)
            pending["merge"] += 1 if review is None or review.head_sha != current_head(f.pr) else 0
    rows, _, _ = read_events(view.run_dir)
    last = rows[-1] if rows else None
    roles = {r: sum(1 for t in view.tasks if t.role == r) for r in jl.ROLES}
    return {
        "schema": STATUS_SCHEMA, "run": view.name, "loop": view.loop, "shape": view.shape,
        "state": state.get("state", ""), "phase": state.get("phase", ""), "reason": str(state.get("reason", ""))[:600],
        "at": jl.iso_utc(now), "sealed": view.receipt is not None,
        "counts": {"tasks": len(view.tasks), "scored": len(scored), **outcomes,
                   "open": sum(1 for f in scored if not f.complete),
                   "pending_review": pending["attempt1"] + pending["attempt2"]},
        "sets": {**roles, "pilot": sum(1 for t in view.tasks if t.pilot), "pilot_counts": counted["pilot_counts"]},
        "anchor": {"n": len(anchors), "direct": sum(1 for f in anchors if f.complete and f.outcome == "direct"),
                   "reviewed": sum(1 for f in anchors if f.complete)},
        "agreement": agreement, "pending_review": pending, "prs": prs, "gpu": view.gpu_seconds(),
        "pr_caps_used": (view.read_json("pr_state.json") or {}).get("prs", {}),
        "waiting_for": list(state.get("waiting_for", [])), "notes": list(state.get("notes", []))[:10],
        "needs_human": state.get("needs_human"), "deadline": cfg.deadline, "gpu_window_utc": cfg.gpu_window_utc,
        "last_event": None if last is None else {k: last[k] for k in ("at", "kind", "step", "rc", "outcome", "state")
                                                 if last.get(k) is not None},
        "ticks": int(state.get("tick_count", 0)),
    }


def render_status(snap: Mapping[str, Any]) -> str:
    """``STATUS.md``: one table.  It names the run directory, never its path."""
    c, prs, pend, ci, sets = snap["counts"], snap["prs"], snap["pending_review"], snap["prs"]["ci"], snap["sets"]
    if snap["shape"] == "dryrun":
        mix = f"{c['tasks']} (dry run: never counted in a loop)"
    else:
        mix = (f"{c['tasks']} ({sets['main']} main of which {sets['pilot']} pilot, {sets['anchor']} anchor, "
               f"{sets['reserve']} reserve; the pilot {'counts' if sets['pilot_counts'] else 'does not count'})")
    waiting = "; ".join(
        f"{w['who']}: {w['text']}" + (f" [{', '.join(w['task_ids'])}{', …' if w.get('n', 0) > len(w['task_ids']) else ''}]"
                                      if w.get("task_ids") else "") for w in snap["waiting_for"]) or "nothing"
    last = snap["last_event"]
    failed = f" ({', '.join(prs['ci_failed'])})" if prs["ci_failed"] else ""
    infra = f" ({', '.join(prs.get('ci_infra') or [])})" if prs.get("ci_infra") else ""
    rows = [
        ("state", f"**{snap['state']}**: {snap['reason']}"),
        ("phase", snap["phase"] + (" (sealed)" if snap["sealed"] else "")),
        ("tasks", mix),
        ("outcomes of the scored tasks", f"direct {c['direct']}, corrected {c['corrected']}, frontier {c['frontier']}, "
                                         f"failed {c['failed']}, not finished {c['open']} (of {c['scored']})"),
        ("anchor set", f"{snap['anchor']['direct']} direct of {snap['anchor']['reviewed']} reviewed "
                       f"({snap['anchor']['n']} tasks)"),
        ("agreement control (reported)", f"selected candidates: AGREED {snap['agreement']['AGREED']}, "
                                         f"SINGLE {snap['agreement']['SINGLE']}"),
        ("pending review", f"attempt 1: {pend['attempt1']}, attempt 2: {pend['attempt2']}, merge: {pend['merge']}"),
        ("PRs with CI", f"opened {prs['opened']}, merged {prs['merged']}, closed {prs['closed']}, open {prs['open']} "
                        f"(CI green {ci['green']}, pending {ci['pending'] + ci['unread']}, failed {ci['failed']}{failed}, "
                        f"ci_infra {ci.get('infra', 0)}{infra}, no CI {ci['none']})"),
        ("GPU seconds", f"lease {snap['gpu']['lease_seconds']}, model {snap['gpu']['model_seconds']}"),
        ("last event", "none" if not last else " ".join(f"{k}={v}" for k, v in last.items())),
        ("waiting for", waiting),
    ]
    if snap.get("needs_human"):
        rows.append(("before any retry", f"`{snap['needs_human'].get('check_before_retry', '')}` then "
                                         "`junior_loop_supervisor.py resume --by NAME --note WHAT_WAS_CHECKED`"))
    if snap.get("deadline"):
        rows.append(("hard deadline", str(snap["deadline"])))
    if snap.get("gpu_window_utc"):
        rows.append(("GPU window (UTC)", str(snap["gpu_window_utc"])))
    rows += [("note", note) for note in snap["notes"]]
    table = "\n".join(f"| {k} | {str(v).replace('|', chr(92) + '|').replace(chr(10), ' ')} |" for k, v in rows)
    return (f"# Junior PR loop status: {snap['run']} (loop {snap['loop']}, {snap['shape']})\n\n"
            f"Written at {snap['at']} by the loop supervisor (tick {snap['ticks']}). The figures come from the "
            "runner's own files.\n\n| item | value |\n|---|---|\n" + table + "\n")


def status_event(snap: Mapping[str, Any], *, previous: str = "") -> dict[str, Any]:
    """The AMCP status event of a state change: kind ``loop``, a one-line summary, a small JSON."""
    c, prs = snap["counts"], snap["prs"]
    data = {"schema": STATUS_SCHEMA, "loop": snap["loop"], "run": snap["run"], "shape": snap["shape"],
            "state": snap["state"], "previous_state": previous, "phase": snap["phase"],
            "counts": {k: c[k] for k in ("tasks", "direct", "corrected", "frontier", "failed", "pending_review")},
            "prs": {"opened": prs["opened"], "merged": prs["merged"]},
            "waiting_for": [{k: w[k] for k in ("kind", "who", "attempt", "set", "n") if k in w}
                            for w in snap["waiting_for"]][:12],
            "reason": jl.redact_public(str(snap["reason"]))[:300], "at": snap["at"]}
    summary = (f"junior loop {snap['loop']} ({snap['run']}): {snap['state']}, {snap['phase']}; direct {c['direct']}, "
               f"corrected {c['corrected']}, pending review {c['pending_review']}, PRs opened {prs['opened']}, "
               f"merged {prs['merged']}")
    return {"kind": "loop", "summary": summary[:500], "data": data}


# --- AMCP outbox: publishing never blocks the loop ------------------------------------------

def queue_event(run_dir: Path, state: dict[str, Any], event: Mapping[str, Any]) -> Path:
    path = Path(run_dir) / WORK_DIR / "outbox" / f"{int(state['events']['seq']):06d}-{event['kind']}.json"
    write_json_atomic(path, dict(event))
    return path


def flush_outbox(run_dir: Path, state: dict[str, Any], publish: Callable[[Mapping[str, Any]], str] | None,
                 now: dt.datetime) -> dict[str, int]:
    """Try to publish every queued event, oldest first.  A failure is logged and ends the flush: the
    events stay queued for the next tick.  Without a publisher nothing is sent and nothing is lost."""
    box = Path(run_dir) / WORK_DIR / "outbox"
    queued = sorted(box.glob("*.json")) if box.is_dir() else []
    for stale in queued[:-MAX_OUTBOX]:
        stale.unlink()
        append_event(run_dir, state, "amcp_dropped", now, file=stale.name)
    queued = queued[-MAX_OUTBOX:]
    sent = 0
    for path in queued if publish is not None else []:
        try:
            event_id = publish(json.loads(path.read_text()))
        except Exception as exc:  # noqa: BLE001 - any failure of the transport: logged, tried again at the next tick
            state["amcp"]["failed"] = int(state["amcp"].get("failed", 0)) + 1
            append_event(run_dir, state, "amcp_publish_failed", now, file=path.name,
                         error=jl.redact_public(f"{type(exc).__name__}: {exc}")[:300])
            break
        path.unlink()
        sent += 1
        state["amcp"]["published"] = int(state["amcp"].get("published", 0)) + 1
        append_event(run_dir, state, "amcp_published", now, file=path.name, event_id=str(event_id))
    return {"sent": sent, "queued": len(queued) - sent}


def publish_status_file(run_dir: Path, state: dict[str, Any], snap: Mapping[str, Any],
                        publish_status: Callable[[Path, Mapping[str, Any]], str], now: dt.datetime) -> str | None:
    """Publish ``STATUS.md`` with the status JSON.  A failure is logged; it is tried again at the next tick."""
    path = Path(run_dir) / STATUS_FILE
    path.write_text(render_status(snap))
    try:
        event_id = str(publish_status(path, status_event(snap, previous=str(snap["state"]))))
    except Exception as exc:  # noqa: BLE001 - logged, tried again at the next tick
        state["amcp"]["failed"] = int(state["amcp"].get("failed", 0)) + 1
        append_event(run_dir, state, "amcp_publish_failed", now, file=STATUS_FILE,
                     error=jl.redact_public(f"{type(exc).__name__}: {exc}")[:300])
        return None
    state["amcp"]["last_status_publish_at"] = jl.iso_utc(now)
    append_event(run_dir, state, "status_published", now, event_id=event_id)
    return event_id


# --- registry of active runs ---------------------------------------------------------------

def load_registry(path: Path) -> dict[str, Any]:
    if not Path(path).exists():
        return {"schema": SCHEMA, "runs": []}
    try:
        data = json.loads(Path(path).read_text())
        runs = data["runs"]
        if not isinstance(runs, list) or not all(isinstance(r, dict) and isinstance(r.get("run_dir"), str) for r in runs):
            raise ValueError("'runs' must be a list of {run_dir, active}")
    except (ValueError, KeyError, TypeError) as exc:
        raise ConfigError(f"{Path(path).name}: not a supervisor registry ({exc})") from exc
    return data


def register(path: Path, run_dir: Path, *, active: bool, now: dt.datetime) -> dict[str, Any]:
    """Add a run directory to the registry, or change its ``active`` flag.  The file is written atomically."""
    data = load_registry(path)
    target = str(Path(run_dir).resolve())
    entry = next((r for r in data["runs"] if r["run_dir"] == target), None)
    if entry is None:
        entry = {"run_dir": target, "registered_at": jl.iso_utc(now)}
        data["runs"].append(entry)
    entry["active"] = bool(active)
    entry["changed_at"] = jl.iso_utc(now)
    write_json_atomic(Path(path), data)
    return entry


def active_runs(path: Path) -> list[Path]:
    return [Path(r["run_dir"]) for r in load_registry(path)["runs"] if r.get("active")]
