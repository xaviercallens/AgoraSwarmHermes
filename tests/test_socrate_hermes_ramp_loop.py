"""Unit tests for SocrateHermes 10% -> 40% Ramp Scheduler, T4 Wait/Spot Fallback & Guarded Ollama Loop."""

from __future__ import annotations

import io
import json
import urllib.request
import pytest

from agora_control.loops import socrate_hermes_eval_loop as sh


def test_socrate_hermes_10pct_ramp_scheduler_and_monotone_promotion() -> None:
    sched = sh.SocrateHermesRampScheduler(stage="stage1_10pct")
    assert sched.target_pct == 10
    assert sched.current_local_pct == 0.0

    for step in range(100):
        tier = sched.select_generator_tier(step)
        sched.record_outcome(tier)

    assert sched.local_generated == 10
    assert sched.frontier_generated == 90
    assert sched.current_local_pct == pytest.approx(10.0)

    # Sample size < 5 -> stage unchanged
    assert sched.evaluate_stage_transition(verified_pass_rate=0.90, sample_size=3) == "stage1_10pct"

    # Pass rate >= 0.70 on >= 5 tasks -> promotes 10% -> 25% -> 40%
    assert sched.evaluate_stage_transition(verified_pass_rate=0.80, sample_size=5) == "stage2_25pct"
    assert sched.target_pct == 25
    assert sum(1 for i in range(100) if sched.select_generator_tier(i) == "local_t4_openweight") == 25

    assert sched.evaluate_stage_transition(verified_pass_rate=0.75, sample_size=6) == "stage3_40pct"
    assert sched.target_pct == 40
    assert sum(1 for i in range(100) if sched.select_generator_tier(i) == "local_t4_openweight") == 40

    # Regression < 0.50 -> freezes/reverts safely back to stage1_10pct
    assert sched.evaluate_stage_transition(verified_pass_rate=0.40, sample_size=5) == "stage1_10pct"


def test_vram_and_lease_probes_plus_checkout_fallback(tmp_path: object, monkeypatch: pytest.MonkeyPatch) -> None:
    from pathlib import Path
    import platform
    import shutil
    import subprocess
    from agora_control.config import AgoraPaths

    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    assert sh.query_t4_free_vram_mib() == 0

    monkeypatch.setattr(shutil, "which", lambda _cmd: "/usr/bin/nvidia-smi")
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **k: "8192\n")
    assert sh.query_t4_free_vram_mib() == 8192

    def _boom(*_a: object, **_k: object) -> str:
        raise RuntimeError("gpu query error")

    monkeypatch.setattr(subprocess, "check_output", _boom)
    assert sh.query_t4_free_vram_mib() == 0

    class _FakeProc:
        returncode = 0
        stdout = '{"free": false}'

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _FakeProc())
    assert sh.check_gpu_lease_free() is False
    monkeypatch.setattr(subprocess, "run", _boom)
    assert sh.check_gpu_lease_free() is True

    def _bad_url(*_a: object, **_k: object) -> object:
        raise OSError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", _bad_url)
    sh.unload_ollama_model("jepa-leanlm:v2")

    # Checkout-root fallback when AGORA_CONTROL_ROOT is unset and ~/Library/.../repo does not exist
    monkeypatch.delenv("AGORA_CONTROL_ROOT", raising=False)
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    monkeypatch.setenv("HOME", str(Path(str(tmp_path))))
    resolved = AgoraPaths.resolve()
    assert (resolved.repo_root / "pyproject.toml").exists()


def test_wait_for_t4_succeeds_after_busy_poll_and_falls_back_to_spot_on_timeout() -> None:
    # 1. Busy on poll 1 (2000 MiB), free on poll 2 (9500 MiB) -> wakes up on local_t4!
    vram_seq = iter([2000, 9500])
    st_ok = sh.wait_for_t4_or_spot_fallback(
        required_free_mib=6000,
        max_wait_s=5.0,
        poll_interval_s=0.05,
        vram_probe_fn=lambda: next(vram_seq),
        lease_probe_fn=lambda: True,
    )
    assert st_ok.backend == "local_t4"
    assert st_ok.free_vram_mib == 9500
    assert st_ok.lease_free is True

    # 2. Stays busy past max_wait_s -> clean fallback to low-cost Spot inference VM
    st_spot = sh.wait_for_t4_or_spot_fallback(
        required_free_mib=6000,
        max_wait_s=0.1,
        poll_interval_s=0.05,
        vram_probe_fn=lambda: 1500,
        lease_probe_fn=lambda: False,
    )
    assert st_spot.backend == "spot_vm_fallback"
    assert "--mode ephemeral-spot" in st_spot.spot_fallback_cmd


def test_ollama_generate_guarded_and_unload(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, object]] = []

    class _FakeResp:
        def __init__(self, body: dict[str, object]) -> None:
            self._buf = io.BytesIO(json.dumps(body).encode("utf-8"))

        def read(self) -> bytes:
            return self._buf.read()

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, exc_type, exc, tb) -> bool:
            return False

    def fake_urlopen(req: urllib.request.Request, timeout: float = 10.0) -> _FakeResp:
        body = json.loads((req.data or b"{}").decode("utf-8"))
        calls.append(body)
        return _FakeResp({"response": "omega", "eval_count": 3})

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(sh, "query_t4_free_vram_mib", lambda: 9800)

    out = sh.ollama_generate_guarded(
        model="jepa-leanlm:v2",
        prompt="prove",
        raw=True,
        stop=["```"],
        unload_after=True,
    )
    assert out["response"] == "omega"
    assert out["post_free_vram_mib"] == 9800
    # First call generates (`keep_alive: '2m'`), second call unloads (`keep_alive: 0`)
    assert len(calls) == 2
    assert calls[0]["keep_alive"] == "2m"
    assert calls[1]["keep_alive"] == 0
