"""Commands of the control center (``scripts/control_center.py``).  Exit codes: 0 done (or nothing to do),
2 refused (bad input, no authorisation, rows refused, STOP_MERGING), 3 held by another session (claim)."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from agora_control import junior_loop as jl
from agora_control.control_center import common, frontier_rows, hand_merge, known_failures, night_reviewer, policy
from agora_control.control_center import reviews, strict_updates
from agora_control.control_center.gh import Gh, GhError

EXIT_OK, EXIT_REFUSED, EXIT_HELD = 0, 2, 3


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def _auth(a: argparse.Namespace) -> common.Authorisation:
    return common.Authorisation.parse(a.authorised_by, a.authorised_until)


def _ops(a: argparse.Namespace) -> Path:
    return Path(a.ops_dir) if a.ops_dir else Path.home() / "ops"


def _maintenance(a: argparse.Namespace, name: str) -> Path:
    return Path(a.state_dir) if getattr(a, "state_dir", None) else common.control_dir(a.control_dir) / "maintenance" / name


# --- append-reviews / review-claim --------------------------------------------------------------------

def cmd_append_reviews(a: argparse.Namespace) -> int:
    lines: list[str] = []
    for p in a.rows:
        lines += [ln for ln in Path(p).read_text().splitlines() if ln.strip()]
    kind = "merge" if a.merge else f"attempt{a.attempt}"
    src: str | None = None if a.harness_src == "this" else a.harness_src
    try:
        res = reviews.append_rows(Path(a.run_dir), kind, lines, check_only=a.check_only, harness_src=src)
    except reviews.RefusedRows as exc:
        print(f"REFUSED, nothing written:\n{exc}")
        return EXIT_REFUSED
    what = "valid (not written: --check-only)" if a.check_only else "appended"
    print(f"{what}: {len(lines)} row(s) for {res['target']} (harness {res['harness']})")
    return EXIT_OK


def _claim_file(a: argparse.Namespace) -> Path:
    return Path(a.claim_file) if a.claim_file else _maintenance(a, "night_reviewer") / "review_claim.json"


def cmd_review_claim(a: argparse.Namespace) -> int:
    f = _claim_file(a)
    if a.action == "status":
        c = reviews.claim_status(f)
        print(json.dumps(c) if c else "free")
        return EXIT_HELD if c else EXIT_OK
    if not a.holder:
        print("--holder is needed")
        return EXIT_REFUSED
    if a.action == "take":
        taken, c = reviews.claim_take(f, a.holder, a.minutes, a.note)
        print(f"taken by {a.holder} until {c['until']}" if taken else f"held by {c.get('holder')} until {c.get('until')}")
        return EXIT_OK if taken else EXIT_HELD
    print("released" if reviews.claim_release(f, a.holder) else "not held by this holder")
    return EXIT_OK


# --- night reviewer ---------------------------------------------------------------------------------

def supervisor_json_lines(supervisor: str, *args: str, timeout: float = 600) -> list[Any]:
    """The JSON lines the supervisor prints (``list`` prints one object per line)."""
    p = subprocess.run([supervisor, *args], capture_output=True, text=True, timeout=timeout)
    out = []
    for line in p.stdout.splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def supervisor_json(supervisor: str, *args: str, timeout: float = 600) -> Any:
    """The one JSON document the supervisor prints (``tick --dry-run`` prints it indented, over several lines);
    None when the output is not JSON."""
    p = subprocess.run([supervisor, *args], capture_output=True, text=True, timeout=timeout)
    try:
        return json.loads(p.stdout)
    except ValueError:
        return None


def launch_session(argv: list[str], cwd: Path, out_f: Path, err_f: Path, timeout_s: int,
                   unset: Sequence[str] = ()) -> int:
    """The headless session in its own process group, with a clean environment (the user's own login, never a
    key inherited from another session); killed as a group after ``timeout_s`` (exit 124)."""
    env = {k: v for k, v in os.environ.items() if k not in set(unset)}
    with out_f.open("w") as out, err_f.open("w") as err:
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                start_new_session=True)
        try:
            return proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
            return 124


def night_config(a: argparse.Namespace) -> night_reviewer.Config:
    auth = _auth(a)
    return night_reviewer.Config(
        control_dir=common.control_dir(a.control_dir), supervisor=Path(a.supervisor), claude=a.claude,
        workdir=Path(a.workdir), authorised_until=auth.until, authorised_by=auth.by,
        loops_dir=Path(a.loops_dir) if a.loops_dir else None, state_dir=Path(a.state_dir) if a.state_dir else None,
        ops_dir=Path(a.ops_dir) if a.ops_dir else None, python=a.python or sys.executable,
        append_tool=a.append_tool or f"{a.python or sys.executable} {Path(sys.argv[0]).resolve()} append-reviews",
        model=a.model, budget_usd=a.budget_usd, time_limit_minutes=a.time_limit_minutes,
        claim_minutes=a.claim_minutes, wait_minutes=a.wait_minutes, max_per_key=a.max_per_key,
        max_per_day=a.max_per_day, kill3_mode=a.kill3_mode, kill3_status=a.kill3_status)


def cmd_night_reviewer(a: argparse.Namespace) -> int:
    cfg = night_config(a)
    sup = str(cfg.supervisor)
    fx = night_reviewer.Effects(
        now=now,
        runs=lambda: [o["run_dir"] for o in supervisor_json_lines(sup, "list", timeout=300)
                      if isinstance(o, dict) and o.get("active") and o.get("run_dir")],
        tick=lambda rd: supervisor_json(sup, "tick", "--run-dir", rd, "--dry-run"),
        launch=lambda argv, cwd, out_f, err_f, t: launch_session(argv, cwd, out_f, err_f, t, cfg.extra_env_unset))
    test = (a.test_run_dir, json.loads(a.test_items)) if a.test_run_dir else None
    print(json.dumps(night_reviewer.run_once(cfg, fx, test_run=test)))
    return EXIT_OK


# --- strict updates, frontier rows, hand merge, known failures ----------------------------------------

def cmd_strict_branch_updater(a: argparse.Namespace) -> int:
    off = common.switched_off(_ops(a), "NO_BRANCH_UPDATER")
    if off:
        print(f"{off} present: nothing")
        return EXIT_OK
    d = _maintenance(a, "strict_branch_updater")
    t = now()
    out = strict_updates.run_tool(Gh(), a.repo, [Path(r) for r in a.run_dir], _auth(a), t, d,
                                  lambda m: common.log_line(d / "log.txt", t, m),
                                  harness_src=None if a.harness_src == "this" else a.harness_src,
                                  reviewer="claude-code-control-center")
    print(json.dumps(out))
    return EXIT_OK


def cmd_frontier_merge_rows(a: argparse.Namespace) -> int:
    off = common.switched_off(_ops(a), "NO_FRONTIER_ROWS")
    if off:
        print(f"{off} present: nothing")
        return EXIT_OK
    if len(a.run_dir) != len(a.reference_dir):
        print("give one --reference-dir per --run-dir, in the same order")
        return EXIT_REFUSED
    runs = [(Path(r), Path(f)) for r, f in zip(a.run_dir, a.reference_dir)]
    out = frontier_rows.run_once(runs, Gh(), _auth(a), now(), _maintenance(a, "frontier_merge_rows"),
                                 harness_src=None if a.harness_src == "this" else a.harness_src)
    print(json.dumps(out))
    return EXIT_OK


def cmd_hand_merge(a: argparse.Namespace) -> int:
    off = common.switched_off(_ops(a), "NO_HAND_MERGE")
    if off:
        print(f"{off} present: nothing merged")
        return EXIT_OK
    log_file = Path(a.log_file) if a.log_file else common.control_dir(a.control_dir) / "maintenance" / "hand_merges.jsonl"
    try:
        hand_merge.merge_all(a.repo, Path(a.run_dir), Gh(), _auth(a), now=now, sleep=time.sleep, log_file=log_file,
                             method=a.method, policy=policy.load_policy(a.owner_policy))
    except hand_merge.StopMerging as exc:
        print(f"REFUSED: {exc}")
        return EXIT_REFUSED
    return EXIT_OK


def cmd_known_failure_stop(a: argparse.Namespace) -> int:
    off = common.switched_off(_ops(a), "NO_KNOWN_FALSE_STOP")
    if off:
        print(f"{off} present: nothing")
        return EXIT_OK
    pol = policy.load_policy(a.owner_policy)

    def supervisor(args: list[str]) -> int:
        return subprocess.run([a.supervisor, *args], capture_output=True, text=True, timeout=600).returncode

    out = known_failures.run_once([Path(r) for r in a.run_dir], pol, Gh(), _auth(a), now(), supervisor,
                                  _maintenance(a, "known_failure_stop"))
    print(json.dumps(out))
    return EXIT_OK


# --- parser -------------------------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="control_center", description=__doc__, allow_abbrev=False,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    def root(sp: argparse.ArgumentParser, *, auth: bool = True, state: bool = True) -> None:
        sp.add_argument("--control-dir", default=None, help=f"control root (default: ${common.ENV_CONTROL_DIR})")
        sp.add_argument("--ops-dir", default=None, help="folder of the off switches (default: ~/ops)")
        if state:
            sp.add_argument("--state-dir", default=None, help="state and logs (default: <control root>/maintenance/<tool>)")
        if auth:
            sp.add_argument("--authorised-by", required=True, help="whose word this tool acts on (the owner)")
            sp.add_argument("--authorised-until", required=True, help="end of that word, ISO-8601 UTC ending with +00:00")

    def harness(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--harness-src", default="auto",
                        help="harness that checks the rows: auto (the run's frozen checkout, found from its "
                             "supervisor_config.json launcher), this (this package), or a src directory")

    ar = sub.add_parser("append-reviews", help="validated append of review rows under a lock")
    ar.add_argument("--run-dir", required=True)
    g = ar.add_mutually_exclusive_group(required=True)
    g.add_argument("--attempt", type=int, choices=(1, 2))
    g.add_argument("--merge", action="store_true")
    ar.add_argument("--check-only", action="store_true", help="validate, write nothing")
    harness(ar)
    ar.add_argument("rows", nargs="+")

    rc = sub.add_parser("review-claim", help="the claim on the frontier review work (take, release, status)")
    rc.add_argument("action", choices=("take", "release", "status"))
    root(rc, auth=False)
    rc.add_argument("--claim-file", default=None, help="default: <state dir of night_reviewer>/review_claim.json")
    rc.add_argument("--holder", default=None)
    rc.add_argument("--minutes", type=int, default=90)
    rc.add_argument("--note", default="")

    nr = sub.add_parser("night-reviewer", help="start one headless frontier session when reviews have waited")
    root(nr)
    nr.add_argument("--supervisor", required=True, help="scripts/junior_loop_supervisor.sh of the supervisor's checkout")
    nr.add_argument("--claude", required=True, help="the Claude Code executable")
    nr.add_argument("--workdir", required=True, help="folder the session starts in (the loops' folder)")
    nr.add_argument("--loops-dir", default=None, help="folder of the loops' briefs (default: --workdir)")
    nr.add_argument("--python", default=None, help="interpreter the session uses for append-reviews")
    nr.add_argument("--append-tool", default=None, help="the append command shown to the session")
    nr.add_argument("--model", default="opus")
    nr.add_argument("--budget-usd", type=float, default=30.0)
    nr.add_argument("--time-limit-minutes", type=int, default=140)
    nr.add_argument("--claim-minutes", type=int, default=150)
    nr.add_argument("--wait-minutes", type=int, default=30)
    nr.add_argument("--max-per-key", type=int, default=2)
    nr.add_argument("--max-per-day", type=int, default=8)
    nr.add_argument("--kill3-mode", choices=("stop", "record"), default="stop",
                    help="kill criterion 3 found by the session: stop (STOP_MERGING, the default) or record only")
    nr.add_argument("--kill3-status", default="", help="one line on the false descriptions so far, for the prompt")
    nr.add_argument("--test-run-dir", default=None, help="by hand only: a scratch copy of a run (nothing recorded)")
    nr.add_argument("--test-items", default="[]", help="by hand only: the items of the test run, JSON")

    su = sub.add_parser("strict-branch-updater", help="one update-branch at a time on strict repositories")
    root(su)
    harness(su)
    su.add_argument("--repo", action="append", required=True, help="owner/name (repeat)")
    su.add_argument("--run-dir", action="append", required=True, help="run directory of a loop (repeat)")

    fr = sub.add_parser("frontier-merge-rows", help="merge rows for PRs of validated frontier patches")
    root(fr)
    harness(fr)
    fr.add_argument("--run-dir", action="append", required=True)
    fr.add_argument("--reference-dir", action="append", required=True, help="<task id>.patch files, one per --run-dir")

    hm = sub.add_parser("hand-merge-no-ci", help="hand merge of a no-CI repository's loop PRs (refused on STOP_MERGING)")
    root(hm, state=False)
    hm.add_argument("repo")
    hm.add_argument("--run-dir", required=True)
    hm.add_argument("--method", choices=jl.MERGE_METHODS, default="squash")
    hm.add_argument("--log-file", default=None, help="default: <control root>/maintenance/hand_merges.jsonl")
    hm.add_argument("--owner-policy", default=None,
                    help="owner policy file: a PR with no check at all is merged only when its repository is in no_ci_repos")

    kf = sub.add_parser("known-failure-stop", help="lift a STOP_MERGING caused only by owner-listed known failures")
    root(kf)
    kf.add_argument("--run-dir", action="append", required=True)
    kf.add_argument("--owner-policy", required=True, help="owner policy file (known_failures)")
    kf.add_argument("--supervisor", required=True, help="scripts/junior_loop_supervisor.sh (ack and resume)")
    return p


COMMANDS = {"append-reviews": cmd_append_reviews, "review-claim": cmd_review_claim, "night-reviewer": cmd_night_reviewer,
            "strict-branch-updater": cmd_strict_branch_updater, "frontier-merge-rows": cmd_frontier_merge_rows,
            "hand-merge-no-ci": cmd_hand_merge, "known-failure-stop": cmd_known_failure_stop}


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        return COMMANDS[a.cmd](a)
    except common.AuthorisationEnded as exc:
        print(str(exc))
        return EXIT_OK
    except (common.NotAuthorised, policy.PolicyError, ValueError, GhError, OSError) as exc:
        print(f"REFUSED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_REFUSED
