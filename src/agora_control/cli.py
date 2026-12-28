"""Unified `agora-ctl` CLI for Goals, Workflows, Loops, Elenchus Ratchet, Second Brain Wiki, Doctor, and MCP."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

from agora_control.config import AgoraPaths
from agora_control.doctor import report_to_dict, run_doctor
from agora_control.elenchus_gate import run_gate_on_files
from agora_control.goals import load_goal_register
from agora_control.integrations.amcp_kafka_bridge import check_kafka_broker_ready
from agora_control.integrations.jepa_leanlm_client import JepaLeanLMClient
from agora_control.integrations.lean4_certificate import (
    generate_lean4_certificate,
    verification_to_dict,
    verify_lean4_certificate,
)
from agora_control.integrations.lean4_oracle import verify_lean_file
from agora_control.integrations.redis_stm_collector import RedisCliClient
from agora_control.loops.daily_posttrain_engine import run_daily_dream_posttraining_cycle
from agora_control.loops.dream_lora_rl_pipeline import verify_p0_nullspace_lora_and_grpo_step
from agora_control.loops.egm_goldfish_verifier import (
    DEFAULT_EGM_T4_WORK_DIR,
    run_egm_goldfish_t4_verification,
)
from agora_control.loops.nightly_distillation_loop import run_nightly_cycle
from agora_control.loops.pr_swarm_loop import parse_pr_task_contract, plan_pr_dispatch
from agora_control.loops.socrate_hermes_eval_loop import FOUR_STAGE_LADDER, OPENWEIGHT_CASCADE_ORDER
from agora_control.node_fidelity.cli import add_parser as add_node_parser, run as run_node
from agora_control.loops.t4_gpu_execution import (
    T4_JOB_DESCRIPTION,
    T4_JOB_KIND,
    build_free_t4_execution_plan,
    execute_free_t4_training,
    probe_t4_device,
)
from agora_control.ratchet import run_ratchet
from agora_control.routing import route_task
from agora_control.second_brain.mcp_server import dispatch_tool, serve_stdio
from agora_control.second_brain.tri_store import compile_wiki_to_cypher
from agora_control.second_brain.version_c.service import inspect_version_c_service
from agora_control.second_brain.wiki_engine import ingest_page, lint_wiki, query_wiki, seal_raw_manifest


def _print_json(data: object) -> None:
    sys.stdout.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agora-ctl", description="Agora-Hermes Scientific Agent Control Center CLI")
    parser.add_argument("--control-root", type=Path, default=None, help="Override Disk-2 Agora control root")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor", help="Inspect disk, T4 VRAM guard, installed cockpits, and live local services")
    sub.add_parser("goals", help="Validate and display the Elenchus Goal Register (GOALS.md / goals.yaml)")

    p_route = sub.add_parser("route", help="Route a prompt under the 40% local JEPA-X/GWEN/GWAYA policy")
    p_route.add_argument("prompt", help="Task prompt to route")
    p_route.add_argument("--risk", choices=("low", "medium", "high"), default="medium")

    p_gate = sub.add_parser("gate", help="Run fail-closed Elenchus + GWAYA gate on target files")
    p_gate.add_argument("files", nargs="*", type=Path)

    p_ratchet = sub.add_parser("ratchet", help="Run Elenchus append-only defect ratchet")
    p_ratchet.add_argument("--all", action="store_true", help="Run all corpus checks, E5 check, and self-test")

    p_wiki = sub.add_parser("wiki", help="Operate the Karpathy/Spisak Compiled Scientific Wiki")
    wsub = p_wiki.add_subparsers(dest="wiki_cmd", required=True)
    w_ing = wsub.add_parser("ingest", help="Compile a Markdown page into wiki/<category>/")
    w_ing.add_argument("--category", required=True)
    w_ing.add_argument("--title", required=True)
    w_ing.add_argument("--body", required=True)
    w_ing.add_argument("--domain", required=True)
    w_ing.add_argument("--tier", default="X")
    w_ing.add_argument("--receipt", default="")
    w_q = wsub.add_parser("query", help="Search compiled wiki pages")
    w_q.add_argument("query")
    w_q.add_argument("--top-k", type=int, default=5)
    wsub.add_parser("lint", help="Run /second-brain-lint health check")
    wsub.add_parser("seal-raw", help="Seal immutable SHA-256 manifest of raw/ sources")
    wsub.add_parser("cypher", help="Export Neo4j MERGE Cypher statements from wiki/")

    p_night = sub.add_parser("night", help="Execute unified Nightly REM + Wiki Lint + Lesson-I4 Curation cycle")
    p_night.add_argument("--dry-run", action="store_true", help="Plan and curate without mutating logs or GPU")
    p_night.add_argument("--cellgemma-active", action="store_true", default=True)

    p_lean = sub.add_parser("lean-verify", help="Verify a Lean 4 file via real lean kernel + #print axioms + Elenchus")
    p_lean.add_argument("file", type=Path)
    p_lean.add_argument("--constructive", action="store_true", help="Forbid Classical.choice (CryptoShield mode)")

    p_cert = sub.add_parser(
        "lean-certify",
        help="Build Lake spec, audit all axioms, and emit cryptographic SHA-256 certificate (targets --lean-dir or <control-root>/repo/lean4)",
    )
    p_cert.add_argument(
        "--lean-dir",
        type=Path,
        default=None,
        help="Explicit Lean 4 project directory to certify (defaults to <control-root>/repo/lean4, not cwd)",
    )
    p_cert.add_argument("--out", type=Path, default=None, help="Output certificate JSON path")
    p_cert.add_argument("--skip-build", action="store_true", help="Skip `lake build` and certify existing .olean artifacts")

    p_cver = sub.add_parser(
        "lean-cert-verify",
        help="Independently verify a Lean 4 certificate against on-disk sources & .olean binaries (targets --lean-dir or <control-root>/repo/lean4)",
    )
    p_cver.add_argument(
        "--lean-dir",
        type=Path,
        default=None,
        help="Explicit Lean 4 project directory to verify against (defaults to <control-root>/repo/lean4, not cwd)",
    )
    p_cver.add_argument("--cert", type=Path, default=None, help="Certificate JSON path")

    sub.add_parser("live-check", help="Run zero-VRAM live integration checks against local JEPA, Redis, Kafka, Ollama")
    sub.add_parser("dream-verify", help="Verify P0 Null-Space LoRA + GRPO math invariants and 10->20->30->40% cascade config")

    p_dtrain = sub.add_parser("dream-train", help="Execute live Dream Redis harvest + P0 LoRA/GRPO/DPO daily post-training")
    p_dtrain.add_argument("--mode", choices=("consolidate-only", "full-posttrain"), default="full-posttrain")
    p_dtrain.add_argument("--device", choices=("auto", "cuda", "cpu"), default="auto")
    p_dtrain.add_argument("--steps", type=int, default=14)
    p_dtrain.add_argument("--skip-7b", action="store_true", help="Skip local 7B Gwen stage and emit Spot T4 handoff")
    p_dtrain.add_argument("--receipt-out", type=Path, default=None, help="Optional extra JSON path for training receipt")

    p_t4 = sub.add_parser(
        "t4-exec",
        help="Check, plan, or execute the P0 null-space proxy step (2,048-parameter adapter, no base model) on a free Tesla T4",
    )
    p_t4.add_argument("--mode", choices=("check", "plan", "execute"), default="check")
    p_t4.add_argument("--job", choices=("all", "jepa_x", "gwaya", "gwen", "quantumlm", "biolm", "seclm"), default="all")
    p_t4.add_argument("--dream-dir", type=Path, default=None, help="Override Dream datasets directory")
    p_t4.add_argument("--quantum-repo", type=Path, default=None, help="Path to SocrateAI-Scientific-QuantumComputing checkout")
    p_t4.add_argument("--oncology-repo", type=Path, default=None, help="Path to SocrateAI-Scientific-Oncology-Epigenetics checkout")
    p_t4.add_argument("--crypto-repo", type=Path, default=None, help="Path to SocrateAI-Scientific-CryptoShield checkout")
    p_t4.add_argument("--steps", type=int, default=24, help="Optimization steps per proxy job")
    p_t4.add_argument(
        "--allow-cpu-fallback",
        action="store_true",
        help="Without CUDA, run a CPU check that trains nothing; the run is reported not_run (exit 2), never pass",
    )

    p_egm = sub.add_parser(
        "egm-verify",
        help="Run Google Elephant-Goldfish Model (EGM) independent verification on GCP Tesla T4 or CPU dry-run",
    )
    p_egm.add_argument("--target-repo", type=Path, required=True, help="Read-only target repository path to audit")
    p_egm.add_argument("--producer-model", default="gemini-2.5-pro", help="Producer model identifier")
    p_egm.add_argument("--verifier-model", default="qwen2.5-coder:7b", help="Independent Goldfish verifier model")
    p_egm.add_argument("--prereg", action="append", type=Path, default=None, help="Explicit prereg/*.json path(s)")
    p_egm.add_argument("--work-dir", type=Path, default=DEFAULT_EGM_T4_WORK_DIR, help="Disk-2 output directory")
    p_egm.add_argument("--receipt-out", type=Path, default=None, help="Optional SHA-256 receipt output path")
    p_egm.add_argument("--allow-cpu-dry-run", action="store_true", help="Allow CPU dry-run when no GPU is present")

    sub.add_parser("mcp", help="Start unified agora-brain-mcp JSON-RPC 2.0 stdio server")

    p_brain = sub.add_parser("brain", help="Operate Version C 4-Plane Sovereign Memory, CodeNib, and AttentionMatter v2")
    bsub = p_brain.add_subparsers(dest="brain_cmd", required=True)
    b_stat = bsub.add_parser("status", help="Inspect RunuX/rusty-leveldb UDS broker, C-ABI core, Lean cert & 0 MiB VRAM")
    b_stat.add_argument("--socket", type=Path, default=None, help="Override runux-brain-kv Unix socket path")
    b_stat.add_argument("--key-file", type=Path, default=None, help="Override RUNUX_KV_CAP_KEY_FILE path")
    b_stat.add_argument("--core-lib", type=Path, default=None, help="Override AGORA_ATTENTION_CORE_LIB path")

    b_mut = bsub.add_parser("mutate", help="Add, supersede, forget, or undo a Version C memory record")
    b_mut.add_argument("--op", choices=("add", "supersede", "forget", "undo"), required=True)
    b_mut.add_argument("--plane", default="long_term")
    b_mut.add_argument("--content", default="")
    b_mut.add_argument("--record-id", default="")
    b_mut.add_argument("--tier", default="X")
    b_mut.add_argument("--receipt", default="")
    b_mut.add_argument("--supersedes-id", default="")
    b_mut.add_argument("--mutation-id", default="")

    b_idx = bsub.add_parser("index", help="Index a Python, Rust, or Lean 4 file into CodeNib manifest")
    b_idx.add_argument("file", type=Path)
    b_idx.add_argument("--repo", default="AgoraSwarmHermes")

    b_qry = bsub.add_parser("query", help="Query indexed Python/Rust/Lean 4 CodeNib symbols with Light PPR")
    b_qry.add_argument("query")
    b_qry.add_argument("--lang", default="all")
    b_qry.add_argument("--level", choices=("L1", "L2", "L3"), default="L1")
    b_qry.add_argument("--top-k", type=int, default=8)

    b_asm = bsub.add_parser("assemble", help="Assemble Voie 0 + 4-plane Prefix-Cache context via AttentionMatterAdapter")
    b_asm.add_argument("query")
    b_asm.add_argument("--mode", default="SURGICAL")
    b_asm.add_argument("--num-ctx", type=int, default=8192)
    b_asm.add_argument("--min-tier", default="X")
    b_asm.add_argument("--lane0", action="append", default=None)

    b_ho = bsub.add_parser("handoff", help="Publish or fetch a signed cross-agent ContextHandoffPacket")
    b_ho.add_argument("--action", choices=("publish", "fetch"), required=True)
    b_ho.add_argument("--task-id", required=True)
    b_ho.add_argument("--from-agent", default="producer")
    b_ho.add_argument("--to-agent", default="verifier")
    b_ho.add_argument("--requester-agent", default=None)
    b_ho.add_argument("--role-boundary", default="producer_to_verifier")
    b_ho.add_argument("--ttl", type=int, default=600)

    add_node_parser(sub)

    p_loop = sub.add_parser("loop", help="PR task orchestration (plan only; never executes or merges)")
    lsub = p_loop.add_subparsers(dest="loop_cmd", required=True)
    l_plan = lsub.add_parser("plan", help="Parse a PR body's agora_task block and print its dispatch plan")
    l_plan.add_argument("--pr-body", type=Path, required=True, help="File holding the PR/Issue description")
    l_plan.add_argument("--worktrees-root", type=Path, default=None, help="Override Disk-2 worktrees root")

    args = parser.parse_args(argv)
    paths = AgoraPaths.resolve(control_root=args.control_root)

    if args.cmd == "doctor":
        rep = run_doctor(paths=paths)
        _print_json(report_to_dict(rep))
        return 0

    if args.cmd == "goals":
        reg, errs = load_goal_register(paths.repo_root / "goals" / "goals.yaml")
        _print_json({"valid": len(errs) == 0, "errors": errs, "register": asdict(reg)})
        return 0 if not errs else 1

    if args.cmd == "route":
        dec = route_task(args.prompt, epistemic_risk=args.risk)
        _print_json(asdict(dec))
        return 0

    if args.cmd == "gate":
        res = run_gate_on_files(list(args.files))
        _print_json(
            {
                "status": res.status,
                "exit_code": res.exit_code,
                "subjects_scanned": res.subjects_scanned,
                "penalty_energy": res.penalty_energy,
                "findings": [asdict(f) for f in res.findings],
            }
        )
        return res.exit_code

    if args.cmd == "ratchet":
        rep = run_ratchet(paths.repo_root / "corpus", include_self_test=True)
        _print_json(asdict(rep))
        return 0 if rep.all_passed else 1

    if args.cmd == "wiki":
        if args.wiki_cmd == "ingest":
            p = ingest_page(
                paths.wiki_root,
                category=args.category,
                title=args.title,
                body=args.body,
                domain=args.domain,
                epistemic_tier=args.tier,
                oracle_receipt_sha256=args.receipt,
            )
            _print_json({"written_path": str(p)})
            return 0
        if args.wiki_cmd == "query":
            _print_json({"hits": query_wiki(paths.wiki_root, args.query, top_k=args.top_k)})
            return 0
        if args.wiki_cmd == "lint":
            rep = lint_wiki(paths.wiki_root)
            _print_json(asdict(rep))
            return 0 if rep.passed else 1
        if args.wiki_cmd == "seal-raw":
            _print_json({"sealed_files": seal_raw_manifest(paths.wiki_root)})
            return 0
        if args.wiki_cmd == "cypher":
            stmts = compile_wiki_to_cypher(paths.wiki_root)
            sys.stdout.write("\n".join(stmts) + ("\n" if stmts else ""))
            return 0

    if args.cmd == "night":
        doc = run_doctor(paths=paths)
        res = run_nightly_cycle(
            wiki_root=paths.wiki_root,
            distill_jsonl=paths.nightly_root / "snapshots" / "stm_distill_latest.jsonl",
            output_dir=paths.nightly_root / "datasets",
            free_vram_mib=doc.t4_vram_free_mib or 0,
            cellgemma_lock_active=bool(args.cellgemma_active),
            dry_run=bool(args.dry_run),
        )
        _print_json(res)
        return 0 if res["wiki_lint_passed"] else 1

    if args.cmd == "lean-verify":
        res = verify_lean_file(args.file, constructive_only=bool(args.constructive))
        _print_json(asdict(res))
        return res.exit_code

    if args.cmd == "lean-certify":
        lean_dir = args.lean_dir.resolve() if args.lean_dir is not None else (paths.repo_root / "lean4")
        out_path = args.out or (lean_dir / "AGORA_SPEC_CERTIFICATE.json")
        cert = generate_lean4_certificate(lean_dir, output_path=out_path, run_lake_build=not bool(args.skip_build))
        _print_json(cert)
        return 0 if cert["epistemic_tier"] == "A" else 1

    if args.cmd == "lean-cert-verify":
        lean_dir = args.lean_dir.resolve() if args.lean_dir is not None else (paths.repo_root / "lean4")
        cert_path = args.cert or (lean_dir / "AGORA_SPEC_CERTIFICATE.json")
        vres = verify_lean4_certificate(cert_path, lean_dir)
        _print_json(verification_to_dict(vres))
        return 0 if vres.valid else 1

    if args.cmd == "live-check":
        client = JepaLeanLMClient()
        redis_client = RedisCliClient()
        summary: dict[str, object] = {
            "kafka_amcp_9092": check_kafka_broker_ready(),
            "redis_local_6379": redis_client.ping(),
        }
        try:
            h = client.v2_health()
            summary["jepa_leanlm_8094"] = {"ok": h.get("status") == "ok", "bank_theorems": h.get("bank_theorems_aligned")}
        except Exception as exc:
            summary["jepa_leanlm_8094"] = {"ok": False, "error": str(exc)}
        try:
            embs = client.embed_cpu_1536(["theorem t : 1 + 1 = 2 := rfl"])
            summary["jepa_embed_cpu_8096"] = {"ok": bool(embs), "dim": len(embs[0]) if embs else 0}
        except Exception as exc:
            summary["jepa_embed_cpu_8096"] = {"ok": False, "error": str(exc)}
        try:
            tags = client.list_ollama_models()
            summary["ollama_11434"] = {"ok": True, "models_count": len(tags)}
        except Exception as exc:
            summary["ollama_11434"] = {"ok": False, "error": str(exc)}
        _print_json(summary)
        return 0

    if args.cmd == "dream-verify":
        p0 = verify_p0_nullspace_lora_and_grpo_step()
        _print_json(
            {
                "ramp_stages": list(FOUR_STAGE_LADDER),
                "openweight_cascade_order": list(OPENWEIGHT_CASCADE_ORDER),
                "p0_nullspace_grpo_check": p0,
            }
        )
        return 0 if p0["p0_orthogonality_verified"] else 1

    if args.cmd == "dream-train":
        receipt = run_daily_dream_posttraining_cycle(
            paths,
            mode=args.mode,
            requested_device=args.device,
            steps=args.steps,
            include_7b=not bool(args.skip_7b),
        )
        if args.receipt_out is not None:
            args.receipt_out.parent.mkdir(parents=True, exist_ok=True)
            args.receipt_out.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _print_json(receipt)
        return 0 if receipt.get("status") in ("ok", "paused") else 1

    if args.cmd == "t4-exec":
        if args.mode == "check":
            snap = probe_t4_device()
            _print_json(asdict(snap))
            return 0 if snap.admission_ok else 2
        if args.mode == "plan":
            specs = build_free_t4_execution_plan(
                paths=paths,
                dream_dir=args.dream_dir,
                quantum_repo=args.quantum_repo,
                oncology_repo=args.oncology_repo,
                crypto_repo=args.crypto_repo,
                job_filter=args.job,
            )
            _print_json(
                {
                    "control_root": str(paths.control_root),
                    "job_kind": T4_JOB_KIND,
                    "job_description": T4_JOB_DESCRIPTION,
                    "jobs": [asdict(s) for s in specs],
                }
            )
            return 0 if specs else 2
        rep_t4 = execute_free_t4_training(
            paths=paths,
            dream_dir=args.dream_dir,
            quantum_repo=args.quantum_repo,
            oncology_repo=args.oncology_repo,
            crypto_repo=args.crypto_repo,
            job_filter=args.job,
            steps=args.steps,
            require_cuda=not bool(args.allow_cpu_fallback),
        )
        _print_json(asdict(rep_t4))
        return rep_t4.exit_code

    if args.cmd == "egm-verify":
        rep_egm = run_egm_goldfish_t4_verification(
            target_repo=args.target_repo,
            work_dir=args.work_dir,
            producer_model=args.producer_model,
            verifier_model=args.verifier_model,
            prereg_paths=args.prereg,
            receipt_out=args.receipt_out,
            require_cuda=not bool(args.allow_cpu_dry_run),
            allow_cpu_dry_run=bool(args.allow_cpu_dry_run),
        )
        _print_json(rep_egm)
        return int(rep_egm["exit_code"])

    if args.cmd == "mcp":
        serve_stdio(paths=paths)
        return 0

    if args.cmd == "brain":
        if args.brain_cmd == "status":
            rep_brain = inspect_version_c_service(
                paths,
                socket_path=args.socket,
                cap_key_file=args.key_file,
                core_lib_path=args.core_lib,
            )
            _print_json(rep_brain)
            return 0 if rep_brain["ready_for_t4_coexistence"] else 1
        if args.brain_cmd == "mutate":
            out_mut = dispatch_tool(
                "brain_memory_mutate",
                {
                    "op": args.op,
                    "plane": args.plane,
                    "content": args.content,
                    "record_id": args.record_id,
                    "epistemic_tier": args.tier,
                    "receipt_sha256": args.receipt,
                    "supersedes_id": args.supersedes_id,
                    "mutation_id": args.mutation_id,
                },
                paths=paths,
            )
            _print_json(out_mut)
            return 0 if out_mut.get("ok") else 1
        if args.brain_cmd == "index":
            out_idx = dispatch_tool(
                "brain_code_manifest_query",
                {"action": "index_file", "file": str(args.file), "repo": args.repo},
                paths=paths,
            )
            _print_json(out_idx)
            return 0
        if args.brain_cmd == "query":
            out_qry = dispatch_tool(
                "brain_code_manifest_query",
                {
                    "action": "query",
                    "query": args.query,
                    "lang": args.lang,
                    "level": args.level,
                    "top_k": args.top_k,
                },
                paths=paths,
            )
            _print_json(out_qry)
            return 0
        if args.brain_cmd == "assemble":
            asm_args: dict[str, object] = {
                "query": args.query,
                "mode": args.mode,
                "target_num_ctx": args.num_ctx,
                "min_tier": args.min_tier,
            }
            if args.lane0:
                asm_args["lane0_invariants"] = list(args.lane0)
            out_asm = dispatch_tool("brain_context_assemble", asm_args, paths=paths)
            _print_json(out_asm)
            return 0
        if args.brain_cmd == "handoff":
            ho_args: dict[str, object] = {
                "action": args.action,
                "task_id": args.task_id,
                "from_agent": args.from_agent,
                "to_agent": args.to_agent,
                "role_boundary": args.role_boundary,
                "ttl_seconds": args.ttl,
            }
            if args.requester_agent is not None:
                ho_args["requester_agent"] = args.requester_agent
            out_ho = dispatch_tool("brain_handoff", ho_args, paths=paths)
            _print_json(out_ho)
            return 0 if out_ho.get("ok") else 1

    if args.cmd == "node":
        return run_node(args)

    if args.cmd == "loop" and args.loop_cmd == "plan":
        reg, errs = load_goal_register(paths.repo_root / "goals" / "goals.yaml")
        if errs:
            _print_json({"accepted": False, "reason": "invalid goal register", "errors": errs})
            return 2
        try:
            contract = parse_pr_task_contract(args.pr_body.read_text(encoding="utf-8"))
        except (OSError, ValueError, KeyError) as exc:
            _print_json({"accepted": False, "reason": f"invalid agora_task contract: {exc}"})
            return 2
        plan = plan_pr_dispatch(
            contract,
            goal_register=reg,
            worktrees_root=args.worktrees_root or paths.worktrees_root,
        )
        out = asdict(plan)
        out["worktree_dir"] = str(plan.worktree_dir) if plan.worktree_dir else None
        _print_json({"contract": asdict(contract), "plan": out})
        return 0 if plan.accepted else 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
