"""The optional `verification_kind` of the `agora_task` contract: validated when present, unchanged when absent."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import pytest

from agora_control.cli import main as cli_main
from agora_control.loops.pr_swarm_loop import parse_pr_task_contract
from agora_control.routing import VERIFICATION_LEVELS

BASE = "agora_task:\n  id: T1\n  goal_id: G6\n  repo: owner/repo\n"


def body(extra: str = "") -> str:
    return f"```yaml\n{BASE}{extra}```\n"


def test_absent_field_changes_nothing():
    contract = parse_pr_task_contract(body())
    assert contract.verification_kind is None
    legacy = {key: value for key, value in asdict(contract).items() if key != "verification_kind"}
    assert legacy == {
        "task_id": "T1", "goal_id": "G6", "repo": "owner/repo", "domain": "general_code",
        "target_epistemic_tier": "X", "execution_mode": "single_harness", "preferred_harness": "auto",
        "touched_paths": (), "auto_merge_eligible": False,
    }


@pytest.mark.parametrize("kind", sorted(VERIFICATION_LEVELS))
def test_every_known_kind_is_accepted(kind):
    assert parse_pr_task_contract(body(f"  verification_kind: {kind}\n")).verification_kind == kind


@pytest.mark.parametrize(
    "value",
    ["vote", "Exact", "'exact '", "''", "null", "~", "1", "true", "[exact]", "{exact: 1}", "[]", "[[1]]"],
)
def test_unknown_or_malformed_kind_is_refused(value):
    with pytest.raises(ValueError, match="verification_kind"):
        parse_pr_task_contract(body(f"  verification_kind: {value}\n"))


def test_empty_value_is_refused_not_ignored():
    with pytest.raises(ValueError, match="verification_kind"):
        parse_pr_task_contract(body("  verification_kind:\n"))


def test_the_field_is_not_mandatory_and_other_fields_still_parse():
    contract = parse_pr_task_contract(body("  verification_kind: review\n  touched_paths: [docs/a.md]\n"))
    assert (contract.verification_kind, contract.touched_paths) == ("review", ("docs/a.md",))


def test_loop_plan_command_reports_the_kind_and_refuses_a_bad_one(tmp_path: Path, capsys):
    good = tmp_path / "good.md"
    good.write_text(body("  verification_kind: exact\n"), encoding="utf-8")
    cli_main(["loop", "plan", "--pr-body", str(good), "--worktrees-root", str(tmp_path / "wt")])
    assert json.loads(capsys.readouterr().out)["contract"]["verification_kind"] == "exact"
    bad = tmp_path / "bad.md"
    bad.write_text(body("  verification_kind: vote\n"), encoding="utf-8")
    code = cli_main(["loop", "plan", "--pr-body", str(bad), "--worktrees-root", str(tmp_path / "wt")])
    assert code == 2 and "verification_kind" in json.loads(capsys.readouterr().out)["reason"]
