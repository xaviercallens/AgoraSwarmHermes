"""Multi-OS configuration, Disk-2 storage layout, and non-negotiable path firewall."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import platform


PROTECTED_PATH_MARKERS: tuple[str, ...] = (
    "/opt/hivemind/t4",
    ".claude/settings.json",
    "agora-wiki/raw",
    "corpus/manifest.json",
)


@dataclass(frozen=True)
class AgoraPaths:
    """Resolved filesystem paths honoring Disk-2 offload on Linux and native paths on macOS."""

    control_root: Path
    repo_root: Path
    wiki_root: Path
    worktrees_root: Path
    stores_root: Path
    nightly_root: Path
    logs_root: Path
    gpu_lease_file: Path

    @classmethod
    def resolve(cls, *, control_root: Path | None = None) -> AgoraPaths:
        if control_root is not None:
            root = control_root.expanduser().resolve()
        elif os.environ.get("AGORA_CONTROL_ROOT"):
            root = Path(os.environ["AGORA_CONTROL_ROOT"]).expanduser().resolve()
        elif platform.system() == "Darwin":
            root = (Path.home() / "Library" / "Application Support" / "agora-hermes").resolve()
        elif Path("/mnt/disks/disk-socrateai-local-1").exists():
            root = Path("/mnt/disks/disk-socrateai-local-1/agora_control")
        elif Path("/mnt/data").exists():
            root = Path("/mnt/data/agora_control")
        else:
            root = (Path.home() / ".local" / "share" / "agora_control").resolve()

        explicit = control_root is not None or bool(os.environ.get("AGORA_CONTROL_ROOT"))
        candidate_repo = root / "repo"
        checkout_root = Path(__file__).resolve().parents[2]
        if not explicit and not candidate_repo.exists() and (checkout_root / "pyproject.toml").exists():
            resolved_repo = checkout_root
        else:
            resolved_repo = candidate_repo

        lease_default = Path("/mnt/disks/disk-socrateai-local-1/gpu_lease/t4.lock")
        lease_path = Path(os.environ.get("AGORA_GPU_LEASE_FILE", str(lease_default)))
        return cls(
            control_root=root,
            repo_root=resolved_repo,
            wiki_root=root / "agora-wiki",
            worktrees_root=root / "worktrees",
            stores_root=root / "stores",
            nightly_root=root / "nightly",
            logs_root=root / "logs",
            gpu_lease_file=lease_path,
        )


def is_protected_path(target: str | Path, *, allow_manifest_append: bool = False) -> tuple[bool, str]:
    """Return (blocked, reason) if an autonomous agent attempts to mutate a protected path (Rule R-82)."""
    normalized = str(Path(target).expanduser()).replace("\\", "/")
    for marker in PROTECTED_PATH_MARKERS:
        if marker == "corpus/manifest.json" and allow_manifest_append:
            continue
        if marker in normalized:
            return True, f"Refused by Elenchus Rule R-82 / Path Firewall: protected marker '{marker}' in '{normalized}'"
    return False, ""
