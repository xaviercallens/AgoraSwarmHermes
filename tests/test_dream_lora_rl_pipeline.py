"""Unit tests for 4-stage (10->20->30->40%) ramp, JEPA-X->GWAYA->Gwen cascade, Redis recording, and Dream LoRA/RL."""

from __future__ import annotations

from pathlib import Path
import pytest

from agora_control.cli import main as cli_main
from agora_control.loops.dream_lora_rl_pipeline import (
    compute_grpo_group_advantages,
    compute_verifier_rl_reward,
    consolidate_dream_and_prepare_training,
    run_openweight_cascade_scenario,
    verify_p0_nullspace_lora_and_grpo_step,
)
from agora_control.loops.socrate_hermes_eval_loop import (
    SocrateHermesRampScheduler,
    select_openweight_cascade_chain,
)


class _MockRedis:
    def __init__(self) -> None:
        self.entries: list[tuple[str, object]] = []

    def ping(self) -> bool:
        return True

    def xadd_turn(self, stream_key: str, turn: object, *, maxlen: int = 10000) -> str:
        idx = len(self.entries) + 1
        self.entries.append((stream_key, turn))
        return f"1700000000-{idx}"


def test_four_stage_10_20_30_40_ramp_and_cascade_order() -> None:
    sched = SocrateHermesRampScheduler(stage="stage1_10pct", four_stage_mode=True)
    expected_pcts = [("stage1_10pct", 10), ("stage2_20pct", 20), ("stage3_30pct", 30), ("stage4_40pct", 40)]

    for stage_name, pct in expected_pcts:
        assert sched.stage == stage_name
        assert sched.target_pct == pct
        count = sum(1 for i in range(100) if sched.select_generator_tier(i) == "local_t4_openweight")
        assert count == pct
        assert sched.select_generator_tier(-1) == "frontier_carbon"
        if pct < 40:
            sched.evaluate_stage_transition(verified_pass_rate=0.80, sample_size=4)

    # Regression < 0.50 steps down one 10% rung (40% -> 30%), not all the way to 0%
    assert sched.evaluate_stage_transition(verified_pass_rate=0.40, sample_size=4) == "stage3_30pct"
    # Small sample < 3 holds steady
    assert sched.evaluate_stage_transition(verified_pass_rate=0.95, sample_size=2) == "stage3_30pct"

    chain = select_openweight_cascade_chain("rust")
    assert [c["family"] for c in chain] == ["jepa_x", "gwaya", "gwen"]
    assert chain[0]["model"] == "hivemind-jepa-rustlm:v2"
    assert chain[2]["role"] == "openweight_last_resort"


def test_gwen_last_resort_cascade_redis_recording_and_dream_consolidation(tmp_path: Path) -> None:
    mock_redis = _MockRedis()

    # Scenario A: JEPA-X fails gate (-1.0), GWAYA fails oracle (-0.5), Gwen last resort succeeds (+1.0, Tier B)
    def gen_jepa(_p: str, _d: str, _t: int) -> tuple[str, float, str]:
        return "def f(x):\n    pass", 0.1, "jepa-leanlm-v2"

    def gen_gwaya(_p: str, diag: str, _t: int) -> tuple[str, float, str]:
        assert "jepa_x" in diag
        return "def f(x):\n    return x - 1", 0.2, "gwaya-3b"

    def gen_gwen(_p: str, diag: str, _t: int) -> tuple[str, float, str]:
        assert "gwaya" in diag
        return "def f(x):\n    return x + 1", 0.3, "gwen-7b-last-resort"

    def oracle_fn(code: str) -> tuple[bool, bool, str, str]:
        if "pass" in code:
            return False, False, "X", "GWAYA_AST_ZERO_STUB"
        if "x - 1" in code:
            return True, False, "X", "AssertionError: expected x + 1"
        return True, True, "B", "Exact + negative control PASS"

    res_a = run_openweight_cascade_scenario(
        scenario_id="S_CASCADE_GWEN",
        repo_name="test-repo",
        domain="physics",
        difficulty="moyen",
        ramp_stage_pct=40,
        prompt="Implement f(x) = x + 1",
        generators={"jepa_x": gen_jepa, "gwaya": gen_gwaya, "gwen": gen_gwen},
        oracle_fn=oracle_fn,
        redis_client=mock_redis,  # type: ignore[arg-type]
    )
    assert res_a.solved is True
    assert res_a.openweight_solved is True
    assert res_a.winning_family == "gwen"
    assert [a.rl_reward for a in res_a.attempts] == [-1.0, -0.5, 1.0]
    assert len(res_a.redis_entry_ids) == 5  # 1 user + 3 assistant attempts + 1 RL trace

    # Scenario B: Turn-1 JEPA-X immediate Tier-A win (tests counterfactual negative synthesis for GRPO)
    res_b = run_openweight_cascade_scenario(
        scenario_id="S_TURN1_JEPA",
        repo_name="lean-repo",
        domain="lean4",
        difficulty="simple",
        ramp_stage_pct=10,
        prompt="Prove rfl",
        generators={"jepa_x": lambda _p, _d, _t: ("theorem t : 1 = 1 := rfl", 0.05, "jepa-leanlm-v2")},
        oracle_fn=lambda _c: (True, True, "A", "Tier A verified"),
        redis_client=mock_redis,  # type: ignore[arg-type]
    )
    assert res_b.winning_family == "jepa_x"

    # Consolidate Dream + LoRA + GRPO + DPO datasets
    wiki_root = tmp_path / "agora-wiki"
    dream_dir = tmp_path / "dream_out"
    manifest = consolidate_dream_and_prepare_training([res_a, res_b], wiki_root=wiki_root, dream_output_dir=dream_dir)

    assert manifest["wiki_lint_passed"] is True
    assert manifest["wiki_pages_ingested"] == 2
    assert manifest["dataset_counts"]["lora_sft_jepa_x"] == 2
    assert manifest["dataset_counts"]["lora_sft_gwaya"] >= 1
    assert manifest["dataset_counts"]["lora_sft_gwen"] == 1
    assert manifest["dataset_counts"]["rl_grpo_groups"] == 2
    assert manifest["dataset_counts"]["rl_dpo_pairs"] == 2
    assert manifest["p0_nullspace_and_grpo_verification"]["p0_orthogonality_verified"] is True

    # Edge helpers + CLI `dream-verify`
    assert compute_verifier_rl_reward(elenchus_passed=True, oracle_passed=True, epistemic_tier="C") == 0.2
    assert compute_grpo_group_advantages([]) == []
    assert compute_grpo_group_advantages([1.0, 1.0]) == [0.0, 0.0]
    p0 = verify_p0_nullspace_lora_and_grpo_step()
    assert p0["leakage_frobenius_after_p0"] < 1e-12
    assert cli_main(["dream-verify"]) == 0
