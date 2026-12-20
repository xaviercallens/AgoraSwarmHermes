"""Additional coverage tests for MCP tools, CLI subcommands, doctor, config, and error paths."""

from __future__ import annotations

import io
import json
from pathlib import Path
import pytest

from agora_control import doctor
from agora_control.config import AgoraPaths
from agora_control.cli import main as cli_main
from agora_control.elenchus_gate import check_lean_source, check_rust_source, run_gate_on_files
from agora_control.loops.maieutics_elenchus_loop import run_maieutics_elenchus_loop
from agora_control.loops.nightly_distillation_loop import run_nightly_cycle
from agora_control.loops.pr_swarm_loop import parse_pr_task_contract, plan_pr_dispatch
from agora_control.goals import load_goal_register
from agora_control.second_brain.mcp_server import dispatch_tool, handle_jsonrpc_request, serve_stdio
from agora_control.second_brain.wiki_engine import ingest_page, lint_wiki, query_wiki, seal_raw_manifest


def test_mcp_all_tools_and_error_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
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
    ingest_page(paths.wiki_root, category="concepts", title="SIGReg", body="Pre-norm isotropy.", domain="jepa")
    q_res = dispatch_tool("brain_wiki_query", {"query": "SIGReg", "top_k": 3}, paths=paths)
    assert q_res["count"] == 1

    r_res = dispatch_tool("brain_route_40_60", {"prompt": "Prove lean 4 theorem", "epistemic_risk": "invalid"}, paths=paths)
    assert r_res["execution_tier"] == "local_open_weight"

    g_res = dispatch_tool("brain_elenchus_gate", {"paths": [str(repo_root / "corpus/fixtures/c1_clean.lean")]}, paths=paths)
    assert g_res["status"] == "pass"

    err_tool = handle_jsonrpc_request(
        {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "no_such_tool", "arguments": {}}},
        paths=paths,
    )
    assert "error" in err_tool

    err_method = handle_jsonrpc_request({"jsonrpc": "2.0", "id": 10, "method": "unknown/method"}, paths=paths)
    assert err_method["error"]["code"] == -32601

    # Test stdio loop with notification + valid request
    fake_in = io.StringIO(
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
        + json.dumps({"jsonrpc": "2.0", "id": 11, "method": "initialize"}) + "\n"
    )
    fake_out = io.StringIO()
    monkeypatch.setattr("sys.stdin", fake_in)
    monkeypatch.setattr("sys.stdout", fake_out)
    serve_stdio(paths=paths)
    assert '"agora-brain-mcp"' in fake_out.getvalue()


def test_doctor_and_config_env_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGORA_CONTROL_ROOT", str(tmp_path))
    p = AgoraPaths.resolve()
    assert p.control_root == tmp_path.resolve()

    monkeypatch.setattr(doctor, "_query_gpu_free_mib", lambda: 1200)
    rep = doctor.run_doctor(paths=p)
    assert rep.t4_vram_guard_ok is False
    assert any("4,300 MiB" in w for w in rep.warnings)
    d = doctor.report_to_dict(rep)
    assert d["t4_vram_free_mib"] == 1200


def test_remaining_edge_branches(tmp_path: Path) -> None:
    # Lean vacuous theorem + secret leak in lean/rust/generic file
    fake_tok = "hm-" + "q" * 24
    assert any(f.code == "ELENCHUS_WIND_EGG_PROP_TRUE" for f in check_lean_source("theorem vac : True := trivial\n"))
    assert any(f.code == "SECRET_TOKEN_LEAK" for f in check_lean_source(f"-- {fake_tok}\n"))
    assert any(f.code == "SECRET_TOKEN_LEAK" for f in check_rust_source(f"// {fake_tok}\n"))
    txt = tmp_path / "notes.txt"
    txt.write_text(f"leak {fake_tok}\n", encoding="utf-8")
    assert run_gate_on_files([txt]).status == "fail"

    # Rust loop + advisor rejection
    out = run_maieutics_elenchus_loop(
        prompt="Verify rust function",
        language="rust",
        local_generator=lambda _p, _t, _k: "fn ok(x: u64) -> u64 { x }",
        frontier_generator=lambda _p, _t, _k: "",
        advisor_reviewer=lambda _p, _c, _m: (False, "Advisor flagged semantic drift"),
    )
    assert not out.solved and not out.advisor_verdict

    # Nightly VRAM deferral & non-dry-run logging
    wiki_root = tmp_path / "agora-wiki"
    ingest_page(wiki_root, category="concepts", title="TestPage", body="Hello.", domain="ai")
    res_defer = run_nightly_cycle(
        wiki_root=wiki_root,
        distill_jsonl=tmp_path / "empty.jsonl",
        output_dir=tmp_path / "ds_defer",
        free_vram_mib=2000,
        cellgemma_lock_active=False,
        dry_run=False,
    )
    assert res_defer["gpu_target"] == "deferred_vram_guard"

    res_t4 = run_nightly_cycle(
        wiki_root=wiki_root,
        distill_jsonl=tmp_path / "empty.jsonl",
        output_dir=tmp_path / "ds_t4",
        free_vram_mib=6000,
        cellgemma_lock_active=False,
        dry_run=True,
    )
    assert res_t4["gpu_target"] == "t4_spot_local_leased"

    # PR contract modes + invalid contract
    repo_root = Path(__file__).resolve().parents[1]
    reg, _ = load_goal_register(repo_root / "goals" / "goals.yaml")
    with pytest.raises(ValueError):
        parse_pr_task_contract("no yaml contract here")
    with pytest.raises(ValueError):
        parse_pr_task_contract("agora_task:\n  id: T\n  repo: a/b\n  execution_mode: bad_mode\n")

    for mode, expect_accepted in (("single_harness", True), ("cs_interactive", True), ("xdeer_research", False)):
        c = parse_pr_task_contract(
            f"agora_task:\n  id: T1\n  goal_id: G1\n  repo: x/y\n  execution_mode: {mode}\n"
        )
        pl = plan_pr_dispatch(c, goal_register=reg, worktrees_root=tmp_path / "wt")
        # xdeer_research fails closed: no runner, and agora-wiki/raw/ is human-only (R-82)
        assert pl.accepted is expect_accepted
    c_bad_goal = parse_pr_task_contract("agora_task:\n  id: T2\n  goal_id: NOPE\n  repo: x/y\n")
    assert not plan_pr_dispatch(c_bad_goal, goal_register=reg, worktrees_root=tmp_path / "wt").accepted

    # Wiki query empty + seal-raw + cypher CLI + broken wikilink lint
    assert query_wiki(wiki_root, "!") == []
    seal_raw_manifest(wiki_root)
    ingest_page(wiki_root, category="concepts", title="BrokenRef", body="See [[concepts/does-not-exist]].", domain="ai")
    assert not lint_wiki(wiki_root).passed

    (tmp_path / "repo").symlink_to(repo_root)
    assert cli_main(["--control-root", str(tmp_path), "wiki", "seal-raw"]) == 0
    assert cli_main(["--control-root", str(tmp_path), "wiki", "cypher"]) == 0
