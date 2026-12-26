"""One comparison of two diffs, file by file and hunk-aware (shared by the control-center tools).

The live tools of loops 1 and 2 compared two diffs by their sorted ``+``/``-`` lines, dropping every line that
starts with ``---`` or ``+++``.  That dropped real changes (a removed Lean comment ``-- x`` is the diff line
``--- x``), lost the file names and read a missing patch as an empty one.  Here a diff is a sorted list of
``(file, status, previous name, patch without hunk line numbers)`` (:func:`agora_control.junior_loop.file_changes`),
and a file without a patch (binary, too large) makes the two diffs not comparable: ``None``, never "equal".
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from agora_control import junior_loop as jl


def unified_diff_files(text: str) -> list[dict[str, Any]]:
    """The files of a ``git diff`` text in the shape of GitHub's ``files`` answers (``filename``, ``status``,
    ``previous_filename``, ``patch`` from the first ``@@`` line).  A file section with no hunk gets no ``patch``."""
    out: list[dict[str, Any]] = []
    sections = [s for s in ("\n" + text).split("\ndiff --git ")[1:]]
    for sec in sections:
        lines = sec.splitlines()
        old = new = None
        rename_from = rename_to = None
        hunk_at = None
        for i, line in enumerate(lines):
            if line.startswith("@@"):
                hunk_at = i
                break
            if line.startswith("--- "):
                old = line[4:].strip()
            elif line.startswith("+++ "):
                new = line[4:].strip()
            elif line.startswith("rename from "):
                rename_from = line[len("rename from "):].strip()
            elif line.startswith("rename to "):
                rename_to = line[len("rename to "):].strip()
        head = lines[0].split(" b/", 1) if lines else ["", ""]
        a_name = old[2:] if old and old.startswith("a/") else None
        b_name = new[2:] if new and new.startswith("b/") else None
        if old == "/dev/null":
            status, name, prev = "added", b_name, ""
        elif new == "/dev/null":
            status, name, prev = "removed", a_name, ""
        elif rename_from and rename_to:
            status, name, prev = "renamed", rename_to, rename_from
        else:
            status, name, prev = "modified", b_name or (head[1] if len(head) > 1 else ""), ""
        row: dict[str, Any] = {"filename": name or "", "status": status}
        if prev:
            row["previous_filename"] = prev
        if hunk_at is not None:
            row["patch"] = "\n".join(lines[hunk_at:])
        out.append(row)
    return out


def same_change(a: Sequence[Mapping[str, Any]] | None, b: Sequence[Mapping[str, Any]] | None) -> bool | None:
    """True when the two file lists hold the same change, False when they differ, None when they cannot be
    compared (a list could not be read, is empty, or has a file without a patch)."""
    left, right = jl.file_changes(a), jl.file_changes(b)
    if left is None or right is None or not left or not right:
        return None
    return left == right
