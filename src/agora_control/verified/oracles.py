"""Execution oracles for model output: Python/Qiskit, Lean kernel, read-only SQL.

Model output is untrusted. Python runs after an AST allow-list check, in a subprocess with no
network namespace, resource limits, an empty environment and a throw-away working directory.
"""

from __future__ import annotations

import ast
import json
import os
import re
try:
    import resource
except ImportError:  # pragma: no cover - Windows
    resource = None  # type: ignore[assignment]
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

ALLOWED_IMPORTS = {"math", "itertools", "functools", "collections", "heapq", "bisect", "string", "fractions", "qiskit", "typing"}
BANNED_NAMES = {"open", "exec", "eval", "compile", "__import__", "globals", "locals", "vars", "getattr", "setattr", "delattr", "input", "breakpoint", "help", "exit", "quit"}
BANNED_LEAN = re.compile(r"\b(sorry|admit|axiom|import|unsafe|native_decide|run_cmd|run_tac|run_elab|IO|elab|macro|syntax|notation|set_option|initialize|extern|implemented_by)\b|#\w+")
ALLOWED_AXIOMS = {"propext", "Classical.choice", "Quot.sound"}
SQL_START = re.compile(r"^\s*(select|with)\b", re.IGNORECASE)


def extract_code(text: str) -> str:
    """Last fenced block if any, else the whole answer."""
    blocks = re.findall(r"```[\w+-]*\n(.*?)(?:```|\Z)", text, flags=re.DOTALL)
    return (blocks[-1] if blocks else text).strip("\n")


def python_is_allowed(code: str) -> str | None:
    """Return the reason the code is refused, or None."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError) as exc:
        return f"syntax error: {exc}"
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            names = []
        for name in names:
            if name.split(".")[0] not in ALLOWED_IMPORTS:
                return f"import not allowed: {name}"
        if isinstance(node, ast.Name) and node.id in BANNED_NAMES:
            return f"name not allowed: {node.id}"
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            return "dunder attribute not allowed"
    return None


def _limits() -> None:
    if resource is None:  # pragma: no cover - Windows
        return
    resource.setrlimit(resource.RLIMIT_CPU, (20, 20))
    resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 20, 1 << 20))
    resource.setrlimit(resource.RLIMIT_AS, (8 << 30, 8 << 30))


def _isolate(cmd: list[str]) -> list[str]:
    if shutil.which("unshare"):
        return ["unshare", "-rn", *cmd]
    raise RuntimeError("Refusing to run model code without network isolation (unshare missing)")


def check_python(code: str, reference: str, cases: str, *, python: str, sdk_path: str = "", timeout: float = 30.0) -> tuple[bool, str]:
    """Run `code`, then compare `solve(*args)` against the reference on every case.

    `cases` is a Python expression giving a list of argument tuples. For quantum tasks the
    reference and candidate return a circuit and the comparison is on statevector probabilities.
    """
    reason = python_is_allowed(code)
    if reason:
        return False, reason
    harness = f"""import sys, math, random
sys.path.append({sdk_path!r})
cand, ref = {{}}, {{}}
exec(compile({code!r}, 'candidate', 'exec'), cand)
exec({reference!r}, ref)
def norm(x):
    if type(x).__name__ == 'QuantumCircuit':
        from qiskit.quantum_info import Statevector
        x.remove_final_measurements()
        return [round(float(abs(a)**2), 6) for a in Statevector(x).data]
    if isinstance(x, float): return round(x, 6)
    if isinstance(x, (list, tuple)): return [norm(v) for v in x]
    return x
n = 0
for args in {cases}:
    import copy
    got, want = norm(cand['solve'](*copy.deepcopy(args))), norm(ref['solve'](*copy.deepcopy(args)))
    assert got == want, f'solve{{args!r}} returned {{got!r}}, expected {{want!r}}'
    n += 1
assert n > 0
print('VERIFIED', n)
"""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "harness.py"
        path.write_text(harness, encoding="utf-8")
        try:
            proc = subprocess.run(
                _isolate([python, "-I", "-B", str(path)]), capture_output=True, text=True, timeout=timeout,
                cwd=tmp, env={"PATH": "/usr/bin:/bin", "HOME": tmp},
                preexec_fn=_limits if resource is not None else None, check=False,
            )
        except subprocess.TimeoutExpired:
            return False, "timeout"
    ok = proc.returncode == 0 and proc.stdout.strip().splitlines()[-1:] != [] and proc.stdout.strip().splitlines()[-1].startswith("VERIFIED")
    return ok, "" if ok else (proc.stderr.strip().splitlines() or ["no verification marker"])[-1][:300]


def check_lean(proof: str, statement: str, *, lean: str, timeout: float = 60.0) -> tuple[bool, str]:
    """Kernel-check `theorem t <statement> := by <proof>` and its axiom footprint (core Lean only)."""
    body = proof.strip("\n")
    if body.lstrip().startswith("theorem") and ":= by" in body:
        body = body.split(":= by", 1)[1].strip("\n")
    body = re.sub(r"^\s*by\b", "", body).strip("\n")
    if not body.strip():
        return False, "empty proof"
    if BANNED_LEAN.search(body):
        return False, "forbidden command or sorry in proof"
    lines = body.splitlines()
    indent = min(len(ln) - len(ln.lstrip()) for ln in lines if ln.strip())
    indented = "\n".join("  " + ln[indent:] for ln in lines)
    if any(ln and not ln.startswith("  ") for ln in indented.splitlines()):
        return False, "proof escapes the theorem block"
    source = f"theorem t {statement} := by\n{indented}\n\n#print axioms t\n"
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "T.lean"
        path.write_text(source, encoding="utf-8")
        try:
            proc = subprocess.run(_isolate([lean, str(path)]), capture_output=True, text=True, timeout=timeout, cwd=tmp, check=False)
        except subprocess.TimeoutExpired:
            return False, "timeout"
    out = proc.stdout + proc.stderr
    if proc.returncode != 0 or "sorryAx" in out:
        return False, out.replace(str(path), "T.lean").strip()[:400]
    found = re.search(r"depends on axioms: \[([^\]]*)\]", out)
    if not found and "does not depend on any axioms" not in out:
        return False, "axiom report missing"
    extra = {a.strip() for a in found.group(1).split(",")} - ALLOWED_AXIOMS if found else set()
    return (False, f"axioms not allowed: {sorted(extra)}") if extra else (True, "")


def run_sql(db_path: Path, query: str) -> list[tuple[str, ...]]:
    """Execute one SELECT on a read-only database with external access disabled."""
    import duckdb  # type: ignore[import-not-found]

    if not SQL_START.match(query) or ";" in query.strip().rstrip(";"):
        raise ValueError("only a single SELECT statement is allowed")
    con = duckdb.connect(str(db_path), read_only=True, config={"enable_external_access": "false"})
    try:
        rows = con.execute(query.strip().rstrip(";")).fetchmany(5000)
    finally:
        con.close()
    return sorted(tuple(f"{v:.6f}" if isinstance(v, float) else str(v) for v in row) for row in rows)


def check_sql(query: str, reference: str, db_path: Path) -> tuple[bool, str]:
    try:
        got = run_sql(db_path, query)
    except Exception as exc:  # any database error is a failed answer, reported back to the model
        return False, f"{type(exc).__name__}: {exc}"[:300]
    want = run_sql(db_path, reference)
    return (True, "") if got == want else (False, f"wrong result: {len(got)} rows, first {got[:2]}; expected {len(want)} rows")
