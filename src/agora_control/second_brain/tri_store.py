"""Tri-Store bridges: Redis STM Distillation Queue, ChromaDB metadata prep, and Neo4j Cypher compiler."""

from __future__ import annotations

from dataclasses import dataclass
import datetime
import json
from pathlib import Path
import re
from typing import Any

from agora_control.scrubber import scrub_text
from agora_control.second_brain.wiki_engine import WIKI_CATEGORIES, parse_wiki_page


_WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)")


@dataclass(frozen=True)
class DistillationPair:
    """Scrubbed ChatML training sample captured for nightly P0 QLoRA / Lesson-I4 distillation."""

    domain: str
    sub_role: str  # "code_or_proof" | "review_dpo" (Lesson I4 strict split)
    user_prompt: str
    assistant_solution: str
    rejected_attempt: str
    oracle_trace: str
    epistemic_tier: str
    source_harness: str
    created_utc: str

    def to_chatml_dict(self) -> dict[str, Any]:
        return {
            "domain": self.domain,
            "sub_role": self.sub_role,
            "epistemic_tier": self.epistemic_tier,
            "source_harness": self.source_harness,
            "created_utc": self.created_utc,
            "messages": [
                {"role": "user", "content": self.user_prompt},
                {"role": "assistant", "content": self.assistant_solution},
            ],
            "rejected": self.rejected_attempt,
            "oracle_trace": self.oracle_trace,
        }


def enqueue_distillation_pair(
    pair: DistillationPair,
    *,
    jsonl_path: Path,
    redis_url: str | None = None,
    stream_key: str = "stm:distill:queue",
) -> dict[str, Any]:
    """Scrub and persist a distillation pair to JSONL (always) and Redis Stream (when reachable)."""
    scrubbed = DistillationPair(
        domain=pair.domain,
        sub_role=pair.sub_role,
        user_prompt=scrub_text(pair.user_prompt).scrubbed_text,
        assistant_solution=scrub_text(pair.assistant_solution).scrubbed_text,
        rejected_attempt=scrub_text(pair.rejected_attempt).scrubbed_text,
        oracle_trace=scrub_text(pair.oracle_trace).scrubbed_text,
        epistemic_tier=pair.epistemic_tier,
        source_harness=pair.source_harness,
        created_utc=pair.created_utc or datetime.datetime.now(datetime.timezone.utc).isoformat(),
    )
    record = scrubbed.to_chatml_dict()
    jsonl_path.parent.mkdir(parents=True, exist_ok=True)
    with jsonl_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    redis_pushed = False
    if redis_url:
        try:
            import redis  # type: ignore[import-not-found]

            client = redis.Redis.from_url(redis_url, socket_timeout=1.0)
            client.xadd(stream_key, {"payload": json.dumps(record, ensure_ascii=False)}, maxlen=10000, approximate=True)
            redis_pushed = True
        except Exception:
            redis_pushed = False

    return {"jsonl_path": str(jsonl_path), "redis_pushed": redis_pushed, "domain": scrubbed.domain, "sub_role": scrubbed.sub_role}


def compile_wiki_to_cypher(wiki_root: Path) -> list[str]:
    """Deterministically compile `agora-wiki/wiki/` pages & `[[wikilinks]]` into idempotent Neo4j MERGE Cypher."""
    wiki_dir = wiki_root / "wiki"
    statements: list[str] = []
    edges: list[tuple[str, str]] = []

    for cat in WIKI_CATEGORIES:
        cat_dir = wiki_dir / cat
        if not cat_dir.exists():
            continue
        for p in sorted(cat_dir.glob("*.md")):
            ref = f"{cat}/{p.stem}"
            meta, _body = parse_wiki_page(p)
            m = meta or {}
            tier = str(m.get("epistemic_tier", "X")).replace("'", "")
            domain = str(m.get("domain", "general")).replace("'", "")
            kind = str(m.get("kind", cat)).replace("'", "")
            receipt = str(m.get("oracle_receipt_sha256", "")).replace("'", "")
            label = "Theorem" if cat == "theorems" else ("EpistemicTrap" if cat == "falsifications" else "WikiPage")
            statements.append(
                f"MERGE (n:{label} {{ref: '{ref}'}}) "
                f"SET n.kind = '{kind}', n.epistemic_tier = '{tier}', n.domain = '{domain}', "
                f"n.oracle_receipt_sha256 = '{receipt}';"
            )
            raw = p.read_text(encoding="utf-8")
            for match in _WIKILINK_RE.finditer(raw):
                target = match.group(1).strip().replace("'", "")
                if target != ref:
                    edges.append((ref, target))

    for src, dst in sorted(set(edges)):
        statements.append(
            f"MATCH (a {{ref: '{src}'}}), (b {{ref: '{dst}'}}) MERGE (a)-[:WIKILINKS_TO]->(b);"
        )
    return statements
