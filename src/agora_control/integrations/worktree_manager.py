"""Isolated Disk-2 Git Worktree Lifecycle Manager for Hermes, CAS, and Claude Squad (cs)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import subprocess


@dataclass(frozen=True)
class WorktreeInfo:
    """Metadata for an active managed git worktree."""

    path: Path
    branch: str
    head: str


def _git(repo_dir: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def create_isolated_worktree(
    *,
    repo_dir: Path,
    worktrees_root: Path,
    tool: str,
    task_id: str,
    base_ref: str = "HEAD",
) -> WorktreeInfo:
    """Create a dedicated branch and isolated git worktree on Disk 2."""
    safe_task = "".join(c if c.isalnum() or c in "-_" else "-" for c in task_id)
    branch = f"agora/{tool}/{safe_task}"
    wt_path = worktrees_root / tool / repo_dir.name / safe_task
    wt_path.parent.mkdir(parents=True, exist_ok=True)
    _git(repo_dir, "worktree", "add", "-b", branch, str(wt_path), base_ref)
    head = _git(wt_path, "rev-parse", "--short", "HEAD")
    return WorktreeInfo(path=wt_path, branch=branch, head=head)


def list_worktrees(repo_dir: Path) -> list[WorktreeInfo]:
    """List all worktrees registered on `repo_dir` via porcelain git output."""
    raw = _git(repo_dir, "worktree", "list", "--porcelain")
    entries: list[WorktreeInfo] = []
    cur_path: Path | None = None
    cur_head = ""
    cur_branch = ""
    for line in raw.splitlines() + [""]:
        if not line.strip():
            if cur_path is not None:
                entries.append(WorktreeInfo(path=cur_path, branch=cur_branch, head=cur_head))
            cur_path, cur_head, cur_branch = None, "", ""
            continue
        if line.startswith("worktree "):
            cur_path = Path(line.split(" ", 1)[1].strip())
        elif line.startswith("HEAD "):
            cur_head = line.split(" ", 1)[1].strip()[:12]
        elif line.startswith("branch "):
            cur_branch = line.split(" ", 1)[1].strip().removeprefix("refs/heads/")
    return entries


def remove_worktree(*, repo_dir: Path, wt_path: Path, delete_branch: str | None = None) -> None:
    """Safely remove an isolated worktree and optionally delete its merged/temporary branch."""
    _git(repo_dir, "worktree", "remove", "--force", str(wt_path))
    _git(repo_dir, "worktree", "prune")
    if delete_branch:
        _git(repo_dir, "branch", "-D", delete_branch)
