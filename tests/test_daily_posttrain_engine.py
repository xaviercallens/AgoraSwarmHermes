"""Unit & integration tests for the Daily Dream Consolidation & P0 Post-Training Engine."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from agora_control.cli import main as cli_main
from agora_control.config import AgoraPaths
from agora_control.integrations.redis_stm_collector import RedisCliClient
from agora_control.loops.daily_posttrain_engine import (
    default_pytorch_worker_runner,
    harvest_live_redis_and_refresh_dream,
    list_loaded_ollama_models,
    run_daily_dream_posttraining_cycle,
    select_safe_training_device,
)
from agora_control.second_brain.wiki_engine import ingest_page


class _StubRedis:
    def __init__(self) -> None:
        self.streams: dict[str, list[dict[str, object]]] = {
            "agora:stm:conversations": [
                {
                    "entry_id": "1-0",
                    "harness": "agora_swarm_hermes",
                    "session_id": "s1",
                    "role": "user",
                    "content": "token " + "hf_" + ("a" * 34) + " solve theorem",
                }
            ],
            "agora:stm:cascade_traces": [
                {
                    "entry_id": "2-0",
                    "harness": "agora_dream_rl_tracer",
                    "session_id": "s1",
                    "role": "system",
                    "content": '{"scenario_id":"S01","solved":true}',
                }
            ],
        }
        self.added: list[tuple[str, object]] = []

    def ping(self) -> bool:
        return True

    def xrange_payloads(self, stream_key: str, *, count: int = 500) -> list[dict[str, object]]:
        return list(self.streams.get(stream_key, []))[:count]

    def xadd_turn(self, stream_key: str, turn: object, *, maxlen: int = 10000) -> str:
        self.added.append((stream_key, turn))
        return f"99-{len(self.added)}"


def _seed_dream_Fixture(paths: AgoraPaths) -> None:
    ingest_page(
        paths.wiki_root,
        category="theorems",
        title="Seeded Theorem",
        body="theorem t1 : 1 + 1 = 2 := rfl",
        domain="lean4",
        epistemic_tier="A",
        oracle_receipt_sha256="a" * 64,
    )
    dream_dir = paths.nightly_root / "dream_datasets"
    dream_dir.mkdir(parents=True, exist_ok=True)

    sft_rows = [
        {
            "scenario_id": "S1",
            "domain": "lean4",
            "sub_role": "code_or_proof",
            "messages": [
                {"role": "user", "content": "Prove 1+1=2"},
                {"role": "assistant", "content": "theorem t1 : 1 + 1 = 2 := rfl"},
            ],
        },
        {
            "scenario_id": "S2",
            "domain": "python",
            "sub_role": "code_or_proof",
            "messages": [
                {"role": "user", "content": "Write inc"},
                {"role": "assistant", "content": "def inc(x: int) -> int:\n    return x + 1"},
            ],
        },
    ]
    dpo_row = {
        "scenario_id": "S2",
        "domain": "python",
        "sub_role": "review_dpo",
        "prompt": "Write inc",
        "chosen": "def inc(x: int) -> int:\n    return x + 1",
        "rejected": "def inc(x: int) -> int:\n    return x - 1",
        "verifier_critique": "wrong sign",
    }
    grpo_row = {
        "scenario_id": "S2",
        "domain": "python",
        "prompt": "Write inc",
        "rollouts": [
            {"completion": "def inc(x: int) -> int:\n    return x + 1", "reward": 1.0, "advantage": 1.0},
            {"completion": "def inc(x: int) -> int:\n    return x - 1", "reward": -0.5, "advantage": -1.0},
        ],
    }

    for name in ("lora_sft_jepa_x.jsonl", "lora_sft_gwaya.jsonl", "lora_sft_gwen.jsonl"):
        (dream_dir / name).write_text("\n".join(json.dumps(r) for r in sft_rows) + "\n", encoding="utf-8")
    (dream_dir / "rl_dpo_cascade_pairs.jsonl").write_text(json.dumps(dpo_row) + "\n", encoding="utf-8")
    (dream_dir / "rl_grpo_verifier_groups.jsonl").write_text(json.dumps(grpo_row) + "\n", encoding="utf-8")
    combined = sft_rows + [{"domain": "python", "sub_role": "review_dpo", "messages": sft_rows[0]["messages"]}]
    (dream_dir / "dream_combined_stream.jsonl").write_text(
        "\n".join(json.dumps(r) for r in combined) + "\n", encoding="utf-8"
    )


def test_redis_xrange_payloads_parsing() -> None:
    rc = RedisCliClient()
    lua_json = json.dumps(
        [
            ["100-0", ["payload", '{"harness":"agy","session_id":"s1","role":"user","content":"hi\\nthere"}']],
            ["101-0", ["payload", "not-json"]],
            ["102-0", ["other", "x"]],
            "malformed",
        ]
    )
    with patch.object(rc, "_run", return_value=lua_json):
        rows = rc.xrange_payloads("agora:stm:conversations", count=10)
        assert len(rows) == 1
        assert rows[0]["entry_id"] == "100-0"
        assert rows[0]["content"] == "hi\nthere"

    with patch.object(rc, "_run", return_value="{}"):
        assert rc.xrange_payloads("missing", count=5) == []
    with patch.object(rc, "_run", return_value=""):
        assert rc.xrange_payloads("missing", count=5) == []


def test_hardware_guard_preserves_ollama_vram_and_pause(tmp_path: Path) -> None:
    pause = tmp_path / "PAUSE"
    pause.write_text("1", encoding="utf-8")
    p_paused = select_safe_training_device(pause_file=pause)
    assert p_paused.paused is True
    assert p_paused.selected_device == "none"

    no_pause = tmp_path / "NO_PAUSE"
    # Active Leech M4 / Ollama model -> MUST fall back to CPU without evicting Ollama
    p_ollama = select_safe_training_device(
        pause_file=no_pause,
        vram_probe_fn=lambda: 9800,
        lease_probe_fn=lambda: True,
        ollama_ps_fn=lambda: ["deepseek-prover-v2:7b"],
    )
    assert p_ollama.selected_device == "cpu"
    assert "deepseek-prover-v2:7b" in p_ollama.reason

    # Low VRAM (< 8200 MiB) -> CPU fallback
    p_low = select_safe_training_device(
        pause_file=no_pause,
        vram_probe_fn=lambda: 5100,
        lease_probe_fn=lambda: True,
        ollama_ps_fn=lambda: [],
    )
    assert p_low.selected_device == "cpu"

    # Explicit CPU request
    p_cpu = select_safe_training_device(
        requested_device="cpu",
        pause_file=no_pause,
        vram_probe_fn=lambda: 10071,
        lease_probe_fn=lambda: True,
        ollama_ps_fn=lambda: [],
    )
    assert p_cpu.selected_device == "cpu"

    # Healthy idle T4 -> CUDA admitted
    p_cuda = select_safe_training_device(
        pause_file=no_pause,
        vram_probe_fn=lambda: 10071,
        lease_probe_fn=lambda: True,
        ollama_ps_fn=lambda: [],
    )
    assert p_cuda.selected_device == "cuda"

    # Also cover `list_loaded_ollama_models` parsing
    fake_ps = "NAME                ID              SIZE      PROCESSOR\ngwaya:3b            abc123          2.1 GB    100% GPU\n"
    with patch("shutil.which", return_value="/usr/bin/ollama"), patch(
        "subprocess.run",
        return_value=type("P", (), {"returncode": 0, "stdout": fake_ps})(),
    ):
        assert list_loaded_ollama_models() == ["gwaya:3b"]


def test_e5_empty_dataset_guard_and_protected_path_firewall(tmp_path: Path) -> None:
    paths = AgoraPaths.resolve(control_root=tmp_path / "ctrl")
    paths.wiki_root.mkdir(parents=True, exist_ok=True)
    with pytest.raises(ValueError, match="Rule E5"):
        harvest_live_redis_and_refresh_dream(paths, redis_client=_StubRedis())  # type: ignore[arg-type]

    bad_paths = AgoraPaths(
        control_root=Path("/opt/hivemind/t4"),
        repo_root=tmp_path,
        wiki_root=tmp_path / "w",
        worktrees_root=tmp_path / "wt",
        stores_root=tmp_path / "st",
        nightly_root=Path("/opt/hivemind/t4/nightly"),
        logs_root=tmp_path / "lg",
        gpu_lease_file=tmp_path / "lk",
    )
    with pytest.raises(PermissionError, match="R-82"):
        run_daily_dream_posttraining_cycle(bad_paths)


def test_full_posttrain_promotion_vs_ratchet_rejection_and_cli(tmp_path: Path) -> None:
    ctrl = tmp_path / "ctrl"
    paths = AgoraPaths.resolve(control_root=ctrl)
    _seed_dream_Fixture(paths)
    stub_redis = _StubRedis()
    no_pause = tmp_path / "NO_PAUSE"

    # 1. Pause branch in cycle
    pause_f = tmp_path / "PAUSE"
    pause_f.write_text("1", encoding="utf-8")
    p_res = run_daily_dream_posttraining_cycle(paths, pause_file=pause_f, redis_client=stub_redis)  # type: ignore[arg-type]
    assert p_res["status"] == "paused"

    # 2. Valid worker -> atomic symlink promotion + Redis receipt
    def _good_worker(*, checkpoint_dir: Path, **_kw: object) -> dict[str, object]:
        ckpt = checkpoint_dir / "jepa_x_daily_p0_grpo.pt"
        ckpt.write_bytes(b"PT_WEIGHTS_VERIFIED")
        return {
            "device_used": "cuda",
            "elapsed_sec": 12.3,
            "min_free_vram_observed_mib": 7850,
            "adapters": [
                {
                    "adapter_id": "jepa_x_daily_p0_grpo",
                    "family": "jepa_x",
                    "base_model": "Qwen/Qwen2.5-Coder-1.5B-Instruct",
                    "objective": "P0-SFT + Kernel-GRPO",
                    "checkpoint_path": str(ckpt),
                    "incumbent_score": 0.62,
                    "candidate_score": 0.88,
                    "shuffled_control_score": 0.41,
                    "prose_nll_delta_abs": 0.0005,
                    "max_p0_leakage_frobenius": 1.2e-14,
                    "rankme": 31.4,
                    "trap_auroc": 0.96,
                    "gwaya_zero_stub_passed": True,
                    "eval_rows": {"sft": 24},
                    "decoded_sample": "def ok(x: int) -> int:\n    return x + 1\n",
                }
            ],
        }

    ok_res = run_daily_dream_posttraining_cycle(
        paths,
        mode="full-posttrain",
        pause_file=no_pause,
        redis_client=stub_redis,  # type: ignore[arg-type]
        vram_probe_fn=lambda: 10071,
        lease_probe_fn=lambda: True,
        ollama_ps_fn=lambda: [],
        worker_runner_fn=_good_worker,
    )
    assert ok_res["status"] == "ok"
    # Verify HF token in Redis conversation was scrubbed in Disk-2 harvest snapshot
    snap_text = Path(ok_res["dream_harvest"]["harvest_snapshot_path"]).read_text(encoding="utf-8")
    assert ("hf_" + ("a" * 26)) not in snap_text
    link = Path(ok_res["promoted_symlinks"]["jepa_x"])
    assert link.is_symlink() and link.resolve().exists()
    assert any(s == "agora:stm:posttrain_receipts" for s, _ in stub_redis.added)

    # 3. Bad candidate (fails shuffled control margin & contains stub `pass`) -> REJECTED by 5-Gate Ratchet
    def _bad_worker(*, checkpoint_dir: Path, **_kw: object) -> dict[str, object]:
        ckpt = checkpoint_dir / "gwaya_bad.pt"
        ckpt.write_bytes(b"BAD")
        return {
            "device_used": "cpu",
            "elapsed_sec": 1.1,
            "min_free_vram_observed_mib": 10071,
            "adapters": [
                {
                    "adapter_id": "gwaya_bad",
                    "family": "gwaya",
                    "base_model": "Qwen/Qwen2.5-3B",
                    "objective": "DPO",
                    "checkpoint_path": str(ckpt),
                    "incumbent_score": 0.70,
                    "candidate_score": 0.65,
                    "shuffled_control_score": 0.63,
                    "prose_nll_delta_abs": 0.05,
                    "max_p0_leakage_frobenius": 0.2,
                    "rankme": 5.0,
                    "trap_auroc": 0.50,
                    "gwaya_zero_stub_passed": True,
                    "eval_rows": {"sft": 24},
                    "decoded_sample": "def bad():\n    pass\n",
                }
            ],
        }

    # New training data is required for the bad candidate to be trained at all.
    sft_file = paths.nightly_root / "dream_datasets" / "lora_sft_jepa_x.jsonl"
    extra = {"messages": [{"role": "user", "content": "Write dec"}, {"role": "assistant", "content": "def dec(x):\n    return x - 1"}]}
    sft_file.write_text(sft_file.read_text(encoding="utf-8") + json.dumps(extra) + "\n", encoding="utf-8")
    bad_res = run_daily_dream_posttraining_cycle(
        paths,
        mode="full-posttrain",
        pause_file=no_pause,
        redis_client=stub_redis,  # type: ignore[arg-type]
        vram_probe_fn=lambda: 10071,
        lease_probe_fn=lambda: True,
        ollama_ps_fn=lambda: [],
        worker_runner_fn=_bad_worker,
    )
    assert bad_res["status"] == "ok" and bad_res["promotion"] == "none"  # judged and refused: the gates worked
    assert bad_res["adapter_promotions"][0]["ratchet_verdict"]["promoted"] is False
    assert "gwaya" not in bad_res["promoted_symlinks"]

    # 4. CLI `agora-ctl dream-train --mode consolidate-only`
    extra_out = tmp_path / "cli_receipt.json"
    with patch("agora_control.loops.daily_posttrain_engine.RedisCliClient", return_value=stub_redis):
        rc = cli_main(
            [
                "--control-root",
                str(ctrl),
                "dream-train",
                "--mode",
                "consolidate-only",
                "--device",
                "cpu",
                "--receipt-out",
                str(extra_out),
            ]
        )
    assert rc == 0
    assert extra_out.exists()


def test_default_pytorch_worker_runner_success_and_error(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "pytorch_p0_posttrain_worker.py").write_text("print('ok')\n", encoding="utf-8")
    dream = tmp_path / "dream"
    ckpt = tmp_path / "ckpt"

    def _fake_ok(cmd: list[str], **_kw: object) -> object:
        idx = cmd.index("--metrics-out")
        Path(cmd[idx + 1]).write_text('{"device_used":"cpu","adapters":[]}', encoding="utf-8")
        return type("P", (), {"returncode": 0, "stdout": "done", "stderr": ""})()

    with patch("subprocess.run", side_effect=_fake_ok):
        rep = default_pytorch_worker_runner(
            repo_root=repo,
            dream_dir=dream,
            checkpoint_dir=ckpt,
            device="cpu",
            steps=2,
            include_7b=True,
        )
        assert rep["device_used"] == "cpu"

    with patch(
        "subprocess.run",
        return_value=type("P", (), {"returncode": 1, "stdout": "out", "stderr": "err"})(),
    ):
        with pytest.raises(RuntimeError, match="exited with code 1"):
            default_pytorch_worker_runner(
                repo_root=repo,
                dream_dir=dream,
                checkpoint_dir=ckpt,
                device="cpu",
                steps=2,
                include_7b=False,
            )
