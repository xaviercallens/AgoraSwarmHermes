"""``agora-ctl ladder``: thin command-line facade over the ladder modules (work package WP8).

Every subcommand calls one module of this package. The only checks made here are the ones that tell
a malformed call from a refusal (a flag, a file that must exist, a salt that must be 64 hexadecimal
characters), which the module would report the same way.
Exit codes: 0 accepted, 1 refused by the verification logic (a leaking archive, a reveal that does not
open its commitment, an unknown lot, a second outcome, a reused salt), 2 invalid input (a malformed
argument, a missing or unreadable or corrupt file; one line on stderr, never a traceback).
Output is JSON on stdout, except ``scoreboard --markdown`` which prints the table.
Nothing here sets an epistemic tier: ``stamp`` only formats and reads a proposed one.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
from typing import Any, Callable

from agora_control.ladder import blind_pack, canary, levels, review_capacity, scope, scoreboard
from agora_control.ladder._validate import parse_utc, require_text

_SALT_HEX = re.compile(r"[0-9A-Fa-f]{%d}" % (2 * canary.SALT_BYTES))

EXIT_ACCEPTED = 0
EXIT_REFUSED = 1
EXIT_INVALID = 2


def _emit(payload: object) -> None:
    sys.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n")


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _stamp(args: argparse.Namespace) -> int:
    if args.parse is not None:
        if args.tier is not None or args.level:
            raise ValueError("--parse cannot be combined with --tier or --level")
        tier, passed = levels.parse_stamp(args.parse)
        _emit({"tier": tier, "levels": list(passed)})
        return EXIT_ACCEPTED
    if args.tier is None:
        raise ValueError("give --tier (with --level for each level passed) or --parse")
    _emit({"stamp": levels.format_stamp(args.tier, args.level)})
    return EXIT_ACCEPTED


def _scope(args: argparse.Namespace) -> int:
    verdict = scope._run(args.base, args.head, args.request, args.repo)  # noqa: SLF001 - the module's own entry point
    _emit({"in_scope": verdict.in_scope, "out_of_scope": list(verdict.out_of_scope)})
    return EXIT_ACCEPTED if verdict.in_scope else EXIT_REFUSED


def _overlay(items: list[str]) -> dict[str, bytes] | None:
    overlay: dict[str, bytes] = {}
    for item in items:
        name, separator, source = item.partition("=")
        if not separator or not name or not source:
            raise ValueError(f"--overlay must be ARCHIVE_PATH=LOCAL_FILE, got {item!r}")
        if name in overlay:
            raise ValueError(f"--overlay names {name!r} twice")
        overlay[name] = Path(source).read_bytes()
    return overlay or None


def _pack(args: argparse.Namespace) -> int:
    manifest = blind_pack.build_blind_pack(
        args.repo,
        args.commit,
        args.out,
        args.exclude,
        overlay=_overlay(args.overlay),
        forbidden_strings=args.forbid,
        manifest_out=args.manifest_out,
    )
    _emit(manifest)
    return EXIT_ACCEPTED


def _verify_pack(args: argparse.Namespace) -> int:
    if not Path(args.archive).is_file():
        raise ValueError(f"archive not found: {args.archive}")
    blind_pack.check_arguments(args.exclude, args.forbid)  # a bad call is exit 2, not a verdict
    with open(args.archive, "rb"):  # an unreadable archive is an OSError, so exit 2
        pass
    try:
        members = blind_pack.verify_blind_pack(args.archive, args.exclude, args.forbid)
    except blind_pack.UnreadableArchiveError:
        raise  # a corrupt, truncated or non-tar file is a bad input: exit 2, like an absent file
    except ValueError as exc:
        # A well-formed archive: what the module refuses is its content, a verdict and not a bad call.
        _emit({"accepted": False, "reason": " ".join(str(exc).split())})
        return EXIT_REFUSED
    _emit({"accepted": True, "members": members})
    return EXIT_ACCEPTED


def _canary_seal(args: argparse.Namespace) -> int:
    plant = [args.ledger, args.lot_id, args.repo, args.verifier]
    if any(value is not None for value in plant) and not all(value is not None for value in plant):
        raise ValueError("to record the plant give --ledger, --lot-id, --repo and --verifier together")
    salt = canary.new_salt()
    commitment = canary.seal(args.description, salt)
    payload: dict[str, Any] = {"commitment": commitment, "salt": salt.hex(), "planted": False}
    if args.ledger is not None:
        canary.record_plant(
            args.ledger, args.lot_id, args.repo, args.verifier, commitment, _now_utc() if args.utc is None else args.utc
        )
        payload["planted"] = True
    _emit(payload)
    return EXIT_ACCEPTED


def _canary_reveal(args: argparse.Namespace) -> int:
    if _SALT_HEX.fullmatch(args.salt) is None:
        raise ValueError(f"--salt must be {2 * canary.SALT_BYTES} hexadecimal characters")
    salt = bytes.fromhex(args.salt)
    require_text(args.description, "--description")
    utc = _now_utc() if args.utc is None else args.utc
    parse_utc(utc, "--utc")
    # "r+b" fails on a missing, unreadable, read-only or directory ledger without creating or changing
    # it: such a ledger is a bad call, and a failed append would otherwise read as a refusal.
    with open(args.ledger, "r+b"):
        pass
    canary.detection_rates(args.ledger)  # a corrupt ledger raises a plain ValueError: exit 2
    try:
        canary.record_outcome(args.ledger, args.lot_id, args.found, salt, args.description, utc)
    except canary.Refusal as exc:
        # An unknown or closed lot, a reused salt or a reveal that does not open the commitment.
        _emit({"recorded": False, "reason": " ".join(str(exc).split())})
        return EXIT_REFUSED
    _emit({"recorded": True, "lot_id": args.lot_id, "found": args.found})
    return EXIT_ACCEPTED


def _canary_status(args: argparse.Namespace) -> int:
    with open(args.ledger, "rb"):
        pass
    if args.verifier is None and (args.min_found is not None or args.window is not None):
        raise ValueError("--min-found and --window need --verifier")
    rates = canary.detection_rates(args.ledger)
    payload: dict[str, Any] = {"rates": rates}
    if args.verifier is not None:
        min_found = 2 if args.min_found is None else args.min_found
        window = 5 if args.window is None else args.window
        alone = canary.may_review_alone(args.ledger, args.verifier, min_found, window)
        payload.update(
            {
                "verifier": args.verifier,
                # 0 for a verifier the ledger has never closed a lot for, a mistyped name included
                "closed": rates.get(args.verifier, {}).get("closed", 0),
                "may_review_alone": alone.allowed,
                "reason": alone.reason,
                "min_found": min_found,
                "window": window,
            }
        )
        _emit(payload)
        return EXIT_ACCEPTED if alone.allowed else EXIT_REFUSED
    _emit(payload)
    return EXIT_ACCEPTED


def _capacity(args: argparse.Namespace) -> int:
    ledger = review_capacity.lots_from_events(review_capacity.load_ledger(args.ledger))
    may_open = review_capacity.can_open_production(ledger.lots, args.repo, args.max_pending)
    # Only on request: queue_overdue refuses an event dated after now, and a clock skew between two
    # machines must not hide the capacity answer.
    overdue: bool | None = None
    max_days: int | None = args.max_days
    if args.now_utc is not None or max_days is not None:
        now_utc = _now_utc() if args.now_utc is None else args.now_utc
        max_days = 7 if max_days is None else max_days
        overdue = review_capacity.queue_overdue(ledger.lots, args.repo, now_utc, args.max_pending, max_days)
    _emit(
        {
            "repo": args.repo,
            "pending": review_capacity.pending(ledger.lots, args.repo),
            "max_pending": args.max_pending,
            "may_open_production": may_open,
            "overdue": overdue,
            "max_days": max_days,
            "orphan_verdicts": ledger.orphan_verdicts,
            "malformed_requests": ledger.malformed_requests,
        }
    )
    return EXIT_ACCEPTED if may_open else EXIT_REFUSED


def _scoreboard(args: argparse.Namespace) -> int:
    rows = scoreboard.load_rows(args.rows)
    summary = scoreboard.summarise(rows)
    if args.markdown:
        sys.stdout.write(scoreboard.render_markdown(summary))
        return EXIT_ACCEPTED
    _emit(
        {
            "summary": [{"model": model, "task_type": task_type, **stats} for (model, task_type), stats in summary.items()],
            "accepted_local_ratio": scoreboard.accepted_local_ratio(rows),
            "ready_for_learned_router": scoreboard.ready_for_learned_router(rows),
        }
    )
    return EXIT_ACCEPTED


def register(subparsers: Any) -> argparse.ArgumentParser:
    """Add the ``ladder`` command and its subcommands to the ``agora-ctl`` subparsers."""
    ladder = subparsers.add_parser("ladder", help="Verification ladder: stamps, scope, blind pack, canary, capacity, scoreboard")
    sub = ladder.add_subparsers(dest="ladder_cmd", required=True)

    def command(name: str, handler: Callable[[argparse.Namespace], int], help_text: str) -> argparse.ArgumentParser:
        parser = sub.add_parser(name, help=help_text)
        parser.set_defaults(ladder_handler=handler)
        return parser

    p = command("stamp", _stamp, "Format a proposed-tier stamp, or parse one")
    p.add_argument("--tier", help="A, B, L, C or X")
    p.add_argument("--level", type=int, action="append", default=[], help="a level passed (repeat for several)")
    p.add_argument("--parse", help="read a stamp such as 'B proposed, levels 1 and 3'")

    p = command("scope", _scope, "Check that a change stays inside the review directories")
    p.add_argument("--base", required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--request", required=True, help="file holding the review_scope block")
    p.add_argument("--repo", default=".")

    p = command("pack", _pack, "Build the blind archive of a commit and its manifest")
    p.add_argument("--repo", required=True)
    p.add_argument("--commit", required=True)
    p.add_argument("--out", required=True, help="archive to write; the manifest goes next to it unless --manifest-out is given")
    p.add_argument(
        "--manifest-out",
        help="write the manifest here instead; keep it with the orchestrator, away from the reviewer",
    )
    p.add_argument("--exclude", action="append", required=True, help="glob to leave out (repeat)")
    p.add_argument("--overlay", action="append", default=[], help="ARCHIVE_PATH=LOCAL_FILE replacing a file in the archive only")
    p.add_argument("--forbid", action="append", default=[], help="string that must not appear in any kept file")

    p = command("verify-pack", _verify_pack, "Re-read a blind archive and refuse it if it leaks")
    p.add_argument("--archive", required=True)
    p.add_argument("--exclude", action="append", required=True, help="glob that must be absent (repeat)")
    p.add_argument("--forbid", action="append", default=[], help="string that must not appear (repeat)")

    p = command("canary-seal", _canary_seal, "Commit to a planted error; print the commitment and a fresh salt")
    p.add_argument("--description", required=True)
    p.add_argument("--ledger", help="also record the plant in this ledger")
    p.add_argument("--lot-id")
    p.add_argument("--repo")
    p.add_argument("--verifier")
    p.add_argument("--utc", help="timestamp of the plant (default: now)")

    p = command("canary-reveal", _canary_reveal, "Check a reveal against its commitment and record the outcome")
    p.add_argument("--ledger", required=True)
    p.add_argument("--lot-id", required=True)
    p.add_argument("--salt", required=True, help="hexadecimal salt printed by canary-seal")
    p.add_argument("--description", required=True)
    p.add_argument("--found", action="store_true", help="the verifier found the planted error")
    p.add_argument("--utc", help="timestamp of the outcome (default: now)")

    p = command("canary-status", _canary_status, "Show canary detection rates and check if a verifier may review alone")
    p.add_argument("--ledger", required=True)
    p.add_argument("--verifier", help="check may_review_alone for this verifier; exit 1 when below threshold")
    p.add_argument("--min-found", type=int, help="canaries to find in the window (default: 2; needs --verifier)")
    p.add_argument("--window", type=int, help="last closed lots looked at (default: 5; needs --verifier)")

    p = command("capacity", _capacity, "Count the lots waiting for review; exit 1 when no production lot may open")
    p.add_argument("--ledger", required=True)
    p.add_argument("--repo", required=True)
    p.add_argument("--max-pending", type=int, default=2)
    p.add_argument("--now-utc", help="compute 'overdue' at this time (default: now when --max-days is given)")
    p.add_argument("--max-days", type=int, help="compute 'overdue' with this age limit (default: 7 when --now-utc is given)")

    p = command("scoreboard", _scoreboard, "Summarise the result rows")
    p.add_argument("--rows", required=True)
    p.add_argument("--markdown", action="store_true", help="print the table instead of JSON")
    return ladder


def run(args: argparse.Namespace) -> int:
    """Run the chosen subcommand. A ValueError or an unreadable file is exit 2 with one line on stderr."""
    try:
        return args.ladder_handler(args)
    except (ValueError, OSError) as exc:
        sys.stderr.write(f"invalid: {' '.join(str(exc).split())}\n")
        return EXIT_INVALID
