"""One comparison of two diffs, file by file (shared by the control-center tools).

The live tools of loops 1 and 2 compared two diffs by their sorted ``+``/``-`` lines, dropping every line that
starts with ``---`` or ``+++``.  That dropped real changes (a removed Lean comment ``-- x`` is the diff line
``--- x``), lost the file names and read a missing patch as an empty one.  Here a diff is, for each file, its name,
status, previous name and its changed lines **in order** (every ``+`` or ``-`` line of its hunks: the hunk line
numbers and the context lines are not compared, so an update of the base branch that moved or touched the lines
around a change keeps the change).  A file without a patch (binary, too large) makes the two diffs not comparable:
``None``, never "equal".  Checked on loop 1: the 39 frontier PRs against their validated patches all compare equal.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any



def unified_diff_files(text: str) -> list[dict[str, Any]]:
    """The files of a ``git diff`` text in the shape of GitHub's ``files`` answers (``filename``, ``status``,
    ``previous_filename``, ``patch`` from the first ``@@`` line).  A file section with no hunk gets no ``patch``."""
    out: list[dict[str, Any]] = []
    sections = [s for s in ("\n" + text).split("\ndiff --git ")[1:]]
    for sec in sections:
        lines = sec.split("\n")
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


def changed_lines(files: Sequence[Mapping[str, Any]] | None) -> list[tuple[str, str, str, tuple[str, ...]]] | None:
    """(file, status, previous name, its changed lines in order) of each file of a GitHub ``files`` answer, sorted;
    None when the answer could not be read or a file has no patch."""
    if not isinstance(files, Sequence) or isinstance(files, str):
        return None
    out = []
    for f in files:
        if not isinstance(f, Mapping) or not isinstance(f.get("patch"), str):
            return None
        # split on "\n" only: splitlines() also cuts at U+2028 and other separators inside a line, and would drop
        # the part of a changed line after one
        lines = tuple(line for line in f["patch"].split("\n") if line[:1] in ("+", "-"))
        out.append((str(f.get("filename")), str(f.get("status")), str(f.get("previous_filename") or ""), lines))
    return sorted(out)


def same_change(a: Sequence[Mapping[str, Any]] | None, b: Sequence[Mapping[str, Any]] | None) -> bool | None:
    """True when the two file lists hold the same changed lines, file by file; False when they differ; None when they
    cannot be compared (a list could not be read, is empty, or has a file without a patch)."""
    left, right = changed_lines(a), changed_lines(b)
    if left is None or right is None or not left or not right:
        return None
    return left == right
