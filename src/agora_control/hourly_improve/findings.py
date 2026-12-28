"""One small defect found by a deterministic tool, never by the model.

The model is only asked to write the edit for a finding that ruff has already reported, with a fix ruff itself calls safe, in a rule that cannot
change what the program does.  After the edit, ruff is run again: the finding must be gone and nothing new may appear.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from agora_control import ow_autonomy as ow


@dataclass(frozen=True)
class Finding:
    file: str
    line: int
    end_line: int
    code: str
    message: str
    flagged: str  # the text of the flagged line, so that the key survives a shift of line numbers

    @property
    def key(self) -> str:
        return f"{self.file}:{self.code}:{hashlib.sha256(self.flagged.encode()).hexdigest()[:10]}"


RuffRunner = Callable[[Sequence[str], Path], tuple[int, str]]

# Folders and file names of verification scripts, receipts and frozen material: never edited by the loop, whatever the repository.
FROZEN_PARTS = frozenset({"verify", "verification", "verifier", "receipts", "receipt", "artifacts", "prereg", "preregistration", "repro", "frozen", "results", "data", "datasets", "corpus", "reference", "golden"})


def frozen_path(rel: str) -> bool:
    parts = [p.lower() for p in PurePosixPath(rel).parts]
    return any(p in FROZEN_PARTS or p.startswith(("verify_", "verification_", "receipt_")) for p in parts) or parts[-1].startswith(("verify", "check_"))


def parse_ruff(raw: str, root: Path, rules: Sequence[str]) -> list[Finding]:
    """Findings of the allowed rules that have a *safe* fix, in Python files that are not `__init__.py` and that the diff policy allows."""
    try:
        items = json.loads(raw or "[]")
    except json.JSONDecodeError:
        return []
    root = root.resolve()
    out: list[Finding] = []
    for it in items if isinstance(items, list) else []:
        code = str(it.get("code") or "")
        fix = it.get("fix") or {}
        if code not in rules or fix.get("applicability") != "safe":
            continue
        try:
            rel = str(PurePosixPath(Path(it["filename"]).resolve().relative_to(root)))
            ow.check_path_policy(rel)
        except (KeyError, ValueError, ow.PolicyViolation):
            continue
        if not rel.endswith(".py") or rel.endswith("__init__.py") or frozen_path(rel):
            continue
        row, end = int(it["location"]["row"]), int(it.get("end_location", {}).get("row", it["location"]["row"]))
        try:
            lines = (root / rel).read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        if not 1 <= row <= len(lines):
            continue
        out.append(Finding(rel, row, max(row, end), code, str(it.get("message", ""))[:200], lines[row - 1].strip()))
    return out


def scan(ruff: RuffRunner, root: Path, rules: Sequence[str], *, paths: Sequence[str] = (".",)) -> list[Finding]:
    """Run ruff on a tree (or on some paths) with only the allowed rules selected; the repository's own ignores still apply."""
    rc, out = ruff(["check", "--output-format", "json", "--no-cache", "--select", ",".join(rules), *paths], root)
    return parse_ruff(out, root, rules) if rc in (0, 1) else []


def count_all(ruff: RuffRunner, root: Path, paths: Sequence[str]) -> int | None:
    """Number of findings of the repository's own default rules on some files (None if ruff failed)."""
    rc, out = ruff(["check", "--output-format", "json", "--no-cache", *paths], root)
    if rc not in (0, 1):
        return None
    try:
        return len(json.loads(out or "[]"))
    except json.JSONDecodeError:
        return None


def choose(findings: Sequence[Finding], rules: Sequence[str], tried: Counter[str], *, max_tries: int = 2, blocked_files: set[str] | frozenset[str] = frozenset()) -> Finding | None:
    """The first finding in a fixed order (rule priority, file, line) that has not been tried `max_tries` times, in a file that is not blocked."""
    order = {code: i for i, code in enumerate(rules)}
    for f in sorted(findings, key=lambda f: (order.get(f.code, 99), f.file, f.line)):
        if tried[f.key] < max_tries and f.file not in blocked_files:
            return f
    return None


def target_gone(before: Finding, after: Sequence[Finding]) -> bool:
    """The reported finding no longer exists: no finding of that code in that file still flags the same text."""
    return not any(a.file == before.file and a.code == before.code and a.flagged == before.flagged for a in after)


def excerpt(root: Path, f: Finding, around: int = 12) -> str:
    lines = (root / f.file).read_text(encoding="utf-8").splitlines()
    lo, hi = max(1, f.line - around), min(len(lines), f.end_line + around)
    return "\n".join(lines[lo - 1 : hi])


SYSTEM = (
    "You edit one source file. You are given one defect reported by a linter. Make the smallest change that removes exactly that defect and changes "
    "nothing else: same behaviour, same formatting elsewhere. Reply only in the requested format."
)


def prompt(repo: str, f: Finding, text: str, version: str) -> str:
    return (
        f"Repository: {repo}\nFile: {f.file}\n"
        f"The linter (ruff {version}) reports rule {f.code} at line {f.line}: {f.message}\n\n"
        f"The file around that line:\n-----\n{text}\n-----\n\n"
        "Answer in EXACTLY this format and nothing else:\n"
        "TITLE: <short title>\nRATIONALE: <one sentence>\nFILE: " + f.file + "\n"
        "<<<<<<< SEARCH\n<the exact line or lines to change, copied from the file>\n=======\n<the corrected line or lines>\n>>>>>>> REPLACE\n"
        "The SEARCH text must be copied exactly from the file and be unique in it. Change only what the linter reports."
    )
