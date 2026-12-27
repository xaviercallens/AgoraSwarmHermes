"""Read a Lean 4 source without running Lean: declarations, comment-free text, statements, and the local closure of a statement.

Everything here is a syntactic reading. A name that a token could mean in several ways is reported as ambiguous and counted, so the
numbers are upper bounds that a human confirms. Nothing here type-checks anything.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import re

KINDS = ("theorem", "lemma", "def", "abbrev", "structure", "class", "inductive", "instance", "axiom", "opaque", "example")
DATA_KINDS = ("def", "abbrev", "structure", "class", "inductive", "instance", "opaque")
PROOF_KINDS = ("theorem", "lemma", "example")

_MODIFIERS = r"(?:(?:private|protected|noncomputable|unsafe|partial|nonrec)\s+)*"
_DECL = re.compile(rf"^(?:@\[[^\n]*?\]\s*)?{_MODIFIERS}(?P<kind>{'|'.join(KINDS)})\b[ \t]*(?P<name>[^\s:({{\[⦃]+)?")
_COMMAND = re.compile(
    r"^(?:@\[|namespace\b|section\b|end\b|open\b|variable\b|universe\b|set_option\b|attribute\b|import\b|export\b|#\w+|macro\b|syntax\b|"
    r"notation\b|infix\b|local\b|scoped\b|deriving\b|mutual\b|initialize\b|"
    rf"{_MODIFIERS}(?:{'|'.join(KINDS)})\b)"
)
_NAMESPACE = re.compile(r"^namespace\s+(\S+)")
_SECTION = re.compile(r"^section\b[ \t]*(\S*)")
_END = re.compile(r"^end\b[ \t]*(\S*)")
_IDENT = re.compile(r"[^\W\d][\w'!?]*(?:\.[^\W\d][\w'!?]*)*")
_BRACKETS = {"(": ")", "[": "]", "{": "}", "⟨": "⟩", "⦃": "⦄"}


@dataclass(frozen=True)
class Decl:
    """One top-level declaration: `name` is fully qualified, lines are 1-based and inclusive, `text` has no comments."""

    kind: str
    name: str
    short: str
    start: int
    end: int
    text: str
    doc: str
    file: str


def strip_comments(source: str) -> str:
    """Blank out `--` and nested `/- -/` comments (and doc comments), keeping every newline and column. String literals are kept."""
    out: list[str] = []
    i, n, depth = 0, len(source), 0
    while i < n:
        c = source[i]
        if source.startswith("/-", i):
            depth += 1
            out.append("  ")
            i += 2
        elif depth > 0 and source.startswith("-/", i):
            depth -= 1
            out.append("  ")
            i += 2
        elif depth > 0:
            out.append("\n" if c == "\n" else " ")
            i += 1
        elif c == '"':
            j = i + 1
            while j < n and source[j] != '"':
                j += 2 if source[j] == "\\" else 1
            out.append(source[i : j + 1])
            i = j + 1
        elif source.startswith("--", i):
            j = source.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _doc_before(lines: list[str], start_idx: int, floor_idx: int) -> str:
    """The comment block that ends just above a declaration (`/-- … -/` or consecutive `--` lines), or ''."""
    gap = "\n".join(lines[floor_idx:start_idx]).rstrip()
    blocks = list(re.finditer(r"/-[-!]?(.*?)-/", gap, re.S))
    if blocks and re.fullmatch(r"\s*(?:@\[[^\n]*\]\s*)?", gap[blocks[-1].end() :]):
        return " ".join(blocks[-1].group(1).split())
    tail: list[str] = []
    for line in reversed(gap.splitlines()):
        stripped = line.strip()
        if not stripped.startswith("--"):
            break
        tail.append(stripped.lstrip("-").strip())
    return " ".join(reversed(tail))


def parse_decls(source: str, *, file: str = "") -> list[Decl]:
    """Top-level declarations of a Lean 4 file, with namespace-qualified names. A declaration ends at the next command at column 0."""
    original = source.splitlines()
    clean = strip_comments(source).splitlines()
    namespaces: list[str] = []
    scopes: list[tuple[str, str]] = []  # (kind, name) of open namespace/section blocks, in order
    starts: list[tuple[int, str, str, str]] = []  # (line index, kind, qualified, short)
    for idx, line in enumerate(clean):
        if not line or line[0].isspace():
            continue
        ns = _NAMESPACE.match(line)
        if ns:
            namespaces.extend(ns.group(1).split("."))
            scopes.append(("namespace", ns.group(1)))
            continue
        sec = _SECTION.match(line)
        if sec:
            scopes.append(("section", sec.group(1)))
            continue
        end = _END.match(line)
        if end:
            if scopes:
                kind, name = scopes.pop()
                if kind == "namespace":
                    del namespaces[len(namespaces) - len(name.split(".")) :]
            continue
        decl = _DECL.match(line)
        if decl:
            short = decl.group("name") or f"{decl.group('kind')}@L{idx + 1}"
            qualified = short[len("_root_.") :] if short.startswith("_root_.") else ".".join([*namespaces, short])
            starts.append((idx, decl.group("kind"), qualified, short))
    result: list[Decl] = []
    floor = 0
    for pos, (idx, kind, qualified, short) in enumerate(starts):
        stop = len(clean)
        for j in range(idx + 1, len(clean)):
            if clean[j] and not clean[j][0].isspace() and _COMMAND.match(clean[j]):
                stop = j
                break
        while stop > idx + 1 and not clean[stop - 1].strip():
            stop -= 1
        result.append(
            Decl(kind, qualified, short, idx + 1, stop, "\n".join(clean[idx:stop]), _doc_before(original, idx, floor), file)
        )
        floor = stop
        _ = pos
    return result


def statement_text(decl: Decl) -> str:
    """What a reader must understand to read the claim: a theorem's signature (up to its top-level `:=`), any other declaration in full."""
    if decl.kind not in PROOF_KINDS:
        return decl.text
    depth = 0
    text = decl.text
    for i, c in enumerate(text):
        if c in _BRACKETS:
            depth += 1
        elif c in _BRACKETS.values():
            depth -= 1
        elif depth == 0 and text.startswith(":=", i):
            return text[:i]
    return text


def identifiers(text: str) -> list[str]:
    return _IDENT.findall(text)


def _resolve(token: str, by_name: dict[str, list[Decl]], by_suffix: dict[str, list[Decl]]) -> list[Decl]:
    """Local declarations a token may mean: exact qualified name, qualified-name suffix, then the token without its leading components."""
    if token in by_name:
        return by_name[token]
    parts = token.split(".")
    for k in range(len(parts)):
        hits = by_suffix.get(".".join(parts[k:]), [])
        if hits:
            return hits
    return []


def local_closure(decls: list[Decl], roots: list[str]) -> dict:
    """Local declarations that the statements of `roots` rely on, by a syntactic walk.

    A root is a qualified or short name. Roots and every local definition they mention (and, recursively, every local definition in
    those definitions' bodies) are included. A local theorem mentioned inside a statement is listed as a lemma and followed through its own
    statement only. `ambiguous` lists tokens that could mean several declarations: all of them are included, so the count is an upper bound.
    """
    by_name: dict[str, list[Decl]] = {}
    by_suffix: dict[str, list[Decl]] = {}
    for d in decls:
        by_name.setdefault(d.name, []).append(d)
        parts = d.name.split(".")
        for k in range(len(parts)):
            by_suffix.setdefault(".".join(parts[k:]), []).append(d)
    seen: dict[str, Decl] = {}
    ambiguous: dict[str, list[str]] = {}
    unresolved: list[str] = []
    queue: deque[Decl] = deque()
    for root in roots:
        hits = _resolve(root, by_name, by_suffix)
        if not hits:
            unresolved.append(root)
        for d in hits:
            if d.name not in seen:
                seen[d.name] = d
                queue.append(d)
    root_names = set(seen)
    while queue:
        d = queue.popleft()
        for token in dict.fromkeys(identifiers(statement_text(d))):
            hits = _resolve(token, by_name, by_suffix)
            if len(hits) > 1:
                ambiguous[token] = sorted(h.name for h in hits)
            for h in hits:
                if h.name not in seen:
                    seen[h.name] = h
                    queue.append(h)
    definitions = [d for d in seen.values() if d.kind in DATA_KINDS]
    lemmas = [d for d in seen.values() if d.kind in PROOF_KINDS and d.name not in root_names]
    return {
        "roots": sorted(root_names),
        "unresolved_roots": unresolved,
        "definitions": [{"name": d.name, "kind": d.kind, "file": d.file, "line": d.start, "root": d.name in root_names} for d in definitions],
        "lemmas_in_statements": [{"name": d.name, "file": d.file, "line": d.start} for d in lemmas],
        "ambiguous_tokens": ambiguous,
        "definition_count": len(definitions),
    }
