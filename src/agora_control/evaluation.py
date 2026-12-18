"""Held-out split, label-shuffled control data and the single scoring rule of the nightly ratchet.

Torch-free so that the rules deciding a promotion can be unit-tested anywhere.
"""

from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path
from typing import Any, Mapping, Sequence

HOLDOUT_PERCENT = 20
MIN_EVAL_ROWS = 5

Row = dict[str, Any]


def _prompt(row: Row) -> str:
    return str(row.get("prompt") or row["messages"][0]["content"]).strip()


def _answers(row: Row) -> list[str]:
    """Positive completions carried by a row (SFT answer, DPO chosen, rewarded rollouts)."""
    if "rollouts" in row:
        return [str(r["completion"]).strip() for r in row["rollouts"] if float(r["reward"]) > 0.0]
    if "chosen" in row:
        return [str(row["chosen"]).strip()]
    return [str(row["messages"][-1]["content"]).strip()]


def is_holdout(row: Row) -> bool:
    """Deterministic by task, so a task sits on the same side in every dataset and every night."""
    key = str(row.get("task_id") or row.get("scenario_id") or _prompt(row))
    return int(hashlib.sha256(key.encode("utf-8")).hexdigest(), 16) % 100 < HOLDOUT_PERCENT


def split_train_eval(datasets: dict[str, list[Row]]) -> dict[str, tuple[list[Row], list[Row]]]:
    """Split every dataset; drop training rows sharing a prompt or answer with any held-out row."""
    held = [r for rows in datasets.values() for r in rows if is_holdout(r)]
    held_prompts = {_prompt(r) for r in held}
    held_answers = {a for r in held for a in _answers(r)}
    out: dict[str, tuple[list[Row], list[Row]]] = {}
    for name, rows in datasets.items():
        evaluation = [r for r in rows if is_holdout(r)]
        train = [
            r
            for r in rows
            if not is_holdout(r)
            and _prompt(r) not in held_prompts
            and not held_answers.intersection(_answers(r))
        ]
        if len(evaluation) < MIN_EVAL_ROWS or not train:
            raise ValueError(
                f"Rule E5: dataset {name!r} gives train={len(train)} eval={len(evaluation)} "
                f"(need eval >= {MIN_EVAL_ROWS} and train > 0)"
            )
        out[name] = (train, evaluation)
    return out


def shuffle_sft(rows: Sequence[Row], *, seed: int = 17) -> list[Row]:
    """Negative control: permute answers across prompts."""
    if len(rows) < 2:
        raise ValueError("Label shuffle needs at least 2 SFT rows")
    order = list(range(len(rows)))
    random.Random(seed).shuffle(order)
    # Sattolo-style rotation of the shuffled order: no row keeps its own answer.
    source = {order[i]: order[(i + 1) % len(order)] for i in range(len(order))}
    return [
        {**row, "messages": [row["messages"][0], rows[source[i]]["messages"][-1]]}
        for i, row in enumerate(rows)
    ]


def shuffle_dpo(pairs: Sequence[Row], *, seed: int = 17) -> list[Row]:
    """Negative control: a coin flip per pair decides which completion is labelled `chosen`."""
    rng = random.Random(seed)
    return [
        {**p, "chosen": p["rejected"], "rejected": p["chosen"]} if rng.random() < 0.5 else dict(p)
        for p in pairs
    ]


def shuffle_grpo(groups: Sequence[Row], *, seed: int = 17) -> list[Row]:
    """Negative control: permute (reward, advantage) labels among the rollouts of each group."""
    rng = random.Random(seed)
    out: list[Row] = []
    for group in groups:
        labels = [(r["reward"], r["advantage"]) for r in group["rollouts"]]
        rng.shuffle(labels)
        rollouts = [
            {**r, "reward": reward, "advantage": advantage}
            for r, (reward, advantage) in zip(group["rollouts"], labels)
        ]
        out.append({**group, "rollouts": rollouts})
    return out


def preference_rate(margins: Sequence[float]) -> float:
    """Share of held-out cases where the correct completion scores higher; a tie counts half."""
    if not margins:
        raise ValueError("Rule E5: no held-out preference cases")
    return sum(1.0 if m > 0 else 0.5 if m == 0 else 0.0 for m in margins) / len(margins)


def ratchet_score(token_acc: float, pref_rate: float) -> float:
    """The one score used for incumbent, candidate and shuffled control alike."""
    return round(0.5 * token_acc + 0.5 * pref_rate, 4)


def dataset_fingerprint(files: Sequence[Path], *, settings: dict[str, Any], code: Sequence[Path] = ()) -> str:
    """Hash of the training rows (order-insensitive), the settings and the training code."""
    digest = hashlib.sha256(json.dumps(settings, sort_keys=True).encode("utf-8"))
    for path in files:
        lines = sorted(ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()) if path.exists() else []
        digest.update(f"\0{path.name}\0".encode())
        digest.update("\n".join(lines).encode("utf-8"))
    for path in code:
        digest.update(path.read_bytes() if path.exists() else b"")
    return digest.hexdigest()


def pooled_auroc(pairs: Sequence[tuple[float, float]]) -> float:
    """AUROC of positive scores against negative scores pooled over (positive, negative) pairs; ties count one half."""
    if not pairs:
        return 0.0
    pos = [p for p, _ in pairs]
    neg = [n for _, n in pairs]
    wins = sum((p > n) + 0.5 * (p == n) for p in pos for n in neg)
    return wins / (len(pos) * len(neg))


def cluster_bootstrap_auroc(
    arms: Mapping[str, Sequence[tuple[float, float]]],
    clusters: Sequence[str],
    *,
    contrasts: Sequence[tuple[str, str]] = (),
    n_boot: int = 1000,
    seed: int = 20261218,
) -> dict[str, Any]:
    """Pooled AUROC per arm and per contrast (a minus b), with 95 % CI resampling whole clusters (problem families)."""
    n = len(clusters)
    if not arms or any(len(v) != n for v in arms.values()) or n == 0:
        raise ValueError("every arm needs one (positive, negative) score pair per cluster label")
    groups: dict[str, list[int]] = {}
    for i, c in enumerate(clusters):
        groups.setdefault(c, []).append(i)
    keys = list(groups)
    rng = random.Random(seed)
    draws: dict[str, list[float]] = {name: [] for name in arms}
    deltas: dict[tuple[str, str], list[float]] = {c: [] for c in contrasts}
    for _ in range(n_boot):
        idx = [i for k in (rng.choice(keys) for _ in keys) for i in groups[k]]
        rep = {name: pooled_auroc([arm[i] for i in idx]) for name, arm in arms.items()}
        for name, value in rep.items():
            draws[name].append(value)
        for a, b in contrasts:
            deltas[(a, b)].append(rep[a] - rep[b])

    def ci(values: list[float]) -> list[float]:
        ordered = sorted(values)
        return [round(ordered[int(0.025 * (len(ordered) - 1))], 4), round(ordered[int(0.975 * (len(ordered) - 1))], 4)]

    return {
        "n_pairs": n,
        "n_clusters": len(keys),
        "n_boot": n_boot,
        "arms": {name: {"auroc": round(pooled_auroc(arm), 4), "ci95": ci(draws[name])} for name, arm in arms.items()},
        "contrasts": {
            f"{a}_minus_{b}": {"delta": round(pooled_auroc(arms[a]) - pooled_auroc(arms[b]), 4), "ci95": ci(deltas[(a, b)])}
            for a, b in contrasts
        },
    }
