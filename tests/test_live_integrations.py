"""Live integration tests against running local loopback services (0 MiB GPU touch, read-only / ephemeral cleanup)."""

from __future__ import annotations

from pathlib import Path
import shutil
import pytest

from agora_control.cli import main as cli_main
from agora_control.integrations.amcp_kafka_bridge import check_kafka_broker_ready
from agora_control.integrations.jepa_leanlm_client import JepaLeanLMClient
from agora_control.integrations.lean4_oracle import verify_lean_file
from agora_control.integrations.redis_stm_collector import NormalizedTurn, RedisCliClient
from agora_control.loops.maieutics_elenchus_loop import run_maieutics_elenchus_loop
from agora_control.second_brain.mcp_server import dispatch_tool
from agora_control.second_brain.wiki_engine import ingest_page, lint_wiki


@pytest.mark.skipif(shutil.which("lean") is None, reason="lean binary not installed")
def test_live_lean4_kernel_verifies_agora_control_spec_tier_a() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    spec = repo_root / "lean4" / "AgoraControlSpec.lean"
    res = verify_lean_file(spec)
    assert res.status == "pass"
    assert res.exit_code == 0
    assert res.epistemic_tier == "A"
    assert len(res.theorems_checked) >= 7
    assert "sorryAx" not in res.axioms_used

    # Via MCP tool too
    mcp_res = dispatch_tool("brain_lean_verify", {"file": str(spec)})
    assert mcp_res["epistemic_tier"] == "A"


@pytest.mark.skipif(shutil.which("lean") is None, reason="lean binary not installed")
def test_live_lean4_kernel_rejects_bad_proof(tmp_path: Path) -> None:
    bad = tmp_path / "bad_proof.lean"
    bad.write_text("theorem false_claim : (1 : Nat) = 2 := by rfl\n", encoding="utf-8")
    res = verify_lean_file(bad)
    assert res.status == "fail"
    assert res.exit_code == 1
    assert res.epistemic_tier == "X"


def test_live_jepa_leanlm_8094_and_cpu_embed_8096_zero_vram() -> None:
    client = JepaLeanLMClient()
    try:
        health = client.v2_health()
    except Exception:
        pytest.skip("hivemind-jepa-leanlm.service (:8094) not running")

    assert health["status"] == "ok"
    assert health["d_model"] == 1536
    assert health["v2_bank_loaded"] is True

    ret = client.retrieve_premises("theorem tadpole_conservation (flux n : Nat) (h : flux + n = 24)", top_k=3)
    assert isinstance(ret, dict)

    trap = client.score_trap(
        "theorem dyadic_shell_flux_telescope (f0 f1 f2 : Nat) : f0 + f1 = f1 + f0",
        ":= by omega",
    )
    assert isinstance(trap, dict)

    embs = client.embed_cpu_1536(["theorem add_comm_nat (a b : Nat) : a + b = b + a"])
    assert len(embs) == 1
    assert len(embs[0]) == 1536


def test_live_ollama_tags_and_kafka_amcp_readiness() -> None:
    client = JepaLeanLMClient()
    try:
        models = client.list_ollama_models()
    except Exception:
        pytest.skip("ollama.service (:11434) not running")
    assert len(models) >= 1

    if check_kafka_broker_ready():
        assert check_kafka_broker_ready("127.0.0.1", 9092) is True


def test_live_redis_ephemeral_stream_roundtrip() -> None:
    rc = RedisCliClient(host="127.0.0.1", port=6379)
    if not rc.ping():
        pytest.skip("redis-server (:6379) not running")

    ks = rc.keyspace_summary()
    assert "keyspace" in ks

    test_stream = "agora:test:ephemeral_integration_stream"
    try:
        turn = NormalizedTurn(
            harness="agora_test",
            session_id="int-01",
            role="user",
            content="integration smoke test",
            secret_hits=(),
        )
        entry_id = rc.xadd_turn(test_stream, turn)
        assert "-" in entry_id
        assert rc.xlen(test_stream) >= 1
    finally:
        rc.delete_key(test_stream)


@pytest.mark.skipif(shutil.which("lean") is None, reason="lean binary not installed")
def test_e2e_loop_real_lean4_kernel_and_wiki_compilation(tmp_path: Path) -> None:
    """Full vertical integration: Maieutics-Elenchus loop -> real Lean 4 kernel -> Wiki Tier A page -> Lint."""
    distill_jsonl = tmp_path / "distill.jsonl"

    def local_gen(_p: str, _trace: str, turn: int) -> str:
        if turn == 1:
            return "theorem e2e_add_zero (n : Nat) : n + 0 = n := by sorry"
        return "theorem e2e_add_zero (n : Nat) : n + 0 = n := by exact Nat.add_zero n"

    outcome = run_maieutics_elenchus_loop(
        prompt="Prove lean 4 theorem e2e_add_zero (n : Nat) : n + 0 = n",
        language="lean4",
        local_generator=local_gen,
        frontier_generator=lambda _p, _t, _k: "",
        distill_jsonl_path=distill_jsonl,
    )
    assert outcome.solved and outcome.solved_by_tier == "local_open_weight"

    lean_path = tmp_path / "E2EAddZero.lean"
    lean_path.write_text(outcome.final_code + "\n", encoding="utf-8")
    kres = verify_lean_file(lean_path)
    assert kres.status == "pass" and kres.epistemic_tier == "A"

    wiki_root = tmp_path / "agora-wiki"
    ingest_page(
        wiki_root,
        category="theorems",
        title="E2E Add Zero",
        body="Verified end-to-end by Lean 4 kernel in Agora-Elenchus integration test.",
        domain="lean4_math",
        epistemic_tier=kres.epistemic_tier,
        oracle_receipt_sha256=kres.source_sha256,
    )
    assert lint_wiki(wiki_root).passed is True

    # CLI live-check & lean-verify commands
    repo_root = Path(__file__).resolve().parents[1]
    (tmp_path / "repo").symlink_to(repo_root)
    assert cli_main(["--control-root", str(tmp_path), "lean-verify", str(lean_path)]) == 0
    assert cli_main(["--control-root", str(tmp_path), "live-check"]) == 0
