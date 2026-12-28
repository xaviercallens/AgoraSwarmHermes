"""Multi-Language `CodeNib` Manifest Indexer (`Python` + `Rust` + `Lean 4`) & Light In-Memory PPR.

Indexes source files incrementally by SHA-256 into `rusty-leveldb` / RunuX KV (`code:py:*`,
`code:rs:*`, `lean:*`, `graph:adj:*`), generating monotonic multi-resolution views (`L1 <= L2 <= L3`)
and running sub-10ms Personalized PageRank (HippoRAG 2 Light) with zero external graph DB required.
"""

from __future__ import annotations

import ast
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import re
from typing import Any

from agora_control.second_brain.version_c.runux_kv_client import InProcessRunuxKvStore, RunuxKvClient


@dataclass(frozen=True)
class CodeSymbolEntry:
    """Content-addressed multi-resolution code / Lean 4 symbol record."""

    ref_id: str
    repo: str
    rel_path: str
    lang: str  # "python" | "rust" | "lean4"
    symbol: str
    kind: str
    line_start: int
    line_end: int
    content_sha256: str
    l1_signature: str
    l2_skeleton: str
    l3_source: str
    dependencies: tuple[str, ...]
    epistemic_tier: str = "X"
    receipt_sha256: str = ""

    def render(self, level: str = "L1") -> str:
        lvl = level.upper()
        if lvl == "L3":
            return self.l3_source
        if lvl == "L2":
            return self.l2_skeleton
        return self.l1_signature


def _approx_tokens(text: str) -> int:
    return max(1, int(len(text.split()) * 1.35))


def _ensure_monotonic_views(l1: str, l2: str, l3: str) -> tuple[str, str, str]:
    """Guarantee token monotonicity `len(L1) <= len(L2) <= len(L3)` (Theorem 7.10)."""
    clean_l3 = l3.strip() or l2.strip() or l1.strip()
    clean_l2 = l2.strip() if len(l2.strip()) <= len(clean_l3) else clean_l3
    clean_l1 = l1.strip() if len(l1.strip()) <= len(clean_l2) else clean_l2
    return clean_l1, clean_l2, clean_l3


def extract_python_symbols(source: str, rel_path: str, *, repo: str = "repo") -> list[CodeSymbolEntry]:
    """Deterministically extract Python classes, functions, imports, and calls via stdlib `ast`."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []

    lines = source.splitlines()
    file_imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                file_imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            file_imports.append(node.module)

    entries: list[CodeSymbolEntry] = []
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        start = node.lineno
        end = getattr(node, "end_lineno", start) or start
        body_src = "\n".join(lines[start - 1 : end])
        doc = (ast.get_docstring(node) or "").splitlines()[0].strip() if ast.get_docstring(node) else ""
        calls: set[str] = set()
        for sub in ast.walk(node):
            if isinstance(sub, ast.Call):
                if isinstance(sub.func, ast.Name):
                    calls.add(sub.func.id)
                elif isinstance(sub.func, ast.Attribute):
                    calls.add(sub.func.attr)

        if isinstance(node, ast.ClassDef):
            methods = [
                n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]
            kind = "class"
            l1 = f"[py] class {node.name} ({rel_path}:{start})"
            l2 = f"class {node.name}:  # {doc}\n  methods: {', '.join(methods[:12])}"
        else:
            args = [a.arg for a in node.args.args]
            kind = "function"
            l1 = f"[py] def {node.name}({', '.join(args)}) ({rel_path}:{start})"
            l2 = f"def {node.name}({', '.join(args)}):  # {doc}\n  calls: {', '.join(sorted(calls)[:10])}"

        l1, l2, l3 = _ensure_monotonic_views(l1, l2, body_src)
        deps = tuple(sorted(set(file_imports) | calls))
        sha = hashlib.sha256(body_src.encode("utf-8")).hexdigest()[:16]
        ref_id = f"code:py:{repo}:{rel_path}::{node.name}"
        entries.append(
            CodeSymbolEntry(
                ref_id=ref_id,
                repo=repo,
                rel_path=rel_path,
                lang="python",
                symbol=node.name,
                kind=kind,
                line_start=start,
                line_end=end,
                content_sha256=sha,
                l1_signature=l1,
                l2_skeleton=l2,
                l3_source=l3,
                dependencies=deps,
            )
        )
    return entries


_RUST_ITEM_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?"
    r"(fn|struct|enum|trait|impl)\s+([A-Za-z_][A-Za-z0-9_]*)",
)
_RUST_USE_RE = re.compile(r"^\s*use\s+([^;]+);")
_RUST_CALL_RE = re.compile(r"\b([a-z_][A-Za-z0-9_]{2,})\s*\(")


def extract_rust_symbols(source: str, rel_path: str, *, repo: str = "repo") -> list[CodeSymbolEntry]:
    """Extract Rust `fn`, `struct`, `enum`, `trait`, and `impl` declarations with `L1`/`L2`/`L3` views."""
    lines = source.splitlines()
    uses = [m.group(1).strip() for line in lines if (m := _RUST_USE_RE.match(line))]
    entries: list[CodeSymbolEntry] = []

    i = 0
    while i < len(lines):
        m = _RUST_ITEM_RE.match(lines[i])
        if not m:
            i += 1
            continue
        kind, name = m.group(1), m.group(2)
        start = i + 1
        depth = 0
        saw_brace = False
        j = i
        while j < len(lines):
            depth += lines[j].count("{") - lines[j].count("}")
            if "{" in lines[j]:
                saw_brace = True
            if saw_brace and depth <= 0:
                break
            if not saw_brace and lines[j].rstrip().endswith(";"):
                break
            j += 1
        end = min(len(lines), j + 1)
        body_src = "\n".join(lines[i:end])
        sig_line = lines[i].strip()
        calls = sorted({c for c in _RUST_CALL_RE.findall(body_src) if c != name})
        l1 = f"[rs] {kind} {name} ({rel_path}:{start})"
        l2 = f"{sig_line}\n  // calls: {', '.join(calls[:10])}"
        l1, l2, l3 = _ensure_monotonic_views(l1, l2, body_src)
        deps = tuple(sorted(set(uses[:12]) | set(calls[:12])))
        sha = hashlib.sha256(body_src.encode("utf-8")).hexdigest()[:16]
        ref_id = f"code:rs:{repo}:{rel_path}::{kind}:{name}:{start}"
        entries.append(
            CodeSymbolEntry(
                ref_id=ref_id,
                repo=repo,
                rel_path=rel_path,
                lang="rust",
                symbol=name,
                kind=kind,
                line_start=start,
                line_end=end,
                content_sha256=sha,
                l1_signature=l1,
                l2_skeleton=l2,
                l3_source=l3,
                dependencies=deps,
            )
        )
        i = max(i + 1, end)
    return entries


_LEAN_DECL_RE = re.compile(
    r"^\s*(?:private\s+)?(theorem|lemma|def|structure|inductive)\s+([A-Za-z_][A-Za-z0-9_']*)"
)
_LEAN_IMPORT_RE = re.compile(r"^\s*import\s+([A-Za-z0-9_.]+)")
_LEAN_NS_RE = re.compile(r"^\s*namespace\s+([A-Za-z0-9_.]+)")
_LEAN_IDENT_RE = re.compile(r"\b([a-z][A-Za-z0-9_']{3,})\b")


def extract_lean4_symbols(
    source: str,
    rel_path: str,
    *,
    repo: str = "repo",
    receipt_sha256: str = "",
) -> list[CodeSymbolEntry]:
    """Extract Lean 4 theorems, lemmas, defs, and structures with `USES_LEMMA` deps & sorry check."""
    lines = source.splitlines()
    imports = [m.group(1) for line in lines if (m := _LEAN_IMPORT_RE.match(line))]
    current_ns = ""
    decl_starts: list[tuple[int, str, str, str]] = []

    for idx, line in enumerate(lines):
        if ns_m := _LEAN_NS_RE.match(line):
            current_ns = ns_m.group(1)
        if dm := _LEAN_DECL_RE.match(line):
            decl_starts.append((idx, dm.group(1), dm.group(2), current_ns))

    entries: list[CodeSymbolEntry] = []
    known_names = {name for _, _, name, _ in decl_starts}
    for pos, (start_idx, kind, name, ns) in enumerate(decl_starts):
        end_idx = decl_starts[pos + 1][0] if pos + 1 < len(decl_starts) else len(lines)
        body_src = "\n".join(lines[start_idx:end_idx]).strip()
        fqn = f"{ns}.{name}" if ns else name
        has_sorry = bool(re.search(r"\b(?:sorry|admit|native_decide)\b", body_src))
        tier = "A" if (kind in ("theorem", "lemma") and not has_sorry and receipt_sha256) else "X"

        stmt_lines: list[str] = []
        for raw_ln in lines[start_idx:end_idx]:
            stmt_lines.append(raw_ln)
            if ":=" in raw_ln:
                break
        stmt_text = "\n".join(stmt_lines).strip()
        used_lemmas = sorted(
            tok for tok in set(_LEAN_IDENT_RE.findall(body_src)) if tok in known_names and tok != name
        )
        l1 = f"[lean4:{tier}] {kind} {fqn} ({rel_path}:{start_idx + 1})"
        l2 = f"{stmt_text}\n  -- uses: {', '.join(used_lemmas[:10])}"
        l1, l2, l3 = _ensure_monotonic_views(l1, l2, body_src)
        deps = tuple(sorted(set(imports) | set(used_lemmas)))
        sha = hashlib.sha256(body_src.encode("utf-8")).hexdigest()[:16]
        ref_id = f"lean:{repo}:{fqn}"
        entries.append(
            CodeSymbolEntry(
                ref_id=ref_id,
                repo=repo,
                rel_path=rel_path,
                lang="lean4",
                symbol=fqn,
                kind=kind,
                line_start=start_idx + 1,
                line_end=end_idx,
                content_sha256=sha,
                l1_signature=l1,
                l2_skeleton=l2,
                l3_source=l3,
                dependencies=deps,
                epistemic_tier=tier,
                receipt_sha256=receipt_sha256 if tier == "A" else "",
            )
        )
    return entries


def run_light_ppr(
    adjacency: dict[str, list[str]],
    seed_weights: dict[str, float],
    *,
    damping: float = 0.85,
    iterations: int = 12,
) -> dict[str, float]:
    """In-memory HippoRAG 2 Personalized PageRank over `graph:adj:*` (zero Neo4j required)."""
    if not seed_weights:
        return {}
    total_seed = sum(max(0.0, w) for w in seed_weights.values())
    if total_seed <= 0.0:
        return {}
    personal = {n: max(0.0, w) / total_seed for n, w in seed_weights.items()}
    nodes = set(personal.keys()) | set(adjacency.keys())
    for nbrs in adjacency.values():
        nodes.update(nbrs)

    ranks: dict[str, float] = {n: personal.get(n, 0.0) for n in nodes}
    for _ in range(iterations):
        next_ranks: dict[str, float] = {n: (1.0 - damping) * personal.get(n, 0.0) for n in nodes}
        for src, score in ranks.items():
            if score <= 0.0:
                continue
            nbrs = adjacency.get(src, [])
            if not nbrs:
                for p_node, p_w in personal.items():
                    next_ranks[p_node] += damping * score * p_w
            else:
                share = damping * score / len(nbrs)
                for dst in nbrs:
                    next_ranks[dst] = next_ranks.get(dst, 0.0) + share
        ranks = next_ranks
    return ranks


class CodeManifestEngine:
    """Content-addressed `CodeNib` index for Python, Rust, and Lean 4 stored in RunuX KV."""

    def __init__(self, kv: RunuxKvClient | InProcessRunuxKvStore) -> None:
        self._kv = kv

    def index_file(
        self,
        path: Path,
        *,
        repo: str,
        repo_root: Path | None = None,
        receipt_sha256: str = "",
    ) -> dict[str, Any]:
        """Incrementally index a `.py`, `.rs`, or `.lean` file; skips parsing if SHA-256 unchanged."""
        rel = path.relative_to(repo_root).as_posix() if repo_root is not None else path.name
        raw = path.read_text(encoding="utf-8")
        file_sha = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        manifest_key = f"manifest:{repo}:{rel}".encode("utf-8")
        cached = self._kv.get(manifest_key)
        if cached is not None and cached.decode("utf-8") == file_sha:
            return {"rel_path": rel, "status": "unchanged_cache_hit", "symbols_indexed": 0}

        suffix = path.suffix.lower()
        if suffix == ".py":
            entries = extract_python_symbols(raw, rel, repo=repo)
        elif suffix == ".rs":
            entries = extract_rust_symbols(raw, rel, repo=repo)
        elif suffix == ".lean":
            entries = extract_lean4_symbols(raw, rel, repo=repo, receipt_sha256=receipt_sha256)
        else:
            return {"rel_path": rel, "status": "unsupported_extension", "symbols_indexed": 0}

        batch_ops: list[tuple[str, bytes, bytes | None]] = [("put", manifest_key, file_sha.encode("utf-8"))]
        for entry in entries:
            payload = json.dumps(asdict(entry), sort_keys=True).encode("utf-8")
            batch_ops.append(("put", entry.ref_id.encode("utf-8"), payload))
            adj_key = f"graph:adj:{entry.ref_id}".encode("utf-8")
            batch_ops.append(("put", adj_key, json.dumps(list(entry.dependencies)).encode("utf-8")))
        self._kv.write_batch(batch_ops)
        return {"rel_path": rel, "status": "indexed", "symbols_indexed": len(entries), "file_sha256": file_sha}

    def query(
        self,
        query: str,
        *,
        lang: str = "all",
        level: str = "L1",
        top_k: int = 8,
    ) -> list[dict[str, Any]]:
        """Query `Python` / `Rust` / `Lean 4` symbols using lexical scoring + Light HippoRAG 2 PPR."""
        prefixes: list[bytes]
        if lang == "python":
            prefixes = [b"code:py:"]
        elif lang == "rust":
            prefixes = [b"code:rs:"]
        elif lang == "lean4":
            prefixes = [b"lean:"]
        else:
            prefixes = [b"code:py:", b"code:rs:", b"lean:"]

        symbols: dict[str, CodeSymbolEntry] = {}
        name_to_ref: dict[str, str] = {}
        for pfx in prefixes:
            for _k, v in self._kv.scan_prefix(pfx, limit=1024):
                d = json.loads(v.decode("utf-8"))
                d["dependencies"] = tuple(d.get("dependencies", ()))
                ent = CodeSymbolEntry(**d)
                symbols[ent.ref_id] = ent
                short_name = ent.symbol.split(".")[-1]
                name_to_ref[short_name] = ent.ref_id
                name_to_ref[ent.symbol] = ent.ref_id

        if not symbols:
            return []

        q_tokens = set(re.findall(r"[A-Za-z0-9_']+", query.lower()))
        lexical_scores: dict[str, float] = {}
        adjacency: dict[str, list[str]] = {}
        for ref_id, ent in symbols.items():
            haystack = f"{ent.symbol} {ent.rel_path} {ent.l1_signature} {ent.l2_skeleton}".lower()
            h_tokens = set(re.findall(r"[A-Za-z0-9_']+", haystack))
            overlap = len(q_tokens & h_tokens)
            exact_bonus = 2.0 if ent.symbol.lower() in query.lower() else 0.0
            score = (overlap / max(len(q_tokens), 1)) + exact_bonus
            if score > 0.0:
                lexical_scores[ref_id] = score
            resolved_nbrs = [name_to_ref[dep] for dep in ent.dependencies if dep in name_to_ref]
            adjacency[ref_id] = resolved_nbrs

        ppr_scores = run_light_ppr(adjacency, lexical_scores) if lexical_scores else {}
        ranked: list[tuple[float, CodeSymbolEntry]] = []
        for ref_id, ent in symbols.items():
            combined = 0.65 * lexical_scores.get(ref_id, 0.0) + 0.35 * ppr_scores.get(ref_id, 0.0)
            if combined > 0.0 or not q_tokens:
                ranked.append((combined, ent))

        ranked.sort(key=lambda pair: (-pair[0], pair[1].ref_id))
        out: list[dict[str, Any]] = []
        for score, ent in ranked[:top_k]:
            rendered = ent.render(level)
            out.append(
                {
                    "ref_id": ent.ref_id,
                    "repo": ent.repo,
                    "rel_path": ent.rel_path,
                    "lang": ent.lang,
                    "symbol": ent.symbol,
                    "kind": ent.kind,
                    "level": level.upper(),
                    "score": round(score, 4),
                    "epistemic_tier": ent.epistemic_tier,
                    "receipt_sha256": ent.receipt_sha256,
                    "approx_tokens": _approx_tokens(rendered),
                    "text": rendered,
                }
            )
        return out
