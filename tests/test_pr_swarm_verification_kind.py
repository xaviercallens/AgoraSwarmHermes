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
    legacy = {key: value for key, value in asdict(contract).items() if key not in ("verification_kind", "task_type", "review_dir")}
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


# ---------------------------------------------------------------- wrong types raise ValueError (D12, lot B)

import dataclasses  # noqa: E402

from agora_control.goals import load_goal_register  # noqa: E402
from agora_control.loops.pr_swarm_loop import plan_pr_dispatch  # noqa: E402

_ROOT = Path(__file__).resolve().parents[1]


def _register():
    register, errors = load_goal_register(_ROOT / "goals" / "goals.yaml")
    assert not errors
    return register


@pytest.mark.parametrize("bad_body", [None, 5, b"agora_task:\n  id: T1\n", ["agora_task"], {"agora_task": {}}])
def test_a_body_that_is_not_a_string_is_a_value_error(bad_body):
    with pytest.raises(ValueError, match="PR body must be a string"):
        parse_pr_task_contract(bad_body)


@pytest.mark.parametrize("value", ["", "a string", "5", "[1, 2]", "true"])
def test_an_agora_task_that_is_not_a_mapping_is_a_value_error(value):
    with pytest.raises(ValueError, match="must be a mapping"):
        parse_pr_task_contract(f"```yaml\nagora_task: {value}\n```\n")


@pytest.mark.parametrize("value", ["docs/a.md", "5", "~", "", "{a: b}", "true"])
def test_touched_paths_must_be_a_list(value):
    # A bare string used to be read one character at a time: "docs/a.md" became ("d", "o", "c", ...).
    with pytest.raises(ValueError, match="touched_paths must be a list"):
        parse_pr_task_contract(body(f"  touched_paths: {value}\n"))


def test_touched_paths_as_a_list_or_absent_is_unchanged():  # control
    assert parse_pr_task_contract(body("  touched_paths: []\n")).touched_paths == ()
    assert parse_pr_task_contract(body("  touched_paths: [docs/a.md, 5]\n")).touched_paths == ("docs/a.md", "5")
    assert parse_pr_task_contract(body()).touched_paths == ()


@pytest.mark.parametrize("contract", [None, "T1", {"task_id": "T1"}, ("T1",)])
def test_dispatch_refuses_a_contract_that_is_not_one(contract, tmp_path):
    with pytest.raises(ValueError, match="PRTaskContract"):
        plan_pr_dispatch(contract, goal_register=_register(), worktrees_root=tmp_path)


@pytest.mark.parametrize("register", [None, {}, "G6", object()])
def test_dispatch_refuses_a_register_that_is_not_one(register, tmp_path):
    with pytest.raises(ValueError, match="GoalRegister"):
        plan_pr_dispatch(parse_pr_task_contract(body()), goal_register=register, worktrees_root=tmp_path)


@pytest.mark.parametrize("root", ["", " ", "\n", "a\x00b"])
def test_dispatch_refuses_an_empty_blank_or_nul_root(root):
    """R3: an empty root would be read as the current directory."""
    with pytest.raises(ValueError, match="worktrees_root"):
        plan_pr_dispatch(parse_pr_task_contract(body()), goal_register=_register(), worktrees_root=root)


@pytest.mark.parametrize("root", [None, 5, b"wt", ["wt"], object()])
def test_dispatch_refuses_a_root_that_is_not_a_path(root):
    with pytest.raises(ValueError, match="worktrees_root"):
        plan_pr_dispatch(parse_pr_task_contract(body()), goal_register=_register(), worktrees_root=root)


@pytest.mark.parametrize(
    "changes",
    [{"touched_paths": "docs/a.md"}, {"touched_paths": (5,)}, {"touched_paths": None}, {"task_id": None}, {"repo": 5}, {"goal_id": None}],
)
def test_dispatch_refuses_a_hand_built_contract_with_wrong_field_types(changes, tmp_path):
    contract = dataclasses.replace(parse_pr_task_contract(body()), **changes)
    with pytest.raises(ValueError, match="contract"):
        plan_pr_dispatch(contract, goal_register=_register(), worktrees_root=tmp_path)


def test_dispatch_accepts_a_str_root_and_a_list_of_touched_paths(tmp_path):  # control
    register = _register()
    goal = next(iter(register.goals)).goal_id
    contract = dataclasses.replace(parse_pr_task_contract(body()), goal_id=goal, touched_paths=["docs/a.md"])
    plan = plan_pr_dispatch(contract, goal_register=register, worktrees_root=str(tmp_path))
    assert plan.accepted and plan.worktree_dir == tmp_path / "hermes" / "owner__repo" / "T1"
