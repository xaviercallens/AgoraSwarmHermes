"""The table of test 0 (statement comparison), prepared for a human reader.

Columns: the source statement (left EMPTY: only a human who has read the source fills it), the statement as the file comments it, the Lean
statement unfolded (`#check` and `#print`), the constants and exponents to compare with the source, and the four questions as empty boxes.
A tool never ticks a box and never writes the source column.
"""

from __future__ import annotations

from pathlib import Path
import re
import shutil
import subprocess
from typing import Callable

from agora_control.node_fidelity.lean_source import Decl, statement_text

EMPTY_SOURCE = "☐ *to be filled by the human who read the source (page, number)*"
QUESTIONS = ("same objects?", "extra hypotheses?", "weakened conclusion?", "excluded cases (ramified places, n = 1, residue characteristic 2)?")
_LITERAL = re.compile(r"\b\d+\b|\^\s*[\w(]+|√|\bReal\.sqrt\b|\bNat\.sqrt\b|\bq_?w\b|\bw\.q\b|≤|<|≥|>|=")
_MARK = "@@END "

Runner = Callable[[Path, str, list[str], float], "str | None"]


def literals(statement: str) -> list[str]:
    """Numbers, exponents, square roots and comparison signs of a statement, in order of appearance: what must match the source's constants."""
    seen: list[str] = []
    for m in _LITERAL.finditer(statement):
        token = " ".join(m.group(0).split())
        if token not in seen and token not in {"=", "<", ">"}:
            seen.append(token)
    return seen


def default_runner(project: Path, module: str, names: list[str], timeout_s: float) -> str | None:
    """`lake env lean` on a small file that imports `module` and prints `#check @name` and `#print name`. None when there is no Lean here."""
    exe = shutil.which("lake")
    if not exe:
        return None
    body = "".join(f"#check @{n}\n#print {n}\n#eval IO.println \"{_MARK}{n}\"\n" for n in names)
    scratch = project / ".node_fidelity_unfold.lean"
    scratch.write_text(f"import {module}\n{body}", encoding="utf-8")
    try:
        proc = subprocess.run([exe, "env", "lean", scratch.name], cwd=project, capture_output=True, text=True, timeout=timeout_s, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        scratch.unlink(missing_ok=True)
    return proc.stdout + proc.stderr


def split_output(output: str, names: list[str]) -> dict[str, str]:
    """Cut the output at the end markers, one piece per name (the text before the marker of that name)."""
    pieces: dict[str, str] = {}
    rest = output
    for name in names:
        marker = f"{_MARK}{name}"
        head, sep, tail = rest.partition(marker)
        pieces[name] = head.strip() if sep else ""
        rest = tail if sep else rest
    return pieces


def build_table(decls: list[Decl], ids: dict[str, str], unfolded: dict[str, str] | None) -> tuple[str, list[str]]:
    """(markdown table, ids whose declaration was not found). `unfolded` is None when Lean was not available."""
    by_name = {d.name: d for d in decls}
    by_short = {d.short: d for d in decls}
    rows, missing = [], []
    for ident, name in ids.items():
        d = by_name.get(name) or by_short.get(name)
        if d is None:
            missing.append(ident)
            continue
        shown = "not run (no Lean here)" if unfolded is None else (unfolded.get(d.name) or "no output").replace("\n", "<br>").replace("|", "\\|")
        doc = (d.doc or "(no comment in the file)").replace("|", "\\|")
        lits = ", ".join(f"`{x}`" for x in literals(statement_text(d))) or "none"
        boxes = "<br>".join(f"☐ {q}" for q in QUESTIONS)
        rows.append(f"| {ident} | `{d.name}` ({d.file}:{d.start}) | {EMPTY_SOURCE} | {doc} | {shown} | {lits} | {boxes} |")
    head = "| Id | Lean declaration | Source statement | Comment of the file | Lean, unfolded | Constants to compare | Questions (for the human) |\n|---|---|---|---|---|---|---|\n"
    return head + "\n".join(rows) + "\n", missing
