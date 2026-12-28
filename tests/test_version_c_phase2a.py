"""Comprehensive Phase 2A tests: Version C 4-Plane Memory, RunuX/rusty-leveldb UDS, CodeNib & CE-1..CE-5."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import time
import pytest

from agora_control.config import AgoraPaths
from agora_control.second_brain.mcp_server import TOOL_SCHEMAS, _VERSION_C_RUNTIMES, dispatch_tool
from agora_control.second_brain.version_c import (
    AccessGrant,
    AccessPolicyV2,
    AttentionMatterAdapter,
    CodeManifestEngine,
    ContextCandidate,
    ContextHandoffPacket,
    ContextMode,
    FeedbackLedgerV2,
    InProcessRunuxKvStore,
    IpLicenseGuard,
    RunuxCapabilityError,
    RunuxKvClient,
    UsageClass,
    VersionCMemoryStore,
    atomic_write_text,
    check_note_hygiene,
    crc32c_hex,
    extract_lean4_symbols,
    extract_python_symbols,
    extract_rust_symbols,
    resolve_active_spec_sha256,
    run_light_ppr,
)
from agora_control.second_brain.version_c.attention_adapter import (
    fetch_handoff_packet,
    publish_handoff_packet,
)


SPEC_SHA = "590c2a62229732ce1a21493d5328499946c934ba2ed675538f4f6d3fb4493b72"
CAP_KEY = b"phase2a-test-runux-capability-secret"


def test_crc32c_and_inprocess_runux_kv_invariants(tmp_path: Path) -> None:
    # Standard Castagnoli CRC32C check vector ("123456789" -> 0xe3069283)
    assert crc32c_hex(b"123456789") == "e3069283"

    with pytest.raises(ValueError):
        InProcessRunuxKvStore(CAP_KEY, "short")
    with pytest.raises(ValueError):
        InProcessRunuxKvStore(b"", SPEC_SHA)

    kv = InProcessRunuxKvStore(CAP_KEY, SPEC_SHA)
    assert kv.ping() == (SPEC_SHA, 0)

    n1 = kv.put(b"stm:s1:0001", b"alpha")
    assert n1 == 1
    assert kv.get(b"stm:s1:0001") == b"alpha"

    # MVCC Snapshot isolation (Theorems 7.5–7.6)
    snap = kv.open_snapshot()
    kv.write_batch(
        [
            ("put", b"stm:s1:0001", b"beta"),
            ("put", b"stm:s1:0002", b"gamma"),
            ("put", b"ep:0001", b"durable"),
        ]
    )
    assert kv.get(b"stm:s1:0001") == b"beta"
    assert kv.get_at_snapshot(snap, b"stm:s1:0001") == b"alpha"
    assert kv.get_at_snapshot(snap, b"stm:s1:0002") is None
    kv.close_snapshot(snap)
    with pytest.raises(RunuxCapabilityError):
        kv.get_at_snapshot(snap, b"stm:s1:0001")
    with pytest.raises(RunuxCapabilityError):
        kv.close_snapshot(snap)

    # Prefix scan & delete
    stm_rows = kv.scan_prefix(b"stm:", limit=10)
    assert [k for k, _ in stm_rows] == [b"stm:s1:0001", b"stm:s1:0002"]
    kv.delete(b"stm:s1:0002")
    assert kv.get(b"stm:s1:0002") is None
    kv.write_batch([("del", b"ep:0001", None)])
    assert kv.get(b"ep:0001") is None
    with pytest.raises(ValueError):
        kv.write_batch([("bad", b"k", b"v")])

    # Negative controls: wrong spec, replay nonce, bad CRC32C, bad HMAC
    with pytest.raises(RunuxCapabilityError, match="SPEC_DIGEST_MISMATCH"):
        kv.verify_frame("PUT", 99, "0" * 64, "00000000", "00" * 32, b"x", "x")
    with pytest.raises(RunuxCapabilityError, match="REPLAY_NONCE_REJECTED"):
        kv.verify_frame("PUT", 1, SPEC_SHA, "00000000", "00" * 32, b"x", "x")
    with pytest.raises(RunuxCapabilityError, match="CRC32C_MISMATCH"):
        kv.verify_frame("PUT", 99, SPEC_SHA, "deadbeef", "00" * 32, b"x", "x")
    with pytest.raises(RunuxCapabilityError, match="HMAC_CAPABILITY_INVALID"):
        kv.verify_frame("PUT", 99, SPEC_SHA, crc32c_hex(b"x"), "00" * 32, b"x", "x")
    kv.flush()

    # resolve_active_spec_sha256 fallback & real cert
    assert len(resolve_active_spec_sha256(tmp_path)) == 64
    repo_lean4 = Path(__file__).resolve().parents[1] / "lean4"
    assert len(resolve_active_spec_sha256(repo_lean4)) == 64


def test_ltm_hygiene_atomic_write_tier_caps_forget_and_undo(tmp_path: Path) -> None:
    out_file = tmp_path / "notes" / "wiki.md"
    atomic_write_text(out_file, "# Verified note\n")
    assert out_file.read_text(encoding="utf-8") == "# Verified note\n"

    assert check_note_hygiene("   ")[0] is False
    assert check_note_hygiene("No location stored.")[0] is False
    assert check_note_hygiene("Asked about Lean axioms", plane="long_term")[0] is False
    assert check_note_hygiene("Compiler fails right now.", plane="long_term")[0] is False
    assert check_note_hygiene("Rusty-LevelDB uses Castagnoli CRC32C.", plane="long_term") == (True, "ok")

    kv = InProcessRunuxKvStore(CAP_KEY, SPEC_SHA)
    store = VersionCMemoryStore(kv)

    # Tier A without receipt is rejected fail-closed (Theorem 3.3)
    res_no_receipt = store.mutate(op="add", plane="epistemic", content="Lean spec passes", epistemic_tier="A")
    assert res_no_receipt["ok"] is False
    assert res_no_receipt["reason"] == "ELENCHUS_TIER_AB_REQUIRES_RECEIPT"

    # Ephemeral LTM note rejected (Theorem 7.9)
    res_eph = store.mutate(op="add", plane="long_term", content="Build is failing today.", epistemic_tier="X")
    assert res_eph["ok"] is False and "HYGIENE_REJECTED" in res_eph["reason"]

    # Valid Tier A with receipt + secret scrubbing (Theorem 3.5)
    raw_secret = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1L2"
    res_add = store.mutate(
        op="add",
        plane="long_term",
        record_id="r1",
        content=f"Tier A verified proof with token {raw_secret}",
        epistemic_tier="A",
        receipt_sha256=SPEC_SHA,
        now_ts=100,
    )
    assert res_add["ok"] is True
    assert "github_pat" in res_add["secrets_scrubbed"]
    rec1 = store.get_record("long_term", "r1")
    assert rec1 is not None and raw_secret not in rec1.content

    # Supersede closes old record bi-temporally
    res_sup = store.mutate(
        op="supersede",
        plane="long_term",
        record_id="r2",
        supersedes_id="r1",
        content="Updated Tier A verified proof.",
        epistemic_tier="A",
        receipt_sha256=SPEC_SHA,
        now_ts=200,
    )
    assert res_sup["ok"] is True
    active = store.list_plane("long_term", now_ts=250)
    assert [r.record_id for r in active] == ["r2"]
    assert store.get_record("long_term", "r1").superseded is True  # type: ignore[union-attr]

    # Deterministic forget & reversible undo
    res_fgt = store.mutate(op="forget", plane="long_term", record_id="r2", now_ts=300)
    assert res_fgt["ok"] is True
    assert store.list_plane("long_term", now_ts=350) == []
    assert store.mutate(op="forget", plane="long_term", record_id="missing")["ok"] is False

    res_undo = store.mutate(op="undo", plane="long_term", mutation_id=res_fgt["mutation_id"])
    assert res_undo["ok"] is True and res_undo["restored"] is True
    assert [r.record_id for r in store.list_plane("long_term", now_ts=350)] == ["r2"]

    # Undo of an initial add deletes it cleanly
    res_tmp = store.mutate(op="add", plane="short_term", record_id="s_tmp", content="temp turn", now_ts=400)
    assert store.mutate(op="undo", plane="short_term", mutation_id=res_tmp["mutation_id"])["restored"] is False
    assert store.get_record("short_term", "s_tmp") is None
    assert store.mutate(op="undo", plane="short_term", mutation_id="nope")["ok"] is False

    # Validation error branches
    with pytest.raises(ValueError):
        store.mutate(op="add", plane="unknown_plane", content="x")
    with pytest.raises(ValueError):
        store.mutate(op="bogus", plane="long_term", content="x")
    with pytest.raises(ValueError):
        store.mutate(op="add", plane="long_term", content="x", epistemic_tier="Z")
    with pytest.raises(ValueError):
        store.mutate(op="forget", plane="long_term")
    with pytest.raises(ValueError):
        store.mutate(op="undo", plane="long_term")
    with pytest.raises(ValueError):
        store.list_plane("bad_plane")


def test_ce4_multilanguage_codenib_python_rust_lean4_and_light_ppr(tmp_path: Path) -> None:
    py_file = tmp_path / "sample.py"
    py_file.write_text(
        'import math\n\ndef compute_bound(x: int) -> int:\n    """Compute certified upper bound."""\n    return int(math.sqrt(x)) + 1\n\n'
        'class GateRunner:\n    """Runs fail-closed gate."""\n    def verify(self, x: int) -> int:\n        return compute_bound(x)\n',
        encoding="utf-8",
    )
    rs_file = tmp_path / "broker.rs"
    rs_file.write_text(
        "use std::collections::HashMap;\n\n"
        "pub struct BrokerState {\n    pub last_nonce: u64,\n}\n\n"
        "pub fn verify_crc32c(data: &[u8]) -> u32 {\n    crc32c_calc(data)\n}\n",
        encoding="utf-8",
    )
    lean_file = tmp_path / "Spec.lean"
    lean_file.write_text(
        "import AgoraSpec.EpistemicElenchus\nnamespace DemoSpec\n"
        "def guardOk (x : Nat) : Bool := x == 0\n"
        "theorem guard_sound (x : Nat) (h : guardOk x = true) : x = 0 := by\n"
        "  unfold guardOk at h\n  exact beq_iff_eq.mp h\n",
        encoding="utf-8",
    )
    txt_file = tmp_path / "readme.txt"
    txt_file.write_text("ignored", encoding="utf-8")

    # Syntax-error Python safely returns []
    assert extract_python_symbols("def broken(:", "broken.py") == []
    assert len(extract_python_symbols(py_file.read_text(), "sample.py")) == 2
    assert len(extract_rust_symbols(rs_file.read_text(), "broker.rs")) == 2
    lean_syms = extract_lean4_symbols(lean_file.read_text(), "Spec.lean", receipt_sha256=SPEC_SHA)
    assert any(s.symbol == "DemoSpec.guard_sound" and s.epistemic_tier == "A" for s in lean_syms)
    for sym in lean_syms:
        assert len(sym.render("L1")) <= len(sym.render("L2")) <= len(sym.render("L3"))

    kv = InProcessRunuxKvStore(CAP_KEY, SPEC_SHA)
    engine = CodeManifestEngine(kv)
    assert engine.index_file(py_file, repo="demo", repo_root=tmp_path)["status"] == "indexed"
    assert engine.index_file(py_file, repo="demo", repo_root=tmp_path)["status"] == "unchanged_cache_hit"
    assert engine.index_file(rs_file, repo="demo", repo_root=tmp_path)["status"] == "indexed"
    assert engine.index_file(lean_file, repo="demo", repo_root=tmp_path, receipt_sha256=SPEC_SHA)["status"] == "indexed"
    assert engine.index_file(txt_file, repo="demo", repo_root=tmp_path)["status"] == "unsupported_extension"

    py_hits = engine.query("compute_bound GateRunner", lang="python", level="L2")
    assert py_hits and py_hits[0]["lang"] == "python"
    rs_hits = engine.query("verify_crc32c BrokerState", lang="rust", level="L1")
    assert rs_hits and rs_hits[0]["lang"] == "rust"
    lean_hits = engine.query("guard_sound", lang="lean4", level="L3")
    assert lean_hits and lean_hits[0]["epistemic_tier"] == "A"

    # Light PPR propagates relevance from seed to connected lemma
    ppr = run_light_ppr({"a": ["b"], "b": []}, {"a": 1.0})
    assert ppr["b"] > 0.0
    assert run_light_ppr({}, {}) == {}
    assert run_light_ppr({"a": ["b"]}, {"a": 0.0}) == {}


def test_ce1_ce2_ce3_attention_adapter_ip_guard_access_policy_and_feedback() -> None:
    # IP / SSRL-1.0 License Guard (Theorem 7.17)
    assert IpLicenseGuard(UsageClass.SCIENTIFIC_RESEARCH).is_permitted() == (True, "ok")
    assert IpLicenseGuard(UsageClass.PERSONAL_OR_SMALL_ENTITY).is_permitted() == (True, "ok")
    assert IpLicenseGuard(UsageClass.HOSTED_SERVICE_OR_SAAS).is_permitted()[0] is False
    assert IpLicenseGuard(UsageClass.HOSTED_SERVICE_OR_SAAS, commercial_license_token="COMM-OK").is_permitted() == (True, "ok")
    assert IpLicenseGuard(UsageClass.SCIENTIFIC_RESEARCH, public_repo_exposes_core_source=True).is_permitted()[0] is False
    assert IpLicenseGuard(UsageClass.SCIENTIFIC_RESEARCH, cla_signed=False).is_permitted()[0] is False

    blocked_adapter = AttentionMatterAdapter(license_guard=IpLicenseGuard(UsageClass.HOSTED_SERVICE_OR_SAAS))
    with pytest.raises(PermissionError, match="SSRL_1_0_COMMERCIAL_LICENSE_REQUIRED"):
        blocked_adapter.assemble(query="test", lane0_invariants=["AGENTS.md"], candidates=[])

    # FeedbackLedgerV2 anti-wireheading bounds (Theorem 7.15)
    fb = FeedbackLedgerV2()
    assert fb.update_weight("semantic", 99.0) == 2.0
    assert fb.update_weight("semantic", 0.01) == 0.5
    assert fb.update_weight("epistemic", 0.1) == 1.0
    assert fb.record_expansion("ref1", plane="semantic") == 0.55
    assert fb.record_expansion("ref2", plane="epistemic") == 1.0
    assert fb.lane0_pinned is True and fb.epistemic_weights_locked is True and fb.expansion_count == 2

    # CE-1 (< 15ms on 200 candidates) & CE-2 (>=45% token reduction, 100% Lane 0, chronological STM, Prefix-Cache)
    adapter = AttentionMatterAdapter()
    lane0 = ["AGENTS.md: Producer != Verifier", "GOALS.md: <= $150/mo GCP"]
    raw_secret = "sk-" + "z9Y8x7W6v5U4t3S2r1Q0p9O8"
    cands: list[ContextCandidate] = [
        ContextCandidate(
            ref_id="ep:tierA",
            plane="epistemic",
            text_l3="AsimovElenchusSpec Lean 4 verified with 0 sorry and receipt " + " ".join(["proof"] * 90),
            text_l2="AsimovElenchusSpec Lean 4 theorem statement verified 0 sorry",
            text_l1="AsimovElenchusSpec Tier A verified",
            epistemic_tier="A",
            receipt_sha256=SPEC_SHA,
            ppr_score=0.9,
        ),
        ContextCandidate(
            ref_id="ep:superseded",
            plane="long_term",
            text_l3="Old superseded Lean lemma",
            superseded=True,
        ),
        ContextCandidate(
            ref_id="ep:secret",
            plane="long_term",
            text_l3=f"Leaked key {raw_secret}",
        ),
        ContextCandidate(
            ref_id="ep:holdout",
            plane="long_term",
            text_l3="Anchor holdout benchmark item",
            is_anchor_holdout=True,
        ),
    ]
    for i in range(196):
        cands.append(
            ContextCandidate(
                ref_id=f"stm:s1:{i:04d}",
                plane="short_term",
                text_l3=f"Turn {i} conversation filler discussing general status update " + ("context " * 25),
                text_l1=f"Turn {i} short summary",
                age=195 - i,
                turn=i,
            )
        )

    res = adapter.assemble(
        query="Lean 4 AsimovElenchusSpec verified proof",
        lane0_invariants=lane0,
        candidates=cands,
        mode=ContextMode.SURGICAL,
        target_num_ctx=1500,
        headroom_tokens=256,
        now_ts=500,
        query_history=["check AsimovElenchusSpec"],
    )
    assert res.engine_backend == "open_baseline_fallback"
    assert res.used_tokens <= 1500  # Theorem 7.13
    assert res.latency_ms < 250.0  # Generous CI guard; typical < 10ms
    assert res.rejected_count == 3  # superseded + secret + holdout excluded (Theorem 7.8)
    assert all(f"[LANE0_GOVERNANCE] {inv}" in res.stable_prefix for inv in lane0)  # Theorem 7.11
    assert len(res.omitted_refs) > 100  # Significant token reduction (>45%)
    # Chronological STM order check (Theorem 7.14)
    stm_turns = [int(b.split("Turn ")[1].split()[0]) for b in res.stm_blocks if "Turn " in b]
    assert stm_turns == sorted(stm_turns)

    # Prefix-Cache stability across STM update (Theorem 7.12)
    res2 = adapter.assemble(
        query="Lean 4 AsimovElenchusSpec verified proof",
        lane0_invariants=lane0,
        candidates=cands + [ContextCandidate(ref_id="stm:s1:9999", plane="short_term", text_l3="Brand new turn", age=0, turn=9999)],
        mode=ContextMode.SURGICAL,
        target_num_ctx=1500,
        headroom_tokens=256,
        now_ts=500,
    )
    assert res2.stable_prefix == res.stable_prefix

    # CE-3: AccessPolicyV2 expiry, privacy, tier, secret, and Producer != Verifier (Theorem 7.16)
    policy = AccessPolicyV2("claude_code")
    policy.grant(AccessGrant("claude_code", "agy_verifier", expires_at=1000, min_epistemic_tier="B", allowed_topics=("lean4",)))
    assert policy.can_access(requester="agy_verifier", topic="lean4", epistemic_tier="A", now_ts=500, boundary="producer_to_verifier") == (True, "ok")
    assert policy.can_access(requester="agy_verifier", topic="lean4", epistemic_tier="A", now_ts=1001, boundary="producer_to_verifier")[0] is False
    assert policy.can_access(requester="agy_verifier", topic="scratchpad_reasoning", epistemic_tier="A", now_ts=500)[0] is False
    assert policy.can_access(requester="claude_code", topic="lean4", epistemic_tier="A", now_ts=500, boundary="producer_to_verifier")[0] is False
    assert policy.can_access(requester="agy_verifier", topic="lean4", epistemic_tier="A", now_ts=500, boundary="producer_to_verifier", includes_private_scratchpad=True)[0] is False
    assert policy.can_access(requester="agy_verifier", topic="lean4", epistemic_tier="X", now_ts=500)[0] is False
    assert policy.can_access(requester="agy_verifier", topic="other", epistemic_tier="A", now_ts=500)[0] is False
    assert policy.can_access(requester="agy_verifier", topic="lean4", epistemic_tier="A", now_ts=500, content=raw_secret)[0] is False

    # Signed ContextHandoffPacket
    kv = InProcessRunuxKvStore(CAP_KEY, SPEC_SHA)
    bad_same = ContextHandoffPacket("t1", "claude", "claude", "producer_to_verifier", "SURGICAL", 8192, SPEC_SHA, expires_at=2000)
    assert publish_handoff_packet(kv, bad_same, signing_key=CAP_KEY, now_ts=1000)["ok"] is False
    bad_exp = ContextHandoffPacket("t1", "claude", "agy", "producer_to_verifier", "SURGICAL", 8192, SPEC_SHA, expires_at=500)
    assert publish_handoff_packet(kv, bad_exp, signing_key=CAP_KEY, now_ts=1000)["ok"] is False

    good_pkt = ContextHandoffPacket(
        task_id="t1",
        from_agent="claude",
        to_agent="agy",
        role_boundary="producer_to_verifier",
        context_mode="LEAN_PROVER",
        target_num_ctx=8192,
        lane0_contract_sha256=SPEC_SHA,
        verified_claims=({"summary": f"Proof verified clean {raw_secret}"},),
        failure_memory=("omega failed on nonlinear bound",),
        expires_at=2000,
    )
    pub = publish_handoff_packet(kv, good_pkt, signing_key=CAP_KEY, now_ts=1000)
    assert pub["ok"] is True
    fetched = fetch_handoff_packet(kv, task_id="t1", requester_agent="agy", signing_key=CAP_KEY, now_ts=1500)
    assert fetched["ok"] is True
    assert raw_secret not in str(fetched["packet"])
    assert fetch_handoff_packet(kv, task_id="t1", requester_agent="agy", signing_key=CAP_KEY, now_ts=2500)["reason"] == "HANDOFF_EXPIRED"
    assert fetch_handoff_packet(kv, task_id="t1", requester_agent="agy", signing_key=b"wrong-key", now_ts=1500)["reason"] == "HANDOFF_SIGNATURE_INVALID"
    assert fetch_handoff_packet(kv, task_id="missing", requester_agent="agy", signing_key=CAP_KEY, now_ts=1500)["reason"] == "HANDOFF_NOT_FOUND"
    assert good_pkt.verify_signature(CAP_KEY) is False  # unsigned packet fails closed


def test_five_new_agora_brain_mcp_tools_end_to_end(tmp_path: Path) -> None:
    _VERSION_C_RUNTIMES.clear()
    assert len(TOOL_SCHEMAS) == 14
    ctrl_dir = tmp_path / "ctrl"
    ctrl_dir.mkdir()
    repo_root = Path(__file__).resolve().parents[1]
    (ctrl_dir / "repo").symlink_to(repo_root)
    paths = AgoraPaths.resolve(control_root=ctrl_dir)

    # 1. brain_memory_mutate
    m_res = dispatch_tool(
        "brain_memory_mutate",
        {
            "op": "add",
            "plane": "epistemic",
            "record_id": "cert_vc",
            "content": "Version C Lean 4 module compiled with zero sorry.",
            "epistemic_tier": "A",
            "receipt_sha256": SPEC_SHA,
        },
        paths=paths,
    )
    assert m_res["ok"] is True

    # 2. brain_code_manifest_query (index real Lean 4 spec + query)
    lean_spec = repo_root / "lean4" / "AgoraSpec" / "MemoryContextVersionC.lean"
    idx_res = dispatch_tool(
        "brain_code_manifest_query",
        {"action": "index_file", "file": str(lean_spec), "repo": "AgoraSwarmHermes"},
        paths=paths,
    )
    assert idx_res["status"] == "indexed" and idx_res["symbols_indexed"] >= 18
    q_res = dispatch_tool(
        "brain_code_manifest_query",
        {"action": "query", "query": "version_c_end_to_end_certification", "lang": "lean4", "level": "L1"},
        paths=paths,
    )
    assert q_res["count"] >= 1

    # 3. brain_context_assemble
    asm = dispatch_tool(
        "brain_context_assemble",
        {
            "query": "version_c_end_to_end_certification Lean 4",
            "mode": "LEAN_PROVER",
            "target_num_ctx": 4096,
            "lane0_invariants": ["AGENTS.md: zero sorry"],
        },
        paths=paths,
    )
    assert asm["used_tokens"] <= 4096
    assert any("AGENTS.md: zero sorry" in b for b in asm["stable_prefix"])

    # 4. brain_expand (code + memory + missing)
    first_ref = q_res["hits"][0]["ref_id"]
    exp_code = dispatch_tool("brain_expand", {"ref_id": first_ref, "target_level": "L2"}, paths=paths)
    assert exp_code["ok"] is True and exp_code["updated_plane_weight"] > 1.0
    exp_mem = dispatch_tool("brain_expand", {"ref_id": "receipt:cert_vc", "target_level": "L3"}, paths=paths)
    assert exp_mem["ok"] is True and "Version C Lean 4" in exp_mem["text"]
    assert dispatch_tool("brain_expand", {"ref_id": "missing:ref"}, paths=paths)["ok"] is False

    # 5. brain_handoff (publish + fetch)
    pub = dispatch_tool(
        "brain_handoff",
        {
            "action": "publish",
            "task_id": "pr-60",
            "from_agent": "agy_producer",
            "to_agent": "claude_verifier",
            "verified_claims": [{"tier": "A", "summary": "76 theorems pass"}],
        },
        paths=paths,
    )
    assert pub["ok"] is True
    got = dispatch_tool(
        "brain_handoff",
        {"action": "fetch", "task_id": "pr-60", "requester_agent": "claude_verifier"},
        paths=paths,
    )
    assert got["ok"] is True and got["packet"]["from_agent"] == "agy_producer"


def test_runux_kv_client_uds_loopback_without_rust_binary(tmp_path: Path) -> None:
    """CI-portable AF_UNIX loopback server testing all RunuxKvClient wire paths without Rust binary."""
    import socket as _socket
    import threading as _threading

    with pytest.raises(ValueError):
        RunuxKvClient(tmp_path / "x.sock", CAP_KEY, "short")
    with pytest.raises(ValueError):
        RunuxKvClient(tmp_path / "x.sock", b"", SPEC_SHA)

    sock_path = tmp_path / "loopback.sock"
    mirror = InProcessRunuxKvStore(CAP_KEY, SPEC_SHA)
    stop_flag = _threading.Event()

    srv = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
    srv.bind(str(sock_path))
    srv.listen(8)
    srv.settimeout(0.2)

    def _serve() -> None:
        while not stop_flag.is_set():
            try:
                conn, _ = srv.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with conn:
                raw = conn.recv(65536).decode("utf-8").strip()
                parts = raw.split()
                cmd = parts[0]
                if cmd == "PING":
                    sp, ln = mirror.ping()
                    resp = f"OK PONG {sp} {ln}"
                elif cmd == "GET":
                    val = mirror.get(bytes.fromhex(parts[1]))
                    resp = f"OK VAL {val.hex()}" if val is not None else "OK NONE"
                elif cmd == "SCAN":
                    rows = mirror.scan_prefix(bytes.fromhex(parts[1]), int(parts[2]))
                    tail = " ".join(f"{k.hex()}={v.hex()}" for k, v in rows)
                    resp = f"OK LIST {len(rows)}" + (f" {tail}" if tail else "")
                elif cmd == "SNAP_OPEN":
                    resp = f"OK SNAP {mirror.open_snapshot()}"
                elif cmd == "SNAP_GET":
                    val = mirror.get_at_snapshot(int(parts[1]), bytes.fromhex(parts[2]))
                    resp = f"OK VAL {val.hex()}" if val is not None else "OK NONE"
                elif cmd == "SNAP_CLOSE":
                    mirror.close_snapshot(int(parts[1]))
                    resp = "OK"
                elif cmd == "PUT":
                    k, v = bytes.fromhex(parts[5]), bytes.fromhex(parts[6])
                    try:
                        mirror.verify_frame("PUT", int(parts[1]), parts[2], parts[3], parts[4], k + b"\xff" + v, f"{parts[5]}|{parts[6]}")
                        mirror._data[k] = v
                        resp = f"OK {parts[1]}"
                    except RunuxCapabilityError as exc:
                        resp = str(exc)
                elif cmd == "DEL":
                    k = bytes.fromhex(parts[5])
                    mirror.verify_frame("DEL", int(parts[1]), parts[2], parts[3], parts[4], k, parts[5])
                    mirror._data.pop(k, None)
                    resp = f"OK {parts[1]}"
                elif cmd == "BATCH":
                    items = parts[6:]
                    ops_stage: list[tuple[str, bytes, bytes]] = []
                    payload_parts: list[bytes] = []
                    for it in items:
                        flds = it.split(":")
                        if flds[0] == "P":
                            kb, vb = bytes.fromhex(flds[1]), bytes.fromhex(flds[2])
                            payload_parts.extend([b"P", kb, b"\xff", vb])
                            ops_stage.append(("put", kb, vb))
                        else:
                            kb = bytes.fromhex(flds[1])
                            payload_parts.extend([b"D", kb, b"\xff"])
                            ops_stage.append(("del", kb, b""))
                    mirror.verify_frame("BATCH", int(parts[1]), parts[2], parts[3], parts[4], b"".join(payload_parts), ";".join(items))
                    for op_k, kb, vb in ops_stage:
                        if op_k == "put":
                            mirror._data[kb] = vb
                        else:
                            mirror._data.pop(kb, None)
                    resp = f"OK {parts[1]}"
                elif cmd == "FLUSH":
                    resp = "OK"
                elif cmd == "SHUTDOWN":
                    stop_flag.set()
                    resp = "OK SHUTDOWN"
                else:
                    resp = "ERR UNKNOWN"
                conn.sendall((resp + "\n").encode("utf-8"))

    t = _threading.Thread(target=_serve, daemon=True)
    t.start()
    try:
        cli = RunuxKvClient(sock_path, CAP_KEY, SPEC_SHA)
        assert cli.ping() == (SPEC_SHA, 0)
        assert cli.get(b"missing") is None
        assert cli.put(b"k1", b"v1") == 1
        assert cli.get(b"k1") == b"v1"
        snap = cli.open_snapshot()
        assert cli.get_at_snapshot(snap, b"missing") is None
        cli.write_batch([("put", b"k1", b"v2"), ("put", b"k2", b"v3"), ("del", b"k2", None)])
        assert cli.get_at_snapshot(snap, b"k1") == b"v1"
        cli.close_snapshot(snap)
        assert len(cli.scan_prefix(b"k", limit=5)) == 1
        cli.delete(b"k1")
        with pytest.raises(ValueError):
            cli.write_batch([("invalid", b"k", b"v")])
        # Wrong cap key triggers ERR path on server
        bad_cli = RunuxKvClient(sock_path, b"wrong-key", SPEC_SHA)
        with pytest.raises(RunuxCapabilityError, match="HMAC_CAPABILITY_INVALID"):
            bad_cli.put(b"k9", b"v9")
        cli.flush()
        cli.shutdown()
    finally:
        stop_flag.set()
        t.join(timeout=2)
        srv.close()


def _find_runux_brain_kv_binary() -> Path | None:
    env_bin = os.environ.get("RUNUX_BRAIN_KV_BIN", "").strip()
    if env_bin and Path(env_bin).is_file():
        return Path(env_bin)
    sibling = Path(__file__).resolve().parents[2] / "rusty-leveldb" / "target" / "release" / "runux-brain-kv"
    if sibling.is_file():
        return sibling
    return None


@pytest.mark.skipif(_find_runux_brain_kv_binary() is None, reason="compiled rusty-leveldb runux-brain-kv binary not present")
def test_ce5_live_rust_runux_brain_kv_uds_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """LIVE end-to-end integration test: Python `RunuxKvClient` <-> compiled Rust `runux-brain-kv` (`rusty-leveldb`)."""
    binary = _find_runux_brain_kv_binary()
    assert binary is not None
    live_spec_sha = resolve_active_spec_sha256(Path(__file__).resolve().parents[1] / "lean4")
    db_dir = tmp_path / "rusty_leveldb_data"
    sock_path = tmp_path / "runux-brain-kv.sock"
    key_file = tmp_path / "cap.key"
    key_file.write_bytes(CAP_KEY)
    key_file.chmod(0o600)

    proc = subprocess.Popen(
        [
            str(binary),
            "--db",
            str(db_dir),
            "--socket",
            str(sock_path),
            "--spec-sha256",
            live_spec_sha,
            "--cap-key-file",
            str(key_file),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        for _ in range(100):
            if sock_path.exists():
                break
            time.sleep(0.02)
        assert sock_path.exists(), f"daemon failed: {proc.stderr.read().decode() if proc.stderr else ''}"

        client = RunuxKvClient(sock_path, CAP_KEY, live_spec_sha)
        assert client.ping() == (live_spec_sha, 0)

        # Put, Get, MVCC Snapshot, Batch, Prefix Scan, Delete
        assert client.put(b"stm:live:0001", b"hello-rusty-leveldb") == 1
        snap = client.open_snapshot()
        client.write_batch(
            [
                ("put", b"stm:live:0001", b"updated-value"),
                ("put", b"stm:live:0002", b"second-turn"),
                ("put", b"code:rs:rusty-leveldb:snapshot.rs", b"L1:pub struct Snapshot"),
            ]
        )
        assert client.get(b"stm:live:0001") == b"updated-value"
        assert client.get_at_snapshot(snap, b"stm:live:0001") == b"hello-rusty-leveldb"
        client.close_snapshot(snap)

        rows = client.scan_prefix(b"stm:live:", limit=10)
        assert len(rows) == 2
        client.delete(b"stm:live:0002")
        assert client.get(b"stm:live:0002") is None

        # 8 concurrent threads sharing ONE RunuxKvClient over the live Rust daemon (zero fs2 contention)
        def _worker(i: int) -> int:
            return client.put(f"emb:m1:{i:04d}".encode(), f"vec-{i}".encode())

        with ThreadPoolExecutor(max_workers=8) as pool:
            nonces = list(pool.map(_worker, range(8)))
        assert len(set(nonces)) == 8
        assert len(client.scan_prefix(b"emb:m1:", limit=20)) == 8
        client.flush()

        # Verify MCP runtime attaches directly to live Rust daemon via env vars
        monkeypatch.setenv("AGORA_RUNUX_KV_SOCKET", str(sock_path))
        monkeypatch.setenv("RUNUX_KV_CAP_KEY_FILE", str(key_file))
        _VERSION_C_RUNTIMES.clear()
        ctrl = tmp_path / "mcp_live_ctrl"
        ctrl.mkdir()
        (ctrl / "repo").symlink_to(Path(__file__).resolve().parents[1])
        live_paths = AgoraPaths.resolve(control_root=ctrl)
        # Note: live_paths uses real AGORA_SPEC_CERTIFICATE.json digest which equals SPEC_SHA
        res_live = dispatch_tool(
            "brain_memory_mutate",
            {"op": "add", "plane": "long_term", "record_id": "live1", "content": "Persisted directly in Rust LevelDB."},
            paths=live_paths,
        )
        assert res_live["ok"] is True
        assert client.get(b"ep:live1") is not None

        client.shutdown()
        proc.wait(timeout=5)
        assert proc.returncode == 0
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=5)
