"""PR Task Allocation, Execution Mode Dispatch (CAS / cs / Hermes), and Human Sovereignty Guard."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any, Literal

import yaml

from agora_control.config import is_protected_path
from agora_control.goals import GoalRegister
from agora_control.ladder._validate import require_path
from agora_control.ladder.pairing import TASK_TYPES, check_review_dir
from agora_control.routing import VERIFICATION_LEVELS


ExecutionMode = Literal["single_harness", "cas_factory", "cs_interactive", "xdeer_research"]
ParticipantKind = Literal["human_researcher", "ai_agent", "bee_specialist", "gpu_producer"]

# Harnesses a `single_harness` task may name (workflows/agora_pr_task_workflow.yaml, plus Hermes).
SINGLE_HARNESSES: tuple[str, ...] = ("auto", "hermes", "claude", "agy", "opencode", "agora-code")

_YAML_BLOCK_RE = re.compile(r"```yaml\s*\n(.*?)\n```", flags=re.DOTALL)

# Near-misses of the optional fields: ignoring one would silently drop what the author asked for.
# Every other unknown key stays accepted (PR bodies carry extra keys such as `t4_job`).
_MISSPELT_FIELDS: dict[str, str] = {
    "task-type": "task_type",
    "tasktype": "task_type",
    "review-dir": "review_dir",
    "reviewdir": "review_dir",
    "verification-kind": "verification_kind",
    "verificationkind": "verification_kind",
}


class _UniqueKeyLoader(yaml.SafeLoader):
    """`SafeLoader` that refuses a key written twice in one mapping instead of keeping the last one."""

    def compose_mapping_node(self, anchor: str | None) -> yaml.MappingNode:
        # Checked on the keys as written, before merge keys are expanded: overriding a merged key is legal.
        node = super().compose_mapping_node(anchor)
        seen: set[tuple[str, str]] = set()
        for key, _ in node.value:
            if not isinstance(key, yaml.ScalarNode):
                continue  # a collection as a key is refused later, by the safe constructor
            if (key.tag, key.value) in seen:
                raise yaml.composer.ComposerError(None, None, f"duplicate key {key.value!r}", key.start_mark)
            seen.add((key.tag, key.value))
        return node


@dataclass(frozen=True)
class PRTaskContract:
    """Parsed `agora_task:` block from a GitHub Issue or Pull Request body."""

    task_id: str
    goal_id: str
    repo: str
    domain: str
    target_epistemic_tier: str
    execution_mode: ExecutionMode
    preferred_harness: str
    touched_paths: tuple[str, ...]
    auto_merge_eligible: bool
    verification_kind: str | None = None
    # Both optional, and only with a verification_kind: together they let `agora-ctl loop plan` name the pairing.
    task_type: str | None = None
    review_dir: str | None = None


@dataclass(frozen=True)
class DispatchPlan:
    """Executable dispatch plan targeting Disk-2 isolated worktrees."""

    accepted: bool
    reason: str
    worktree_dir: Path | None
    command_preview: str
    requires_human_merge: bool


def parse_pr_task_contract(markdown_body: str) -> PRTaskContract:
    """Extract and validate an `agora_task` YAML block from a PR/Issue description."""
    if not isinstance(markdown_body, str):
        raise ValueError(f"the PR body must be a string, got {type(markdown_body).__name__}")
    m = _YAML_BLOCK_RE.search(markdown_body)
    raw_yaml = m.group(1) if m else markdown_body
    try:
        parsed: Any = yaml.load(raw_yaml, Loader=_UniqueKeyLoader)
    except (yaml.YAMLError, AttributeError, IndexError, KeyError, TypeError, RecursionError) as exc:
        # PyYAML leaks plain Python errors on a badly tagged scalar (`!!bool foo`) or a very deep nesting.
        raise ValueError(f"invalid YAML in the PR body: {exc}") from exc
    if not isinstance(parsed, dict) or "agora_task" not in parsed:
        raise ValueError("PR body does not contain a valid 'agora_task:' YAML contract")
    task = parsed["agora_task"]
    if not isinstance(task, dict):
        raise ValueError(f"'agora_task' must be a mapping, got {type(task).__name__}")
    for wrong, right in _MISSPELT_FIELDS.items():
        if wrong in task:
            raise ValueError(f"unknown key '{wrong}' in agora_task: did you mean '{right}'?")
    mode = str(task.get("execution_mode", "single_harness"))
    if mode not in ("single_harness", "cas_factory", "cs_interactive", "xdeer_research"):
        raise ValueError(f"Unsupported execution_mode '{mode}'")
    verification_kind = None
    if "verification_kind" in task:
        verification_kind = task["verification_kind"]
        if not isinstance(verification_kind, str) or verification_kind not in VERIFICATION_LEVELS:
            raise ValueError(
                f"Unsupported verification_kind {verification_kind!r} (allowed: {', '.join(VERIFICATION_LEVELS)})"
            )
    task_type = None
    if "task_type" in task:
        task_type = task["task_type"]
        if not isinstance(task_type, str) or task_type not in TASK_TYPES:
            raise ValueError(f"Unsupported task_type {task_type!r} (allowed: {', '.join(TASK_TYPES)})")
    review_dir = None
    if "review_dir" in task:
        review_dir = task["review_dir"]
        if not isinstance(review_dir, str) or not review_dir.strip():
            raise ValueError(f"review_dir must be a non-empty string, got {review_dir!r}")
        check_review_dir(review_dir)  # the rule of the pairing; the value itself is kept as written
    if (task_type is not None or review_dir is not None) and verification_kind is None:
        raise ValueError("task_type and review_dir need verification_kind: a pairing needs all of them")
    # A list: a bare string would be read one character at a time and slip past the path firewall.
    touched_paths = task.get("touched_paths", [])
    if not isinstance(touched_paths, list):
        raise ValueError(f"touched_paths must be a list of paths, got {type(touched_paths).__name__}")
    return PRTaskContract(
        task_id=str(task["id"]),
        goal_id=str(task.get("goal_id", "")),
        repo=str(task["repo"]),
        domain=str(task.get("domain", "general_code")),
        target_epistemic_tier=str(task.get("target_epistemic_tier", "X")),
        execution_mode=mode,  # type: ignore[arg-type]
        preferred_harness=str(task.get("preferred_harness", "auto")),
        touched_paths=tuple(str(p) for p in touched_paths),
        auto_merge_eligible=bool(task.get("auto_merge_eligible", False)),
        verification_kind=verification_kind,
        task_type=task_type,
        review_dir=review_dir,
    )


def plan_pr_dispatch(
    contract: PRTaskContract,
    *,
    goal_register: GoalRegister,
    worktrees_root: Path,
) -> DispatchPlan:
    """Validate Goal Register membership, Path Firewall, and construct isolated Disk-2 worktree command."""
    if not isinstance(contract, PRTaskContract):
        raise ValueError(f"contract must be a PRTaskContract, got {type(contract).__name__}")
    if not isinstance(goal_register, GoalRegister):
        raise ValueError(f"goal_register must be a GoalRegister, got {type(goal_register).__name__}")
    worktrees_root = require_path(worktrees_root, "worktrees_root")
    if not isinstance(contract.touched_paths, (tuple, list)) or not all(
        isinstance(path, str) for path in contract.touched_paths
    ):
        raise ValueError("contract.touched_paths must be a tuple or list of strings")
    if not all(isinstance(field, str) for field in (contract.task_id, contract.goal_id, contract.repo)):
        raise ValueError("contract.task_id, goal_id and repo must be strings")
    if not contract.goal_id or goal_register.get(contract.goal_id) is None:
        return DispatchPlan(
            accepted=False,
            reason=f"Rejected by Elenchus skill-goal-management: unknown or missing goal_id '{contract.goal_id}'",
            worktree_dir=None,
            command_preview="",
            requires_human_merge=True,
        )

    guarded = list(contract.touched_paths)
    if contract.review_dir is not None:
        # The verifier writes there, so the firewall covers it too. Normalised first: the firewall sees
        # `agora-wiki\\raw` as `agora-wiki//raw` and would miss the marker.
        guarded.append(check_review_dir(contract.review_dir))
    for rel_path in guarded:
        blocked, msg = is_protected_path(rel_path)
        if blocked:
            return DispatchPlan(
                accepted=False,
                reason=msg,
                worktree_dir=None,
                command_preview="",
                requires_human_merge=True,
            )

    if contract.execution_mode == "xdeer_research":
        # Fail closed: no research runner is installed, and its output would land in
        # agora-wiki/raw/, which agents may never mutate (Rule R-82).
        return DispatchPlan(
            accepted=False,
            reason="Rejected: execution_mode 'xdeer_research' has no installed runner and writes to agora-wiki/raw/ (human-only, Rule R-82)",
            worktree_dir=None,
            command_preview="",
            requires_human_merge=True,
        )

    if contract.execution_mode == "single_harness" and contract.preferred_harness not in SINGLE_HARNESSES:
        return DispatchPlan(
            accepted=False,
            reason=f"Rejected: unknown preferred_harness '{contract.preferred_harness}' (allowed: {', '.join(SINGLE_HARNESSES)})",
            worktree_dir=None,
            command_preview="",
            requires_human_merge=True,
        )

    repo_slug = contract.repo.replace("/", "__")
    subdir = {
        "cas_factory": "cas",
        "cs_interactive": "cs",
        "single_harness": "hermes",
        "xdeer_research": "hermes",
    }[contract.execution_mode]
    wt_dir = worktrees_root / subdir / repo_slug / contract.task_id

    if contract.execution_mode == "cas_factory":
        cmd = f"cas -w 3 --record --worktree-root {wt_dir}"
    elif contract.execution_mode == "cs_interactive":
        prog = "claude" if contract.preferred_harness in ("auto", "claude") else contract.preferred_harness
        cmd = f"cs -p '{prog}'  # worktree: {wt_dir}"
    else:
        harness = "hermes" if contract.preferred_harness == "auto" else contract.preferred_harness
        cmd = f"{harness}  # worktree: {wt_dir}"

    # Tier A claims or .github/ touches ALWAYS require explicit human merge
    touches_github = any(".github/" in p for p in contract.touched_paths)
    requires_human = (contract.target_epistemic_tier == "A") or touches_github or (not contract.auto_merge_eligible)

    return DispatchPlan(
        accepted=True,
        reason=f"Accepted under Goal {contract.goal_id} ({contract.execution_mode})",
        worktree_dir=wt_dir,
        command_preview=cmd,
        requires_human_merge=requires_human,
    )


def authorize_amcp_decision(sender_kind: ParticipantKind, event_type: str) -> tuple[bool, str]:
    """Enforce human-only sovereignty on `io.hivemind.amcp.dev.decision` events."""
    if event_type == "io.hivemind.amcp.dev.decision" and sender_kind != "human_researcher":
        return False, f"Forbidden: sender_kind='{sender_kind}' cannot emit '{event_type}' (human_researcher only)"
    return True, "authorized"
