#!/usr/bin/env python3
"""Compare the AMCP proofs of lean4/ with the separate statements of AmcpChallenge.lean, using `lake comparator`.

  python3 comparator/run_comparator.py             (needs elan and bubblewrap; see README.md)
  python3 comparator/run_comparator.py --self-test (no Lean needed)

The work is done in a temporary copy of lean4/, because the comparator needs Lean 4.35 or later and lean4/ is pinned to
an earlier version. One comparison must be accepted. Three must be refused, each for its own reason: exit code 1 alone is
not enough, because a failed build also gives 1. Exit codes: 0 as expected, 1 not as expected, 2 could not run.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
TOOLCHAIN = "leanprover/lean4:v4.36.0"
NAMESPACE = "AgoraSpec.GovernanceAmcp"
THEOREMS = ["human_only_decision_sovereignty", "amcp_accepts_implies_full_security", "amcp_rejects_forged_signature"]
AXIOMS = ["propext", "Quot.sound", "Classical.choice"]

# name -> (edit of the statement file or None, permitted axioms, expected exit code, line the output must hold)
_Q = "'?"
CASES: dict[str, tuple[tuple[str, str] | None, list[str], int, str]] = {
    "accept": (None, AXIOMS, 0, r"^Your solution is okay!$"),
    "reject_statement": (
        ("    v.ttlSeconds ≤ 3600 ∧\n", "    v.ttlSeconds ≤ 60 ∧\n"), AXIOMS, 1,
        rf"theorem statement do not match: {_Q}{re.escape(NAMESPACE)}\.amcp_accepts_implies_full_security{_Q}$",
    ),
    "reject_definition": (
        ("  | .decision => k == .humanResearcher\n", "  | .decision => k == .humanResearcher || k == .aiAgent\n"), AXIOMS, 1,
        rf"Const does not match between challenge and target {_Q}{re.escape(NAMESPACE)}\.canEmitEvent",
    ),
    "reject_axiom": (None, ["Quot.sound", "Classical.choice"], 1, rf"Illegal axiom detected: {_Q}propext{_Q}$"),
}


def judge(name: str, code: int, output: str) -> str | None:
    """None if the verdict is the expected one, otherwise the problem."""
    _, _, want, pattern = CASES[name]
    if code != want:
        return f"exit code {code}, expected {want}"
    if not re.search(pattern, output, re.MULTILINE):
        return f"exit code {code} as expected, but no line matches {pattern}"
    return None


def self_test() -> int:
    good = {
        "accept": (0, "Your solution is okay!\n"),
        "reject_statement": (1, f"error: Challenge and solution theorem statement do not match: '{NAMESPACE}.amcp_accepts_implies_full_security'\n"),
        "reject_definition": (1, f"error: Const does not match between challenge and target '{NAMESPACE}.canEmitEvent'\n"),
        "reject_axiom": (1, "error: Illegal axiom detected: 'propext'\n"),
        "build failure": (1, "error: build failed\n"),
    }
    wrong = [(case, source) for case in CASES for source, (code, out) in good.items() if (judge(case, code, out) is None) != (case == source)]
    print(f"self-test: {len(CASES) * len(good)} cases, wrong: {wrong or 'none'}")
    return 1 if wrong else 0


def prepare(project: Path) -> None:
    """A copy of lean4/ on the comparator's Lean version, with the statement file and one altered copy per edit."""
    shutil.copytree(HERE.parent / "lean4", project, ignore=shutil.ignore_patterns(".lake"))
    (project / "lean-toolchain").write_text(TOOLCHAIN + "\n", encoding="utf-8")
    challenge = (HERE / "AmcpChallenge.lean").read_text(encoding="utf-8")
    roots = []
    for name, (edit, axioms, _, _) in CASES.items():
        text = challenge
        if edit:
            if challenge.count(edit[0]) != 1:
                raise RuntimeError(f"{name}: the text to alter occurs {challenge.count(edit[0])} times, expected 1")
            text = challenge.replace(*edit)
        module = "Challenge_" + name
        roots.append(f"`{module}")
        (project / f"{module}.lean").write_text(text, encoding="utf-8")
        config = {
            "challenge_module": module,
            "solution_module": "AgoraSpec.GovernanceAmcp",
            "theorem_names": [f"{NAMESPACE}.{t}" for t in THEOREMS],
            "permitted_axioms": axioms,
        }
        (project / f"{name}.json").write_text(json.dumps(config), encoding="utf-8")
    with (project / "lakefile.lean").open("a", encoding="utf-8") as lakefile:
        lakefile.write(f"\nlean_lib «AmcpStatements» where\n  roots := #[{', '.join(roots)}]\n")


def main(argv: list[str]) -> int:
    if argv == ["--self-test"]:
        return self_test()
    if argv:
        print(__doc__)
        return 2
    missing = [tool for tool in ("lake", "bwrap") if shutil.which(tool) is None]
    if missing:
        print(f"not run: {', '.join(missing)} not found", file=sys.stderr)
        return 2
    problems = 0
    with tempfile.TemporaryDirectory(prefix="amcp_comparator_") as tmp:
        project = Path(tmp) / "lean4"
        prepare(project)
        build = subprocess.run(["lake", "build"], cwd=project, capture_output=True, text=True, check=False)
        if build.returncode != 0:
            print("not run: lake build failed\n" + (build.stdout + build.stderr)[-3000:], file=sys.stderr)
            return 2
        for name in CASES:
            run = subprocess.run(["lake", "comparator", "--config", f"{name}.json"], cwd=project, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True, errors="replace", check=False)
            problem = judge(name, run.returncode, run.stdout)
            print(f"{name}: {'as expected' if problem is None else 'PROBLEM: ' + problem}", flush=True)
            if problem:
                print("\n".join("    " + line[:300] for line in run.stdout.splitlines()[-40:]))
                problems += 1
    print(f"{len(CASES) - problems} of {len(CASES)} verdicts as expected")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
