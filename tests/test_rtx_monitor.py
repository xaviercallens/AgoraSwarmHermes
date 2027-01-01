from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from agora_control import rtx_monitor as rm
from agora_control.config import AgoraPaths


def _fake_http(routes: dict[str, tuple[int, str]]) -> rm.HttpGetter:
    def _get(url: str, _timeout: float) -> tuple[int, str]:
        return routes.get(url, (0, ""))

    return _get


def test_classify_gpu_profiles() -> None:
    t4 = rm.classify_gpu_profile(gpu_name="Tesla T4", total_vram_mib=15360, compute_capability="7.5")
    assert t4.profile_id == "tesla_t4" and t4.min_free_vram_mib == 4300 and not t4.fp8_supported and not t4.bf16_supported

    rtx = rm.classify_gpu_profile(gpu_name="NVIDIA GeForce RTX 2070", total_vram_mib=8192, compute_capability="7.5")
    assert rtx.profile_id == "rtx2070_sm75" and rtx.min_free_vram_mib == 1536 and rtx.max_used_vram_mib == 6656
    assert not rtx.fp8_supported and not rtx.bf16_supported

    ada = rm.classify_gpu_profile(gpu_name="NVIDIA GeForce RTX 4070", total_vram_mib=12288, compute_capability="8.9")
    assert ada.profile_id == "consumer_gpu" and ada.fp8_supported and ada.bf16_supported

    cpu = rm.classify_gpu_profile(gpu_name="none", total_vram_mib=0)
    assert cpu.profile_id == "cpu_only" and cpu.min_free_vram_mib == 0


def test_probe_gpu_telemetry_parsing_and_fallbacks(monkeypatch: pytest.MonkeyPatch) -> None:
    line = "NVIDIA GeForce RTX 2070, 8192, 2835, 5172, 12, 21, 9.27, 7.5, 591.86"
    t = rm.probe_gpu_telemetry(nvidia_smi_runner=lambda: line)
    assert t.present and t.name == "NVIDIA GeForce RTX 2070" and t.total_vram_mib == 8192
    assert t.used_vram_mib == 2835 and t.free_vram_mib == 5172
    assert t.utilization_gpu_pct == 12 and t.temperature_c == 21 and t.power_draw_w == 9.27
    assert t.compute_capability == "7.5" and t.driver_version == "591.86"

    na_line = "Tesla T4, 15360, 400, 14960, [N/A], [Not Supported], N/A, 7.5, 550.54"
    t_na = rm.probe_gpu_telemetry(nvidia_smi_runner=lambda: na_line)
    assert t_na.present and t_na.utilization_gpu_pct is None and t_na.temperature_c is None and t_na.power_draw_w is None

    bad = rm.probe_gpu_telemetry(nvidia_smi_runner=lambda: "only,three,fields")
    assert not bad.present and bad.name == "unparseable"

    none_res = rm.probe_gpu_telemetry(nvidia_smi_runner=lambda: None)
    assert not none_res.present and none_res.name == "none"

    monkeypatch.setattr(rm.shutil, "which", lambda _name: None)
    assert not rm.probe_gpu_telemetry().present


def test_read_gpu_lease_states(tmp_path: Path) -> None:
    missing = tmp_path / "rtx2070.lock"
    assert rm.read_gpu_lease(missing)["free"] is True and rm.read_gpu_lease(missing)["present"] is False

    missing.write_text("{bad json", encoding="utf-8")
    corrupt = rm.read_gpu_lease(missing)
    assert corrupt["stale"] is True and corrupt["error"] == "unreadable_json"

    missing.write_text(json.dumps({"holder": "x3r2", "purpose": "train", "pid": 4242, "expires_at": 2000.0}), encoding="utf-8")
    live = rm.read_gpu_lease(missing, now_ts=1500.0, pid_checker=lambda pid: pid == 4242)
    assert live["free"] is False and live["stale"] is False and live["ttl_remaining_s"] == 500.0

    dead_pid = rm.read_gpu_lease(missing, now_ts=1500.0, pid_checker=lambda _pid: False)
    assert dead_pid["free"] is True and dead_pid["stale"] is True

    expired = rm.read_gpu_lease(missing, now_ts=2500.0, pid_checker=lambda _pid: True)
    assert expired["free"] is True and expired["stale"] is True

    assert rm._default_pid_alive(-1) is False
    assert rm._default_pid_alive(os.getpid()) is True


def test_collect_snapshot_healthy_and_critical_alerts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGORA_CONTROL_ROOT", str(tmp_path))
    paths = AgoraPaths.resolve()
    lease_file = tmp_path / "rtx2070.lock"

    ok_http = _fake_http(
        {
            "http://127.0.0.1:11434/api/version": (200, json.dumps({"version": "0.35.1"})),
            "http://127.0.0.1:11434/api/tags": (200, json.dumps({"models": [{"name": "qwen2.5-coder:7b"}]})),
            "http://127.0.0.1:11434/api/ps": (
                200,
                json.dumps({"models": [{"name": "qwen2.5-coder:3b", "context_length": 8192, "size_vram": 2 * 1024**3}]}),
            ),
            "http://127.0.0.1:8787/v1/models": (401, "unauthorized"),
            "http://127.0.0.1:8791/healthz": (
                200,
                json.dumps({"ok": True, "model_repo": "Vxtzq/Crowd-v1", "revision": {"global_step": 388}, "device": {"device": "cuda", "dtype_name": "float16"}}),
            ),
        }
    )

    snap = rm.collect_monitor_snapshot(
        paths=paths,
        lease_path=lease_file,
        nvidia_smi_runner=lambda: "NVIDIA GeForce RTX 2070, 8192, 2900, 5100, 15, 45, 22.5, 7.5, 591.86",
        http_getter=ok_http,
    )
    assert snap.status == "ok" and snap.vram_guard_ok and snap.vram_cap_ok and snap.alerts == ()
    assert snap.services["ollama"]["version"] == "0.35.1"
    assert snap.services["hivemind_shield"]["auth_enforced"] is True
    assert snap.services["hivemind_crowd_v1"]["global_step"] == 388

    # Critical alerts: low VRAM, over cap, thermal crit, stale lease, open shield, Ollama ctx < 8192
    lease_file.write_text(json.dumps({"holder": "dead", "pid": 999999, "expires_at": 100.0}), encoding="utf-8")
    bad_http = _fake_http(
        {
            "http://127.0.0.1:11434/api/version": (200, json.dumps({"version": "0.35.1"})),
            "http://127.0.0.1:11434/api/tags": (200, "not-json"),
            "http://127.0.0.1:11434/api/ps": (200, json.dumps({"models": [{"name": "qwen2.5-coder:3b", "context_length": 4096, "size_vram": 1024**3}]})),
            "http://127.0.0.1:8787/v1/models": (200, '{"data":[]}'),
            "http://127.0.0.1:8791/healthz": (200, "not-json"),
        }
    )
    crit = rm.collect_monitor_snapshot(
        paths=paths,
        lease_path=lease_file,
        nvidia_smi_runner=lambda: "NVIDIA GeForce RTX 2070, 8192, 7100, 900, 99, 90, 175.0, 7.5, 591.86",
        http_getter=bad_http,
        now_ts=500.0,
        pid_checker=lambda _pid: False,
    )
    codes = {a["code"] for a in crit.alerts}
    assert crit.status == "critical"
    assert {"VRAM_BELOW_FLOOR", "VRAM_OVER_CAP", "THERMAL_CRITICAL", "LEASE_STALE", "SHIELD_AUTH_OPEN", "OLLAMA_CTX_UNDER_8192"} <= codes

    # Warning-only branch: thermal warn (84 C)
    warn_snap = rm.collect_monitor_snapshot(
        paths=paths,
        lease_path=tmp_path / "none.lock",
        nvidia_smi_runner=lambda: "NVIDIA GeForce RTX 2070, 8192, 4000, 4000, 80, 84, 140.0, 7.5, 591.86",
        http_getter=ok_http,
    )
    assert warn_snap.status == "warn" and [a["code"] for a in warn_snap.alerts] == ["THERMAL_HIGH"]


def test_jsonl_append_rotation_summary_and_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("AGORA_CONTROL_ROOT", str(tmp_path))
    paths = AgoraPaths.resolve()
    log_path = tmp_path / "logs" / "gpu_telemetry.jsonl"
    assert rm.summarize_telemetry_jsonl(log_path)["samples"] == 0

    ok_http = _fake_http({})
    for idx, (used, free, temp) in enumerate(((3000, 5000, 40), (4500, 3500, 58), (5200, 2800, 65))):
        snap = rm.collect_monitor_snapshot(
            paths=paths,
            lease_path=tmp_path / "none.lock",
            nvidia_smi_runner=lambda u=used, f=free, t=temp: f"NVIDIA GeForce RTX 2070, 8192, {u}, {f}, {20 + idx * 10}, {t}, 45.0, 7.5, 591.86",
            http_getter=ok_http,
        )
        rm.append_telemetry_jsonl(snap, log_path, max_lines=2)

    # Rotation kept the latest 2 samples
    summary = rm.summarize_telemetry_jsonl(log_path, window=10)
    assert summary["samples"] == 2
    assert summary["min_free_vram_mib"] == 2800
    assert summary["peak_used_vram_mib"] == 5200
    assert summary["peak_temp_c"] == 65
    assert summary["vram_guard_violations"] == 0

    # Standalone & CLI integration (--jsonl, --summary)
    monkeypatch.setattr(
        rm,
        "collect_monitor_snapshot",
        lambda paths: rm.MonitorSnapshot(
            schema=rm.MONITOR_SCHEMA,
            recorded_utc="2026-12-28T21:00:00+00:00",
            hostname="test-host",
            os_name="Linux",
            status="ok",
            gpu={"present": True, "name": "NVIDIA GeForce RTX 2070", "free_vram_mib": 5100, "used_vram_mib": 2900, "temperature_c": 35, "utilization_gpu_pct": 10, "power_draw_w": 15.0},
            profile={"profile_id": "rtx2070_sm75", "min_free_vram_mib": 1536, "max_used_vram_mib": 6656},
            vram_guard_ok=True,
            vram_cap_ok=True,
            lease={"free": True, "present": False, "stale": False, "holder": None},
            disk={"control_free_gib": 14.5, "control_used_pct": 85.0},
            services={},
            alerts=(),
        ),
    )
    cli_log = tmp_path / "cli_tel.jsonl"
    assert rm.main(["--control-root", str(tmp_path), "--jsonl", str(cli_log)]) == 0
    out_snap = json.loads(capsys.readouterr().out)
    assert out_snap["status"] == "ok" and out_snap["profile"]["profile_id"] == "rtx2070_sm75"
    assert rm.main(["--control-root", str(tmp_path), "--jsonl", str(cli_log), "--summary"]) == 0
    out_sum = json.loads(capsys.readouterr().out)
    assert out_sum["samples"] == 1 and out_sum["min_free_vram_mib"] == 5100

    if os.name != "nt":
        from agora_control import cli

        monkeypatch.setattr(cli, "collect_monitor_snapshot", rm.collect_monitor_snapshot)
        assert cli.main(["--control-root", str(tmp_path), "gpu-monitor", "--jsonl", str(cli_log), "--no-log"]) == 0
        assert json.loads(capsys.readouterr().out)["status"] == "ok"
        assert cli.main(["--control-root", str(tmp_path), "gpu-monitor", "--jsonl", str(cli_log), "--summary"]) == 0
        assert json.loads(capsys.readouterr().out)["samples"] == 1


def test_rtx_monitor_edge_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    assert rm._parse_optional_int("not-a-num") is None
    assert rm._parse_optional_float("not-a-float") is None

    # Subprocess nvidia-smi success and failure paths
    monkeypatch.setattr(rm.shutil, "which", lambda _n: "/usr/bin/nvidia-smi")
    monkeypatch.setattr(
        rm.subprocess,
        "check_output",
        lambda *_a, **_k: "NVIDIA GeForce RTX 2070, 8192, 3000, 5000, 25, 50, 40.0, 7.5, 591.86\n",
    )
    assert rm.probe_gpu_telemetry().free_vram_mib == 5000

    def _boom(*_a: object, **_k: object) -> str:
        raise OSError("nvidia-smi failed")

    monkeypatch.setattr(rm.subprocess, "check_output", _boom)
    assert rm.probe_gpu_telemetry().present is False

    # _default_http_get: success, HTTPError, and connection error
    class _FakeResp:
        status = 200

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

        def read(self) -> bytes:
            return b'{"ok":true}'

    monkeypatch.setattr(rm.urllib.request, "urlopen", lambda *_a, **_k: _FakeResp())
    assert rm._default_http_get("http://127.0.0.1:9999/test") == (200, '{"ok":true}')

    def _http_err(*_a: object, **_k: object) -> object:
        raise rm.urllib.error.HTTPError("http://127.0.0.1", 401, "Unauthorized", hdrs=None, fp=None)

    monkeypatch.setattr(rm.urllib.request, "urlopen", _http_err)
    assert rm._default_http_get("http://127.0.0.1:9999/test") == (401, "")

    def _conn_err(*_a: object, **_k: object) -> object:
        raise OSError("refused")

    monkeypatch.setattr(rm.urllib.request, "urlopen", _conn_err)
    assert rm._default_http_get("http://127.0.0.1:9999/test") == (0, "")

    # Bad JSON in Ollama version & ps
    bad_json_http = _fake_http(
        {
            "http://127.0.0.1:11434/api/version": (200, "{bad"),
            "http://127.0.0.1:11434/api/ps": (200, "{bad"),
        }
    )
    svc = rm.probe_local_services(http_getter=bad_json_http)
    assert svc["ollama"]["version"] is None and svc["ollama"]["loaded_models"] == []

    # Disk critical (< 5 GiB) alert
    monkeypatch.setenv("AGORA_CONTROL_ROOT", str(tmp_path))
    paths = AgoraPaths.resolve()
    monkeypatch.setattr(rm.shutil, "disk_usage", lambda _p: rm.shutil._ntuple_diskusage(100 * 1024**3, 97 * 1024**3, 3 * 1024**3))
    disk_snap = rm.collect_monitor_snapshot(
        paths=paths,
        lease_path=tmp_path / "none.lock",
        nvidia_smi_runner=lambda: None,
        http_getter=_fake_http({}),
    )
    assert disk_snap.status == "critical" and any(a["code"] == "DISK_CRITICAL" for a in disk_snap.alerts)

    # Corrupt & empty JSONL summary + multi-sample CLI with sleep mocked
    bad_log = tmp_path / "bad.jsonl"
    bad_log.write_text("\n{not-json\n{\"schema\":\"other\"}\n", encoding="utf-8")
    assert rm.summarize_telemetry_jsonl(bad_log)["samples"] == 0

    rm.append_telemetry_jsonl(disk_snap, bad_log, max_lines=5)
    s_bad = rm.summarize_telemetry_jsonl(bad_log, window=1)
    assert s_bad["samples"] == 1 and s_bad["alert_counts"]["DISK_CRITICAL"] == 1

    monkeypatch.setattr(rm.time, "sleep", lambda _s: None)
    monkeypatch.setattr(rm, "collect_monitor_snapshot", lambda paths: disk_snap)
    rc = rm.main(["--control-root", str(tmp_path), "--jsonl", str(bad_log), "--samples", "2", "--interval-s", "0.1"])
    assert rc == 2 and json.loads(capsys.readouterr().out)["status"] == "critical"

