"""The comparator runner without Lean: its own controls, the edits it makes, and its refusal to pass when a tool is missing."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("amcp_comparator", ROOT / "comparator" / "run_comparator.py")
assert _spec is not None and _spec.loader is not None
runner = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner)


def test_each_case_is_told_apart_from_the_others_and_from_a_failed_build(capsys: pytest.CaptureFixture[str]) -> None:
    assert runner.main(["--self-test"]) == 0
    assert "wrong: none" in capsys.readouterr().out


def test_the_altered_copies_differ_from_the_statements_by_one_edit(tmp_path: Path) -> None:
    runner.prepare(tmp_path / "lean4")
    original = (ROOT / "comparator" / "AmcpChallenge.lean").read_text(encoding="utf-8")
    for name, (edit, axioms, _, _) in runner.CASES.items():
        copy = (tmp_path / "lean4" / f"Challenge_{name}.lean").read_text(encoding="utf-8")
        assert (copy != original) == (edit is not None)
        assert json.loads((tmp_path / "lean4" / f"{name}.json").read_text())["permitted_axioms"] == axioms
    assert (ROOT / "lean4" / "lean-toolchain").read_text().strip() != runner.TOOLCHAIN  # lean4/ itself is not touched


def test_a_missing_tool_is_not_run_and_never_a_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner.shutil, "which", lambda tool: None)
    assert runner.main([]) == 2
