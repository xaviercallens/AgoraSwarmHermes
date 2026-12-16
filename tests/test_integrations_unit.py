"""Unit tests for all live integration clients (SSRF, Lean4 parser/E5, Redis parser, AMCP HMAC, Git worktrees)."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import pytest

from agora_control.integrations import jepa_leanlm_client as jlc
from agora_control.integrations.amcp_kafka_bridge import (
    UNTRUSTED_NOTICE,
    SignedAMCPEnvelope,
    sign_amcp_event,
    verify_amcp_event,
)
from agora_control.integrations.lean4_oracle import parse_axioms_from_output, verify_lean_file
from agora_control.integrations.redis_stm_collector import parse_jsonl_transcript
from agora_control.integrations.worktree_manager import (
    create_isolated_worktree,
    list_worktrees,
    remove_worktree,
)


def test_ssrf_guard_blocks_external_hosts_and_allows_loopback_and_openrouter() -> None:
    assert jlc.validate_endpoint_url("http://127.0.0.1:8094/v2/health").startswith("http://127.0.0.1")
    assert jlc.validate_endpoint_url("http://localhost:8096/v1/embeddings").startswith("http://localhost")
    assert jlc.validate_endpoint_url(
        "https://hivemind-openrouter-cfhmhmvv5a-uc.a.run.app/v1/models", allow_remote_openrouter=True
    ).startswith("https://hivemind-openrouter")

    with pytest.raises(ValueError, match="SSRF guard"):
        jlc.validate_endpoint_url("http://169.254.169.254/latest/meta-data/")
    with pytest.raises(ValueError, match="SSRF guard"):
        jlc.validate_endpoint_url("https://evil.example.com/v1/models", allow_remote_openrouter=True)
    with pytest.raises(ValueError, match="SSRF guard"):
        jlc.validate_endpoint_url("https://hivemind-openrouter-cfhmhmvv5a-uc.a.run.app/v1/models", allow_remote_openrouter=False)


def test_jepa_client_methods_with_mocked_http(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_http(url: str, *, payload=None, timeout_s=10.0, allow_remote_openrouter=False):
        if url.endswith("/v2/health"):
            return {"status": "ok", "d_model": 1536}
        if url.endswith("/v2/jepa/retrieve"):
            return {"premises": [{"name": "tadpole_conservation"}]}
        if url.endswith("/v2/jepa/score_trap"):
            return {"latent_energy": 0.42, "is_trap": False}
        if url.endswith("/v1/embeddings"):
            return {"data": [{"embedding": [0.1] * 1536}]}
        if url.endswith("/api/tags"):
            return {"models": [{"name": "jepa-leanlm:v2"}]}
        if url.endswith("/v1/models"):
            return {"data": [{"id": "hivemind/jepa-leanlm-v3"}]}
        raise AssertionError(url)

    monkeypatch.setattr(jlc, "_http_json", fake_http)
    c = jlc.JepaLeanLMClient()
    assert c.v2_health()["status"] == "ok"
    assert c.retrieve_premises("tadpole", domain_filter="user_string_vacua_dualscale")["premises"][0]["name"] == "tadpole_conservation"
    assert c.score_trap("theorem t : 1 = 1", ":= rfl")["is_trap"] is False
    assert len(c.embed_cpu_1536(["hello"])[0]) == 1536
    assert c.list_ollama_models() == ["jepa-leanlm:v2"]
    assert c.list_openrouter_models() == ["hivemind/jepa-leanlm-v3"]


def test_lean4_oracle_parser_and_e5_guards(tmp_path: Path) -> None:
    out = "'Foo.bar' depends on axioms: [propext, Classical.choice, Quot.sound]\n'Foo.baz' does not depend on any axioms\n"
    axioms = parse_axioms_from_output(out)
    assert axioms == frozenset({"propext", "Classical.choice", "Quot.sound"})

    # Missing file -> E5 not_run (exit 2)
    res_missing = verify_lean_file(tmp_path / "does_not_exist.lean")
    assert res_missing.status == "not_run" and res_missing.exit_code == 2

    # File with 0 theorems -> E5 not_run (exit 2)
    no_thm = tmp_path / "defs_only.lean"
    no_thm.write_text("def x : Nat := 42\n", encoding="utf-8")
    res_zero = verify_lean_file(no_thm)
    assert res_zero.status == "not_run" and res_zero.exit_code == 2

    # Planted wind-egg -> static block fail (exit 1)
    wind = tmp_path / "wind.lean"
    wind.write_text("def p (n : Nat) : Prop := True\ntheorem t (n : Nat) : p n := by trivial\n", encoding="utf-8")
    res_wind = verify_lean_file(wind)
    assert res_wind.status == "fail" and res_wind.exit_code == 1
    assert "ELENCHUS_WIND_EGG_PROP_TRUE" in res_wind.elenchus_findings


def test_redis_transcript_parser_claude_and_agy_scrubs_secrets(tmp_path: Path) -> None:
    fake_tok = "hm-" + "k" * 26
    transcript = tmp_path / "session_01.jsonl"
    lines = [
        json.dumps({"message": {"role": "user", "content": [{"type": "text", "text": f"Use {fake_tok} in /home/alice/x"}]}}),
        json.dumps({"message": {"role": "assistant", "content": "Done safely."}}),
        json.dumps({"role": "user", "content": "Antigravity prompt from bob@example.org"}),
        "{not valid json",
        json.dumps({"irrelevant": 123}),
    ]
    transcript.write_text("\n".join(lines) + "\n", encoding="utf-8")

    turns = parse_jsonl_transcript(transcript)
    assert len(turns) == 3
    assert turns[0].harness == "claude_code"
    assert fake_tok not in turns[0].content
    assert "/home/[USER]" in turns[0].content
    assert "hivemind_key" in turns[0].secret_hits
    assert turns[2].harness == "agy_cli"
    assert "bob@example.org" not in turns[2].content
    assert parse_jsonl_transcript(tmp_path / "missing.jsonl") == []


def test_amcp_signed_envelope_forgery_expiry_and_human_sovereignty() -> None:
    key = b"unit-test-hmac-secret-key-2026"
    keyring = {"k1": key}

    env = sign_amcp_event(
        topic_key="tasks",
        event_type="agora.task.claim",
        sender_id="agent:claude-1",
        sender_kind="ai_agent",
        payload={"task_id": "AGORA-1"},
        secret_key=key,
        kid="k1",
        ttl_s=300.0,
        now_ts=1000.0,
    )
    ok = verify_amcp_event(env, keyring=keyring, now_ts=1050.0)
    assert ok.valid and ok.framed_event is not None
    assert ok.framed_event["notice"] == UNTRUSTED_NOTICE

    # Expired event -> DLQ expired
    expired = verify_amcp_event(env, keyring=keyring, now_ts=1500.0)
    assert not expired.valid and expired.dlq_reason == "expired"

    # Forged signature -> DLQ bad_signature
    forged = SignedAMCPEnvelope(**{**env.__dict__, "signature": "0" * 64})
    bad_sig = verify_amcp_event(forged, keyring=keyring, now_ts=1050.0)
    assert not bad_sig.valid and bad_sig.dlq_reason == "bad_signature"

    # Unsigned -> DLQ unsigned
    unsigned = SignedAMCPEnvelope(**{**env.__dict__, "signature": ""})
    assert verify_amcp_event(unsigned, keyring=keyring, now_ts=1050.0).dlq_reason == "unsigned"

    # Unknown kid -> DLQ unknown_kid
    assert verify_amcp_event(env, keyring={"other": key}, now_ts=1050.0).dlq_reason == "unknown_kid"

    # Agent trying to emit dev.decision -> policy_denied
    illegal_dec = sign_amcp_event(
        topic_key="human_agent",
        event_type="io.hivemind.amcp.dev.decision",
        sender_id="agent:rogue",
        sender_kind="ai_agent",
        payload={"ref": "PR-1", "decision": "accept"},
        secret_key=key,
        kid="k1",
        now_ts=1000.0,
    )
    denied = verify_amcp_event(illegal_dec, keyring=keyring, now_ts=1010.0)
    assert not denied.valid and denied.dlq_reason.startswith("policy_denied:")

    # Human emitting dev.decision -> valid
    human_dec = sign_amcp_event(
        topic_key="human_agent",
        event_type="io.hivemind.amcp.dev.decision",
        sender_id="human:xaviercallens",
        sender_kind="human_researcher",
        payload={"ref": "PR-1", "decision": "accept"},
        secret_key=key,
        kid="k1",
        now_ts=1000.0,
    )
    assert verify_amcp_event(human_dec, keyring=keyring, now_ts=1010.0).valid

    with pytest.raises(ValueError, match="ttl_s"):
        sign_amcp_event(
            topic_key="tasks",
            event_type="x",
            sender_id="a",
            sender_kind="ai_agent",
            payload={},
            secret_key=key,
            ttl_s=9999.0,
        )


def test_real_git_worktree_lifecycle(tmp_path: Path) -> None:
    repo = tmp_path / "sample_repo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    (repo / "README.md").write_text("# Sample\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)

    wt_root = tmp_path / "worktrees"
    info = create_isolated_worktree(repo_dir=repo, worktrees_root=wt_root, tool="cas", task_id="AGORA-42")
    assert info.path.exists()
    assert info.branch == "agora/cas/AGORA-42"

    all_wt = list_worktrees(repo)
    assert any(w.branch == "agora/cas/AGORA-42" for w in all_wt)

    remove_worktree(repo_dir=repo, wt_path=info.path, delete_branch=info.branch)
    assert not info.path.exists()
    assert not any(w.branch == "agora/cas/AGORA-42" for w in list_worktrees(repo))


def test_redis_cli_client_and_http_json_unit(monkeypatch: pytest.MonkeyPatch) -> None:
    import io
    import shutil
    import urllib.request
    from agora_control.integrations.redis_stm_collector import NormalizedTurn, RedisCliClient

    # 1. _http_json GET + POST unit coverage
    class _Resp:
        def read(self) -> bytes:
            return b'{"ok": true}'

        def __enter__(self) -> _Resp:
            return self

        def __exit__(self, *_a: object) -> bool:
            return False

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=10.0: _Resp())
    assert jlc._http_json("http://127.0.0.1:8094/v2/health") == {"ok": True}
    assert jlc._http_json("http://127.0.0.1:8094/v2/jepa/retrieve", payload={"query": "x"}) == {"ok": True}

    # 2. RedisCliClient unit coverage (with and without redis-cli)
    rc = RedisCliClient()
    monkeypatch.setattr(shutil, "which", lambda _c: None)
    assert rc.ping() is False

    monkeypatch.setattr(shutil, "which", lambda _c: "/usr/bin/redis-cli")

    def _fake_redis_run(cmd: list[str], **_kw: object) -> object:
        class _P:
            stdout = ""

        op = cmd[5]
        p = _P()
        if op == "PING":
            p.stdout = "PONG\n"
        elif op == "INFO":
            p.stdout = "# Keyspace\ndb0:keys=42,expires=1\n"
        elif op == "XADD":
            p.stdout = "1700000000-0\n"
        elif op in ("XLEN", "DEL"):
            p.stdout = "1\n"
        return p

    monkeypatch.setattr(subprocess, "run", _fake_redis_run)
    assert rc.ping() is True
    assert rc.keyspace_summary()["keyspace"]["db0"].startswith("keys=42")
    turn = NormalizedTurn(harness="agy_cli", session_id="s1", role="user", content="hi", secret_hits=())
    assert rc.xadd_turn("agora:test", turn) == "1700000000-0"
    assert rc.xlen("agora:test") == 1
    assert rc.delete_key("agora:test") == 1
