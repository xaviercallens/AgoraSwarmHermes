"""Unit, mathematical-property, negative-control, and CPU end-to-end tests for KL anchoring & early stopping."""

from __future__ import annotations

import contextlib
import importlib.util
import json
import math
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agora_control.verified.selftrain_regularization import (
    EarlyStoppingController,
    build_equal_control_budget,
    compute_shifted_kl_torch,
    kl_divergence_probs_exact,
    parse_sweep_config,
    split_rows_by_prompt,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_script(name: str, rel_path: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _FakeTensor:
    """Minimal pure-Python tensor shim implementing the exact PyTorch ops used by compute_shifted_kl_torch."""

    def __init__(self, data: Any) -> None:
        self.data = data

    def __getitem__(self, key: Any) -> _FakeTensor:
        if isinstance(key, tuple) and len(key) == 3:
            _, s_seq, _ = key
            return _FakeTensor([self.data[0][s_seq]])
        if isinstance(key, tuple) and len(key) == 2:
            _, s_seq = key
            return _FakeTensor([self.data[0][s_seq]])
        raise KeyError(key)

    def float(self) -> _FakeTensor:
        def _conv(x: Any) -> Any:
            return [_conv(i) for i in x] if isinstance(x, list) else float(x)

        return _FakeTensor(_conv(self.data))

    def __ne__(self, other: object) -> _FakeTensor:
        def _cmp(x: Any) -> Any:
            return [_cmp(i) for i in x] if isinstance(x, list) else int(x != other)

        return _FakeTensor(_cmp(self.data))

    def __add__(self, other: _FakeTensor) -> _FakeTensor:
        return _FakeTensor(float(self.item()) + float(other.item()))

    def __sub__(self, other: _FakeTensor) -> _FakeTensor:
        def _op(a: Any, b: Any) -> Any:
            return [_op(x, y) for x, y in zip(a, b)] if isinstance(a, list) else a - b

        return _FakeTensor(_op(self.data, other.data))

    def __mul__(self, other: Any) -> _FakeTensor:
        if isinstance(other, _FakeTensor):
            def _op(a: Any, b: Any) -> Any:
                return [_op(x, y) for x, y in zip(a, b)] if isinstance(a, list) else a * b

            return _FakeTensor(_op(self.data, other.data))

        def _scale(a: Any) -> Any:
            return [_scale(x) for x in a] if isinstance(a, list) else a * float(other)

        return _FakeTensor(_scale(self.data))

    def __rmul__(self, other: float) -> _FakeTensor:
        return self.__mul__(other)

    def __truediv__(self, other: _FakeTensor) -> _FakeTensor:
        return _FakeTensor(float(self.item()) / float(other.item()))

    def sum(self, dim: int | None = None) -> _FakeTensor:
        if dim is None:
            def _flat(x: Any) -> float:
                return sum(_flat(i) for i in x) if isinstance(x, list) else float(x)

            return _FakeTensor(_flat(self.data))
        if dim == -1:
            return _FakeTensor([[sum(tok) for tok in seq] for seq in self.data])
        raise ValueError(dim)

    def item(self) -> float:
        return float(self.data)


class _FakeTorch:
    class nn:
        class functional:
            @staticmethod
            def log_softmax(t: _FakeTensor, dim: int = -1) -> _FakeTensor:
                assert dim == -1
                out = []
                for seq in t.data:
                    seq_out = []
                    for tok in seq:
                        m = max(tok)
                        lse = m + math.log(sum(math.exp(x - m) for x in tok))
                        seq_out.append([x - lse for x in tok])
                    out.append(seq_out)
                return _FakeTensor(out)

    @staticmethod
    def exp(t: _FakeTensor) -> _FakeTensor:
        def _e(x: Any) -> Any:
            return [_e(i) for i in x] if isinstance(x, list) else math.exp(x)

        return _FakeTensor(_e(t.data))


def test_parse_sweep_config_valid_and_negative_controls() -> None:
    c3 = parse_sweep_config("5e-5:2:8", default_kl_beta=0.1)
    assert (c3.lr, c3.epochs, c3.rank, c3.kl_beta) == (5e-5, 2, 8, 0.1)

    c4 = parse_sweep_config("2e-5:3:16:0.25", default_kl_beta=0.0)
    assert (c4.lr, c4.epochs, c4.rank, c4.kl_beta) == (2e-5, 3, 16, 0.25)

    for bad in ("5e-5:2", "0:2:8", "-1e-5:2:8", "5e-5:0:8", "5e-5:2:0", "5e-5:2:8:-0.1", "nan:2:8", "5e-5:2:8:inf"):
        with pytest.raises(ValueError):
            parse_sweep_config(bad)


def test_split_rows_by_prompt_is_prompt_disjoint_and_deterministic() -> None:
    rows = [(f"prompt-{i // 2}", f"ans-{i}") for i in range(20)]
    tr1, va1 = split_rows_by_prompt(rows, val_fraction=0.2, seed=42)
    tr2, va2 = split_rows_by_prompt(rows, val_fraction=0.2, seed=42)
    assert tr1 == tr2 and va1 == va2
    assert len(tr1) + len(va1) == len(rows)
    assert tr1 and va1
    assert {p for p, _ in tr1}.isdisjoint({p for p, _ in va1})

    # Edge cases: val_fraction=0, single prompt, invalid fraction
    assert split_rows_by_prompt(rows, val_fraction=0.0) == (rows, [])
    same_prompt = [("only-one", "a"), ("only-one", "b")]
    assert split_rows_by_prompt(same_prompt, val_fraction=0.2) == (same_prompt, [])
    for bad_frac in (-0.1, 0.5, 0.9, float("nan")):
        with pytest.raises(ValueError):
            split_rows_by_prompt(rows, val_fraction=bad_frac)


def test_exact_kl_math_properties_and_shifted_torch_parity() -> None:
    # Identity: KL(p || p) == 0
    assert kl_divergence_probs_exact([1.0, -2.0, 0.5], [1.0, -2.0, 0.5]) == 0.0
    # Shift invariance: adding constant to logits leaves KL unchanged
    kl_a = kl_divergence_probs_exact([1.0, 0.0, -1.0], [0.2, 0.5, 0.3])
    kl_b = kl_divergence_probs_exact([11.0, 10.0, 9.0], [100.2, 100.5, 100.3])
    assert kl_a > 0.0
    assert math.isclose(kl_a, kl_b, rel_tol=1e-12, abs_tol=1e-12)

    # Negative controls: length mismatch, empty, NaN/Inf
    with pytest.raises(ValueError):
        kl_divergence_probs_exact([1.0], [1.0, 2.0])
    with pytest.raises(ValueError):
        kl_divergence_probs_exact([], [])
    with pytest.raises(ValueError):
        kl_divergence_probs_exact([float("nan"), 0.0], [0.0, 0.0])

    # Cross-check shifted causal-LM KL against pure-Python exact formula (prompt tokens masked with -100!)
    ref_logits = _FakeTensor([[[9.0, -9.0, 0.0], [1.0, 0.0, -1.0], [0.5, 1.5, -0.5], [0.0, 0.0, 0.0]]])
    pol_logits = _FakeTensor([[[-9.0, 9.0, 0.0], [0.2, 0.5, 0.3], [-0.2, 0.8, 0.4], [0.0, 0.0, 0.0]]])
    # Position 0 predicts token 1 (masked -100: huge divergence ignored!), positions 1 & 2 predict tokens 2 & 3 (answer)
    labels = _FakeTensor([[-100, -100, 1, 2]])
    kl_torch = compute_shifted_kl_torch(pol_logits, ref_logits, labels, torch_mod=_FakeTorch)
    expected = 0.5 * (
        kl_divergence_probs_exact([1.0, 0.0, -1.0], [0.2, 0.5, 0.3])
        + kl_divergence_probs_exact([0.5, 1.5, -0.5], [-0.2, 0.8, 0.4])
    )
    assert math.isclose(float(kl_torch.item()), expected, rel_tol=1e-12, abs_tol=1e-12)

    # All-masked labels -> exact 0.0
    all_masked = _FakeTensor([[-100, -100, -100, -100]])
    assert float(compute_shifted_kl_torch(pol_logits, ref_logits, all_masked, torch_mod=_FakeTorch).item()) == 0.0

    # Non-finite logits -> fail closed ValueError
    nan_pol = _FakeTensor([[[0.0, 0.0, 0.0], [float("nan"), 0.0, 0.0], [0.0, 0.0, 0.0]]])
    nan_ref = _FakeTensor([[[0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]]])
    with pytest.raises(ValueError, match="Non-finite KL"):
        compute_shifted_kl_torch(nan_pol, nan_ref, _FakeTensor([[-100, 1, 2]]), torch_mod=_FakeTorch)


def test_early_stopping_controller_and_ll3_equal_control_budget() -> None:
    ctrl = EarlyStoppingController(patience=2, min_delta=1e-2)
    assert ctrl.record_epoch(1, 2.00, state_snapshot={"w": 1}) is False
    assert ctrl.record_epoch(2, 1.50, state_snapshot={"w": 2}) is False
    assert ctrl.record_epoch(3, 1.495, state_snapshot={"w": 3}) is False  # delta 0.005 < 0.01 -> bad_epochs=1
    assert ctrl.record_epoch(4, 1.60, state_snapshot={"w": 4}) is True  # bad_epochs=2 -> stop!
    assert ctrl.best_epoch == 2
    assert ctrl.best_state_dict == {"w": 2}
    summary = ctrl.to_dict()
    assert summary["stopped_early"] is True
    assert summary["epochs_ran"] == 4
    assert summary["best_val_loss"] == 1.5

    # Invalid construction / NaN val loss
    with pytest.raises(ValueError):
        EarlyStoppingController(patience=-1)
    with pytest.raises(ValueError):
        EarlyStoppingController(patience=1, min_delta=-0.1)
    with pytest.raises(ValueError):
        ctrl.record_epoch(5, float("nan"))

    # LL-3 equal-compute control budget
    budget = build_equal_control_budget({"steps_ran": 42, "kl_beta": 0.15})
    assert budget["max_steps"] == 42
    assert budget["kl_beta"] == 0.15
    assert build_equal_control_budget({"steps_ran": 0, "kl_beta": 0.0})["max_steps"] is None
    with pytest.raises(ValueError):
        build_equal_control_budget({"steps_ran": -1, "kl_beta": 0.0})
    with pytest.raises(ValueError):
        build_equal_control_budget({"steps_ran": 5, "kl_beta": -0.2})


def test_run_verified_selftrain_cli_help_and_row_loss_disable_adapter_and_morning_readout(tmp_path: Path) -> None:
    # 1. Verify CLI help exposes new Volet 1 flags cleanly
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "run_verified_selftrain.py"), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    for flag in ("--kl-beta", "--early-stop-patience", "--val-fraction", "--min-delta"):
        assert flag in proc.stdout

    # 2. Verify _row_loss_and_kl invokes peft.disable_adapter() when kl_beta > 0 and skips it when kl_beta == 0
    runner_mod = _load_script("run_verified_selftrain", "scripts/run_verified_selftrain.py")

    class _MiniTorch(_FakeTorch):
        @staticmethod
        def tensor(data: Any, device: Any = 0) -> _FakeTensor:
            return _FakeTensor(data)

        @staticmethod
        @contextlib.contextmanager
        def no_grad() -> Any:
            yield

    class _MiniPeft:
        def __init__(self) -> None:
            self.disabled = False
            self.disable_calls = 0

        @contextlib.contextmanager
        def disable_adapter(self) -> Any:
            self.disabled = True
            self.disable_calls += 1
            try:
                yield
            finally:
                self.disabled = False

        def __call__(self, *, input_ids: Any, labels: Any = None, use_cache: bool = False) -> Any:
            logits = (
                _FakeTensor([[[0.0, 0.0, 0.0], [1.0, 0.0, -1.0], [0.0, 0.0, 0.0]]])
                if self.disabled
                else _FakeTensor([[[0.0, 0.0, 0.0], [0.1, 0.6, 0.3], [0.0, 0.0, 0.0]]])
            )
            return SimpleNamespace(loss=_FakeTensor(1.25), logits=logits)

    class _MiniTok:
        eos_token = "<eos>"

        def __call__(self, text: str, add_special_tokens: bool = False) -> dict[str, list[int]]:
            return {"input_ids": [1, 2] if "prompt" in text else [3]}

    fake_model = SimpleNamespace(tok=_MiniTok(), text=lambda s: f"prompt:{s}", device="cpu")
    peft = _MiniPeft()

    loss0, kl0 = runner_mod._row_loss_and_kl(peft, fake_model, ("q", "a"), kl_beta=0.0, torch_mod=_MiniTorch)
    assert peft.disable_calls == 0 and kl0 == 0.0 and math.isclose(float(loss0.item()), 1.25)

    loss1, kl1 = runner_mod._row_loss_and_kl(peft, fake_model, ("q", "a"), kl_beta=0.25, torch_mod=_MiniTorch)
    assert peft.disable_calls == 1 and kl1 > 0.0
    assert math.isclose(float(loss1.item()), 1.25 + 0.25 * kl1, rel_tol=1e-9)

    # 3. Verify morning_readout.py formats new KL/early-stop telemetry without breaking promotion symlink logic
    readout_mod = _load_script("morning_readout", "scripts/morning_readout.py")
    night_dir = tmp_path / "night_v2_20261220"
    arm_dir = night_dir / "gwaya"
    (arm_dir / "adapter_5e-5_3_8_0.15").mkdir(parents=True)
    report = {
        "base": {"all": 0.72},
        "base_with_repair": {"all": 0.78},
        "rounds": [
            {
                "config": "5e-5:3:8:0.15",
                "vs_base": {"gain": 0.03, "ci95_low": 0.01, "ci95_high": 0.05},
                "vs_control": {"gain": 0.04, "ci95_low": 0.02, "ci95_high": 0.06},
                "promote": True,
                "promote_rule": "strict",
                "proven_better": True,
                "verified_train_metrics": {
                    "kl_beta": 0.15,
                    "mean_train_kl": 0.042,
                    "steps_ran": 60,
                    "early_stopping": {"stopped_early": True},
                },
            }
        ],
    }
    (arm_dir / "report.json").write_text(json.dumps(report), encoding="utf-8")
    lines = readout_mod.summarise(night_dir, tmp_path / "promoted")
    text = "\n".join(lines)
    assert "kl_beta 0.15" in text and "early_stop True" in text
    assert (tmp_path / "promoted" / "gwaya_latest").is_symlink()
