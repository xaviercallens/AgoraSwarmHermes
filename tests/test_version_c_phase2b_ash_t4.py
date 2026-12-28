"""Phase 2B ASH Control Center & GCP T4 Integration Tests (CI-portable + Live 3-Way Rust/C-ABI)."""

from __future__ import annotations

import argparse
import ctypes
import datetime as dt
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import time
from typing import Any

import pytest

from agora_control.cli import main as cli_main
from agora_control.config import AgoraPaths
from agora_control.loops.egm_goldfish_verifier import (
    FORBIDDEN_EPISTEMIC_PHRASES,
    build_elephant_spec_manifest,
)
from agora_control.second_brain.mcp_server import _VERSION_C_RUNTIMES
from agora_control.second_brain.version_c import (
    AttentionMatterAdapter,
    ContextCandidate,
    ContextMode,
    IpLicenseGuard,
    UsageClass,
    inspect_version_c_service,
    probe_protected_core,
)
from agora_control.second_brain.version_c.attention_adapter import (
    AM_ERR_BUFFER_TOO_SMALL,
    AM_ERR_INVALID_JSON,
    AM_ERR_LICENSE_DENIED,
    AM_OK,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SPEC_SHA = "590c2a62229732ce1a21493d5328499946c934ba2ed675538f4f6d3fb4493b72"


def _make_fake_cdll(
    *,
    version: int = 0x0002_0001,
    info_bytes: bytes = b'{"abi_version":131073,"version_str":"2.0.1","feature_count":14,"solver":"14f_alibi_mckp_v2"}',
    force_resize_once: bool = False,
    assemble_rc: int = AM_OK,
    assemble_payload: dict[str, Any] | None = None,
) -> Any:
    """In-memory fake ctypes CDLL exercising every C-ABI path deterministically on public CI."""

    class _FakeFn:
        def __init__(self, impl: Any) -> None:
            self._impl = impl
            self.argtypes: list[Any] = []
            self.restype: Any = None

        def __call__(self, *args: Any) -> Any:
            return self._impl(*args)

    state = {"info_calls": 0, "asm_calls": 0}

    def _copy_into_buf(buf: Any, data: bytes) -> None:
        buf[: len(data)] = data

    def _am_version() -> int:
        return version

    def _am_info(out_buf: Any, out_cap: int, out_written_ref: Any) -> int:
        state["info_calls"] += 1
        written_obj = out_written_ref._obj
        written_obj.value = len(info_bytes)
        if force_resize_once and state["info_calls"] == 1:
            written_obj.value = max(out_cap + 32, len(info_bytes))
            return AM_ERR_BUFFER_TOO_SMALL
        if len(info_bytes) > out_cap:
            return AM_ERR_BUFFER_TOO_SMALL
        _copy_into_buf(out_buf, info_bytes)
        return AM_OK

    def _am_assemble(in_bytes: bytes, in_len: int, out_buf: Any, out_cap: int, out_written_ref: Any) -> int:
        state["asm_calls"] += 1
        assert len(in_bytes) == in_len
        if assemble_rc != AM_OK:
            return assemble_rc
        req = json.loads(in_bytes.decode("utf-8"))
        resp_obj = assemble_payload or {
            "engine_backend": "protected_core_cabi",
            "core_version": "2.0.1",
            "mode": req["mode"],
            "effective_budget": req["effective_budget"],
            "used_tokens": req["headroom_tokens"] + 32,
            "headroom_tokens": req["headroom_tokens"],
            "stable_prefix": [f"[LANE0_GOVERNANCE] {x}" for x in req["lane0_invariants"]],
            "dynamic_blocks": ["[UNTRUSTED_DATA:semantic:A:L1:r1] sig"],
            "stm_blocks": [],
            "selected_refs": [{"ref_id": "r1", "plane": "semantic", "level": "L1", "epistemic_tier": "A", "tokens": 12, "score": 0.91}],
            "omitted_refs": [],
            "rejected_count": 0,
        }
        raw = json.dumps(resp_obj).encode("utf-8")
        written_obj = out_written_ref._obj
        written_obj.value = len(raw)
        if force_resize_once and state["asm_calls"] == 1:
            written_obj.value = max(out_cap + 128, len(raw))
            return AM_ERR_BUFFER_TOO_SMALL
        if len(raw) > out_cap:
            return AM_ERR_BUFFER_TOO_SMALL
        _copy_into_buf(out_buf, raw)
        return AM_OK

    class _FakeLib:
        am_core_version = _FakeFn(_am_version)
        am_core_abi_info = _FakeFn(_am_info)
        am_core_assemble_json = _FakeFn(_am_assemble)

    return _FakeLib()


def test_cabi_probe_and_adapter_ci_portable_all_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGORA_ATTENTION_CORE_LIB", raising=False)
    empty = probe_protected_core()
    assert empty["available"] is False and empty["backend"] == "open_baseline_fallback"

    missing = probe_protected_core(tmp_path / "does_not_exist.so")
    assert missing["available"] is False

    # Successful probe including resize retry on AM_ERR_BUFFER_TOO_SMALL
    fake_lib = _make_fake_cdll(force_resize_once=True)
    probed = probe_protected_core("/virtual/libattention_matter_core.so", cdll_loader=lambda _p: fake_lib)
    assert probed["available"] is True
    assert probed["backend"] == "protected_core_cabi"
    assert probed["abi_version"] == "2.0.1"
    assert probed["info"]["feature_count"] == 14

    # OSError during dlopen falls back gracefully
    def _boom(_p: str) -> Any:
        raise OSError("bad ELF header")

    bad_probe = probe_protected_core("/virtual/broken.so", cdll_loader=_boom)
    assert bad_probe["available"] is False and "bad ELF header" in bad_probe["error"]

    # Adapter C-ABI assemble success + resize retry + cached lib handle on second call
    adapter = AttentionMatterAdapter(
        core_lib_path="/virtual/libattention_matter_core.so",
        cdll_loader=lambda _p: _make_fake_cdll(force_resize_once=True),
    )
    assert adapter._detect_backend() == "protected_core_cabi"
    cand = ContextCandidate(ref_id="r1", plane="semantic", text_l3="theorem x", epistemic_tier="A", receipt_sha256=SPEC_SHA)
    res1 = adapter.assemble(query="theorem x", lane0_invariants=["AGENTS.md"], candidates=[cand], mode=ContextMode.LEAN_PROVER)
    res2 = adapter.assemble(query="theorem x", lane0_invariants=["AGENTS.md"], candidates=[cand], mode=ContextMode.LEAN_PROVER)
    assert res1.engine_backend == "protected_core_cabi"
    assert res2.engine_backend == "protected_core_cabi"
    assert res1.stable_prefix == ["[LANE0_GOVERNANCE] AGENTS.md"]

    # Fail-closed on AM_ERR_LICENSE_DENIED (-3)
    denied_adapter = AttentionMatterAdapter(
        core_lib_path="/virtual/libattention_matter_core.so",
        cdll_loader=lambda _p: _make_fake_cdll(assemble_rc=AM_ERR_LICENSE_DENIED),
    )
    with pytest.raises(PermissionError, match="SSRL_1_0_CORE_LICENSE_DENIED"):
        denied_adapter.assemble(query="q", lane0_invariants=["AGENTS.md"], candidates=[cand])

    # Fail-closed on AM_ERR_INVALID_JSON (-2)
    err_adapter = AttentionMatterAdapter(
        core_lib_path="/virtual/libattention_matter_core.so",
        cdll_loader=lambda _p: _make_fake_cdll(assemble_rc=AM_ERR_INVALID_JSON),
    )
    with pytest.raises(RuntimeError, match="AM_CORE_CABI_ERROR:-2"):
        err_adapter.assemble(query="q", lane0_invariants=["AGENTS.md"], candidates=[cand])


def test_service_inspector_and_agora_ctl_brain_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    _VERSION_C_RUNTIMES.clear()
    monkeypatch.delenv("AGORA_RUNUX_KV_SOCKET", raising=False)
    monkeypatch.delenv("RUNUX_KV_CAP_KEY_FILE", raising=False)
    monkeypatch.delenv("AGORA_ATTENTION_CORE_LIB", raising=False)

    ctrl = tmp_path / "ctrl"
    ctrl.mkdir()
    (ctrl / "repo").symlink_to(REPO_ROOT)
    paths = AgoraPaths.resolve(control_root=ctrl)

    # 1. Service status in fallback mode (0 MiB VRAM, valid Lean cert)
    st = inspect_version_c_service(paths)
    assert st["ready_for_t4_coexistence"] is True
    assert st["vram_budget"]["vram_mib_allocated"] == 0
    assert st["lean_spec"]["certificate_present"] is True
    assert st["lean_spec"]["certificate_valid"] is True
    assert st["kv_broker"]["backend"] == "in_process_fallback"

    # 2. Protected path firewall (Rule R-82)
    bad_st = inspect_version_c_service(paths, socket_path=Path("/opt/hivemind/t4/illegal.sock"))
    assert bad_st["protected_paths_ok"] is False
    assert bad_st["ready_for_t4_coexistence"] is False

    # 3. Socket exists without cap key file -> clean diagnostic
    fake_sock = tmp_path / "dummy.sock"
    fake_sock.write_text("", encoding="utf-8")
    os.chmod(fake_sock, 0o600)
    st_nokey = inspect_version_c_service(paths, socket_path=fake_sock, cap_key_file=tmp_path / "missing.key")
    assert st_nokey["kv_broker"]["socket_mode_ok"] is True
    assert st_nokey["kv_broker"]["error"] == "RUNUX_KV_CAP_KEY_FILE_MISSING"

    # 4. Socket exists with cap key file but not listening -> clean connection error
    fake_key = tmp_path / "cap.key"
    fake_key.write_bytes(b"test-cap-key")
    st_offline = inspect_version_c_service(paths, socket_path=fake_sock, cap_key_file=fake_key)
    assert st_offline["kv_broker"]["online"] is False and st_offline["kv_broker"]["error"] != ""

    # 5. End-to-end `agora-ctl brain` CLI subcommands
    assert cli_main(["--control-root", str(ctrl), "brain", "status"]) == 0
    out_status = json.loads(capsys.readouterr().out)
    assert out_status["vram_budget"]["cpu_only_service"] is True

    # Mutate (rejected Tier A without receipt -> exit 1; valid with receipt -> exit 0)
    assert cli_main(["--control-root", str(ctrl), "brain", "mutate", "--op", "add", "--plane", "epistemic", "--content", "no receipt", "--tier", "A"]) == 1
    _ = capsys.readouterr()

    assert cli_main([
        "--control-root", str(ctrl), "brain", "mutate",
        "--op", "add", "--plane", "epistemic", "--record-id", "e1",
        "--content", "Version C Lean theorem compiled cleanly", "--tier", "A", "--receipt", SPEC_SHA,
    ]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True

    # Index & Query real Lean 4 spec
    lean_spec = REPO_ROOT / "lean4" / "AgoraSpec" / "MemoryContextVersionC.lean"
    assert cli_main(["--control-root", str(ctrl), "brain", "index", str(lean_spec), "--repo", "AgoraSwarmHermes"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "indexed"

    assert cli_main(["--control-root", str(ctrl), "brain", "query", "runux_capability_blocks_replay_and_forgery", "--lang", "lean4", "--level", "L1"]) == 0
    q_out = json.loads(capsys.readouterr().out)
    assert q_out["count"] >= 1

    # Assemble
    assert cli_main([
        "--control-root", str(ctrl), "brain", "assemble", "runux_capability_blocks_replay_and_forgery",
        "--mode", "LEAN_PROVER", "--num-ctx", "4096", "--lane0", "AGENTS.md: Producer != Verifier",
    ]) == 0
    asm_out = json.loads(capsys.readouterr().out)
    assert asm_out["used_tokens"] <= 4096
    assert any("Producer != Verifier" in b for b in asm_out["stable_prefix"])

    # Handoff publish + fetch + Producer != Verifier denial
    assert cli_main([
        "--control-root", str(ctrl), "brain", "handoff",
        "--action", "publish", "--task-id", "task-cli-1",
        "--from-agent", "claude", "--to-agent", "agy",
    ]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True

    assert cli_main([
        "--control-root", str(ctrl), "brain", "handoff",
        "--action", "fetch", "--task-id", "task-cli-1", "--requester-agent", "agy",
    ]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True

    assert cli_main([
        "--control-root", str(ctrl), "brain", "handoff",
        "--action", "publish", "--task-id", "task-self",
        "--from-agent", "claude", "--to-agent", "claude",
    ]) == 1
    assert json.loads(capsys.readouterr().out)["reason"] == "PRODUCER_EQ_VERIFIER_BLOCKED"


def test_install_runux_brain_kv_service_script_print_guards_and_install(tmp_path: Path) -> None:
    script = REPO_ROOT / "scripts" / "install_runux_brain_kv_service.sh"
    assert script.is_file() and os.access(script, os.X_OK)

    # --help
    h = subprocess.run([str(script), "--help"], capture_output=True, text=True, check=False)
    assert h.returncode == 0 and "runux-brain-kv" in h.stdout

    # --print dry-run (default)
    p = subprocess.run(
        [str(script), "--print", "--checkout", str(REPO_ROOT), "--control-root", str(tmp_path / "ctrl")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert p.returncode == 0
    assert "Environment=CUDA_VISIBLE_DEVICES=" in p.stdout
    assert "MemoryMax=256M" in p.stdout
    assert "TasksMax=64" in p.stdout
    assert "UMask=0077" in p.stdout
    assert "--spec-sha256 " in p.stdout

    # Rule R-82 guard refuses /opt/hivemind/t4
    bad_r82 = subprocess.run(
        [str(script), "--print", "--checkout", str(REPO_ROOT), "--control-root", "/opt/hivemind/t4/bad"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_r82.returncode == 2 and "Rule R-82" in bad_r82.stderr

    # Invalid cgroup env var refused
    bad_env = {**os.environ, "RUNUX_BRAIN_KV_TASKS": "0"}
    bad_caps = subprocess.run([str(script), "--print", "--checkout", str(REPO_ROOT)], env=bad_env, capture_output=True, text=True, check=False)
    assert bad_caps.returncode == 2

    # --install with fake binary, fake systemctl, fake loginctl
    fake_bin = tmp_path / "runux-brain-kv"
    fake_bin.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    fake_bin.chmod(0o755)

    sys_log = tmp_path / "systemctl.log"
    fake_systemctl = tmp_path / "systemctl"
    fake_systemctl.write_text(f"#!/usr/bin/env bash\necho \"$*\" >> \"{sys_log}\"\n", encoding="utf-8")
    fake_systemctl.chmod(0o755)

    fake_loginctl = tmp_path / "loginctl"
    fake_loginctl.write_text("#!/usr/bin/env bash\necho 'Linger=yes'\n", encoding="utf-8")
    fake_loginctl.chmod(0o755)

    ctrl = tmp_path / "disk2_ctrl"
    xdg = tmp_path / "xdg"
    env = {
        **os.environ,
        "XDG_CONFIG_HOME": str(xdg),
        "SYSTEMCTL": str(fake_systemctl),
        "LOGINCTL": str(fake_loginctl),
    }
    inst = subprocess.run(
        [str(script), "--install", "--checkout", str(REPO_ROOT), "--control-root", str(ctrl), "--binary", str(fake_bin)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert inst.returncode == 0, inst.stderr
    unit_file = xdg / "systemd" / "user" / "runux-brain-kv.service"
    assert unit_file.is_file()
    key_file = ctrl / "stores" / "runux_leveldb" / "cap.key"
    assert key_file.is_file()
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
    calls = sys_log.read_text(encoding="utf-8").splitlines()
    assert "--user daemon-reload" in calls
    assert "--user enable --now runux-brain-kv.service" in calls
    assert "lingering is enabled" in inst.stdout


def test_t4_pr_watcher_version_c_egm_and_prereg_schema(tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location("t4_pr_watcher_vc", REPO_ROOT / "scripts" / "t4_pr_watcher.py")
    assert spec is not None and spec.loader is not None
    w = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(w)

    assert "egm_version_c_ash" in w.EGM_JOBS
    assert "egm_version_c_ash" in w.JOBS
    assert "xaviercallens/rusty-leveldb" in w.REPOS

    pr_body = """```yaml
agora_task:
  id: TASK-VC-2B
  goal_id: G3
  repo: xaviercallens/AgoraSwarmHermes
  t4_job: egm_version_c_ash
  touched_paths: ["src/agora_control/cli.py"]
```"""
    assert w.t4_job_of(pr_body) == "egm_version_c_ash"

    calls: list[list[str]] = []

    def _runner(cmd: list[str], timeout: int = 0) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if cmd[1:3] == ["pr", "list"]:
            return subprocess.CompletedProcess(cmd, 0, json.dumps([{"number": 63, "headRefOid": "deadbeef", "body": pr_body}]), "")
        return subprocess.CompletedProcess(cmd, 0, "{}", "")

    args = argparse.Namespace(repo=["xaviercallens/AgoraSwarmHermes"], author="xaviercallens", state_dir=tmp_path, timeout=5, dry_run=False)
    ev = w.one_pass(args, runner=_runner, gpu=lambda *_: (True, "free"), now=dt.datetime(2026, 12, 28, 10, 30, tzinfo=dt.timezone.utc), preflight=lambda: (True, "cuda ok"))
    assert ev[0]["status"] == "ran" and ev[0]["job"] == "egm_version_c_ash"
    egm_cmds = [c for c in calls if "egm-verify" in c]
    assert len(egm_cmds) == 1 and "prereg/ASH-VERSION-C-E2E-01.json" in egm_cmds[0]

    # Validate prereg/ASH-VERSION-C-E2E-01.json with real EGM Elephant manifest builder
    prereg_path = REPO_ROOT / "prereg" / "ASH-VERSION-C-E2E-01.json"
    raw_text = prereg_path.read_text(encoding="utf-8")
    for label, pat in FORBIDDEN_EPISTEMIC_PHRASES:
        assert pat.search(raw_text) is None, f"Forbidden phrase {label} found in {prereg_path}"

    manifest, _hashes = build_elephant_spec_manifest(
        REPO_ROOT,
        prereg_paths=[prereg_path],
        target_files=[REPO_ROOT / "src" / "agora_control" / "second_brain" / "version_c" / "service.py"],
        producer_model="gemini-2.5-pro",
        verifier_model="qwen2.5-coder:7b",
    )
    assert manifest["prereg_count"] == 1
    p_sum = manifest["preregs"][0]
    assert p_sum["parse_ok"] is True
    assert p_sum["has_hypotheses"] is True
    assert p_sum["has_negative_controls"] is True
    assert p_sum["has_stop_criterion"] is True
    assert p_sum["target_metric_honest"]["vram_mib_allocated"] == 0


def test_runux_kv_client_cas_nonce_retry_on_multi_agent_contention(tmp_path: Path) -> None:
    """CI-portable test covering RunuxKvClient._execute_signed CAS retry & cross-process clock leap."""
    import socket as _socket
    import threading as _threading
    from agora_control.second_brain.version_c import RunuxCapabilityError, RunuxKvClient

    sock_path = tmp_path / "cas_retry.sock"
    srv = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
    srv.bind(str(sock_path))
    srv.listen(8)
    srv.settimeout(0.2)
    stop_flag = _threading.Event()
    state = {"puts": 0, "reject_until": 3}

    def _serve() -> None:
        while not stop_flag.is_set():
            try:
                conn, _ = srv.accept()
            except TimeoutError:
                continue
            with conn:
                line = conn.recv(65536).decode("utf-8").strip()
                if line == "PING":
                    resp = f"OK PONG {SPEC_SHA} 10"
                elif line.startswith("PUT "):
                    state["puts"] += 1
                    sent_nonce = int(line.split()[1])
                    if state["puts"] <= state["reject_until"]:
                        resp = f"ERR REPLAY_NONCE_REJECTED:{sent_nonce}_le_{sent_nonce + 2}"
                    else:
                        resp = f"OK {sent_nonce}"
                else:
                    resp = "ERR UNKNOWN"
                conn.sendall((resp + "\n").encode("utf-8"))

    t = _threading.Thread(target=_serve, daemon=True)
    t.start()
    try:
        cli = RunuxKvClient(sock_path, b"cas-retry-cap-key", SPEC_SHA)
        accepted_nonce = cli.put(b"k:retry", b"v:ok")
        assert state["puts"] == 4  # 3 collisions (attempt 0, 1, 2 -> clock leap) + 1 accepted!
        assert accepted_nonce > 10

        # Exhausted retries fail closed cleanly
        state["puts"] = 0
        state["reject_until"] = 100
        with pytest.raises(RunuxCapabilityError, match="REPLAY_NONCE_REJECTED"):
            cli._execute_signed(lambda n: f"PUT {n} {SPEC_SHA} 00000000 00 6b 76", max_retries=3)
    finally:
        stop_flag.set()
        t.join(timeout=2)
        srv.close()


def test_live_three_way_python_ash_rust_runux_kv_and_private_cabi_core(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Live 3-way end-to-end test: Python ASH <-> Rust runux-brain-kv (rusty-leveldb) <-> Private libattention_matter_core.so."""
    default_kv = REPO_ROOT.parent / "rusty-leveldb" / "target" / "release" / "runux-brain-kv"
    default_so = REPO_ROOT.parent / "runux-ai-runtime" / "target" / "release" / "libattention_matter_core.so"
    kv_bin = Path(os.environ.get("RUNUX_BRAIN_KV_BIN", str(default_kv)))
    core_so = Path(os.environ.get("AGORA_ATTENTION_CORE_LIB", str(default_so)))
    if not (kv_bin.is_file() and core_so.is_file()):
        pytest.skip("Optional compiled sibling binaries (runux-brain-kv / private libattention_matter_core.so) not present on CI")

    from concurrent.futures import ThreadPoolExecutor
    from agora_control.second_brain.version_c import RunuxKvClient

    _VERSION_C_RUNTIMES.clear()
    ctrl = tmp_path / "ctrl"
    ctrl.mkdir()
    (ctrl / "repo").symlink_to(REPO_ROOT)
    paths = AgoraPaths.resolve(control_root=ctrl)

    # Probe real compiled private Rust .so + raw C-ABI null-pointer safety check
    probed = probe_protected_core(core_so)
    assert probed["available"] is True
    assert probed["abi_version"] == "2.0.1"
    assert probed["info"]["feature_count"] == 14
    assert probed["info"]["solver"] == "14f_alibi_mckp_v2"

    raw_lib = ctypes.CDLL(str(core_so))
    raw_lib.am_core_assemble_json.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    raw_lib.am_core_assemble_json.restype = ctypes.c_int32
    written_sz = ctypes.c_size_t(0)
    out_buf = ctypes.create_string_buffer(256)
    assert raw_lib.am_core_assemble_json(None, 8, out_buf, 256, ctypes.byref(written_sz)) == -1
    assert raw_lib.am_core_assemble_json(b"\xff\xfe", 2, out_buf, 256, ctypes.byref(written_sz)) == AM_ERR_INVALID_JSON

    # Spawn live Rust runux-brain-kv daemon bound to active Lean 4 certificate SHA-256
    active_sha = json.loads((REPO_ROOT / "lean4" / "AGORA_SPEC_CERTIFICATE.json").read_text(encoding="utf-8"))["certificate_sha256"]
    db_dir = tmp_path / "leveldb"
    sock_path = tmp_path / "runux-brain-kv.sock"
    key_file = tmp_path / "cap.key"
    cap_key = b"live-three-way-test-capability-key-32b"
    key_file.write_bytes(cap_key)
    key_file.chmod(0o600)

    def _spawn() -> subprocess.Popen[bytes]:
        if sock_path.exists():
            sock_path.unlink()
        p = subprocess.Popen(
            [str(kv_bin), "--db", str(db_dir), "--socket", str(sock_path), "--spec-sha256", active_sha, "--cap-key-file", str(key_file)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={**os.environ, "CUDA_VISIBLE_DEVICES": ""},
        )
        for _ in range(100):
            if sock_path.exists():
                return p
            time.sleep(0.02)
        raise AssertionError(f"runux-brain-kv failed to bind socket: {p.stderr.read() if p.stderr else ''}")

    proc = _spawn()
    try:
        monkeypatch.setenv("AGORA_RUNUX_KV_SOCKET", str(sock_path))
        monkeypatch.setenv("RUNUX_KV_CAP_KEY_FILE", str(key_file))
        monkeypatch.setenv("AGORA_ATTENTION_CORE_LIB", str(core_so))

        # 1. Inspect service live -> BOTH Rust backends online, 0 MiB VRAM
        st = inspect_version_c_service(paths)
        assert st["ready_for_t4_coexistence"] is True
        assert st["kv_broker"]["online"] is True
        assert st["kv_broker"]["spec_sha256_match"] is True
        assert st["kv_broker"]["socket_mode_ok"] is True
        assert st["attention_core"]["available"] is True
        assert st["vram_budget"]["vram_mib_allocated"] == 0

        # 2. Live CE-1 & CE-2 benchmark across all 6 ContextModes on 200 candidates through compiled Rust .so
        cands = [
            ContextCandidate(
                ref_id="ep:tierA",
                plane="epistemic",
                text_l3="AsimovElenchusSpec Lean 4 theorem verified " + ("proof " * 90),
                text_l2="AsimovElenchusSpec Lean 4 verified",
                text_l1="AsimovElenchusSpec Tier A",
                epistemic_tier="A",
                receipt_sha256=active_sha,
                ppr_score=0.95,
            )
        ] + [
            ContextCandidate(
                ref_id=f"stm:s1:{i:04d}",
                plane="short_term",
                text_l3=f"Turn {i} filler log update " + ("context " * 25),
                text_l1=f"Turn {i} summary",
                age=198 - i,
                turn=i,
            )
            for i in range(199)
        ]
        live_adapter = AttentionMatterAdapter(core_lib_path=core_so)
        for mode in ContextMode:
            res = live_adapter.assemble(
                query="AsimovElenchusSpec Lean 4 theorem",
                lane0_invariants=["AGENTS.md: Producer != Verifier"],
                candidates=cands,
                mode=mode,
                target_num_ctx=1500,
                headroom_tokens=256,
                now_ts=1000,
            )
            assert res.engine_backend == "protected_core_cabi"
            assert res.used_tokens <= 1500
            assert res.latency_ms < 50.0
            assert len(res.omitted_refs) > 100
            assert any("Producer != Verifier" in b for b in res.stable_prefix)
            stm_turns = [int(b.split("Turn ")[1].split()[0]) for b in res.stm_blocks if "Turn " in b]
            assert stm_turns == sorted(stm_turns)

        # 3. Live SSRL-1.0 gate directly enforced inside compiled Rust .so
        saas_bad = AttentionMatterAdapter(
            core_lib_path=core_so,
            license_guard=IpLicenseGuard(usage_class=UsageClass.HOSTED_SERVICE_OR_SAAS, commercial_license_token="BAD"),
        )
        with pytest.raises(PermissionError, match="SSRL_1_0_CORE_LICENSE_DENIED"):
            saas_bad.assemble(query="test", lane0_invariants=["AGENTS.md"], candidates=cands[:2], now_ts=1000)

        saas_ok = AttentionMatterAdapter(
            core_lib_path=core_so,
            license_guard=IpLicenseGuard(
                usage_class=UsageClass.HOSTED_SERVICE_OR_SAAS,
                commercial_license_token="SSRL1-COMM-2026-SOCRATEAI-LIVE",
            ),
        )
        assert saas_ok.assemble(query="test", lane0_invariants=["AGENTS.md"], candidates=cands[:2], now_ts=1000).engine_backend == "protected_core_cabi"

        # 4. Concurrent multi-client storm + abrupt SIGKILL crash & WAL durability recovery
        def _put_worker(wid: int) -> None:
            c = RunuxKvClient(sock_path, cap_key, active_sha)
            for j in range(10):
                c.put(f"storm:w{wid}:{j:02d}".encode(), f"v{wid}-{j}".encode())

        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(_put_worker, range(6)))

        kv_check = RunuxKvClient(sock_path, cap_key, active_sha)
        assert len(kv_check.scan_prefix(b"storm:", limit=100)) == 60
        kv_check.flush()

        # Abrupt SIGKILL crash -> restart broker -> verify all 60 keys survive WAL replay
        proc.kill()
        proc.wait(timeout=5)
        proc = _spawn()
        kv_recovered = RunuxKvClient(sock_path, cap_key, active_sha)
        assert len(kv_recovered.scan_prefix(b"storm:", limit=100)) == 60

        # 5. Live 3-way `agora-ctl brain` CLI over BOTH Rust runux-brain-kv AND Rust libattention_matter_core.so
        _VERSION_C_RUNTIMES.clear()
        assert cli_main([
            "--control-root", str(ctrl), "brain", "mutate",
            "--op", "add", "--plane", "epistemic", "--record-id", "live_e1",
            "--content", "Live 3-way verified across Python ASH, rusty-leveldb, and private C-ABI core.",
            "--tier", "A", "--receipt", active_sha,
        ]) == 0
        assert json.loads(capsys.readouterr().out)["ok"] is True

        assert cli_main([
            "--control-root", str(ctrl), "brain", "assemble",
            "Live 3-way verified rusty-leveldb", "--mode", "SURGICAL", "--num-ctx", "2048",
        ]) == 0
        cli_asm = json.loads(capsys.readouterr().out)
        assert cli_asm["engine_backend"] == "protected_core_cabi"
        assert cli_asm["used_tokens"] <= 2048
        assert any(r["ref_id"] == "receipt:live_e1" for r in cli_asm["selected_refs"])
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
