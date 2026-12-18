"""Oracle safety and task-bank invariants (no GPU, Lean or Qiskit needed)."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agora_control.verified import oracles
from agora_control.verified import verify as verify_module
from agora_control.verified.oracles import (
    BANNED_LEAN,
    check_lean,
    check_python,
    check_sql,
    extract_code,
    python_is_allowed,
)
from agora_control.verified.tasks import Task, build_tasks
from agora_control.verified.verify import Toolchain, selfcheck


def test_task_families_never_cross_the_split() -> None:
    tasks = build_tasks()
    train = {t.family for t in tasks if t.split == "train"}
    test = {t.family for t in tasks if t.split == "test"}
    assert train and test and train.isdisjoint(test)
    assert len({t.task_id for t in tasks}) == len(tasks)


def test_dangerous_model_code_is_refused() -> None:
    for code in ("import os", "from subprocess import run", "open('x')", "().__class__", "eval('1')"):
        assert python_is_allowed(code), code
    assert python_is_allowed("import math\ndef solve(x): return math.floor(x)") is None


def test_lean_cheats_are_refused_before_compilation() -> None:
    for proof in ("sorry", "#eval 1", "run_cmd pure ()", "native_decide", "exact IO.println 1"):
        assert BANNED_LEAN.search(proof), proof
    assert check_lean("sorry", ": True", lean="/nonexistent")[0] is False


def test_extract_code_takes_the_last_block() -> None:
    assert extract_code("a\n```python\nx=1\n```\nb\n```python\nx=2\n```") == "x=2"


@pytest.fixture
def no_netns(monkeypatch: pytest.MonkeyPatch) -> None:
    """CI runners cannot always create a network namespace; only trusted test code runs here."""
    monkeypatch.setattr(oracles, "_isolate", lambda cmd: cmd)


def test_python_oracle_accepts_right_and_refuses_wrong(no_netns: None) -> None:
    ref, cases = "def solve(n): return n + 1", "[(1,), (2,)]"
    assert check_python("def solve(n): return 1 + n", ref, cases, python=sys.executable) == (True, "")
    ok, why = check_python("def solve(n): return n", ref, cases, python=sys.executable)
    assert not ok and "expected" in why
    assert check_python("import os", ref, cases, python=sys.executable)[0] is False
    # no case run means no verification
    assert check_python("def solve(n): return n + 1", ref, "[]", python=sys.executable)[0] is False


def test_isolation_is_mandatory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(oracles.shutil, "which", lambda _name: None)
    with pytest.raises(RuntimeError, match="isolation"):
        oracles._isolate(["true"])


@pytest.mark.parametrize(
    ("returncode", "stdout", "accepted"),
    [
        (0, "'t' does not depend on any axioms", True),
        (0, "'t' depends on axioms: [propext]", True),
        (0, "'t' depends on axioms: [sorryAx]", False),
        (0, "'t' depends on axioms: [evil]", False),
        (0, "", False),
        (1, "error: nope", False),
    ],
)
def test_lean_verdict_needs_a_clean_axiom_report(
    monkeypatch: pytest.MonkeyPatch, no_netns: None, returncode: int, stdout: str, accepted: bool
) -> None:
    monkeypatch.setattr(
        oracles.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=returncode, stdout=stdout, stderr="")
    )
    assert check_lean("omega", "(n : Nat) : n = n", lean="lean")[0] is accepted


def test_sql_oracle_is_read_only_and_compares_results(tmp_path: Path) -> None:
    duckdb = pytest.importorskip("duckdb")
    db = tmp_path / "t.duckdb"
    con = duckdb.connect(str(db))
    con.execute("create table e(wave int)")
    con.execute("insert into e values (1), (2), (2)")
    con.close()
    reference = "select count(*) from e where wave=2"
    assert check_sql("select count(wave) from e where wave = 2;", reference, db) == (True, "")
    assert check_sql("select 1", reference, db)[0] is False
    for attack in ("delete from e", "select 1; drop table e", "select * from read_csv('/etc/passwd')"):
        assert check_sql(attack, reference, db)[0] is False, attack


def test_selfcheck_reports_broken_oracles_and_empty_banks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tools = Toolchain(python=sys.executable, sdk_path="", lean="lean", aurelia_db=tmp_path / "none")
    assert selfcheck([], tools)
    task = Task("a-1", "a", "code", "test", "p", "python", {"reference": "def solve(n): return n", "cases": "[(1,)]"})
    monkeypatch.setattr(oracles, "_isolate", lambda cmd: cmd)
    assert selfcheck([task], tools) == []
    monkeypatch.setattr(verify_module, "verify", lambda *a: (True, ""))
    assert selfcheck([task], tools) == [("a-1", "wrong answer accepted")]
    lean_task = Task("l-1", "l", "lean", "test", "p", "lean", {"statement": ": True", "reference": "trivial"})
    assert verify_module.reference_answer(lean_task) == "trivial"


def test_dispatch_routes_each_kind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tools = Toolchain(python="py", sdk_path="", lean="lean", aurelia_db=tmp_path / "db")
    seen: list[str] = []
    for name in ("check_python", "check_lean", "check_sql"):
        monkeypatch.setattr(verify_module, name, lambda *a, _n=name, **k: (seen.append(_n), (True, ""))[1])
    for kind in ("python", "lean", "sql"):
        task = Task("x", "x", "d", "test", "p", kind, {"reference": "r", "cases": "[]", "statement": "s"})
        assert verify_module.verify(task, "code", tools) == (True, "")
    assert seen == ["check_python", "check_lean", "check_sql"]


def test_python_is_refused_on_syntax_errors_and_subprocess_timeouts(monkeypatch: pytest.MonkeyPatch, no_netns: None) -> None:
    assert "syntax" in str(python_is_allowed("def ("))
    assert python_is_allowed("from typing import List") is None

    def _timeout(*a: object, **k: object) -> None:
        raise oracles.subprocess.TimeoutExpired("x", 1)

    monkeypatch.setattr(oracles.subprocess, "run", _timeout)
    assert check_python("def solve(): return 1", "def solve(): return 1", "[()]", python=sys.executable) == (False, "timeout")
    assert check_lean("omega", ": True", lean="lean") == (False, "timeout")


def test_lean_proof_text_is_normalised_and_confined(monkeypatch: pytest.MonkeyPatch, no_netns: None) -> None:
    sources: list[str] = []

    def _run(cmd: list[str], **k: object) -> SimpleNamespace:
        sources.append(Path(cmd[-1]).read_text(encoding="utf-8"))
        return SimpleNamespace(returncode=0, stdout="'t' does not depend on any axioms", stderr="")

    monkeypatch.setattr(oracles.subprocess, "run", _run)
    assert check_lean("theorem t : True := by\n    trivial", ": True", lean="lean")[0]
    assert "\n  trivial\n" in sources[-1]
    assert check_lean("by\n", ": True", lean="lean") == (False, "empty proof")
    assert check_lean("isolate", ": True", lean="lean")[0]


def test_isolation_uses_a_network_namespace(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(oracles.shutil, "which", lambda _name: "/usr/bin/unshare")
    assert oracles._isolate(["x"]) == ["unshare", "-rn", "x"]


def test_selfcheck_reports_a_refused_reference(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    tools = Toolchain(python=sys.executable, sdk_path="", lean="lean", aurelia_db=tmp_path / "none")
    task = Task("a-1", "a", "code", "test", "p", "python", {"reference": "r", "cases": "[]"})
    monkeypatch.setattr(verify_module, "verify", lambda *a: (False, "boom"))
    assert selfcheck([task], tools) == [("a-1", "reference refused: boom")]
