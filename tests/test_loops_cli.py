"""Tests for Maieutics-Elenchus Loop, Nightly Distillation Ratchet, PR Swarm Loop, Doctor & CLI."""

from __future__ import annotations

import json
from pathlib import Path

from agora_control.cli import main as cli_main
from agora_control.goals import load_goal_register
from agora_control.loops.maieutics_elenchus_loop import run_maieutics_elenchus_loop
from agora_control.loops.nightly_distillation_loop import (
    CandidateEvalMetrics,
    evaluate_5gate_ratchet,
    run_nightly_cycle,
    split_lesson_i4_corpus,
)
from agora_control.loops.pr_swarm_loop import (
    authorize_amcp_decision,
    parse_pr_task_contract,
    plan_pr_dispatch,
)
from agora_control.routing import RoutingTelemetry
from agora_control.second_brain.wiki_engine import ingest_page


def test_maieutics_elenchus_loop_local_self_repair_and_frontier_distill(tmp_path: Path) -> None:
    distill_path = tmp_path / "stm_distill.jsonl"
    tel = RoutingTelemetry()

    # Case 1: Local model fails Turn 1 (sorry), repairs cleanly on Turn 2
    def local_gen_repairs(_prompt: str, _trace: str, turn: int) -> str:
        if turn == 1:
            return "theorem t (n : Nat) : n + 0 = n := by sorry"
        return "theorem t (n : Nat) : n + 0 = n := by exact Nat.add_zero n"

    out1 = run_maieutics_elenchus_loop(
        prompt="Prove lean 4 theorem t (n : Nat) : n + 0 = n",
        language="lean4",
        local_generator=local_gen_repairs,
        frontier_generator=lambda p, t, k: "",
        telemetry=tel,
        distill_jsonl_path=distill_path,
    )
    assert out1.solved and out1.solved_by_tier == "local_open_weight" and out1.turns_used == 2
    assert out1.distillation_captured

    # Case 2: Local fails all 3 turns -> escalates to Frontier -> cross-family advisor approves -> captured for distill!
    out2 = run_maieutics_elenchus_loop(
        prompt="Write python pytest helper for GWAYA",
        language="python",
        local_generator=lambda _p, _t, _k: "def helper(x):\n    pass\n",
        frontier_generator=lambda _p, _t, _k: "def helper(x: int) -> int:\n    return x * 2\n",
        advisor_reviewer=lambda _p, _c, _m: (True, "Verified clean"),
        telemetry=tel,
        distill_jsonl_path=distill_path,
    )
    assert out2.solved and out2.solved_by_tier == "frontier_subscription"
    assert tel.escalations_captured_for_distill == 1
    assert tel.meets_target(0.40)


def test_nightly_5gate_ratchet_and_lesson_i4_split(tmp_path: Path) -> None:
    good = CandidateEvalMetrics(
        adapter_id="jepa-quantumlm-v2.1",
        incumbent_pass_rate=0.784,
        candidate_pass_rate=0.860,
        shuffled_control_pass_rate=0.120,
        wiki_prose_delta_abs=0.0004,
        max_p0_annihilation=3.1e-7,
        rankme=104.5,
        trap_auroc=0.91,
        gwaya_zero_stub_passed=True,
    )
    dec = evaluate_5gate_ratchet(good)
    assert dec.promoted and dec.failed_gates == ()

    bad = CandidateEvalMetrics(
        adapter_id="jepa-bad",
        incumbent_pass_rate=0.80,
        candidate_pass_rate=0.79,
        shuffled_control_pass_rate=0.75,
        wiki_prose_delta_abs=0.01,
        max_p0_annihilation=1e-3,
        rankme=5.0,
        trap_auroc=0.50,
        gwaya_zero_stub_passed=False,
    )
    dec_bad = evaluate_5gate_ratchet(bad)
    assert not dec_bad.promoted and len(dec_bad.failed_gates) == 5

    raw_jsonl = tmp_path / "stm.jsonl"
    rows = [
        {"domain": "lean4", "sub_role": "code_or_proof", "messages": [{"role": "user", "content": "q1"}, {"role": "assistant", "content": "a1"}]},
        {"domain": "rust", "sub_role": "code_or_proof", "messages": [{"role": "user", "content": "q2"}, {"role": "assistant", "content": "a2"}]},
        {"domain": "security", "sub_role": "review_dpo", "messages": [{"role": "user", "content": "cve1"}, {"role": "assistant", "content": "audit1"}]},
    ]
    raw_jsonl.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    split = split_lesson_i4_corpus(raw_jsonl, output_dir=tmp_path / "ds")
    assert split["sft_count"] == 2
    assert split["dpo_count"] == 1
    assert split["shuffled_control_count"] == 2

    wiki_root = tmp_path / "agora-wiki"
    ingest_page(wiki_root, category="concepts", title="Init", body="Seed concept.", domain="ai")
    night_res = run_nightly_cycle(
        wiki_root=wiki_root,
        distill_jsonl=raw_jsonl,
        output_dir=tmp_path / "ds2",
        free_vram_mib=5000,
        cellgemma_lock_active=True,
        dry_run=True,
    )
    assert night_res["wiki_lint_passed"] is True
    assert night_res["gpu_target"] == "rtx2070_outbound_https_relay"


def test_pr_swarm_dispatch_and_human_sovereignty(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    reg, errs = load_goal_register(repo_root / "goals" / "goals.yaml")
    assert not errs

    pr_body = """
```yaml
agora_task:
  id: AGORA-2026-0001
  goal_id: G2
  repo: xaviercallens/SocrateAI-Lean-Lib
  domain: lean4_math
  target_epistemic_tier: A
  execution_mode: cas_factory
  preferred_harness: claude
  touched_paths: ["Lean/SocrateAI/K3/Tadpole.lean"]
  auto_merge_eligible: true
```
"""
    contract = parse_pr_task_contract(pr_body)
    plan = plan_pr_dispatch(contract, goal_register=reg, worktrees_root=tmp_path / "wt")
    assert plan.accepted
    assert plan.requires_human_merge is True  # Tier A ALWAYS requires human merge
    assert "cas -w 3" in plan.command_preview

    # Protected path rejected
    bad_body = pr_body.replace("Lean/SocrateAI/K3/Tadpole.lean", "/opt/hivemind/t4/model.gguf")
    bad_plan = plan_pr_dispatch(parse_pr_task_contract(bad_body), goal_register=reg, worktrees_root=tmp_path / "wt")
    assert not bad_plan.accepted

    ok_h, _ = authorize_amcp_decision("human_researcher", "io.hivemind.amcp.dev.decision")
    ok_a, _ = authorize_amcp_decision("ai_agent", "io.hivemind.amcp.dev.decision")
    assert ok_h and not ok_a


def test_cli_end_to_end(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    # Symlink repo into tmp control root so wiki/nightly stay isolated
    (tmp_path / "repo").symlink_to(repo_root)
    assert cli_main(["--control-root", str(tmp_path), "goals"]) == 0
    assert cli_main(["--control-root", str(tmp_path), "ratchet", "--all"]) == 0
    assert cli_main(["--control-root", str(tmp_path), "route", "Prove Lean 4 theorem"]) == 0
    assert cli_main(["--control-root", str(tmp_path), "gate"]) == 2  # E5 zero subjects
    assert cli_main(["--control-root", str(tmp_path), "wiki", "ingest", "--category", "concepts", "--title", "Elenchus", "--body", "Method.", "--domain", "meta"]) == 0
    assert cli_main(["--control-root", str(tmp_path), "wiki", "lint"]) == 0
    assert cli_main(["--control-root", str(tmp_path), "wiki", "query", "Elenchus"]) == 0
    assert cli_main(["--control-root", str(tmp_path), "night", "--dry-run"]) == 0
    assert cli_main(["--control-root", str(tmp_path), "doctor"]) == 0


_T4_PR_BODY = """
```yaml
agora_task:
  id: T4-DREAM-0001
  goal_id: G5
  repo: xaviercallens/AgoraSwarmHermes
  domain: ml_training
  target_epistemic_tier: B
  execution_mode: single_harness
  preferred_harness: auto
  touched_paths: ["src/agora_control/loops/t4_gpu_execution.py"]
  auto_merge_eligible: false
```
"""


def test_pr_dispatch_previews_only_real_commands(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    reg, errs = load_goal_register(repo_root / "goals" / "goals.yaml")
    assert not errs

    plan = plan_pr_dispatch(parse_pr_task_contract(_T4_PR_BODY), goal_register=reg, worktrees_root=tmp_path / "wt")
    assert plan.accepted
    assert plan.command_preview.startswith("hermes  # worktree: ")
    assert "agora-ctl loop run" not in plan.command_preview
    assert plan.requires_human_merge is True  # auto_merge_eligible: false

    claude_body = _T4_PR_BODY.replace("preferred_harness: auto", "preferred_harness: claude")
    assert plan_pr_dispatch(parse_pr_task_contract(claude_body), goal_register=reg, worktrees_root=tmp_path / "wt").command_preview.startswith("claude ")

    bogus_body = _T4_PR_BODY.replace("preferred_harness: auto", "preferred_harness: rm -rf")
    bogus = plan_pr_dispatch(parse_pr_task_contract(bogus_body), goal_register=reg, worktrees_root=tmp_path / "wt")
    assert not bogus.accepted and bogus.command_preview == ""

    research_body = _T4_PR_BODY.replace("execution_mode: single_harness", "execution_mode: xdeer_research")
    research = plan_pr_dispatch(parse_pr_task_contract(research_body), goal_register=reg, worktrees_root=tmp_path / "wt")
    assert not research.accepted
    assert "agora-wiki/raw" in research.reason


def test_cli_loop_plan(tmp_path: Path, capsys) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    (tmp_path / "repo").symlink_to(repo_root)
    body = tmp_path / "pr.md"
    body.write_text(_T4_PR_BODY, encoding="utf-8")
    base = ["--control-root", str(tmp_path), "loop", "plan", "--pr-body", str(body)]

    assert cli_main(base) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["plan"]["accepted"] is True
    assert out["plan"]["worktree_dir"].startswith(str(tmp_path / "worktrees"))

    body.write_text(_T4_PR_BODY.replace("goal_id: G5", "goal_id: G99"), encoding="utf-8")
    assert cli_main(base) == 1
    capsys.readouterr()

    body.write_text("no contract here", encoding="utf-8")
    assert cli_main(base) == 2
    capsys.readouterr()
    assert cli_main(["--control-root", str(tmp_path), "loop", "plan", "--pr-body", str(tmp_path / "missing.md")]) == 2


def test_dream_promotion_policy_is_modest_but_still_needs_a_real_gain() -> None:
    from agora_control.loops.daily_posttrain_engine import DREAM_PROMOTION_POLICY
    from agora_control.loops.nightly_distillation_loop import CandidateEvalMetrics, evaluate_5gate_ratchet

    def m(cand: float, inc: float, shuf: float, auroc: float) -> CandidateEvalMetrics:
        return CandidateEvalMetrics(adapter_id="a", incumbent_pass_rate=inc, candidate_pass_rate=cand, shuffled_control_pass_rate=shuf, wiki_prose_delta_abs=0.0,
                                    max_p0_annihilation=0.0, rankme=50.0, trap_auroc=auroc, gwaya_zero_stub_passed=True)
    assert evaluate_5gate_ratchet(m(0.76, 0.76, 0.73, 0.62), **DREAM_PROMOTION_POLICY).promoted  # tie with the incumbent, 3 points over shuffled, AUROC 0.62
    night = evaluate_5gate_ratchet(m(0.7240, 0.7634, 0.7251, 0.5639), **DREAM_PROMOTION_POLICY)  # gwaya, night of 29 Dec 2026
    assert not night.promoted and len(night.failed_gates) == 3
    assert not evaluate_5gate_ratchet(m(0.76, 0.76, 0.73, 0.62)).promoted  # the strict defaults are unchanged for other callers
