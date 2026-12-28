"""`agora-ctl autonomy …`: the hourly loop, its listener, and the owner's policy file."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from agora_control import ow_autonomy as ow
from agora_control.control_center.gh import Gh
from agora_control.hourly_improve import coach, listener, runner
from agora_control.hourly_improve.ledger import Ledger
from agora_control.hourly_improve.policy import SCHEMA, PolicyError, load_policy

DISK2 = Path("/mnt/disks/disk-socrateai-local-1")
STATE_DIR = DISK2 / "agora_control" / "hourly"
CACHE_DIR = DISK2 / "agora_control" / "cache" / "ow_autonomy"


def _print(data: object) -> None:
    sys.stdout.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def add_parser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("autonomy", help="Hourly improvement loop (open-weight junior) and its listener (verifier and merger)")
    s = p.add_subparsers(dest="auto_cmd", required=True)
    for name, help_ in (("hourly-run", "One run: find one linter finding in a recent repository, let the junior fix it, open a draft PR"),
                        ("listen", "Verify the loop's open PRs on their own and merge those that pass, inside the owner's policy"),
                        ("status", "Policy, caps, open PRs and the last runs")):
        c = s.add_parser(name, help=help_)
        c.add_argument("--state-dir", type=Path, default=STATE_DIR)
        c.add_argument("--cache-dir", type=Path, default=CACHE_DIR)
        if name != "status":
            c.add_argument("--dry-run", action="store_true", help="Do everything except push, open or merge")
        if name == "listen":
            c.add_argument("--skip-coach", action="store_true", help="Only the loop's own pull requests, not those of other projects")
    e = s.add_parser("export-dream", help="Append the loop's passing answers and preference pairs to the night dream's training sets")
    e.add_argument("--state-dir", type=Path, default=STATE_DIR)
    e.add_argument("--dream-dir", type=Path, default=DISK2 / "agora_control" / "nightly" / "dream_datasets")
    v = s.add_parser("void", help="Retract ledger rows that should never have been written (they stay in the file, with the reason)")
    v.add_argument("--state-dir", type=Path, default=STATE_DIR)
    v.add_argument("--seq", type=int, action="append", required=True)
    v.add_argument("--reason", required=True)
    i = s.add_parser("policy-init", help="Write the owner's policy file (never overwrites one)")
    i.add_argument("--state-dir", type=Path, default=STATE_DIR)
    i.add_argument("--approved-by", required=True, help="Who approved, and how (for example: the owner, instruction of 28 December 2026)")
    i.add_argument("--until", required=True, help="ISO date with a UTC offset: the authorisation ends there")
    i.add_argument("--ruff-bin", default="ruff", help="Path of the ruff executable the loop uses")


def _deps(args: argparse.Namespace, policy: Any, *, dry_run: bool) -> runner.Deps:
    wave = runner.load_wave()
    gh = Gh()

    def ruff(argv: list[str], cwd: Path) -> tuple[int, str]:
        cp = subprocess.run([policy.ruff_bin, *argv], cwd=cwd, capture_output=True, text=True, timeout=300, check=False)
        return cp.returncode, cp.stdout

    def client(pol: Any, log: Path) -> Any:
        return ow.LocalOllamaClient(pol.ollama_url, pol.model, num_ctx=pol.num_ctx, request_log=log, keep_alive="5m")

    version = subprocess.run([policy.ruff_bin, "--version"], capture_output=True, text=True, check=False).stdout.strip().removeprefix("ruff ")
    return runner.Deps(wave=wave, gh=gh.call, ruff=ruff, client_factory=client, now=lambda: dt.datetime.now(dt.timezone.utc), state_dir=args.state_dir,
                       cache_dir=args.cache_dir, dry_run=dry_run, ruff_version=version or "?")


def run(args: argparse.Namespace) -> int:
    now = dt.datetime.now(dt.timezone.utc)
    policy_path = args.state_dir / "policy.json"
    if args.auto_cmd == "policy-init":
        doc = {"schema": SCHEMA, "approved_by": args.approved_by, "approved_at": now.isoformat(timespec="seconds"), "authorised_until": args.until, "ruff_bin": args.ruff_bin}
        args.state_dir.mkdir(parents=True, exist_ok=True)
        try:
            from agora_control.hourly_improve.policy import parse_policy

            parse_policy(doc, now)
            with policy_path.open("x", encoding="utf-8") as f:
                json.dump(doc, f, indent=1)
        except (PolicyError, FileExistsError) as exc:
            _print({"status": "refused", "exit_code": 2, "why": str(exc)})
            return 2
        _print({"status": "written", "exit_code": 0, "policy": str(policy_path), "until": args.until})
        return 0
    if args.auto_cmd == "export-dream":
        from agora_control.hourly_improve.dream_export import export

        _print({"status": "exported", "exit_code": 0, "added": export(args.state_dir, args.dream_dir)})
        return 0
    if args.auto_cmd == "void":
        try:
            row = Ledger(args.state_dir).void(args.seq, args.reason, now)
        except ValueError as exc:
            _print({"status": "refused", "exit_code": 2, "why": str(exc)})
            return 2
        _print({"status": "voided", "exit_code": 0, "row": row})
        return 0
    try:
        policy = load_policy(policy_path, now)
    except PolicyError as exc:
        _print({"status": "not_authorised", "exit_code": 2, "why": str(exc)})
        return 2
    if args.auto_cmd == "status":
        led = Ledger(args.state_dir)
        _print({"policy_until": policy.authorised_until.isoformat(), "stop_file": (args.state_dir / "STOP").exists(),
                "attempts_24h": len(led.since("attempt", now, 24)), "prs_opened_24h": len(led.since("attempt", now, 24, outcome="draft_pr_opened")),
                "merges_24h": len(led.since("merge", now, 24)), "outcomes": {k: sum(1 for r in led.rows("attempt") if r["outcome"] == k) for k in sorted({r["outcome"] for r in led.rows("attempt")})},
                "last_run": _read(args.state_dir / "last_run.json"), "listener": _read(args.state_dir / "listener_status.json")})
        return 0
    deps = _deps(args, policy, dry_run=args.dry_run)
    if args.auto_cmd == "hourly-run":
        out = runner.run_once(deps, policy)
    else:
        out = listener.listen_once(deps, policy, dry_run=args.dry_run)
        if not args.skip_coach:
            out["coach"] = coach.coach_once(deps, policy, dry_run=args.dry_run)
    _print(out)
    return 0


def _read(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
