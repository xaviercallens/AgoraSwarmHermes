"""Goal Register loader & Elenchus `skill-goal-management` validator."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


VALID_TIERS = frozenset({"X", "C", "L", "B", "A"})
VALID_STATUSES = frozenset({"active", "paused", "achieved", "killed"})


@dataclass(frozen=True)
class GoalEntry:
    """One tracked goal in the Agora Goal Register (must carry a kill criterion)."""

    goal_id: str
    title: str
    status: str
    epistemic_tier_target: str
    metric: str
    target_value: float
    kill_criterion: str
    linked_scenarios: tuple[str, ...]
    budget_ceiling_usd: float


@dataclass(frozen=True)
class GoalRegister:
    """Validated collection of Agora goals and global governance limits."""

    owner: str
    budget_ceiling_usd_monthly: float
    vram_guard_free_mib: int
    protected_paths: tuple[str, ...]
    goals: tuple[GoalEntry, ...]

    def get(self, goal_id: str) -> GoalEntry | None:
        for g in self.goals:
            if g.goal_id == goal_id:
                return g
        return None


def validate_goal_register(data: dict[str, Any]) -> tuple[GoalRegister, list[str]]:
    """Validate Goal Register structure and enforce 'no goal without a kill criterion' & budget bound."""
    errors: list[str] = []
    budget_cap = float(data.get("budget_ceiling_usd_monthly", 0.0))
    if budget_cap <= 0 or budget_cap > 150.0:
        errors.append(f"budget_ceiling_usd_monthly={budget_cap} violates <= 150.0 USD governance ceiling")

    vram_guard = int(data.get("vram_guard_free_mib", 0))
    if vram_guard < 4300:
        errors.append(f"vram_guard_free_mib={vram_guard} violates >= 4300 MiB Tesla T4 guard")

    raw_goals = data.get("goals", [])
    if not isinstance(raw_goals, list) or not raw_goals:
        errors.append("Goal register must contain at least one goal")
        raw_goals = []

    parsed_goals: list[GoalEntry] = []
    seen_ids: set[str] = set()
    budget_sum = 0.0

    for item in raw_goals:
        gid = str(item.get("id", "")).strip()
        if not gid:
            errors.append("Goal missing non-empty 'id'")
            continue
        if gid in seen_ids:
            errors.append(f"Duplicate goal id '{gid}'")
        seen_ids.add(gid)

        kill = str(item.get("kill_criterion", "")).strip()
        if len(kill) < 10:
            errors.append(f"Goal '{gid}' violates Elenchus rule: missing concrete kill_criterion")

        tier = str(item.get("epistemic_tier_target", "")).strip()
        if tier not in VALID_TIERS:
            errors.append(f"Goal '{gid}' has invalid epistemic_tier_target '{tier}'")

        status = str(item.get("status", "")).strip()
        if status not in VALID_STATUSES:
            errors.append(f"Goal '{gid}' has invalid status '{status}'")

        g_budget = float(item.get("budget_ceiling_usd", 0.0))
        if g_budget < 0:
            errors.append(f"Goal '{gid}' has negative budget_ceiling_usd")
        budget_sum += g_budget

        parsed_goals.append(
            GoalEntry(
                goal_id=gid,
                title=str(item.get("title", "")).strip(),
                status=status,
                epistemic_tier_target=tier,
                metric=str(item.get("metric", "")).strip(),
                target_value=float(item.get("target_value", 0.0)),
                kill_criterion=kill,
                linked_scenarios=tuple(str(s) for s in item.get("linked_scenarios", [])),
                budget_ceiling_usd=g_budget,
            )
        )

    if budget_sum > budget_cap + 1e-6:
        errors.append(f"Sum of goal budgets ({budget_sum:.2f} USD) exceeds monthly cap ({budget_cap:.2f} USD)")

    register = GoalRegister(
        owner=str(data.get("owner", "xaviercallens")),
        budget_ceiling_usd_monthly=budget_cap,
        vram_guard_free_mib=vram_guard,
        protected_paths=tuple(str(p) for p in data.get("protected_paths", [])),
        goals=tuple(parsed_goals),
    )
    return register, errors


def load_goal_register(path: Path) -> tuple[GoalRegister, list[str]]:
    """Load and validate a YAML Goal Register file."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Goal register at {path} must be a YAML mapping")
    return validate_goal_register(raw)
