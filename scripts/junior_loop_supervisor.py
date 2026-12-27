#!/usr/bin/env python3
"""Loop supervisor of the guided junior PR loop: commands around ``agora_control.junior_loop_supervisor``.

A loop runs for days.  ``tick`` does, for one run directory, at most one mechanical step of the runner
that is due (selfcheck, attempt N for a set, prs, collect, merge-reviewed, seal), records the result and
stops.  A systemd user timer calls ``tick --all`` every 5 minutes and 2 minutes after a boot, so a loop
goes on after a restart of the VM (``scripts/install_junior_loop_supervisor.sh``).

  tick             one tick for --run-dir, or --all: every active run of the registry.  --dry-run: write,
                   launch and publish nothing; print what a real tick would see and do
  status           write STATUS.md; --publish shares it as an AMCP event, at most every N hours (default 3)
  register         add a run directory to the registry and write its supervisor_config.json
  unregister       mark a run directory inactive (its files stay)
  list             the registry, with the state of each run
  ack NAME         record a word the loop waits for: pilot-go, escalation-closed, kill-override
  resume           clear NEEDS_HUMAN after a human looked (--by, --note: what was checked)
  review-requests  publish one review_request AMCP event per pending review (a public-safe packet)
  review-ingest    read review_verdict AMCP events of allow-listed senders into reviews_remote/; advisory
                   unless --accept-remote-after-hours N (off by default, an owner decision)

The supervisor never writes a review, never opens a PR without ``prs: open`` in the run's configuration,
and never asks for a merge without an ``ok`` row in ``reviews_merge.jsonl``.  A merge review is never
taken from AMCP.  It calls the runner only through its launcher (a capped cgroup, a cleared environment).
Exit codes: 0 done (a waiting or stopped loop is not an error), 2 refused or a run could not be read.
Guide: ``docs/junior_pr_loops/OPERATIONS.md``.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import datetime as dt
import fcntl
import grp
import json
import os
import signal
import subprocess
import sys
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent / "src"))
sys.path.insert(0, str(_HERE))

from agora_control import junior_loop as jl  # noqa: E402
from agora_control import junior_loop_review_queue as rq  # noqa: E402
from agora_control import junior_loop_supervisor as sup  # noqa: E402
from agora_control import ow_autonomy as ow  # noqa: E402
from agora_control.config import AgoraPaths  # noqa: E402
from agora_control.control_center import policy as owner_policy  # noqa: E402

DEFAULT_LAUNCHER = _HERE / "run_junior_pr_loop.sh"
PAUSE_FILE = Path.home() / "ops" / "PAUSE"
LOCK_FILE = "supervisor.lock"
STOP_GRACE_S = 90.0     # after SIGTERM to the runner: how long it gets to clean up before its group is killed
VERDICT_WINDOW_DAYS = 3.0
STOP: dict[str, Any] = {"signal": None, "child": None}


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def registry_path(arg: str | None) -> Path:
    if arg:
        return Path(arg)
    if os.environ.get("JUNIOR_SUPERVISOR_REGISTRY"):
        return Path(os.environ["JUNIOR_SUPERVISOR_REGISTRY"])
    return AgoraPaths.resolve().control_root / "junior_loop_supervisor" / "registry.json"


def load_cfg(run_dir: Path) -> sup.Config:
    """The configuration of a run.  Without a launcher of its own, a run uses the launcher of this checkout,
    and the harness guard then compares this checkout with the harness the run was frozen with."""
    cfg = sup.load_config(run_dir)
    return cfg if cfg.launcher else dataclasses.replace(cfg, launcher=str(DEFAULT_LAUNCHER))


@contextlib.contextmanager
def run_lock(run_dir: Path, *, wait: bool) -> Iterator[bool]:
    """One supervisor command per run directory at a time.  Yields False when another one holds the lock
    (``wait=False``, the tick: it simply comes back at the next timer)."""
    path = run_dir / LOCK_FILE
    with path.open("a") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


# --------------------------------------------------------------------------- effects of a tick

def boot_id() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return "unknown"


def pid_alive(pid: int) -> bool:
    """Is this pid still a runner of the junior loop?  (A pid alone can be reused by another program.)"""
    try:
        return b"run_junior_pr_loop" in Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False


def reads_system_journal() -> bool:
    """May this user read the kernel messages of the journal without sudo?  (root, or group adm / systemd-journal)"""
    names = set()
    for gid in os.getgroups():
        with contextlib.suppress(KeyError):
            names.add(grp.getgrgid(gid).gr_name)
    return os.geteuid() == 0 or bool(names & {"adm", "systemd-journal"})


def previous_boot_oom() -> bool | None:
    """Did the kernel kill a process for lack of memory in the boot before this one?  None: not readable.
    Read-only: ``journalctl -k -b -1`` when the journal is open to this user, else the same through
    ``sudo -n``.  An empty answer of a journal we cannot read is not taken for "no kill"."""
    base = ["journalctl", "-k", "-b", "-1", "--no-pager", "-q", "-g", "Out of memory|oom-kill|Killed process"]
    for cmd in ([base] if reads_system_journal() else []) + [["sudo", "-n", *base]]:
        try:
            cp = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
        except (OSError, subprocess.SubprocessError):
            continue
        if cp.stdout.strip():
            return True
        if cp.returncode in (0, 1) and not cp.stderr.strip():
            return False
    return None


def stop_child(proc: subprocess.Popen) -> None:
    """SIGTERM to the runner (it kills what it started and releases the lease), then, after a grace, SIGKILL
    to its process group.  What a killed runner started in other sessions stays in its capped scope."""
    for sig, grace in ((signal.SIGTERM, STOP_GRACE_S), (signal.SIGKILL, 15.0)):
        if proc.poll() is not None:
            return
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, sig)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=grace)


def make_launch(launcher: Path):
    """The real launcher call: ``<launcher> <sub-command> ...`` in its own session, output into the step's log."""
    def launch(argv: Sequence[str], log_path: Path, timeout_s: float, started) -> tuple[int | None, bool]:
        with log_path.open("ab") as log:
            proc = subprocess.Popen([str(launcher), *argv], stdout=log, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, start_new_session=True)
            STOP["child"] = proc
            try:
                started(proc.pid)
                if STOP["signal"] is not None:  # the signal came between two steps
                    stop_child(proc)
                try:
                    return proc.wait(timeout=timeout_s), False
                except subprocess.TimeoutExpired:
                    stop_child(proc)
                    return proc.returncode, True
            finally:
                STOP["child"] = None
                if proc.poll() is None:  # an exception on our side: never leave the runner behind unwatched
                    stop_child(proc)
    return launch


def on_signal(signum: int, _frame: Any) -> None:
    """SIGTERM or SIGHUP (a stop of the unit, a shutdown): pass it to the runner, which cleans up and ends;
    the tick then records that end.  No new step is started afterwards."""
    STOP["signal"] = signum
    proc = STOP["child"]
    if proc is not None and proc.poll() is None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGTERM)


def load_share() -> Any:
    import agora_share  # the share commands of this checkout (signed AMCP events over Kafka or GCS)
    return agora_share


def make_publishers(cfg: sup.Config) -> tuple[Any, Any, Any]:
    """(status event, STATUS.md file, review request) publishers through ``agora_share``; transport auto."""
    share = load_share()

    def transport() -> str:
        return share.resolve_transport(None)

    def event(ev: Mapping[str, Any]) -> str:
        return share.publish(cfg.amcp_sender, ev["kind"], ev["summary"], [], transport(), data=ev.get("data"))

    def status_file(path: Path, ev: Mapping[str, Any]) -> str:
        return share.publish(cfg.amcp_sender, "loop", ev["summary"], [path], transport(), data=ev.get("data"))

    def request(kind: str, summary: str, files: Sequence[Path], data: Mapping[str, Any]) -> str:
        return share.publish(cfg.amcp_sender, kind, summary, list(files), transport(), data=dict(data))

    return event, status_file, request


def fetch_events(since: float | None) -> list[dict[str, Any]]:
    """Signed events of the share topic, as plain dictionaries.  Their payload is data, never instructions."""
    share = load_share()
    return [{"event_id": e.event_id, "sender": e.sender_id, "issued_at": e.issued_at, "payload": e.payload}
            for e in share.events(share.resolve_transport(None), since)]


def effects(cfg: sup.Config, *, publish: bool) -> sup.Effects:
    event = status_file = None
    if publish and cfg.amcp_enabled:
        event, status_file, _ = make_publishers(cfg)
    return sup.Effects(launch=make_launch(Path(cfg.launcher)), now=now, boot_id=boot_id, pid_alive=pid_alive,
                       previous_boot_oom=previous_boot_oom, paused=PAUSE_FILE.exists, publish=event,
                       publish_status=status_file)


def private_names(cfg: sup.Config) -> list[str]:
    """Names that must not leave the VM in a review packet: the runner's private-names file, when set."""
    if not cfg.private_names_file:
        return []
    return [x.strip() for x in Path(cfg.private_names_file).read_text().splitlines() if x.strip()]


# --------------------------------------------------------------------------- the review queue around a tick

def do_review_ingest(run_dir: Path, cfg: sup.Config, *, since: float | None, accept_hours: float | None,
                     dry_run: bool = False) -> dict[str, Any]:
    view = sup.RunView(run_dir)
    events = fetch_events(since)
    if dry_run:
        mine = [e for e in events if (e["payload"] or {}).get("kind") == rq.VERDICT_KIND]
        return {"run": view.name, "dry_run": True, "verdict_events_seen": len(mine)}
    out = rq.ingest(view, events, cfg, now())
    out["accepted"] = rq.accept_remote(sup.RunView(run_dir), cfg, now(), hours=accept_hours) if accept_hours is not None else []
    table = rq.write_reviewer_agreement(sup.RunView(run_dir)) if (run_dir / rq.REMOTE_DIR).is_dir() else {"reviewers": {}}
    if out["stored"] or out["refused"] or out["accepted"]:
        sup.record(run_dir, "remote_reviews", now(), stored=out["stored"], accepted=out["accepted"],
                   refused=[{k: r.get(k) for k in ("event_id", "sender", "reason", "task_id")} for r in out["refused"]])
    return {"run": view.name, **out, "reviewers": table["reviewers"]}


def do_review_requests(run_dir: Path, cfg: sup.Config, *, limit: int, dry_run: bool = False) -> dict[str, Any]:
    view = sup.RunView(run_dir)
    publish = None if dry_run else make_publishers(cfg)[2]
    out = rq.publish_requests(view, publish, now=now(), forbidden=private_names(cfg), limit=limit)
    if not dry_run and (out["published"] or out["refused"] or out["error"]):
        sup.record(run_dir, "review_requests", now(), published=out["published"], refused=out["refused"], error=out["error"])
    return {"run": view.name, "dry_run": dry_run, **out}


def note_failure(run_dir: Path, what: str, exc: BaseException) -> dict[str, Any]:
    error = jl.redact_public(f"{type(exc).__name__}: {exc}")[:300]
    with contextlib.suppress(Exception):
        sup.record(run_dir, "amcp_failed", now(), what=what, error=error)
    return {"error": error}


def soft(run_dir: Path, what: str, call: Any) -> dict[str, Any] | None:
    """AMCP work around a tick never blocks the loop: a failure is logged and tried again at the next tick."""
    try:
        return call()
    except Exception as exc:  # noqa: BLE001 - broker down, gcloud missing, no key: the loop goes on
        return note_failure(run_dir, what, exc)


def tick_one(run_dir: Path, *, dry_run: bool) -> dict[str, Any]:
    cfg = load_cfg(run_dir)
    if dry_run:
        report = sup.tick(run_dir, cfg, effects(cfg, publish=False), dry_run=True)
        report.pop("snapshot", None)
        return report
    remote = cfg.remote_reviews and cfg.amcp_enabled and sup.RunView(run_dir).frozen
    with run_lock(run_dir, wait=False) as held:
        if not held:
            return {"run": run_dir.name, "skipped": "another supervisor command holds the lock of this run"}
        before = None
        if remote:
            since = now().timestamp() - 86400 * VERDICT_WINDOW_DAYS
            before = soft(run_dir, "review-ingest", lambda: do_review_ingest(
                run_dir, cfg, since=since, accept_hours=cfg.accept_remote_after_hours))
        try:
            fx = effects(cfg, publish=True)
        except Exception as exc:  # noqa: BLE001 - the share module cannot load: tick without publishing
            note_failure(run_dir, "publisher", exc)
            fx = effects(cfg, publish=False)
        report = sup.tick(run_dir, cfg, fx)
        if remote:
            report["review_requests"] = soft(run_dir, "review-requests", lambda: do_review_requests(
                run_dir, cfg, limit=cfg.max_requests_per_tick))
            report["review_ingest"] = before
    return report


# --------------------------------------------------------------------------- commands

def cmd_tick(args: argparse.Namespace) -> int:
    runs = [Path(args.run_dir)] if args.run_dir else sup.active_runs(registry_path(args.registry))
    if not runs:
        print(json.dumps({"runs": 0, "note": "no active run in the registry"}))
        return 0
    rc = 0
    for run_dir in runs:
        if STOP["signal"] is not None:
            break
        try:
            if not run_dir.is_dir():
                raise sup.ConfigError(f"{run_dir.name} is not a directory")
            print(json.dumps(tick_one(run_dir, dry_run=args.dry_run), indent=1 if args.dry_run else None), flush=True)
        except (sup.ConfigError, sup.StateError) as exc:
            print(f"REFUSED: {run_dir.name}: {exc}", file=sys.stderr)
            rc = 2
        except Exception as exc:  # noqa: BLE001 - one run that cannot be ticked does not stop the others
            print(f"ERROR: {run_dir.name}: {jl.redact_public(f'{type(exc).__name__}: {exc}')[:400]}", file=sys.stderr)
            rc = 2
    return rc


def cmd_status(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    cfg = load_cfg(run_dir)
    report = sup.tick(run_dir, cfg, effects(cfg, publish=False), dry_run=True)
    snap = report.get("snapshot")
    if snap is None:
        raise sup.ConfigError(f"{run_dir.name} holds no frozen task file: there is no status to write")
    text = sup.render_status(snap)
    (run_dir / sup.STATUS_FILE).write_text(text)
    print(text)
    if not args.publish:
        return 0
    if not cfg.amcp_enabled:
        raise sup.ConfigError("AMCP is off for this run (amcp_enabled is false): nothing is published")
    with run_lock(run_dir, wait=True):
        state = sup.load_state(run_dir)
        if state is None:
            raise sup.ConfigError("this run was never ticked: run 'tick' once before publishing its status")
        age = sup.minutes_since(state["amcp"].get("last_status_publish_at"), now())
        if age is not None and age < 60 * args.every_hours:
            print(f"not published: the last STATUS.md went out {age:.0f} minutes ago (at most every {args.every_hours:g} h)")
            return 0
        state = sup.open_state(run_dir, now())
        event_id = sup.publish_status_file(run_dir, state, snap, make_publishers(cfg)[1], now())
        sup.write_json_atomic(run_dir / sup.STATE_FILE, state)
    print(f"published as {event_id}" if event_id else "not published: the transport failed (logged; try again later)")
    return 0


REGISTER_FLAGS = {  # command-line name -> configuration key (plain values)
    "launcher": "launcher", "deadline": "deadline", "gpu_window": "gpu_window_utc", "prs": "prs",
    "private_names_file": "private_names_file", "dryrun_receipt": "dryrun_receipt",
    "anchor_reference": "anchor_reference", "accept_remote_after_hours": "accept_remote_after_hours",
    "status_publish_hours": "status_publish_hours", "max_attempt_minutes": "max_attempt_minutes"}
REGISTER_SWITCHES = {  # command-line name -> (configuration key, value when given)
    "draft": ("draft", True), "no_draft": ("draft", False), "no_merge": ("merge_reviewed", False),
    "include_dryrun": ("include_dryrun", True), "include_frontier_patches": ("include_frontier_patches", True),
    "delete_merged_branch": ("delete_merged_branch", True), "no_pilot_gate": ("pilot_gate", False),
    "allow_harness_change": ("allow_harness_change", True), "no_export_training": ("export_training", False),
    "remote_reviews": ("remote_reviews", True), "no_remote_reviews": ("remote_reviews", False),
    "no_amcp": ("amcp_enabled", False)}


def cmd_register(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir).resolve()
    if not run_dir.is_dir():
        raise sup.ConfigError(f"{run_dir.name} is not a directory")
    path = run_dir / sup.CONFIG_FILE
    old = json.loads(path.read_text()) if path.exists() else {}
    new = dict(old)
    for flag, key in REGISTER_FLAGS.items():
        if getattr(args, flag) is not None:
            new[key] = getattr(args, flag)
    for flag, (key, value) in REGISTER_SWITCHES.items():
        if getattr(args, flag):
            new[key] = value
    for item in args.set or []:
        key, _, raw = item.partition("=")
        try:
            new[key] = json.loads(raw)
        except ValueError as exc:
            raise sup.ConfigError(f"--set {key}: the value must be JSON ({exc})") from exc
    if not new.get("launcher"):
        new["launcher"] = str(DEFAULT_LAUNCHER)
    for key in ("launcher", "private_names_file", "dryrun_receipt", "owner_policy_file"):
        if new.get(key):
            new[key] = str(Path(new[key]).expanduser().resolve())
    cfg = sup.parse_config(new)
    for key in ("launcher", "private_names_file", "dryrun_receipt", "owner_policy_file"):
        if getattr(cfg, key) and not Path(getattr(cfg, key)).is_file():
            raise sup.ConfigError(f"{key}: no such file")
    if cfg.owner_policy_file:  # v1.0.0: a policy the runner would refuse is refused here, before any merge step
        try:
            owner_policy.load_policy(cfg.owner_policy_file)
        except owner_policy.PolicyError as exc:
            raise sup.ConfigError(f"owner_policy_file: {exc}") from exc
    with run_lock(run_dir, wait=True):
        sup.write_json_atomic(path, sup.config_dict(cfg))
        changed = sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k))
        sup.record(run_dir, "config", now(), changed=changed, by="register",
                   values={k: new.get(k) for k in changed
                           if k not in ("launcher", "private_names_file", "dryrun_receipt", "owner_policy_file")})
    entry = sup.register(registry_path(args.registry), run_dir, active=not args.inactive, now=now())
    print(json.dumps({"run": run_dir.name, "active": entry["active"], "changed": changed, "prs": cfg.prs,
                      "remote_reviews": cfg.remote_reviews, "accept_remote_after_hours": cfg.accept_remote_after_hours,
                      "deadline": cfg.deadline, "gpu_window_utc": cfg.gpu_window_utc}, indent=1))
    return 0


def cmd_unregister(args: argparse.Namespace) -> int:
    entry = sup.register(registry_path(args.registry), Path(args.run_dir), active=False, now=now())
    print(json.dumps({"run": Path(entry["run_dir"]).name, "active": False}))
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    for row in sup.load_registry(registry_path(args.registry))["runs"]:
        run_dir = Path(row["run_dir"])
        try:
            state = sup.load_state(run_dir) or {}
        except sup.StateError as exc:
            state = {"state": "UNREADABLE", "reason": str(exc)}
        print(json.dumps({"run": run_dir.name, "run_dir": str(run_dir), "active": bool(row.get("active")),
                          "state": state.get("state"), "phase": state.get("phase"), "last_tick_at": state.get("last_tick_at")}))
    return 0


def cmd_ack(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    with run_lock(run_dir, wait=True):
        entry = sup.acknowledge(run_dir, args.name, by=args.by, note=args.note or "", now=now())
    print(json.dumps({"run": run_dir.name, "ack": args.name, **entry}, indent=1))
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    with run_lock(run_dir, wait=True):
        cleared = sup.resume(run_dir, by=args.by, note=args.note, now=now())
    print(json.dumps({"run": run_dir.name, "cleared": cleared}, indent=1))
    print("nothing to clear: the run is not flagged NEEDS_HUMAN" if cleared is None else
          "cleared. The next tick looks at the runner's files again; a condition that still holds stops it again.")
    return 0


def cmd_review_requests(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    cfg = load_cfg(run_dir)
    if args.dry_run:
        print(json.dumps(do_review_requests(run_dir, cfg, limit=args.max, dry_run=True), indent=1))
        return 0
    with run_lock(run_dir, wait=True):
        out = do_review_requests(run_dir, cfg, limit=args.max)
    print(json.dumps(out, indent=1))
    return 0


def cmd_review_ingest(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    cfg = load_cfg(run_dir)
    hours = args.accept_remote_after_hours if args.accept_remote_after_hours is not None else cfg.accept_remote_after_hours
    since = now().timestamp() - 86400 * args.window_days
    if args.dry_run:
        print(json.dumps(do_review_ingest(run_dir, cfg, since=since, accept_hours=None, dry_run=True), indent=1))
        return 0
    with run_lock(run_dir, wait=True):
        out = do_review_ingest(run_dir, cfg, since=since, accept_hours=hours)
    print(json.dumps(out, indent=1))
    return 0


# --------------------------------------------------------------------------- CLI

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    sub = p.add_subparsers(dest="cmd", required=True)

    def run_dir(sp: argparse.ArgumentParser, required: bool = True) -> None:
        sp.add_argument("--run-dir", required=required, default=None, help="run directory of the loop")

    def registry(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--registry", default=None, help="registry file (default: <control root>/junior_loop_supervisor/"
                                                         "registry.json, or JUNIOR_SUPERVISOR_REGISTRY)")

    t = sub.add_parser("tick", allow_abbrev=False)
    run_dir(t, required=False)
    registry(t)
    t.add_argument("--all", action="store_true", help="every active run of the registry")
    t.add_argument("--dry-run", action="store_true", help="write, launch and publish nothing; print the plan")
    s = sub.add_parser("status", allow_abbrev=False)
    run_dir(s)
    s.add_argument("--publish", action="store_true", help="share STATUS.md as an AMCP event (kind loop)")
    s.add_argument("--every-hours", type=float, default=3.0, help="publish at most this often (default 3)")
    r = sub.add_parser("register", allow_abbrev=False)
    run_dir(r)
    registry(r)
    r.add_argument("--inactive", action="store_true", help="write the configuration but leave the run out of 'tick --all'")
    r.add_argument("--launcher", default=None, help="scripts/run_junior_pr_loop.sh of the checkout the run was frozen with")
    r.add_argument("--deadline", default=None, help="hard deadline of the loop, ISO-8601 UTC ending with +00:00")
    r.add_argument("--gpu-window", default=None, help="daily UTC window for the model calls, HH:MM-HH:MM (default: any time)")
    r.add_argument("--prs", choices=("ask", "open", "skip"), default=None,
                   help="open PRs on the target repositories: ask (default, wait for the owner), open, skip")
    r.add_argument("--private-names-file", default=None, help="names that must never be published (needed by --prs open)")
    r.add_argument("--dryrun-receipt", default=None, help="sealed receipt of the dry run, passed to 'seal'")
    r.add_argument("--anchor-reference", choices=("require", "skip"), default=None)
    r.add_argument("--accept-remote-after-hours", type=float, default=None,
                   help="OWNER DECISION, off by default: a remote verdict becomes the attempt review after N hours "
                        "without a control-center review (flagged 'source: remote' in receipts and PR bodies)")
    r.add_argument("--status-publish-hours", type=float, default=None)
    r.add_argument("--max-attempt-minutes", type=int, default=None)
    for flag in REGISTER_SWITCHES:
        r.add_argument("--" + flag.replace("_", "-"), action="store_true")
    r.add_argument("--set", action="append", metavar="KEY=JSON", help="any other configuration key, value as JSON")
    u = sub.add_parser("unregister", allow_abbrev=False)
    run_dir(u)
    registry(u)
    registry(sub.add_parser("list", allow_abbrev=False))
    a = sub.add_parser("ack", allow_abbrev=False)
    a.add_argument("name", choices=sup.ACKS)
    run_dir(a)
    a.add_argument("--by", required=True, help="who says so (a session name, the owner)")
    a.add_argument("--note", default="")
    m = sub.add_parser("resume", allow_abbrev=False)
    run_dir(m)
    m.add_argument("--by", required=True)
    m.add_argument("--note", required=True, help="what was checked before clearing NEEDS_HUMAN")
    q = sub.add_parser("review-requests", allow_abbrev=False)
    run_dir(q)
    q.add_argument("--max", type=int, default=25, help="requests published per call")
    q.add_argument("--dry-run", action="store_true", help="build the packets and list them; publish and write nothing")
    i = sub.add_parser("review-ingest", allow_abbrev=False)
    run_dir(i)
    i.add_argument("--window-days", type=float, default=VERDICT_WINDOW_DAYS, help="read the events of the last N days")
    i.add_argument("--accept-remote-after-hours", type=float, default=None,
                   help="OWNER DECISION, off by default (see 'register')")
    i.add_argument("--dry-run", action="store_true", help="count the verdict events; store nothing")
    return p


COMMANDS = {"tick": cmd_tick, "status": cmd_status, "register": cmd_register, "unregister": cmd_unregister,
            "list": cmd_list, "ack": cmd_ack, "resume": cmd_resume, "review-requests": cmd_review_requests,
            "review-ingest": cmd_review_ingest}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    for key in ow.frontier_keys_present(dict(os.environ)):
        print(f"REFUSED: provider credential variable present in the environment: {key} (start with "
              "scripts/junior_loop_supervisor.sh, which clears it)", file=sys.stderr)
        return 2
    if args.cmd == "tick" and bool(args.run_dir) == bool(args.all):
        print("REFUSED: give --run-dir DIR or --all", file=sys.stderr)
        return 2
    try:
        return COMMANDS[args.cmd](args)
    except (sup.ConfigError, sup.StateError) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:  # share transport, unreadable file
        print(f"ERROR: {jl.redact_public(f'{type(exc).__name__}: {exc}')[:400]}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    for _sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(_sig, on_signal)
    raise SystemExit(main())
