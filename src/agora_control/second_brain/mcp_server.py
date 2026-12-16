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
