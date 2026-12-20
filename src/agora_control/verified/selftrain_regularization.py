"""KL anchoring to the frozen base model and prompt-disjoint early stopping for verified self-training.

Implements ROADMAP.md Volet 1 / TODO.md (Goal G6) while enforcing LL-3, LL-8, LL-21, and LL-22:
  - Zero-extra-VRAM KL regularization against the frozen base via `peft.disable_adapter()`
    on non-masked answer tokens (`labels[:, 1:] != -100`).
  - Prompt-disjoint train/validation splitting (never leaks a prompt between train and val,
    never touches the held-out `test` split).
  - Best-checkpoint CPU snapshot restoration + early stopping when validation loss stops improving.
  - Equal-compute control arm budget (`LL-3`): control runs the exact same `kl_beta` and exact same
    step count (`steps_ran`) as the verified arm; only the training rows differ.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SweepConfig:
    """Validated hyperparameter tuple parsed from `LR:EPOCHS:RANK[:KL_BETA]`."""

    lr: float
    epochs: int
    rank: int
    kl_beta: float


def _require_finite(name: str, val: float) -> float:
    if not math.isfinite(val):
        raise ValueError(f"{name} must be finite, got {val!r}")
    return val


def parse_sweep_config(spec: str, *, default_kl_beta: float = 0.0) -> SweepConfig:
    """Parse `LR:EPOCHS:RANK` or `LR:EPOCHS:RANK:KL_BETA` with strict fail-closed bounds."""
    parts = [p.strip() for p in spec.split(":")]
    if len(parts) not in (3, 4):
        raise ValueError(f"Expected 'LR:EPOCHS:RANK[:KL_BETA]', got {spec!r}")
    lr = _require_finite("lr", float(parts[0]))
    epochs = int(parts[1])
    rank = int(parts[2])
    kl_beta = _require_finite("kl_beta", float(parts[3]) if len(parts) == 4 else float(default_kl_beta))
    if lr <= 0.0:
        raise ValueError(f"lr must be > 0, got {lr}")
    if epochs < 1:
        raise ValueError(f"epochs must be >= 1, got {epochs}")
    if rank < 1:
        raise ValueError(f"rank must be >= 1, got {rank}")
    if kl_beta < 0.0:
        raise ValueError(f"kl_beta must be >= 0, got {kl_beta}")
    return SweepConfig(lr=lr, epochs=epochs, rank=rank, kl_beta=kl_beta)


def split_rows_by_prompt(
    rows: Sequence[tuple[str, str]],
    *,
    val_fraction: float,
    seed: int = 1,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Split `(prompt, answer)` rows into prompt-disjoint `(train_rows, val_rows)`.

    Never places the same prompt in both train and validation. Returns `(list(rows), [])`
    when `val_fraction <= 0` or fewer than 2 unique prompts exist.
    """
    _require_finite("val_fraction", val_fraction)
    if val_fraction < 0.0 or val_fraction >= 0.5:
        raise ValueError(f"val_fraction must be in [0.0, 0.5), got {val_fraction}")
    if val_fraction == 0.0 or len(rows) < 2:
        return list(rows), []

    prompts = sorted({prompt for prompt, _ in rows})
    if len(prompts) < 2:
        return list(rows), []

    rng = random.Random(seed)
    rng.shuffle(prompts)
    n_val_prompts = max(1, min(len(prompts) - 1, round(len(prompts) * val_fraction)))
    val_prompts = set(prompts[:n_val_prompts])

    train_rows = [row for row in rows if row[0] not in val_prompts]
    val_rows = [row for row in rows if row[0] in val_prompts]
    return train_rows, val_rows


def _log_softmax_exact(logits: Sequence[float]) -> list[float]:
    if not logits:
        raise ValueError("logits must be non-empty")
    vals = [_require_finite("logit", float(x)) for x in logits]
    m = max(vals)
    lse = m + math.log(sum(math.exp(x - m) for x in vals))
    return [x - lse for x in vals]


def kl_divergence_probs_exact(ref_logits: Sequence[float], policy_logits: Sequence[float]) -> float:
    """Compute exact numerically stable forward KL(p_ref || p_policy) in pure Python."""
    if len(ref_logits) != len(policy_logits):
        raise ValueError(f"Logit length mismatch: {len(ref_logits)} != {len(policy_logits)}")
    log_p_ref = _log_softmax_exact(ref_logits)
    log_p_pol = _log_softmax_exact(policy_logits)
    kl = sum(math.exp(lr) * (lr - lp) for lr, lp in zip(log_p_ref, log_p_pol))
    # Clamp tiny floating-point underflow below 0 (e.g. -1e-16 when logits are identical)
    return 0.0 if -1e-12 < kl < 0.0 else kl


def compute_shifted_kl_torch(
    policy_logits: Any,
    ref_logits: Any,
    labels: Any,
    *,
    torch_mod: Any | None = None,
) -> Any:
    """Compute mean token-level forward KL(p_ref || p_policy) over causal-LM answer tokens.

    Shifts logits by 1 position to align `logits[:, :-1, :]` with `labels[:, 1:]`, masks out
    prompt/padding positions where `labels == -100`, and verifies finiteness (`NaN`/`Inf` guard).
    """
    tmod: Any = torch_mod
    if tmod is None:
        import torch  # type: ignore[import-not-found]

        tmod = torch

    shift_pol = policy_logits[:, :-1, :].float()
    shift_ref = ref_logits[:, :-1, :].float()
    shift_labels = labels[:, 1:]
    mask = shift_labels != -100
    n_valid = mask.sum()
    if int(n_valid.item()) == 0:
        return shift_pol.sum() * 0.0

    log_p_pol = tmod.nn.functional.log_softmax(shift_pol, dim=-1)
    log_p_ref = tmod.nn.functional.log_softmax(shift_ref, dim=-1)
    p_ref = tmod.exp(log_p_ref)
    token_kl = (p_ref * (log_p_ref - log_p_pol)).sum(dim=-1)
    mean_kl = (token_kl * mask.float()).sum() / n_valid.float()
    if not math.isfinite(float(mean_kl.item())):
        raise ValueError("Non-finite KL divergence encountered during training")
    return mean_kl


class EarlyStoppingController:
    """Tracks validation objective across epochs, retains best CPU weight snapshot, and signals early stop."""

    def __init__(self, *, patience: int, min_delta: float = 1e-3) -> None:
        if patience < 0:
            raise ValueError(f"patience must be >= 0, got {patience}")
        _require_finite("min_delta", min_delta)
        if min_delta < 0.0:
            raise ValueError(f"min_delta must be >= 0, got {min_delta}")
        self.patience = patience
        self.min_delta = min_delta
        self.best_val_loss: float | None = None
        self.best_epoch: int = 0
        self.epochs_ran: int = 0
        self.bad_epochs: int = 0
        self.stopped_early: bool = False
        self.val_loss_history: list[float] = []
        self.best_state_dict: dict[str, Any] | None = None

    def record_epoch(
        self,
        epoch: int,
        val_loss: float,
        *,
        state_snapshot: dict[str, Any] | None = None,
    ) -> bool:
        """Record end-of-epoch validation loss; return True iff training should stop early."""
        _require_finite("val_loss", val_loss)
        self.epochs_ran = epoch
        self.val_loss_history.append(round(val_loss, 6))
        if self.best_val_loss is None or val_loss < (self.best_val_loss - self.min_delta):
            self.best_val_loss = val_loss
            self.best_epoch = epoch
            self.bad_epochs = 0
            if state_snapshot is not None:
                self.best_state_dict = state_snapshot
            return False

        self.bad_epochs += 1
        if self.patience > 0 and self.bad_epochs >= self.patience:
            self.stopped_early = True
            return True
        return False

    def to_dict(self) -> dict[str, Any]:
        return {
            "patience": self.patience,
            "min_delta": self.min_delta,
            "epochs_ran": self.epochs_ran,
            "best_epoch": self.best_epoch,
            "best_val_loss": round(self.best_val_loss, 6) if self.best_val_loss is not None else None,
            "stopped_early": self.stopped_early,
            "val_loss_history": list(self.val_loss_history),
        }


def build_equal_control_budget(verified_metrics: dict[str, Any]) -> dict[str, Any]:
    """Derive equal-compute control arm training budget from verified arm metrics (LL-3)."""
    steps_ran = int(verified_metrics.get("steps_ran", 0))
    kl_beta = _require_finite("kl_beta", float(verified_metrics.get("kl_beta", 0.0)))
    if steps_ran < 0:
        raise ValueError(f"steps_ran must be >= 0, got {steps_ran}")
    if kl_beta < 0.0:
        raise ValueError(f"kl_beta must be >= 0, got {kl_beta}")
    return {
        "max_steps": steps_ran if steps_ran > 0 else None,
        "kl_beta": kl_beta,
        "equal_compute_rule": "LL-3: same init, step count, and KL beta; only training rows differ",
    }
