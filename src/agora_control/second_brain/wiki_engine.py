"""Karpathy LLM Wiki + NicholasSpisak/second-brain compiler, query engine, and Elenchus linter."""

from __future__ import annotations

from dataclasses import dataclass
import datetime
import hashlib
import json
from pathlib import Path
import re
from typing import Any

import yaml

from agora_control.scrubber import scrub_text


WIKI_CATEGORIES: tuple[str, ...] = (
    "sources",
    "entities",
    "concepts",
    "theorems",
    "falsifications",
    "synthesis",
)

_WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|[^\]]+)?\]\]")
_FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n(.*)$", flags=re.DOTALL)


@dataclass(frozen=True)
class WikiLintReport:
    """Result of `/second-brain-lint` health check."""

    passed: bool
    pages_checked: int
    broken_wikilinks: tuple[str, ...]
    missing_frontmatter: tuple[str, ...]
    tier_overclaims: tuple[str, ...]
    index_missing_pages: tuple[str, ...]
    raw_immutability_violations: tuple[str, ...]


def _slugify(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return slug or "untitled"


def _utc_today() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")


def snapshot_raw_digests(wiki_root: Path) -> dict[str, str]:
    """Compute SHA-256 digests of every file under `raw/` to enforce raw_source_immutability."""
    raw_dir = wiki_root / "raw"
    digests: dict[str, str] = {}
    if not raw_dir.exists():
        return digests
    for p in sorted(raw_dir.rglob("*")):
        if p.is_file() and p.name != ".raw_manifest.json":
            rel = p.relative_to(raw_dir).as_posix()
            digests[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return digests


def seal_raw_manifest(wiki_root: Path) -> dict[str, str]:
    """Persist immutable SHA-256 manifest of `raw/` files (append-only verification)."""
    digests = snapshot_raw_digests(wiki_root)
    manifest_path = wiki_root / "raw" / ".raw_manifest.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(digests, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return digests


def verify_raw_immutability(wiki_root: Path) -> list[str]:
    """Verify no previously sealed file in `raw/` was modified or deleted."""
    manifest_path = wiki_root / "raw" / ".raw_manifest.json"
    if not manifest_path.exists():
        return []
    sealed: dict[str, str] = json.loads(manifest_path.read_text(encoding="utf-8"))
    current = snapshot_raw_digests(wiki_root)
    violations: list[str] = []
    for rel, expected_sha in sealed.items():
        if rel not in current:
            violations.append(f"raw/{rel}: deleted after sealing")
        elif current[rel] != expected_sha:
            violations.append(f"raw/{rel}: sha256 mutated after sealing")
    return violations


def parse_wiki_page(path: Path) -> tuple[dict[str, Any] | None, str]:
    """Parse YAML frontmatter and markdown body from a wiki page."""
    text = path.read_text(encoding="utf-8")
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return None, text
    meta = yaml.safe_load(m.group(1))
    return (meta if isinstance(meta, dict) else None), m.group(2)


def rebuild_index(wiki_root: Path) -> Path:
    """Regenerate `wiki/index.md` catalog grouped by category with tier badges and one-line summaries."""
    wiki_dir = wiki_root / "wiki"
    lines: list[str] = [
        "# Agora Scientific Wiki — Master Index (`wiki/index.md`)",
        "",
        f"> Auto-compiled catalog · Updated `{_utc_today()}` · Read this file first before vector search.",
        "",
    ]
    for cat in WIKI_CATEGORIES:
        cat_dir = wiki_dir / cat
        lines.append(f"## {cat.capitalize()}")
        pages = sorted(cat_dir.glob("*.md")) if cat_dir.exists() else []
        if not pages:
            lines.append("- *(empty)*")
        for p in pages:
            meta, body = parse_wiki_page(p)
            rel_no_ext = f"{cat}/{p.stem}"
            tier = (meta or {}).get("epistemic_tier", "X")
            domain = (meta or {}).get("domain", "general")
            first_line = next((ln.strip("# ").strip() for ln in body.splitlines() if ln.strip()), p.stem)
            lines.append(f"- [[{rel_no_ext}]] `[Tier {tier}]` ({domain}) — {first_line[:120]}")
        lines.append("")

    index_path = wiki_dir / "index.md"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text("\n".join(lines), encoding="utf-8")
    return index_path


def append_log(wiki_root: Path, *, operation: str, title: str, detail: str = "") -> Path:
    """Append a grep-friendly chronological entry `## [YYYY-MM-DD] op | Title` to `wiki/log.md`."""
    log_path = wiki_root / "wiki" / "log.md"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    if not log_path.exists():
        log_path.write_text("# Agora Wiki Operation Log (`wiki/log.md`)\n\n", encoding="utf-8")
    entry = f"## [{_utc_today()}] {operation} | {title}\n"
    if detail:
        entry += f"- {scrub_text(detail).scrubbed_text}\n"
    entry += "\n"
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(entry)
    return log_path


def ingest_page(
    wiki_root: Path,
    *,
    category: str,
    title: str,
    body: str,
    domain: str,
    repo: str = "xaviercallens/agora-hermes-control",
    epistemic_tier: str = "X",
    oracle_receipt_sha256: str = "",
    sources: list[str] | None = None,
    page_id: str | None = None,
) -> Path:
    """Compile a scrubbed, frontmatter-validated Markdown page into `wiki/<category>/` and update index/log."""
    if category not in WIKI_CATEGORIES:
        raise ValueError(f"Unknown wiki category '{category}'; expected one of {WIKI_CATEGORIES}")
    if epistemic_tier in ("A", "B") and not oracle_receipt_sha256.strip():
        raise ValueError(
            f"Elenchus cap violated: cannot ingest page '{title}' at Tier {epistemic_tier} without oracle_receipt_sha256"
        )

    slug = _slugify(page_id or title)
    scrubbed_body = scrub_text(body).scrubbed_text
    frontmatter = {
        "id": slug,
        "kind": category[:-1] if category.endswith("s") else category,
        "epistemic_tier": epistemic_tier,
        "domain": domain,
        "repo": repo,
        "oracle_receipt_sha256": oracle_receipt_sha256,
        "updated_utc": _utc_today(),
        "sources": sources or [],
    }
    page_path = wiki_root / "wiki" / category / f"{slug}.md"
    page_path.parent.mkdir(parents=True, exist_ok=True)
    content = "---\n" + yaml.safe_dump(frontmatter, sort_keys=False).strip() + "\n---\n\n"
    content += f"# {title}\n\n{scrubbed_body.strip()}\n"
    page_path.write_text(content, encoding="utf-8")

    rebuild_index(wiki_root)
    append_log(wiki_root, operation="ingest", title=f"{category}/{slug}", detail=f"Tier {epistemic_tier} · domain={domain}")
    return page_path


def query_wiki(wiki_root: Path, query: str, *, top_k: int = 5) -> list[dict[str, Any]]:
    """Fast local lexical search across compiled `wiki/` pages (complements `qmd` and ChromaDB)."""
    tokens = [t for t in re.findall(r"[a-z0-9_]+", query.lower()) if len(t) >= 2]
    if not tokens:
        return []
    wiki_dir = wiki_root / "wiki"
    scored: list[tuple[int, dict[str, Any]]] = []
    for cat in WIKI_CATEGORIES:
        cat_dir = wiki_dir / cat
        if not cat_dir.exists():
            continue
        for p in sorted(cat_dir.glob("*.md")):
            meta, body = parse_wiki_page(p)
            haystack = f"{p.stem} {json.dumps(meta or {})} {body}".lower()
            score = sum(haystack.count(tok) for tok in tokens)
            if score > 0:
                scored.append(
                    (
                        score,
                        {
                            "ref": f"{cat}/{p.stem}",
                            "tier": (meta or {}).get("epistemic_tier", "X"),
                            "domain": (meta or {}).get("domain", "general"),
                            "score": score,
                            "snippet": body.strip().splitlines()[0][:160] if body.strip() else "",
                        },
                    )
                )
    scored.sort(key=lambda item: (-item[0], item[1]["ref"]))
    return [item[1] for item in scored[:top_k]]


def lint_wiki(wiki_root: Path) -> WikiLintReport:
    """Execute `/second-brain-lint`: check wikilinks, frontmatter, Elenchus Tier caps, index sync, and raw/ immutability."""
    wiki_dir = wiki_root / "wiki"
    all_pages: dict[str, Path] = {}
    for cat in WIKI_CATEGORIES:
        cat_dir = wiki_dir / cat
        if cat_dir.exists():
            for p in sorted(cat_dir.glob("*.md")):
                all_pages[f"{cat}/{p.stem}"] = p

    broken_links: list[str] = []
    missing_fm: list[str] = []
    tier_overclaims: list[str] = []

    for ref, path in all_pages.items():
        meta, body = parse_wiki_page(path)
        if meta is None:
            missing_fm.append(ref)
        else:
            tier = str(meta.get("epistemic_tier", "X"))
            receipt = str(meta.get("oracle_receipt_sha256", "")).strip()
            if tier in ("A", "B") and not receipt:
                tier_overclaims.append(f"{ref}: Tier {tier} without oracle_receipt_sha256")
        raw_text = path.read_text(encoding="utf-8")
        for m in _WIKILINK_RE.finditer(raw_text):
            target = m.group(1).strip()
            if target not in all_pages:
                broken_links.append(f"{ref} -> [[{target}]]")

    index_path = wiki_dir / "index.md"
    index_text = index_path.read_text(encoding="utf-8") if index_path.exists() else ""
    index_missing = [ref for ref in all_pages if f"[[{ref}]]" not in index_text]
    raw_violations = verify_raw_immutability(wiki_root)

    passed = (
        len(all_pages) > 0
        and not broken_links
        and not missing_fm
        and not tier_overclaims
        and not index_missing
        and not raw_violations
    )
    return WikiLintReport(
        passed=passed,
        pages_checked=len(all_pages),
        broken_wikilinks=tuple(broken_links),
        missing_frontmatter=tuple(missing_fm),
        tier_overclaims=tuple(tier_overclaims),
        index_missing_pages=tuple(index_missing),
        raw_immutability_violations=tuple(raw_violations),
    )
