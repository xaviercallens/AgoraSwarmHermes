"""Statement lock for Lean 4 sources that also covers the definitions a statement rests on.

Comparing the text of a theorem is not enough: `theorem t (n : Nat) : Good n` keeps its text when `Good` is replaced by
something trivial, and the kernel accepts the proof. Here the caller gives the locked *context* too (definitions, imports,
namespaces, notations), and a candidate may add to it only proofs and helper definitions whose names the locked text does
not use.

This is a check of the text, made before Lean runs. It is deliberately strict (an equivalent but differently written
definition is refused) and it does not elaborate anything. The check on elaborated terms is `lake comparator`; see
`comparator/README.md`.
"""

from __future__ import annotations

from dataclasses import dataclass
import re

_COMMANDS = (
    "theorem", "lemma", "example", "def", "abbrev", "structure", "class", "inductive", "coinductive",
    "instance", "opaque", "axiom", "constant", "notation", "notation3", "infix", "infixl", "infixr", "prefix",
    "postfix", "macro", "macro_rules", "syntax", "declare_syntax_cat", "elab", "elab_rules", "simproc",
    "dsimproc", "initialize", "builtin_initialize", "run_cmd", "run_elab", "run_meta", "import", "open",
    "export", "namespace", "section", "end", "mutual", "variable", "variables", "universe", "universes",
    "set_option", "attribute", "alias", "include", "omit", "unseal", "seal", "unif_hint", "add_decl_doc",
)
_MODIFIER = r"(?:@\[[^\]]*\]|(?<![\w.'«])(?:private|protected|public|noncomputable|partial|unsafe|scoped|local|meta)(?![\w']))\s*"
_COMMAND_RE = re.compile(
    rf"(?P<mods>(?:{_MODIFIER})*)(?:(?<![\w.'«])(?P<kw>{'|'.join(sorted(_COMMANDS, key=len, reverse=True))})(?![\w'!?])|(?P<hash>#\w+))"
)
_PROOFS = frozenset({"theorem", "lemma", "example"})
_HELPERS = frozenset({"def", "abbrev", "structure", "inductive"})
_HARMLESS_OPTIONS = frozenset({"maxHeartbeats", "maxRecDepth"})
_NAME_RE = re.compile(r"\s*([^\s:({\[⦃]+)")
_WORD_RE = re.compile(r"[^\W\d][\w'!?]*")


@dataclass(frozen=True)
class LeanCommand:
    """One top-level command: its keyword, the name it declares ('' if none), its modifiers and its normalized text."""

    keyword: str
    name: str
    modifiers: str
    text: str


def strip_lean_comments(source: str) -> str:
    """Blank out comments as Lean reads them (block comments nest; `--` and `/-` inside a string are text), keeping lines."""
    out: list[str] = []
    i, n = 0, len(source)
    while i < n:
        two = source[i : i + 2]
        if two == "--":
            while i < n and source[i] != "\n":
                i += 1
        elif two == "/-":
            depth, i = 1, i + 2
            out.append(" ")
            while i < n and depth:
                two = source[i : i + 2]
                if two in ("/-", "-/"):
                    depth += 1 if two == "/-" else -1
                    i += 2
                else:
                    if source[i] == "\n":
                        out.append("\n")
                    i += 1
        elif source[i] == '"':
            end = _string_end(source, i)
            out.append(source[i:end])
            i = end
        elif source[i] == "'" and (m := re.compile(r"'(?:\\.[^']*|[^\\'])'").match(source, i)):
            out.append(m.group(0))
            i = m.end()
        else:
            out.append(source[i])
            i += 1
    return "".join(out)


def _string_end(source: str, start: int) -> int:
    """Index just after the string literal that opens at `start` (raw strings `r"…"` and `r#"…"#` included)."""
    raw = re.search(r"(?<![\w.'])r(#*)$", source[max(0, start - 16) : start])
    if raw:
        close = source.find('"' + raw.group(1), start + 1)
        return len(source) if close < 0 else close + 1 + len(raw.group(1))
    i = start + 1
    while i < len(source) and source[i] != '"':
        i += 2 if source[i] == "\\" else 1
    return min(i + 1, len(source))


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def lean_commands(source: str) -> list[LeanCommand]:
    """Split a source into its commands. Command keywords are reserved in Lean, so they are found anywhere in a line."""
    clean = strip_lean_comments(source)
    marks = list(_COMMAND_RE.finditer(clean))
    out: list[LeanCommand] = []
    if marks and clean[: marks[0].start()].strip():
        out.append(LeanCommand("?", "", "", _squash(clean[: marks[0].start()])))
    for index, mark in enumerate(marks):
        body = clean[mark.end() : marks[index + 1].start() if index + 1 < len(marks) else len(clean)]
        name = _NAME_RE.match(body)
        out.append(
            LeanCommand(
                keyword=mark.group("kw") or mark.group("hash"),
                name=name.group(1) if name else "",
                modifiers=_squash(mark.group("mods")),
                text=_squash(clean[mark.start() : mark.end()] + body),
            )
        )
    return out


def locked_theorem_name(source: str) -> str:
    """Full name of the first theorem of a source, with the namespaces open around it ('' if there is none)."""
    scopes: list[str] = []
    for cmd in lean_commands(source):
        if cmd.keyword == "namespace":
            scopes.append(cmd.name)
        elif cmd.keyword in ("section", "mutual"):
            scopes.append("")
        elif cmd.keyword == "end" and scopes:
            scopes.pop()
        elif cmd.keyword in ("theorem", "lemma"):
            return ".".join([s for s in scopes if s] + [cmd.name])
    return ""


def unlocked_names(signature: str, candidate_source: str) -> list[str]:
    """Names that the statement uses and that the candidate itself declares: their meaning is in the candidate's hands."""
    used = set(_WORD_RE.findall(strip_lean_comments(signature)))
    declared = {c.name for c in lean_commands(candidate_source) if c.name and c.keyword in _HELPERS | {"class", "opaque", "axiom"}}
    return sorted(n for n in declared if n.rsplit(".", 1)[-1] in used)


def context_violations(expected_context: str, signature: str, candidate_source: str) -> list[str]:
    """Why the candidate does not keep the locked context (empty list: it does)."""
    locked = [c for c in lean_commands(expected_context) if c.keyword not in _PROOFS and not c.keyword.startswith("#")]
    used = set(_WORD_RE.findall(strip_lean_comments(signature)))
    for cmd in locked:
        used.update(_WORD_RE.findall(cmd.text))

    problems: list[str] = []
    position = 0
    seen_target = False
    for cmd in lean_commands(candidate_source):
        if position < len(locked) and cmd.text == locked[position].text:
            # After the locked theorem only the end of its scopes may follow: a definition placed later was not in force.
            if seen_target and cmd.keyword != "end":
                problems.append(f"'{cmd.text[:80]}' comes after the locked theorem")
            position += 1
            continue
        if cmd.keyword in ("theorem", "lemma"):
            seen_target = True
        if cmd.keyword == "end" and seen_target:
            continue
        reason = _extra_command_problem(cmd, used)
        if reason:
            problems.append(reason)
    problems.extend(f"missing or altered: '{c.text[:80]}'" for c in locked[position:])
    return problems


def _extra_command_problem(cmd: LeanCommand, used: set[str]) -> str:
    """Why a command that is not in the locked context is refused ('' if it cannot change what the statement says)."""
    if cmd.keyword in ("#print", "#check"):
        return ""
    if cmd.keyword == "set_option" and cmd.name in _HARMLESS_OPTIONS:
        return ""
    if cmd.keyword in _PROOFS or cmd.keyword in _HELPERS:
        if any(attribute.strip() != "simp" for attribute in re.findall(r"@\[([^\]]*)\]", cmd.modifiers)):
            return f"attribute not in the locked context: '{cmd.text[:80]}'"
        if cmd.keyword in _HELPERS and cmd.name.rsplit(".", 1)[-1] in used:
            return f"'{cmd.name}' is used by the locked text and declared differently: '{cmd.text[:80]}'"
        return ""
    return f"command not in the locked context: '{cmd.text[:80]}'"
