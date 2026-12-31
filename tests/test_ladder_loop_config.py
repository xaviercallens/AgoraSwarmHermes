"""Goal G6 and loop L-LADDER-01 are well formed and consistent with each other."""

from pathlib import Path

import yaml

from agora_control.goals import load_goal_register

ROOT = Path(__file__).resolve().parents[1]
LOOP = ROOT / "configs" / "loops" / "verification_ladder_loop.yaml"


def _loop() -> dict:
    return yaml.safe_load(LOOP.read_text(encoding="utf-8"))


def test_goal_g6_is_registered_without_errors():
    register, errors = load_goal_register(ROOT / "goals" / "goals.yaml")
    assert errors == []
    goal = register.get("G6")
    assert goal is not None
    assert goal.status == "active"
    assert goal.budget_ceiling_usd == 0.0
    assert "fewer than 2 of 5" in goal.kill_criterion


def test_loop_points_to_an_existing_goal():
    register, _ = load_goal_register(ROOT / "goals" / "goals.yaml")
    loop = _loop()
    assert loop["loop_id"] == "L-LADDER-01"
    assert register.get(loop["goal_id"]) is not None
    assert register.get("G99") is None  # control: an unknown goal is not found


def test_loop_keeps_producer_and_verifier_in_different_families():
    actors = _loop()["actors"]
    assert actors["producer_rigour"]["family"] != actors["verifier_cross_family"]["family"]
    assert actors["producer_volume"]["family"] != actors["verifier_of_volume"]["family"]
    assert actors["final_decision"]["family"] == "human"


def test_loop_caps_pending_reviews_and_every_step_is_complete():
    loop = _loop()
    assert loop["limits"]["max_pending_review_lots_per_repo"] == 2
    ids = [step["id"] for step in loop["steps"]]
    assert len(ids) == len(set(ids)) == 8
    for step in loop["steps"]:
        assert step["actor"] and step["do"]
    assert len(loop["stop_criteria"]) >= 4
    packages = [wp for lot in loop["lots"] for wp in lot["work_packages"]]
    assert packages == [f"WP{i}" for i in range(1, 12)]
