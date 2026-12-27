"""`agora-ctl node …`: fidelity tests for one node of a Lean proof. See docs/NODE_FIDELITY.md."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from agora_control.node_fidelity import mutation, noeud, replay, table, totalisation
from agora_control.node_fidelity.lean_source import parse_decls, local_closure


def _print(data: object) -> None:
    sys.stdout.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _read_decls(files: list[Path]) -> tuple[list, list[str]]:
    decls, unreadable = [], []
    for f in files:
        try:
            decls += parse_decls(f.read_text(encoding="utf-8"), file=f.name)
        except OSError:
            unreadable.append(str(f))
    return decls, unreadable


def _pairs(items: list[str], what: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise SystemExit(f"{what}: expected NAME=VALUE, got {item!r}")
        out[key] = value
    return out


def add_parser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("node", help="Fidelity tests for one node of a Lean proof (definitions, totalisation traps, mutants, replay, table, record)")
    n = p.add_subparsers(dest="node_cmd", required=True)

    d = n.add_parser("defs", help="Count the local definitions in the closure of statements (the human audit surface)")
    d.add_argument("files", nargs="+", type=Path)
    d.add_argument("--root", action="append", required=True, help="Declaration whose statement is read (repeat)")

    t = n.add_parser("totalisation", help="List junk-value traps (x/0, tsum, Nat.card, ...) and check guards for named functions")
    t.add_argument("files", nargs="+", type=Path)
    t.add_argument("--name", action="append", default=[], help="NAME=GUARD: a function whose every use must be guarded by this text (repeat)")
    t.add_argument("--external-linter", nargs=argparse.REMAINDER, default=None, help="Command of an installed linter, run on each file; must be the last option; omit if there is none")

    m = n.add_parser("mutate", help="Run preregistered mutants on a copy of a Lake project (a new directory is written)")
    m.add_argument("--project", type=Path, required=True)
    m.add_argument("--spec", type=Path, required=True)
    m.add_argument("--spec-sha256", default=None, help="Frozen SHA-256 of the spec: the run refuses another file")
    m.add_argument("--out", type=Path, required=True, help="New directory")
    m.add_argument("--timeout-s", type=float, default=mutation.DEFAULT_TIMEOUT_S)

    r = n.add_parser("replay", help="Compare a replayed JSON result with the reference one, leaf by leaf")
    r.add_argument("--reference", type=Path, required=True)
    r.add_argument("--produced", type=Path, help="Replayed result (omit with --run)")
    r.add_argument("--min", action="append", default=[], help="PATH=N: the replayed value at PATH must be at least N (repeat)")
    r.add_argument("--out-dir", type=Path)
    r.add_argument("--produced-name", default=None, help="File the command writes in --out-dir (default: the reference's file name)")
    r.add_argument("--run", nargs=argparse.REMAINDER, default=None, help="Command that produces the result in the new directory --out-dir; must be the last option")

    b = n.add_parser("table", help="Prepare the statement-comparison table for a human reader (source column left empty)")
    b.add_argument("--file", type=Path, required=True)
    b.add_argument("--id", action="append", required=True, help="ID=DECLARATION (repeat)")
    b.add_argument("--project", type=Path, default=None, help="Lake project, to unfold the statements with Lean")
    b.add_argument("--module", default=None)
    b.add_argument("--out", type=Path, required=True)

    i = n.add_parser("record-init", help="Write a record in which nothing is established")
    i.add_argument("--noeud", required=True)
    i.add_argument("--commit", default=None)
    i.add_argument("--out", type=Path, required=True)

    c = n.add_parser("record-check", help="Check a record against the rules (palier, credited level, families, append-only)")
    c.add_argument("file", type=Path)
    c.add_argument("--previous", type=Path, default=None)


def run(args: argparse.Namespace) -> int:
    cmd = args.node_cmd
    if cmd == "defs":
        decls, unreadable = _read_decls(args.files)
        if not decls:
            _print({"status": "not_run", "exit_code": 2, "subjects_scanned": 0, "unreadable": unreadable})
            return 2
        out = local_closure(decls, args.root)
        out |= {"subjects_scanned": len(decls), "unreadable": unreadable, "status": "counted", "exit_code": 0,
                "note": "upper bound by a syntactic reading; a human confirms. These are the definitions to read, nothing more"}
        if out["unresolved_roots"]:
            out["status"], out["exit_code"] = "not_run", 2
        _print(out)
        return int(out["exit_code"])

    if cmd == "totalisation":
        decls, unreadable = _read_decls(args.files)
        result = totalisation.scan(decls, named=_pairs(args.name, "--name"))
        out = totalisation.to_dict(result) | {"unreadable": unreadable}
        if args.external_linter:
            out["external_linter"] = {f.name: totalisation.run_external_linter(args.external_linter, str(f)) for f in args.files}
        else:
            out["external_linter"] = {"state": "not_done", "reason": "no linter was given"}
        _print(out)
        return result.exit_code

    if cmd == "mutate":
        try:
            spec = mutation.load_spec(args.spec)
        except (mutation.SpecError, OSError) as exc:
            _print({"status": "invalid_spec", "exit_code": 2, "why": str(exc)})
            return 2
        try:
            rep = mutation.run_mutation(args.project, spec, args.out, expected_sha256=args.spec_sha256, timeout_s=args.timeout_s)
        except (FileExistsError, mutation.PatchError, OSError) as exc:
            _print({"status": "not_run", "exit_code": 2, "why": str(exc)})
            return 2
        doc = mutation.report_to_dict(rep)
        if args.out.exists():
            (args.out / "mutation_results.json").write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            (args.out / "mutation_table.md").write_text(mutation.report_table(rep), encoding="utf-8")
        _print(doc)
        return rep.exit_code

    if cmd == "replay":
        minimums = {k: float(v) for k, v in _pairs(args.min, "--min").items()}
        produced = args.produced
        if args.run:
            if not args.out_dir:
                raise SystemExit("--run needs --out-dir")
            try:
                ran = replay.run_producer(args.run, args.out_dir)
            except FileExistsError as exc:
                _print({"status": "not_run", "exit_code": 2, "why": str(exc)})
                return 2
            produced = args.out_dir / (args.produced_name or args.reference.name)
            if ran["returncode"] != 0:
                _print({"status": "not_run", "exit_code": 2, "why": "the command did not finish cleanly", "run": ran})
                return 2
        if produced is None:
            raise SystemExit("give --produced or --run")
        out = replay.compare_files(args.reference, produced, minimums=minimums)
        _print(out)
        return int(out["exit_code"])

    if cmd == "table":
        decls, _ = _read_decls([args.file])
        ids = _pairs(args.id, "--id")
        unfolded = None
        if args.project and args.module:
            names = [d.name for d in decls if d.name in ids.values() or d.short in ids.values()]
            raw = table.default_runner(args.project, args.module, names, 900.0)
            unfolded = None if raw is None else table.split_output(raw, names)
        text, missing = table.build_table(decls, ids, unfolded)
        if not decls or missing:
            _print({"status": "not_run", "exit_code": 2, "subjects_scanned": len(decls), "missing_ids": missing})
            return 2
        with args.out.open("x", encoding="utf-8") as f:
            f.write(text)
        _print({"status": "written", "exit_code": 0, "out": str(args.out), "lean_unfolded": unfolded is not None, "rows": len(ids)})
        return 0

    if cmd == "record-init":
        doc = noeud.blank_record(args.noeud, args.commit)
        noeud.write_new(args.out, doc)
        _print({"status": "written", "exit_code": 0, "out": str(args.out)})
        return 0

    # record-check: argparse only lets the seven commands through
    doc = noeud.load(args.file)
    problems = noeud.validate(doc)
    if args.previous:
        problems += noeud.append_only_violations(noeud.load(args.previous), doc)
    _print({"status": "ok" if not problems else "violations", "exit_code": 0 if not problems else 1, "problems": problems})
    return 0 if not problems else 1
