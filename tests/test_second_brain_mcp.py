"""Tests for Karpathy/Spisak Compiled Wiki Engine, Tri-Store Cypher/Redis, and MCP Server."""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from agora_control.config import AgoraPaths
from agora_control.second_brain.mcp_server import dispatch_tool, handle_jsonrpc_request
from agora_control.second_brain.tri_store import DistillationPair, compile_wiki_to_cypher, enqueue_distillation_pair
from agora_control.second_brain.wiki_engine import (
    ingest_page,
    lint_wiki,
    query_wiki,
    seal_raw_manifest,
    verify_raw_immutability,
)


def test_wiki_ingest_query_lint_and_raw_immutability(tmp_path: Path) -> None:
    wiki_root = tmp_path / "agora-wiki"
    raw_file = wiki_root / "raw" / "paper.md"
    raw_file.parent.mkdir(parents=True, exist_ok=True)
    raw_file.write_text("# Original immutable paper\n", encoding="utf-8")
    seal_raw_manifest(wiki_root)
    assert verify_raw_immutability(wiki_root) == []

    # Tier A without receipt MUST be rejected fail-closed
    with pytest.raises(ValueError, match="oracle_receipt_sha256"):
        ingest_page(wiki_root, category="theorems", title="Fake Tier A", body="x", domain="lean4", epistemic_tier="A")

    p1 = ingest_page(
        wiki_root,
        category="sources",
        title="Elenchus Method",
        body="Cross-examination removes false confidence.",
        domain="elenchus",
        epistemic_tier="L",
    )
    assert p1.exists()

    p2 = ingest_page(
        wiki_root,
        category="theorems",
        title="Tadpole Cancellation",
        body="Verified theorem linked to [[sources/elenchus-method]].",
        domain="k3",
        epistemic_tier="A",
        oracle_receipt_sha256="abc123def456",
        sources=["[[sources/elenchus-method]]"],
    )
    assert p2.exists()

    hits = query_wiki(wiki_root, "tadpole verified")
    assert len(hits) >= 1 and hits[0]["ref"] == "theorems/tadpole-cancellation"

    rep = lint_wiki(wiki_root)
    assert rep.passed
    assert rep.pages_checked == 2

    # Compile to Neo4j Cypher
    cypher = compile_wiki_to_cypher(wiki_root)
    assert any("MERGE (n:Theorem" in s for s in cypher)
    assert any("WIKILINKS_TO" in s for s in cypher)

    # Mutating raw/ MUST fail immutability lint
    raw_file.write_text("# Tampered!\n", encoding="utf-8")
    bad_rep = lint_wiki(wiki_root)
    assert not bad_rep.passed
    assert len(bad_rep.raw_immutability_violations) == 1


def test_distillation_enqueue_scrubs_and_writes_jsonl(tmp_path: Path) -> None:
    out = tmp_path / "distill.jsonl"
    fake_tok = "hm-" + "z" * 24
    pair = DistillationPair(
        domain="lean4",
        sub_role="code_or_proof",
        user_prompt=f"Prove lemma with secret {fake_tok}",
        assistant_solution="exact Nat.add_zero n",
        rejected_attempt="sorry",
        oracle_trace="ELENCHUS_SORRY_OR_ADMIT",
        epistemic_tier="A",
        source_harness="frontier_subscription",
        created_utc="2026-12-16T15:00:00Z",
    )
    res = enqueue_distillation_pair(pair, jsonl_path=out, redis_url=None)
    assert res["redis_pushed"] is False
    saved = json.loads(out.read_text(encoding="utf-8").strip())
    assert fake_tok not in saved["messages"][0]["content"]
    assert "[REDACTED_HIVEMIND_KEY]" in saved["messages"][0]["content"]


def test_mcp_server_jsonrpc_and_tools(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    paths = AgoraPaths(
        control_root=tmp_path,
        repo_root=repo_root,
        wiki_root=tmp_path / "agora-wiki",
        worktrees_root=tmp_path / "worktrees",
        stores_root=tmp_path / "stores",
        nightly_root=tmp_path / "nightly",
        logs_root=tmp_path / "logs",
        gpu_lease_file=tmp_path / "t4.lock",
    )
    init_resp = handle_jsonrpc_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"}, paths=paths)
    assert init_resp["result"]["serverInfo"]["name"] == "agora-brain-mcp"

    list_resp = handle_jsonrpc_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, paths=paths)
    assert len(list_resp["result"]["tools"]) >= 7

    call_resp = handle_jsonrpc_request(
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "brain_ratchet", "arguments": {}}},
        paths=paths,
    )
    payload = json.loads(call_resp["result"]["content"][0]["text"])
    assert payload["all_passed"] is True

    ing = dispatch_tool(
        "brain_wiki_ingest",
        {"category": "concepts", "title": "P0 Nullspace", "body": "Orthogonal LoRA.", "domain": "jepa"},
        paths=paths,
    )
    assert Path(ing["written_path"]).exists()
    assert dispatch_tool("brain_wiki_lint", {}, paths=paths)["passed"] is True
    assert dispatch_tool("brain_goals_status", {}, paths=paths)["valid"] is True
