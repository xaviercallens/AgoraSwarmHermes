"""The nightly ratchet must measure what it claims: held-out data, equal arms, no overwrites."""

from __future__ import annotations

from pathlib import Path

import pytest

from agora_control.evaluation import (
    dataset_fingerprint,
    is_holdout,
    preference_rate,
    ratchet_score,
    shuffle_dpo,
    shuffle_grpo,
    shuffle_sft,
    split_train_eval,
)
from agora_control.loops.daily_posttrain_engine import create_run_dir


def _sft(i: int, answer: str | None = None) -> dict:
    return {
        "task_id": f"t{i}",
        "messages": [
            {"role": "user", "content": f"prompt {i}"},
            {"role": "assistant", "content": answer or f"answer {i}"},
        ],
    }


def test_split_is_deterministic_disjoint_and_leak_free() -> None:
    rows = [_sft(i) for i in range(100)]
    held = next(r for r in rows if is_holdout(r))
    leak_prompt = {**_sft(1000), "task_id": "other"}
    leak_prompt["messages"] = [held["messages"][0], {"role": "assistant", "content": "x"}]
    leak_answer = {**_sft(1001, held["messages"][-1]["content"]), "task_id": "other2"}
    train, evaluation = split_train_eval({"sft": rows + [leak_prompt, leak_answer]})["sft"]
    assert evaluation and train
    assert {r["messages"][0]["content"] for r in train}.isdisjoint(r["messages"][0]["content"] for r in evaluation)
    assert {r["messages"][-1]["content"] for r in train}.isdisjoint(r["messages"][-1]["content"] for r in evaluation)


def test_split_refuses_a_hollow_eval_set() -> None:
    with pytest.raises(ValueError, match="E5"):
        split_train_eval({"sft": [_sft(0), _sft(1)]})


def test_controls_carry_wrong_labels_only() -> None:
    rows = [_sft(i) for i in range(20)]
    shuffled = shuffle_sft(rows)
    assert all(a["messages"][-1] != b["messages"][-1] for a, b in zip(rows, shuffled))
    assert sorted(r["messages"][-1]["content"] for r in shuffled) == sorted(r["messages"][-1]["content"] for r in rows)

    pairs = [{"chosen": f"c{i}", "rejected": f"r{i}"} for i in range(40)]
    swapped = sum(p["chosen"].startswith("r") for p in shuffle_dpo(pairs))
    assert 0 < swapped < len(pairs)

    group = {"rollouts": [{"completion": "a", "reward": 1.0, "advantage": 1.0}, {"completion": "b", "reward": -1.0, "advantage": -1.0}]}
    out = shuffle_grpo([group] * 40)
    assert {g["rollouts"][0]["reward"] for g in out} == {1.0, -1.0}
    assert group["rollouts"][0]["reward"] == 1.0  # input untouched


def test_one_score_for_every_arm() -> None:
    assert ratchet_score(0.8, preference_rate([1.0, -1.0])) == 0.65
    assert preference_rate([0.0, 0.0]) == 0.5
    with pytest.raises(ValueError, match="E5"):
        preference_rate([])


def test_run_directories_are_never_reused(tmp_path: Path) -> None:
    first = create_run_dir(tmp_path, "20261218T050000Z")
    (first / "model.pt").write_bytes(b"first")
    second = create_run_dir(tmp_path, "20261218T050000Z")
    assert first != second
    assert (first / "model.pt").read_bytes() == b"first"


def test_fingerprint_tracks_content_not_row_order(tmp_path: Path) -> None:
    data = tmp_path / "d.jsonl"
    data.write_text("a\nb\n", encoding="utf-8")
    base = dataset_fingerprint([data], settings={"steps": 1})
    data.write_text("b\na\n", encoding="utf-8")
    assert dataset_fingerprint([data], settings={"steps": 1}) == base
    assert dataset_fingerprint([data], settings={"steps": 2}) != base
    data.write_text("b\na\nc\n", encoding="utf-8")
    assert dataset_fingerprint([data], settings={"steps": 1}) != base


def test_unchanged_data_is_not_retrained_and_empty_sample_is_rejected(tmp_path: Path) -> None:
    from test_daily_posttrain_engine import _seed_dream_Fixture, _StubRedis

    from agora_control.config import AgoraPaths
    from agora_control.loops.daily_posttrain_engine import run_daily_dream_posttraining_cycle

    paths = AgoraPaths.resolve(control_root=tmp_path / "ctrl")
    _seed_dream_Fixture(paths)
    calls: list[Path] = []

    def worker(*, checkpoint_dir: Path, **_kw: object) -> dict:
        calls.append(checkpoint_dir)
        ckpt = checkpoint_dir / "jepa.pt"
        ckpt.write_bytes(b"w")
        metrics = {
            "adapter_id": "a", "family": "jepa_x", "base_model": "m", "objective": "o",
            "checkpoint_path": str(ckpt), "incumbent_score": 0.6, "candidate_score": 0.9,
            "shuffled_control_score": 0.4, "prose_nll_delta_abs": 0.0, "max_p0_leakage_frobenius": 0.0,
            "rankme": 40.0, "trap_auroc": 0.9, "decoded_sample": "",
        }
        return {"device_used": "cpu", "adapters": [metrics]}

    def cycle() -> dict:
        return run_daily_dream_posttraining_cycle(
            paths, mode="full-posttrain", pause_file=tmp_path / "nopause", redis_client=_StubRedis(),
            vram_probe_fn=lambda: 10000, lease_probe_fn=lambda: True, ollama_ps_fn=lambda: [],
            worker_runner_fn=worker,
        )

    first = cycle()
    second = cycle()
    assert len(calls) == 1
    assert first["adapter_promotions"][0]["ratchet_verdict"]["promoted"] is False
    assert any("held_out_evidence" in g for g in first["adapter_promotions"][0]["ratchet_verdict"]["failed_gates"])
    assert second["training_skipped"] and second["adapter_promotions"] == []
    assert first["run_dir"] != second["run_dir"]
