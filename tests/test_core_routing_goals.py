"""Tests for config, path firewall, scrubber, goal register, and 40/60 neuro-symbolic router."""

from __future__ import annotations

from pathlib import Path
import pytest

from agora_control.config import AgoraPaths, is_protected_path
from agora_control.goals import load_goal_register, validate_goal_register
from agora_control.routing import RoutingTelemetry, pick_cross_family_advisor, route_task
from agora_control.scrubber import scan_secrets, scrub_text


def test_path_firewall_blocks_protected_markers() -> None:
    blocked, reason = is_protected_path("/opt/hivemind/t4/model.gguf")
    assert blocked and "R-82" in reason

    blocked_settings, _ = is_protected_path("/home/u/.claude/settings.json")
    assert blocked_settings

    blocked_raw, _ = is_protected_path("/mnt/data/agora-wiki/raw/paper.pdf")
    assert blocked_raw

    blocked_manifest, _ = is_protected_path("corpus/manifest.json")
    assert blocked_manifest
    allowed_append, _ = is_protected_path("corpus/manifest.json", allow_manifest_append=True)
    assert not allowed_append

    ok, _ = is_protected_path("/mnt/disks/disk-socrateai-local-1/agora_control/wiki/index.md")
    assert not ok


def test_agora_paths_resolve_explicit(tmp_path: Path) -> None:
    p = AgoraPaths.resolve(control_root=tmp_path)
    assert p.repo_root == tmp_path.resolve() / "repo"
    assert p.wiki_root == tmp_path.resolve() / "agora-wiki"


def test_scrubber_redacts_secrets_emails_and_paths() -> None:
    fake_hm = "hm-" + "a" * 28
    fake_gh = "ghp_" + "b" * 30
    text = f"Token {fake_hm} and {fake_gh} by alice@example.com in /home/alice/repo and /Users/alice/dev"
    hits = scan_secrets(text)
    assert "hivemind_key" in hits and "github_pat" in hits

    rep = scrub_text(text)
    assert rep.has_secrets
    assert fake_hm not in rep.scrubbed_text
    assert fake_gh not in rep.scrubbed_text
    assert "alice@example.com" not in rep.scrubbed_text
    assert "/home/[USER]" in rep.scrubbed_text
    assert "/Users/[USER]" in rep.scrubbed_text
    assert rep.pii_hits >= 3


def test_goal_register_file_valid() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    reg, errs = load_goal_register(repo_root / "goals" / "goals.yaml")
    assert errs == []
    assert len(reg.goals) == 7
    assert reg.get("G6") is not None
    assert reg.get("G1") is not None
    assert reg.get("UNKNOWN") is None


def test_goal_register_rejects_missing_kill_criterion_and_overbudget() -> None:
    bad = {
        "owner": "x",
        "budget_ceiling_usd_monthly": 200.0,
        "vram_guard_free_mib": 2000,
        "goals": [
            {
                "id": "G1",
                "title": "Bad",
                "status": "unknown",
                "epistemic_tier_target": "Z",
                "metric": "m",
                "target_value": 1.0,
                "kill_criterion": "",
                "budget_ceiling_usd": 250.0,
            }
        ],
    }
    _reg, errs = validate_goal_register(bad)
    assert any("150.0" in e for e in errs)
    assert any("4300" in e for e in errs)
    assert any("kill_criterion" in e for e in errs)
    assert any("invalid epistemic_tier_target" in e for e in errs)
    assert any("invalid status" in e for e in errs)
    assert any("exceeds monthly cap" in e for e in errs)


def test_routing_40_60_lesson_i4_and_cross_family_advisor() -> None:
    tel = RoutingTelemetry()
    d_lean = route_task("Prove theorem add_comm in lean 4 with omega", telemetry=tel)
    assert d_lean.execution_tier == "local_open_weight"
    assert d_lean.adapter_id == "lean4_prover_p0"

    # Lesson I4 split: security patch vs security CVE review
    d_patch = route_task("Patch CWE-787 buffer overflow and fix with asan", telemetry=tel)
    assert d_patch.adapter_id == "seclm_asan_patcher_p0"
    d_rev = route_task("Perform CVE security review and triage on CryptoShield", telemetry=tel)
    assert d_rev.adapter_id == "seclm_reviewer_p0"

    # Multi-domain triggers sparse_topk_tsvm
    d_multi = route_task("Verify rusty-SUNDIALS CVODE ODE in rust verus and lean 4 theorem", telemetry=tel)
    assert d_multi.fusion_mode == "sparse_topk_tsvm"

    # High epistemic risk -> Frontier with Producer != Verifier
    d_high = route_task("Formulate novel K3 dark matter conjecture", epistemic_risk="high", telemetry=tel, prefer_frontier_family="anthropic")
    assert d_high.execution_tier == "frontier_subscription"
    assert d_high.producer_family == "anthropic"
    assert d_high.verifier_family == "google"
    assert d_high.verifier_advisor_model == "gemini-ultra"

    vf, vm = pick_cross_family_advisor("google")
    assert vf == "anthropic" and vm == "claude-ultra"

    assert tel.total_calls == 5
    assert tel.local_ratio == pytest.approx(0.80)
    assert tel.meets_target(0.40)
