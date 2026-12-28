"""Unified `agora-brain-mcp` JSON-RPC 2.0 stdio MCP server for Claude Code, agy, OpenCode, Hermes, and CAS."""

from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path
import sys
from typing import Any

from agora_control.config import AgoraPaths
from agora_control.elenchus_gate import run_gate_on_files
from agora_control.goals import load_goal_register
from agora_control.integrations.lean4_certificate import verification_to_dict, verify_lean4_certificate
from agora_control.integrations.lean4_oracle import verify_lean_file
from agora_control.ratchet import run_ratchet
from agora_control.routing import route_task
from agora_control.second_brain.wiki_engine import ingest_page, lint_wiki, query_wiki
from agora_control.second_brain.version_c.attention_adapter import (
    AttentionMatterAdapter,
    ContextCandidate,
    ContextHandoffPacket,
    ContextMode,
    FeedbackLedgerV2,
    fetch_handoff_packet,
    publish_handoff_packet,
)
from agora_control.second_brain.version_c.code_manifest import CodeManifestEngine
from agora_control.second_brain.version_c.ltm_hygiene import VersionCMemoryStore
from agora_control.second_brain.version_c.runux_kv_client import (
    InProcessRunuxKvStore,
    RunuxKvClient,
    resolve_active_spec_sha256,
)
import os
import time


class _VersionCRuntime:
    """Per-control-root Version C 4-plane runtime shared across MCP calls."""

    def __init__(self, resolved: AgoraPaths) -> None:
        self.spec_sha256 = resolve_active_spec_sha256(resolved.repo_root / "lean4")
        sock_env = os.environ.get("AGORA_RUNUX_KV_SOCKET", "").strip()
        key_file = os.environ.get("RUNUX_KV_CAP_KEY_FILE", "").strip()
        if sock_env and key_file and Path(key_file).is_file():
            self.cap_key = Path(key_file).read_bytes().strip()
            self.kv: RunuxKvClient | InProcessRunuxKvStore = RunuxKvClient(
                Path(sock_env), self.cap_key, self.spec_sha256
            )
        else:
            self.cap_key = b"agora-local-ephemeral-runux-cap-key"
            self.kv = InProcessRunuxKvStore(self.cap_key, self.spec_sha256)
        self.memory = VersionCMemoryStore(self.kv)
        self.code = CodeManifestEngine(self.kv)
        self.feedback = FeedbackLedgerV2()
        self.adapter = AttentionMatterAdapter(feedback=self.feedback)


_VERSION_C_RUNTIMES: dict[str, _VersionCRuntime] = {}


def _get_version_c_runtime(resolved: AgoraPaths) -> _VersionCRuntime:
    key = str(resolved.control_root)
    rt = _VERSION_C_RUNTIMES.get(key)
    if rt is None:
        rt = _VersionCRuntime(resolved)
        _VERSION_C_RUNTIMES[key] = rt
    return rt


TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "brain_wiki_query",
        "description": "Search the compiled Karpathy/Spisak Agora Scientific Wiki (wiki/index.md + pages).",
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string"}, "top_k": {"type": "integer", "default": 5}},
            "required": ["query"],
        },
    },
    {
        "name": "brain_wiki_ingest",
        "description": "Compile a scrubbed Markdown page into agora-wiki/wiki/ with Elenchus Tier cap enforcement.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "category": {"type": "string"},
                "title": {"type": "string"},
                "body": {"type": "string"},
                "domain": {"type": "string"},
                "epistemic_tier": {"type": "string", "default": "X"},
                "oracle_receipt_sha256": {"type": "string", "default": ""},
            },
            "required": ["category", "title", "body", "domain"],
        },
    },
    {
        "name": "brain_wiki_lint",
        "description": "Run /second-brain-lint (wikilinks, frontmatter, Tier A/B caps, raw/ immutability).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "brain_route_40_60",
        "description": "Route a scientific or coding prompt using the 40% local JEPA-X/GWEN/GWAYA + cross-family advisor policy.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "epistemic_risk": {"type": "string", "enum": ["low", "medium", "high"], "default": "medium"},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "brain_elenchus_gate",
        "description": "Run fail-closed Elenchus + GWAYA gate (wind-egg, sorry, zero-stub, E5 absence check) on files.",
        "inputSchema": {
            "type": "object",
            "properties": {"paths": {"type": "array", "items": {"type": "string"}}},
            "required": ["paths"],
        },
    },
    {
        "name": "brain_ratchet",
        "description": "Execute Elenchus append-only defect ratchet against corpus/manifest.json.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "brain_goals_status",
        "description": "Return validated Goal Register entries and kill criteria (GOALS.md / goals.yaml).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "brain_lean_verify",
        "description": "Compile a Lean 4 file with real lean kernel + #print axioms + Elenchus anti-wind-egg audit.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file": {"type": "string"},
                "constructive_only": {"type": "boolean", "default": False},
            },
            "required": ["file"],
        },
    },
    {
        "name": "brain_lean_cert_verify",
        "description": "Independently verify AGORA_SPEC_CERTIFICATE.json against on-disk .lean sources, .olean binaries, and axioms.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "brain_context_assemble",
        "description": "Assemble Prefix-Cache + Chronological 4-plane context via AttentionMatterAdapter (Voie 0 + num_ctx guard).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "mode": {"type": "string", "default": "SURGICAL"},
                "target_num_ctx": {"type": "integer", "default": 8192},
                "lane0_invariants": {"type": "array", "items": {"type": "string"}},
                "min_tier": {"type": "string", "default": "X"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "brain_expand",
        "description": "Reversibly expand an omitted code/memory reference (`L1 -> L2 -> L3`) and record feedback signal.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ref_id": {"type": "string"},
                "target_level": {"type": "string", "default": "L3"},
            },
            "required": ["ref_id"],
        },
    },
    {
        "name": "brain_handoff",
        "description": "Publish or fetch a signed cross-agent ContextHandoffPacket (`Producer != Verifier`, `expires_at`).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["publish", "fetch"]},
                "task_id": {"type": "string"},
                "from_agent": {"type": "string"},
                "to_agent": {"type": "string"},
                "requester_agent": {"type": "string"},
                "role_boundary": {"type": "string", "default": "producer_to_verifier"},
                "context_mode": {"type": "string", "default": "SURGICAL"},
                "target_num_ctx": {"type": "integer", "default": 8192},
                "ttl_seconds": {"type": "integer", "default": 600},
                "verified_claims": {"type": "array", "items": {"type": "object"}},
                "failure_memory": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["action", "task_id"],
        },
    },
    {
        "name": "brain_memory_mutate",
        "description": "Mutate 4-plane memory (`add` / `supersede` / `forget` / `undo`) with Xsurvival-llm hygiene and Tier A/B receipts.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "op": {"type": "string", "enum": ["add", "supersede", "forget", "undo"]},
                "plane": {"type": "string", "default": "long_term"},
                "content": {"type": "string", "default": ""},
                "record_id": {"type": "string", "default": ""},
                "epistemic_tier": {"type": "string", "default": "X"},
                "receipt_sha256": {"type": "string", "default": ""},
                "supersedes_id": {"type": "string", "default": ""},
                "mutation_id": {"type": "string", "default": ""},
            },
            "required": ["op"],
        },
    },
    {
        "name": "brain_code_manifest_query",
        "description": "Index or query Python, Rust, and Lean 4 `CodeNib` manifests with in-memory Light PPR.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["index_file", "query"], "default": "query"},
                "query": {"type": "string", "default": ""},
                "file": {"type": "string", "default": ""},
                "repo": {"type": "string", "default": "AgoraSwarmHermes"},
                "lang": {"type": "string", "default": "all"},
                "level": {"type": "string", "default": "L1"},
                "top_k": {"type": "integer", "default": 8},
            },
        },
    },
]


def dispatch_tool(name: str, arguments: dict[str, Any], *, paths: AgoraPaths | None = None) -> dict[str, Any]:
    """Execute one MCP tool call deterministically."""
    resolved = paths or AgoraPaths.resolve()
    if name == "brain_wiki_query":
        hits = query_wiki(resolved.wiki_root, str(arguments["query"]), top_k=int(arguments.get("top_k", 5)))
        return {"hits": hits, "count": len(hits)}
    if name == "brain_wiki_ingest":
        p = ingest_page(
            resolved.wiki_root,
            category=str(arguments["category"]),
            title=str(arguments["title"]),
            body=str(arguments["body"]),
            domain=str(arguments["domain"]),
            epistemic_tier=str(arguments.get("epistemic_tier", "X")),
            oracle_receipt_sha256=str(arguments.get("oracle_receipt_sha256", "")),
        )
        return {"written_path": str(p)}
    if name == "brain_wiki_lint":
        return asdict(lint_wiki(resolved.wiki_root))
    if name == "brain_route_40_60":
        risk = str(arguments.get("epistemic_risk", "medium"))
        if risk not in ("low", "medium", "high"):
            risk = "medium"
        decision = route_task(str(arguments["prompt"]), epistemic_risk=risk)  # type: ignore[arg-type]
        return asdict(decision)
    if name == "brain_elenchus_gate":
        file_paths = [Path(p) for p in arguments.get("paths", [])]
        res = run_gate_on_files(file_paths)
        return {
            "status": res.status,
            "exit_code": res.exit_code,
            "subjects_scanned": res.subjects_scanned,
            "penalty_energy": res.penalty_energy,
            "findings": [asdict(f) for f in res.findings],
        }
    if name == "brain_ratchet":
        rep = run_ratchet(resolved.repo_root / "corpus")
        return asdict(rep)
    if name == "brain_goals_status":
        reg, errs = load_goal_register(resolved.repo_root / "goals" / "goals.yaml")
        return {"valid": len(errs) == 0, "errors": errs, "register": asdict(reg)}
    if name == "brain_lean_verify":
        res = verify_lean_file(Path(str(arguments["file"])), constructive_only=bool(arguments.get("constructive_only", False)))
        return asdict(res)
    if name == "brain_lean_cert_verify":
        lean_dir = resolved.repo_root / "lean4"
        return verification_to_dict(verify_lean4_certificate(lean_dir / "AGORA_SPEC_CERTIFICATE.json", lean_dir))
    if name == "brain_memory_mutate":
        rt = _get_version_c_runtime(resolved)
        return rt.memory.mutate(
            op=str(arguments["op"]),
            plane=str(arguments.get("plane", "long_term")),
            content=str(arguments.get("content", "")),
            record_id=str(arguments.get("record_id", "")),
            epistemic_tier=str(arguments.get("epistemic_tier", "X")),
            receipt_sha256=str(arguments.get("receipt_sha256", "")),
            supersedes_id=str(arguments.get("supersedes_id", "")),
            mutation_id=str(arguments.get("mutation_id", "")),
            domain=str(arguments.get("domain", "general")),
            topic=str(arguments.get("topic", "")),
            owner_agent=str(arguments.get("owner_agent", "agora")),
            turn=int(arguments.get("turn", -1)),
        )
    if name == "brain_code_manifest_query":
        rt = _get_version_c_runtime(resolved)
        action = str(arguments.get("action", "query"))
        if action == "index_file":
            file_path = Path(str(arguments["file"]))
            return rt.code.index_file(
                file_path,
                repo=str(arguments.get("repo", "AgoraSwarmHermes")),
                receipt_sha256=rt.spec_sha256,
            )
        hits = rt.code.query(
            str(arguments.get("query", "")),
            lang=str(arguments.get("lang", "all")),
            level=str(arguments.get("level", "L1")),
            top_k=int(arguments.get("top_k", 8)),
        )
        return {"hits": hits, "count": len(hits)}
    if name == "brain_context_assemble":
        rt = _get_version_c_runtime(resolved)
        query = str(arguments["query"])
        mode = ContextMode(str(arguments.get("mode", "SURGICAL")).upper())
        lane0 = [str(x) for x in arguments.get("lane0_invariants", ["AGENTS.md: Producer != Verifier"])]
        cands: list[ContextCandidate] = []
        for plane in ("epistemic", "long_term", "semantic", "short_term"):
            recs = rt.memory.list_plane(plane)
            for idx, r in enumerate(recs):
                age = max(0, len(recs) - 1 - idx) if plane == "short_term" else 0
                cands.append(
                    ContextCandidate(
                        ref_id=f"{rt.memory.PLANE_PREFIX[plane]}{r.record_id}",
                        plane=plane,
                        text_l3=r.content,
                        text_l1=r.content[:120],
                        epistemic_tier=r.epistemic_tier,
                        receipt_sha256=r.receipt_sha256,
                        age=age,
                        turn=r.turn if r.turn >= 0 else idx,
                        valid_at=r.valid_at,
                        invalid_at=r.invalid_at,
                        superseded=r.superseded,
                        is_anchor_holdout=r.is_anchor_holdout,
                    )
                )
        for ch in rt.code.query(query, level="L3", top_k=12):
            raw_sym = rt.kv.get(str(ch["ref_id"]).encode("utf-8"))
            if raw_sym is None:
                continue
            sym = json.loads(raw_sym.decode("utf-8"))
            cands.append(
                ContextCandidate(
                    ref_id=sym["ref_id"],
                    plane="semantic",
                    text_l3=sym["l3_source"],
                    text_l2=sym["l2_skeleton"],
                    text_l1=sym["l1_signature"],
                    epistemic_tier=sym.get("epistemic_tier", "X"),
                    receipt_sha256=sym.get("receipt_sha256", ""),
                    ppr_score=float(ch["score"]),
                )
            )
        res = rt.adapter.assemble(
            query=query,
            lane0_invariants=lane0,
            candidates=cands,
            mode=mode,
            target_num_ctx=int(arguments.get("target_num_ctx", 8192)),
            min_tier=str(arguments.get("min_tier", "X")),
        )
        return asdict(res)
    if name == "brain_expand":
        rt = _get_version_c_runtime(resolved)
        ref_id = str(arguments["ref_id"])
        target_level = str(arguments.get("target_level", "L3")).upper()
        raw = rt.kv.get(ref_id.encode("utf-8"))
        if raw is None:
            return {"ok": False, "reason": "REF_NOT_FOUND", "ref_id": ref_id}
        obj = json.loads(raw.decode("utf-8"))
        plane = obj.get("plane", "semantic")
        new_weight = rt.feedback.record_expansion(ref_id, plane=plane)
        if "l3_source" in obj:
            text = obj["l3_source"] if target_level == "L3" else (obj["l2_skeleton"] if target_level == "L2" else obj["l1_signature"])
        else:
            text = obj.get("content", "")
        return {"ok": True, "ref_id": ref_id, "level": target_level, "text": text, "updated_plane_weight": new_weight}
    if name == "brain_handoff":
        rt = _get_version_c_runtime(resolved)
        action = str(arguments["action"])
        if action == "publish":
            ttl = int(arguments.get("ttl_seconds", 600))
            pkt = ContextHandoffPacket(
                task_id=str(arguments["task_id"]),
                from_agent=str(arguments.get("from_agent", "producer")),
                to_agent=str(arguments.get("to_agent", "verifier")),
                role_boundary=str(arguments.get("role_boundary", "producer_to_verifier")),
                context_mode=str(arguments.get("context_mode", "SURGICAL")),
                target_num_ctx=int(arguments.get("target_num_ctx", 8192)),
                lane0_contract_sha256=rt.spec_sha256,
                verified_claims=tuple(arguments.get("verified_claims", [])),
                failure_memory=tuple(str(x) for x in arguments.get("failure_memory", [])),
                expires_at=int(time.time()) + ttl,
            )
            return publish_handoff_packet(rt.kv, pkt, signing_key=rt.cap_key)
        return fetch_handoff_packet(
            rt.kv,
            task_id=str(arguments["task_id"]),
            requester_agent=str(arguments.get("requester_agent", arguments.get("to_agent", "verifier"))),
            signing_key=rt.cap_key,
        )
    raise ValueError(f"Unknown MCP tool '{name}'")


def handle_jsonrpc_request(req: dict[str, Any], *, paths: AgoraPaths | None = None) -> dict[str, Any]:
    """Process one MCP JSON-RPC 2.0 request frame."""
    req_id = req.get("id")
    method = req.get("method", "")
    params = req.get("params", {}) or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "agora-brain-mcp", "version": "0.1.0"},
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_SCHEMAS}}
    if method == "tools/call":
        try:
            payload = dispatch_tool(str(params.get("name", "")), dict(params.get("arguments", {}) or {}), paths=paths)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": json.dumps(payload, indent=2)}]},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": str(exc)},
            }
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def serve_stdio(*, paths: AgoraPaths | None = None) -> None:
    """Serve MCP over line-delimited JSON-RPC stdio."""
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        req = json.loads(line)
        if "id" not in req:
            continue
        resp = handle_jsonrpc_request(req, paths=paths)
        sys.stdout.write(json.dumps(resp) + "\n")
        sys.stdout.flush()
